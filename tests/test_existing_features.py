"""Регрессионные тесты: документ/слои и рабочая область разметки.

Проверяют, что добавление режима обработки не сломало основу,
на которой стоят кадрирование, разметка и будущие экспорт/печать.
"""

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPixmap

from markup_view import MarkupView
from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer


def _image(width, height, color):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(*color))
    return image


def test_document_composite_and_layer_replacement():
    original = _image(100, 80, (255, 0, 0))
    working = _image(100, 80, (0, 0, 255))
    document = PhotoDocument.from_working_copy(
        original, working, QRectF(0, 0, 100, 80)
    )
    renderer = CompositeRenderer()
    rendered = renderer.render(document)
    assert rendered.pixelColor(10, 10).blue() == 255

    # Оригинал хранится отдельно и не меняется при замене рабочего слоя.
    document.replace_layer_image("working-image", _image(100, 80, (0, 255, 0)))
    rendered = renderer.render(document)
    assert rendered.pixelColor(10, 10).green() == 255
    assert document.original_image.pixelColor(10, 10).red() == 255


def test_document_add_remove_layer_and_mask():
    original = _image(40, 30, (0, 0, 0))
    document = PhotoDocument.from_working_copy(
        original, original, QRectF(0, 0, 40, 30)
    )
    overlay = _image(40, 30, (255, 255, 255))
    mask = QImage(40, 30, QImage.Format.Format_Grayscale8)
    mask.fill(0)
    document.add_layer(
        PhotoLayer(overlay, layer_id="test-overlay", mask=mask)
    )
    rendered = CompositeRenderer().render(document)
    assert rendered.pixelColor(5, 5).red() == 0  # маска 0 скрывает слой

    document.remove_layer("test-overlay")
    assert "test-overlay" not in {layer.layer_id for layer in document.layers}
    assert document.original_image.pixelColor(5, 5).red() == 0


def test_markup_view_photo_and_brush_state(qapp):
    view = MarkupView()
    pixmap = QPixmap(200, 120)
    pixmap.fill(QColor(10, 20, 30))
    view.set_photo(pixmap)
    assert view.pixmap.width() == 200
    assert not view.crop_rect.isEmpty()

    zoom = view.zoom
    pan = view.pan_offset
    replacement = QPixmap(200, 120)
    replacement.fill(QColor(200, 100, 50))
    view.update_photo_pixels(replacement)
    assert view.pixmap.toImage().pixelColor(0, 0).red() == 200
    # Обновление пикселей не сбрасывает зум/пан.
    assert view.zoom == zoom
    assert view.pan_offset == pan

    view.set_processing_brush(True, "liquify_push", 40, 0.7)
    assert view.processing_brush_enabled is True
    assert view.processing_brush_type == "liquify_push"
    assert view.processing_brush_size == 40
    assert abs(view.processing_brush_strength - 0.7) < 1e-6
    view.set_processing_brush(False)
    assert view.processing_brush_dragging is False
