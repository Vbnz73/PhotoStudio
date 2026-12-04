"""Параметрическая проявка слоя (cv2-free, numpy + QImage).

Часть фундамента прототипа редактора (этап Э1/Э3). Все операции выполняются
над рабочим экземпляром изображения и сохраняют альфа-канал. Нейтральные
параметры (все нули) дают точную identity-операцию: возвращается исходное
изображение без изменений, что гарантирует совместимость с прежним
поведением рендеринга для слоёв без проявки.

Диапазоны параметров: -100..100 (0 — нейтрально). Порядок применения
фиксирован и детерминирован: баланс белого -> экспозиция -> яркость ->
контраст -> света/тени -> насыщенность. Повторный пересчёт всегда выполняется
от базового изображения с актуальным рецептом (не от уже обработанного).
"""

from typing import Dict, Optional

import numpy as np
from PySide6.QtGui import QImage

# Инструменты проявки первого прототипа. Расширение (белые/чёрные точки,
# температура/оттенок, текстура, чёткость, шумоподавление, отдельные цвета,
# кривые/уровни) добавляется новыми ключами без изменения контракта.
DEVELOP_PARAMS = (
    "exposure",
    "brightness",
    "contrast",
    "highlights",
    "shadows",
    "white_balance",
    "saturation",
)


def neutral_develop() -> Dict[str, int]:
    """Нейтральный рецепт проявки (все параметры в нуле)."""
    return {name: 0 for name in DEVELOP_PARAMS}


def is_neutral_develop(params: Optional[Dict[str, int]]) -> bool:
    if not params:
        return True
    return all(int(params.get(name, 0)) == 0 for name in DEVELOP_PARAMS)


def _clamp_params(params: Dict[str, int]) -> Dict[str, float]:
    clamped = {}
    for name in DEVELOP_PARAMS:
        value = float(params.get(name, 0))
        clamped[name] = max(-100.0, min(100.0, value))
    return clamped


def qimage_to_rgba(image: QImage) -> np.ndarray:
    """QImage -> независимый массив H×W×4 (uint8, RGBA)."""
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = rgba.width(), rgba.height()
    rows = np.frombuffer(
        rgba.constBits(), dtype=np.uint8, count=rgba.sizeInBytes()
    ).reshape(height, rgba.bytesPerLine())
    return rows[:, : width * 4].reshape(height, width, 4).copy()


def rgba_to_qimage(pixels: np.ndarray) -> QImage:
    """Массив H×W×4 (uint8) -> QImage RGBA8888 (независимая копия)."""
    pixels = np.ascontiguousarray(pixels, dtype=np.uint8)
    height, width = pixels.shape[:2]
    return QImage(
        pixels.data, width, height, pixels.strides[0],
        QImage.Format.Format_RGBA8888,
    ).copy()


def apply_develop(image: QImage, params: Optional[Dict[str, int]]) -> QImage:
    """Применить проявку к изображению, сохраняя альфа-канал.

    Нейтральные параметры возвращают исходное изображение без копии
    (точная identity). Альфа-канал не изменяется никогда.
    """
    if is_neutral_develop(params):
        return image
    values = _clamp_params(params)
    pixels = qimage_to_rgba(image)
    rgb = pixels[:, :, :3].astype(np.float32)

    # Баланс белого (температура): тёплый +R/-B, холодный -R/+B.
    wb = values["white_balance"]
    if wb != 0.0:
        t = wb / 100.0
        rgb[:, :, 0] *= (1.0 + 0.25 * t)
        rgb[:, :, 2] *= (1.0 - 0.25 * t)

    # Экспозиция: множитель в ступенях (±2 стопа при ±100).
    exposure = values["exposure"]
    if exposure != 0.0:
        rgb *= float(2.0 ** (exposure / 50.0))

    # Яркость: аддитивное смещение.
    brightness = values["brightness"]
    if brightness != 0.0:
        rgb += brightness * 2.55

    # Контраст вокруг средней точки 128.
    contrast = values["contrast"]
    if contrast != 0.0:
        factor = 1.0 + contrast / 100.0
        rgb = (rgb - 128.0) * factor + 128.0

    # Света/тени: коррекция, взвешенная по яркости.
    luminance = (
        0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    )
    highlights = values["highlights"]
    if highlights != 0.0:
        weight = np.clip((luminance - 128.0) / 127.0, 0.0, 1.0)
        rgb += (highlights * 2.55) * weight[:, :, None]
    shadows = values["shadows"]
    if shadows != 0.0:
        weight = np.clip((128.0 - luminance) / 128.0, 0.0, 1.0)
        rgb += (shadows * 2.55) * weight[:, :, None]

    # Насыщенность относительно яркости.
    saturation = values["saturation"]
    if saturation != 0.0:
        factor = 1.0 + saturation / 100.0
        gray = luminance[:, :, None]
        rgb = gray + (rgb - gray) * factor

    pixels[:, :, :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    # Альфа (pixels[:, :, 3]) остаётся нетронутой.
    return rgba_to_qimage(pixels)
