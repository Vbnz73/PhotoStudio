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
        self.radius = max(0.5, float(radius))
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


def apply_coverage(mask: np.ndarray, rect: Tuple[int, int, int, int],
                   coverage: np.ndarray, mode: str,
                   ceiling: Optional[np.ndarray] = None,
                   content_alpha: Optional[np.ndarray] = None) -> Optional[EraserResult]:
    """Применить произвольную карту покрытия кисти ``coverage`` (0..1) в ``rect``."""
    if mask is None:
        return None
    if mask.ndim != 2:
        raise ValueError("Маска слоя должна быть двумерной")
    height, width = mask.shape
    x, y, w, h = (int(v) for v in rect)
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > width or y + h > height:
        return None
    region = np.s_[y:y + h, x:x + w]
    has_content = None
    if content_alpha is not None and content_alpha.shape == mask.shape:
        has_content = content_alpha[region] > 0
        if not np.any(has_content):
            return None
    cov = np.clip(np.asarray(coverage, dtype=np.float32), 0.0, 1.0)
    if cov.shape != (h, w) or not np.any(cov > 0.0):
        return None
    before = np.ascontiguousarray(mask[region], dtype=np.uint8).copy()
    current = before.astype(np.float32)

    if mode != "restore":
        target = current * (1.0 - cov)
    else:
        # Восстановление не обещает пикселей, которых в слое нет: верхняя
        # граница — исходная альфа (если она известна), иначе 255.
        limit = 255.0
        if ceiling is not None and ceiling.shape == mask.shape:
            limit = ceiling[region].astype(np.float32)
        target = current + (limit - current) * cov
    after = np.clip(np.rint(target), 0, 255).astype(np.uint8)
    if has_content is not None:
        after = np.where(has_content, after, before)
    result = EraserResult((x, y, w, h), before, after)
    return result if result.changed else None


def apply_stroke(mask: np.ndarray, stroke: EraserStroke,
                 ceiling: Optional[np.ndarray] = None,
                 content_alpha: Optional[np.ndarray] = None) -> Optional[EraserResult]:
    """Применить мазок к маске и вернуть точную дельту области.

    ``mask`` — текущая альфа слоя (uint8, 255 = непрозрачно). ``ceiling`` —
    исходная альфа, выше которой восстановление не поднимается.
    ``content_alpha`` — альфа-канал базового изображения слоя (uint8):
    мазок затрагивает только пиксели с ``content_alpha > 0``, не изменяя
    маску на полностью прозрачных полях вокруг содержимого (например, PNG
    одежды) и не выполняя двойного умножения полупрозрачных краёв.
    Мазок не изменяет переданный массив; вызывающий решает, как применить
    дельту.
    """
    if mask is None:
        return None
    if mask.ndim != 2:
        raise ValueError("Маска слоя должна быть двумерной")
    height, width = mask.shape
    if height <= 0 or width <= 0:
        return None
    radius = stroke.radius
    if (
        max(stroke.x0, stroke.x1) + radius < 0.0
        or min(stroke.x0, stroke.x1) - radius >= float(width)
        or max(stroke.y0, stroke.y1) + radius < 0.0
        or min(stroke.y0, stroke.y1) - radius >= float(height)
    ):
        return None
    rect = stroke.bounds(width, height)
    x, y, w, h = rect
    if content_alpha is not None and content_alpha.shape == mask.shape:
        if not np.any(content_alpha[y:y + h, x:x + w] > 0):
            return None
    coverage = stroke.coverage(rect)
    return apply_coverage(
        mask, rect, coverage, stroke.mode,
        ceiling=ceiling, content_alpha=content_alpha,
    )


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


__all__ = [
    "EraserStroke",
    "EraserResult",
    "apply_coverage",
    "apply_stroke",
    "default_ceiling",
]
