"""Existing PhotoLayer contract, pinned before the processing-section work.

Шаг 2.1: характеризационные тесты существующего поведения photo_document.PhotoLayer
без изменения кода приложения. Проверяются валидация конструктора, значения по
умолчанию, защитные копии, приведение и ограничение непрозрачности, создание и
конвертация маски, точечные обновления маски и семантика copy().
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QRect, QSize
    from PySide6.QtGui import QColor, QImage
except ImportError as error:
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QRect = QSize = QColor = QImage = None
else:
    DEPENDENCY_ERROR = None
    # Ошибки самого модуля документа должны приводить к провалу тестов,
    # а не маскироваться под отсутствие тестовых зависимостей.
    from photo_document import PhotoLayer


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
class PhotoLayerConstructionTests(unittest.TestCase):
    def test_rejects_missing_or_null_image(self):
        invalid = (None, "image", 42, QImage(),
                   QImage(0, 5, QImage.Format.Format_RGBA8888))
        for bad in invalid:
            with self.subTest(image=bad):
                with self.assertRaises(ValueError):
                    PhotoLayer(bad)

    def test_defaults(self):
        layer = PhotoLayer(rgba_image(5, 3, "red"))
        self.assertEqual(layer.name, "Слой")
        self.assertTrue(layer.visible)
        self.assertEqual(layer.opacity, 1.0)
        self.assertEqual(layer.metadata, {})
        self.assertIsInstance(layer.layer_id, str)
        self.assertTrue(layer.layer_id)
        mask = layer.mask
        self.assertEqual(mask.size(), QSize(5, 3))
        self.assertEqual(mask.format(), QImage.Format.Format_Grayscale8)
        # Без маски слой полностью непрозрачен.
        np.testing.assert_array_equal(gray_rows(mask),
                                      np.full((3, 5), 255, dtype=np.uint8))

    def test_explicit_fields_are_preserved_and_coerced(self):
        layer = PhotoLayer(rgba_image(4, 2, "blue"), name=123, layer_id=7,
                           visible=False, opacity=0.4,
                           metadata={"nested": {"tags": ["x"]}})
        self.assertEqual(layer.name, "123")    # str(name)
        self.assertEqual(layer.layer_id, "7")  # str(layer_id)
        self.assertFalse(layer.visible)
        self.assertEqual(layer.opacity, 0.4)
        self.assertEqual(layer.metadata, {"nested": {"tags": ["x"]}})

    def test_generated_ids_are_unique(self):
        first = PhotoLayer(rgba_image(2, 2, "red"))
        second = PhotoLayer(rgba_image(2, 2, "red"))
        self.assertNotEqual(first.layer_id, second.layer_id)

    def test_name_and_visible_setters_coerce(self):
        layer = PhotoLayer(rgba_image(2, 2, "red"))
        layer.name = 55
        self.assertEqual(layer.name, "55")
        layer.visible = 0
        self.assertIs(layer.visible, False)
        layer.visible = "yes"
        self.assertIs(layer.visible, True)

    def test_opacity_is_clamped_and_coerced(self):
        for value, expected in ((5.0, 1.0), (-2.0, 0.0), ("0.5", 0.5),
                                (0, 0.0), (1, 1.0)):
            with self.subTest(constructor=value):
                layer = PhotoLayer(rgba_image(2, 2, "red"), opacity=value)
                self.assertEqual(layer.opacity, expected)
        layer = PhotoLayer(rgba_image(2, 2, "red"))
        for value, expected in ((2, 1.0), (-1, 0.0), (0.25, 0.25), ("0.75", 0.75)):
            with self.subTest(setter=value):
                layer.opacity = value
                self.assertEqual(layer.opacity, expected)

    def test_input_image_is_copied(self):
        source = rgba_image(4, 2, "red")
        layer = PhotoLayer(source)
        source.fill(QColor("yellow"))
        self.assertEqual(layer.image.pixelColor(0, 0), QColor("red"))

    def test_image_getter_returns_independent_copy(self):
        layer = PhotoLayer(rgba_image(4, 2, "red"))
        first = layer.image
        second = layer.image
        self.assertIsNot(first, second)
        first.fill(QColor("yellow"))
        self.assertEqual(layer.image.pixelColor(3, 1), QColor("red"))

    def test_metadata_is_deep_copied_in_and_out(self):
        metadata = {"nested": {"tags": ["layer"]}}
        layer = PhotoLayer(rgba_image(2, 2, "red"), metadata=metadata)
        metadata["nested"]["tags"].append("external")
        self.assertEqual(layer.metadata, {"nested": {"tags": ["layer"]}})
        taken = layer.metadata
        taken["nested"]["tags"].append("getter")
        taken["extra"] = True
        self.assertEqual(layer.metadata, {"nested": {"tags": ["layer"]}})


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PhotoLayerMaskTests(unittest.TestCase):
    def test_mask_rejects_null_and_non_qimage(self):
        for bad in (QImage(), "mask", 17):
            with self.subTest(mask=bad):
                with self.assertRaises(ValueError):
                    PhotoLayer(rgba_image(4, 2, "red"), mask=bad)

    def test_mask_size_must_match_image(self):
        for width, height in ((5, 2), (4, 3), (3, 2)):
            with self.subTest(size=(width, height)):
                with self.assertRaises(ValueError):
                    PhotoLayer(rgba_image(4, 2, "red"),
                               mask=gray_image(width, height, 128))

    def test_mask_is_converted_to_grayscale8(self):
        rgb = QImage(4, 2, QImage.Format.Format_RGB888)
        rgb.fill(QColor(10, 200, 30))
        layer = PhotoLayer(rgba_image(4, 2, "red"), mask=rgb)
        mask = layer.mask
        self.assertEqual(mask.format(), QImage.Format.Format_Grayscale8)
        # Контракт — конвертация штатным convertToFormat, без своей формулы.
        expected = rgb.convertToFormat(QImage.Format.Format_Grayscale8)
        np.testing.assert_array_equal(gray_rows(mask), gray_rows(expected))
        white = QImage(4, 2, QImage.Format.Format_RGB888)
        white.fill(QColor("white"))
        black = QImage(4, 2, QImage.Format.Format_RGB888)
        black.fill(QColor("black"))
        self.assertEqual(PhotoLayer(rgba_image(4, 2, "red"), mask=white)
                         .mask.pixelColor(0, 0).red(), 255)
        self.assertEqual(PhotoLayer(rgba_image(4, 2, "red"), mask=black)
                         .mask.pixelColor(0, 0).red(), 0)

    def test_input_mask_is_copied_and_getter_returns_copy(self):
        source_mask = gray_image(4, 2, 128)
        layer = PhotoLayer(rgba_image(4, 2, "red"), mask=source_mask)
        source_mask.fill(0)
        self.assertEqual(layer.mask.pixelColor(0, 0).red(), 128)
        taken = layer.mask
        taken.fill(0)
        self.assertEqual(layer.mask.pixelColor(3, 1).red(), 128)

    def test_set_mask_replaces_and_validates(self):
        layer = PhotoLayer(rgba_image(4, 2, "red"), mask=gray_image(4, 2, 100))
        layer.set_mask(gray_image(4, 2, 200))
        self.assertEqual(layer.mask.pixelColor(0, 0).red(), 200)
        before = layer.mask
        for bad in (QImage(), gray_image(5, 2, 1), "mask"):
            with self.subTest(mask=bad):
                with self.assertRaises(ValueError):
                    layer.set_mask(bad)
                # Отказ не должен повреждать действующую маску.
                self.assertEqual(layer.mask, before)

    def test_set_mask_none_resets_to_fully_opaque(self):
        # Существующее поведение _make_mask: None создаёт маску из 255.
        layer = PhotoLayer(rgba_image(4, 2, "red"), mask=gray_image(4, 2, 0))
        layer.set_mask(None)
        np.testing.assert_array_equal(gray_rows(layer.mask),
                                      np.full((2, 4), 255, dtype=np.uint8))

    def test_set_mask_converts_and_copies_input(self):
        layer = PhotoLayer(rgba_image(4, 2, "red"))
        rgb = QImage(4, 2, QImage.Format.Format_RGB888)
        rgb.fill(QColor("white"))
        layer.set_mask(rgb)
        rgb.fill(QColor("black"))
        self.assertEqual(layer.mask.format(), QImage.Format.Format_Grayscale8)
        self.assertEqual(layer.mask.pixelColor(0, 0).red(), 255)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PhotoLayerImageReplacementTests(unittest.TestCase):
    def test_set_image_replaces_pixels_and_keeps_mask(self):
        layer = PhotoLayer(rgba_image(4, 2, "red"), mask=gray_image(4, 2, 77))
        layer.set_image(rgba_image(4, 2, "blue"))
        self.assertEqual(layer.image.pixelColor(0, 0), QColor("blue"))
        self.assertEqual(layer.mask.pixelColor(0, 0).red(), 77)

    def test_set_image_accepts_other_formats_of_same_size(self):
        layer = PhotoLayer(rgba_image(4, 2, "red"))
        rgb = QImage(4, 2, QImage.Format.Format_RGB888)
        rgb.fill(QColor("green"))
        layer.set_image(rgb)
        self.assertEqual(layer.image.size(), QSize(4, 2))
        self.assertEqual(layer.image.pixelColor(0, 0), QColor("green"))

    def test_set_image_validation_keeps_previous_image(self):
        layer = PhotoLayer(rgba_image(4, 2, "red"))
        before = layer.image
        invalid = (None, "image", QImage(), rgba_image(5, 2, "blue"),
                   rgba_image(4, 3, "blue"))
        for bad in invalid:
            with self.subTest(image=bad):
                with self.assertRaises(ValueError):
                    layer.set_image(bad)
                self.assertEqual(layer.image, before)

    def test_set_image_copies_replacement(self):
        layer = PhotoLayer(rgba_image(4, 2, "red"))
        replacement = rgba_image(4, 2, "blue")
        layer.set_image(replacement)
        replacement.fill(QColor("yellow"))
        self.assertEqual(layer.image.pixelColor(0, 0), QColor("blue"))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PhotoLayerMaskRegionTests(unittest.TestCase):
    def test_patches_are_exact_with_padded_stride(self):
        rng = np.random.default_rng(20261204)
        # Ширина 7 даёт выравнивание строк Grayscale8 до 8 байт.
        layer = PhotoLayer(rgba_image(7, 5, "red"), mask=gray_image(7, 5, 40))
        expected = np.full((5, 7), 40, dtype=np.uint8)
        for x, y, width, height in ((0, 0, 7, 5), (2, 1, 3, 3),
                                    (4, 2, 3, 3), (6, 4, 1, 1)):
            with self.subTest(rect=(x, y, width, height)):
                patch = rng.integers(0, 256, (height, width), dtype=np.uint8)
                layer.set_mask_region(QRect(x, y, width, height), patch)
                expected[y:y + height, x:x + width] = patch
                np.testing.assert_array_equal(gray_rows(layer.mask), expected)

    def test_patch_input_array_is_not_aliased(self):
        layer = PhotoLayer(rgba_image(4, 2, "red"), mask=gray_image(4, 2, 9))
        patch = np.full((1, 2), 200, dtype=np.uint8)
        layer.set_mask_region(QRect(1, 0, 2, 1), patch)
        patch[:] = 0
        self.assertEqual(layer.mask.pixelColor(1, 0).red(), 200)
        self.assertEqual(layer.mask.pixelColor(0, 0).red(), 9)

    def test_invalid_patches_raise_and_keep_mask(self):
        layer = PhotoLayer(rgba_image(4, 2, "red"), mask=gray_image(4, 2, 9))
        before = layer.mask
        cases = (
            ("empty", QRect(1, 1, 0, 1), np.zeros((1, 1), np.uint8)),
            ("outside-right", QRect(2, 0, 3, 1), np.zeros((1, 3), np.uint8)),
            ("outside-bottom", QRect(0, 1, 1, 2), np.zeros((2, 1), np.uint8)),
            ("negative-origin", QRect(-1, 0, 2, 1), np.zeros((1, 2), np.uint8)),
            ("wrong-dtype", QRect(0, 0, 2, 1), np.zeros((1, 2), np.int16)),
            ("float-dtype", QRect(0, 0, 2, 1), np.zeros((1, 2), np.float32)),
            ("list-input", QRect(0, 0, 2, 1), [[1, 2]]),
            ("wrong-shape", QRect(0, 0, 2, 1), np.zeros((2, 1), np.uint8)),
            ("extra-axis", QRect(0, 0, 2, 1), np.zeros((1, 2, 1), np.uint8)),
        )
        for label, rect, pixels in cases:
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    layer.set_mask_region(rect, pixels)
                self.assertEqual(layer.mask, before)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PhotoLayerCopyTests(unittest.TestCase):
    def make_layer(self):
        return PhotoLayer(rgba_image(4, 2, "red"), name="Основной", layer_id="base",
                          mask=gray_image(4, 2, 128), visible=False, opacity=0.6,
                          metadata={"nested": {"tags": ["base"]}})

    def test_copy_preserves_all_fields_and_id(self):
        layer = self.make_layer()
        clone = layer.copy()
        self.assertIsNot(clone, layer)
        # По умолчанию copy() сохраняет идентификатор слоя.
        self.assertEqual(clone.layer_id, "base")
        self.assertEqual(clone.name, "Основной")
        self.assertFalse(clone.visible)
        self.assertEqual(clone.opacity, 0.6)
        self.assertEqual(clone.metadata, {"nested": {"tags": ["base"]}})
        self.assertEqual(clone.image, layer.image)
        self.assertEqual(clone.mask, layer.mask)

    def test_copy_with_explicit_id_overrides_only_id(self):
        layer = self.make_layer()
        clone = layer.copy(layer_id="clone")
        self.assertEqual(clone.layer_id, "clone")
        self.assertEqual(layer.layer_id, "base")
        self.assertEqual(clone.name, layer.name)
        self.assertEqual(clone.image, layer.image)
        self.assertEqual(clone.mask, layer.mask)

    def test_copy_is_independent_in_both_directions(self):
        layer = self.make_layer()
        clone = layer.copy()
        clone.name = "Другой"
        clone.visible = True
        clone.opacity = 0.1
        # Изменяем именно внутренние объекты: свойства возвращают копии.
        clone._metadata["nested"]["tags"].append("clone")
        clone._image.setPixelColor(0, 0, QColor("yellow"))
        clone._mask.setPixelColor(0, 0, QColor("black"))
        self.assertEqual(layer.name, "Основной")
        self.assertFalse(layer.visible)
        self.assertEqual(layer.opacity, 0.6)
        self.assertEqual(layer.metadata, {"nested": {"tags": ["base"]}})
        self.assertEqual(layer.image.pixelColor(0, 0), QColor("red"))
        self.assertEqual(layer.mask.pixelColor(0, 0).red(), 128)
        layer._image.setPixelColor(1, 0, QColor("blue"))
        layer._mask.setPixelColor(1, 0, QColor("black"))
        layer._metadata["nested"]["tags"].append("base")
        self.assertEqual(clone.image.pixelColor(1, 0), QColor("red"))
        self.assertEqual(clone.mask.pixelColor(1, 0).red(), 128)
        self.assertEqual(clone.metadata, {"nested": {"tags": ["base", "clone"]}})


if __name__ == "__main__":
    unittest.main()
