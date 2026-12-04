"""Движок неразрушающей обработки фотографии (без Qt).

Все функции работают с массивами NumPy uint8 RGBA (H, W, 4) и не трогают
исходный массив: результат всегда возвращается в новом массиве. Модуль
не импортирует PySide6, поэтому его можно тестировать без дисплея.

Порядок конвейера (см. ProcessingSession):
  1. пластика (warp) изображения и маски фона;
  2. ретушь (heal / clone / blur);
  3. композитинг фона (маска + цвет замены);
  4. цветовая коррекция;
  5. технические оверлеи (белый холст, уголок) — без коррекции.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

# ---------------------------------------------------------------------------
# Параметры цветовой коррекции
# ---------------------------------------------------------------------------

# Диапазоны слайдеров в интерфейсе (минимум, максимум, значение по умолчанию).
COLOR_PARAM_RANGES: Dict[str, Tuple[float, float, float]] = {
    "exposure": (-100.0, 100.0, 0.0),
    "brightness": (-100.0, 100.0, 0.0),
    "contrast": (-100.0, 100.0, 0.0),
    "gamma": (-100.0, 100.0, 0.0),
    "highlights": (-100.0, 100.0, 0.0),
    "shadows": (-100.0, 100.0, 0.0),
    "saturation": (-100.0, 100.0, 0.0),
    "vibrance": (-100.0, 100.0, 0.0),
    "temperature": (-100.0, 100.0, 0.0),
    "tint": (-100.0, 100.0, 0.0),
    "balance_r": (-100.0, 100.0, 0.0),
    "balance_g": (-100.0, 100.0, 0.0),
    "balance_b": (-100.0, 100.0, 0.0),
    "sharpness": (0.0, 100.0, 0.0),
}

COLOR_PARAM_LABELS_RU: Dict[str, str] = {
    "exposure": "Экспозиция",
    "brightness": "Яркость",
    "contrast": "Контраст",
    "gamma": "Гамма",
    "highlights": "Света",
    "shadows": "Тени",
    "saturation": "Насыщенность",
    "vibrance": "Вибрация",
    "temperature": "Температура",
    "tint": "Оттенок",
    "balance_r": "Баланс R",
    "balance_g": "Баланс G",
    "balance_b": "Баланс B",
    "sharpness": "Резкость",
}


@dataclass
class ColorCorrectionParams:
    """Набор параметров цветовой коррекции; значения по умолчанию — нейтральные."""

    exposure: float = 0.0
    brightness: float = 0.0
    contrast: float = 0.0
    gamma: float = 0.0
    highlights: float = 0.0
    shadows: float = 0.0
    saturation: float = 0.0
    vibrance: float = 0.0
    temperature: float = 0.0
    tint: float = 0.0
    balance_r: float = 0.0
    balance_g: float = 0.0
    balance_b: float = 0.0
    sharpness: float = 0.0

    def __post_init__(self) -> None:
        for name, (low, high, _default) in COLOR_PARAM_RANGES.items():
            value = float(getattr(self, name))
            if not math.isfinite(value):
                raise ValueError(f"Параметр {name} должен быть конечным числом")
            setattr(self, name, min(high, max(low, value)))

    def is_neutral(self) -> bool:
        return all(
            float(getattr(self, name)) == default
            for name, (_low, _high, default) in COLOR_PARAM_RANGES.items()
        )

    def reset(self, name: Optional[str] = None) -> None:
        """Сброс одного параметра (или всех при name=None) к нейтральному."""
        if name is None:
            for param_name, (_low, _high, default) in COLOR_PARAM_RANGES.items():
                setattr(self, param_name, default)
            return
        if name not in COLOR_PARAM_RANGES:
            raise KeyError(f"Неизвестный параметр коррекции: {name}")
        setattr(self, name, COLOR_PARAM_RANGES[name][2])

    def to_dict(self) -> Dict[str, float]:
        return {
            name: float(getattr(self, name)) for name in COLOR_PARAM_RANGES
        }

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, float]]) -> "ColorCorrectionParams":
        if not data:
            return cls()
        known = {
            name: float(data[name])
            for name in COLOR_PARAM_RANGES
            if name in data
        }
        return cls(**known)

    def copy(self) -> "ColorCorrectionParams":
        return ColorCorrectionParams.from_dict(self.to_dict())


def build_lut(params: ColorCorrectionParams) -> np.ndarray:
    """Строит LUT (256, 3) для точечных операций: экспозиция, яркость,
    контраст, гамма, света и тени. Порядок важен и зафиксирован здесь."""
    x = np.arange(256, dtype=np.float32) / 255.0

    # Экспозиция: множитель 2^EV, EV в [-2, 2].
    ev = float(params.exposure) / 50.0
    x = x * (2.0 ** ev)

    # Яркость: сдвиг в нормализованном диапазоне.
    x = x + (float(params.brightness) / 100.0) * 0.5

    # Контраст: линейное растяжение вокруг середины.
    factor = 1.0 + (float(params.contrast) / 100.0) * 1.0
    x = (x - 0.5) * factor + 0.5

    # Гамма: g = 2^(v/100) в [0.5, 2.0]; выход = x^(1/g).
    gamma = 2.0 ** (float(params.gamma) / 100.0)
    x = np.power(np.clip(x, 0.0, None), 1.0 / gamma)

    # Света и тени: гладкие добавки, максимальные у краёв диапазона.
    x = x + (float(params.highlights) / 100.0) * 0.3 * (x ** 2)
    x = x + (float(params.shadows) / 100.0) * 0.3 * ((1.0 - x) ** 2)

    lut = np.clip(x * 255.0, 0, 255).astype(np.uint8)
    # Одинаковая кривая для всех каналов; канальные усиления — отдельно.
    return np.repeat(lut[:, None], 3, axis=1)


def _channel_gains(params: ColorCorrectionParams) -> Tuple[float, float, float]:
    """Усиления R/G/B от температуры, оттенка и цветового баланса."""
    temp = float(params.temperature) / 100.0
    tint = float(params.tint) / 100.0
    r_gain = 1.0 + temp * 0.2 + (float(params.balance_r) / 100.0) * 0.3
    g_gain = 1.0 + tint * 0.15 + (float(params.balance_g) / 100.0) * 0.3
    b_gain = 1.0 - temp * 0.2 + (float(params.balance_b) / 100.0) * 0.3
    # Оттенок: зелёный против пурпурного (R и B чуть в противофазе).
    r_gain -= tint * 0.05
    b_gain -= tint * 0.05
    return (max(0.0, r_gain), max(0.0, g_gain), max(0.0, b_gain))


def apply_color_correction(
    rgba: np.ndarray, params: ColorCorrectionParams
) -> np.ndarray:
    """Применяет коррекцию к RGBA uint8. Альфа-канал не изменяется.

    Обработка идёт блоками строк, чтобы не держать в памяти несколько
    float-копий большого снимка. При нейтральных параметрах возвращается
    независимая копия входа.
    """
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("Ожидается массив RGBA (H, W, 4)")
    if rgba.dtype != np.uint8:
        raise ValueError("Ожидается dtype uint8")
    result = rgba.copy()
    if params.is_neutral():
        return result

    height = rgba.shape[0]
    lut = build_lut(params)
    gains = _channel_gains(params)
    sat_factor = 1.0 + float(params.saturation) / 100.0
    vib = float(params.vibrance) / 100.0
    need_float = (
        gains != (1.0, 1.0, 1.0) or sat_factor != 1.0 or vib != 0.0
    )

    block = 256
    for y0 in range(0, height, block):
        y1 = min(height, y0 + block)
        chunk = result[y0:y1, :, :3]
        # Точечные операции через LUT (быстрый путь без float).
        # У каждого канала своя таблица: lut имеет форму (256, 3).
        chunk = np.stack(
            [lut[chunk[:, :, channel], channel] for channel in range(3)],
            axis=2,
        )
        if need_float:
            f = chunk.astype(np.float32) / 255.0
            f[:, :, 0] *= gains[0]
            f[:, :, 1] *= gains[1]
            f[:, :, 2] *= gains[2]
            if sat_factor != 1.0 or vib != 0.0:
                gray = (
                    f[:, :, 0] * 0.299
                    + f[:, :, 1] * 0.587
                    + f[:, :, 2] * 0.114
                )
                if sat_factor != 1.0:
                    f = gray[:, :, None] + (f - gray[:, :, None]) * sat_factor
                if vib != 0.0:
                    mx = f.max(axis=2)
                    mn = f.min(axis=2)
                    sat = np.where(mx > 1e-6, (mx - mn) / np.maximum(mx, 1e-6), 0.0)
                    # Вибрация сильнее действует на малонасыщенные пиксели.
                    factor = 1.0 + vib * (1.0 - sat)
                    f = gray[:, :, None] + (f - gray[:, :, None]) * factor[:, :, None]
            chunk = np.clip(f * 255.0, 0, 255).astype(np.uint8)
        result[y0:y1, :, :3] = chunk

    if float(params.sharpness) > 0:
        result = _apply_sharpness(result, float(params.sharpness))
    return result


def _apply_sharpness(rgba: np.ndarray, amount_100: float) -> np.ndarray:
    """Нерезкое маскирование (unsharp mask) по RGB; альфа не трогается."""
    height, width = rgba.shape[:2]
    sigma = max(1.0, max(width, height) / 2000.0)
    amount = (amount_100 / 100.0) * 1.5
    rgb = rgba[:, :, :3]
    blurred = cv2.GaussianBlur(rgb, (0, 0), sigmaX=sigma, sigmaY=sigma)
    sharp = cv2.addWeighted(rgb, 1.0 + amount, blurred, -amount, 0)
    out = rgba.copy()
    out[:, :, :3] = sharp
    return out


# ---------------------------------------------------------------------------
# Пластика (liquify)
# ---------------------------------------------------------------------------

LIQUIFY_TOOLS = ("push", "pull", "bloat", "pinch", "restore")
RETOUCH_TOOLS = ("heal", "clone", "blur")


@dataclass
class LiquifyStroke:
    """Один мазок пластики. Точки — в координатах полного разрешения."""

    tool: str
    points: List[Tuple[float, float]] = field(default_factory=list)
    radius: float = 40.0
    strength: float = 0.5

    def __post_init__(self) -> None:
        if self.tool not in LIQUIFY_TOOLS:
            raise ValueError(f"Неизвестный инструмент пластики: {self.tool}")
        if self.radius <= 0:
            raise ValueError("Радиус кисти должен быть положительным")
        self.strength = min(1.0, max(0.0, float(self.strength)))
        self.points = [(float(x), float(y)) for x, y in self.points]

    def bbox(self, pad: float = 0.0) -> Optional[Tuple[int, int, int, int]]:
        if not self.points:
            return None
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        r = self.radius + pad
        return (
            int(math.floor(min(xs) - r)),
            int(math.floor(min(ys) - r)),
            int(math.ceil(max(xs) + r)),
            int(math.ceil(max(ys) + r)),
        )


def _falloff(t: np.ndarray) -> np.ndarray:
    """Вес кисти: (1-t)^2 внутри диска, 0 снаружи."""
    return np.where(t < 1.0, (1.0 - t) ** 2, 0.0)


def _stroke_displacement(
    stroke: LiquifyStroke, xs: np.ndarray, ys: np.ndarray
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Смещение и вес для сетки координат (xs, ys) одного прямоугольника."""
    dx = np.zeros(xs.shape, dtype=np.float32)
    dy = np.zeros(xs.shape, dtype=np.float32)
    weight = np.zeros(xs.shape, dtype=np.float32)
    r = float(stroke.radius)
    s = float(stroke.strength)
    if r <= 0 or s <= 0:
        return dx, dy, weight

    if stroke.tool in ("push", "pull"):
        sign = 1.0 if stroke.tool == "push" else -1.0
        segments = list(zip(stroke.points, stroke.points[1:]))
        if not segments and stroke.points:
            segments = [(stroke.points[0], stroke.points[0])]
        for (x0, y0), (x1, y1) in segments:
            vx, vy = x1 - x0, y1 - y0
            if vx == 0 and vy == 0:
                continue
            cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            dist = np.sqrt((xs - cx) ** 2 + (ys - cy) ** 2)
            w = _falloff(dist / r) * s
            dx += (vx * w * sign).astype(np.float32)
            dy += (vy * w * sign).astype(np.float32)
            weight = np.maximum(weight, w)
    elif stroke.tool in ("bloat", "pinch"):
        sign = 1.0 if stroke.tool == "bloat" else -1.0
        magnitude = s * r * 0.25
        for cx, cy in stroke.points:
            ox = xs - cx
            oy = ys - cy
            dist = np.sqrt(ox ** 2 + oy ** 2)
            w = _falloff(dist / r) * s
            # Единичный радиальный вектор; в центре — ноль.
            safe = np.maximum(dist, 1e-6)
            dx += (ox / safe * magnitude * w * sign).astype(np.float32)
            dy += (oy / safe * magnitude * w * sign).astype(np.float32)
            weight = np.maximum(weight, w)
    elif stroke.tool == "restore":
        for cx, cy in stroke.points:
            dist = np.sqrt((xs - cx) ** 2 + (ys - cy) ** 2)
            w = _falloff(dist / r) * s
            weight = np.maximum(weight, w)
    return dx, dy, weight


