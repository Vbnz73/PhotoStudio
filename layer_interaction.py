"""Выбор слоёв мышью (hit-test с учётом альфа-прозрачности и масок)
и интерактивное перемещение, масштабирование и поворот выбранного слоя.

Модуль не зависит от cv2 (использует PySide6 + numpy) и работает одинаково
во всех пяти разделах обработки.
"""

from collections import OrderedDict
import math
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF, QTransform

import smart_guides
from layer_recipe import RECIPE_KEY, SCALE_MAX, SCALE_MIN, neutral_geometry
from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer

PROTECTED_ROLES = {"outside-original-white-canvas", "protected-stamp-corner"}
BACKGROUND_ROLE = "replaceable-background"
DEFAULT_ALPHA_THRESHOLD = 5

_CONTENT_BOUNDS_CACHE: "OrderedDict[Tuple[int, int, int], QRectF]" = OrderedDict()
_TRANSPARENT_IMAGE_CACHE: "OrderedDict[int, bool]" = OrderedDict()
_CACHE_LIMIT = 64


def _layer_role(layer: PhotoLayer) -> Optional[str]:
    return layer._metadata.get("role")


def _is_protected(layer: PhotoLayer) -> bool:
    return _layer_role(layer) in PROTECTED_ROLES


def geometry_transform(canvas_size: QSize, geometry: Optional[Dict]) -> QTransform:
    """Матрица геометрического преобразования слоя (совпадает с apply_geometry)."""
    geometry = geometry or {}
    dx = float(geometry.get("dx", 0.0))
    dy = float(geometry.get("dy", 0.0))
    scale = max(0.01, float(geometry.get("scale", 1.0)))
    rotation = float(geometry.get("rotation", 0.0))
    cx = canvas_size.width() / 2.0
    cy = canvas_size.height() / 2.0
    transform = QTransform()
    transform.translate(cx + dx, cy + dy)
    transform.rotate(rotation)
    transform.scale(scale, scale)
    transform.translate(-cx, -cy)
    return transform


def _is_all_transparent(image: QImage) -> bool:
    """Проверяет, является ли базовое изображение полностью прозрачным (заглушка фона)."""
    key = image.cacheKey()
    cached = _TRANSPARENT_IMAGE_CACHE.get(key)
    if cached is not None:
        _TRANSPARENT_IMAGE_CACHE.move_to_end(key)
        return cached
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = rgba.width(), rgba.height()
    rows = np.frombuffer(
        rgba.constBits(), dtype=np.uint8, count=rgba.sizeInBytes()
    ).reshape(height, rgba.bytesPerLine())
    alpha = rows[:, 3:width * 4:4]
    result = not bool(np.any(alpha > 0))
    _TRANSPARENT_IMAGE_CACHE[key] = result
    while len(_TRANSPARENT_IMAGE_CACHE) > _CACHE_LIMIT:
        _TRANSPARENT_IMAGE_CACHE.popitem(last=False)
    return result


def _grayscale_value_at(mask: QImage, x: int, y: int) -> int:
    gray = mask.convertToFormat(QImage.Format.Format_Grayscale8)
    width, height = gray.width(), gray.height()
    if not (0 <= x < width and 0 <= y < height):
        return 0
    rows = np.frombuffer(
        gray.constBits(), dtype=np.uint8, count=gray.sizeInBytes()
    ).reshape(height, gray.bytesPerLine())
    return int(rows[y, x])


def layer_content_bounds(
    layer: PhotoLayer, alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD
) -> QRectF:
    """Плотное ограничивающее поле непрозрачных пикселей слоя (с учётом маски)."""
    key = (layer._image.cacheKey(), layer._mask.cacheKey(), int(alpha_threshold))
    cached = _CONTENT_BOUNDS_CACHE.get(key)
    if cached is not None:
        _CONTENT_BOUNDS_CACHE.move_to_end(key)
        return QRectF(cached)

    masked = CompositeRenderer._masked_image(layer._image, layer._mask)
    width, height = masked.width(), masked.height()
    rows = np.frombuffer(
        masked.constBits(), dtype=np.uint8, count=masked.sizeInBytes()
    ).reshape(height, masked.bytesPerLine())
    alpha = rows[:, 3:width * 4:4]
    ys, xs = np.nonzero(alpha > alpha_threshold)
    if len(xs) == 0:
        bounds = QRectF(0.0, 0.0, float(width), float(height))
    else:
        min_x = float(xs.min())
        max_x = float(xs.max() + 1)
        min_y = float(ys.min())
        max_y = float(ys.max() + 1)
        bounds = QRectF(min_x, min_y, max_x - min_x, max_y - min_y)

    _CONTENT_BOUNDS_CACHE[key] = QRectF(bounds)
    while len(_CONTENT_BOUNDS_CACHE) > _CACHE_LIMIT:
        _CONTENT_BOUNDS_CACHE.popitem(last=False)
    return bounds


