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
    (точная identity). Альфа-канал не изменяется никогда. Исходное
    изображение не изменяется на месте.
    """
    if is_neutral_develop(params):
        return image
    values = _clamp_params(params)
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = rgba.width(), rgba.height()
    out_img = QImage(width, height, QImage.Format.Format_RGBA8888)
    src_rows = np.frombuffer(
        rgba.constBits(), dtype=np.uint8, count=rgba.sizeInBytes()
    ).reshape(height, rgba.bytesPerLine())[:, : width * 4].reshape(height, width, 4)
    dst_rows = np.frombuffer(
        out_img.bits(), dtype=np.uint8, count=out_img.sizeInBytes()
    ).reshape(height, out_img.bytesPerLine())[:, : width * 4].reshape(height, width, 4)

    wb = values["white_balance"]
    exposure = values["exposure"]
    brightness = values["brightness"]
    contrast = values["contrast"]
    highlights = values["highlights"]
    shadows = values["shadows"]
    saturation = values["saturation"]

    # Точные поканальные LUT (256 значений float32) для независимых операций:
    # баланс белого -> экспозиция -> яркость -> контраст.
    ramp = np.arange(256, dtype=np.float32)
    luts = [ramp.copy(), ramp.copy(), ramp.copy()]
    if wb != 0.0:
        t = wb / 100.0
        luts[0] *= np.float32(1.0 + 0.25 * t)
        luts[2] *= np.float32(1.0 - 0.25 * t)
    if exposure != 0.0:
        mult = np.float32(2.0 ** (exposure / 50.0))
        for ch in luts:
            ch *= mult
    if brightness != 0.0:
        add = np.float32(brightness * 2.55)
        for ch in luts:
            ch += add
    if contrast != 0.0:
        factor = np.float32(1.0 + contrast / 100.0)
        for idx in range(3):
            luts[idx] = (luts[idx] - np.float32(128.0)) * factor + np.float32(128.0)

    # Когда света, тени и насыщенность равны 0, luminance не требуется вовсе:
    # применяем готовые uint8-таблицы напрямую без выделения float32-буферов.
    if highlights == 0.0 and shadows == 0.0 and saturation == 0.0:
        u8_luts = [np.clip(np.rint(ch), 0, 255).astype(np.uint8) for ch in luts]
        dst_rows[:, :, 0] = u8_luts[0][src_rows[:, :, 0]]
        dst_rows[:, :, 1] = u8_luts[1][src_rows[:, :, 1]]
        dst_rows[:, :, 2] = u8_luts[2][src_rows[:, :, 2]]
        dst_rows[:, :, 3] = src_rows[:, :, 3]
        return out_img

    # Общий путь с luminance: обрабатываем каналы по одному, чтобы держать
    # в памяти не более двух полноразмерных float32-буферов (luminance + канал)
    # вместо пяти (r, g, b, luminance, tmp).
    luminance = np.empty((height, width), dtype=np.float32)
    tmp = np.empty((height, width), dtype=np.float32)

    # Вычисляем luminance из LUT-обработанных каналов.
    r = luts[0][src_rows[:, :, 0]]
    g = luts[1][src_rows[:, :, 1]]
    b = luts[2][src_rows[:, :, 2]]
    np.multiply(r, np.float32(0.299), out=luminance)
    np.multiply(g, np.float32(0.587), out=tmp)
    luminance += tmp
    np.multiply(b, np.float32(0.114), out=tmp)
    luminance += tmp

    # Высокочастотные коррекции (светы/тени/насыщенность) применяются
    # канал за каналом, переиспользуя r, g, b по очереди.
    for idx, ch in enumerate((r, g, b)):
        if highlights != 0.0:
            np.subtract(luminance, np.float32(128.0), out=tmp)
            tmp /= np.float32(127.0)
            np.clip(tmp, np.float32(0.0), np.float32(1.0), out=tmp)
            tmp *= np.float32(highlights * 2.55)
            ch += tmp
        if shadows != 0.0:
            np.subtract(np.float32(128.0), luminance, out=tmp)
            tmp /= np.float32(128.0)
            np.clip(tmp, np.float32(0.0), np.float32(1.0), out=tmp)
            tmp *= np.float32(shadows * 2.55)
            ch += tmp
        if saturation != 0.0:
            factor = np.float32(1.0 + saturation / 100.0)
            ch -= luminance
            ch *= factor
            ch += luminance

        np.rint(ch, out=ch)
        np.clip(ch, np.float32(0.0), np.float32(255.0), out=ch)
        dst_rows[:, :, idx] = ch
    # Альфа (src_rows[:, :, 3]) остаётся нетронутой.
    dst_rows[:, :, 3] = src_rows[:, :, 3]
    return out_img
