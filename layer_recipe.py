"""Рецепт обработки слоя: геометрия, проявка, пластика, ретушь.

Этап Э1. Рецепт хранится в metadata слоя (ключ "recipe") и принадлежит
документу, а не GUI-контроллеру. Базовое изображение слоя остаётся
неизменяемым; рецепт применяется при рендеринге поверх базы. Повторное
изменение параметров пересчитывается от базы с актуальным рецептом.

Порядок применения фиксирован: геометрия -> пластика -> ретушь -> проявка.
Нейтральный рецепт (или его отсутствие) возвращает базовое изображение без
изменений — точная совместимость с прежним рендерингом.

Модуль cv2-free (numpy + PySide6), пригоден для headless-проверки.
"""

import json
from typing import Dict, Optional

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QTransform

from develop_engine import (
    apply_develop,
    is_neutral_develop,
    neutral_develop,
    qimage_to_rgba,
    rgba_to_qimage,
)
from warp_engine import WarpEngine, empty_warp, is_neutral_warp

RECIPE_KEY = "recipe"
RECIPE_VERSION = 1


# Единый диапазон масштаба слоя для рецепта, полей ввода и мыши: раньше
# манипулятор клэмпил к 0.1, а контроллер — к 0.05, и значение «прыгало».
SCALE_MIN = 0.05
SCALE_MAX = 5.0


def neutral_geometry() -> Dict[str, float]:
    return {"dx": 0.0, "dy": 0.0, "scale": 1.0, "rotation": 0.0}


def empty_retouch() -> Dict[str, list]:
    return {"strokes": []}


def default_recipe() -> Dict:
    return {
        "version": RECIPE_VERSION,
        "geometry": neutral_geometry(),
        "develop": neutral_develop(),
        "warp": empty_warp(),
        "retouch": empty_retouch(),
    }


def is_neutral_geometry(geometry: Optional[Dict]) -> bool:
    if not geometry:
        return True
    return (
        float(geometry.get("dx", 0.0)) == 0.0
        and float(geometry.get("dy", 0.0)) == 0.0
        and float(geometry.get("scale", 1.0)) == 1.0
        and float(geometry.get("rotation", 0.0)) == 0.0
    )


def is_neutral_retouch(retouch: Optional[Dict]) -> bool:
    if not retouch:
        return True
    return not retouch.get("strokes")


def is_neutral_recipe(recipe: Optional[Dict]) -> bool:
    if not recipe:
        return True
    return (
        is_neutral_geometry(recipe.get("geometry"))
        and is_neutral_develop(recipe.get("develop"))
        and is_neutral_warp(recipe.get("warp"))
        and is_neutral_retouch(recipe.get("retouch"))
    )


def recipe_fingerprint(recipe: Optional[Dict]) -> str:
    """Стабильный отпечаток рецепта для ключа кэша рендеринга."""
    if not recipe:
        return ""
    return json.dumps(recipe, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def apply_geometry(image: QImage, geometry: Optional[Dict]) -> QImage:
    """Перемещение/масштаб/поворот содержимого слоя на прозрачном холсте.

    Нейтральная геометрия возвращает исходное изображение без изменений.
    Преобразование выполняется вокруг центра холста со смещением (dx, dy).
    """
    if is_neutral_geometry(geometry):
        return image
    geometry = geometry or {}
    dx = float(geometry.get("dx", 0.0))
    dy = float(geometry.get("dy", 0.0))
    scale = max(0.01, float(geometry.get("scale", 1.0)))
    rotation = float(geometry.get("rotation", 0.0))
    width, height = image.width(), image.height()
    source = image.convertToFormat(QImage.Format.Format_RGBA8888)
    result = QImage(width, height, QImage.Format.Format_RGBA8888)
    result.fill(Qt.GlobalColor.transparent)
    cx, cy = width / 2.0, height / 2.0
    transform = QTransform()
    transform.translate(cx + dx, cy + dy)
    transform.rotate(rotation)
    transform.scale(scale, scale)
    transform.translate(-cx, -cy)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setTransform(transform)
    painter.drawImage(QPointF(0, 0), source)
    painter.end()
    return result


def _box_blur_rgb(rgb: np.ndarray, radius: int) -> np.ndarray:
    """Быстрый box-blur через интегральное изображение (cv2-free)."""
    if radius < 1:
        return rgb.copy()
    height, width = rgb.shape[:2]
    k = 2 * radius + 1
    padded = np.pad(rgb, ((radius + 1, radius), (radius + 1, radius), (0, 0)), mode="edge")
    integral = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1, 3), dtype=np.float64)
    integral[1:, 1:] = np.cumsum(np.cumsum(padded.astype(np.float64), axis=0), axis=1)
    y0 = 0
    y1 = k
    x0 = 0
    x1 = k
    total = (
        integral[y1:y1 + height, x1:x1 + width]
        - integral[y0:y0 + height, x1:x1 + width]
        - integral[y1:y1 + height, x0:x0 + width]
        + integral[y0:y0 + height, x0:x0 + width]
    )
    return total / float(k * k)


