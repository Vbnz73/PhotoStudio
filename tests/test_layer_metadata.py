"""Контракт update_layer_metadata (этап Э1).

Проверяется: слияние patch на верхнем уровне с deepcopy вложенных структур,
инкремент ревизии ровно на 1 только при фактическом изменении содержимого
(content-guard), отсутствие роста при повторном эквивалентном patch и при
ошибке (неизвестный layer_id / не-dict patch), сохранение metadata при copy(),
неизменность базового изображения и маски, независимость документов/копий.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor, QImage
except ImportError as error:
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QSize = QColor = QImage = None
else:
    DEPENDENCY_ERROR = None
    from photo_document import PhotoDocument, PhotoLayer
    from layer_recipe import default_recipe


def rgba_image(width, height, color):
    result = QImage(width, height, QImage.Format.Format_RGBA8888)
    result.fill(QColor(color))
    return result


def make_document():
    layer = PhotoLayer(rgba_image(8, 6, "red"), layer_id="working-image",
                       metadata={"role": "photo"})
    return PhotoDocument(rgba_image(8, 6, "green"), canvas_size=QSize(8, 6),
                         layers=[layer])


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class UpdateLayerMetadataTests(unittest.TestCase):
    def test_merge_adds_key_and_increments(self):
        document = make_document()
        self.assertEqual(document.revision, 0)
        document.update_layer_metadata("working-image", {"recipe": default_recipe()})
        self.assertEqual(document.revision, 1)
        meta = document.get_layer("working-image").metadata
        self.assertEqual(meta["role"], "photo")
        self.assertIn("recipe", meta)

    def test_repeat_equivalent_no_increment(self):
        document = make_document()
        recipe = default_recipe()
        document.update_layer_metadata("working-image", {"recipe": recipe})
        self.assertEqual(document.revision, 1)
        document.update_layer_metadata("working-image", {"recipe": default_recipe()})
        self.assertEqual(document.revision, 1)

    def test_actual_change_increments_again(self):
        document = make_document()
        document.update_layer_metadata("working-image", {"recipe": default_recipe()})
        changed = default_recipe()
        changed["develop"]["exposure"] = 25
        document.update_layer_metadata("working-image", {"recipe": changed})
        self.assertEqual(document.revision, 2)

    def test_base_image_and_mask_untouched(self):
        document = make_document()
        layer = document.get_layer("working-image")
        image_before = layer.image
        mask_before = layer.mask
        recipe = default_recipe()
        recipe["develop"]["saturation"] = 60
        document.update_layer_metadata("working-image", {"recipe": recipe})
        self.assertEqual(layer.image, image_before)
        self.assertEqual(layer.mask, mask_before)

    def test_unknown_layer_raises_no_increment(self):
        document = make_document()
        with self.assertRaises(KeyError):
            document.update_layer_metadata("missing", {"recipe": default_recipe()})
        self.assertEqual(document.revision, 0)

    def test_non_dict_patch_raises_no_increment(self):
        document = make_document()
        with self.assertRaises(TypeError):
            document.update_layer_metadata("working-image", ["recipe"])
        self.assertEqual(document.revision, 0)

    def test_patch_is_deep_copied(self):
        document = make_document()
        recipe = default_recipe()
        document.update_layer_metadata("working-image", {"recipe": recipe})
        recipe["develop"]["exposure"] = 99
        stored = document.get_layer("working-image").metadata["recipe"]
        self.assertEqual(stored["develop"]["exposure"], 0)

    def test_returned_metadata_is_copy(self):
        document = make_document()
        document.update_layer_metadata("working-image", {"recipe": default_recipe()})
        meta = document.get_layer("working-image").metadata
        meta["recipe"]["develop"]["exposure"] = 50
        again = document.get_layer("working-image").metadata
        self.assertEqual(again["recipe"]["develop"]["exposure"], 0)

    def test_recipe_survives_copy(self):
        document = make_document()
        recipe = default_recipe()
        recipe["develop"]["contrast"] = 30
        document.update_layer_metadata("working-image", {"recipe": recipe})
        clone = document.copy()
        self.assertEqual(clone.revision, 0)
        self.assertEqual(clone.get_layer("working-image").metadata["recipe"], recipe)
        self.assertEqual(clone.source_revision, 1)

    def test_copy_independence(self):
        document = make_document()
        document.update_layer_metadata("working-image", {"recipe": default_recipe()})
        clone = document.copy()
        other = default_recipe()
        other["develop"]["brightness"] = 40
        clone.update_layer_metadata("working-image", {"recipe": other})
        original = document.get_layer("working-image").metadata["recipe"]
        self.assertEqual(original["develop"]["brightness"], 0)
        self.assertEqual(document.revision, 1)


if __name__ == "__main__":
    unittest.main()