def layer_quad_in_document(
    layer: PhotoLayer,
    canvas_size: QSize,
    geometry: Optional[Dict] = None,
) -> List[QPointF]:
    """Четыре угла содержимого слоя в координатах холста после его геометрии."""
    if geometry is None:
        recipe = layer._metadata.get(RECIPE_KEY) or {}
        geometry = recipe.get("geometry")
    bounds = layer_content_bounds(layer)
    transform = geometry_transform(canvas_size, geometry)
    corners = [
        bounds.topLeft(),
        bounds.topRight(),
        bounds.bottomRight(),
        bounds.bottomLeft(),
    ]
    return [transform.map(pt) for pt in corners]


def view_to_document(
    image_rect: QRectF,
    canvas_size: QSize,
    view_pos: QPointF,
    *,
    clamp: bool = False,
    require_inside: bool = False,
) -> Optional[QPointF]:
    """Перевод экранных координат виджета в реальные координаты холста документа."""
    if image_rect.isEmpty() or canvas_size.width() <= 0 or canvas_size.height() <= 0:
        return None
    if require_inside and not image_rect.contains(view_pos):
        return None
    scale_x = image_rect.width() / float(canvas_size.width())
    scale_y = image_rect.height() / float(canvas_size.height())
    if scale_x <= 0.0 or scale_y <= 0.0:
        return None
    doc_x = (view_pos.x() - image_rect.x()) / scale_x
    doc_y = (view_pos.y() - image_rect.y()) / scale_y
    if require_inside and not (
        0.0 <= doc_x < canvas_size.width() and 0.0 <= doc_y < canvas_size.height()
    ):
        return None
    if clamp:
        doc_x = max(0.0, min(float(canvas_size.width()), doc_x))
        doc_y = max(0.0, min(float(canvas_size.height()), doc_y))
    return QPointF(doc_x, doc_y)


def document_to_view(
    image_rect: QRectF, canvas_size: QSize, doc_pos: QPointF
) -> QPointF:
    """Перевод координат холста документа в координаты виджета."""
    if image_rect.isEmpty() or canvas_size.width() <= 0 or canvas_size.height() <= 0:
        return QPointF(doc_pos)
    scale_x = image_rect.width() / float(canvas_size.width())
    scale_y = image_rect.height() / float(canvas_size.height())
    return QPointF(
        image_rect.x() + doc_pos.x() * scale_x,
        image_rect.y() + doc_pos.y() * scale_y,
    )


