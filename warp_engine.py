"""Движок пластики слоя (cv2-free, numpy bilinear interpolation).

Этап Э1/Э4. Локальная деформация изображения переносом пикселей вдоль
направления движения кисти с плавным затуханием по радиусу. Рецепт хранит
последовательность штрихов и области защиты; результат всегда пересчитывается
от базового изображения повторным воспроизведением всех штрихов (не накопление
поверх уже деформированного).

Свойства:
  * identity (нет штрихов) -> точное совпадение с исходником;
  * локальность: вне радиуса воздействия пиксели не меняются;
  * защита: области защиты обнуляют смещение;
  * альфа-канал переносится вместе с цветом (прозрачность сохраняется).
"""

from typing import Dict, List, Optional, Tuple
from copy import deepcopy
from threading import RLock

import numpy as np
import os
import logging
from PySide6.QtGui import QImage

_LOG = logging.getLogger(__name__)
_gegl_fallback_logged = False


def _gegl_selected() -> bool:
    return os.environ.get("PHOTOSTUDIO_WARP_BACKEND", "legacy").strip().lower() == "gegl"


from develop_engine import qimage_to_rgba, rgba_to_qimage


def empty_warp() -> Dict[str, List]:
    return {"strokes": [], "protection": []}


def is_neutral_warp(recipe: Optional[Dict]) -> bool:
    if not recipe:
        return True
    return not recipe.get("strokes")


