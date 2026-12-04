"""Сессия обработки: связывает движок, историю и интерфейс PhotoStudio.

Сессия хранит неизменяемую базу (рабочую копию после кадрирования) и
перерисовывает результат из параметров при каждом изменении. Оригинал
фотографии не хранится здесь — его держит PhotoDocument/original_pixmap
главного окна. Сохранение результата не перезаписывает исходный файл.
"""

from __future__ import annotations

import math
from typing import Callable, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from PySide6.QtGui import QImage

from processing_engine import (
    COLOR_PARAM_LABELS_RU,
    COLOR_PARAM_RANGES,
    LiquifyStroke,
    RetouchStroke,
    apply_color_correction,
    apply_liquify,
    apply_retouch,
    auto_skin_retouch,
    composite_background,
    composite_overlays,
)
from processing_history import BackgroundState, EditHistory, ProcessingState

# Максимальная сторона предпросмотра при перетаскивании слайдеров.
PREVIEW_MAX_SIDE = 1024


def qimage_to_rgba(image: QImage) -> np.ndarray:
    """QImage -> массив uint8 RGBA (H, W, 4)."""
    if not isinstance(image, QImage) or image.isNull():
        raise ValueError("image должен быть непустым QImage")
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = rgba.width(), rgba.height()
    rows = np.frombuffer(
        rgba.constBits(), dtype=np.uint8, count=rgba.sizeInBytes()
    ).reshape(height, rgba.bytesPerLine())
    return rows[:, :width * 4].reshape(height, width, 4).copy()


def rgba_to_qimage(array: np.ndarray) -> QImage:
    """Массив uint8 RGBA (H, W, 4) -> QImage (независимая копия)."""
    if array.ndim != 3 or array.shape[2] != 4 or array.dtype != np.uint8:
        raise ValueError("Ожидается массив uint8 RGBA (H, W, 4)")
    height, width = array.shape[:2]
    data = np.ascontiguousarray(array)
    return QImage(
        data.data, width, height, data.strides[0],
        QImage.Format.Format_RGBA8888,
    ).copy()


def _scale_strokes(strokes, scale: float):
    scaled = []
    for stroke in strokes:
        points = [(x * scale, y * scale) for x, y in stroke.points]
        if isinstance(stroke, LiquifyStroke):
            scaled.append(LiquifyStroke(
                tool=stroke.tool, points=points,
                radius=stroke.radius * scale, strength=stroke.strength,
            ))
        else:
            scaled.append(RetouchStroke(
                tool=stroke.tool, points=points,
                radius=stroke.radius * scale, strength=stroke.strength,
                source_offset=(
                    stroke.source_offset[0] * scale,
                    stroke.source_offset[1] * scale,
                ),
            ))
    return scaled