def hit_test_layer(
    document: Optional[PhotoDocument],
    doc_x: float,
    doc_y: float,
    renderer: Optional[CompositeRenderer] = None,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
) -> Optional[str]:
    """Определить самый верхний видимый слой с непрозрачным пикселем в точке (doc_x, doc_y).

    Учитывает:
      - порядок перекрытия слоёв сверху вниз;
      - видимость (layer.visible) и непрозрачность (layer.opacity);
      - альфа-канал PNG (прозрачные области одежды пропускают клик ниже);
      - маску прозрачности слоя (удаление фона и ручную доработку маски кистью);
      - актуальные преобразования слоя (положение, масштаб, поворот, пластику);
      - исключение защищённых служебных слоёв (белый холст, уголок штампа).
    """
    if document is None:
        return None
    width = document.canvas_size.width()
    height = document.canvas_size.height()
    px = int(math.floor(float(doc_x)))
    py = int(math.floor(float(doc_y)))
    if not (0 <= px < width and 0 <= py < height):
        return None

    active_renderer = renderer if renderer is not None else CompositeRenderer()
    for layer in reversed(document.layers):
        if _is_protected(layer):
            continue
        if not layer.visible or layer.opacity <= 0.0:
            continue
        processed = active_renderer._processed_layer(layer)
        pixel_alpha = processed.pixelColor(px, py).alpha()
        effective_alpha = int(round(pixel_alpha * layer.opacity))
        if effective_alpha > alpha_threshold:
            return layer.layer_id

        # Незаполненный слой заменяемого фона (до первой заливки цветом)
        # остаётся выбираемым в открытых областях холста в пределах своей геометрии/маски.
        if _layer_role(layer) == BACKGROUND_ROLE and _is_all_transparent(layer._image):
            recipe = layer._metadata.get(RECIPE_KEY) or {}
            transform = geometry_transform(document.canvas_size, recipe.get("geometry"))
            inverted, invertible = transform.inverted()
            if invertible:
                local_pt = inverted.map(QPointF(float(doc_x), float(doc_y)))
                lx = int(math.floor(local_pt.x()))
                ly = int(math.floor(local_pt.y()))
                if 0 <= lx < width and 0 <= ly < height:
                    mask_val = _grayscale_value_at(layer._mask, lx, ly)
                    if int(round(mask_val * layer.opacity)) > alpha_threshold:
                        return layer.layer_id
    return None


