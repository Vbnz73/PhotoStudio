"""Неизменяющее сведение слоёв PhotoDocument.flatten() (шаг 2.5).

Проверяются: результат сведения (ровно один слой «Сведённое изображение»,
видимый, непрозрачный, с полной маской, изображение = композит исходной
композиции), учёт порядка/видимости/непрозрачности/масок, точное
воспроизведение композита повторным рендерингом производного документа
(для непрозрачных и полупрозрачных композиций — равенство проверено
эмпирически на всём диапазоне альфа 0..255), неразрушающее поведение
исходного документа, корректное происхождение и цепочка при повторном
сведении, независимость изображений/масок/метаданных в обоих направлениях,
а также граничные случаи (пустой документ -> ValueError, однослойный
документ, все слои скрыты, контроль реентерабельности -> RuntimeError).
"""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QRect, QRectF, QSize
    from PySide6.QtGui import QColor, QImage
except ImportError as error:
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QRect = QRectF = QSize = QColor = QImage = None
else:
    DEPENDENCY_ERROR = None
    # Ошибки самих модулей проекта должны приводить к провалу тестов,
    # а не маскироваться под отсутствие тестовых зависимостей.
    from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer


def rgba_image(width, height, color):
    result = QImage(width, height, QImage.Format.Format_RGBA8888)
    result.fill(QColor(color))
    return result


def stacked_document():
    """Красный нижний слой и синий верхний, оба непрозрачны и видимы."""
    base = PhotoLayer(rgba_image(4, 2, "red"), layer_id="base")
    top = PhotoLayer(rgba_image(4, 2, "blue"), layer_id="top")
    return PhotoDocument(rgba_image(4, 2, "green"), canvas_size=QSize(4, 2),
                         layers=[base, top])