class WarpAccumulator:
    """Накопительное поле смещений для пластики.

    Хранит накопленное поле смещений (disp_x, disp_y) и список применённых
    штрихов/зон защиты. При добавлении нового штриха вычисляется только его
    смещение и добавляется к накопленному полю — не нужно пересчитывать все
    предыдущие штрихи с нуля. Сложность падает с O(N²) на O(N) по числу штрихов.

    Поле создаётся под фиксированный размер изображения; базовое изображение
    отслеживается по cacheKey(), чтобы сбрасывать кэш при смене источника.
    """

    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self.disp_x = np.zeros((height, width), dtype=np.float32)
        self.disp_y = np.zeros((height, width), dtype=np.float32)
        self.applied_strokes: List[Dict] = []
        self.applied_protection: List[Dict] = []
        self.base_image_key: Optional[int] = None
        self._cached_result: Optional[QImage] = None
        # Не сканируем два полноразмерных массива на каждом кадре предпросмотра.
        self._has_displacement = False

    def reset(self):
        self.disp_x = np.zeros((self.height, self.width), dtype=np.float32)
        self.disp_y = np.zeros((self.height, self.width), dtype=np.float32)
        self.applied_strokes = []
        self.applied_protection = []
        self.base_image_key = None
        self._cached_result = None
        self._has_displacement = False

    def _strokes_are_prefix(self, new_strokes: List[Dict]) -> bool:
        """Проверяет, что self.applied_strokes — префикс new_strokes."""
        if len(self.applied_strokes) > len(new_strokes):
            return False
        for i, old in enumerate(self.applied_strokes):
            new = new_strokes[i]
            if old != new:
                return False
        return True

    def _protection_are_prefix(self, new_protection: List[Dict]) -> bool:
        if len(self.applied_protection) > len(new_protection):
            return False
        for i, old in enumerate(self.applied_protection):
            new = new_protection[i]
            if (old.get("x") != new.get("x") or old.get("y") != new.get("y")
                    or old.get("radius") != new.get("radius")):
                return False
        return True

    def add_strokes(self, new_strokes: List[Dict], left: int, top: int,
                    right: int, bottom: int):
        """Добавить смещение от новых штрихов к накопленному полю.

        Вычисляет смещение только для штрихов, которых ещё нет в
        self.applied_strokes, и накапливает их в self.disp_x / self.disp_y.
        """
        for stroke in new_strokes[len(self.applied_strokes):]:
            if stroke.get("points"):
                points = np.asarray(stroke["points"], dtype=np.float32).reshape(-1, 2)
                radius = max(1.0, float(stroke.get("radius", 40.0)))
                strength = float(stroke.get("strength", 20.0))
                min_x = max(0, int(np.floor(points[:, 0].min() - radius)) - left)
                max_x = min(self.width, int(np.ceil(points[:, 0].max() + radius)) + 1 - left)
                min_y = max(0, int(np.floor(points[:, 1].min() - radius)) - top)
                max_y = min(self.height, int(np.ceil(points[:, 1].max() + radius)) + 1 - top)
                if max_x > min_x and max_y > min_y and len(points) >= 2:
                    yy, xx = np.mgrid[min_y:max_y, min_x:max_x].astype(np.float32)
                    xx += left; yy += top
                    dx, dy = _polyline_displacement(xx, yy, points, radius, strength)
                    self.disp_x[min_y:max_y, min_x:max_x] += dx
                    self.disp_y[min_y:max_y, min_x:max_x] += dy
                    if strength and (np.any(dx != 0.0) or np.any(dy != 0.0)):
                        self._has_displacement = True
                self.applied_strokes.append(deepcopy(stroke))
                continue
            x0 = float(stroke["x0"])
            y0 = float(stroke["y0"])
            x1 = float(stroke["x1"])
            y1 = float(stroke["y1"])
            radius = max(1.0, float(stroke.get("radius", 40.0)))
            strength = float(stroke.get("strength", 20.0))

            min_x = max(0, int(np.floor(min(x0, x1) - radius)) - left)
            max_x = min(self.width, int(np.ceil(max(x0, x1) + radius)) + 1 - left)
            min_y = max(0, int(np.floor(min(y0, y1) - radius)) - top)
            max_y = min(self.height, int(np.ceil(max(y0, y1) + radius)) + 1 - top)
            if max_x <= min_x or max_y <= min_y:
                self.applied_strokes.append(deepcopy(stroke))
                continue

            yy, xx = np.mgrid[min_y:max_y, min_x:max_x].astype(np.float32)
            xx += left
            yy += top

            dist, ux, uy = _segment_distance(xx, yy, x0, y0, x1, y1)
            falloff = np.clip(1.0 - dist / radius, 0.0, 1.0) ** 2
            amount = strength * falloff

            self.disp_x[min_y:max_y, min_x:max_x] += ux * amount
            self.disp_y[min_y:max_y, min_x:max_x] += uy * amount
            if strength != 0.0 and (x0 != x1 or y0 != y1):
                self._has_displacement = True
            self.applied_strokes.append(deepcopy(stroke))

    def add_protection(self, new_protection: List[Dict], left: int, top: int,
                       right: int, bottom: int):
        """Обнулить смещение внутри новых защитных зон."""
        for area in new_protection[len(self.applied_protection):]:
            cx = float(area["x"])
            cy = float(area["y"])
            radius = max(1.0, float(area.get("radius", 40.0)))

            min_x = max(0, int(np.floor(cx - radius)) - left)
            max_x = min(self.width, int(np.ceil(cx + radius)) + 1 - left)
            min_y = max(0, int(np.floor(cy - radius)) - top)
            max_y = min(self.height, int(np.ceil(cy + radius)) + 1 - top)
            if max_x <= min_x or max_y <= min_y:
                self.applied_protection.append(deepcopy(area))
                continue

            sub_xx = np.arange(min_x + left, max_x + left, dtype=np.float32)
            sub_yy = np.arange(min_y + top, max_y + top, dtype=np.float32)
            grid_x, grid_y = np.meshgrid(sub_xx, sub_yy)
            inside = (grid_x - cx) ** 2 + (grid_y - cy) ** 2 <= radius * radius
            self.disp_x[min_y:max_y, min_x:max_x][inside] = 0.0
            self.disp_y[min_y:max_y, min_x:max_x][inside] = 0.0
            self.applied_protection.append(deepcopy(area))

    def apply_to_region(self, base_pixels: np.ndarray, left: int, top: int,
                        right: int, bottom: int,
                        width: int, height: int) -> np.ndarray:
        """Применить накопленное поле смещений к региону base_pixels.

        Возвращает изменённые пиксели для региона [top:bottom, left:right].
        Пиксели с нулевым смещением остаются точно исходными.
        """
        if not self._has_displacement:
            return base_pixels[top:bottom, left:right].copy()

        # Координатные сетки храним как одномерные строки/столбцы:
        # вычитание displacement автоматически создаёт нужный 2D-массив.
        # Это не выделяет два дополнительных полноразмерных массива xx/yy.
        yy = np.arange(top, bottom, dtype=np.float32)[:, None]
        xx = np.arange(left, right, dtype=np.float32)[None, :]

        mx = xx - self.disp_x[top:bottom, left:right]
        my = yy - self.disp_y[top:bottom, left:right]

        # Bilinear sample из base_pixels (H×W×4).
        # Clip выполняем на месте, не создавая ещё две копии координат.
        np.clip(mx, 0.0, float(width - 1), out=mx)
        np.clip(my, 0.0, float(height - 1), out=my)
        # Для размеров обычных фотографий int32 достаточно и вдвое
        # уменьшает память четырёх индексных массивов относительно int64.
        x0 = np.floor(mx).astype(np.int32)
        y0 = np.floor(my).astype(np.int32)
        x1 = np.clip(x0 + 1, 0, width - 1)
        y1 = np.clip(y0 + 1, 0, height - 1)
        x0 = np.clip(x0, 0, width - 1)
        y0 = np.clip(y0, 0, height - 1)
        # NumPy повышает разность float32 и int32 до float64,
        # сохраняя прежнюю точность билинейной интерполяции.
        fx = (mx - x0)[..., None]
        fy = (my - y0)[..., None]
        top_s = base_pixels[y0, x0] * (1.0 - fx) + base_pixels[y0, x1] * fx
        bottom_s = base_pixels[y1, x0] * (1.0 - fx) + base_pixels[y1, x1] * fx
        sampled = top_s * (1.0 - fy) + bottom_s * fy

        out = np.clip(np.rint(sampled), 0, 255).astype(np.uint8)

        # Пиксели с нулевым смещением остаются точно исходными.
        zero = (self.disp_x[top:bottom, left:right] == 0.0) & \
               (self.disp_y[top:bottom, left:right] == 0.0)
        out[zero] = base_pixels[top:bottom, left:right][zero]

        return out


