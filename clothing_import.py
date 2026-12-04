"""Импорт одежды в документ как независимого слоя (этап Э2).

Импорт создаёт отдельный слой с собственным БАЗОВЫМ изображением (копия
пикселей PNG, размещённая на прозрачном холсте размера документа) и
прозрачностью. После импорта одежда — самостоятельные данные документа,
а не ссылка на файл каталога: удаление/правка каталога не влияет на слой.

Базовое изображение неизменяемо рецептами обработки; геометрия (перемещение,
масштаб, поворот), проявка и пластика применяются при рендеринге поверх базы.
Повторное использование материала на одной фотографии создаёт независимые
слои; экземпляры в разных документах не влияют друг на друга.

Модуль cv2-free (QImage), пригоден для headless-проверки.
"""

import uuid
from typing import Optional, Union

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter

from photo_document import PhotoDocument, PhotoLayer
from layer_recipe import default_recipe

CLOTHING_ROLE = "clothing"


def _load_source(source: Union[str, QImage]) -> QImage:
    if isinstance(source, QImage):
        image = source
    else:
        image = QImage(source)
    if image.isNull():
        raise ValueError("Не удалось прочитать изображение одежды")
    return image.convertToFormat(QImage.Format.Format_RGBA8888)


def _place_on_canvas(source: QImage, canvas_size, fit: bool = True) -> QImage:
    """Разместить исходник одежды на прозрачном холсте размера документа.

    fit=True — вписать с сохранением пропорций (центрирование); иначе —
    нативный размер с центрированием. Прозрачность исходника сохраняется.
    """
    width, height = canvas_size.width(), canvas_size.height()
    canvas = QImage(width, height, QImage.Format.Format_RGBA8888)
    canvas.fill(Qt.GlobalColor.transparent)
    placed = source
    if fit and (source.width() > width or source.height() > height):
        placed = source.scaled(
            width, height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    x = (width - placed.width()) / 2.0
    y = (height - placed.height()) / 2.0
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.drawImage(QPointF(x, y), placed)
    painter.end()
    return canvas


def import_clothing(document: PhotoDocument, source: Union[str, QImage],
                    name: str = "Одежда", fit: bool = True,
                    source_name: Optional[str] = None) -> str:
    """Импортировать одежду как новый независимый слой; вернуть layer_id.

    Слой размещается выше working-image (фотографии), чтобы одежда
    композитилась поверх фото. Защищённые служебные слои не затрагиваются.
    """
    image = _load_source(source)
    base = _place_on_canvas(image, document.canvas_size, fit=fit)
    layer_id = f"clothing-{uuid.uuid4().hex[:8]}"
    metadata = {
        "role": CLOTHING_ROLE,
        "recipe": default_recipe(),
        "source_name": source_name or name,
    }
    layer = PhotoLayer(base, name=name, layer_id=layer_id, metadata=metadata)
    document.add_layer(layer)
    # Позиционируем поверх фотографии и ранее добавленных пользовательских
    # слоёв, но ниже защищённых служебных слоёв (белый холст, уголок штампа).
    protected_roles = {"outside-original-white-canvas", "protected-stamp-corner"}
    layers = list(document.layers)
    layer_ids = [item.layer_id for item in layers]
    current_index = layer_ids.index(layer_id)
    target_index = current_index
    for idx, item in enumerate(layers):
        if item.layer_id == layer_id:
            continue
        if item.metadata.get("role") in protected_roles:
            target_index = idx
            break
    if "working-image" in layer_ids:
        photo_index = layer_ids.index("working-image")
        if target_index <= photo_index:
            target_index = photo_index + 1
    if current_index != target_index:
        document.move_layer(layer_id, target_index)
    return layer_id


def replace_clothing(document: PhotoDocument, layer_id: str,
                     source: Union[str, QImage], fit: bool = True) -> None:
    """Заменить базовое изображение слоя одежды другим PNG.

    Явная пользовательская замена гарнитура: база заменяется, рецепт
    сбрасывается к нейтральному. Фотография и другие слои не затрагиваются.
    """
    layer = document.get_layer(layer_id)
    if layer.metadata.get("role") != CLOTHING_ROLE:
        raise ValueError("Слой не является слоем одежды")
    image = _load_source(source)
    base = _place_on_canvas(image, document.canvas_size, fit=fit)
    document.replace_layer_image(layer_id, base)
    document.update_layer_metadata(layer_id, {"recipe": default_recipe()})


def remove_clothing(document: PhotoDocument, layer_id: str) -> None:
    """Удалить слой одежды из документа (исходник каталога не затрагивается)."""
    layer = document.get_layer(layer_id)
    if layer.metadata.get("role") != CLOTHING_ROLE:
        raise ValueError("Слой не является слоем одежды")
    document.remove_layer(layer_id)


def is_clothing_layer(layer: PhotoLayer) -> bool:
    return layer.metadata.get("role") == CLOTHING_ROLE
