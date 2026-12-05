"""Existing PhotoDocument contract, pinned before the processing-section work.

Шаг 2.1: характеризационные тесты существующего поведения photo_document.PhotoDocument
без изменения кода приложения. Проверяются валидация конструктора, геометрия холста,
защитные копии, порядок и хранение слоёв, делегирующие замены, фабрика
from_working_copy() и сохранность полей при copy(). Глубокая независимость копии
уже покрыта tests/test_photo_document_copy.py и здесь не дублируется.
"""
import os
import unittest
from pathlib import Path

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
    # Ошибки самого модуля документа должны приводить к провалу тестов,
    # а не маскироваться под отсутствие тестовых зависимостей.
    from photo_document import PhotoDocument, PhotoLayer


def rgba_image(width, height, color):
    result = QImage(width, height, QImage.Format.Format_RGBA8888)
    result.fill(QColor(color))
    return result


def gray_image(width, height, value):
    result = QImage(width, height, QImage.Format.Format_Grayscale8)
    result.fill(value)
    return result


def gray_rows(image):
    """Пиксели Grayscale8 без выравнивания строк, независимая копия numpy."""
    rows = np.frombuffer(image.constBits(), dtype=np.uint8,
                         count=image.sizeInBytes())
    return rows.reshape(image.height(), image.bytesPerLine())[:, :image.width()].copy()


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PhotoDocumentConstructionTests(unittest.TestCase):
    def test_rejects_missing_or_null_original(self):
        for bad in (None, "image", 42, QImage()):
            with self.subTest(original=bad):
                with self.assertRaises(ValueError):
                    PhotoDocument(bad, canvas_size=QSize(4, 2))

    def test_canvas_required_for_empty_document(self):
        with self.assertRaises(ValueError):
            PhotoDocument(rgba_image(4, 2, "red"))

    def test_empty_document_with_canvas_defaults(self):
        # Размер исходника не обязан совпадать с холстом.
        document = PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(6, 3))
        self.assertEqual(document.layers, ())
        self.assertEqual(document.canvas_size, QSize(6, 3))
        self.assertEqual(document.composition_rect, QRectF())
        self.assertIsNone(document.source_path)
        self.assertEqual(document.metadata, {})

    def test_canvas_inferred_from_first_layer(self):
        first = PhotoLayer(rgba_image(6, 3, "red"), layer_id="a")
        second = PhotoLayer(rgba_image(6, 3, "blue"), layer_id="b")
        document = PhotoDocument(rgba_image(9, 9, "green"), layers=[first, second])
        self.assertEqual(document.canvas_size, QSize(6, 3))
        self.assertEqual([layer.layer_id for layer in document.layers], ["a", "b"])

    def test_canvas_validation(self):
        for bad in (QSize(0, 2), QSize(4, 0), QSize(-1, 2), (4, 2), "4x2"):
            with self.subTest(canvas=bad):
                with self.assertRaises(ValueError):
                    PhotoDocument(rgba_image(4, 2, "red"), canvas_size=bad)

    def test_layers_must_be_photo_layers(self):
        for bad in (None, "layer", object()):
            with self.subTest(layer=bad):
                with self.assertRaises(TypeError):
                    PhotoDocument(rgba_image(4, 2, "red"),
                                  canvas_size=QSize(4, 2), layers=[bad])

    def test_layer_size_must_match_canvas(self):
        with self.assertRaises(ValueError):
            PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2),
                          layers=[PhotoLayer(rgba_image(5, 2, "blue"))])
        # И при выведенном размере холста второй слой обязан совпадать с первым.
        with self.assertRaises(ValueError):
            PhotoDocument(rgba_image(4, 2, "red"),
                          layers=[PhotoLayer(rgba_image(4, 2, "blue")),
                                  PhotoLayer(rgba_image(4, 3, "green"))])

    def test_duplicate_ids_rejected(self):
        document = PhotoDocument(
            rgba_image(4, 2, "red"), canvas_size=QSize(4, 2),
            layers=[PhotoLayer(rgba_image(4, 2, "blue"), layer_id="dup")])
        with self.assertRaisesRegex(ValueError, "Duplicate layer id: dup"):
            document.add_layer(PhotoLayer(rgba_image(4, 2, "green"), layer_id="dup"))
        # Отказ не должен менять уже принятые слои.
        self.assertEqual(len(document.layers), 1)
        with self.assertRaisesRegex(ValueError, "Duplicate layer id: x"):
            PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2),
                          layers=[PhotoLayer(rgba_image(4, 2, "blue"), layer_id="x"),
                                  PhotoLayer(rgba_image(4, 2, "green"), layer_id="x")])

    def test_fields_preserved_and_coerced(self):
        rect = QRectF(0.25, 0.5, 3.5, 1.25)
        document = PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2),
                                 composition_rect=rect,
                                 source_path=Path("photos") / "a.jpg",
                                 metadata={"nested": {"tags": ["doc"]}})
        self.assertEqual(document.composition_rect, rect)
        self.assertIsInstance(document.source_path, str)  # str(source_path)
        self.assertEqual(document.source_path, str(Path("photos") / "a.jpg"))
        self.assertEqual(document.metadata, {"nested": {"tags": ["doc"]}})

    def test_original_image_copied_in_and_out(self):
        source = rgba_image(4, 2, "red")
        document = PhotoDocument(source, canvas_size=QSize(4, 2))
        source.fill(QColor("yellow"))
        self.assertEqual(document.original_image.pixelColor(0, 0), QColor("red"))
        taken = document.original_image
        taken.fill(QColor("blue"))
        self.assertEqual(document.original_image.pixelColor(0, 0), QColor("red"))
        self.assertIsNot(document.original_image, document.original_image)

    def test_metadata_is_deep_copied_in_and_out(self):
        metadata = {"nested": {"tags": ["doc"]}}
        document = PhotoDocument(rgba_image(4, 2, "red"),
                                 canvas_size=QSize(4, 2), metadata=metadata)
        metadata["nested"]["tags"].append("external")
        self.assertEqual(document.metadata, {"nested": {"tags": ["doc"]}})
        taken = document.metadata
        taken["nested"]["tags"].append("getter")
        taken["extra"] = True
        self.assertEqual(document.metadata, {"nested": {"tags": ["doc"]}})

    def test_geometry_getters_return_copies(self):
        document = PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2),
                                 composition_rect=QRectF(0.25, 0.5, 3.5, 1.25))
        size = document.canvas_size
        size.setWidth(99)
        rect = document.composition_rect
        rect.setX(9.0)
        self.assertEqual(document.canvas_size, QSize(4, 2))
        self.assertEqual(document.composition_rect, QRectF(0.25, 0.5, 3.5, 1.25))

    def test_constructor_copies_input_layers(self):
        layer = PhotoLayer(rgba_image(4, 2, "blue"), layer_id="a", opacity=0.5)
        document = PhotoDocument(rgba_image(4, 2, "red"),
                                 canvas_size=QSize(4, 2), layers=[layer])
        stored = document.get_layer("a")
        self.assertIsNot(stored, layer)
        layer.name = "changed"
        layer.opacity = 0.1
        layer._image.setPixelColor(0, 0, QColor("yellow"))
        self.assertEqual(stored.name, "Слой")
        self.assertEqual(stored.opacity, 0.5)
        self.assertEqual(stored.image.pixelColor(0, 0), QColor("blue"))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PhotoDocumentLayerStorageTests(unittest.TestCase):
    def document(self):
        return PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2))

    def test_add_layer_returns_stored_copy_in_order(self):
        document = self.document()
        first = PhotoLayer(rgba_image(4, 2, "blue"), layer_id="a")
        second = PhotoLayer(rgba_image(4, 2, "green"), layer_id="b")
        stored_first = document.add_layer(first)
        stored_second = document.add_layer(second)
        self.assertIsNot(stored_first, first)
        self.assertIs(document.get_layer("a"), stored_first)
        self.assertIs(document.get_layer("b"), stored_second)
        self.assertIsInstance(document.layers, tuple)
        self.assertEqual(document.layers, (stored_first, stored_second))

    def test_layers_snapshot_is_stable(self):
        document = self.document()
        document.add_layer(PhotoLayer(rgba_image(4, 2, "blue"), layer_id="a"))
        snapshot = document.layers
        document.add_layer(PhotoLayer(rgba_image(4, 2, "green"), layer_id="b"))
        self.assertEqual([layer.layer_id for layer in snapshot], ["a"])
        self.assertEqual([layer.layer_id for layer in document.layers], ["a", "b"])

    def test_get_layer_coerces_id_and_rejects_unknown(self):
        document = self.document()
        document.add_layer(PhotoLayer(rgba_image(4, 2, "blue"), layer_id=7))
        # Ключи нормализуются через str(layer_id).
        self.assertIs(document.get_layer(7), document.get_layer("7"))
        with self.assertRaisesRegex(KeyError, "Unknown layer id: missing"):
            document.get_layer("missing")

    def test_remove_layer_returns_stored_and_frees_id(self):
        document = self.document()
        first = document.add_layer(PhotoLayer(rgba_image(4, 2, "blue"), layer_id="a"))
        second = document.add_layer(PhotoLayer(rgba_image(4, 2, "green"), layer_id="b"))
        removed = document.remove_layer("a")
        self.assertIs(removed, first)
        self.assertEqual(document.layers, (second,))
        with self.assertRaises(KeyError):
            document.get_layer("a")
        with self.assertRaises(KeyError):
            document.remove_layer("a")
        # Идентификатор освобождён: слой с тем же id можно добавить снова.
        again = document.add_layer(PhotoLayer(rgba_image(4, 2, "yellow"), layer_id="a"))
        self.assertIsNot(again, removed)
        self.assertEqual([layer.layer_id for layer in document.layers], ["b", "a"])

    def test_add_layer_rejects_wrong_type_and_size(self):
        document = self.document()
        with self.assertRaises(TypeError):
            document.add_layer("layer")
        with self.assertRaises(ValueError):
            document.add_layer(PhotoLayer(rgba_image(5, 2, "blue")))
        self.assertEqual(document.layers, ())


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PhotoDocumentReplaceTests(unittest.TestCase):
    def document(self):
        document = PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2))
        document.add_layer(PhotoLayer(rgba_image(4, 2, "blue"), layer_id="a",
                                      mask=gray_image(4, 2, 100)))
        return document

    def test_replace_layer_image_delegates_and_validates(self):
        document = self.document()
        document.replace_layer_image("a", rgba_image(4, 2, "green"))
        layer = document.get_layer("a")
        self.assertEqual(layer.image.pixelColor(0, 0), QColor("green"))
        self.assertEqual(layer.mask.pixelColor(0, 0).red(), 100)
        before = layer.image
        with self.assertRaises(ValueError):
            document.replace_layer_image("a", rgba_image(5, 2, "yellow"))
        self.assertEqual(layer.image, before)
        with self.assertRaises(KeyError):
            document.replace_layer_image("missing", rgba_image(4, 2, "yellow"))

    def test_replace_layer_mask_delegates_and_validates(self):
        document = self.document()
        document.replace_layer_mask("a", gray_image(4, 2, 200))
        layer = document.get_layer("a")
        self.assertEqual(layer.mask.pixelColor(0, 0).red(), 200)
        before = layer.mask
        with self.assertRaises(ValueError):
            document.replace_layer_mask("a", gray_image(4, 3, 1))
        self.assertEqual(layer.mask, before)
        with self.assertRaises(KeyError):
            document.replace_layer_mask("missing", gray_image(4, 2, 1))

    def test_replace_layer_mask_region_delegates_and_validates(self):
        document = self.document()
        patch = np.array([[1, 2, 3]], dtype=np.uint8)
        document.replace_layer_mask_region("a", QRect(1, 1, 3, 1), patch)
        expected = np.full((2, 4), 100, dtype=np.uint8)
        expected[1, 1:4] = [1, 2, 3]
        np.testing.assert_array_equal(gray_rows(document.get_layer("a").mask), expected)
        with self.assertRaises(ValueError):
            document.replace_layer_mask_region("a", QRect(2, 0, 3, 1),
                                               np.zeros((1, 3), np.uint8))
        with self.assertRaises(KeyError):
            document.replace_layer_mask_region("missing", QRect(0, 0, 1, 1),
                                               np.zeros((1, 1), np.uint8))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PhotoDocumentFromWorkingCopyTests(unittest.TestCase):
    def test_single_working_layer_contract(self):
        original = rgba_image(8, 6, "red")
        working = rgba_image(4, 3, "blue")
        rect = QRectF(0.5, 1.5, 3.0, 2.0)
        document = PhotoDocument.from_working_copy(original, working,
                                                   composition_rect=rect,
                                                   source_path="source.jpg")
        # Холст следует за рабочим изображением, а не за исходником.
        self.assertEqual(document.canvas_size, QSize(4, 3))
        self.assertEqual(document.original_image.size(), QSize(8, 6))
        self.assertEqual(document.original_image.pixelColor(0, 0), QColor("red"))
        self.assertEqual(len(document.layers), 1)
        layer = document.get_layer("working-image")
        self.assertEqual(layer.name, "Рабочее изображение")
        self.assertTrue(layer.visible)
        self.assertEqual(layer.opacity, 1.0)
        self.assertEqual(layer.image.pixelColor(0, 0), QColor("blue"))
        np.testing.assert_array_equal(gray_rows(layer.mask),
                                      np.full((3, 4), 255, dtype=np.uint8))
        self.assertEqual(document.composition_rect, rect)
        self.assertEqual(document.source_path, "source.jpg")

    def test_optional_fields_default(self):
        document = PhotoDocument.from_working_copy(rgba_image(4, 2, "red"),
                                                   rgba_image(4, 2, "blue"))
        self.assertEqual(document.composition_rect, QRectF())
        self.assertIsNone(document.source_path)
        self.assertEqual(document.metadata, {})

    def test_validation_of_original_and_working(self):
        good = rgba_image(4, 2, "red")
        for bad in (None, "image", QImage()):
            with self.subTest(working=bad):
                with self.assertRaises(ValueError):
                    PhotoDocument.from_working_copy(good, bad)
        with self.assertRaises(ValueError):
            PhotoDocument.from_working_copy(QImage(), good)

    def test_inputs_are_copied(self):
        original = rgba_image(4, 2, "red")
        working = rgba_image(4, 2, "blue")
        document = PhotoDocument.from_working_copy(original, working)
        original.fill(QColor("yellow"))
        working.fill(QColor("green"))
        self.assertEqual(document.original_image.pixelColor(0, 0), QColor("red"))
        self.assertEqual(document.get_layer("working-image").image.pixelColor(0, 0),
                         QColor("blue"))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PhotoDocumentCopyContractTests(unittest.TestCase):
    def test_copy_preserves_fields_order_and_ids(self):
        # Глубокая независимость копии уже покрыта tests/test_photo_document_copy.py;
        # здесь фиксируется только сохранность полей и порядка слоёв.
        layers = [
            PhotoLayer(rgba_image(4, 2, "blue"), layer_id="a", opacity=0.5,
                       metadata={"k": [1]}),
            PhotoLayer(rgba_image(4, 2, "green"), layer_id="b", visible=False),
        ]
        document = PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2),
                                 layers=layers,
                                 composition_rect=QRectF(0.25, 0.5, 3.5, 1.25),
                                 source_path="s.jpg",
                                 metadata={"nested": {"tags": ["doc"]}})
        clone = document.copy()
        self.assertIsNot(clone, document)
        self.assertEqual(clone.canvas_size, document.canvas_size)
        self.assertEqual(clone.composition_rect, document.composition_rect)
        self.assertEqual(clone.source_path, document.source_path)
        self.assertEqual(clone.metadata, document.metadata)
        self.assertEqual(clone.original_image, document.original_image)
        self.assertEqual([layer.layer_id for layer in clone.layers], ["a", "b"])
        for original_layer, cloned_layer in zip(document.layers, clone.layers):
            with self.subTest(layer=original_layer.layer_id):
                self.assertIsNot(cloned_layer, original_layer)
                self.assertEqual(cloned_layer.image, original_layer.image)
                self.assertEqual(cloned_layer.mask, original_layer.mask)
                self.assertEqual(cloned_layer.opacity, original_layer.opacity)
                self.assertEqual(cloned_layer.visible, original_layer.visible)
                self.assertEqual(cloned_layer.metadata, original_layer.metadata)


if __name__ == "__main__":
    unittest.main()