# Модульный кэш аккумулятора пластики (один на сессию — достаточно для
# типичного сценария, когда пользователь рисует штрихи подряд на одном слое).
_warp_lock = RLock()
_warp_accumulator_cache: Optional[WarpAccumulator] = None
_warp_cache_key: Optional[Tuple[int, str]] = None


def _polyline_displacement(xx, yy, points, radius, strength):
    """One force field per polyline; collinear event subdivisions do not add force."""
    shape = np.broadcast_shapes(np.shape(xx), np.shape(yy))
    best_dist = np.full(shape, np.inf, dtype=np.float32)
    best_x = np.zeros(shape, dtype=np.float32)
    best_y = np.zeros(shape, dtype=np.float32)
    pts = np.asarray(points, dtype=np.float32).reshape(-1, 2)
    for a, b in zip(pts[:-1], pts[1:]):
        vx, vy = float(b[0] - a[0]), float(b[1] - a[1])
        length = float(np.hypot(vx, vy))
        if length <= 1e-6:
            continue
        dist, _, _ = _segment_distance(xx, yy, float(a[0]), float(a[1]),
                                       float(b[0]), float(b[1]))
        take = dist < best_dist
        best_dist[take] = dist[take]
        best_x[take], best_y[take] = vx / length, vy / length
    amount = float(strength) * np.clip(1.0 - best_dist / max(1.0, float(radius)), 0.0, 1.0) ** 2
    return best_x * amount, best_y * amount


def _segment_distance(xx, yy, x0, y0, x1, y1):
    """Расстояние от точек сетки до отрезка (x0,y0)-(x1,y1)."""
    vx, vy = x1 - x0, y1 - y0
    length_sq = vx * vx + vy * vy
    if length_sq <= 1e-9:
        return np.sqrt((xx - x0) ** 2 + (yy - y0) ** 2), 0.0, 0.0
    t = ((xx - x0) * vx + (yy - y0) * vy) / length_sq
    t = np.clip(t, 0.0, 1.0)
    proj_x = x0 + t * vx
    proj_y = y0 + t * vy
    dist = np.sqrt((xx - proj_x) ** 2 + (yy - proj_y) ** 2)
    norm = np.sqrt(length_sq)
    return dist, vx / norm, vy / norm