def apply_liquify(
    rgba: np.ndarray,
    strokes: Sequence[LiquifyStroke],
    mask: Optional[np.ndarray] = None,
) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    """Применяет мазки пластики через cv2.remap только в затронутых областях.

    Возвращает (изображение, маска). Маска (если передана) деформируется
    тем же полем смещения, чтобы контур объекта следовал за пикселями.
    """
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("Ожидается массив RGBA (H, W, 4)")
    height, width = rgba.shape[:2]
    out = rgba.copy()
    out_mask = None if mask is None else mask.copy()
    active = [s for s in strokes if s.points]
    if not active:
        return out, out_mask

    # Объединяем пересекающиеся прямоугольники, чтобы не пересчитывать
    # одно и то же поле смещения дважды.
    rects: List[List[int]] = []
    for stroke in active:
        box = stroke.bbox()
        if box is None:
            continue
        x0, y0, x1, y1 = box
        x0 = max(0, x0)
        y0 = max(0, y0)
        x1 = min(width, x1)
        y1 = min(height, y1)
        if x1 <= x0 or y1 <= y0:
            continue
        rects.append([x0, y0, x1, y1])
    if not rects:
        return out, out_mask

    # Простая склейка соседних прямоугольников (ограничение числа).
    merged: List[List[int]] = []
    for rect in sorted(rects, key=lambda r: (r[1], r[0])):
        placed = False
        for m in merged:
            if not (rect[2] < m[0] or rect[0] > m[2] or rect[3] < m[1] or rect[1] > m[3]):
                m[0] = min(m[0], rect[0])
                m[1] = min(m[1], rect[1])
                m[2] = max(m[2], rect[2])
                m[3] = max(m[3], rect[3])
                placed = True
                break
        if not placed:
            merged.append(list(rect))

    for x0, y0, x1, y1 in merged:
        w, h = x1 - x0, y1 - y0
        xs, ys = np.meshgrid(
            np.arange(x0, x1, dtype=np.float32),
            np.arange(y0, y1, dtype=np.float32),
        )
        total_dx = np.zeros((h, w), dtype=np.float32)
        total_dy = np.zeros((h, w), dtype=np.float32)
        for stroke in active:
            box = stroke.bbox()
            if box is None:
                continue
            if box[2] <= x0 or box[0] >= x1 or box[3] <= y0 or box[1] >= y1:
                continue
            sdx, sdy, weight = _stroke_displacement(stroke, xs, ys)
            if stroke.tool == "restore":
                # Восстановление: обнуляем накопленное смещение в диске.
                keep = 1.0 - weight
                total_dx *= keep
                total_dy *= keep
            else:
                total_dx += sdx
                total_dy += sdy
        if not (np.any(total_dx) or np.any(total_dy)):
            continue
        # Координаты remap задаются внутри вырезанного прямоугольника.
        # Обратный warp: output(x) = input(x - смещение) — тогда при
        # push пиксели движутся в направлении мазка, а bloat расширяет.
        map_x = (xs - x0 - total_dx).astype(np.float32)
        map_y = (ys - y0 - total_dy).astype(np.float32)
        patch = out[y0:y1, x0:x1]
        warped = cv2.remap(
            patch, map_x, map_y, cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        out[y0:y1, x0:x1] = warped
        if out_mask is not None:
            mask_patch = out_mask[y0:y1, x0:x1]
            out_mask[y0:y1, x0:x1] = cv2.remap(
                mask_patch, map_x, map_y, cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
    return out, out_mask


# ---------------------------------------------------------------------------
# Ретушь
# ---------------------------------------------------------------------------


@dataclass
class RetouchStroke:
    """Один мазок ретуши. source_offset — сдвиг источника для клонирования."""

    tool: str
    points: List[Tuple[float, float]] = field(default_factory=list)
    radius: float = 30.0
    strength: float = 0.5
    source_offset: Tuple[float, float] = (0.0, 0.0)

    def __post_init__(self) -> None:
        if self.tool not in RETOUCH_TOOLS:
            raise ValueError(f"Неизвестный инструмент ретуши: {self.tool}")
        if self.radius <= 0:
            raise ValueError("Радиус кисти должен быть положительным")
        self.strength = min(1.0, max(0.0, float(self.strength)))
        self.points = [(float(x), float(y)) for x, y in self.points]
        self.source_offset = (float(self.source_offset[0]), float(self.source_offset[1]))

    def bbox(self, pad: float = 0.0) -> Optional[Tuple[int, int, int, int]]:
        if not self.points:
            return None
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        r = self.radius + pad
        return (
            int(math.floor(min(xs) - r)),
            int(math.floor(min(ys) - r)),
            int(math.ceil(max(xs) + r)),
            int(math.ceil(max(ys) + r)),
        )


def _stroke_mask(
    shape: Tuple[int, int],
    stroke: RetouchStroke,
    feather: bool = True,
    origin: Tuple[int, int] = (0, 0),
) -> np.ndarray:
    """Маска мазка (0..255) для указанной области.

    origin позволяет строить маску только для вырезанной области,
    не выделяя полноразмерный массив на каждый мазок.
    """
    height, width = shape
    ox, oy = origin
    mask = np.zeros((height, width), dtype=np.uint8)
    r = max(1, int(round(stroke.radius)))
    points = [
        (int(round(x)) - ox, int(round(y)) - oy) for x, y in stroke.points
    ]
    if len(points) == 1:
        cv2.circle(mask, points[0], r, 255, -1)
    else:
        for start, end in zip(points, points[1:]):
            cv2.line(mask, start, end, 255, thickness=r * 2)
    if feather and r > 1:
        sigma = max(0.5, r * 0.35)
        mask = cv2.GaussianBlur(mask, (0, 0), sigmaX=sigma, sigmaY=sigma)
    return mask


def apply_retouch(
    rgba: np.ndarray, strokes: Sequence[RetouchStroke]
) -> np.ndarray:
    """Применяет мазки ретуши последовательно. Вход не изменяется."""
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("Ожидается массив RGBA (H, W, 4)")
    height, width = rgba.shape[:2]
    out = rgba.copy()
    for stroke in strokes:
        if not stroke.points:
            continue
        pad = stroke.radius * (2.0 if stroke.tool == "blur" else 1.0) + 8
        box = stroke.bbox(pad=pad)
        if box is None:
            continue
        x0 = max(0, box[0])
        y0 = max(0, box[1])
        x1 = min(width, box[2])
        y1 = min(height, box[3])
        if x1 <= x0 or y1 <= y0:
            continue
        if stroke.tool == "heal":
            out = _retouch_heal(out, stroke, (x0, y0, x1, y1))
        elif stroke.tool == "clone":
            out = _retouch_clone(out, stroke, (x0, y0, x1, y1))
        elif stroke.tool == "blur":
            out = _retouch_blur(out, stroke, (x0, y0, x1, y1))
    return out


def _retouch_heal(
    rgba: np.ndarray, stroke: RetouchStroke, box: Tuple[int, int, int, int]
) -> np.ndarray:
    x0, y0, x1, y1 = box
    mask = _stroke_mask(
        (y1 - y0, x1 - x0), stroke, feather=False, origin=(x0, y0)
    )
    if not np.any(mask):
        return rgba
    # Небольшое расширение маски, чтобы inpaint захватил края дефекта.
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
    patch = rgba[y0:y1, x0:x1]
    bgr = cv2.cvtColor(patch[:, :, :3], cv2.COLOR_RGB2BGR)
    inpaint_radius = max(1.0, float(stroke.strength) * 6.0)
    filled = cv2.inpaint(bgr, mask, inpaint_radius, cv2.INPAINT_TELEA)
    rgb = cv2.cvtColor(filled, cv2.COLOR_BGR2RGB)
    out = rgba.copy()
    # Мягкая граница: смешиваем по размытой маске, чтобы не было шва.
    soft = cv2.GaussianBlur(mask, (0, 0), sigmaX=1.5, sigmaY=1.5).astype(np.float32) / 255.0
    blended = (
        patch[:, :, :3].astype(np.float32) * (1.0 - soft[:, :, None])
        + rgb.astype(np.float32) * soft[:, :, None]
    )
    out[y0:y1, x0:x1, :3] = np.clip(blended, 0, 255).astype(np.uint8)
    return out


def _retouch_clone(
    rgba: np.ndarray, stroke: RetouchStroke, box: Tuple[int, int, int, int]
) -> np.ndarray:
    x0, y0, x1, y1 = box
    height, width = rgba.shape[:2]
    out = rgba.copy()
    source = rgba.copy()  # источник берём из исходника мазка, без обратной связи
    r = max(1, int(round(stroke.radius)))
    dx, dy = stroke.source_offset
    if dx == 0 and dy == 0:
        return rgba
    # Вес диска с мягким краем (один раз на мазок).
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    dist = np.sqrt(xx ** 2 + yy ** 2)
    weight = np.clip((r - dist) / max(1.0, r * 0.35), 0.0, 1.0).astype(np.float32)
    strength = float(stroke.strength)
    for px, py in stroke.points:
        cx, cy = int(round(px)), int(round(py))
        sx, sy = int(round(px + dx)), int(round(py + dy))
        # Пересечение диска назначения с кадром.
        tx0, ty0 = max(0, cx - r), max(0, cy - r)
        tx1, ty1 = min(width, cx + r + 1), min(height, cy + r + 1)
        if tx1 <= tx0 or ty1 <= ty0:
            continue
        wx0, wy0 = tx0 - (cx - r), ty0 - (cy - r)
        wx1, wy1 = wx0 + (tx1 - tx0), wy0 + (ty1 - ty0)
        w = weight[wy0:wy1, wx0:wx1] * strength
        sx0, sy0 = sx - r + wx0, sy - r + wy0
        sx1, sy1 = sx0 + (tx1 - tx0), sy0 + (ty1 - ty0)
        # Источник должен полностью лежать в кадре; иначе пропускаем точку.
        if sx0 < 0 or sy0 < 0 or sx1 > width or sy1 > height:
            continue
        dst = out[ty0:ty1, tx0:tx1, :3].astype(np.float32)
        src = source[sy0:sy1, sx0:sx1, :3].astype(np.float32)
        blended = dst * (1.0 - w[:, :, None]) + src * w[:, :, None]
        out[ty0:ty1, tx0:tx1, :3] = np.clip(blended, 0, 255).astype(np.uint8)
    return out


def _retouch_blur(
    rgba: np.ndarray, stroke: RetouchStroke, box: Tuple[int, int, int, int]
) -> np.ndarray:
    x0, y0, x1, y1 = box
    mask = _stroke_mask(
        (y1 - y0, x1 - x0), stroke, feather=True, origin=(x0, y0)
    ).astype(np.float32) / 255.0
    if not np.any(mask):
        return rgba
    patch = rgba[y0:y1, x0:x1]
    sigma = max(0.5, float(stroke.radius) * 0.3 * (0.3 + float(stroke.strength)))
    blurred = cv2.GaussianBlur(patch[:, :, :3], (0, 0), sigmaX=sigma, sigmaY=sigma)
    out = rgba.copy()
    blended = (
        patch[:, :, :3].astype(np.float32) * (1.0 - mask[:, :, None])
        + blurred.astype(np.float32) * mask[:, :, None]
    )
    out[y0:y1, x0:x1, :3] = np.clip(blended, 0, 255).astype(np.uint8)
    return out


def auto_skin_retouch(rgba: np.ndarray) -> Tuple[np.ndarray, int]:
    """Автоматическая ретушь мелких пятен на коже.

    Эвристика: маска кожи по HSV, пятна — области, сильно отличающиеся
    от медианного размытия внутри кожи. Возвращает (изображение, число пятен).
    Консервативна: крупные области не трогает.
    """
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("Ожидается массив RGBA (H, W, 4)")
    height, width = rgba.shape[:2]
    rgb = rgba[:, :, :3]
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    # Диапазон кожи: два интервала оттенка (красный через границу круга).
    lower1 = np.array([0, 30, 60], dtype=np.uint8)
    upper1 = np.array([20, 170, 255], dtype=np.uint8)
    lower2 = np.array([160, 30, 60], dtype=np.uint8)
    upper2 = np.array([180, 170, 255], dtype=np.uint8)
    skin = cv2.inRange(hsv, lower1, upper1) | cv2.inRange(hsv, lower2, upper2)
    # Небольшое морфологическое закрытие: сами тёмные пятна могут иметь
    # низкую насыщенность и выпадать из диапазона кожи, но лежат внутри
    # кожного участка и должны попасть в обработку.
    skin = cv2.morphologyEx(
        skin, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8)
    )
    if not np.any(skin):
        return rgba.copy(), 0

    median = cv2.medianBlur(rgb, 15)
    diff = cv2.absdiff(rgb, median)
    diff_gray = cv2.cvtColor(diff, cv2.COLOR_RGB2GRAY)
    spots = cv2.inRange(diff_gray, 28, 255)
    spots = cv2.bitwise_and(spots, spots, mask=skin)
    # Только мелкие пятна: убираем крупные компоненты.
    count, labels, stats, _ = cv2.connectedComponentsWithStats(spots, connectivity=8)
    max_area = min(2000.0, max(20.0, (width * height) * 0.0005))
    clean = np.zeros_like(spots)
    found = 0
    for label in range(1, count):
        area = stats[label, cv2.CC_STAT_AREA]
        if 5 <= area <= max_area:
            clean[labels == label] = 255
            found += 1
    if found == 0:
        return rgba.copy(), 0
    clean = cv2.dilate(clean, np.ones((3, 3), np.uint8), iterations=1)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    filled = cv2.inpaint(bgr, clean, 3.0, cv2.INPAINT_TELEA)
    out = rgba.copy()
    out[:, :, :3] = cv2.cvtColor(filled, cv2.COLOR_BGR2RGB)
    return out, found


# ---------------------------------------------------------------------------
# Фон
# ---------------------------------------------------------------------------


def composite_background(
    rgba: np.ndarray, mask: np.ndarray, color_rgb: Sequence[int]
) -> np.ndarray:
    """Заменяет фон: 255 в маске — объект, 0 — цвет замены. Альфа = 255."""
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("Ожидается массив RGBA (H, W, 4)")
    if mask.shape != rgba.shape[:2]:
        raise ValueError("Маска должна совпадать по размеру с изображением")
    alpha = mask.astype(np.float32) / 255.0
    replacement = np.array(list(color_rgb)[:3], dtype=np.float32)
    original = rgba[:, :, :3].astype(np.float32)
    blended = original * alpha[:, :, None] + replacement[None, None, :] * (1.0 - alpha[:, :, None])
    out = rgba.copy()
    out[:, :, :3] = np.clip(blended, 0, 255).astype(np.uint8)
    out[:, :, 3] = 255
    return out


def composite_overlays(
    rgba: np.ndarray,
    overlays: Sequence[Tuple[np.ndarray, np.ndarray, float]],
) -> np.ndarray:
    """Накладывает технические слои (изображение RGBA, маска, непрозрачность).

    Используется для белого холста и защищённого уголка: они должны
    оставаться чисто белыми и не подвергаются цветовой коррекции.
    """
    out = rgba.copy()
    for image, mask, opacity in overlays:
        if image.shape[:2] != rgba.shape[:2] or mask.shape != rgba.shape[:2]:
            continue
        if opacity <= 0:
            continue
        alpha = (mask.astype(np.float32) / 255.0) * float(opacity)
        if not np.any(alpha):
            continue
        src = image[:, :, :3].astype(np.float32)
        dst = out[:, :, :3].astype(np.float32)
        blended = dst * (1.0 - alpha[:, :, None]) + src * alpha[:, :, None]
        out[:, :, :3] = np.clip(blended, 0, 255).astype(np.uint8)
    return out
