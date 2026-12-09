"""Каталог одежды и импорт PNG (этап Э2).

Критерии приёмки: импорт PNG сохраняет альфу/качество; исходник каталога
не изменяется правками (хэш); миниатюры и индекс; повторное использование;
удаление материала из каталога не повреждает импортированный слой; одежда —
независимые данные документа; замена/удаление слоя не повреждает фотографию.
"""
import os
import tempfile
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
    from photo_document import PhotoDocument, PhotoLayer, CompositeRenderer
    from clothing_catalog import ClothingCatalog
    from clothing_import import (
        import_clothing,
        is_clothing_layer,
        remove_clothing,
        replace_clothing,
    )
    from develop_engine import qimage_to_rgba
    import gegl_warp_backend as gegl_backend


def require_gegl(test):
    def wrapped(self, *args, **kwargs):
        available, detail = gegl_backend.availability()
        if not available:
            self.skipTest("GEGL ABI v2 runtime unavailable: " + detail)
        return test(self, *args, **kwargs)
    return wrapped


def make_png(path, width=40, height=50, alpha=128):
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(20, 90, 160, alpha))
    image.save(path, "PNG")
    return path


def photo_document():
    photo = QImage(60, 80, QImage.Format.Format_RGBA8888)
    photo.fill(QColor(200, 180, 160, 255))
    return PhotoDocument.from_working_copy(photo, photo.copy())


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "clothing")
        self.catalog = ClothingCatalog(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_initially(self):
        self.assertEqual(self.catalog.list_items(), [])
        self.assertTrue(os.path.isdir(os.path.join(self.root, "originals")))
        self.assertTrue(os.path.isdir(os.path.join(self.root, "thumbnails")))
        self.assertTrue(os.path.isfile(os.path.join(self.root, "index.json")))

    def test_add_png_creates_original_thumbnail_index(self):
        src = make_png(os.path.join(self.tmp.name, "shirt.png"))
        item = self.catalog.add_png(src, name="Рубашка")
        self.assertEqual(len(self.catalog.list_items()), 1)
        self.assertTrue(os.path.isfile(self.catalog.original_path(item["id"])))
        self.assertTrue(os.path.isfile(self.catalog.thumbnail_path(item["id"])))
        self.assertEqual(item["name"], "Рубашка")
        self.assertEqual(item["width"], 40)
        self.assertTrue(item["has_alpha"])

    @require_gegl
    def test_original_unchanged_after_import_and_edit(self):
        src = make_png(os.path.join(self.tmp.name, "shirt.png"))
        item = self.catalog.add_png(src)
        original = self.catalog.original_path(item["id"])
        with open(original, "rb") as handle:
            before = handle.read()
        doc = photo_document()
        layer_id = import_clothing(doc, self.catalog.load_original(item["id"]))
        recipe = {"role": "clothing", "recipe": {
            "version": 1, "geometry": {"dx": 5, "dy": 3, "scale": 1.1, "rotation": 0},
            "develop": {"exposure": 40, "brightness": 0, "contrast": 0,
                        "highlights": 0, "shadows": 0, "white_balance": 0, "saturation": 0},
            "warp": {"strokes": [{"points": [[30, 40], [35, 40]],
                                  "radius": 8, "strength": 5}], "protection": []},
            "retouch": {"strokes": []}}}
        doc.update_layer_metadata(layer_id, recipe)
        CompositeRenderer().render(doc)
        with open(original, "rb") as handle:
            after = handle.read()
        self.assertEqual(before, after)

    def test_remove_item_does_not_touch_imported_layer(self):
        src = make_png(os.path.join(self.tmp.name, "shirt.png"))
        item = self.catalog.add_png(src)
        doc = photo_document()
        layer_id = import_clothing(doc, self.catalog.load_original(item["id"]))
        base_before = doc.get_layer(layer_id).image
        self.catalog.remove_item(item["id"])
        self.assertEqual(self.catalog.list_items(), [])
        self.assertFalse(os.path.exists(self.catalog.original_path(item["id"])))
        self.assertEqual(doc.get_layer(layer_id).image, base_before)
        rendered = CompositeRenderer().render(doc)
        self.assertFalse(rendered.isNull())

    def test_reject_non_png(self):
        bad = os.path.join(self.tmp.name, "shirt.jpg")
        QImage(10, 10, QImage.Format.Format_RGB32).save(bad, "JPG")
        with self.assertRaises(ValueError):
            self.catalog.add_png(bad)

    def test_reuse_same_item_multiple_documents(self):
        src = make_png(os.path.join(self.tmp.name, "shirt.png"))
        item = self.catalog.add_png(src)
        doc_a = photo_document()
        doc_b = photo_document()
        id_a = import_clothing(doc_a, self.catalog.load_original(item["id"]))
        id_b = import_clothing(doc_b, self.catalog.load_original(item["id"]))
        self.assertNotEqual(id_a, id_b)
        doc_a.update_layer_metadata(id_a, {"recipe": {
            "version": 1, "geometry": {"dx": 9, "dy": 0, "scale": 1, "rotation": 0},
            "develop": {"exposure": 0, "brightness": 0, "contrast": 0,
                        "highlights": 0, "shadows": 0, "white_balance": 0, "saturation": 0},
            "warp": {"strokes": [], "protection": []}, "retouch": {"strokes": []}}})
        self.assertNotEqual(
            doc_a.get_layer(id_a).metadata.get("recipe"),
            doc_b.get_layer(id_b).metadata.get("recipe"))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.png = make_png(os.path.join(self.tmp.name, "shirt.png"), alpha=128)

    def tearDown(self):
        self.tmp.cleanup()

    def test_import_creates_clothing_layer(self):
        doc = photo_document()
        layer_id = import_clothing(doc, self.png, name="Рубашка")
        layer = doc.get_layer(layer_id)
        self.assertTrue(is_clothing_layer(layer))
        self.assertEqual(layer.image.size(), doc.canvas_size)
        self.assertEqual(layer.metadata.get("role"), "clothing")
        self.assertIn("recipe", layer.metadata)

    def test_import_preserves_alpha(self):
        doc = photo_document()
        layer_id = import_clothing(doc, self.png)
        pixels = qimage_to_rgba(doc.get_layer(layer_id).image)
        self.assertTrue(np.any(pixels[:, :, 3] == 0))
        self.assertTrue(np.any(pixels[:, :, 3] > 0))

    def test_layer_above_photo(self):
        doc = photo_document()
        layer_id = import_clothing(doc, self.png)
        ids = [item.layer_id for item in doc.layers]
        self.assertGreater(ids.index(layer_id), ids.index("working-image"))

    def test_import_independent_of_photo(self):
        doc = photo_document()
        photo_base = doc.get_layer("working-image").image
        import_clothing(doc, self.png)
        self.assertEqual(doc.get_layer("working-image").image, photo_base)

    def test_reuse_on_same_photo_independent(self):
        doc = photo_document()
        id_a = import_clothing(doc, self.png)
        id_b = import_clothing(doc, self.png)
        self.assertNotEqual(id_a, id_b)
        base_a = doc.get_layer(id_a).image
        doc.update_layer_metadata(id_b, {"recipe": {
            "version": 1, "geometry": {"dx": 20, "dy": 0, "scale": 1, "rotation": 0},
            "develop": {"exposure": 0, "brightness": 0, "contrast": 0,
                        "highlights": 0, "shadows": 0, "white_balance": 0, "saturation": 0},
            "warp": {"strokes": [], "protection": []}, "retouch": {"strokes": []}}})
        self.assertEqual(doc.get_layer(id_a).image, base_a)

    def test_replace_clothing_keeps_photo(self):
        doc = photo_document()
        layer_id = import_clothing(doc, self.png)
        photo_base = doc.get_layer("working-image").image
        other = make_png(os.path.join(self.tmp.name, "other.png"),
                         width=30, height=40, alpha=255)
        replace_clothing(doc, layer_id, other)
        self.assertEqual(doc.get_layer("working-image").image, photo_base)
        self.assertEqual(doc.get_layer(layer_id).metadata["recipe"]["geometry"]["dx"], 0)

    def test_remove_clothing_keeps_photo(self):
        doc = photo_document()
        layer_id = import_clothing(doc, self.png)
        photo_base = doc.get_layer("working-image").image
        remove_clothing(doc, layer_id)
        self.assertEqual(doc.get_layer("working-image").image, photo_base)
        with self.assertRaises(KeyError):
            doc.get_layer(layer_id)


if __name__ == "__main__":
    unittest.main()