def _affected_region(strokes, protection, width, height):
    """Объединённый bounding box всех штрихов и защит, либо None."""
    boxes = []
    for stroke in strokes:
        radius = max(1.0, float(stroke.get("radius", 40.0)))
        if stroke.get("points"):
            points = np.asarray(stroke["points"], dtype=np.float32).reshape(-1, 2)
            if len(points):
                boxes.append((float(points[:, 0].min()) - radius,
                              float(points[:, 1].min()) - radius,
                              float(points[:, 0].max()) + radius,
                              float(points[:, 1].max()) + radius))
        else:
            x0, y0 = float(stroke["x0"]), float(stroke["y0"])
            x1, y1 = float(stroke["x1"]), float(stroke["y1"])
            boxes.append((min(x0, x1) - radius, min(y0, y1) - radius,
                          max(x0, x1) + radius, max(y0, y1) + radius))
    for area in protection:
        radius = max(1.0, float(area.get("radius", 40.0)))
        cx, cy = float(area["x"]), float(area["y"])
        boxes.append((cx - radius, cy - radius, cx + radius, cy + radius))
    if not boxes:
        return None
    left = max(0, int(np.floor(min(b[0] for b in boxes))))
    top = max(0, int(np.floor(min(b[1] for b in boxes))))
    right = min(width, int(np.ceil(max(b[2] for b in boxes))) + 1)
    bottom = min(height, int(np.ceil(max(b[3] for b in boxes))) + 1)
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def warp_displacement(xx: np.ndarray, yy: np.ndarray, recipe: Optional[Dict]):
    """Вычислить поле смещений ``(disp_x, disp_y)`` для произвольной сетки координат.

    Использует ту же формулу, что и ``WarpEngine.apply``: сумма штрихов с
    квадратичным затуханием по радиусу и обнулением внутри областей защиты.
    """
    xx_f = np.asarray(xx, dtype=np.float32)
    yy_f = np.asarray(yy, dtype=np.float32)
    disp_x = np.zeros_like(xx_f, dtype=np.float32)
    disp_y = np.zeros_like(yy_f, dtype=np.float32)
    if is_neutral_warp(recipe) or xx_f.size == 0:
        return disp_x, disp_y

    min_gx = float(xx_f.min())
    max_gx = float(xx_f.max())
    min_gy = float(yy_f.min())
    max_gy = float(yy_f.max())

    for stroke in recipe.get("strokes", ()):
        if stroke.get("points"):
            points = np.asarray(stroke["points"], dtype=np.float32).reshape(-1, 2)
            if len(points) >= 2:
                radius = max(1.0, float(stroke.get("radius", 40.0)))
                strength = float(stroke.get("strength", 20.0))
                if (points[:, 0].max() + radius >= min_gx and points[:, 0].min() - radius <= max_gx
                        and points[:, 1].max() + radius >= min_gy and points[:, 1].min() - radius <= max_gy):
                    dx, dy = _polyline_displacement(xx_f, yy_f, points, radius, strength)
                    disp_x += dx; disp_y += dy
            continue
        x0 = float(stroke["x0"])
        y0 = float(stroke["y0"])
        x1 = float(stroke["x1"])
        y1 = float(stroke["y1"])
        radius = max(1.0, float(stroke.get("radius", 40.0)))
        if (
            max(x0, x1) + radius < min_gx
            or min(x0, x1) - radius > max_gx
            or max(y0, y1) + radius < min_gy
            or min(y0, y1) - radius > max_gy
        ):
            continue
        strength = float(stroke.get("strength", 20.0))
        dist, ux, uy = _segment_distance(xx_f, yy_f, x0, y0, x1, y1)
        falloff = np.clip(1.0 - dist / radius, 0.0, 1.0) ** 2
        amount = strength * falloff
        disp_x += ux * amount
        disp_y += uy * amount

    for area in recipe.get("protection", ()):
        cx = float(area["x"])
        cy = float(area["y"])
        radius = max(1.0, float(area.get("radius", 40.0)))
        if (
            cx + radius < min_gx
            or cx - radius > max_gx
            or cy + radius < min_gy
            or cy - radius > max_gy
        ):
            continue
        inside = (xx_f - cx) ** 2 + (yy_f - cy) ** 2 <= radius * radius
        disp_x[inside] = 0.0
        disp_y[inside] = 0.0

    return disp_x, disp_y


