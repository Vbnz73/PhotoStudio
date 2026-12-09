"""Контроллер обработки: слои, геометрия, сессии проявки, пластики и ретуши.

Положение, масштаб, поворот (geometry), видимость и непрозрачность каждого слоя
хранятся непосредственно в состоянии PhotoDocument (не только во временном
отображении), поэтому они сохраняются независимо от:
  - переключения между пятью разделами;
  - скрытия и повторного показа слоя;
  - изменения параметров проявки, пластики, ретуши;
  - принятия или отмены предварительного просмотра проявки;
  - изменения цвета или параметров фона и пересборки композиции.

Сессия предварительного просмотра (_pending) хранит только неподтверждённые
параметры обработки (develop, warp, retouch). «Принять» фиксирует их в
metadata слоёв документа (базовое изображение неизменно); «Отменить»
отбрасывает только неподтверждённый предпросмотр обработки, не затрагивая
геометрию слоёв, видимость, маски и настройки фона.

Модуль cv2-free (PySide6 + numpy через движки), тестируется headless.
"""

from copy import deepcopy
import logging
import sys
import threading
from typing import Dict, List, Optional, Tuple

import numpy as np
from PySide6.QtCore import QObject, QPointF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPainter

from develop_engine import apply_develop, is_neutral_develop, neutral_develop
from document_history import (
    LABELS,
    DocumentHistory,
    DocumentSnapshotStep,
    RecipePatchStep,
    RecipeReplaceStep,
    WarpDeltaStep,
)
from layer_interaction import geometry_transform, hit_test_layer
from layer_recipe import (
    RECIPE_KEY,
    SCALE_MAX,
    SCALE_MIN,
    apply_recipe,
    default_recipe,
    is_neutral_geometry,
    is_neutral_retouch,
    neutral_geometry,
    recipe_fingerprint,
)
from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer
from tool_compat import (
    BACKGROUND_ROLE,
    CLOTHING_ROLE,
    PROTECTED_ROLES,
    SECTION_BACKGROUND,
    SECTION_CLOTHING,
    SECTION_DEVELOP,
    SECTION_ERASER,
    SECTION_RETOUCH,
    SECTION_WARP,
    SECTIONS,
    SUBJECT_ROLE,
    default_layer_id,
    incompatibility_reason as _incompatibility_reason,
    is_tool_compatible,
    layer_kind,
    layer_role,
    sections_for_layer,
)
from tool_compat import is_protected as _is_protected
from warp_engine import (
    WarpBackendError,
    _affected_region as _warp_affected_region,
    empty_warp,
    is_neutral_warp,
    warp_source_coords,
)

_LOG = logging.getLogger(__name__)


def is_protected(layer) -> bool:
    """Служебный слой (защищён от редактирования)."""
    return _is_protected(layer)


def _mask_view(mask: QImage) -> Tuple[QImage, np.ndarray]:
    """Read-only NumPy-представление grayscale-маски без лишнего копирования."""
    gray = (
        mask
        if mask.format() == QImage.Format.Format_Grayscale8
        else mask.convertToFormat(QImage.Format.Format_Grayscale8)
    )
    height, width = gray.height(), gray.width()
    buffer = np.frombuffer(
        gray.constBits(), dtype=np.uint8, count=gray.sizeInBytes()
    )
    return gray, buffer.reshape(height, gray.bytesPerLine())[:, :width]


def _image_alpha_view(image: QImage) -> Tuple[Optional[QImage], Optional[np.ndarray]]:
    """Read-only NumPy-представление альфа-канала базового изображения слоя."""
    if not image.hasAlphaChannel():
        return None, None
    fmt = image.format()
    if fmt in (
        QImage.Format.Format_RGBA8888,
        QImage.Format.Format_RGBA8888_Premultiplied,
    ):
        owner = image
        alpha_offset = 3
    elif fmt in (
        QImage.Format.Format_ARGB32,
        QImage.Format.Format_ARGB32_Premultiplied,
    ):
        owner = image
        alpha_offset = 3 if sys.byteorder == "little" else 0
    else:
        owner = image.convertToFormat(QImage.Format.Format_RGBA8888)
        alpha_offset = 3
    height, width = owner.height(), owner.width()
    buffer = np.frombuffer(
        owner.constBits(), dtype=np.uint8, count=owner.sizeInBytes()
    )
    rows = buffer.reshape(height, owner.bytesPerLine())
    return owner, rows[:, alpha_offset:width * 4:4]


def _mask_array(mask) -> np.ndarray:
    """Прочитать grayscale-маску QImage как массив (копию) NumPy."""
    _, view = _mask_view(mask)
    return view.copy()