class ProcessingSession:
    """Неразрушающая сессия обработки одной фотографии."""

    def __init__(
        self,
        base_image: QImage,
        on_rendered: Optional[Callable[[QImage], None]] = None,
        get_overlays: Optional[Callable[[], Sequence[Tuple[QImage, QImage, float]]]] = None,
    ) -> None:
        self._on_rendered = on_rendered
        self._get_overlays = get_overlays
        self._auto_cache: Optional[np.ndarray] = None
        self._auto_cache_key: Optional[int] = None
        self._overlay_array_cache: dict = {}
        self._adjust_before: Optional[ProcessingState] = None
        self.set_base(base_image)

    # -- база и состояние ---------------------------------------------------

    def set_base(self, base_image: QImage) -> None:
        """Задаёт новую неизменяемую базу и сбрасывает историю."""
        self._base_image = base_image.copy()
        self._base_array = qimage_to_rgba(self._base_image)
        self._auto_cache = None
        self._auto_cache_key = None
        self._overlay_array_cache = {}
        self.state = ProcessingState()
        self.history = EditHistory(self.state)

    @property
    def base_image(self) -> QImage:
        return self._base_image.copy()

    @property
    def base_array(self) -> np.ndarray:
        return self._base_array.copy()

    # -- рендер --------------------------------------------------------------

    def _auto_image(self, base: np.ndarray) -> np.ndarray:
        """Кэшированное авторетушированное изображение базы (детерминировано)."""
        key = id(base)
        if self._auto_cache is None or self._auto_cache_key != key:
            self._auto_cache, _count = auto_skin_retouch(base)
            self._auto_cache_key = key
        return self._auto_cache

    def _overlay_arrays(self, scale: float = 1.0):
        if self._get_overlays is None:
            return []
        cache_key = round(float(scale), 6)
        if cache_key in self._overlay_array_cache:
            return self._overlay_array_cache[cache_key]
        overlays = []
        for image, mask, opacity in self._get_overlays():
            if image is None or image.isNull() or mask is None or mask.isNull():
                continue
            img_arr = qimage_to_rgba(image)
            gray = mask.convertToFormat(QImage.Format.Format_Grayscale8)
            mask_rows = np.frombuffer(
                gray.constBits(), dtype=np.uint8, count=gray.sizeInBytes()
            ).reshape(gray.height(), gray.bytesPerLine())
            mask_arr = mask_rows[:, :gray.width()].copy()
            if scale != 1.0:
                size = (img_arr.shape[1], img_arr.shape[0])
                new_size = (max(1, int(round(size[0] * scale))), max(1, int(round(size[1] * scale))))
                img_arr = cv2.resize(img_arr, new_size, interpolation=cv2.INTER_AREA)
                mask_arr = cv2.resize(mask_arr, new_size, interpolation=cv2.INTER_AREA)
            overlays.append((img_arr, mask_arr, float(opacity)))
        self._overlay_array_cache[cache_key] = overlays
        return overlays

    def render_array(self, max_side: Optional[int] = None) -> np.ndarray:
        """Полный конвейер обработки. Возвращает массив RGBA."""
        base = self._base_array
        scale = 1.0
        if max_side is not None:
            side = max(base.shape[0], base.shape[1])
            if side > max_side:
                scale = max_side / float(side)
                base = cv2.resize(base, (max(1, int(round(base.shape[1] * scale))),
                                         max(1, int(round(base.shape[0] * scale)))),
                                  interpolation=cv2.INTER_AREA)

        state = self.state
        # Авторетушь применяется к базе до деформации.
        if state.auto_skin:
            auto = self._auto_image(self._base_array)
            if scale != 1.0:
                auto = cv2.resize(auto, (base.shape[1], base.shape[0]),
                                  interpolation=cv2.INTER_AREA)
            image = auto.copy()
        else:
            image = base.copy()

        mask = state.background.mask
        if mask is not None and scale != 1.0:
            mask = cv2.resize(mask, (base.shape[1], base.shape[0]),
                              interpolation=cv2.INTER_AREA)

        liquify = state.liquify if scale == 1.0 else _scale_strokes(state.liquify, scale)
        retouch = state.retouch if scale == 1.0 else _scale_strokes(state.retouch, scale)

        if liquify:
            image, mask = apply_liquify(image, liquify, mask)
        if retouch:
            image = apply_retouch(image, retouch)
        if mask is not None:
            image = composite_background(image, mask, state.background.color_rgb)
        image = apply_color_correction(image, state.color)
        overlays = self._overlay_arrays(scale)
        if overlays:
            image = composite_overlays(image, overlays)
        return image

    def render(self, max_side: Optional[int] = None) -> QImage:
        return rgba_to_qimage(self.render_array(max_side=max_side))

    def refresh(self) -> QImage:
        """Рендерит в полном разрешении и уведомляет слушателей."""
        image = self.render()
        if self._on_rendered is not None:
            self._on_rendered(image)
        return image

    def refresh_preview(self) -> QImage:
        """Быстрый предпросмотр для перетаскивания слайдеров."""
        image = self.render(max_side=PREVIEW_MAX_SIDE)
        if self._on_rendered is not None:
            self._on_rendered(image)
        return image

    # -- коррекция ---------------------------------------------------------

    def begin_adjustment(self) -> None:
        # Для сравнения при завершении нужна только копия параметров;
        # маски разделяются со снапшотом без лишнего расхода памяти.
        self._adjust_before = self.state.snapshot()

    def set_color_param(self, name: str, value: float, live: bool = True) -> None:
        """Меняет параметр; история пишется в end_adjustment().

        Первое изменение после завершения операции начинает новую
        транзакцию, поэтому работают и слайдер мышью, и клавиатура/колесо.
        """
        if name not in COLOR_PARAM_LABELS_RU:
            raise KeyError(f"Неизвестный параметр коррекции: {name}")
        value = float(value)
        if not math.isfinite(value):
            raise ValueError(f"Параметр {name} должен быть конечным числом")
        if self._adjust_before is None:
            self.begin_adjustment()
        low, high, _default = COLOR_PARAM_RANGES[name]
        setattr(self.state.color, name, min(high, max(low, value)))
        if live:
            self.refresh_preview()

    def end_adjustment(self, label: Optional[str] = None) -> bool:
        """Фиксирует изменение слайдера в истории. True, если что-то изменилось."""
        before = self._adjust_before
        self._adjust_before = None
        if before is None:
            return False
        if before.color.to_dict() == self.state.color.to_dict():
            return False
        changed = [
            COLOR_PARAM_LABELS_RU[name]
            for name in COLOR_PARAM_LABELS_RU
            if before.color.to_dict()[name] != self.state.color.to_dict()[name]
        ]
        text = label or ("Коррекция: " + ", ".join(changed) if changed else "Коррекция")
        self.history.push(text, self.state)
        self.refresh()
        return True

    def reset_param(self, name: str) -> None:
        if name not in COLOR_PARAM_LABELS_RU:
            raise KeyError(f"Неизвестный параметр коррекции: {name}")
        self._adjust_before = None
        if getattr(self.state.color, name) == 0.0:
            return
        self.state.reset_param(name)
        self.history.push(f"Сброс: {COLOR_PARAM_LABELS_RU[name]}", self.state)
        self.refresh()

    def reset_color(self) -> None:
        self._adjust_before = None
        if self.state.color.is_neutral():
            return
        self.state.color.reset()
        self.history.push("Сброс коррекции", self.state)
        self.refresh()

    def reset_retouch(self) -> None:
        self._adjust_before = None
        if not self.state.retouch and not self.state.auto_skin:
            return
        self.state.retouch.clear()
        self.state.auto_skin = False
        self.history.push("Сброс ретуши", self.state)
        self.refresh()

    def reset_liquify(self) -> None:
        self._adjust_before = None
        if not self.state.liquify:
            return
        self.state.liquify.clear()
        self.history.push("Сброс пластики", self.state)
        self.refresh()

    def reset_background(self) -> None:
        self._adjust_before = None
        if (
            self.state.background.mask is None
            and self.state.background.edit_mask is None
        ):
            return
        self.state.background = BackgroundState()
        self.history.push("Сброс фона", self.state)
        self.refresh()

    # -- ретушь и пластика ----------------------------------------------------

    def add_retouch_stroke(self, stroke: RetouchStroke) -> None:
        if not stroke.points:
            return
        self._adjust_before = None
        self.state.retouch.append(stroke)
        labels = {"heal": "Ретушь: восстановление", "clone": "Ретушь: клонирование",
                  "blur": "Ретушь: размытие"}
        self.history.push(labels.get(stroke.tool, "Ретушь"), self.state)
        self.refresh()

    def add_liquify_stroke(self, stroke: LiquifyStroke) -> None:
        if not stroke.points:
            return
        self._adjust_before = None
        self.state.liquify.append(stroke)
        labels = {"push": "Пластика: сдвиг", "pull": "Пластика: втягивание",
                  "bloat": "Пластика: вздутие", "pinch": "Пластика: вдавливание",
                  "restore": "Пластика: восстановление"}
        self.history.push(labels.get(stroke.tool, "Пластика"), self.state)
        self.refresh()

    def toggle_auto_skin(self, enabled: bool) -> None:
        if bool(enabled) == bool(self.state.auto_skin):
            return
        self._adjust_before = None
        self.state.auto_skin = bool(enabled)
        self.history.push(
            "Авторетушь кожи: вкл" if enabled else "Авторетушь кожи: выкл",
            self.state,
        )
        self.refresh()

    # -- фон ------------------------------------------------------------------

    def sync_background(
        self,
        mask: Optional[np.ndarray],
        color_rgb: Sequence[int],
        threshold: int = 30,
        hue_threshold: int = 100,
        border: int = 0,
        label: Optional[str] = None,
        refresh: bool = True,
        preview: bool = False,
        edit_mask: Optional[np.ndarray] = None,
    ) -> None:
        """Синхронизирует состояние фона с главным окном и перерисовывает.

        label=None не создаёт запись истории (используется при движении
        кисти); preview=True даёт быстрый предпросмотр уменьшенного размера.
        """
        self.state.background.mask = (
            None if mask is None else np.ascontiguousarray(mask, dtype=np.uint8).copy()
        )
        self.state.background.edit_mask = (
            None if edit_mask is None else np.ascontiguousarray(edit_mask, dtype=np.uint8).copy()
        )
        self.state.background.color_rgb = tuple(int(c) for c in list(color_rgb)[:3])
        self.state.background.threshold = int(threshold)
        self.state.background.hue_threshold = int(hue_threshold)
        self.state.background.border = int(border)
        self._adjust_before = None
        if label:
            self.history.push(label, self.state)
        if not refresh:
            return
        if preview:
            self.refresh_preview()
        else:
            self.refresh()

    # -- история ---------------------------------------------------------------

    def undo(self) -> bool:
        self._adjust_before = None
        snapshot = self.history.undo()
        if snapshot is None:
            return False
        self.state = snapshot
        self.refresh()
        return True

    def redo(self) -> bool:
        self._adjust_before = None
        snapshot = self.history.redo()
        if snapshot is None:
            return False
        self.state = snapshot
        self.refresh()
        return True

    def jump_to(self, index: int) -> bool:
        self._adjust_before = None
        snapshot = self.history.jump_to(index)
        if snapshot is None:
            return False
        self.state = snapshot
        self.refresh()
        return True

    def reset_all(self) -> None:
        self._adjust_before = None
        if self.state.is_default():
            return
        self.state.reset_all()
        self.history.push("Сброс всех изменений", self.state)
        self.refresh()

    # -- сохранение --------------------------------------------------------------

    def save(self, path: str, image_format: str = "JPG", quality: int = 95) -> bool:
        """Сохраняет итоговое изображение в полном разрешении."""
        image = self.render()
        fmt = str(image_format).upper().lstrip(".")
        if fmt == "JPEG":
            fmt = "JPG"
        if fmt == "JPG":
            # JPEG без альфы: итоговое изображение непрозрачно, конвертируем в RGB.
            rgb = image.convertToFormat(QImage.Format.Format_RGB888)
            return bool(rgb.save(path, "JPG", int(quality)))
        return bool(image.save(path, fmt))
