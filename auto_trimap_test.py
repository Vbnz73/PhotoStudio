
from pathlib import Path

import cv2
import numpy as np


# Папка эксперимента
ROOT = Path(__file__).resolve().parent

SOURCE = ROOT / "portrait_source_generated.png"

OUTPUT_MASK = ROOT / "portrait_grabcut_auto_mask.png"
OUTPUT_TRIMAP = ROOT / "portrait_trimap_auto.png"


def read_image(path):
    """Чтение изображения с поддержкой кириллических путей."""
    data = np.frombuffer(path.read_bytes(), dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def save_image(path, image):
    """Сохранение изображения с поддержкой кириллических путей."""
    extension = path.suffix
    success, encoded = cv2.imencode(extension, image)

    if not success:
        raise RuntimeError(f"Не удалось сохранить: {path}")

    path.write_bytes(encoded.tobytes())


def create_trimap(photo):
    height, width = photo.shape[:2]

    print(f"Размер фотографии: {width} x {height}")
    print("Запускаю GrabCut...")

    # Прямоугольник охватывает почти всю фотографию.
    # Края изображения служат начальными ориентирами фона.
    margin_x = max(2, int(width * 0.03))
    margin_y = max(2, int(height * 0.03))

    rect = (
        margin_x,
        margin_y,
        width - 2 * margin_x,
        height - 2 * margin_y,
    )

    # Начальная маска GrabCut
    grabcut_mask = np.zeros((height, width), np.uint8)

    bg_model = np.zeros((1, 65), np.float64)
    fg_model = np.zeros((1, 65), np.float64)

    cv2.grabCut(
        photo,
        grabcut_mask,
        rect,
        bg_model,
        fg_model,
        5,
        cv2.GC_INIT_WITH_RECT,
    )

    # Объединяем вероятный и точно определённый передний план.
    foreground = np.where(
        (grabcut_mask == cv2.GC_FGD) |
        (grabcut_mask == cv2.GC_PR_FGD),
        255,
        0,
    ).astype(np.uint8)

    # Внутри объекта создаём надёжную белую область.
    # Вокруг контура оставляем серую неопределённую зону.
    kernel_erode = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (5, 5)
    )

    kernel_dilate = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (11, 11)
    )

    sure_foreground = cv2.erode(
        foreground, kernel_erode, iterations=1
    )

    expanded_foreground = cv2.dilate(
        foreground, kernel_dilate, iterations=1
    )

    # Начальная tri-map:
    # 255 — точно объект
    # 128 — неопределённая область
    # 0   — точно фон
    trimap = np.zeros((height, width), np.uint8)

    trimap[expanded_foreground > 0] = 128
    trimap[sure_foreground > 0] = 255

    return foreground, trimap


def main():
    if not SOURCE.exists():
        raise FileNotFoundError(f"Не найдена фотография: {SOURCE}")

    photo = read_image(SOURCE)

    if photo is None:
        raise RuntimeError("Не удалось прочитать исходную фотографию")

    mask, trimap = create_trimap(photo)

    save_image(OUTPUT_MASK, mask)
    save_image(OUTPUT_TRIMAP, trimap)

    print()
    print("Готово!")
    print(f"Маска GrabCut: {OUTPUT_MASK.name}")
    print(f"Автоматическая tri-map: {OUTPUT_TRIMAP.name}")

    total = trimap.size

    print()
    print("Распределение tri-map:")
    print(f"Объект: {np.count_nonzero(trimap == 255) / total * 100:.1f}%")
    print(f"Неизвестно: {np.count_nonzero(trimap == 128) / total * 100:.1f}%")
    print(f"Фон: {np.count_nonzero(trimap == 0) / total * 100:.1f}%")


if __name__ == "__main__":
    main()