class ProcessingController(QObject):
    """Управляет единым выбором слоя, его геометрией и сессиями обработки."""

    INTERACTIVE_PREVIEW_MAX_SIDE = 1280
    INTERACTIVE_SETTLE_MS = 120

    preview_changed = Signal(QImage)
    interactive_preview_changed = Signal(QImage)
    _interactive_render_ready = Signal(int, int, object)
    _full_preview_render_ready = Signal(int, object, object)
    state_changed = Signal()
    committed = Signal()
    history_changed = Signal()
    warp_error = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._document: Optional[PhotoDocument] = None
        self._renderer = CompositeRenderer()
        self._preview: Optional[PhotoDocument] = None
        self._preview_doc_key = None
        self._preview_stale = False
        self._last_preview_key: Optional[Tuple[int, int, str]] = None
        self._pending: Dict[str, Dict] = {}
        self._active_layer: Optional[str] = None
        self._active_section: str = "develop"
        self._active_tool: Optional[str] = None
        self._before_after: bool = False
        # Единая история документа: одна на документ, общая для всех разделов.
        self._eraser_mode = "erase"
        self._eraser_ceilings: Dict[Tuple[str, str], np.ndarray] = {}
        self._history = DocumentHistory(self)
        self._history.add_listener(self._on_history_changed)
        self._gesture_depth = 0
        # Один объект points-полилинии на весь жест mouse press→release.
        # Draft изменяется в preview и фиксируется одной записью при отпускании.
        self._warp_open = False
        self._warp_draft = None
        self._reported_warp_errors = set()
        self._suppress_history_preview = 0
        # Интерактивный уменьшенный предпросмотр для ползунков проявки:
        # один слот (коалесценция без очереди) + номер поколения (отсев устаревших).
        self._interactive_active = False
        self._interactive_kind = "develop"
        self._interactive_dirty = False
        # Номер запроса меняется на каждом движении кисти.
        # Поколение жизненного цикла меняется только при отмене или смене документа.
        # Новые события не должны обрывать текущий расчёт.
        self._interactive_gen = 0
        self._interactive_request_id = 0
        self._interactive_lock = threading.Lock()
        self._interactive_cond = threading.Condition(self._interactive_lock)
        self._interactive_pending_task = None
        self._interactive_busy = False
        self._interactive_closing = False
        self._interactive_thread: Optional[threading.Thread] = None
        self._interactive_proxy_cache: Dict[str, tuple] = {}
        # Кэш масштабированных мазков: во время жеста пересчитывается только
        # изменяемая последняя полилиния, предыдущие завершённые пути переиспользуются.
        self._warp_proxy_stroke_cache: Dict[Tuple[str, float, float], tuple] = {}
        self._interactive_render_ready.connect(
            self._on_interactive_render_ready,
            Qt.ConnectionType.QueuedConnection,
        )
        self._full_render_generation = 0
        self._full_render_lock = threading.Lock()
        self._full_render_cond = threading.Condition(self._full_render_lock)
        self._full_render_pending = None
        self._full_render_busy = False
        self._full_render_closing = False
        self._full_render_thread: Optional[threading.Thread] = None
        self._full_preview_render_ready.connect(
            self._on_full_preview_render_ready,
            Qt.ConnectionType.QueuedConnection,
        )
        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.setInterval(self.INTERACTIVE_SETTLE_MS)
        self._settle_timer.timeout.connect(self._flush_interactive_to_full)
        self._warp_preview_last_submit = 0.0
        self._warp_preview_timer = QTimer(self)
        self._warp_preview_timer.setSingleShot(True)
        self._warp_preview_timer.timeout.connect(self._submit_interactive_preview)

    def _report_warp_error(self, error: WarpBackendError) -> None:
        message = str(error)
        if message in self._reported_warp_errors:
            return
        self._reported_warp_errors.add(message)
        _LOG.error("GEGL Warp unavailable or failed: %s", message)
        try:
            self.warp_error.emit(message)
        except RuntimeError:
            pass

    def _map_warp_source_coords(self, *args):
        try:
            return warp_source_coords(*args)
        except WarpBackendError as exc:
            self._report_warp_error(exc)
            return None

    # ---- интерактивный предпросмотр проявки ------------------------------
    def begin_interactive_preview(self, kind: str = "develop") -> None:
        """Начать интерактивный предпросмотр в фоне (ползунок или пластика)."""
        self._interactive_kind = str(kind or "develop")
        self._interactive_active = True
        self._settle_timer.stop()

    def end_interactive_preview(self) -> None:
        """Завершить перетаскивание и выполнить точный полноразмерный пересчёт."""
        self._interactive_active = False
        self._interactive_kind = "develop"
        self._settle_timer.stop()
        if self._interactive_dirty:
            self._flush_interactive_to_full()

    def cancel_interactive_preview(self, *, clear_cache: bool = False) -> None:
        """Отменить ожидающий интерактивный предпросмотр и отбросить устаревшие кадры."""
        self._settle_timer.stop()
        self._warp_preview_timer.stop()
        self._interactive_dirty = False
        self._interactive_kind = "develop"
        with self._interactive_cond:
            self._interactive_gen += 1
            self._interactive_pending_task = None
            if clear_cache:
                self._interactive_proxy_cache.clear()
                self._warp_proxy_stroke_cache.clear()

    def wait_for_interactive_preview(self, timeout: float = 5.0) -> bool:
        """Дождаться завершения текущего фонового кадра предпросмотра (для тестов)."""
        with self._interactive_cond:
            if self._interactive_thread is None:
                return True
            import time
            deadline = time.monotonic() + float(timeout)
            while self._interactive_pending_task is not None or self._interactive_busy:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._interactive_cond.wait(remaining)
            return True

    def shutdown_preview_worker(self, timeout: float = 2.0) -> None:
        """Корректно остановить фоновый поток интерактивного предпросмотра."""
        self._settle_timer.stop()
        self._warp_preview_timer.stop()
        self._interactive_active = False
        self._interactive_dirty = False
        with self._interactive_cond:
            self._interactive_gen += 1
            self._interactive_pending_task = None
            self._interactive_closing = True
            self._interactive_proxy_cache.clear()
            thread = self._interactive_thread
            self._interactive_cond.notify_all()
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        with self._interactive_cond:
            if self._interactive_thread is thread and (thread is None or not thread.is_alive()):
                self._interactive_thread = None
        with self._full_render_cond:
            self._full_render_generation += 1
            self._full_render_pending = None
            self._full_render_closing = True
            full_thread = self._full_render_thread
            self._full_render_cond.notify_all()
        if full_thread is not None and full_thread.is_alive():
            full_thread.join(timeout=timeout)
        with self._full_render_cond:
            if self._full_render_thread is full_thread and (
                full_thread is None or not full_thread.is_alive()
            ):
                self._full_render_thread = None

    def _is_interactive_gen_current(self, gen: int) -> bool:
        with self._interactive_lock:
            return (not self._interactive_closing) and (gen == self._interactive_gen)

    def _compute_proxy_size(self, canvas_size: QSize) -> QSize:
        width = max(1, int(canvas_size.width()))
        height = max(1, int(canvas_size.height()))
        max_side = max(width, height)
        if max_side <= self.INTERACTIVE_PREVIEW_MAX_SIDE:
            return QSize(width, height)
        scale = self.INTERACTIVE_PREVIEW_MAX_SIDE / float(max_side)
        return QSize(max(1, int(round(width * scale))), max(1, int(round(height * scale))))

    def _submit_interactive_preview(self) -> None:
        if self._document is None or self._before_after:
            return
        if self._interactive_kind == "warp":
            # GEGL replays a complete stroke graph. Coalesce mouse events and
            # cap proxy graph rebuilds at 20 fps; the worker always snapshots
            # the latest complete points list, while the final render is exact.
            import time
            now = time.monotonic()
            remaining = 0.05 - (now - self._warp_preview_last_submit)
            if remaining > 0:
                self._warp_preview_timer.start(max(1, int(remaining * 1000)))
                return
            self._warp_preview_last_submit = now
        proxy_size = self._compute_proxy_size(self._document.canvas_size)
        scale_x = proxy_size.width() / float(self._document.canvas_size.width())
        scale_y = proxy_size.height() / float(self._document.canvas_size.height())
        layer_specs = []
        for layer in self._document.layers:
            if not layer.visible or layer.opacity <= 0:
                continue
            lid = layer.layer_id
            committed = layer._metadata.get(RECIPE_KEY)
            use_proxy_warp = (
                self._interactive_kind == "warp"
                and lid == self._active_layer
            )
            if lid in self._pending:
                # Во время пластики не копируем весь рецепт: его поля только
                # читаются предпросмотром, а список мазков обслуживает отдельный кэш.
                effective = (
                    dict(self._pending[lid])
                    if use_proxy_warp else deepcopy(self._pending[lid])
                )
                effective["geometry"] = self._committed_geometry(lid)
            else:
                effective = (
                    dict(committed)
                    if committed and use_proxy_warp
                    else deepcopy(committed) if committed else None
                )
            pre_recipe = None
            dev_params = None
            proxy_recipe = None
            if effective:
                dev = effective.get("develop")
                if dev and not is_neutral_develop(dev):
                    dev_params = dict(dev)
                geom = effective.get("geometry")
                warp = effective.get("warp")
                retouch = effective.get("retouch")
                if use_proxy_warp:
                    # Геометрию оставляем в полноразмерной базе, а пластику
                    # и ретушь активного слоя считаем уже на уменьшенной копии.
                    base_recipe = {
                        key: value for key, value in effective.items()
                        if key not in ("develop", "warp", "retouch")
                    }
                    proxy_recipe = self._scale_interactive_recipe_cached(
                        lid, warp, retouch, scale_x, scale_y
                    )
                    if not is_neutral_geometry(geom):
                        pre_recipe = base_recipe
                elif not (
                    is_neutral_geometry(geom)
                    and is_neutral_warp(warp)
                    and is_neutral_retouch(retouch)
                ):
                    pre_recipe = {
                        key: value for key, value in effective.items() if key != "develop"
                    }
            pre_key = recipe_fingerprint(pre_recipe) if pre_recipe else ""
            # QImage использует атомарный счётчик ссылок (CoW), поэтому
            # поверхностная копия выполняется за O(1) и не блокирует GUI-поток.
            layer_specs.append((
                lid,
                float(layer.opacity),
                layer._image.cacheKey(),
                layer._mask.cacheKey(),
                QImage(layer._image),
                QImage(layer._mask),
                pre_recipe,
                pre_key,
                dev_params,
                proxy_recipe,
            ))
        with self._interactive_cond:
            if self._interactive_closing:
                return
            self._interactive_request_id += 1
            request_id = self._interactive_request_id
            # Один расчёт в работе + один последний ожидающий запрос.
            # Lifecycle generation не меняем: текущий расчёт должен завершиться,
            # иначе частые события будут бесконечно обнулять предпросмотр.
            gen = self._interactive_gen
            self._interactive_pending_task = (gen, request_id, proxy_size, layer_specs)
            if self._interactive_thread is None or not self._interactive_thread.is_alive():
                thread = threading.Thread(
                    target=self._interactive_worker_loop,
                    name="photostudio-develop-preview",
                    daemon=True,
                )
                self._interactive_thread = thread
                thread.start()
            self._interactive_cond.notify()

    def _scale_interactive_recipe_cached(
        self, layer_id: str, warp, retouch, scale_x: float, scale_y: float
    ):
        """Масштабировать завершённый префикс и обновляемую точку текущего пути."""
        result = {}
        if not is_neutral_warp(warp):
            source_strokes = warp.get("strokes", ())
            key = (str(layer_id), float(scale_x), float(scale_y))
            cached_source, cached_count, cached_scaled = self._warp_proxy_stroke_cache.get(
                key, (None, 0, [])
            )
            if cached_source is source_strokes and len(source_strokes) >= cached_count:
                # Completed paths are immutable; only the current final path
                # changes on mouseMove, so retain the scaled prefix and rebuild it.
                preserve = min(cached_count, len(source_strokes))
                if preserve == len(source_strokes) and preserve:
                    preserve -= 1
                cached_scaled = list(cached_scaled[:preserve])
            else:
                preserve = 0
                cached_scaled = []
            scale_radius = max(0.001, (float(scale_x) * float(scale_y)) ** 0.5)
            for stroke in source_strokes[preserve:]:
                scaled_stroke = deepcopy(stroke)
                scaled_stroke["points"] = [
                    [float(pt[0]) * scale_x, float(pt[1]) * scale_y]
                    for pt in stroke["points"]
                ]
                scaled_stroke["radius"] = max(1.0, float(stroke.get("radius", 1.0)) * scale_radius)
                cached_scaled.append(scaled_stroke)
            self._warp_proxy_stroke_cache[key] = (
                source_strokes, len(source_strokes), cached_scaled
            )
            # Снимок списка отделён от кэша; элементы не изменяются рендерером.
            scaled_warp = {
                "strokes": list(cached_scaled),
                "protection": [
                    {
                        "x": float(point["x"]) * scale_x,
                        "y": float(point["y"]) * scale_y,
                        "radius": max(1.0, float(point.get("radius", 1.0)) * scale_radius),
                    }
                    for point in warp.get("protection", ())
                ],
            }
            result["warp"] = scaled_warp
        if not is_neutral_retouch(retouch):
            # Ретушь пока оставляем на проверенном пути без изменения поведения.
            scaled_retouch = deepcopy(retouch)
            scale_radius = max(0.001, (float(scale_x) * float(scale_y)) ** 0.5)
            for stroke in scaled_retouch.get("strokes", ()):
                stroke["x"] = float(stroke["x"]) * scale_x
                stroke["y"] = float(stroke["y"]) * scale_y
                stroke["radius"] = max(1.0, float(stroke.get("radius", 1.0)) * scale_radius)
            result["retouch"] = scaled_retouch
        return result or None

    @staticmethod
    def _scale_interactive_recipe(warp, retouch, scale_x: float, scale_y: float):
        """Перевести координаты штрихов на уменьшенную копию холста."""
        scale_radius = max(0.001, (float(scale_x) * float(scale_y)) ** 0.5)
        result = {}
        if not is_neutral_warp(warp):
            scaled_warp = deepcopy(warp)
            for stroke in scaled_warp.get("strokes", ()):
                stroke["points"] = [
                    [float(pt[0]) * scale_x, float(pt[1]) * scale_y]
                    for pt in stroke["points"]
                ]
                stroke["radius"] = max(1.0, float(stroke.get("radius", 1.0)) * scale_radius)
            for point in scaled_warp.get("protection", ()):
                point["x"] = float(point["x"]) * scale_x
                point["y"] = float(point["y"]) * scale_y
                point["radius"] = max(1.0, float(point.get("radius", 1.0)) * scale_radius)
            result["warp"] = scaled_warp
        if not is_neutral_retouch(retouch):
            scaled_retouch = deepcopy(retouch)
            for stroke in scaled_retouch.get("strokes", ()):
                stroke["x"] = float(stroke["x"]) * scale_x
                stroke["y"] = float(stroke["y"]) * scale_y
                stroke["radius"] = max(1.0, float(stroke.get("radius", 1.0)) * scale_radius)
            result["retouch"] = scaled_retouch
        return result or None

    def _interactive_worker_loop(self) -> None:
        while True:
            with self._interactive_cond:
                while self._interactive_pending_task is None and not self._interactive_closing:
                    self._interactive_cond.wait()
                if self._interactive_closing:
                    return
                task = self._interactive_pending_task
                self._interactive_pending_task = None
                self._interactive_busy = True
            try:
                gen, request_id, proxy_size, layer_specs = task
                image = self._render_interactive_task(gen, proxy_size, layer_specs)
                with self._interactive_cond:
                    # Показываем завершившийся кадр текущего жизненного цикла,
                    # даже если во время его расчёта уже накопился следующий
                    # запрос. Worker последовательно покажет этот кадр, затем
                    # последний ожидающий; отбрасывать каждый кадр при частом
                    # движении мыши означало бы полностью лишить кисть preview.
                    is_current_lifecycle = (
                        not self._interactive_closing
                        and gen == self._interactive_gen
                    )
                if image is not None and is_current_lifecycle:
                    try:
                        self._interactive_render_ready.emit(gen, request_id, image)
                    except RuntimeError:
                        return
            except WarpBackendError as exc:
                self._report_warp_error(exc)
            except Exception:
                _LOG.exception("Interactive image preview failed")
            finally:
                with self._interactive_cond:
                    # Если во время рендера пришёл новый запрос, worker остаёт
                    # busy и сразу забирает последний ожидающий task.
                    self._interactive_busy = self._interactive_pending_task is not None
                    self._interactive_cond.notify_all()

    def _render_interactive_task(
        self, gen: int, proxy_size: QSize, layer_specs: list
    ) -> Optional[QImage]:
        pw, ph = proxy_size.width(), proxy_size.height()
        result = QImage(proxy_size, QImage.Format.Format_ARGB32_Premultiplied)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        try:
            for (
                lid,
                opacity,
                img_key,
                mask_key,
                raw_img,
                raw_mask,
                pre_recipe,
                pre_key,
                dev_params,
                proxy_recipe,
            ) in layer_specs:
                if not self._is_interactive_gen_current(gen):
                    return None
                cache_key = (img_key, mask_key, pre_key, pw, ph)
                with self._interactive_lock:
                    cached = self._interactive_proxy_cache.get(lid)
                if cached is not None and cached[0] == cache_key:
                    base_img = cached[1]
                else:
                    if pre_recipe is None:
                        small_img = raw_img
                        if small_img.size() != proxy_size:
                            small_img = small_img.scaled(
                                proxy_size,
                                Qt.AspectRatioMode.IgnoreAspectRatio,
                                Qt.TransformationMode.SmoothTransformation,
                            )
                        small_mask = raw_mask
                        if small_mask.size() != proxy_size:
                            small_mask = small_mask.scaled(
                                proxy_size,
                                Qt.AspectRatioMode.IgnoreAspectRatio,
                                Qt.TransformationMode.SmoothTransformation,
                            )
                        base_img = CompositeRenderer._masked_image(small_img, small_mask)
                    else:
                        masked_full = CompositeRenderer._masked_image(raw_img, raw_mask)
                        pre_full = apply_recipe(
                            masked_full, pre_recipe, warp_diagnostic=False
                        )
                        if pre_full.size() != proxy_size:
                            base_img = pre_full.scaled(
                                proxy_size,
                                Qt.AspectRatioMode.IgnoreAspectRatio,
                                Qt.TransformationMode.SmoothTransformation,
                            )
                        else:
                            base_img = pre_full
                    if not self._is_interactive_gen_current(gen):
                        return None
                    with self._interactive_lock:
                        if not self._interactive_closing:
                            self._interactive_proxy_cache[lid] = (cache_key, base_img)
                if proxy_recipe:
                    processed = apply_recipe(
                        base_img, proxy_recipe, warp_diagnostic=False
                    )
                else:
                    processed = base_img
                if dev_params:
                    processed = apply_develop(processed, dev_params)
                if not self._is_interactive_gen_current(gen):
                    return None
                premul = processed.convertToFormat(
                    QImage.Format.Format_ARGB32_Premultiplied
                )
                painter.setOpacity(opacity)
                painter.drawImage(0, 0, premul)
        finally:
            painter.end()
        return result

    def _on_interactive_render_ready(self, gen: int, request_id: int, image) -> None:
        # request_id может отставать от последнего запроса: готовый кадр
        # того же жизненного цикла всё равно полезен для отображения.
        # Отмена/смена документа меняет gen и по-прежнему отсекает stale-кадры.
        if (
            gen != self._interactive_gen
            or self._document is None
            or self._before_after
            or not self._interactive_dirty
            or image is None
        ):
            return
        self._last_preview_key = None
        self.interactive_preview_changed.emit(image)

    def _submit_full_preview_render(self) -> None:
        if self._document is None:
            return
        source = self.current_source_document()
        if source is None:
            return
        key = self._preview_key()
        if key is not None and key == self._last_preview_key:
            return
        snapshot = source.copy()
        with self._full_render_cond:
            if self._full_render_closing:
                return
            self._full_render_generation += 1
            generation = self._full_render_generation
            self._full_render_pending = (generation, key, snapshot)
            if self._full_render_thread is None or not self._full_render_thread.is_alive():
                self._full_render_thread = threading.Thread(
                    target=self._full_preview_worker_loop,
                    name="photostudio-full-preview",
                    daemon=True,
                )
                self._full_render_thread.start()
            self._full_render_cond.notify()

    def _full_preview_worker_loop(self) -> None:
        while True:
            with self._full_render_cond:
                while self._full_render_pending is None and not self._full_render_closing:
                    self._full_render_cond.wait()
                if self._full_render_closing:
                    return
                task = self._full_render_pending
                self._full_render_pending = None
                self._full_render_busy = True
            try:
                generation, key, snapshot = task
                image = CompositeRenderer().render(snapshot)
                with self._full_render_cond:
                    is_latest = (
                        not self._full_render_closing
                        and generation == self._full_render_generation
                        and self._full_render_pending is None
                    )
                if image is not None and is_latest:
                    try:
                        self._full_preview_render_ready.emit(generation, key, image)
                    except RuntimeError:
                        return
            except WarpBackendError as exc:
                self._report_warp_error(exc)
            except Exception:
                _LOG.exception("Full-resolution preview render failed")
            finally:
                with self._full_render_cond:
                    self._full_render_busy = self._full_render_pending is not None
                    self._full_render_cond.notify_all()

    def wait_for_full_preview(self, timeout: float = 10.0) -> bool:
        with self._full_render_cond:
            if self._full_render_thread is None:
                return True
            import time
            deadline = time.monotonic() + float(timeout)
            while self._full_render_pending is not None or self._full_render_busy:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._full_render_cond.wait(remaining)
            return True

    def _on_full_preview_render_ready(self, generation: int, key, image) -> None:
        if (
            generation != self._full_render_generation
            or self._document is None
            or image is None
            or key != self._preview_key()
        ):
            return
        self._last_preview_key = key
        self.preview_changed.emit(image)
        self.state_changed.emit()

    def _flush_interactive_to_full(self) -> None:
        self._settle_timer.stop()
        if self._document is None:
            self._interactive_dirty = False
            return
        self.cancel_interactive_preview(clear_cache=False)
        self._rebuild_preview()
        self._emit_preview()
        self.state_changed.emit()

    # ---- документ и состояние -------------------------------------------
    def set_document(self, document: Optional[PhotoDocument]) -> None:
        self.cancel_interactive_preview(clear_cache=True)
        self._interactive_active = False
        self._gesture_depth = 0
        self._warp_open = False
        self._warp_draft = None
        self._document = document
        self._pending = {}
        self._warp_proxy_stroke_cache.clear()
        self._eraser_ceilings.clear()
        self._preview_doc_key = None
        self._preview_stale = False
        self._last_preview_key = None
        self._before_after = False
        self._active_tool = None
        self._active_layer = self._default_layer()
        self._history.clear()
        self._rebuild_preview()
        self.state_changed.emit()
        self._emit_preview()

    def capture_session(self) -> Dict:
        """Снять снимок сессии обработки вместе с полной историей документа."""
        self.accept_pending_as_history()
        entries, index = self._history.export_state()
        return {
            "document": self._document,
            "active_layer": self._active_layer,
            "active_section": self._active_section,
            "before_after": bool(self._before_after),
            "eraser_mode": self._eraser_mode,
            "history_entries": entries,
            "history_index": index,
        }

    def restore_session(self, session: Dict, *, emit_preview: bool = True) -> None:
        """Восстановить ранее сохранённую сессию обработки без потери истории."""
        self.cancel_interactive_preview(clear_cache=True)
        self._interactive_active = False
        self._gesture_depth = 0
        self._warp_open = False
        self._warp_draft = None
        self._document = session.get("document")
        self._pending = {}
        self._preview = None
        self._preview_doc_key = None
        self._preview_stale = False
        self._last_preview_key = None
        self._active_tool = None
        self._before_after = bool(session.get("before_after", False))
        self._eraser_mode = session.get("eraser_mode", "erase")
        section = session.get("active_section", "develop")
        self._active_section = section if section in SECTIONS else "develop"
        active_layer = session.get("active_layer")
        if (
            self._document is not None
            and active_layer is not None
            and any(layer.layer_id == active_layer for layer in self._document.layers)
        ):
            self._active_layer = active_layer
        else:
            self._active_layer = self._default_layer()
        self._history.restore_state(
            session.get("history_entries", []),
            session.get("history_index", 0),
            notify=False,
        )
        self._rebuild_preview()
        self.state_changed.emit()
        self.history_changed.emit()
        if emit_preview:
            self._emit_preview()

    # ---- единая история документа ---------------------------------------
    def history(self) -> DocumentHistory:
        return self._history

    def begin_local_history_update(self) -> None:
        """Временно отключить полный пересчёт предпросмотра при уведомлениях истории."""
        self._suppress_history_preview += 1

    def end_local_history_update(self) -> None:
        if self._suppress_history_preview > 0:
            self._suppress_history_preview -= 1

    def _on_history_changed(self, _history=None) -> None:
        self._warp_proxy_stroke_cache.clear()
        if self._suppress_history_preview:
            self._preview_doc_key = None
            if not self._pending:
                self._preview = self._document
            self.state_changed.emit()
            self.history_changed.emit()
            return
        self._rebuild_preview()
        self._emit_preview()
        self.state_changed.emit()
        self.history_changed.emit()

    def undo(self) -> bool:
        """Отменить последний пункт истории документа."""
        self.cancel_interactive_preview(clear_cache=False)
        self._interactive_active = False
        had_warp_gesture = self._warp_open
        # Ctrl+Z во время рисования: открытый мазок фиксируется, а отмена
        # снимает ровно его последнюю запись; предыдущие записи не трогаются.
        # Без открытого жеста поведение не меняется.
        finished_warp = self.finish_warp_gesture_if_open()
        if had_warp_gesture and finished_warp is None:
            # Empty click/no-op consumes this shortcut; do not undo the prior
            # completed action while a user still holds the current gesture.
            return False
        if not had_warp_gesture:
            self.accept_pending_as_history()
        self.begin_local_history_update()
        try:
            changed = self._history.undo()
        finally:
            self.end_local_history_update()
        if changed:
            self._after_history_change()
        return changed

    def redo(self) -> bool:
        """Повторить отменённый пункт истории документа."""
        self.cancel_interactive_preview(clear_cache=False)
        self._interactive_active = False
        # Незаконченный мазок фиксируется до повтора; его запись сбрасывает
        # хвост повтора (хвост уже потерян при фиксации в undo), поэтому
        # повтор после фиксации мазка возврата не даёт.
        had_warp_gesture = self._warp_open
        finished_warp = self.finish_warp_gesture_if_open()
        if had_warp_gesture and finished_warp is None:
            return False
        self.begin_local_history_update()
        try:
            changed = self._history.redo()
        finally:
            self.end_local_history_update()
        if changed:
            self._after_history_change()
        return changed

    def jump_to_history(self, index: int) -> bool:
        """Перейти к любому состоянию истории (0 — исходное)."""
        self.cancel_interactive_preview(clear_cache=False)
        self._interactive_active = False
        # Незаконченный мазок фиксируется отдельной записью до перехода.
        self.accept_pending_as_history()
        self.begin_local_history_update()
        try:
            changed = self._history.jump_to(index)
        finally:
            self.end_local_history_update()
        if changed:
            self._after_history_change()
        return changed

    def _after_history_change(self) -> None:
        # Рецепт мог вернуться к прежним значениям — незавершённый
        # предпросмотр больше не соответствует документу.
        self._pending = {}
        self._preview_doc_key = None
        self._rebuild_preview()
        self._emit_preview()
        self.state_changed.emit()

    def begin_gesture(self, label: str, coalesce_key: Optional[str] = None) -> None:
        """Открыть один жест (перетаскивание, серия ползунка).

        Все изменения до ``end_gesture`` попадут в один пункт истории.
        Вложенные вызовы (например, перетаскивание, вызывающее set_geometry)
        не закрывают жест раньше времени.
        """
        # Начало любого другого жеста фиксирует незаконченный мазок пластики
        # отдельной записью — он не теряется и не сливается с соседним.
        self.finish_warp_gesture_if_open()
        if self._gesture_depth == 0:
            if self._active_layer in self._pending:
                self.accept_pending_as_history(self._active_layer)
            self._history.begin(label, coalesce_key=coalesce_key)
        self._gesture_depth += 1

    def end_gesture(self):
        if self._gesture_depth <= 0:
            return None
        self._gesture_depth -= 1
        if self._gesture_depth == 0:
            return self._history.commit()
        return None

    def begin_warp_gesture(self, label: str = "Пластика") -> None:
        """Открыть жест одного мазка пластики (одна запись истории).

        Сегменты мазка штампуются через add_warp_stroke в открытом предпросмотре,
        отпускание кнопки закрывается через end_warp_gesture. Незаконченный
        жест перед началом нового фиксируется автоматически.
        """
        self.finish_warp_gesture_if_open()
        self.begin_gesture(label)
        self._warp_open = True

    def end_warp_gesture(self):
        """Завершить жест пластики: снять прокси-кадры и записать мазок."""
        was_open = self._warp_open
        self._warp_open = False
        draft = self._warp_draft
        self._warp_draft = None
        if was_open:
            self._interactive_active = False
            self._interactive_kind = "develop"
            self.cancel_interactive_preview(clear_cache=False)
            result = None
            self.begin_local_history_update()
            try:
                if self._gesture_depth > 0:
                    if draft is None or len(draft.get("points", ())) < 2:
                        # Click/no movement is not a deformation; discard just the
                        # transient draft recipe without disturbing previous edits.
                        if self._active_layer in self._pending:
                            pending = self._pending[self._active_layer]
                            warp = pending.get("warp") or {}
                            strokes = warp.get("strokes") or []
                            if draft is not None and strokes and strokes[-1] is draft:
                                strokes.pop()
                            if not pending.get("warp", {}).get("strokes") and not pending.get("warp", {}).get("protection"):
                                pending.pop("warp", None)
                            if pending == default_recipe():
                                self._pending.pop(self._active_layer, None)
                    if self._pending:
                        self.accept_pending_as_history(self._active_layer)
                    result = self.end_gesture()
            finally:
                self.end_local_history_update()
            self._rebuild_preview()
            self._submit_full_preview_render()
            return result
        if self._active_layer in self._pending:
            return self.accept_pending_as_history(self._active_layer)
        return None

    def finish_warp_gesture_if_open(self):
        """Закрыть открытый жест и вернуть его пункт истории (None для пустого)."""
        if self._warp_open:
            return self.end_warp_gesture()
        return None

    def is_warp_gesture_open(self) -> bool:
        return bool(self._warp_open)

    def record_recipe_change(self, layer_id: str, before: Dict, after: Dict,
                             label: str = "Обработка") -> None:
        """Записать изменение рецепта слоя в общую историю."""
        if before == after:
            return
        self._history.apply(label, [RecipeReplaceStep(layer_id, before, after)])

    # ---- резинка: альфа слоя через обычную маску и общую историю -------
    def set_eraser_mode(self, mode: str) -> None:
        self._eraser_mode = "restore" if mode == "restore" else "erase"
        self.state_changed.emit()

    def eraser_mode(self) -> str:
        return getattr(self, "_eraser_mode", "erase")

    def invalidate_eraser_ceiling(self, layer_id: Optional[str] = None) -> None:
        """Сбросить запомненный потолок восстановления резинки для слоя/документа."""
        if layer_id is None or self._document is None:
            self._eraser_ceilings.clear()
            return
        self._eraser_ceilings.pop((self._document.document_id, str(layer_id)), None)

    def _doc_to_layer_transform(self, layer: PhotoLayer):
        """Обратное геометрическое преобразование документа -> локальная маска слоя."""
        recipe = layer._metadata.get(RECIPE_KEY) or {}
        geometry = recipe.get("geometry")
        if is_neutral_geometry(geometry):
            return None, 1.0
        scale = max(0.01, float(geometry.get("scale", 1.0)))
        transform = geometry_transform(self._document.canvas_size, geometry)
        inverted, invertible = transform.inverted()
        if not invertible:
            return None, 0.0
        return inverted, scale

    def _map_doc_to_layer(self, inverted, x: float, y: float) -> Tuple[float, float]:
        if inverted is None:
            return float(x), float(y)
        pt = inverted.map(QPointF(float(x) + 0.5, float(y) + 0.5))
        return pt.x() - 0.5, pt.y() - 0.5

    def _effective_warp(self, layer_id: str, layer: PhotoLayer) -> Optional[Dict]:
        """Активный рецепт пластики слоя (с учётом неподтверждённого предпросмотра)."""
        if not self._before_after and layer_id in self._pending:
            warp = self._pending[layer_id].get("warp")
        else:
            warp = (layer._metadata.get(RECIPE_KEY) or {}).get("warp")
        return None if is_neutral_warp(warp) else warp

    @staticmethod
    def _map_arrays_doc_to_layer(
        inverted, gx: np.ndarray, gy: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray]:
        if inverted is None:
            return gx, gy
        sx = gx + np.float32(0.5)
        sy = gy + np.float32(0.5)
        lx = (
            np.float32(inverted.m11()) * sx
            + np.float32(inverted.m21()) * sy
            + np.float32(inverted.m31() - 0.5)
        )
        ly = (
            np.float32(inverted.m12()) * sx
            + np.float32(inverted.m22()) * sy
            + np.float32(inverted.m32() - 0.5)
        )
        return lx, ly

    def _warped_stroke_coverage(
        self,
        doc_stroke,
        warp: Dict,
        inverted,
        scale: float,
        mask_shape: Tuple[int, int],
    ) -> Optional[Tuple[Tuple[int, int, int, int], np.ndarray]]:
        """Спроецировать мазок документа в локальную маску через инверсию пластики."""
        canvas = self._document.canvas_size
        cw, ch = canvas.width(), canvas.height()
        radius = doc_stroke.radius
        if (
            max(doc_stroke.x0, doc_stroke.x1) + radius < 0.0
            or min(doc_stroke.x0, doc_stroke.x1) - radius >= float(cw)
            or max(doc_stroke.y0, doc_stroke.y1) + radius < 0.0
            or min(doc_stroke.y0, doc_stroke.y1) - radius >= float(ch)
        ):
            return None
        doc_rect = doc_stroke.bounds(cw, ch)
        dx, dy, dw, dh = doc_rect
        yy, xx = np.mgrid[dy:dy + dh, dx:dx + dw].astype(np.float32)
        cov_doc = doc_stroke.coverage(doc_rect)
        active = cov_doc > 0.0
        if not np.any(active):
            return None

        mapped = self._map_warp_source_coords(xx, yy, warp, cw, ch)
        if mapped is None:
            return False
        src_x, src_y, moved = mapped
        if not np.any(moved & active):
            return None  # вызывающий может использовать быстрый аффинный путь

        # Оцениваем максимальный локальный шаг при сжатии пластики/масштабе,
        # чтобы адаптивный суперсэмплинг исключил 1-пиксельные «дырки».
        max_step = 1.0 / max(scale, 0.01)
        if dw > 1:
            step_x = np.hypot(np.diff(src_x, axis=1), np.diff(src_y, axis=1))
            act_x = active[:, :-1] | active[:, 1:]
            if np.any(act_x):
                max_step = max(max_step, float(step_x[act_x].max()) / max(scale, 0.01))
        if dh > 1:
            step_y = np.hypot(np.diff(src_x, axis=0), np.diff(src_y, axis=0))
            act_y = active[:-1, :] | active[1:, :]
            if np.any(act_y):
                max_step = max(max_step, float(step_y[act_y].max()) / max(scale, 0.01))
        sub = max(1, min(6, int(np.ceil(max_step * 1.25))))

        if sub == 1:
            gx = src_x[active]
            gy = src_y[active]
            cov_vals = cov_doc[active]
        else:
            ay, ax = np.nonzero(active)
            base_x = (ax.astype(np.float32) + float(dx))[:, None]
            base_y = (ay.astype(np.float32) + float(dy))[:, None]
            offs = (np.arange(sub, dtype=np.float32) + 0.5) / float(sub) - 0.5
            oy, ox = np.meshgrid(offs, offs, indexing="ij")
            sub_x = (base_x + ox.ravel()[None, :]).ravel()
            sub_y = (base_y + oy.ravel()[None, :]).ravel()
            # Пересчитываем покрытие точно в субпиксельных точках.
            ax0, ay0 = doc_stroke.x0, doc_stroke.y0
            sdx, sdy = doc_stroke.x1 - ax0, doc_stroke.y1 - ay0
            len_sq = sdx * sdx + sdy * sdy
            if len_sq <= 1e-6:
                dist = np.hypot(sub_x - ax0, sub_y - ay0)
            else:
                t = np.clip(((sub_x - ax0) * sdx + (sub_y - ay0) * sdy) / len_sq, 0.0, 1.0)
                dist = np.hypot(sub_x - (ax0 + t * sdx), sub_y - (ay0 + t * sdy))
            inner = radius * (1.0 - doc_stroke.softness)
            outer = max(radius, inner + 1e-3)
            cov_vals = np.clip((outer - dist) / max(1e-6, outer - inner), 0.0, 1.0)
            keep = cov_vals > 0.0
            if not np.any(keep):
                return None
            mapped = self._map_warp_source_coords(sub_x[keep], sub_y[keep], warp, cw, ch)
            if mapped is None:
                return False
            gx, gy, _ = mapped
            cov_vals = cov_vals[keep]

        lx, ly = self._map_arrays_doc_to_layer(inverted, gx, gy)
        mh, mw = mask_shape
        valid = (lx > -1.0) & (lx < float(mw)) & (ly > -1.0) & (ly < float(mh))
        if not np.any(valid):
            return ((0, 0, 0, 0), np.empty((0, 0), dtype=np.float32))
        lx = lx[valid]
        ly = ly[valid]
        cov_vals = cov_vals[valid]

        x0_i = np.floor(lx).astype(np.int32)
        y0_i = np.floor(ly).astype(np.int32)
        fx = lx - x0_i
        fy = ly - y0_i

        left = max(0, int(x0_i.min()))
        top = max(0, int(y0_i.min()))
        right = min(mw, int(x0_i.max()) + 2)
        bottom = min(mh, int(y0_i.max()) + 2)
        if right <= left or bottom <= top:
            return ((0, 0, 0, 0), np.empty((0, 0), dtype=np.float32))

        lw, lh = right - left, bottom - top
        cov_layer = np.zeros((lh, lw), dtype=np.float32)
        # Покрываем все 4 bilinear-соседа с ненулевым вкладом, чтобы при
        # обратной выборке WarpEngine.apply не оставался полупрозрачный ореол.
        for ox_i, wx in ((0, 1.0 - fx), (1, fx)):
            cx_i = x0_i + ox_i
            ok_x = (wx > 0.05) & (cx_i >= left) & (cx_i < right)
            if not np.any(ok_x):
                continue
            for oy_i, wy in ((0, 1.0 - fy), (1, fy)):
                cy_i = y0_i + oy_i
                ok = ok_x & (wy > 0.05) & (cy_i >= top) & (cy_i < bottom)
                if np.any(ok):
                    np.maximum.at(
                        cov_layer,
                        (cy_i[ok] - top, cx_i[ok] - left),
                        cov_vals[ok],
                    )
        return ((left, top, lw, lh), cov_layer)

    def can_erase(self, layer_id: Optional[str] = None) -> bool:
        return self.can_edit(layer_id, SECTION_ERASER)

    def erase_stroke(self, x0: float, y0: float, x1: float, y1: float,
                     radius: float, softness: float,
                     layer_id: Optional[str] = None,
                     mode: Optional[str] = None) -> bool:
        """Один мазок резинки = одна дельта маски в общей истории.

        Координаты ``(x0, y0)-(x1, y1)`` и ``radius`` заданы в пространстве
        холста документа и переводятся в локальные координаты маски слоя с
        учётом его геометрии (сдвиг, масштаб, поворот) и активной пластики
        (``warp``). Мазок изменяет только пиксели с ``image.alpha > 0`` (не
        трогает прозрачные поля вокруг PNG и не выполняет двойного умножения
        сглаженных краёв). Восстановление ограничено исходной маской слоя (не
        возвращает удалённый фон).

        Если передан ``mode`` ("erase" / "restore"), он переопределяет
        текущий режим резинки для этого мазка (используется при зажатой Alt).
        """
        from eraser_engine import (
            EraserStroke,
            apply_coverage,
            apply_stroke,
            default_ceiling,
        )
        from document_history import MaskRegionStep

        target = layer_id or self._active_layer
        if self._document is None or target is None:
            return False
        try:
            layer = self._document.get_layer(target)
        except (KeyError, ValueError):
            return False
        if not is_tool_compatible(SECTION_ERASER, layer):
            return False
        if target in self._pending and self._gesture_depth == 0:
            self.accept_pending_as_history(target)
            layer = self._document.get_layer(target)

        inverted, scale = self._doc_to_layer_transform(layer)
        if scale <= 0.0:
            return False

        _mask_owner, mask_view = _mask_view(layer._mask)
        _alpha_owner, alpha_view = _image_alpha_view(layer._image)
        ceiling = default_ceiling(self._document, target)
        if ceiling is None:
            key = (self._document.document_id, target)
            cached = self._eraser_ceilings.get(key)
            if cached is None or cached.shape != mask_view.shape:
                cached = mask_view.copy()
                self._eraser_ceilings[key] = cached
            ceiling = cached

        mode = mode if mode is not None else self.eraser_mode()
        result = None
        used_warp = False
        warp = self._effective_warp(target, layer)
        if warp is not None:
            canvas = self._document.canvas_size
            region = _warp_affected_region(
                warp.get("strokes", ()),
                warp.get("protection", ()),
                canvas.width(),
                canvas.height(),
            )
            if region is not None:
                r_left, r_top, r_right, r_bottom = region
                r_doc = max(0.5, float(radius))
                if not (
                    max(x0, x1) + r_doc < r_left
                    or min(x0, x1) - r_doc >= r_right
                    or max(y0, y1) + r_doc < r_top
                    or min(y0, y1) - r_doc >= r_bottom
                ):
                    doc_stroke = EraserStroke(
                        target, x0, y0, x1, y1, radius, softness, mode
                    )
                    projected = self._warped_stroke_coverage(
                        doc_stroke, warp, inverted, scale, mask_view.shape
                    )
                    if projected is False:
                        return False
                    if projected is not None:
                        used_warp = True
                        layer_rect, cov_layer = projected
                        result = apply_coverage(
                            mask_view,
                            layer_rect,
                            cov_layer,
                            mode,
                            ceiling=ceiling,
                            content_alpha=alpha_view,
                        )

        if not used_warp:
            lx0, ly0 = self._map_doc_to_layer(inverted, x0, y0)
            lx1, ly1 = self._map_doc_to_layer(inverted, x1, y1)
            local_radius = max(0.5, float(radius) / scale)
            stroke = EraserStroke(
                target, lx0, ly0, lx1, ly1, local_radius, softness, mode
            )
            result = apply_stroke(
                mask_view, stroke, ceiling, content_alpha=alpha_view
            )

        if result is None:
            return False

        self.cancel_interactive_preview(clear_cache=False)
        label = "Резинка (восстановление)" if mode == "restore" else "Резинка"
        step = MaskRegionStep(target, result.rect, result.before, result.after)
        self._history.apply(label, [step])
        # write_mask_region() внутри step.redo() уже синхронизировал и пересобрал _preview.
        self._emit_preview()
        if self._gesture_depth == 0:
            self.committed.emit()
        self.state_changed.emit()
        return True

    def layer_alpha_at(self, layer_id: Optional[str],
                       doc_x: int, doc_y: int) -> Optional[int]:
        """Эффективная альфа слоя в точке документа (геометрия, пластика, альфа PNG)."""
        target = layer_id or self._active_layer
        if self._document is None or target is None:
            return None
        try:
            layer = self._document.get_layer(target)
        except (KeyError, ValueError):
            return None
        canvas = self._document.canvas_size
        cw, ch = canvas.width(), canvas.height()
        cx = int(round(doc_x))
        cy = int(round(doc_y))
        if not (0 <= cx < cw and 0 <= cy < ch):
            return None
        sx, sy = float(doc_x), float(doc_y)
        warp = self._effective_warp(target, layer)
        if warp is not None:
            mapped = self._map_warp_source_coords(
                np.array([sx], dtype=np.float32),
                np.array([sy], dtype=np.float32),
                warp,
                cw,
                ch,
            )
            if mapped is None:
                return None
            wx, wy, _ = mapped
            sx, sy = float(wx[0]), float(wy[0])
        inverted, scale = self._doc_to_layer_transform(layer)
        if scale <= 0.0:
            return 0
        lx, ly = self._map_doc_to_layer(inverted, sx, sy)
        ix = int(round(lx))
        iy = int(round(ly))
        _mask_owner, mask_view = _mask_view(layer._mask)
        height, width = mask_view.shape
        if not (0 <= ix < width and 0 <= iy < height):
            return 0
        mask_value = int(mask_view[iy, ix])
        _alpha_owner, alpha_view = _image_alpha_view(layer._image)
        if alpha_view is None:
            return mask_value
        img_alpha = int(alpha_view[iy, ix])
        return (img_alpha * mask_value + 127) // 255

    # ---- протокол хоста истории (DocumentHistory -> controller) ---------
    def read_recipe(self, layer_id: str) -> Dict:
        layer = self._document.get_layer(layer_id)
        current = layer.metadata.get(RECIPE_KEY)
        return deepcopy(current) if current else default_recipe()

    def write_recipe(self, layer_id: str, recipe: Optional[Dict],
                     *, replace: bool = True) -> None:
        """Записать рецепт слоя. ``None`` — удалить переопределение."""
        if self._document is None:
            return
        if recipe is None:
            self._document.reset_layer_recipe(layer_id)
        else:
            self._document.update_layer_metadata(layer_id, {RECIPE_KEY: deepcopy(recipe)})
        if layer_id in self._pending:
            self._pending[layer_id] = deepcopy(recipe) if recipe else default_recipe()
        self._preview_doc_key = None
        self._rebuild_preview()

    def write_mask_region(self, layer_id: str, rect, pixels) -> None:
        from PySide6.QtCore import QRect
        x, y, width, height = rect
        self._document.replace_layer_mask_region(
            layer_id, QRect(int(x), int(y), int(width), int(height)), pixels
        )
        self._sync_layer_to_preview(layer_id)
        self._rebuild_preview()

    def write_image_region(self, layer_id: str, rect, pixels) -> None:
        layer = self._document.get_layer(layer_id)
        x, y, width, height = rect
        image = layer.image.copy()
        from PySide6.QtGui import QPainter
        painter = QPainter(image)
        try:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.drawImage(int(x), int(y), pixels)
        finally:
            painter.end()
        self._document.replace_layer_image(layer_id, image)
        self._sync_layer_to_preview(layer_id)
        self._rebuild_preview()

    def snapshot_layers(self):
        """Снять дешёвый copy-on-write снимок порядка и состава слоёв."""
        if self._document is None:
            return []
        return [layer._snapshot_copy() for layer in self._document.layers]

    def record_layer_structure_change(self, label: str, before_layers) -> object:
        """Записать уже выполненное добавление/удаление/замену слоя в историю."""
        if self._document is None:
            return None
        after_layers = self.snapshot_layers()
        if len(before_layers) == len(after_layers) and all(
            before.layer_id == after.layer_id
            and before.image.cacheKey() == after.image.cacheKey()
            and before.mask.cacheKey() == after.mask.cacheKey()
            and before.metadata == after.metadata
            and before.visible == after.visible
            and before.opacity == after.opacity
            for before, after in zip(before_layers, after_layers)
        ):
            return None
        self.begin_local_history_update()
        try:
            self._history.begin(label)
            self._history.record(DocumentSnapshotStep(before_layers, after_layers))
            entry = self._history.commit()
        finally:
            self.end_local_history_update()
        return entry

    def restore_layers(self, layers) -> None:
        self._document.restore_layers(layers)
        valid_ids = {layer.layer_id for layer in self._document.layers}
        self._pending = {
            layer_id: recipe for layer_id, recipe in self._pending.items()
            if layer_id in valid_ids
        }
        if self._active_layer not in valid_ids:
            self._active_layer = self._default_layer()
        self._preview_doc_key = None
        self._rebuild_preview()

    def _sync_layer_to_preview(self, layer_id: str) -> None:
        preview = self._preview
        if preview is None or preview is self._document or self._document is None:
            return
        try:
            preview.replace_layer_image(layer_id, self._document.get_layer(layer_id).image)
            preview.replace_layer_mask(layer_id, self._document.get_layer(layer_id).mask)
        except (KeyError, ValueError):
            self._preview = None
        self._preview_doc_key = None

    def document(self) -> Optional[PhotoDocument]:
        return self._document

    def renderer(self) -> CompositeRenderer:
        return self._renderer

    def current_source_document(self) -> Optional[PhotoDocument]:
        if self._document is None:
            return None
        if self._before_after or not self._pending:
            return self._document
        if (self._preview is None or self._preview_stale
                or self._preview_doc_key != (self._document.document_id, self._document.revision)
                or getattr(self, "_preview_pending_ids", None) != frozenset(self._pending)):
            self._rebuild_preview()
        return self._preview

    def current_render(self) -> QImage:
        source = self.current_source_document()
        if source is None:
            return QImage()
        try:
            return self._renderer.render(source)
        except WarpBackendError as exc:
            self._report_warp_error(exc)
            return QImage()

    def sync_from_document(self, *, emit_preview: bool = True) -> None:
        """Синхронизировать контроллер после внешних изменений PhotoDocument
        (удаление фона, цвет фона, маска кисти, импорт/удаление слоёв)
        без сброса выбранного слоя, геометрии и активного предпросмотра."""
        if self._document is None:
            return
        valid_ids = {layer.layer_id for layer in self._document.layers}
        for lid in list(self._pending.keys()):
            if lid not in valid_ids:
                del self._pending[lid]
            else:
                self._pending[lid]["geometry"] = self._committed_geometry(lid)
        if self._active_layer is not None and self._active_layer not in valid_ids:
            self._active_layer = self._default_layer()
        elif self._active_layer is None:
            self._active_layer = self._default_layer()
        self.cancel_interactive_preview(clear_cache=True)
        self._preview_doc_key = None
        self._rebuild_preview()
        self.state_changed.emit()
        if emit_preview:
            self._emit_preview()

    def refresh(self) -> None:
        """Пересобрать предпросмотр после внешних изменений документа."""
        self.sync_from_document(emit_preview=True)

    def load_recovered_document(self, document: PhotoDocument,
                                active_layer: Optional[str] = None,
                                section: Optional[str] = None) -> None:
        """Подключить восстановленный из снимка документ без правок пикселей.

        В отличие от ``set_document`` не сбрасывает раздел и активный слой:
        пользователь продолжает с того же места. История начинается заново —
        действия прошлого запуска отменить нельзя.
        """
        self.cancel_interactive_preview(clear_cache=True)
        self._interactive_active = False
        self._gesture_depth = 0
        self._warp_open = False
        self._warp_draft = None
        self._document = document
        self._pending = {}
        self._preview_doc_key = None
        self._preview_stale = False
        self._before_after = False
        self._active_tool = None
        self._history.clear()
        valid_ids = {layer.layer_id for layer in document.layers}
        self._active_layer = (active_layer if active_layer in valid_ids
                              else self._default_layer())
        if section:
            self._active_section = section
        self._rebuild_preview()
        self.state_changed.emit()
        self.history_changed.emit()

    def _default_layer(self) -> Optional[str]:
        return default_layer_id(self._document)

    def active_layer(self) -> Optional[str]:
        return self._active_layer

    def set_active_layer(self, layer_id: str) -> None:
        if self._document is None:
            return
        layer = self._document.get_layer(layer_id)
        if is_protected(layer):
            raise ValueError("Защищённый слой нельзя редактировать")
        self._active_layer = layer_id
        self.state_changed.emit()
        self._emit_preview()

    def active_section(self) -> str:
        return self._active_section

    def set_active_section(self, section: str) -> None:
        if section not in SECTIONS:
            raise ValueError(f"Неизвестный раздел: {section}")
        # Переключение вкладки во время рисования фиксирует мазок
        # отдельной записью — он не теряется и не сливается с соседним.
        self.finish_warp_gesture_if_open()
        if self._active_section != section:
            self._active_tool = None
        self._active_section = section
        self.state_changed.emit()

    def active_tool(self) -> Optional[str]:
        return self._active_tool

    def set_active_tool(self, tool: Optional[str]) -> None:
        # Смена инструмента во время рисования фиксирует незаконченный
        # мазок пластики (см. set_active_section).
        self.finish_warp_gesture_if_open()
        self._active_tool = tool
        self.state_changed.emit()

    def selectable_layers(self) -> List[PhotoLayer]:
        """Единый список пользовательских слоёв документа для всех 5 разделов."""
        if self._document is None:
            return []
        return [layer for layer in self._document.layers if not is_protected(layer)]

    def compatible_layers(self, section: Optional[str] = None) -> List[PhotoLayer]:
        """Слои, совместимые с инструментом раздела (единая матрица)."""
        section = section or self._active_section
        if self._document is None:
            return []
        return [layer for layer in self._document.layers
                if is_tool_compatible(section, layer)]

    def incompatible_layers(self, section: Optional[str] = None) -> List[PhotoLayer]:
        """Пользовательские слои, к которым инструмент раздела неприменим."""
        section = section or self._active_section
        if self._document is None:
            return []
        return [layer for layer in self._document.layers
                if not is_protected(layer) and not is_tool_compatible(section, layer)]

    def can_edit(self, layer_id: Optional[str] = None,
                 section: Optional[str] = None) -> bool:
        """Применим ли инструмент раздела к слою (для интерфейса)."""
        if self._document is None:
            return False
        target = layer_id or self._active_layer
        if target is None:
            return False
        try:
            layer = self._document.get_layer(target)
        except (KeyError, ValueError):
            return False
        return is_tool_compatible(section or self._active_section, layer)

    def incompatibility_reason(self, layer_id: Optional[str] = None,
                               section: Optional[str] = None) -> str:
        """Понятное объяснение недоступности инструмента (пусто — доступен)."""
        if self._document is None:
            return "Документ не открыт"
        target = layer_id or self._active_layer
        if target is None:
            return "Слой не выбран"
        try:
            layer = self._document.get_layer(target)
        except (KeyError, ValueError):
            return "Слой не найден"
        return _incompatibility_reason(section or self._active_section, layer)

    def sections_for_layer(self, layer_id: Optional[str] = None) -> tuple:
        """Разделы, доступные для указанного слоя."""
        if self._document is None:
            return ()
        target = layer_id or self._active_layer
        if target is None:
            return ()
        try:
            layer = self._document.get_layer(target)
        except (KeyError, ValueError):
            return ()
        return sections_for_layer(layer)

    # ---- автоматический выбор слоя мышью (hit-test) ---------------------
    def hit_test(
        self, doc_x: float, doc_y: float, alpha_threshold: int = 5
    ) -> Optional[str]:
        """Определить самый верхний видимый слой с непрозрачным пикселем в точке."""
        source = self.current_source_document()
        if source is None:
            return None
        return hit_test_layer(
            source, doc_x, doc_y,
            renderer=self._renderer,
            alpha_threshold=alpha_threshold,
        )

    def select_layer_at(
        self, doc_x: float, doc_y: float, alpha_threshold: int = 5
    ) -> Optional[str]:
        """Выбрать слой по координатам щелчка на холсте."""
        hit_id = self.hit_test(doc_x, doc_y, alpha_threshold=alpha_threshold)
        if hit_id is not None and hit_id != self._active_layer:
            self.set_active_layer(hit_id)
        return hit_id

    # ---- видимость и непрозрачность слоёв -------------------------------
    def set_layer_visible(self, layer_id: str, visible: bool) -> None:
        if self._document is None:
            return
        layer = self._document.get_layer(layer_id)
        if is_protected(layer):
            raise ValueError("Защищённый слой нельзя редактировать")
        self._document.set_layer_visible(layer_id, bool(visible))
        if self._preview is not None and self._preview is not self._document:
            self._preview.set_layer_visible(layer_id, bool(visible))
            self._preview_doc_key = (self._document.document_id, self._document.revision)
        else:
            self._rebuild_preview()
        self._emit_preview()
        self.committed.emit()
        self.state_changed.emit()

    def set_layer_opacity(self, layer_id: str, opacity: float) -> None:
        if self._document is None:
            return
        layer = self._document.get_layer(layer_id)
        if is_protected(layer):
            raise ValueError("Защищённый слой нельзя редактировать")
        self._document.set_layer_opacity(layer_id, float(opacity))
        if self._preview is not None and self._preview is not self._document:
            self._preview.set_layer_opacity(layer_id, float(opacity))
            self._preview_doc_key = (self._document.document_id, self._document.revision)
        else:
            self._rebuild_preview()
        self._emit_preview()
        self.committed.emit()
        self.state_changed.emit()

    # ---- рецепты и предпросмотр -----------------------------------------
    def _committed_recipe_or_default(self, layer_id: str) -> Dict:
        current = self._document.get_layer(layer_id).metadata.get(RECIPE_KEY)
        if current:
            recipe = deepcopy(current)
            recipe.setdefault("geometry", neutral_geometry())
            recipe.setdefault("develop", neutral_develop())
            recipe.setdefault("warp", empty_warp())
            recipe.setdefault("retouch", {"strokes": []})
            return recipe
        return default_recipe()

    def _committed_geometry(self, layer_id: str) -> Dict[str, float]:
        current = self._document.get_layer(layer_id).metadata.get(RECIPE_KEY)
        geom = neutral_geometry()
        if current and isinstance(current.get("geometry"), dict):
            for k in ("dx", "dy", "scale", "rotation"):
                if k in current["geometry"]:
                    geom[k] = float(current["geometry"][k])
        return geom

    def layer_geometry(self, layer_id: Optional[str] = None) -> Dict[str, float]:
        target = layer_id or self._active_layer
        if self._document is None or target is None:
            return neutral_geometry()
        return self._committed_geometry(target)

    def _can_apply_image_processing(self, layer_id: Optional[str]) -> bool:
        """Проявка доступна фотографии, человеку и одежде — но не фону."""
        if self._document is None or layer_id is None:
            return False
        try:
            layer = self._document.get_layer(layer_id)
        except (KeyError, ValueError):
            return False
        return is_tool_compatible(SECTION_DEVELOP, layer)

    def _ensure_pending(self, layer_id: str) -> Dict:
        if layer_id not in self._pending:
            self._pending[layer_id] = self._committed_recipe_or_default(layer_id)
        else:
            self._pending[layer_id]["geometry"] = self._committed_geometry(layer_id)
        return self._pending[layer_id]

    def pending_recipe(self, layer_id: Optional[str] = None) -> Optional[Dict]:
        layer_id = layer_id or self._active_layer
        if self._document is None or layer_id is None:
            return None
        if layer_id in self._pending:
            result = deepcopy(self._pending[layer_id])
            result["geometry"] = self._committed_geometry(layer_id)
            return result
        current = self._document.get_layer(layer_id).metadata.get(RECIPE_KEY)
        return deepcopy(current) if current else default_recipe()

    def has_pending(self, layer_id: Optional[str] = None) -> bool:
        if layer_id is not None:
            return layer_id in self._pending
        return bool(self._pending)

    def _rebuild_preview(self, *, emit: bool = False) -> None:
        """Пересобрать документ предпросмотра из подтверждённого состояния.

            # Explicit emit bypasses the unchanged-render cache.
        Флаг нужен внешним вызовам (кисть фона), которые меняют документ
        напрямую и обязаны обновить изображение, не дублируя логику показа.
        """
        # Новое состояние композиции отменяет устаревший полный рендер.
        with self._full_render_cond:
            self._full_render_generation += 1
            self._full_render_pending = None
            self._full_render_cond.notify_all()
        self._preview_stale = False
        if self._document is None:
            self._preview = None
            self._preview_doc_key = None
            return
        if not self._pending:
            self._preview = self._document
            self._preview_doc_key = None
        else:
            doc_key = (self._document.document_id, self._document.revision)
            if (
                self._preview is None
                or self._preview is self._document
                or self._preview_doc_key != doc_key
                or getattr(self, "_preview_pending_ids", None) != frozenset(self._pending)
            ):
                self._preview = self._document.copy()
                self._preview_doc_key = doc_key
                self._preview_pending_ids = frozenset(self._pending)
            for layer_id, recipe in self._pending.items():
                effective = deepcopy(recipe)
                effective["geometry"] = self._committed_geometry(layer_id)
                self._preview.update_layer_metadata(layer_id, {RECIPE_KEY: effective})
        if emit:
            # Внешний редактор маски может изменить изображение вне контроллера.
            # Explicit emit bypasses the unchanged-render cache.
            self._last_preview_key = None
            self._emit_preview()

    def _preview_key(self) -> Optional[tuple]:
        source = self.current_source_document()
        if source is None:
            return None
        size = source.canvas_size
        return (self._document.document_id, self._document.revision,
                self._active_layer, self._before_after,
                self._renderer._cache_key(source, size))

    def _emit_preview(self) -> None:
        if self._document is None:
            return
        source = self.current_source_document()
        if source is None:
            return
        key = self._preview_key()
        if key is not None and key == self._last_preview_key:
            return  # Ничего не изменилось — пропускаем рендеринг превью
        try:
            result = self._renderer.render(source)
        except WarpBackendError as exc:
            self._report_warp_error(exc)
            return
        self._last_preview_key = key
        self.preview_changed.emit(result)

    def _touch(self) -> None:
        self._warp_proxy_stroke_cache.clear()
        self.cancel_interactive_preview(clear_cache=False)
        self._rebuild_preview()
        self._emit_preview()
        self.state_changed.emit()

    # ---- проявка (Э3) ----------------------------------------------------
    def set_develop_param(
        self,
        name: str,
        value: int,
        *,
        interactive: Optional[bool] = None,
        coalesce_large: bool = False,
    ) -> None:
        """Изменить параметр проявки.

        При ``interactive=True`` (или активном жесте ползунка) либо при
        ``coalesce_large=True`` на крупном фото обновляет ``_pending``
        немедленно и запускает коалесцированный уменьшенный предпросмотр в
        фоне, не блокируя GUI-поток и не создавая очередь. Финальный
        полноразмерный пересчёт выполняется на ``end_interactive_preview()``,
        по таймеру стабилизации, на «Принять» и при экспорте.
        """
        if not self._can_apply_image_processing(self._active_layer):
            return
        had_pending = bool(self._pending)
        recipe = self._ensure_pending(self._active_layer)
        develop = recipe.setdefault("develop", neutral_develop())
        develop[name] = int(value)

        use_interactive = (
            self._interactive_active if interactive is None else bool(interactive)
        )
        canvas = self._document.canvas_size
        is_large = (
            max(canvas.width(), canvas.height()) > self.INTERACTIVE_PREVIEW_MAX_SIDE
        )
        if use_interactive or (coalesce_large and is_large):
            self._preview_stale = True
            self._interactive_dirty = True
            self._submit_interactive_preview()
            if not had_pending:
                self.state_changed.emit()
            if not self._interactive_active:
                self._settle_timer.start()
            return
        self._touch()

    def reset_develop(self) -> None:
        if not self._can_apply_image_processing(self._active_layer):
            return
        recipe = self._ensure_pending(self._active_layer)
        recipe["develop"] = neutral_develop()
        self._touch()

    # ---- принятие сессии в историю --------------------------------------
    def accept_pending_as_history(self, layer_id: Optional[str] = None) -> bool:
        """Зафиксировать предпросмотр одного слоя или всех слоёв в истории."""
        # Открытый жест пластики закрывается первым: его мазок фиксируется
        # отдельной записью до общей фиксации остальных pending-слоёв.
        self.finish_warp_gesture_if_open()
        if not self._pending:
            return False
        if layer_id is None:
            pending_items = list(self._pending.items())
        else:
            recipe = self._pending.get(layer_id)
            if recipe is None:
                return False
            pending_items = [(layer_id, recipe)]
        entries = []
        for pending_layer_id, recipe in pending_items:
            to_commit = deepcopy(recipe)
            to_commit["geometry"] = self._committed_geometry(pending_layer_id)
            before = self._document.get_layer(pending_layer_id).metadata.get(RECIPE_KEY)
            entries.append(
                self._warp_delta_step(pending_layer_id, before, to_commit)
            )
            self._document.update_layer_metadata(
                pending_layer_id, {RECIPE_KEY: to_commit}
            )
            self._pending.pop(pending_layer_id, None)
        # Подпись отражает фактическую обработку, а не случайно выбранную
        # в момент фиксации вкладку (например, пластику перед резинкой).
        used_sections = []
        for _pending_layer_id, recipe in pending_items:
            if not is_neutral_develop(recipe.get("develop")) and LABELS["develop"] not in used_sections:
                used_sections.append(LABELS["develop"])
            if not is_neutral_warp(recipe.get("warp")) and LABELS["warp"] not in used_sections:
                used_sections.append(LABELS["warp"])
            if not is_neutral_retouch(recipe.get("retouch")) and LABELS["retouch"] not in used_sections:
                used_sections.append(LABELS["retouch"])
        label = " + ".join(used_sections) or LABELS.get(self._active_section, "Обработка")
        self._history.apply(label, entries)
        self._preview_doc_key = None
        self._rebuild_preview()
        return True

    @staticmethod
    def _warp_delta_step(layer_id: str, before, after):
        """Выбор шага фиксации pending-рецепта слоя.

        Чисто-пластиковая дельта (только дозапись штрихов и защит) хранится
        компактной записью ``WarpDeltaStep`` — она не растёт с накопленным
        полем. Любая нетипичная дельта (изменение проявки/геометрии/ретуши,
        усечение, замена не-пластиковых полей) сохраняет прежний
        ``RecipeReplaceStep`` с полным состоянием «до»/«после».
        """
        base = before if before is not None else default_recipe()
        for key in set(base) | set(after):
            if key == "warp":
                continue
            if base.get(key) != after.get(key):
                return RecipeReplaceStep(layer_id, before, after)
        before_warp = base.get("warp") or {}
        after_warp = after.get("warp") or {}
        b_strokes = list(before_warp.get("strokes") or [])
        a_strokes = list(after_warp.get("strokes") or [])
        b_prot = list(before_warp.get("protection") or [])
        a_prot = list(after_warp.get("protection") or [])
        if len(a_strokes) < len(b_strokes) or len(a_prot) < len(b_prot):
            return RecipeReplaceStep(layer_id, before, after)
        if a_strokes[:len(b_strokes)] != b_strokes or a_prot[:len(b_prot)] != b_prot:
            return RecipeReplaceStep(layer_id, before, after)
        appended_strokes = a_strokes[len(b_strokes):]
        appended_prot = a_prot[len(b_prot):]
        if not appended_strokes and not appended_prot:
            # Поле пластики не изменилось — дельта бессмысленна,
            # прежний путь фиксации сохраняет поведение до Этапа 1.
            return RecipeReplaceStep(layer_id, before, after)
        return WarpDeltaStep(
            layer_id, len(b_strokes), len(b_prot),
            appended_strokes, appended_prot,
            before_recipe_exists=before is not None,
            before_had_warp=before is not None and "warp" in before,
        )

    def begin_warp_stroke(self, x, y, radius, strength) -> None:
        """Начать один полилинейный мазок; последующие события добавляют точки."""
        if not self._can_apply_image_processing(self._active_layer):
            return
        recipe = self._ensure_pending(self._active_layer)
        warp = recipe.setdefault("warp", empty_warp())
        stroke = {"points": [[float(x), float(y)]],
                  "radius": float(radius), "strength": float(strength)}
        warp.setdefault("strokes", []).append(stroke)
        self._warp_draft = stroke
        self._touch_warp_preview()

    def add_warp_point(self, x, y) -> None:
        """Добавить упорядоченную точку к текущему пользовательскому мазку."""
        stroke = self._warp_draft
        if not self._warp_open or stroke is None:
            return
        point = [float(x), float(y)]
        if not stroke["points"] or point != stroke["points"][-1]:
            stroke["points"].append(point)
            self._touch_warp_preview()

    def _touch_warp_preview(self) -> None:
        if self._interactive_active and self._interactive_kind == "warp":
            self._preview_stale = True
            self._interactive_dirty = True
            self._submit_interactive_preview()
        else:
            self._touch()

    def add_warp_stroke(self, x0, y0, x1, y1, radius, strength) -> None:
        """Compatibility entry point converting a mouse segment to one GEGL path."""
        if self._warp_open:
            if self._warp_draft is None:
                self.begin_warp_stroke(x0, y0, radius, strength)
            self.add_warp_point(x1, y1)
            return
        if not self._can_apply_image_processing(self._active_layer):
            return
        recipe = self._ensure_pending(self._active_layer)
        warp = recipe.setdefault("warp", empty_warp())
        warp.setdefault("strokes", []).append({
            "points": [[float(x0), float(y0)], [float(x1), float(y1)]],
            "radius": float(radius), "strength": float(strength),
        })
        self._touch()

    def add_warp_protection(self, x, y, radius) -> None:
        if not self._can_apply_image_processing(self._active_layer):
            return
        recipe = self._ensure_pending(self._active_layer)
        warp = recipe.setdefault("warp", empty_warp())
        warp.setdefault("protection", []).append(
            {"x": float(x), "y": float(y), "radius": float(radius)}
        )
        if self._interactive_active and self._interactive_kind == "warp":
            self._preview_stale = True
            self._interactive_dirty = True
            self._submit_interactive_preview()
            return
        self._touch()

    def reset_warp(self) -> None:
        if not self._can_apply_image_processing(self._active_layer):
            return
        recipe = self._ensure_pending(self._active_layer)
        recipe["warp"] = empty_warp()
        self._touch()

    # ---- геометрия слоя (хранится непосредственно в документе) -----------
    def set_geometry(
        self,
        dx=None,
        dy=None,
        scale=None,
        rotation=None,
        *,
        layer_id: Optional[str] = None,
    ) -> None:
        target = layer_id or self._active_layer
        if self._document is None or target is None:
            return
        layer = self._document.get_layer(target)
        if is_protected(layer):
            raise ValueError("Защищённый слой нельзя редактировать")

        if target in self._pending:
            self.accept_pending_as_history(target)
            layer = self._document.get_layer(target)

        committed = self._committed_recipe_or_default(target)
        geometry = committed.setdefault("geometry", neutral_geometry())
        if dx is not None:
            geometry["dx"] = float(dx)
        if dy is not None:
            geometry["dy"] = float(dy)
        if scale is not None:
            geometry["scale"] = min(SCALE_MAX, max(SCALE_MIN, float(scale)))
        if rotation is not None:
            geometry["rotation"] = float(rotation)

        previous_geometry = self._committed_geometry(target)
        if previous_geometry == geometry:
            return
        self._document.update_layer_metadata(target, {RECIPE_KEY: committed})
        self._history.apply(
            "Перемещение слоя",
            [RecipePatchStep(target, "geometry", previous_geometry, deepcopy(geometry))],
        )
        if target in self._pending:
            self._pending[target]["geometry"] = deepcopy(geometry)
        if self._preview is not None and self._preview is not self._document:
            effective = deepcopy(self._pending.get(target, committed))
            effective["geometry"] = deepcopy(geometry)
            self._preview.update_layer_metadata(target, {RECIPE_KEY: effective})
            self._preview_doc_key = (self._document.document_id, self._document.revision)
        else:
            self._rebuild_preview()

        self._emit_preview()
        self.committed.emit()
        self.state_changed.emit()

    def move_layer_by(
        self, ddx: float, ddy: float, *, layer_id: Optional[str] = None
    ) -> None:
        target = layer_id or self._active_layer
        if self._document is None or target is None:
            return
        geom = self.layer_geometry(target)
        self.set_geometry(
            dx=geom["dx"] + float(ddx),
            dy=geom["dy"] + float(ddy),
            layer_id=target,
        )

    def reset_geometry(self, layer_id: Optional[str] = None) -> None:
        target = layer_id or self._active_layer
        if self._document is None or target is None:
            return
        geom = neutral_geometry()
        self.set_geometry(
            dx=geom["dx"],
            dy=geom["dy"],
            scale=geom["scale"],
            rotation=geom["rotation"],
            layer_id=target,
        )

    # ---- ретушь ----------------------------------------------------------
    def add_retouch_stroke(self, x, y, radius, strength) -> None:
        if not self._can_apply_image_processing(self._active_layer):
            return
        recipe = self._ensure_pending(self._active_layer)
        retouch = recipe.setdefault("retouch", {"strokes": []})
        retouch.setdefault("strokes", []).append({
            "x": float(x), "y": float(y),
            "radius": float(radius), "strength": float(strength),
        })
        self._touch()

    def reset_retouch(self) -> None:
        if not self._can_apply_image_processing(self._active_layer):
            return
        recipe = self._ensure_pending(self._active_layer)
        recipe["retouch"] = {"strokes": []}
        self._touch()

    # ---- сессия предпросмотра обработки ---------------------------------
    def accept(self) -> None:
        """Зафиксировать незавершённую проявку/пластику/ретушь в документе.

        Актуальная геометрия каждого слоя сохраняется неизменной. Пункт
        попадает в единую историю документа, поэтому «Принять» обратимо.
        """
        if self._document is None:
            return
        if self._warp_open:
            # «Принять» с открытым мазком: запись и закрытие жеста
            # без изменения общей семантики кнопки.
            self.end_warp_gesture()
        elif self._gesture_depth:
            self.end_gesture()
        self.cancel_interactive_preview(clear_cache=False)
        self._interactive_active = False
        self.accept_pending_as_history()
        self._rebuild_preview()
        self._emit_preview()
        self.committed.emit()
        self.state_changed.emit()

    def cancel(self) -> None:
        """Отбросить незавершённую проявку/пластику/ретушь без сброса геометрии слоёв."""
        self.cancel_interactive_preview(clear_cache=False)
        self._interactive_active = False
        self._pending = {}
        if self._warp_open:
            # Открытый мазок пластики отменяется целиком, как и весь
            # предпросмотр: жест закрывается без записи.
            self._warp_open = False
            self._warp_draft = None
            if self._gesture_depth > 0:
                self.end_gesture()
        self._rebuild_preview()
        self._emit_preview()
        self.state_changed.emit()

    def set_before_after(self, enabled: bool) -> None:
        self._before_after = bool(enabled)
        if self._before_after:
            self.cancel_interactive_preview(clear_cache=False)
        self._emit_preview()

    def reset_photo_processing(self) -> None:
        """Вернуть фотографию к подготовленному состоянию (сброс проявки/пластики/ретуши).

        Позиция/масштаб/поворот слоёв, базовое изображение фотографии,
        её маска фона и все остальные слои документа сохраняются.
        """
        if self._document is None:
            return
        if "working-image" not in [l.layer_id for l in self._document.layers]:
            return
        self._pending.pop("working-image", None)
        preserved_geom = self._committed_geometry("working-image")
        reset_recipe = default_recipe()
        reset_recipe["geometry"] = preserved_geom
        self._document.update_layer_metadata("working-image", {RECIPE_KEY: reset_recipe})
        self._preview_doc_key = None
        self._rebuild_preview()
        self._emit_preview()
        self.committed.emit()
        self.state_changed.emit()
