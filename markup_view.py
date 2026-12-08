import math
from collections import OrderedDict
from functools import lru_cache

import numpy as np

from background_brush import brush_footprint
from brush_geometry import (brush_geometry, brush_outline_segments, brush_raster_outline,
                            brush_backend)
from PySide6.QtWidgets import QWidget

from PySide6.QtGui import (
    QPixmap,
    QImage,
    QPainter,
    QPen,
    QColor,
    QPainterPath,
    QTransform,
)

from PySide6.QtCore import (
    Qt,
    QEvent,
    QPointF,
    QRectF,
    QRect,
    QSize,
    QObject,
    QRunnable,
    QThreadPool,
    QTimer,
    Signal,
)


def _path_from_segments(segments):
    path = QPainterPath()
    for x0, y0, x1, y1 in segments.tolist():
        path.moveTo(x0, y0)
        path.lineTo(x1, y1)
    return path


@lru_cache(maxsize=128)
def _brush_outline_path(diameter, softness, backend):
    # The backend is part of the cache key: OpenCV configuration can change.
    del backend
    return _path_from_segments(brush_outline_segments(diameter, softness))


class _OutlineSignals(QObject):
    finished = Signal(object, object)


class _EdgeOutlineTask(QRunnable):
    """Calculate OpenCV's reflected-border stamp without blocking the canvas."""

    def __init__(self, request, signals):
        super().__init__()
        self.request, self.signals = request, signals

    def run(self):
        width, height, x, y, diameter, softness, _ = self.request
        path = None
        try:
            left, top, stamp = brush_footprint((height, width), None, (x, y),
                                               diameter, softness)
            segments = brush_raster_outline((stamp != 0).astype(np.uint8),
                                            (x - left, y - top))
            path = _path_from_segments(segments)
        except Exception:
            pass  # Continue displaying the immediate unbounded outline on failure.
        try:
            self.signals.finished.emit(self.request, path)
        except RuntimeError:
            pass  # The view can be closed while this worker is running.