def rgba_array(img):
    """Представление QImage как массива (H, W, 4) в формате RGBA8888."""
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    rows = np.frombuffer(img.constBits(), dtype=np.uint8,
                         count=img.sizeInBytes()).reshape(img.height(), img.bytesPerLine())
    return rows[:, :img.width() * 4].reshape(img.height(), img.width(), 4).copy()


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class FlattenResultTests(unittest.TestCase):
    def test_returns_single_layer_document(self):
        document = stacked_document()
        flattened = document.flatten()
        self.assertIsInstance(flattened, PhotoDocument)
        self.assertEqual(len(flattened.layers), 1)
        layer = flattened.layers[0]
        self.assertEqual(layer.name, "Сведённое изображение")
        self.assertIs(layer.visible, True)
        self.assertEqual(layer.opacity, 1.0)
        # Полная маска по умолчанию (все пиксели 255).
        full_mask = QImage(layer.mask.size(), QImage.Format.Format_Grayscale8)
        full_mask.fill(255)
        self.assertEqual(layer.mask, full_mask)
        # Новый уникальный layer_id, не совпадающий с исходными.
        source_ids = {item.layer_id for item in document.layers}
        self.assertNotIn(layer.layer_id, source_ids)

    def test_geometry_and_path_preserved(self):
        document = PhotoDocument(
            rgba_image(4, 2, "green"), canvas_size=QSize(4, 2),
            layers=[PhotoLayer(rgba_image(4, 2, "red"), layer_id="base")],
            composition_rect=QRectF(0.5, 0.25, 3.0, 1.5),
            source_path="/photos/test.jpg")
        flattened = document.flatten()
        self.assertEqual(flattened.canvas_size, document.canvas_size)
        self.assertEqual(flattened.composition_rect, document.composition_rect)
        self.assertEqual(flattened.source_path, "/photos/test.jpg")

    def test_layer_image_matches_composite(self):
        document = stacked_document()
        expected = CompositeRenderer().render(document)
        flattened = document.flatten()
        self.assertEqual(flattened.layers[0].image, expected)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class FlattenStateTests(unittest.TestCase):
    def test_hidden_top_layer_excluded(self):
        document = stacked_document()
        document.set_layer_visible("top", False)
        flattened = document.flatten()
        # Скрытый верхний слой не попадает в композит: виден красный нижний.
        self.assertEqual(flattened.layers[0].image.pixelColor(0, 0), QColor("red"))

    def test_layer_order_affects_result(self):
        document = stacked_document()
        document.move_layer("top", 0)   # красный теперь сверху
        flattened = document.flatten()
        self.assertEqual(flattened.layers[0].image.pixelColor(0, 0), QColor("red"))
        self.assertEqual(flattened.layers[0].image, CompositeRenderer().render(document))

    def test_opacity_respected(self):
        document = stacked_document()
        document.set_layer_opacity("top", 0.5)
        expected = CompositeRenderer().render(document)
        flattened = document.flatten()
        self.assertEqual(flattened.layers[0].image, expected)
        pixel = flattened.layers[0].image.pixelColor(0, 0)
        self.assertNotEqual(pixel, QColor("red"))
        self.assertNotEqual(pixel, QColor("blue"))

    def test_mask_respected(self):
        document = stacked_document()
        # Обнуляем маску левой половины верхнего слоя: там виден нижний.
        patch = np.zeros((2, 2), dtype=np.uint8)
        document.replace_layer_mask_region("top", QRect(0, 0, 2, 2), patch)
        expected = CompositeRenderer().render(document)
        flattened = document.flatten()
        self.assertEqual(flattened.layers[0].image, expected)
        self.assertEqual(flattened.layers[0].image.pixelColor(0, 0), QColor("red"))
        self.assertEqual(flattened.layers[0].image.pixelColor(3, 0), QColor("blue"))

    def test_rerender_reproduces_composite_opaque(self):
        document = stacked_document()
        source_composite = CompositeRenderer().render(document)
        flattened = document.flatten()
        self.assertEqual(flattened.layers[0].image, source_composite)
        self.assertEqual(CompositeRenderer().render(flattened), source_composite)

    def test_rerender_semitransparent_exact(self):
        # Полупрозрачные композиции с per-pixel альфой 0..255, разными
        # цветовыми паттернами и непрозрачностью слоя. Круговой
        # premultiplied-путь эмпирически идемпотентен на всём диапазоне
        # (3 паттерна x 8 значений opacity = 24 комбинации, max|dRGB|=0,
        # max|dA|=0), поэтому равенство точное, а не произвольный допуск.
        width = height = 16
        yy, xx = np.mgrid[0:height, 0:width]
        patterns = (
            (xx * 17, yy * 17, (xx + yy) * 8, xx * 17),
            (yy * 17, xx * 17, (xx * yy) % 256, yy * 17),
            (255 - xx * 17, (xx + yy) * 8, xx * 17, ((xx + yy) * 8) % 256),
        )
        opacities = (1.0, 0.99, 0.9, 0.75, 0.5, 0.25, 0.1, 0.05)
        for index, (red, green, blue, alpha) in enumerate(patterns):
            arr = np.zeros((height, width, 4), dtype=np.uint8)
            arr[:, :, 0] = red.astype(np.uint8)
            arr[:, :, 1] = green.astype(np.uint8)
            arr[:, :, 2] = blue.astype(np.uint8)
            arr[:, :, 3] = alpha.astype(np.uint8)
            img = QImage(arr.data, width, height, arr.strides[0],
                         QImage.Format.Format_RGBA8888).copy()
            for opacity in opacities:
                with self.subTest(pattern=index, opacity=opacity):
                    document = PhotoDocument(
                        img, canvas_size=QSize(width, height),
                        layers=[PhotoLayer(img, layer_id="only")])
                    document.set_layer_opacity("only", opacity)
                    source_composite = CompositeRenderer().render(document)
                    flattened = document.flatten()
                    self.assertEqual(flattened.layers[0].image, source_composite)
                    rerendered = CompositeRenderer().render(flattened)
                    self.assertEqual(rerendered, source_composite)
                    # Альфа-канал сохранён точно (отдельная проверка).
                    src = rgba_array(source_composite)
                    rer = rgba_array(rerendered)
                    self.assertTrue(np.array_equal(src[:, :, 3], rer[:, :, 3]))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class FlattenNonDestructiveTests(unittest.TestCase):
    def test_source_unchanged(self):
        document = stacked_document()
        document.set_layer_opacity("top", 0.5)
        before_id = document.document_id
        before_revision = document.revision
        before_ids = [item.layer_id for item in document.layers]
        before_names = [item.name for item in document.layers]
        before_images = [item.image for item in document.layers]
        before_masks = [item.mask for item in document.layers]
        before_visible = [item.visible for item in document.layers]
        before_opacity = [item.opacity for item in document.layers]
        document.flatten()
        self.assertEqual(document.document_id, before_id)
        self.assertEqual(document.revision, before_revision)
        self.assertEqual([item.layer_id for item in document.layers], before_ids)
        self.assertEqual([item.name for item in document.layers], before_names)
        self.assertEqual([item.image for item in document.layers], before_images)
        self.assertEqual([item.mask for item in document.layers], before_masks)
        self.assertEqual([item.visible for item in document.layers], before_visible)
        self.assertEqual([item.opacity for item in document.layers], before_opacity)

    def test_source_editable_after_flatten(self):
        document = stacked_document()
        document.flatten()
        self.assertEqual(document.revision, 0)
        document.set_layer_name("top", "После сведения")
        document.move_layer("top", 0)
        self.assertEqual(document.revision, 2)
        self.assertEqual(document.get_layer("top").name, "После сведения")


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class FlattenProvenanceTests(unittest.TestCase):
    def test_provenance_fields(self):
        document = stacked_document()
        document.set_layer_name("top", "Верхний")
        expected_revision = document.revision
        flattened = document.flatten()
        self.assertNotEqual(flattened.document_id, document.document_id)
        self.assertEqual(flattened.revision, 0)
        self.assertEqual(flattened.source_document_id, document.document_id)
        self.assertEqual(flattened.source_revision, expected_revision)
        # Исходник не производный: корень происхождения — он сам.
        self.assertEqual(flattened.origin_document_id, document.document_id)

    def test_repeat_flatten_chain(self):
        root = stacked_document()
        first = root.flatten()
        second = first.flatten()
        self.assertEqual(first.origin_document_id, root.document_id)
        self.assertEqual(second.source_document_id, first.document_id)
        self.assertEqual(second.source_revision, first.revision)
        self.assertEqual(second.origin_document_id, root.document_id)
        self.assertEqual(second.revision, 0)

    def test_source_revision_fixed_after_later_edits(self):
        document = stacked_document()
        flattened = document.flatten()
        self.assertEqual(flattened.source_revision, 0)
        document.set_layer_name("top", "Новое")
        document.move_layer("top", 0)
        self.assertEqual(document.revision, 2)
        # Происхождение зафиксировано на момент начала сведения.
        self.assertEqual(flattened.source_revision, 0)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class FlattenIndependenceTests(unittest.TestCase):
    def test_derived_edits_dont_affect_source(self):
        document = stacked_document()
        flattened = document.flatten()
        flat_layer = flattened.layers[0]
        # Внутренние изображения/маски не разделяются с исходником.
        self.assertIsNot(flat_layer._image, document.get_layer("base")._image)
        self.assertIsNot(flat_layer._image, document.get_layer("top")._image)
        self.assertIsNot(flat_layer._mask, document.get_layer("base")._mask)
        flat_id = flat_layer.layer_id
        flattened.replace_layer_image(flat_id, rgba_image(4, 2, "yellow"))
        flattened.set_layer_name(flat_id, "Другое имя")
        flattened.set_layer_opacity(flat_id, 0.3)
        self.assertEqual(document.revision, 0)
        self.assertEqual(document.get_layer("base").image.pixelColor(0, 0), QColor("red"))
        self.assertEqual(document.get_layer("top").image.pixelColor(0, 0), QColor("blue"))
        self.assertEqual(document.get_layer("top").name, "Слой")
        self.assertEqual(document.get_layer("top").opacity, 1.0)

    def test_source_edits_dont_affect_derived(self):
        document = stacked_document()
        flattened = document.flatten()
        before_image = flattened.layers[0].image
        before_name = flattened.layers[0].name
        document.set_layer_name("top", "Новое имя")
        document.move_layer("top", 0)
        document.replace_layer_image("base", rgba_image(4, 2, "yellow"))
        self.assertEqual(flattened.layers[0].image, before_image)
        self.assertEqual(flattened.layers[0].name, before_name)
        self.assertEqual(flattened.revision, 0)

    def test_metadata_deep_independent(self):
        source = PhotoDocument(
            rgba_image(4, 2, "green"), canvas_size=QSize(4, 2),
            layers=[PhotoLayer(rgba_image(4, 2, "red"), layer_id="base")],
            metadata={"nested": {"items": [1, 2]}})
        flattened = source.flatten()
        self.assertEqual(flattened.metadata, {"nested": {"items": [1, 2]}})
        # Мутация вложенных метаданных производного не меняет исходник.
        flattened._metadata["nested"]["items"].append(3)
        self.assertEqual(source.metadata, {"nested": {"items": [1, 2]}})
        self.assertEqual(source._metadata["nested"]["items"], [1, 2])
        # И наоборот: мутация исходника не меняет производный.
        source._metadata["nested"]["items"].append(99)
        self.assertEqual(flattened._metadata["nested"]["items"], [1, 2, 3])


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class FlattenEdgeTests(unittest.TestCase):
    def test_empty_document_raises_value_error(self):
        empty = PhotoDocument(rgba_image(4, 2, "green"), canvas_size=QSize(4, 2))
        self.assertEqual(empty.revision, 0)
        with self.assertRaises(ValueError):
            empty.flatten()
        self.assertEqual(empty.revision, 0)

    def test_single_layer_document(self):
        document = PhotoDocument(
            rgba_image(4, 2, "green"), canvas_size=QSize(4, 2),
            layers=[PhotoLayer(rgba_image(4, 2, "red"), layer_id="only")])
        flattened = document.flatten()
        self.assertEqual(len(flattened.layers), 1)
        self.assertEqual(flattened.layers[0].image, CompositeRenderer().render(document))
        self.assertEqual(flattened.layers[0].image.pixelColor(0, 0), QColor("red"))

    def test_all_hidden_layers_transparent(self):
        document = stacked_document()
        document.set_layer_visible("base", False)
        document.set_layer_visible("top", False)
        flattened = document.flatten()
        self.assertEqual(len(flattened.layers), 1)
        composite = CompositeRenderer().render(document)
        self.assertEqual(flattened.layers[0].image, composite)
        # Корректный прозрачный результат с одним слоем.
        self.assertEqual(flattened.layers[0].image.pixelColor(0, 0).alpha(), 0)

    def test_reentrancy_runtime_error(self):
        document = stacked_document()
        original_render = CompositeRenderer.render

        def mutating_render(renderer, doc, output_size=None):
            # Исключительно тестовый приём: штатная мутация исходника
            # во время сведения повышает его ревизию.
            doc.set_layer_name("top", "Изменён во время сведения")
            return original_render(renderer, doc, output_size)

        with mock.patch.object(CompositeRenderer, "render", mutating_render):
            with self.assertRaises(RuntimeError):
                document.flatten()
        # Ревизия выросла из-за тестовой мутации; результат не возвращён.
        self.assertEqual(document.revision, 1)


if __name__ == "__main__":
    unittest.main()
