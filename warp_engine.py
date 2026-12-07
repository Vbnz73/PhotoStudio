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

from typing import Dict, List, Optional

import numpy as np
from PySide6.QtGui import QImage

from develop_engine import qimage_to_rgba, rgba_to_qimage


def empty_warp() -> Dict[str, List]:
    return {"strokes": [], "protection": []}


def is_neutral_warp(recipe: Optional[Dict]) -> bool:
    if not recipe:
        return True
    return not recipe.get("strokes")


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
        if is_neutral_warp(recipe):
            return image
        strokes = recipe.get("strokes", [])
        protection = recipe.get("protection", [])
        height, width = image.height(), image.width()
        region = _affected_region(strokes, protection, width, height)
        if region is None:
            return image
        # Работаем только внутри объединённого bounding box штрихов. На фото
        # 5472×3648 это десятки мегабайт вместо многих гигабайт: раньше
        # массивы создавались на всё изображение, и одна кисть пластики могла
        # убить процесс по памяти.
        left, top, right, bottom = region
        if (left, top, right, bottom) == (0, 0, width, height):
            base_pixels = qimage_to_rgba(image)
        else:
            base_pixels = qimage_to_rgba(image.copy(left, top, right - left,
                                                    bottom - top))
        pixels = base_pixels
        local_height, local_width = pixels.shape[:2]
        yy, xx = np.mgrid[0:local_height, 0:local_width].astype(np.float32)
        xx += left
        yy += top
        disp_x = np.zeros((local_height, local_width), dtype=np.float32)
        disp_y = np.zeros((local_height, local_width), dtype=np.float32)

        for stroke in strokes:
            x0 = float(stroke["x0"])
            y0 = float(stroke["y0"])
            x1 = float(stroke["x1"])
            y1 = float(stroke["y1"])
            radius = max(1.0, float(stroke.get("radius", 40.0)))
            strength = float(stroke.get("strength", 20.0))
            # Ограничиваем работу bounding box'ом штриха (локальность + скорость).
            min_x = max(0, int(np.floor(min(x0, x1) - radius)) - left)
            max_x = min(local_width, int(np.ceil(max(x0, x1) + radius)) + 1 - left)
            min_y = max(0, int(np.floor(min(y0, y1) - radius)) - top)
            max_y = min(local_height, int(np.ceil(max(y0, y1) + radius)) + 1 - top)
            if max_x <= min_x or max_y <= min_y:
                continue
            sub_xx = xx[min_y:max_y, min_x:max_x]
            sub_yy = yy[min_y:max_y, min_x:max_x]
            dist, ux, uy = _segment_distance(sub_xx, sub_yy, x0, y0, x1, y1)
            falloff = np.clip(1.0 - dist / radius, 0.0, 1.0) ** 2
            amount = strength * falloff
            disp_x[min_y:max_y, min_x:max_x] += ux * amount
            disp_y[min_y:max_y, min_x:max_x] += uy * amount

        # Области защиты: смещение обнуляется внутри защищённых кругов.
        for area in protection:
            cx = float(area["x"])
            cy = float(area["y"])
            radius = max(1.0, float(area.get("radius", 40.0)))
            min_x = max(0, int(np.floor(cx - radius)) - left)
            max_x = min(local_width, int(np.ceil(cx + radius)) + 1 - left)
            min_y = max(0, int(np.floor(cy - radius)) - top)
            max_y = min(local_height, int(np.ceil(cy + radius)) + 1 - top)
            if max_x <= min_x or max_y <= min_y:
                continue
            sub_xx = xx[min_y:max_y, min_x:max_x]
            sub_yy = yy[min_y:max_y, min_x:max_x]
            inside = (sub_xx - cx) ** 2 + (sub_yy - cy) ** 2 <= radius * radius
            disp_x[min_y:max_y, min_x:max_x][inside] = 0.0
            disp_y[min_y:max_y, min_x:max_x][inside] = 0.0

        if not (np.any(disp_x) or np.any(disp_y)):
            return image

        # Инверсная выборка: чтобы сдвинуть содержимое в направлении (ux,uy),
        # берём пиксели из (x - disp_x, y - disp_y) в локальных координатах
        # вырезанного патча-источника.
        mx = xx - disp_x
        my = yy - disp_y
        src_left = min(left, max(0, int(np.floor(float(mx.min())))))
        src_top = min(top, max(0, int(np.floor(float(my.min())))))
        src_right = max(right, min(width, int(np.ceil(float(mx.max()))) + 1))
        src_bottom = max(bottom, min(height, int(np.ceil(float(my.max()))) + 1))
        if (src_left, src_top, src_right, src_bottom) == (left, top, right, bottom):
            src_pixels = pixels
        elif (src_left, src_top, src_right, src_bottom) == (0, 0, width, height):
            src_pixels = qimage_to_rgba(image)
        else:
            src_pixels = qimage_to_rgba(
                image.copy(src_left, src_top, src_right - src_left,
                           src_bottom - src_top)
            )
        sampled = _bilinear_sample(
            src_pixels.astype(np.float32),
            mx - src_left,
            my - src_top,
        )
        out = np.clip(np.rint(sampled), 0, 255).astype(np.uint8)
        # Пиксели с нулевым смещением остаются точно исходными.
        zero = (disp_x == 0.0) & (disp_y == 0.0)
        out[zero] = pixels[zero]
        if (left, top, right, bottom) == (0, 0, width, height):
            return rgba_to_qimage(out)
        # Склеиваем: вне воздействия остаются ровно исходные пиксели.
        result = qimage_to_rgba(image)
        result[top:bottom, left:right] = out
        return rgba_to_qimage(result)