def warp_source_coords(xx: np.ndarray, yy: np.ndarray, recipe: Optional[Dict],
                       width: int, height: int):
    """Перевести видимые координаты после пластики в исходные (до пластики).

    Возвращает ``(src_x, src_y, moved_mask)``, повторяя инверсную выборку и
    краевой clamp ``WarpEngine.apply``.
    """
    xx_f = np.asarray(xx, dtype=np.float32)
    yy_f = np.asarray(yy, dtype=np.float32)
    recipe_strokes = (recipe or {}).get("strokes", ())
    if (_gegl_selected() and recipe_strokes and all(
            stroke.get("points") for stroke in recipe_strokes)):
        try:
            from gegl_warp_backend import displacement_for_recipe
            field = displacement_for_recipe(recipe, int(width), int(height))
            qx = np.clip(xx_f, 0.0, float(max(0, int(width) - 1)))
            qy = np.clip(yy_f, 0.0, float(max(0, int(height) - 1)))
            x0 = np.floor(qx).astype(np.int32); y0 = np.floor(qy).astype(np.int32)
            x1 = np.minimum(x0 + 1, int(width) - 1)
            y1 = np.minimum(y0 + 1, int(height) - 1)
            fx = (qx - x0)[..., None]; fy = (qy - y0)[..., None]
            top = field[y0, x0] * (1.0 - fx) + field[y0, x1] * fx
            bottom = field[y1, x0] * (1.0 - fx) + field[y1, x1] * fx
            sampled = top * (1.0 - fy) + bottom * fy
            delta_x = sampled[..., 0]
            delta_y = sampled[..., 1]
            moved = (delta_x != 0.0) | (delta_y != 0.0)
            return ((xx_f + delta_x).astype(np.float32, copy=False),
                    (yy_f + delta_y).astype(np.float32, copy=False), moved)
        except Exception as exc:
            global _gegl_fallback_logged
            if not _gegl_fallback_logged:
                _LOG.warning("GEGL displacement field unavailable; using legacy coordinates: %s", exc)
                _gegl_fallback_logged = True
    disp_x, disp_y = warp_displacement(xx_f, yy_f, recipe)
    moved = (disp_x != 0.0) | (disp_y != 0.0)
    if not np.any(moved):
        return xx_f.copy(), yy_f.copy(), moved
    src_x = np.where(moved, np.clip(xx_f - disp_x, 0.0, float(max(0, width - 1))), xx_f)
    src_y = np.where(moved, np.clip(yy_f - disp_y, 0.0, float(max(0, height - 1))), yy_f)
    return src_x.astype(np.float32, copy=False), src_y.astype(np.float32, copy=False), moved


def _bilinear_sample(src, mx, my):
    """Bilinear-выборка из src (H×W×4) по локальным координатам mx,my с краевым clamp."""
    height, width = src.shape[:2]
    if height <= 0 or width <= 0:
        return src.astype(np.float32)
    mx = np.clip(mx, 0.0, float(width - 1))
    my = np.clip(my, 0.0, float(height - 1))
    x0 = np.floor(mx).astype(np.int64)
    y0 = np.floor(my).astype(np.int64)
    x1 = np.clip(x0 + 1, 0, width - 1)
    y1 = np.clip(y0 + 1, 0, height - 1)
    x0 = np.clip(x0, 0, width - 1)
    y0 = np.clip(y0, 0, height - 1)
    fx = (mx - x0)[..., None]
    fy = (my - y0)[..., None]
    top = src[y0, x0] * (1.0 - fx) + src[y0, x1] * fx
    bottom = src[y1, x0] * (1.0 - fx) + src[y1, x1] * fx
    return top * (1.0 - fy) + bottom * fy