def apply_retouch(image: QImage, retouch: Optional[Dict]) -> QImage:
    """Локальное сглаживание кожи (рабочий инструмент ретуши прототипа).

    Каждый штрих сглаживает круговую область с плавным затуханием; альфа
    сохраняется. Нейтральная ретушь возвращает исходное изображение.
    """
    if is_neutral_retouch(retouch):
        return image
    strokes = retouch.get("strokes", [])
    height, width = image.height(), image.width()
    # Как и в пластике, работаем только внутри объединённого bounding box
    # штрихов: на фото 5472×3648 полноразмерные float-массивы требовали
    # гигабайты памяти на один штрих.
    left = max(0, int(np.floor(min(float(s["x"]) - max(1.0, float(s.get("radius", 20.0))) for s in strokes))))
    top = max(0, int(np.floor(min(float(s["y"]) - max(1.0, float(s.get("radius", 20.0))) for s in strokes))))
    right = min(width, int(np.ceil(max(float(s["x"]) + max(1.0, float(s.get("radius", 20.0))) for s in strokes))) + 1)
    bottom = min(height, int(np.ceil(max(float(s["y"]) + max(1.0, float(s.get("radius", 20.0))) for s in strokes))) + 1)
    if right <= left or bottom <= top:
        return image
    full = image.copy(left, top, right - left, bottom - top)
    pixels = qimage_to_rgba(full)
    local_height, local_width = pixels.shape[:2]
    rgb = pixels[:, :, :3].astype(np.float32)
    yy, xx = np.mgrid[0:local_height, 0:local_width].astype(np.float32)
    xx += left
    yy += top
    for stroke in strokes:
        cx = float(stroke["x"])
        cy = float(stroke["y"])
        radius = max(1.0, float(stroke.get("radius", 20.0)))
        strength = max(0.0, min(1.0, float(stroke.get("strength", 50.0)) / 100.0))
        min_x = max(left, int(np.floor(cx - radius))) - left
        max_x = min(left + local_width, int(np.ceil(cx + radius)) + 1) - left
        min_y = max(top, int(np.floor(cy - radius))) - top
        max_y = min(top + local_height, int(np.ceil(cy + radius)) + 1) - top
        if max_x <= min_x or max_y <= min_y:
            continue
        sub = rgb[min_y:max_y, min_x:max_x]
        blur_radius = max(1, int(radius / 3.0))
        blurred = _box_blur_rgb(sub, blur_radius)
        sub_xx = xx[min_y:max_y, min_x:max_x]
        sub_yy = yy[min_y:max_y, min_x:max_x]
        dist = np.sqrt((sub_xx - cx) ** 2 + (sub_yy - cy) ** 2)
        falloff = np.clip(1.0 - dist / radius, 0.0, 1.0)
        weight = (strength * falloff)[:, :, None]
        rgb[min_y:max_y, min_x:max_x] = sub * (1.0 - weight) + blurred * weight
    pixels[:, :, :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    patched = rgba_to_qimage(pixels)
    if (left, top, right, bottom) == (0, 0, width, height):
        return patched
    result = image.copy()
    painter = QPainter(result)
    painter.drawImage(left, top, patched)
    painter.end()
    return result


def apply_recipe(image: QImage, recipe: Optional[Dict], *, warp_diagnostic: bool = True) -> QImage:
    """Применить полный рецепт слоя к базовому изображению.

    Нейтральный рецепт возвращает базу без изменений (точная identity).
    Иначе база конвертируется в RGBA8888 и последовательно проходит
    геометрию, пластику, ретушь и проявку. Альфа-канал сохраняется.
    """
    if is_neutral_recipe(recipe):
        return image
    recipe = recipe or {}
    working = image.convertToFormat(QImage.Format.Format_RGBA8888)
    working = apply_geometry(working, recipe.get("geometry"))
    working = WarpEngine.apply(
        working, recipe.get("warp"), diagnostic=warp_diagnostic
    )
    working = apply_retouch(working, recipe.get("retouch"))
    working = apply_develop(working, recipe.get("develop"))
    return working