class MarkupView(QWidget):
    """Предпросмотр фотографии с рамкой кадрирования и метками глаз."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(400, 300)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.pixmap = QPixmap()
        self._next_photo_paint_trace = None
        self.rotation_angle = 0.0
        self._markup_ops = []
        self.markup_enabled = False
        self.processing_active = False
        self.composition_locked = False
        self.active_tool = "move"
        # Э5: обработчик штрихов пластики/ретуши и провайдер рамки выбранного слоя.
        self.processing_stroke_handler = None
        self._processing_stroke_active_flag = False
        self.layer_overlay_provider = None
        self.crop_rect = QRectF()
        self.image_rect = QRectF()
        self.format_width_mm = 35.0
        
        # Настройки уголка выбранного формата.
        self.corner_enabled = False
        self.corner_width_mm = 0.0
        self.corner_height_mm = 0.0
        self.corner_type = 4
        self.corner_shape = "Закруглённый срез"        
        
        self.margin_fit_applied = False        
        self.left_eye = None
        self.right_eye = None
        self.head_top = None
        self.chin = None
        self.show_markup_points = True
        # Служебный оверлей стёртых областей (альфа выбранного слоя).
        # Никогда не попадает в экспорт; Ctrl+H скрывает его вместе с
        # остальными служебными элементами.
        self.alpha_overlay = None
        # Курсор кистей Пластики/Ретуши/Резинки: (радиус в пикселях
        # изображения, мягкость 0..1) или None. Радиус задан в координатах
        # документа, поэтому при зуме контур масштабируется вместе с ним.
        self.processing_brush_cursor = None
        # Ctrl+H: показывать служебные элементы (ориентиры, маркеры, рамки,
        # подписи, направляющие, контур кисти). Экспорт от этого не зависит:
        # служебные элементы в него не входят никогда.
        self.service_elements_visible = True
        self.layer_overlay_visible = True
        self._interactive_preview_pixmap = None
        self._last_cursor_view_pos = None
        self.face_rect = None
        self.dragging = False
        self.drag_offset = QPointF()
        # Изменение размера рамки кадрирования мышью.
        self.frame_resize_handle = None
        self.frame_resize_start_rect = QRectF()
        self.frame_resize_start_pos = QPointF()
        self.frame_resize_mode = None

        # После применения формата рамка сохраняет его пропорции.
        self.crop_ratio_locked = False
        self.zoom = 1.0
        # Базовый масштаб фотографии для вписывания в рабочую область.
        self.fit_scale = None
        self.pan_offset = QPointF(0, 0)
        self.pan_start = QPointF()
        self.pan_dragging = False
        self._pan_button = None
        self._space_down = False
        self._auto_fit = True
        self._view_metrics = None

        # Настройка меток глаз и увеличения.
        self.dragging_eye = None
        self.hover_eye = None
        self.magnifier_zoom = 3
        self.magnifier_size = 300
        self.magnifier_position = QPointF(0, 15)
        self.dragging_magnifier = False
        self.magnifier_drag_offset = QPointF()
        self.double_click_callback = None

        # Ручная коррекция маски удаления фона.
        self.background_brush_enabled = False

        # Тип кисти: paint — сохранить объект, erase — удалить объект.
        self.background_brush_type = "paint"

        # Размер и мягкость кисти.
        self.background_brush_size = 30
        self.background_brush_softness = 50

        # Общая маска удаления фона. The overlay is cached at source resolution.
        self._background_mask = None
        self._background_overlay = None
        self._background_overlay_source = None
        self._background_mask_private = False

        # Состояние рисования маски мышью.
        self.background_brush_dragging = False
        self.background_brush_last_pos = None

        # Связь с обработчиком маски в главном окне.
        self.background_brush_callback = None
        self.background_brush_end_callback = None
        self._outline_signals = _OutlineSignals(self)
        self._outline_signals.finished.connect(self._edge_outline_finished)
        self._edge_outline_active = None
        self._edge_outline_requested = None
        self._edge_outline_cache = OrderedDict()

        # ---- грязные прямоугольники для коалесцированной перерисовки -----
        self._dirty_rects: list[QRect] = []
        self._repaint_timer = QTimer(self)
        self._repaint_timer.setSingleShot(True)
        self._repaint_timer.setInterval(16)  # ~60 FPS
        self._repaint_timer.timeout.connect(self._do_coalesced_repaint)

    @property
    def background_mask(self):
        # Once the private array is exposed, callers may mutate it in place.
        # Keep the original public contract by enabling mutation detection.
        if self._background_mask_private:
            if self._background_overlay is not None:
                self._background_overlay_source = self._background_mask.copy()
            self._background_mask_private = False
        return self._background_mask

    @background_mask.setter
    def background_mask(self, mask):
        self._assign_background_mask(mask, private=False)

    def set_editor_background_mask(self, mask):
        """Take ownership of an editor-only mask, updated through patches."""
        self._assign_background_mask(mask, private=True)

    def _assign_background_mask(self, mask, *, private):
        self._background_mask = mask
        self._background_overlay = None
        self._background_overlay_source = None
        self._background_mask_private = private and mask is not None

    def has_background_mask(self):
        return self._background_mask is not None

    # ---- коалесцированная перерисовка -----------------------------------
    def _schedule_repaint(self, rect: QRect | None = None) -> None:
        """Запланировать перерисовку.

        Если ``rect`` задан — накапливаем грязный прямоугольник и откладываем
        перерисовку на таймер (коалесценция до ~60 FPS). Если ``rect`` None —
        полная перерисовка всего виджета (используется при смене фото,
        зума, поворота и т.п., когда изменилось всё).
        """
        if rect is None:
            self._dirty_rects.clear()
            self._repaint_timer.stop()
            self.update()
            return
        self._dirty_rects.append(rect)
        if not self._repaint_timer.isActive():
            self._repaint_timer.start()

    def _do_coalesced_repaint(self) -> None:
        """Выполнить накопленную перерисовку по грязным прямоугольникам."""
        if not self._dirty_rects:
            return
        # Склеиваем все грязные rect в один объединённый прямоугольник,
        # чтобы не делать много отдельных update() вызовов.
        union = self._dirty_rects[0]
        for r in self._dirty_rects[1:]:
            union = union.united(r)
        self._dirty_rects.clear()
        self.update(union)

    def update_background_mask_region(self, rect, pixels):
        """Update the full-resolution mask/overlay only where pixels changed."""
        x, y, width, height = rect
        if self._background_mask is None or pixels.shape != (height, width):
            raise ValueError("Invalid background overlay patch")
        region = np.s_[y:y + height, x:x + width]
        self._background_mask[region] = pixels
        if self._background_overlay is not None:
            patch_mask = QImage(
                pixels.data, width, height, pixels.strides[0],
                QImage.Format.Format_Grayscale8,
            ).copy()
            patch_mask.invertPixels()
            patch = QImage(width, height, QImage.Format.Format_ARGB32)
            patch.fill(QColor(255, 50, 50, 110))
            patch.setAlphaChannel(patch_mask)
            painter = QPainter(self._background_overlay)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.drawImage(x, y, patch)
            painter.end()
            if self._background_overlay_source is not None:
                self._background_overlay_source[region] = pixels

    def _get_background_overlay(self):
        """Cache the exact original overlay, also detecting public mask edits."""
        mask = self._background_mask
        if mask is None:
            return None
        if (self._background_overlay is not None
                and (self._background_mask_private
                     or np.array_equal(mask, self._background_overlay_source))):
            return self._background_overlay

        mask_height, mask_width = mask.shape
        mask_image = QImage(
            mask.data, mask_width, mask_height, mask.strides[0],
            QImage.Format.Format_Grayscale8,
        ).copy()
        mask_image.invertPixels()
        overlay = QImage(mask_width, mask_height, QImage.Format.Format_ARGB32)
        overlay.fill(QColor(255, 50, 50, 110))
        overlay.setAlphaChannel(mask_image)
        self._background_overlay = overlay
        # Public arrays can change in place; private editor masks are updated
        # only by update_background_mask_region and need no full-image copy.
        self._background_overlay_source = None if self._background_mask_private else mask.copy()
        return overlay

    def set_corner(
        self,
        enabled,
        width_mm,
        height_mm,
        corner_type,
        corner_shape
    ):
        """Получает настройки уголка из выбранного формата."""

        self.corner_enabled = bool(enabled)
        self.corner_width_mm = float(width_mm or 0)
        self.corner_height_mm = float(height_mm or 0)

        if corner_type in (4, 5):
            self.corner_type = corner_type

        self.corner_shape = (
            corner_shape or "Закруглённый срез"
        )

        self.update()


    def trace_next_photo_paint(self, trace):
        """Log only the first paint after opening, not routine mouse repaints."""
        self._next_photo_paint_trace = trace

    def set_photo(self, pixmap):
        self.pixmap = pixmap

        # Новая фотография начинает независимую сессию разметки.
        # Настройки выбранного формата (пропорции и уголок) сохраняются.
        self.rotation_angle = 0.0
        self._markup_ops = []
        self.processing_active = False
        self.composition_locked = False
        self.active_tool = "move"
        self.show_markup_points = True
        # Служебный оверлей стёртых областей (альфа выбранного слоя).
        # Никогда не попадает в экспорт; Ctrl+H скрывает его вместе с
        # остальными служебными элементами.
        self.alpha_overlay = None
        # Курсор кистей Пластики/Ретуши/Резинки: (радиус в пикселях
        # изображения, мягкость 0..1) или None. Радиус задан в координатах
        # документа, поэтому при зуме контур масштабируется вместе с ним.
        self.processing_brush_cursor = None
        # Ctrl+H: показывать служебные элементы (ориентиры, маркеры, рамки,
        # подписи, направляющие, контур кисти). Экспорт от этого не зависит:
        # служебные элементы в него не входят никогда.
        self.service_elements_visible = True
        self.markup_enabled = False
        self.dragging = False
        self.drag_offset = QPointF()
        self.frame_resize_handle = None
        self.frame_resize_start_rect = QRectF()
        self.frame_resize_start_pos = QPointF()
        self.frame_resize_mode = None
        self.pan_dragging = False
        self._pan_button = None
        self._space_down = False
        self.pan_start = QPointF()
        self.dragging_eye = None
        self.hover_eye = None
        self.dragging_magnifier = False
        self.magnifier_drag_offset = QPointF()
        self.background_brush_enabled = False
        self.background_brush_dragging = False
        self.background_brush_last_pos = None
        self.background_mask = None
        self._interactive_preview_pixmap = None
        self._edge_outline_requested = None
        self._edge_outline_cache.clear()

        # Сбрасываем метки предыдущей фотографии.
        self.left_eye = None
        self.right_eye = None
        self.head_top = None
        self.chin = None
        self.face_rect = None

        # Для новой фотографии снимаем блокировку пропорций рамки.
        self.crop_ratio_locked = False
        self.margin_fit_applied = False

        # Новая фотография вписывается и центрируется независимо от старой.
        self.fit_photo()
        self.create_initial_crop()
        self.update()

    def update_photo_pixels(self, pixmap):
        # Обновляем только пиксели фотографии; координаты документа и
        # пользовательское положение области просмотра не изменяются.
        self._interactive_preview_pixmap = None
        self.pixmap = pixmap
        self._update_image_geometry()
        self.update()

    def set_interactive_preview(self, pixmap):
        """Временный уменьшенный предпросмотр без изменения координат холста."""
        self._interactive_preview_pixmap = (
            pixmap if (pixmap is not None and not pixmap.isNull()) else None
        )
        self.update()

    def eventFilter(self, obj, event):
        """Э5: перехват штрихов пластики/ретуши до штатной обработки мыши.

        Главное окно назначает processing_stroke_handler(active, event, phase);
        он возвращает True, если событие обработано как штрих обработки.
        Вне активного инструмента пластики/ретуши события проходят штатно
        (zoom/pan/разметка/кисть фона не затрагиваются).
        """
        handler = self.processing_stroke_handler
        if handler is not None and obj is self:
            etype = event.type()
            if etype == QEvent.Type.MouseButtonPress and \
                    event.button() == Qt.MouseButton.LeftButton:
                if handler(True, event, "start"):
                    self._processing_stroke_active_flag = True
                    return True
            elif etype == QEvent.Type.MouseMove and self._processing_stroke_active_flag:
                if handler(True, event, "move"):
                    return True
            elif etype == QEvent.Type.MouseButtonRelease and \
                    self._processing_stroke_active_flag and \
                    event.button() == Qt.MouseButton.LeftButton:
                self._processing_stroke_active_flag = False
                handler(True, event, "end")
                return True
        return super().eventFilter(obj, event)

    def fit_photo(self):
        """Fit and center the whole photo, without changing the crop or pixels."""
        self._auto_fit = True
        self._view_metrics = None
        self.fit_scale = None
        self.zoom = 1.0
        self.pan_offset = QPointF(0, 0)
        self._update_image_geometry()
        self.update()

    def _update_image_geometry(self):
        """Keep one transform for painting, cursor, mouse and resize handling."""
        if self.pixmap.isNull():
            self.image_rect = QRectF()
            return
        width, height = self.pixmap.width(), self.pixmap.height()
        area_width, area_height = max(1, self.width()), max(1, self.height())
        metrics = (area_width, area_height, width, height)
        new_fit = min(area_width / width, area_height / height)
        if self._auto_fit or self.fit_scale is None or self.fit_scale <= 0:
            self.fit_scale = new_fit
            if self._auto_fit:
                self.zoom = 1.0
                self.pan_offset = QPointF(0, 0)
        elif self._view_metrics != metrics:
            # A resize must not rescale or shift a user-positioned photo. Keep
            # the source-pixel scale and its top-left in viewport coordinates.
            self.zoom *= self.fit_scale / new_fit
            if self._view_metrics is not None:
                old_width, old_height = self._view_metrics[:2]
                self.pan_offset += QPointF((old_width - area_width) / 2,
                                           (old_height - area_height) / 2)
            self.fit_scale = new_fit
        self._view_metrics = metrics
        scale = self.fit_scale * self.zoom
        draw_width, draw_height = width * scale, height * scale
        self.image_rect = QRectF(
            (area_width - draw_width) / 2 + self.pan_offset.x(),
            (area_height - draw_height) / 2 + self.pan_offset.y(),
            draw_width, draw_height,
        )

    def background_brush_geometry(self):
        """The same source geometry is used by the cursor and worker."""
        if self.pixmap.isNull():
            return (0, 0)
        return brush_geometry(self.pixmap.width(), self.pixmap.height(),
                              self.background_brush_size, self.background_brush_softness)

    def background_brush_outline(self, position):
        if self.pixmap.isNull() or self.image_rect.isEmpty():
            return QRectF()
        _, support = self.background_brush_geometry()
        scale = self.image_rect.width() / self.pixmap.width()
        # The actual stamp is centered on the rounded source pixel. Include
        # half a pixel on either side so the outline bounds all affected pixels.
        image_x = round((position.x() - self.image_rect.x()) / scale)
        image_y = round((position.y() - self.image_rect.y()) / scale)
        center = QPointF(self.image_rect.x() + (image_x + 0.5) * scale,
                         self.image_rect.y() + (image_y + 0.5) * scale)
        radius = (support + 0.5) * scale
        return QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2)

    def _start_edge_outline(self, request):
        self._edge_outline_active = request
        QThreadPool.globalInstance().start(_EdgeOutlineTask(request, self._outline_signals))

    def _edge_outline_finished(self, request, path):
        if request != self._edge_outline_active:
            return
        self._edge_outline_active = None
        self._edge_outline_cache[request] = path
        self._edge_outline_cache.move_to_end(request)
        while len(self._edge_outline_cache) > 12:
            self._edge_outline_cache.popitem(last=False)
        latest = self._edge_outline_requested
        if (latest is not None and latest not in self._edge_outline_cache
                and self.background_brush_enabled):
            self._start_edge_outline(latest)
        if self.isVisible():
            self.update()

    def _outline_path_for_position(self, position, diameter):
        backend = brush_backend()
        base_path = _brush_outline_path(diameter, self.background_brush_softness, backend)
        if not self.image_rect.contains(position):
            self._edge_outline_requested = None
            return base_path
        scale = self.image_rect.width() / self.pixmap.width()
        x = round((position.x() - self.image_rect.x()) / scale)
        y = round((position.y() - self.image_rect.y()) / scale)
        radius = diameter // 2
        softness = self.background_brush_softness
        sigma = max(0.1, radius * softness / 100.0) if softness else 0.0
        reach = radius + int(math.ceil(3 * sigma)) + 3
        width, height = self.pixmap.width(), self.pixmap.height()
        if reach <= x < width - reach and reach <= y < height - reach:
            self._edge_outline_requested = None
            return base_path
        request = (width, height, x, y, diameter, softness, backend)
        self._edge_outline_requested = request
        if request in self._edge_outline_cache:
            self._edge_outline_cache.move_to_end(request)
            return self._edge_outline_cache[request] or base_path
        if self._edge_outline_active is None:
            self._start_edge_outline(request)
        # The current size is displayed immediately. Reflected image borders
        # are refined off-thread and replace it as soon as the result arrives.
        return base_path

    @staticmethod
    def apply_markup_ops(pixmap, ops):
        """Повторить геометрические операции этапа разметки поверх нового рендера."""
        if pixmap is None or pixmap.isNull() or not ops:
            return pixmap
        result = pixmap
        for op in ops:
            if not op:
                continue
            kind = op[0]
            if kind == "rotate_raw":
                transform = QTransform()
                transform.rotate(float(op[1]))
                result = result.transformed(
                    transform,
                    Qt.TransformationMode.SmoothTransformation,
                )
            elif kind == "rotate_white":
                transform = QTransform()
                transform.rotate(float(op[1]))
                transformed = result.transformed(
                    transform,
                    Qt.TransformationMode.SmoothTransformation,
                )
                rotated = QPixmap(transformed.size())
                rotated.fill(QColor("white"))
                painter = QPainter(rotated)
                painter.drawPixmap(QPointF(0, 0), transformed)
                painter.end()
                result = rotated
            elif kind == "rotate_and_pad_x":
                rotation_delta = float(op[1])
                new_width = int(op[2])
                draw_x = float(op[3])
                transform = QTransform()
                transform.rotate(rotation_delta)
                transformed = result.transformed(
                    transform,
                    Qt.TransformationMode.SmoothTransformation,
                )
                rotated = QPixmap(transformed.size())
                rotated.fill(QColor("white"))
                painter = QPainter(rotated)
                painter.drawPixmap(QPointF(0, 0), transformed)
                painter.end()
                canvas_width = max(
                    new_width,
                    int(math.ceil(draw_x + rotated.width())),
                )
                canvas = QPixmap(canvas_width, rotated.height())
                canvas.fill(QColor("white"))
                painter = QPainter(canvas)
                painter.drawPixmap(QPointF(draw_x, 0), rotated)
                painter.end()
                result = canvas
        return result

    def rotate_photo(self, angle):
        if self.pixmap.isNull():
            return
        self.rotation_angle += angle
        transform = QTransform()
        transform.rotate(self.rotation_angle)
        self.pixmap = self.pixmap.transformed(
            transform,
            Qt.TransformationMode.SmoothTransformation
        )
        self._markup_ops.append(["rotate_raw", float(self.rotation_angle)])
        self.left_eye = None
        self.right_eye = None
        self.face_rect = None
        self.create_initial_crop()
        self.update()

    def clamp_crop_inside_image(self):
        if self.pixmap.isNull() or self.crop_rect.isEmpty():
            return
        bounds = QRectF(0, 0, self.pixmap.width(), self.pixmap.height())
        crop = QRectF(self.crop_rect)
        if crop.width() <= 0 or crop.height() <= 0:
            self.create_initial_crop()
            return
        if crop.width() > bounds.width() or crop.height() > bounds.height():
            scale = min(bounds.width() / crop.width(), bounds.height() / crop.height())
            crop.setWidth(crop.width() * scale)
            crop.setHeight(crop.height() * scale)
        max_x = max(0.0, bounds.width() - crop.width())
        max_y = max(0.0, bounds.height() - crop.height())
        x = max(0.0, min(crop.x(), max_x))
        y = max(0.0, min(crop.y(), max_y))
        crop.moveTo(x, y)
        self.crop_rect = crop

    def align_eyes(self):
        """Выравнивает фотографию по центрам зрачков."""
        if (
            self.pixmap.isNull()
            or self.left_eye is None
            or self.right_eye is None
        ):
            return False

        dx = self.right_eye.x() - self.left_eye.x()
        dy = self.right_eye.y() - self.left_eye.y()

        if math.hypot(dx, dy) < 1:
            return False

        angle = math.degrees(math.atan2(dy, dx))
        if abs(angle) < 0.05:
            return True

        old_crop = QRectF(self.crop_rect)

        transform = QTransform()
        transform.rotate(-angle)

        true_matrix = QImage.trueMatrix(
            transform,
            self.pixmap.width(),
            self.pixmap.height()
        )

        transformed_pixmap = self.pixmap.transformed(
            transform,
            Qt.TransformationMode.SmoothTransformation
        )
        rotated_pixmap = QPixmap(transformed_pixmap.size())
        rotated_pixmap.fill(QColor("white"))
        painter = QPainter(rotated_pixmap)
        painter.drawPixmap(QPointF(0, 0), transformed_pixmap)
        painter.end()

        if self.left_eye is not None:
            self.left_eye = true_matrix.map(self.left_eye)
        if self.right_eye is not None:
            self.right_eye = true_matrix.map(self.right_eye)

        if self.head_top is not None:
            self.head_top = true_matrix.map(self.head_top)
        if self.chin is not None:
            self.chin = true_matrix.map(self.chin)
        if self.face_rect is not None:
            self.face_rect = true_matrix.mapRect(self.face_rect)

        crop_center = true_matrix.map(old_crop.center())
        self.crop_rect = QRectF(
            crop_center.x() - old_crop.width() / 2,
            crop_center.y() - old_crop.height() / 2,
            old_crop.width(),
            old_crop.height()
        )

        self.pixmap = rotated_pixmap
        self.rotation_angle -= angle
        self._markup_ops.append(["rotate_white", float(-angle)])

        # Кадр может выходить за пределы фотографии; не меняем его размер
        # и положение после выравнивания.
        self.update()
        return True

    def align_vertical_axis(self):
        """Выравнивает вертикальную ось и центрирует её в кадре."""
        if (
            self.pixmap.isNull()
            or self.head_top is None
            or self.chin is None
        ):
            return False

        dx = self.chin.x() - self.head_top.x()
        dy = self.chin.y() - self.head_top.y()

        if math.hypot(dx, dy) < 1:
            return False

        angle = math.degrees(math.atan2(dy, dx))
        rotation_delta = 90.0 - angle

        old_crop = QRectF(self.crop_rect)

        transform = QTransform()
        transform.rotate(rotation_delta)

        true_matrix = QImage.trueMatrix(
            transform,
            self.pixmap.width(),
            self.pixmap.height()
        )

        transformed_pixmap = self.pixmap.transformed(
            transform,
            Qt.TransformationMode.SmoothTransformation
        )
        rotated_pixmap = QPixmap(transformed_pixmap.size())
        rotated_pixmap.fill(QColor("white"))
        painter = QPainter(rotated_pixmap)
        painter.drawPixmap(QPointF(0, 0), transformed_pixmap)
        painter.end()

        # Поворачиваем все имеющиеся метки.
        if self.left_eye is not None:
            self.left_eye = true_matrix.map(self.left_eye)
        if self.right_eye is not None:
            self.right_eye = true_matrix.map(self.right_eye)
        self.head_top = true_matrix.map(self.head_top)
        self.chin = true_matrix.map(self.chin)

        if self.face_rect is not None:
            self.face_rect = true_matrix.mapRect(self.face_rect)

        # Находим середину оси макушка-подбородок.
        axis_center_x = (
            self.head_top.x() + self.chin.x()
        ) / 2

        # Центр рамки кадрирования после поворота.
        crop_center = true_matrix.map(old_crop.center())

        # Сколько нужно переместить фотографию по горизонтали.
        shift_x = crop_center.x() - axis_center_x

        # При необходимости добавляем свободное место слева.
        pad_left = max(0, math.ceil(-shift_x))

        # Итоговое положение фотографии на новом полотне.
        draw_x = pad_left + shift_x

        new_width = int(math.ceil(
            max(
                pad_left + self.pixmap.width(),
                draw_x + rotated_pixmap.width()
            )
        ))

        # Создаём новое полотно, чтобы не обрезать фотографию.
        canvas = QPixmap(new_width, rotated_pixmap.height())
        canvas.fill(QColor("white"))

        painter = QPainter(canvas)
        painter.drawPixmap(
            QPointF(draw_x, 0),
            rotated_pixmap
        )
        painter.end()

        # Перемещаем метки вместе с фотографией.
        offset = QPointF(draw_x, 0)

        if self.left_eye is not None:
            self.left_eye += offset
        if self.right_eye is not None:
            self.right_eye += offset

        self.head_top += offset
        self.chin += offset

        if self.face_rect is not None:
            self.face_rect.translate(draw_x, 0)

        # Рамка остаётся на прежнем месте относительно кадра.
        crop_center.setX(crop_center.x() + pad_left)

        self.crop_rect = QRectF(
            crop_center.x() - old_crop.width() / 2,
            crop_center.y() - old_crop.height() / 2,
            old_crop.width(),
            old_crop.height()
        )

        self.pixmap = canvas
        self.rotation_angle += rotation_delta
        self._markup_ops.append([
            "rotate_and_pad_x",
            float(rotation_delta),
            int(new_width),
            float(draw_x),
        ])

        self.update()
        return True
        
    def set_markup_enabled(self, enabled):
        self.markup_enabled = bool(enabled)
        self.update()

    def set_processing_active(self, active):
        self.processing_active = bool(active)
        self.layer_overlay_visible = bool(active)
        if not self.processing_active:
            self.alpha_overlay = None
        self.update()

    def is_processing_active(self):
        return (
            not self.markup_enabled
            and (bool(self.processing_active) or bool(self.composition_locked))
        )

    def set_tool(self, tool):
        self.active_tool = tool
        self.update()


    def set_aspect_ratio(self, width, height):
        # Сохраняем прежнюю рамку, чтобы смена формата
        # не переносила её в центр фотографии.
        old_crop = QRectF(self.crop_rect)

        if width > 0 and height > 0:
            self.format_width_mm = float(width)
            self.format_height_mm = float(height)
            self.aspect_ratio = self.format_width_mm / self.format_height_mm
        else:
            self.format_width_mm = 35.0
            self.format_height_mm = 45.0
            self.aspect_ratio = 35 / 45

        self.margin_fit_applied = False

        # Если фотографии нет, сохраняем только пропорции формата.
        if self.pixmap.isNull():
            self.crop_rect = QRectF()
            self.crop_ratio_locked = True
            self.update()
            return

        image_width = self.pixmap.width()
        image_height = self.pixmap.height()

        # Если прежней рамки нет, создаём начальную.
        if old_crop.isNull() or old_crop.width() <= 0 or old_crop.height() <= 0:
            self.create_initial_crop()
            self.crop_ratio_locked = True
            self.update()
            return

        # Сохраняем прежний центр рамки.
        center = old_crop.center()

        # Вписываем новые пропорции в прежние габариты рамки.
        new_width = old_crop.width()
        new_height = new_width / self.aspect_ratio

        if new_height > old_crop.height():
            new_height = old_crop.height()
            new_width = new_height * self.aspect_ratio

        # Сохраняем размер и центр рамки относительно старой композиции.
        # Рамка может выходить за края изображения.
        x = center.x() - new_width / 2
        y = center.y() - new_height / 2

        self.crop_rect = QRectF(x, y, new_width, new_height)

        # После выбора формата пропорции рамки зафиксированы.
        self.crop_ratio_locked = True

        self.update()


    def create_initial_crop(self):
        if self.pixmap.isNull():
            self.crop_rect = QRectF()
            return
        if not hasattr(self, "aspect_ratio"):
            self.aspect_ratio = 35 / 45
        image_width = self.pixmap.width()
        image_height = self.pixmap.height()
        crop_height = image_height * 0.78
        crop_width = crop_height * self.aspect_ratio
        if crop_width > image_width * 0.9:
            crop_width = image_width * 0.9
            crop_height = crop_width / self.aspect_ratio
        x = (image_width - crop_width) / 2
        y = (image_height - crop_height) / 2
        self.crop_rect = QRectF(x, y, crop_width, crop_height)

    def reset_marks(self):
        self.left_eye = None
        self.right_eye = None
        self.head_top = None
        self.chin = None
        self.face_rect = None
        self.update()

    def resizeEvent(self, event):
        if hasattr(self, "pixmap"):
            self._update_image_geometry()
        self.update()
        super().resizeEvent(event)


    def draw_format_corner(self, painter, frame):
        """Рисует белый уголок выбранного формата в заданном прямоугольнике."""
        if not (
            self.corner_enabled
            and self.corner_type in (4, 5)
            and self.corner_width_mm > 0
            and self.corner_height_mm > 0
            and self.format_width_mm > 0
            and self.format_height_mm > 0
        ):
            return

        corner_w = frame.width() * self.corner_width_mm / self.format_width_mm
        corner_h = frame.height() * self.corner_height_mm / self.format_height_mm
        corner_x = frame.left() if self.corner_type == 4 else frame.right()
        corner_y = frame.bottom()

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#FFFFFF"))

        corner_path = QPainterPath()
        if self.corner_shape == "Закруглённый срез":
            arc_rect = QRectF(
                corner_x - corner_w,
                corner_y - corner_h,
                corner_w * 2,
                corner_h * 2
            )
            if self.corner_type == 4:
                corner_path.moveTo(corner_x, corner_y)
                corner_path.lineTo(corner_x + corner_w, corner_y)
                corner_path.arcTo(arc_rect, 0, 90)
            else:
                corner_path.moveTo(corner_x, corner_y)
                corner_path.lineTo(corner_x, corner_y - corner_h)
                corner_path.arcTo(arc_rect, 90, 90)
        elif self.corner_type == 4:
            corner_path.moveTo(corner_x, corner_y)
            corner_path.lineTo(corner_x + corner_w, corner_y)
            corner_path.lineTo(corner_x, corner_y - corner_h)
        else:
            corner_path.moveTo(corner_x, corner_y)
            corner_path.lineTo(corner_x - corner_w, corner_y)
            corner_path.lineTo(corner_x, corner_y - corner_h)

        corner_path.closeSubpath()
        painter.drawPath(corner_path)
        painter.restore()

    def _service_visible(self) -> bool:
        return bool(self.service_elements_visible and self.show_markup_points)

    def set_service_elements_visible(self, visible: bool) -> None:
        """Ctrl+H: скрыть/показать служебные элементы отображения.

        Состояние документа, разметка, кадрирование и экспорт не меняются:
        скрывается только отрисовка ориентиров, маркеров, рамок, подписей и
        направляющих. Возвращает фактическое состояние после переключения.
        """
        self.service_elements_visible = bool(visible)
        self.update()
        return self.service_elements_visible

    def toggle_service_elements(self) -> bool:
        return self.set_service_elements_visible(not self.service_elements_visible)

    def _paint_processing_brush_cursor(self, painter, target):
        """Контур кисти Пластики/Ретуши/Резинки под курсором.

        Радиус задан в пикселях изображения, поэтому контур масштабируется
        вместе с зумом и не зависит от разрешения фотографии. Внутренний
        круг показывает зону полного действия, внешний — радиус с растушёвкой:
        по ним видно, насколько мягкий край у кисти. Контур — служебный
        элемент: он рисуется только на экране и никогда не попадает в экспорт.
        """
        radius, softness = self.processing_brush_cursor
        center = self._last_cursor_view_pos
        if radius is None or radius <= 0 or center is None:
            return
        scale = target.width() / max(1, self.pixmap.width())
        outer = radius * scale
        inner = max(0.0, radius * (1.0 - float(softness))) * scale
        painter.save()
        painter.setClipRect(target)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Двойной контур: тёмная подложка + светлая линия — видно на любом фото.
        for color, width in ((QColor(0, 0, 0, 170), 3.0),
                             (QColor(255, 255, 255), 1.2)):
            pen = QPen(color, width)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawEllipse(center, outer, outer)
            if inner > 0.75:
                dashed = QPen(color, max(1.0, width - 0.4))
                dashed.setCosmetic(True)
                dashed.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(dashed)
                painter.drawEllipse(center, inner, inner)
        painter.restore()

    def _paint_alpha_overlay(self, painter, target):
        """Показать полупрозрачные/стёртые области оранжевой штриховкой.

        Оверлей читает только альфу выбранного слоя: полностью непрозрачные
        пиксели не закрашиваются, частично стёртые подсвечиваются, полностью
        стёртые — плотнее. Это подсказка, а не содержимое документа.
        """
        mask = self.alpha_overlay
        if mask is None or mask.isNull() or target.isEmpty():
            return
        gray = mask
        if gray.format() != QImage.Format.Format_Grayscale8:
            gray = gray.convertToFormat(QImage.Format.Format_Grayscale8)
        sw, sh = gray.width(), gray.height()
        if sw <= 0 or sh <= 0:
            return
        stride = gray.bytesPerLine()
        buffer = np.frombuffer(gray.bits(), dtype=np.uint8, count=gray.sizeInBytes())
        rows = buffer.reshape(sh, stride)[:, :sw]
        if not (rows < 250).any():
            return
        # Маска: 255 — непрозрачно, 0 — стёрто. Подсветка = инверсия альфы.
        highlight = (255 - rows).astype(np.uint8)
        rgba = np.zeros((sh, sw, 4), np.uint8)
        rgba[:, :, 0] = 255
        rgba[:, :, 1] = 140
        rgba[:, :, 2] = 0
        rgba[:, :, 3] = (highlight.astype(np.uint16) * 90 // 255).astype(np.uint8)
        overlay = QImage(rgba.data, sw, sh, rgba.strides[0],
                         QImage.Format.Format_RGBA8888).copy()
        painter.save()
        painter.setClipRect(target)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(target, overlay)
        painter.restore()

    def paintEvent(self, event):
        trace = self._next_photo_paint_trace
        self._next_photo_paint_trace = None
        if trace is None:
            return self._paint_photo_event(event, event.rect())
        with trace.stage("workspace_paint"):
            return self._paint_photo_event(event, event.rect())

    def _paint_photo_event(self, event, clip_rect: QRect | None = None):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        is_partial = clip_rect is not None and clip_rect != self.rect()
        if not is_partial:
            painter.fillRect(self.rect(), self.palette().dark())
        else:
            painter.setClipRect(clip_rect)

        if self.pixmap.isNull():
            painter.setPen(self.palette().windowText().color())
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Откройте фотографию"
            )
            return

        # The transform is shared with mouse mapping and preserved on resize.
        self._update_image_geometry()
        target = self.image_rect

        display_pixmap = (
            self._interactive_preview_pixmap
            if self._interactive_preview_pixmap is not None
            else self.pixmap
        )
        painter.drawPixmap(
            target,
            display_pixmap,
            QRectF(display_pixmap.rect())
        )

        # Отображаем удалённые участки фотографии красным цветом.
        # Маска содержит прозрачность: 255 — оставить, 0 — удалить.
        if (
            self._background_mask is not None
            and self.background_brush_enabled
        ):
            painter.drawImage(target, self._get_background_overlay())

        # Outline the same full-resolution, feathered footprint that the
        # worker applies, scaled through the current photo transform.
        if self.background_brush_enabled and not self._space_down:
            cursor_pos = QPointF(self.mapFromGlobal(self.cursor().pos()))
            diameter, _ = self.background_brush_geometry()
            scale = target.width() / self.pixmap.width()
            image_x = round((cursor_pos.x() - target.x()) / scale)
            image_y = round((cursor_pos.y() - target.y()) / scale)
            path = self._outline_path_for_position(cursor_pos, diameter)
            painter.save()
            painter.setClipRect(target)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            pen = QPen(QColor(255, 255, 255), 1)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.translate(target.x() + image_x * scale, target.y() + image_y * scale)
            painter.scale(scale, scale)
            painter.drawPath(path)
            painter.restore()
        else:
            self._edge_outline_requested = None

        processing_ready = self.is_processing_active()
        if (processing_ready and self.processing_brush_cursor is not None
                and not self._space_down and self._service_visible()
                and self._last_cursor_view_pos is not None):
            self._paint_processing_brush_cursor(painter, target)

        if (processing_ready and self.alpha_overlay is not None
                and self._service_visible()):
            self._paint_alpha_overlay(painter, target)

        if processing_ready and self.layer_overlay_provider is not None:
            self.layer_overlay_provider(painter)

        if not self.markup_enabled or self.crop_rect.isEmpty():
            return

        scale_x = target.width() / self.pixmap.width()
        scale_y = target.height() / self.pixmap.height()

        frame = QRectF(
            target.x() + self.crop_rect.x() * scale_x,
            target.y() + self.crop_rect.y() * scale_y,
            self.crop_rect.width() * scale_x,
            self.crop_rect.height() * scale_y
        )

        if not self._service_visible():
            # Ctrl+H: чистое изображение без затемнения, рамки, уголка и
            # ориентиров. Инструменты продолжают работать на тех же
            # координатах — скрыто только отображение.
            return

        path = QPainterPath()
        path.addRect(target)

        hole = QPainterPath()
        hole.addRect(frame)

        painter.fillPath(
            path.subtracted(hole),
            QColor(0, 0, 0, 145)
        )

        # Уголок формата рисуется тем же методом, что и в рабочей копии.
        self.draw_format_corner(painter, frame)

        painter.setPen(QPen(QColor(80, 255, 120), 2))
        painter.drawRect(frame)

        if self._service_visible():

            painter.setPen(
                QPen(
                    QColor(255, 255, 255, 150),
                    1,
                    Qt.PenStyle.DashLine
                )
            )

            painter.drawLine(
                QPointF(frame.center().x(), frame.top()),
                QPointF(frame.center().x(), frame.bottom())
            )

            painter.drawLine(
                QPointF(frame.left(), frame.center().y()),
                QPointF(frame.right(), frame.center().y())
            )

            if self.left_eye is not None and self.right_eye is not None:
                left_x = self.image_rect.x() + self.left_eye.x() * scale_x
                left_y = self.image_rect.y() + self.left_eye.y() * scale_y
                right_x = self.image_rect.x() + self.right_eye.x() * scale_x
                right_y = self.image_rect.y() + self.right_eye.y() * scale_y

                painter.setPen(
                    QPen(
                        QColor(255, 220, 0, 220),
                        2,
                        Qt.PenStyle.DashLine
                    )
                )

                painter.drawLine(
                    QPointF(left_x, left_y),
                    QPointF(right_x, right_y)
                )

            self.draw_eye_marker(
                painter, self.left_eye, scale_x, scale_y, "1"
            )

            self.draw_eye_marker(
                painter, self.right_eye, scale_x, scale_y, "2"
            )

            if self.head_top is not None and self.chin is not None:
                top_pos = QPointF(
                    self.image_rect.x() + self.head_top.x() * scale_x,
                    self.image_rect.y() + self.head_top.y() * scale_y
                )

                chin_pos = QPointF(
                    self.image_rect.x() + self.chin.x() * scale_x,
                    self.image_rect.y() + self.chin.y() * scale_y
                )

                painter.setPen(
                    QPen(
                        QColor(0, 220, 255, 230),
                        2,
                        Qt.PenStyle.DashLine
                    )
                )

                painter.drawLine(top_pos, chin_pos)

                painter.setPen(
                    QPen(
                        QColor(0, 220, 255, 190),
                        1,
                        Qt.PenStyle.DashLine
                    )
                )

                painter.drawLine(
                    QPointF(self.image_rect.left(), top_pos.y()),
                    QPointF(self.image_rect.right(), top_pos.y())
                )

                painter.drawLine(
                    QPointF(self.image_rect.left(), chin_pos.y()),
                    QPointF(self.image_rect.right(), chin_pos.y())
                )

            for point, label in (
                (self.head_top, "В"),
                (self.chin, "Пд")
            ):
                if point is not None:
                    marker = QPointF(
                        self.image_rect.x() + point.x() * scale_x,
                        self.image_rect.y() + point.y() * scale_y
                    )

                    painter.setPen(QPen(QColor(0, 220, 255), 2))
                    painter.setBrush(QColor(0, 80, 100, 210))
                    painter.drawEllipse(marker, 8, 8)

                    painter.setPen(QColor(255, 255, 255))
                    painter.drawText(
                        marker + QPointF(11, -8),
                        label
                    )

        if self.hover_eye is not None:
            eye_point = (
                self.left_eye
                if self.hover_eye == "left_eye"
                else self.right_eye
            )

            if eye_point is not None:
                source_size = self.magnifier_size / self.magnifier_zoom

                source_rect = QRectF(
                    eye_point.x() - source_size / 2,
                    eye_point.y() - source_size / 2,
                    source_size,
                    source_size
                )

                source_rect = source_rect.intersected(
                    QRectF(self.pixmap.rect())
                )

                magnifier_size = self.magnifier_size

                magnifier_rect = QRectF(
                    self.magnifier_position.x(),
                    self.magnifier_position.y(),
                    magnifier_size,
                    magnifier_size
                )

                painter.save()

                clip_path = QPainterPath()
                clip_path.addEllipse(magnifier_rect)
                painter.setClipPath(clip_path)

                painter.fillRect(
                    magnifier_rect,
                    QColor(30, 30, 30)
                )

                painter.drawPixmap(
                    magnifier_rect,
                    self.pixmap,
                    source_rect
                )

                painter.setPen(QPen(QColor(255, 60, 60), 1))

                painter.drawLine(
                    magnifier_rect.center().x() - 12,
                    magnifier_rect.center().y(),
                    magnifier_rect.center().x() + 12,
                    magnifier_rect.center().y()
                )

                painter.drawLine(
                    magnifier_rect.center().x(),
                    magnifier_rect.center().y() - 12,
                    magnifier_rect.center().x(),
                    magnifier_rect.center().y() + 12
                )

                painter.restore()

                painter.setPen(QPen(QColor(255, 255, 255), 2))
                painter.drawEllipse(magnifier_rect)

                painter.setPen(QColor(255, 255, 255))

                painter.drawText(
                    QRectF(
                        magnifier_rect.x(),
                        magnifier_rect.bottom() + 5,
                        220,
                        22
                    ),
                    Qt.AlignmentFlag.AlignLeft,
                    f"X: {eye_point.x():.1f}  Y: {eye_point.y():.1f}  ×{self.magnifier_zoom}"
                )


    def draw_eye_marker(self, painter, point, scale_x, scale_y, label):
        if point is None:
            return
        x = self.image_rect.x() + point.x() * scale_x
        y = self.image_rect.y() + point.y() * scale_y
        painter.setPen(QPen(QColor(255, 220, 0), 2))
        painter.setBrush(QColor(255, 220, 0, 70))
        painter.drawEllipse(QPointF(x, y), 7, 7)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(
            QPointF(x + 9, y - 5),
            label
        )

    # Определяем, на какую часть рамки наведён курсор.
    def get_frame_resize_handle(self, pos):
        if self.crop_rect.isEmpty() or self.image_rect.isEmpty():
            return None

        scale_x = self.image_rect.width() / self.pixmap.width()
        scale_y = self.image_rect.height() / self.pixmap.height()

        frame = QRectF(
            self.image_rect.x() + self.crop_rect.x() * scale_x,
            self.image_rect.y() + self.crop_rect.y() * scale_y,
            self.crop_rect.width() * scale_x,
            self.crop_rect.height() * scale_y
        )

        # Размер зоны захвата углов и сторон в экранных пикселях.
        handle_size = 12

        left = abs(pos.x() - frame.left()) <= handle_size
        right = abs(pos.x() - frame.right()) <= handle_size
        top = abs(pos.y() - frame.top()) <= handle_size
        bottom = abs(pos.y() - frame.bottom()) <= handle_size

        # Сначала проверяем углы.
        if left and top:
            return "top_left"
        if right and top:
            return "top_right"
        if left and bottom:
            return "bottom_left"
        if right and bottom:
            return "bottom_right"

        # Затем стороны.
        if left and frame.top() <= pos.y() <= frame.bottom():
            return "left"
        if right and frame.top() <= pos.y() <= frame.bottom():
            return "right"
        if top and frame.left() <= pos.x() <= frame.right():
            return "top"
        if bottom and frame.left() <= pos.x() <= frame.right():
            return "bottom"

        return None

    def set_space_pan(self, active):
        self._space_down = bool(active)
        if self.pan_dragging:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._space_down:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor if self.background_brush_enabled
                           else Qt.CursorShape.ArrowCursor)
        self._apply_processing_cursor_shape()
        self.update()

    def _apply_processing_cursor_shape(self):
        """Спрятать системный курсор, когда рисуется собственный контур.

        Иначе стрелка «висит» внутри контура кисти и мешает оценить размер.
        Вне изображения контур не виден, поэтому там возвращается обычный
        курсор — иначе пользователь потеряет точку наведения.
        """
        if self.processing_brush_cursor is None:
            return
        if self._space_down or self.pan_dragging:
            return
        inside = self.image_rect.contains(self._last_cursor_view_pos) \
            if self._last_cursor_view_pos is not None else False
        self.setCursor(Qt.CursorShape.BlankCursor if inside
                       else Qt.CursorShape.CrossCursor)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.modifiers() & (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                | Qt.KeyboardModifier.MetaModifier):
            if not event.isAutoRepeat():
                self.set_space_pan(True)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and self._space_down:
            if not event.isAutoRepeat():
                self.set_space_pan(False)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        if self._space_down and not self.pan_dragging:
            self.set_space_pan(False)
        super().focusOutEvent(event)

    def _brush_position(self, pos):
        self._update_image_geometry()
        brush_x = max(self.image_rect.left(), min(pos.x(), self.image_rect.right()))
        brush_y = max(self.image_rect.top(), min(pos.y(), self.image_rect.bottom()))
        scale = self.image_rect.width() / self.pixmap.width()
        return QPointF((brush_x - self.image_rect.x()) / scale,
                       (brush_y - self.image_rect.y()) / scale)

    def _send_brush_segment(self, current_pos, modifiers=Qt.KeyboardModifier.NoModifier):
        if self.background_brush_callback is not None:
            diameter, _ = self.background_brush_geometry()
            brush_type = self.background_brush_type
            # Alt временно включает противоположное действие: сохранить ↔ удалить.
            if modifiers & Qt.KeyboardModifier.AltModifier:
                brush_type = "erase" if brush_type == "paint" else "paint"
            self.background_brush_callback(
                self.background_brush_last_pos, current_pos,
                brush_type, diameter, self.background_brush_softness,
            )
        self.background_brush_last_pos = current_pos

    def mousePressEvent(self, event):
        self._update_image_geometry()
        if (not self.pixmap.isNull()
                and (event.button() == Qt.MouseButton.RightButton
                     or (event.button() == Qt.MouseButton.LeftButton and self._space_down))):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.pan_dragging = True
            self._pan_button = event.button()
            self.pan_start = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self.image_rect.contains(event.position()):
            self.setFocus(Qt.FocusReason.MouseFocusReason)

        # Ручная коррекция маски фона левой кнопкой мыши.
        # Проверяем режим кисти до ограничений режима разметки.
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.background_brush_enabled
            and not self.pixmap.isNull()
            and self.image_rect.contains(event.position())
        ):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.background_brush_dragging = True
            self.background_brush_last_pos = None
            self._send_brush_segment(
                self._brush_position(event.position()), event.modifiers()
            )
            self.update()
            event.accept()
            return

        if (
            not self.markup_enabled
            or self.composition_locked
            or self.pixmap.isNull()
        ):
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        pos = event.position()

        if self.hover_eye is not None:
            magnifier_rect = QRectF(
                self.magnifier_position.x(),
                self.magnifier_position.y(),
                self.magnifier_size,
                self.magnifier_size
            )
            if magnifier_rect.contains(pos):
                self.dragging_magnifier = True
                self.magnifier_drag_offset = (
                    pos - self.magnifier_position
                )
                return        

        if not self.image_rect.contains(pos):
            return

        scale_x = self.image_rect.width() / self.pixmap.width()
        scale_y = self.image_rect.height() / self.pixmap.height()

        for marker_name, marker_point in (
            ("left_eye", self.left_eye),
            ("right_eye", self.right_eye),
            ("head_top", self.head_top),
            ("chin", self.chin)
        ):
            if marker_point is not None:
                marker_x = self.image_rect.x() + marker_point.x() * scale_x
                marker_y = self.image_rect.y() + marker_point.y() * scale_y
                if abs(pos.x() - marker_x) < 16 and abs(pos.y() - marker_y) < 16:
                    self.dragging_eye = marker_name
                    self.hover_eye = marker_name if marker_name in ("left_eye", "right_eye") else None
                    return

        image_x = (pos.x() - self.image_rect.x()) / scale_x
        image_y = (pos.y() - self.image_rect.y()) / scale_y

        # Захват угла или стороны рамки для изменения её размера.
        if self.active_tool == "move":
            handle = self.get_frame_resize_handle(pos)

            if handle is not None:
                self.frame_resize_handle = handle
                self.frame_resize_start_rect = QRectF(self.crop_rect)
                self.frame_resize_start_pos = QPointF(image_x, image_y)

                modifiers = event.modifiers()
                alt_pressed = bool(
                    modifiers & Qt.KeyboardModifier.AltModifier
                )
                shift_pressed = bool(
                    modifiers & Qt.KeyboardModifier.ShiftModifier
                )

                self.frame_resize_mode = (
                    "center_proportional"
                    if alt_pressed and shift_pressed
                    else "free"
                )

                return

        # Установка левого глаза.
        # После щелчка автоматически возвращаемся к перемещению рамки.
        if self.active_tool == "left_eye":
            if self.crop_rect.contains(image_x, image_y):
                self.left_eye = QPointF(image_x, image_y)
                self.update()
                self.set_tool("move")
            return

        # Установка правого глаза.
        if self.active_tool == "right_eye":
            if self.crop_rect.contains(image_x, image_y):
                self.right_eye = QPointF(image_x, image_y)
                self.update()
                self.set_tool("move")
            return

        # Установка макушки.
        # Точка может находиться за пределами рамки кадрирования.
        if self.active_tool == "head_top":
            self.head_top = QPointF(image_x, image_y)
            self.update()
            self.set_tool("move")
            return

        # Установка подбородка.
        # Точка может находиться за пределами рамки кадрирования.
        if self.active_tool == "chin":
            self.chin = QPointF(image_x, image_y)
            self.update()
            self.set_tool("move")
            return

        if self.crop_rect.contains(image_x, image_y):
            self.dragging = True
            self.drag_offset = QPointF(
                image_x - self.crop_rect.x(),
                image_y - self.crop_rect.y()
            )

            # Запоминаем исходное положение рамки для перемещения с Shift.
            self.drag_start_pos = QPointF(image_x, image_y)
            self.drag_start_rect = QRectF(self.crop_rect)
            self.drag_axis = None

    def mouseMoveEvent(self, event):
        pos = event.position()
        # Контур кисти обработки следует за курсором; перерисовываем только
        # область вокруг курсора, а не весь виджет.
        if self.processing_brush_cursor is not None:
            previous, self._last_cursor_view_pos = self._last_cursor_view_pos, QPointF(pos)
            if previous is None or (previous - pos).manhattanLength() >= 1:
                radius, _ = self.processing_brush_cursor
                scale = self.image_rect.width() / self.pixmap.width() if not self.pixmap.isNull() else 1.0
                widget_radius = max(1.0, radius * scale)
                r = QRectF(pos.x() - widget_radius, pos.y() - widget_radius,
                           widget_radius * 2, widget_radius * 2)
                self._schedule_repaint(r.toRect())
        # Меняем курсор в зависимости от положения относительно рамки.
        if (
            self.markup_enabled
            and not self.composition_locked
            and self.pixmap.isNull() is False
            and not self.dragging
            and self.dragging_eye is None
            and not self.pan_dragging
            and not self.background_brush_enabled
            and not self._space_down
        ):
            handle = self.get_frame_resize_handle(pos)

            cursors = {
                "top_left": Qt.CursorShape.SizeFDiagCursor,
                "bottom_right": Qt.CursorShape.SizeFDiagCursor,
                "top_right": Qt.CursorShape.SizeBDiagCursor,
                "bottom_left": Qt.CursorShape.SizeBDiagCursor,
                "left": Qt.CursorShape.SizeHorCursor,
                "right": Qt.CursorShape.SizeHorCursor,
                "top": Qt.CursorShape.SizeVerCursor,
                "bottom": Qt.CursorShape.SizeVerCursor,
            }

            if handle:
                self.setCursor(cursors[handle])
            elif self.crop_rect.contains(
                (pos.x() - self.image_rect.x())
                / (self.image_rect.width() / self.pixmap.width()),
                (pos.y() - self.image_rect.y())
                / (self.image_rect.height() / self.pixmap.height())
            ):
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)

        if self.dragging_magnifier:
            new_pos = pos - self.magnifier_drag_offset
            max_x = self.width() - self.magnifier_size
            max_y = self.height() - self.magnifier_size
            new_x = max(0, min(new_pos.x(), max_x))
            new_y = max(0, min(new_pos.y(), max_y))
            self.magnifier_position = QPointF(new_x, new_y)
            self.update()
            return

        if self.pan_dragging:
            delta = pos - self.pan_start
            self._auto_fit = False
            self.pan_offset += delta
            self.pan_start = pos
            self._update_image_geometry()
            self.update()
            return

        # Непрерывное рисование маски при движении мыши.
        if (self.background_brush_enabled and self.background_brush_dragging
                and not self.pixmap.isNull()):
            self._send_brush_segment(self._brush_position(pos), event.modifiers())
            # Перерисовываем только область контура кисти вокруг курсора.
            diameter, _ = self.background_brush_geometry()
            scale = self.image_rect.width() / self.pixmap.width()
            widget_diameter = max(1.0, diameter * scale)
            r = QRectF(pos.x() - widget_diameter / 2, pos.y() - widget_diameter / 2,
                       widget_diameter, widget_diameter)
            self._schedule_repaint(r.toRect())
            return

        if self.pixmap.isNull():
            return

        # Не прерываем перетаскивание рамки, если курсор вышел за фотографию.
        if (
            not self.image_rect.contains(pos)
            and self.frame_resize_handle is None
            and self.dragging_eye is None
        ):
            self.hover_eye = None
            self.update()
            return

        scale_x = self.image_rect.width() / self.pixmap.width()
        scale_y = self.image_rect.height() / self.pixmap.height()

        # Вычисляем свободные координаты курсора
        # относительно исходной фотографии.
        # Они могут выходить за её границы — это нужно для рамки.
        image_x = (
            pos.x() - self.image_rect.x()
        ) / scale_x

        image_y = (
            pos.y() - self.image_rect.y()
        ) / scale_y

        # Отдельно ограничиваем координаты для отметок лица и глаз.
        marker_x = max(0, min(image_x, self.pixmap.width()))
        marker_y = max(0, min(image_y, self.pixmap.height()))


        # Изменяем рамку при перетаскивании угла или стороны.
        if self.frame_resize_handle is not None:
            start = self.frame_resize_start_rect

            left = start.left()
            right = start.right()
            top = start.top()
            bottom = start.bottom()

            handle = self.frame_resize_handle
            min_size = 20

            # Определяем пропорции рамки.
            if self.crop_ratio_locked:
                ratio = self.format_width_mm / self.format_height_mm
            else:
                ratio = start.width() / max(start.height(), 0.001)

            # Alt + Shift: пропорциональное изменение относительно центра.
            if self.frame_resize_mode == "center_proportional":
                center = start.center()

                if handle in ("left", "right"):
                    new_width = abs(image_x - center.x()) * 2
                    new_height = new_width / ratio

                elif handle in ("top", "bottom"):
                    new_height = abs(image_y - center.y()) * 2
                    new_width = new_height * ratio

                else:
                    new_width = abs(image_x - center.x()) * 2
                    new_height = abs(image_y - center.y()) * 2

                    if new_width / max(new_height, 0.001) > ratio:
                        new_height = new_width / ratio
                    else:
                        new_width = new_height * ratio

                new_width = max(min_size, new_width)
                new_height = new_width / ratio

                left = center.x() - new_width / 2
                right = center.x() + new_width / 2
                top = center.y() - new_height / 2
                bottom = center.y() + new_height / 2

            # Изменение с сохранением пропорций выбранного формата.
            elif self.crop_ratio_locked:

                # Перетаскивание угла.
                if handle in (
                    "top_left", "top_right",
                    "bottom_left", "bottom_right"
                ):
                    anchor_x = (
                        start.left() if "right" in handle
                        else start.right()
                    )
                    anchor_y = (
                        start.top() if "bottom" in handle
                        else start.bottom()
                    )

                    new_width = max(
                        abs(image_x - anchor_x),
                        abs(image_y - anchor_y) * ratio,
                        min_size
                    )
                    new_height = new_width / ratio

                    left = (
                        anchor_x if "right" in handle
                        else anchor_x - new_width
                    )
                    right = left + new_width

                    top = (
                        anchor_y if "bottom" in handle
                        else anchor_y - new_height
                    )
                    bottom = top + new_height

                # Левая или правая сторона.
                elif handle in ("left", "right"):
                    center_y = start.center().y()

                    anchor_x = (
                        start.right() if handle == "left"
                        else start.left()
                    )

                    new_width = max(
                        min_size,
                        abs(image_x - anchor_x)
                    )
                    new_height = new_width / ratio

                    left = (
                        anchor_x - new_width
                        if handle == "left"
                        else anchor_x
                    )
                    right = left + new_width

                    top = center_y - new_height / 2
                    bottom = center_y + new_height / 2

                # Верхняя или нижняя сторона.
                elif handle in ("top", "bottom"):
                    center_x = start.center().x()

                    anchor_y = (
                        start.bottom() if handle == "top"
                        else start.top()
                    )

                    new_height = max(
                        min_size / ratio,
                        abs(image_y - anchor_y)
                    )
                    new_width = new_height * ratio

                    top = (
                        anchor_y - new_height
                        if handle == "top"
                        else anchor_y
                    )
                    bottom = top + new_height

                    left = center_x - new_width / 2
                    right = center_x + new_width / 2

            # Свободное изменение размера без ограничений по фотографии.
            else:
                if "left" in handle:
                    left = min(
                        image_x,
                        start.right() - min_size
                    )

                if "right" in handle:
                    right = max(
                        image_x,
                        start.left() + min_size
                    )

                if "top" in handle:
                    top = min(
                        image_y,
                        start.bottom() - min_size
                    )

                if "bottom" in handle:
                    bottom = max(
                        image_y,
                        start.top() + min_size
                    )

            # Сохраняем новую геометрию рамки.
            self.crop_rect = QRectF(
                left,
                top,
                right - left,
                bottom - top
            )

            self.margin_fit_applied = False
            self.update()
            return

        if self.dragging_eye is not None and not self.composition_locked:
            image_x = marker_x
            image_y = marker_y
            if self.dragging_eye == "left_eye":
                self.left_eye = QPointF(image_x, image_y)
            elif self.dragging_eye == "right_eye":
                self.right_eye = QPointF(image_x, image_y)
            elif self.dragging_eye == "head_top":
                self.head_top = QPointF(image_x, image_y)
            elif self.dragging_eye == "chin":
                self.chin = QPointF(image_x, image_y)
            self.update()
            return

        self.hover_eye = None
        for eye_name, eye_point in (
            ("left_eye", self.left_eye),
            ("right_eye", self.right_eye)
        ):
            if eye_point is not None:
                eye_x = self.image_rect.x() + eye_point.x() * scale_x
                eye_y = self.image_rect.y() + eye_point.y() * scale_y
                if abs(pos.x() - eye_x) < 16 and abs(pos.y() - eye_y) < 16:
                    self.hover_eye = eye_name
                    break

        if not self.dragging or self.composition_locked:
            self.update()
            return

        new_x = image_x - self.drag_offset.x()
        new_y = image_y - self.drag_offset.y()

        # Shift ограничивает перемещение рамки одной осью.
        modifiers = event.modifiers()
        shift_pressed = bool(
            modifiers & Qt.KeyboardModifier.ShiftModifier
        )

        if shift_pressed:
            dx = image_x - self.drag_start_pos.x()
            dy = image_y - self.drag_start_pos.y()

            # Определяем направление по первому заметному движению.
            if self.drag_axis is None and max(abs(dx), abs(dy)) >= 3:
                self.drag_axis = "horizontal" if abs(dx) >= abs(dy) else "vertical"

            if self.drag_axis == "horizontal":
                new_y = self.drag_start_rect.y()
            elif self.drag_axis == "vertical":
                new_x = self.drag_start_rect.x()
        else:
            self.drag_axis = None

        # Разрешаем свободно перемещать рамку,
        # в том числе за пределы исходной фотографии.
        self.crop_rect.moveTo(new_x, new_y)
        self.margin_fit_applied = False
        self.update()

    def mouseReleaseEvent(self, event):
        if self.pan_dragging and event.button() == self._pan_button:
            # Account for a final release position even without a move event.
            delta = event.position() - self.pan_start
            if not delta.isNull():
                self._auto_fit = False
                self.pan_offset += delta
                self._update_image_geometry()
            self.pan_dragging = False
            self._pan_button = None
            self.set_space_pan(self._space_down)
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            self.dragging = False
            if self.background_brush_dragging:
                if not self.pixmap.isNull():
                    current = self._brush_position(event.position())
                    if current != self.background_brush_last_pos:
                        self._send_brush_segment(current, event.modifiers())
                self.background_brush_dragging = False
                self.background_brush_last_pos = None
                if self.background_brush_end_callback is not None:
                    self.background_brush_end_callback()
            self.dragging_eye = None
            self.dragging_magnifier = False
            self.frame_resize_handle = None
            self.frame_resize_mode = None
        self.update()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if self.pixmap.isNull():
                event.ignore()
                return
            self._update_image_geometry()
            delta = event.angleDelta().y()
            steps = delta / 120.0 if delta else event.pixelDelta().y() / 40.0
            if steps == 0:
                event.ignore()
                return
            old_zoom = self.zoom
            new_zoom = old_zoom * (1.15 ** steps)
            # A viewport resize can put the relative zoom outside the normal
            # limits while preserving the same absolute scale. Never jump it
            # back to a limit on the next wheel event.
            new_zoom = max(min(0.25, old_zoom), min(max(8.0, old_zoom), new_zoom))
            if new_zoom != old_zoom:
                cursor = event.position()
                center = QPointF(
                    self.width() / 2,
                    self.height() / 2
                )
                self.pan_offset = (
                    cursor - center
                    - (cursor - center - self.pan_offset)
                    * (new_zoom / old_zoom)
                )
                self.zoom = new_zoom
                self._auto_fit = False
                self._update_image_geometry()
                self.update()
            event.accept()
            return

        if self.hover_eye is None:
            event.ignore()
            return

        if event.angleDelta().y() > 0:
            self.magnifier_zoom = min(10, self.magnifier_zoom + 1)
        else:
            self.magnifier_zoom = max(2, self.magnifier_zoom - 1)
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.double_click_callback is not None
            and self.markup_enabled
            and not self.composition_locked
        ):
            self.double_click_callback()
            return
        self.fit_photo()