class CanvasLayerManipulator(QObject):
    """Управляет выбором и трансформацией слоёв мышью в центральном представлении.

    Обеспечивает единое поведение мыши во всех пяти разделах обработки:
      - щелчок ЛКМ выбирает верхний видимый непрозрачный слой под курсором;
      - перетаскивание ЛКМ перемещает только выбранный слой;
      - перетаскивание угловых маркеров масштабирует только выбранный слой;
      - перетаскивание верхнего маркера поворачивает только выбранный слой;
      - Alt+колесо масштабирует, Alt+Shift+колесо поворачивает выбранный слой;
      - ПКМ / Пробел+ЛКМ, Ctrl+колесо и явно включённые кисти работают штатно.
    """

    HANDLE_RADIUS_PX = 7.5
    ROTATE_STEM_PX = 22.0

    def __init__(
        self,
        view,
        controller,
        *,
        stroke_handler: Optional[Callable] = None,
        on_layer_picked: Optional[Callable[[str], None]] = None,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent or view)
        self.view = view
        self.controller = controller
        self.stroke_handler = stroke_handler
        self.on_layer_picked = on_layer_picked

        self._stroke_active = False
        self._drag_mode: Optional[str] = None  # "move" | "scale" | "rotate"
        self._drag_layer_id: Optional[str] = None
        self._drag_start_doc = QPointF()
        self._drag_start_view = QPointF()
        self._drag_start_geometry: Dict[str, float] = neutral_geometry()
        self._drag_moved: bool = False
        self._press_pixel_hit: Optional[str] = None
        # Один жест мыши (перетаскивание/масштаб/поворот) — один пункт истории.
        self._gesture_open: bool = False
        # Smart Guides: порог привязки в экранных пикселях и найденные
        # направляющие текущего перетаскивания (для отрисовки).
        self.snap_threshold_px: float = 7.0
        self.active_guides = []
        self.snap_enabled: bool = True
        # Кэш ориентиров на время перетаскивания: ориентиры прочих слоёв
        # не меняются, пока двигается один, поэтому считаем их один раз.
        self._guide_targets_cache = None
        self._guide_targets_signature = None

    # ---- вспомогательные проверки ----------------------------------------
    def _is_processing_canvas_ready(self) -> bool:
        if (
            self.view is None
            or self.controller is None
            or self.controller.document() is None
            or self.view.pixmap.isNull()
        ):
            return False
        checker = getattr(self.view, "is_processing_active", None)
        if callable(checker):
            return bool(checker())
        return bool(getattr(self.view, "composition_locked", False))

    def _is_brush_active(self) -> bool:
        if getattr(self.view, "background_brush_enabled", False):
            return True
        if self.stroke_handler is not None and self._is_stroke_tool_enabled():
            return True
        return False

    def _is_stroke_tool_enabled(self) -> bool:
        if not self._is_processing_canvas_ready():
            return False
        section = self.controller.active_section()
        tool = self.controller.active_tool()
        if section == "warp" and tool == "warp_brush":
            pass
        elif section == "retouch" and tool == "smooth_brush":
            pass
        elif section == "eraser" and tool == "eraser_brush":
            pass
        else:
            return False
        layer_id = self.controller.active_layer()
        if layer_id is None:
            return False
        doc = self.controller.document()
        if doc is None:
            return False
        try:
            layer = doc.get_layer(layer_id)
        except (KeyError, ValueError):
            return False
        if section == "eraser":
            can_erase = getattr(self.controller, "can_erase", None)
            if callable(can_erase):
                return bool(can_erase(layer_id))
            return not _is_protected(layer)
        return not _is_protected(layer) and _layer_role(layer) != BACKGROUND_ROLE

    def _layer_stack_index(self, doc: PhotoDocument, layer_id: str) -> int:
        for idx, item in enumerate(doc.layers):
            if item.layer_id == layer_id:
                return idx
        return -1

    # ---- геометрия маркеров выбранного слоя в координатах виджета --------
    def active_layer_handles_in_view(
        self,
    ) -> Optional[Tuple[List[QPointF], QPointF, QPointF]]:
        """Возвращает (4 угла в виде, середина верха, точка маркера поворота)."""
        if not self._is_processing_canvas_ready():
            return None
        doc = self.controller.current_source_document()
        active_id = self.controller.active_layer()
        if doc is None or active_id is None:
            return None
        try:
            layer = doc.get_layer(active_id)
        except KeyError:
            return None
        if not layer.visible or layer.opacity <= 0.0 or _is_protected(layer):
            return None

        self.view._update_image_geometry()
        image_rect = self.view.image_rect
        if image_rect.isEmpty():
            return None

        geom = self.controller.layer_geometry(active_id)
        doc_quad = layer_quad_in_document(layer, doc.canvas_size, geom)
        view_quad = [document_to_view(image_rect, doc.canvas_size, pt) for pt in doc_quad]

        tl, tr, br, bl = view_quad
        top_mid = QPointF((tl.x() + tr.x()) * 0.5, (tl.y() + tr.y()) * 0.5)
        center = QPointF(
            (tl.x() + tr.x() + br.x() + bl.x()) * 0.25,
            (tl.y() + tr.y() + br.y() + bl.y()) * 0.25,
        )
        edge_x = tr.x() - tl.x()
        edge_y = tr.y() - tl.y()
        edge_len = math.hypot(edge_x, edge_y)
        if edge_len > 1e-3:
            nx = edge_y / edge_len
            ny = -edge_x / edge_len
            if nx * (top_mid.x() - center.x()) + ny * (top_mid.y() - center.y()) < 0.0:
                nx, ny = -nx, -ny
        else:
            nx, ny = 0.0, -1.0

        rot_pt = QPointF(
            top_mid.x() + nx * self.ROTATE_STEM_PX,
            top_mid.y() + ny * self.ROTATE_STEM_PX,
        )
        margin = 8.0
        if (
            rot_pt.x() < margin
            or rot_pt.x() > self.view.width() - margin
            or rot_pt.y() < margin
            or rot_pt.y() > self.view.height() - margin
        ):
            rot_pt = QPointF(
                top_mid.x() - nx * self.ROTATE_STEM_PX,
                top_mid.y() - ny * self.ROTATE_STEM_PX,
            )
        return view_quad, top_mid, rot_pt

    def _hit_test_handle(self, view_pos: QPointF) -> Optional[str]:
        handles = self.active_layer_handles_in_view()
        if handles is None:
            return None
        view_quad, _top_mid, rot_pt = handles
        if math.hypot(view_pos.x() - rot_pt.x(), view_pos.y() - rot_pt.y()) <= self.HANDLE_RADIUS_PX + 1.5:
            return "rotate"
        for corner in view_quad:
            if math.hypot(view_pos.x() - corner.x(), view_pos.y() - corner.y()) <= self.HANDLE_RADIUS_PX:
                return "scale"
        return None

    # ---- отрисовка рамки выбранного слоя ---------------------------------
    def _paint_guides(self, painter: QPainter) -> None:
        """Нарисовать найденные направляющие привязки (служебный элемент)."""
        if not self.active_guides:
            return
        document = self.controller.document()
        if document is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        pen = QPen(QColor(255, 60, 200, 220), 1.0, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        rect = self.view.image_rect
        for guide in self.active_guides:
            if guide.axis == "x":
                point = document_to_view(rect, document.canvas_size,
                                         QPointF(guide.position, 0))
                painter.drawLine(QPointF(point.x(), rect.top()),
                                 QPointF(point.x(), rect.bottom()))
            else:
                point = document_to_view(rect, document.canvas_size,
                                         QPointF(0, guide.position))
                painter.drawLine(QPointF(rect.left(), point.y()),
                                 QPointF(rect.right(), point.y()))
        painter.restore()

    def paint_overlay(self, painter: QPainter) -> None:
        if not self._is_processing_canvas_ready() or self._is_brush_active():
            return
        # На зафиксированной композиции в режиме «Разметка» голубую рамку слоя
        # и маркер поворота скрываем; при активном режиме «Обработка» показываем.
        if not getattr(self.view, "layer_overlay_visible", True):
            return
        # Ctrl+H: рамка, углы, маркер поворота и подписи — служебные элементы.
        if not getattr(self.view, "service_elements_visible", True):
            return
        if not getattr(self.view, "show_markup_points", True):
            return
        self._paint_guides(painter)
        handles = self.active_layer_handles_in_view()
        if handles is None:
            return
        view_quad, top_mid, rot_pt = handles

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Пунктирный контур выбранного слоя.
        outline_pen = QPen(QColor(0, 190, 255, 215), 1.5, Qt.PenStyle.DashLine)
        outline_pen.setCosmetic(True)
        painter.setPen(outline_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(QPolygonF(view_quad))

        # Линия и круглый маркер поворота.
        stem_pen = QPen(QColor(0, 190, 255, 220), 1.5)
        stem_pen.setCosmetic(True)
        painter.setPen(stem_pen)
        painter.drawLine(top_mid, rot_pt)
        painter.setBrush(QColor(255, 255, 255, 235))
        painter.drawEllipse(rot_pt, 5.5, 5.5)

        # Угловые квадратные маркеры масштабирования.
        half = 4.5
        for corner in view_quad:
            painter.drawRect(
                QRectF(corner.x() - half, corner.y() - half, half * 2.0, half * 2.0)
            )
        painter.restore()

    # ---- обработка событий мыши и колеса ---------------------------------
    def eventFilter(self, obj, event) -> bool:
        if obj is not self.view or not self._is_processing_canvas_ready():
            return False

        etype = event.type()

        # 1. Панорамирование ПКМ или Пробел+ЛКМ всегда проходит в MarkupView.
        if getattr(self.view, "pan_dragging", False):
            return False
        if etype == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.RightButton:
                return False
            if event.button() == Qt.MouseButton.LeftButton and getattr(self.view, "_space_down", False):
                return False

        # 2. Кисть маски фона проходит в MarkupView без перехвата.
        if getattr(self.view, "background_brush_enabled", False):
            return False

        # 3. Кисти пластики, ретуши и резинки (когда пользователь явно включил кисть).
        if self.stroke_handler is not None:
            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                if self._is_stroke_tool_enabled():
                    if getattr(self.view, "processing_brush_cursor", None) is not None:
                        self.view._last_cursor_view_pos = QPointF(event.position())
                    if self.stroke_handler(True, event, "start"):
                        self._stroke_active = True
                        if getattr(self.view, "processing_brush_cursor", None) is not None:
                            self.view.update()
                        return True
            elif etype == QEvent.Type.MouseMove and self._stroke_active:
                cursor_moved = False
                if getattr(self.view, "processing_brush_cursor", None) is not None:
                    pos = QPointF(event.position())
                    prev = getattr(self.view, "_last_cursor_view_pos", None)
                    self.view._last_cursor_view_pos = pos
                    cursor_moved = prev is None or (prev - pos).manhattanLength() >= 1.0
                if self.stroke_handler(True, event, "move"):
                    if cursor_moved:
                        self.view.update()
                    return True
            elif (
                etype == QEvent.Type.MouseButtonRelease
                and self._stroke_active
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._stroke_active = False
                if getattr(self.view, "processing_brush_cursor", None) is not None:
                    self.view._last_cursor_view_pos = QPointF(event.position())
                self.stroke_handler(True, event, "end")
                if getattr(self.view, "processing_brush_cursor", None) is not None:
                    self.view.update()
                return True

        # 4. Колесо мыши с Alt: масштабирование (Alt+колесо) и поворот (Alt+Shift+колесо)
        # выбранного слоя. Ctrl+колесо остаётся для масштабирования просмотра.
        if etype == QEvent.Type.Wheel:
            modifiers = event.modifiers()
            if modifiers & Qt.KeyboardModifier.ControlModifier:
                return False
            if modifiers & Qt.KeyboardModifier.AltModifier:
                return self._handle_wheel_transform(event)
            return False

        # 5. Выбор и перемещение/масштабирование/поворот слоя мышью.
        if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            return self._handle_mouse_press(event)
        if etype == QEvent.Type.MouseMove:
            return self._handle_mouse_move(event)
        if etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            return self._handle_mouse_release(event)

        return False

    def _handle_mouse_press(self, event) -> bool:
        self.view._update_image_geometry()
        pos = event.position()
        doc = self.controller.document()
        if doc is None:
            return False

        doc_pt_inside = view_to_document(
            self.view.image_rect, doc.canvas_size, pos, require_inside=True
        )
        doc_pt_any = view_to_document(
            self.view.image_rect, doc.canvas_size, pos, require_inside=False
        )
        if doc_pt_any is None:
            return False

        pixel_hit = (
            self.controller.hit_test(doc_pt_inside.x(), doc_pt_inside.y())
            if doc_pt_inside is not None
            else None
        )
        active_id = self.controller.active_layer()
        handle = self._hit_test_handle(pos)

        # Если над угловым маркером активного слоя расположен более верхний
        # непрозрачный слой, приоритет отдаётся верхнему видимому слою.
        if handle is not None and active_id is not None:
            higher_layer_covers = (
                pixel_hit is not None
                and pixel_hit != active_id
                and self._layer_stack_index(doc, pixel_hit) > self._layer_stack_index(doc, active_id)
            )
            if not higher_layer_covers:
                self.view.setFocus(Qt.FocusReason.MouseFocusReason)
                self._drag_mode = handle
                self._drag_layer_id = active_id
                self._drag_start_doc = doc_pt_any
                self._drag_start_view = QPointF(pos)
                self._drag_start_geometry = dict(self.controller.layer_geometry(active_id))
                self._drag_moved = False
                self._press_pixel_hit = pixel_hit
                self._open_gesture()
                self.view.update()
                event.accept()
                return True

        if doc_pt_inside is None or pixel_hit is None:
            return False

        self.view.setFocus(Qt.FocusReason.MouseFocusReason)
        if self.controller.active_layer() != pixel_hit:
            self.controller.set_active_layer(pixel_hit)
        if self.on_layer_picked is not None:
            self.on_layer_picked(pixel_hit)

        self._drag_mode = "move"
        self._drag_layer_id = pixel_hit
        self._drag_start_doc = doc_pt_inside
        self._drag_start_view = QPointF(pos)
        self._drag_start_geometry = dict(self.controller.layer_geometry(pixel_hit))
        self._drag_moved = False
        self._press_pixel_hit = pixel_hit
        self._open_gesture()
        self.view.setCursor(Qt.CursorShape.SizeAllCursor)
        self.view.update()
        event.accept()
        return True

    def _handle_mouse_move(self, event) -> bool:
        pos = event.position()
        if self._drag_mode is None or self._drag_layer_id is None:
            # Подсказка курсора над маркерами трансформации.
            if (
                not getattr(self.view, "_space_down", False)
                and not self._is_brush_active()
            ):
                handle = self._hit_test_handle(pos)
                if handle == "rotate":
                    self.view.setCursor(Qt.CursorShape.CrossCursor)
                elif handle == "scale":
                    self.view.setCursor(Qt.CursorShape.SizeFDiagCursor)
                else:
                    self.view.setCursor(Qt.CursorShape.ArrowCursor)
            return False

        doc = self.controller.document()
        if doc is None:
            self._reset_drag()
            return False

        self.view._update_image_geometry()
        doc_pt = view_to_document(
            self.view.image_rect, doc.canvas_size, pos, require_inside=False
        )
        if doc_pt is None:
            return True

        view_delta = math.hypot(
            pos.x() - self._drag_start_view.x(),
            pos.y() - self._drag_start_view.y(),
        )
        if not self._drag_moved and view_delta < 1.5:
            return True
        self._drag_moved = True

        cx = doc.canvas_size.width() / 2.0
        cy = doc.canvas_size.height() / 2.0
        start_geom = self._drag_start_geometry

        if self._drag_mode == "move":
            ddx = doc_pt.x() - self._drag_start_doc.x()
            ddy = doc_pt.y() - self._drag_start_doc.y()
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                if abs(ddx) >= abs(ddy):
                    ddy = 0.0
                else:
                    ddx = 0.0
            ddx, ddy = self._apply_smart_guides(start_geom, ddx, ddy,
                                                event.modifiers())
            self.controller.set_geometry(
                dx=start_geom["dx"] + ddx,
                dy=start_geom["dy"] + ddy,
                layer_id=self._drag_layer_id,
            )
        elif self._drag_mode == "scale":
            pivot_x = cx + start_geom["dx"]
            pivot_y = cy + start_geom["dy"]
            r0 = max(4.0, math.hypot(
                self._drag_start_doc.x() - pivot_x,
                self._drag_start_doc.y() - pivot_y,
            ))
            r1 = max(0.5, math.hypot(doc_pt.x() - pivot_x, doc_pt.y() - pivot_y))
            new_scale = max(SCALE_MIN, min(SCALE_MAX, start_geom["scale"] * (r1 / r0)))
            self.controller.set_geometry(
                scale=new_scale,
                layer_id=self._drag_layer_id,
            )
        elif self._drag_mode == "rotate":
            pivot_x = cx + start_geom["dx"]
            pivot_y = cy + start_geom["dy"]
            a0 = math.degrees(math.atan2(
                self._drag_start_doc.y() - pivot_y,
                self._drag_start_doc.x() - pivot_x,
            ))
            a1 = math.degrees(math.atan2(
                doc_pt.y() - pivot_y,
                doc_pt.x() - pivot_x,
            ))
            new_rot = ((start_geom["rotation"] + (a1 - a0) + 180.0) % 360.0) - 180.0
            self.controller.set_geometry(
                rotation=new_rot,
                layer_id=self._drag_layer_id,
            )

        self.view.update()
        event.accept()
        return True

    def _document_scale(self) -> float:
        """Сколько экранных пикселей приходится на пиксель документа."""
        width = self.view.pixmap.width()
        if width <= 0 or self.view.image_rect.width() <= 0:
            return 0.0
        return self.view.image_rect.width() / float(width)

    def _cached_guide_targets(self, document):
        """Ориентиры привязки с кэшем на время жеста (аудит §12.2.8).

        Подпись включает состав слоёв и их геометрию/видимость. Пока
        пользователь тянет только активный слой, подпись не меняется и
        повторный обход всех слоёв не выполняется.
        """
        signature = tuple(
            smart_guides.layer_signature(layer)
            for layer in document.layers
            if layer.layer_id != self._drag_layer_id
        )
        if (self._guide_targets_cache is not None
                and self._guide_targets_signature == signature):
            return self._guide_targets_cache
        self._guide_targets_signature = signature
        self._guide_targets_cache = smart_guides.build_targets(
            document, self._drag_layer_id)
        return self._guide_targets_cache

    def _apply_smart_guides(self, start_geom, ddx, ddy, modifiers):
        """Подвинуть предлагаемый сдвиг к ближайшему ориентиру.

        Порог задан в экранных пикселях и пересчитывается в координаты
        документа, поэтому привязка одинаково чувствительна на любом зуме
        и разрешении. Зажатый Ctrl временно отключает привязку — так её
        можно обойти, не отпуская слой.
        """
        self.active_guides = []
        if not self.snap_enabled or modifiers & Qt.KeyboardModifier.ControlModifier:
            return ddx, ddy
        document = self.controller.document()
        if document is None:
            return ddx, ddy
        scale = self._document_scale()
        if scale <= 0:
            return ddx, ddy
        threshold = max(1e-6, self.snap_threshold_px / scale)
        width = float(document.canvas_size.width())
        height = float(document.canvas_size.height())
        cx, cy = width / 2.0, height / 2.0
        half_w = width * float(start_geom.get("scale", 1.0) or 1.0) / 2.0
        half_h = height * float(start_geom.get("scale", 1.0) or 1.0) / 2.0
        center_x = cx + start_geom.get("dx", 0.0) + ddx
        center_y = cy + start_geom.get("dy", 0.0) + ddy
        import math as _math
        angle = _math.radians(float(start_geom.get("rotation", 0.0) or 0.0))
        ca, sa = _math.cos(angle), _math.sin(angle)
        xs, ys = [], []
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            x, y = sx * half_w, sy * half_h
            xs.append(center_x + x * ca - y * sa)
            ys.append(center_y + x * sa + y * ca)
        bounds = (min(xs), min(ys), max(xs), max(ys))
        targets = self._cached_guide_targets(document)
        result = smart_guides.snap(bounds, targets, threshold)
        if not result:
            return ddx, ddy
        self.active_guides = result.guides()
        offset_x, offset_y = result.offset()
        return ddx + offset_x, ddy + offset_y

    def _open_gesture(self, label="Перемещение слоя") -> None:
        """Один жест мыши — один пункт единой истории документа."""
        if self._gesture_open:
            return
        begin = getattr(self.controller, "begin_gesture", None)
        if callable(begin):
            begin(label)
            self._gesture_open = True

    def _close_gesture(self) -> None:
        if not self._gesture_open:
            return
        self._gesture_open = False
        end = getattr(self.controller, "end_gesture", None)
        if callable(end):
            end()

    def _handle_mouse_release(self, event) -> bool:
        if self._drag_mode is None:
            return False
        # Если пользователь просто щёлкнул (без перетаскивания) в точке угла,
        # где активный слой прозрачен, выбираем нижележащий непрозрачный слой.
        if (
            not self._drag_moved
            and self._drag_mode in ("scale", "rotate")
            and self._press_pixel_hit is not None
            and self._press_pixel_hit != self._drag_layer_id
        ):
            self.controller.set_active_layer(self._press_pixel_hit)
            if self.on_layer_picked is not None:
                self.on_layer_picked(self._press_pixel_hit)

        self._close_gesture()
        self.active_guides = []
        self._reset_drag()
        if not getattr(self.view, "_space_down", False):
            self.view.setCursor(Qt.CursorShape.ArrowCursor)
        self.view.update()
        event.accept()
        return True

    def _handle_wheel_transform(self, event) -> bool:
        doc = self.controller.document()
        active_id = self.controller.active_layer()
        if doc is None or active_id is None:
            return False
        self.view._update_image_geometry()
        if not self.view.image_rect.contains(event.position()):
            return False
        layer = doc.get_layer(active_id)
        if not layer.visible or layer.opacity <= 0.0 or _is_protected(layer):
            return False

        delta = event.angleDelta().y()
        steps = delta / 120.0 if delta else event.pixelDelta().y() / 40.0
        if steps == 0:
            return False

        self._open_gesture("Вращение слоя"
                           if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                           else "Масштаб слоя")
        try:
            self._apply_wheel_transform(event, active_id)
        finally:
            self._close_gesture()
        event.accept()
        return True

    def _apply_wheel_transform(self, event, active_id) -> None:
        delta = event.angleDelta().y()
        steps = delta / 120.0 if delta else event.pixelDelta().y() / 40.0
        geom = self.controller.layer_geometry(active_id)
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            new_rot = ((geom["rotation"] + steps * 2.5 + 180.0) % 360.0) - 180.0
            self.controller.set_geometry(rotation=new_rot, layer_id=active_id)
        else:
            new_scale = max(SCALE_MIN, min(SCALE_MAX, geom["scale"] * (1.06 ** steps)))
            self.controller.set_geometry(scale=new_scale, layer_id=active_id)
        self.view.update()
        event.accept()
        return True

    def _reset_drag(self) -> None:
        self._drag_mode = None
        self._drag_layer_id = None
        self._drag_moved = False
        self._press_pixel_hit = None
        # Направляющие привязки принадлежат жесту: после отпускания их нет.
        self.active_guides = []
        self._guide_targets_cache = None
        self._guide_targets_signature = None