class WarpEngine:
    """Локальная деформация слоя воспроизведением рецепта от базового изображения."""

    @staticmethod
    def apply(image: QImage, recipe: Optional[Dict]) -> QImage:
        global _gegl_fallback_logged
        if is_neutral_warp(recipe):
            return image
        recipe_strokes = (recipe or {}).get("strokes", ())
        # Never reinterpret historical segment recipes through a newer graph.
        # Mixed recipes stay on the legacy engine as a whole, preserving order
        # and exact old-file behavior.
        use_gegl = (_gegl_selected() and bool(recipe_strokes) and all(
            stroke.get("points") for stroke in recipe_strokes
        ))
        if use_gegl:
            try:
                from gegl_warp_backend import availability, process_rgba
                ready, detail = availability()
                if not ready:
                    raise RuntimeError(detail)
                rgba = qimage_to_rgba(image)
                out, _field = process_rgba(rgba, recipe)
                return rgba_to_qimage(out)
            except Exception as exc:
                if not _gegl_fallback_logged:
                    _LOG.warning("GEGL Warp unavailable; using compatible CPU warp backend: %s", exc)
                    _gegl_fallback_logged = True
        with _warp_lock:
            return WarpEngine._apply_locked(image, recipe)

    @staticmethod
    def _apply_locked(image: QImage, recipe: Optional[Dict]) -> QImage:
        if is_neutral_warp(recipe):
            return image
        strokes = recipe.get("strokes", [])
        protection = recipe.get("protection", [])
        height, width = image.height(), image.width()
        region = _affected_region(strokes, protection, width, height)
        if region is None:
            return image
        left, top, right, bottom = region

        # --- Кэш аккумулятора: инкрементальное накопление поля смещений ---
        image_key = image.cacheKey()
        recipe_fp = _warp_recipe_fingerprint(strokes, protection)
        cache_key = (image_key, recipe_fp)

        global _warp_accumulator_cache, _warp_cache_key

        acc = _warp_accumulator_cache
        if acc is None or _warp_cache_key != cache_key:
            # Новый кэш: проверим, можем ли переиспользовать старый аккумулятор
            # (если новые штрихи — продолжение старых).
            if (acc is not None
                    and acc.base_image_key == image_key
                    and acc.width == width and acc.height == height
                    and acc._strokes_are_prefix(strokes)
                    and acc._protection_are_prefix(protection)):
                # Инкрементальное обновление: добавляем только новые штрихи.
                acc._cached_result = None
                has_new_strokes = len(strokes) > len(acc.applied_strokes)
                acc.add_strokes(strokes, 0, 0, width, height)
                if has_new_strokes:
                    acc.applied_protection = []
                acc.add_protection(protection, 0, 0, width, height)
            else:
                # Полный пересчёт: создаём новый аккумулятор.
                acc = WarpAccumulator(width, height)
                acc.base_image_key = image_key
                acc.add_strokes(strokes, 0, 0, width, height)
                acc.add_protection(protection, 0, 0, width, height)
            _warp_accumulator_cache = acc
            _warp_cache_key = cache_key

        # Возвращаем кэшированный результат, если он есть.
        if acc._cached_result is not None:
            return acc._cached_result.copy()

        # Смещения могут выбирать пиксели за пределами изменяемого региона.
        base_pixels = qimage_to_rgba(image)

        # Применяем накопленное поле смещений к региону.
        out = acc.apply_to_region(base_pixels, left, top, right, bottom,
                                  width, height)

        if (left, top, right, bottom) == (0, 0, width, height):
            result = rgba_to_qimage(out)
        else:
            # Для частичного региона не создаём ещё две полноразмерные
            # копии NumPy-массива. Копируем QImage (Qt делает detach при
            # получении writable bits) и записываем только изменённый ROI.
            result = image.convertToFormat(QImage.Format.Format_RGBA8888)
            result_rows = np.frombuffer(
                result.bits(), dtype=np.uint8, count=result.sizeInBytes()
            ).reshape(height, result.bytesPerLine())
            result_rows[top:bottom, left * 4:right * 4] = out.reshape(
                bottom - top, (right - left) * 4
            )

        acc._cached_result = result
        return result


def _warp_recipe_fingerprint(strokes: List[Dict],
                             protection: List[Dict]) -> str:
    """Лёгкий отпечаток рецепта пластики для ключа кэша."""
    parts = []
    for s in strokes:
        parts.append(f"S:{s.get('points', (s.get('x0'), s.get('y0'), s.get('x1'), s.get('y1')))}"
                     f":{s.get('radius')}:{s.get('strength')}")
    for p in protection:
        parts.append(f"P:{p.get('x')},{p.get('y')}:{p.get('radius')}")
    return "|".join(parts)
