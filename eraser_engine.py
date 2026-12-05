"""Резинка: редактирование альфы выбранного слоя через его маску.

Модель задания: **никаких отдельных стеков альфа-операций**. Альфа слоя —
это его маска (``PhotoLayer.mask``), которую уже используют удаление фона,
кисть фона и композитор. Резинка просто меняет значения маски:

* стирание уменьшает альфу по форме кисти;
* восстановление увеличивает её, но **только в пределах существующего
  содержимого** (не выше ``ceiling`` — исходной альфы слоя), поэтому
  восстановление не рисует пиксели, которых в слое нет;
* исходные пиксели не уничтожаются физически: маска — отдельный
  grayscale-слой, изображение слоя остаётся неизменным и восстановление
  возможно до первоначальной альфы;
* один мазок = одна дельта ``MaskRegionStep`` в общей истории документа.

Модуль cv2-free (только NumPy), проверяется headless.
"""

from typing import Dict, Optional, Tuple

import numpy as np


class EraserStroke:
    """Один мазок резинки: форма кисти, режим и дельта маски."""

    def __init__(self, layer_id: str, x0: float, y0: float, x1: float, y1: float,
                 radius: float, softness: float, mode: str):
        self.layer_id = str(layer_id)
        self.x0 = float(x0)
        self.y0 = float(y0)
        self.x1 = float(x1)
        self.y1 = float(y1)
        self.radius = max(1.0, float(radius))
        self.softness = max(0.0, min(1.0, float(softness)))
        self.mode = "restore" if mode == "restore" else "erase"

    # ---- геометрия -------------------------------------------------------
    def bounds(self, width: int, height: int) -> Tuple[int, int, int, int]:
        """Прямоугольник мазка (x, y, w, h), обрезанный по размеру слоя."""
        radius = self.radius
        left = int(np.floor(min(self.x0, self.x1) - radius))
        top = int(np.floor(min(self.y0, self.y1) - radius))
        right = int(np.ceil(max(self.x0, self.x1) + radius))
        bottom = int(np.ceil(max(self.y0, self.y1) + radius))
        left = max(0, min(left, width - 1))
        top = max(0, min(top, height - 1))
        right = max(left + 1, min(right, width))
        bottom = max(top + 1, min(bottom, height))
        return left, top, right - left, bottom - top

    def coverage(self, rect: Tuple[int, int, int, int]) -> np.ndarray:
        """Непрерывное покрытие кисти в прямоугольнике, 0..1.

        Мягкость задаёт ширину растушёвки относительно радиуса: 0 — жёсткий
        край (с одним пикселем сглаживания), 100% — плавный переход от центра.
        """
        x, y, width, height = rect
        yy, xx = np.mgrid[y:y + height, x:x + width].astype(np.float32)
        # Расстояние до отрезка (x0,y0)-(x1,y1) — постоянная толщина мазка.
        ax, ay = self.x0, self.y0
        bx, by = self.x1, self.y1
        dx, dy = bx - ax, by - ay
        length_sq = dx * dx + dy * dy
        if length_sq <= 1e-6:
            distance = np.hypot(xx - ax, yy - ay)
        else:
            t = ((xx - ax) * dx + (yy - ay) * dy) / length_sq
            t = np.clip(t, 0.0, 1.0)
            distance = np.hypot(xx - (ax + t * dx), yy - (ay + t * dy))
        inner = self.radius * (1.0 - self.softness)
        outer = max(self.radius, inner + 1e-3)
        coverage = (outer - distance) / max(1e-6, outer - inner)
        return np.clip(coverage, 0.0, 1.0).astype(np.float32)


class EraserResult:
    """Итог мазка: прямоугольник, прежняя и новая маска, потолок."""

    def __init__(self, rect, before: np.ndarray, after: np.ndarray):
        self.rect = rect
        self.before = before
        self.after = after

    @property
    def changed(self) -> bool:
        return not np.array_equal(self.before, self.after)

    def bytes_used(self) -> int:
        return int(self.before.nbytes + self.after.nbytes)


def apply_stroke(mask: np.ndarray, stroke: EraserStroke,
                 ceiling: Optional[np.ndarray] = None) -> Optional[EraserResult]:
    """Применить мазок к маске и вернуть точную дельту области.

    ``mask`` — текущая альфа слоя (uint8, 255 = непрозрачно). ``ceiling`` —
    исходная альфа, выше которой восстановление не поднимается. Мазок не
    изменяет переданный массив; вызывающий решает, как применить дельту.
    """
    if mask is None:
        return None
    if mask.ndim != 2:
        raise ValueError("Маска слоя должна быть двумерной")
    height, width = mask.shape
    rect = stroke.bounds(width, height)
    x, y, w, h = rect
    region = np.s_[y:y + h, x:x + w]
    before = np.ascontiguousarray(mask[region], dtype=np.uint8).copy()
    coverage = stroke.coverage(rect)
    current = before.astype(np.float32)

    if stroke.mode == "erase":
        target = current * (1.0 - coverage)
    else:
        # Восстановление не обещает пикселей, которых в слое нет: верхняя
        # граница — исходная альфа (если она известна), иначе 255.
        limit = 255.0
        if ceiling is not None and ceiling.shape == mask.shape:
            limit = ceiling[region].astype(np.float32)
        target = current + (limit - current) * coverage
    after = np.clip(np.rint(target), 0, 255).astype(np.uint8)
    result = EraserResult(rect, before, after)
    return result if result.changed else None


def default_ceiling(document, layer_id: str) -> Optional[np.ndarray]:
    """Потолок восстановления: исходная альфа слоя из документа.

    Исходная маска хранится в metadata слоя (``source_mask``), поэтому
    резинка не «вспоминает» пиксели, а возвращает именно ту альфу, которая
    была у слоя до стирания. Если исходной маски нет — потолок 255.
    """
    if document is None:
        return None
    try:
        layer = document.get_layer(layer_id)
    except (KeyError, ValueError):
        return None
    stored = layer.metadata.get("source_mask")
    if isinstance(stored, np.ndarray) and stored.ndim == 2:
        return stored
    return None


__all__ = ["EraserStroke", "EraserResult", "apply_stroke", "default_ceiling"]
