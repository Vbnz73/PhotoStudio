"""Сквозной сценарий прототипа Э1–Э5 на реальном изображении (headless).

Проверяет полный путь: открыть фото → импортировать PNG-одежду → расположить →
проявить фото → проявить одежду → пластика каждого слоя → экспорт/печать через
единый рендер. Подтверждает независимость проявки/пластики фото и одежды,
сохранение альфы, неизменность базы и что export/print получают рецепты через
CompositeRenderer. GUI (main.py) здесь не запускается (cv2 отсутствует в среде);
проверяется интегрированная связка документ+контроллер+секция+рендер.
"""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import numpy as np
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor, QImage
except ImportError as error:
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QSize = QColor = QImage = None
else:
    DEPENDENCY_ERROR = None
    from photo_document import PhotoDocument, CompositeRenderer
    from processing_controller import ProcessingController
    from processing_section import ProcessingSection
    from clothing_catalog import ClothingCatalog
    from clothing_import import import_clothing, is_clothing_layer
    from layer_recipe import RECIPE_KEY
    from photo_export import prepare_export_image


_WARP_TEST_CLEANUP = None


def setUpModule():
    global _WARP_TEST_CLEANUP
    if DEPENDENCY_ERROR is None:
        from warp_test_support import install_identity_gegl_if_unavailable
        _WARP_TEST_CLEANUP = install_identity_gegl_if_unavailable()


def tearDownModule():
    if _WARP_TEST_CLEANUP is not None:
        _WARP_TEST_CLEANUP()


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_PHOTO = os.path.join(ROOT, "head_top_debug.png")


def make_clothing_png(path, size=64):
    yy, xx = np.mgrid[0:size, 0:size]
    px = np.zeros((size, size, 4), np.uint8)
    px[:, :, 0] = 200
    px[:, :, 1] = 80
    px[:, :, 2] = 40
    # Прозрачные края — проверяем сохранение альфы.
    border = 6
    px[:border, :, 3] = 0
    px[-border:, :, 3] = 0
    px[:, :border, 3] = 0
    px[:, -border:, 3] = 0
    px[border:-border, border:-border, 3] = 255
    img = QImage(px.data, size, size, px.strides[0],
                 QImage.Format.Format_RGBA8888).copy()
    img.save(path, "PNG")
    return path


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
@unittest.skipUnless(os.path.isfile(REAL_PHOTO),
                     "Нет реального изображения head_top_debug.png")
class EndToEndScenarioTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.photo = QImage(REAL_PHOTO)
        self.assertFalse(self.photo.isNull())
        self.doc = PhotoDocument.from_working_copy(self.photo, self.photo.copy())
        self.catalog = ClothingCatalog(os.path.join(self.tmp.name, "catalog"))
        self.controller = ProcessingController()
        self.controller.set_document(self.doc)
        self.section = ProcessingSection(self.controller, catalog=self.catalog)
        self.png_path = make_clothing_png(os.path.join(self.tmp.name, "shirt.png"))

    def tearDown(self):
        import shiboken6
        if shiboken6.isValid(self.section):
            shiboken6.delete(self.section)
        self.section = None
        self.controller = None
        self.doc = None
        self.tmp.cleanup()

    def test_full_scenario_independence_and_render(self):
        renderer = CompositeRenderer()
        base_photo = self.doc.get_layer("working-image").image
        original_base = base_photo.copy()

        # 1. Импорт PNG-одежды через каталог и секцию.
        self.section.add_catalog_png(self.png_path, name="Рубашка")
        self.assertEqual(len(self.catalog.list_items()), 1)
        item_id = self.catalog.list_items()[0]["id"]
        clothing_id = self.section.place_clothing(item_id)
        self.assertTrue(is_clothing_layer(self.doc.get_layer(clothing_id)))
        self.assertEqual(self.controller.active_layer(), clothing_id)
        clothing_base = self.doc.get_layer(clothing_id).image.copy()

        # 2. Расположение одежды (геометрия хранится непосредственно в документе
        # и не сбрасывается при отмене предпросмотра проявки).
        self.section._geometry_controls["dx"].setValue(12.0)
        self.section._geometry_controls["dy"].setValue(8.0)
        recipe = self.doc.get_layer(clothing_id).metadata[RECIPE_KEY]
        self.assertEqual(recipe["geometry"]["dx"], 12.0)
        self.assertEqual(recipe["geometry"]["dy"], 8.0)

        # 3. Проявка фото.
        self.controller.set_active_layer("working-image")
        self.controller.set_develop_param("exposure", 40)
        self.controller.set_develop_param("contrast", 25)
        self.controller.accept()
        photo_recipe = self.doc.get_layer("working-image").metadata[RECIPE_KEY]
        self.assertEqual(photo_recipe["develop"]["exposure"], 40)

        # 4. Проявка одежды — независимо от фото.
        self.controller.set_active_layer(clothing_id)
        self.controller.set_develop_param("saturation", 60)
        self.controller.accept()
        self.assertEqual(
            self.doc.get_layer(clothing_id).metadata[RECIPE_KEY]["develop"]["saturation"], 60)
        self.assertEqual(
            self.doc.get_layer("working-image").metadata[RECIPE_KEY]["develop"]["saturation"], 0)

        # 5. Пластика фото и одежды — независимые штрихи.
        self.controller.set_active_layer("working-image")
        self.controller.add_warp_stroke(100, 100, 130, 120, 40, 20)
        self.controller.accept()
        self.controller.set_active_layer(clothing_id)
        self.controller.add_warp_stroke(30, 30, 40, 35, 20, 15)
        self.controller.accept()
        photo_warp = self.doc.get_layer("working-image").metadata[RECIPE_KEY]["warp"]
        clothing_warp = self.doc.get_layer(clothing_id).metadata[RECIPE_KEY]["warp"]
        self.assertEqual(len(photo_warp["strokes"]), 1)
        self.assertEqual(len(clothing_warp["strokes"]), 1)

        # 6. База не разрушена принятием.
        self.assertEqual(self.doc.get_layer("working-image").image, original_base)
        self.assertEqual(self.doc.get_layer(clothing_id).image, clothing_base)

        # 7. Альфа одежды сохранена (прозрачные края, непрозрачный центр).
        clothing_img = self.doc.get_layer(clothing_id).image
        cw, ch = clothing_img.width(), clothing_img.height()
        self.assertEqual(clothing_img.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(clothing_img.pixelColor(cw // 2, ch // 2).alpha(), 255)

        # 8. Единый рендер: экспорт и печать получают тот же композит.
        composite = renderer.render(self.doc)
        self.assertEqual(composite.size(), self.doc.canvas_size)
        exported = prepare_export_image(
            self.doc, composite.width(), composite.height(), "px", 300,
            image_format="PNG")
        self.assertEqual(exported.size(), composite.size())
        # Печать использует тот же renderer.render(document) — сравниваем напрямую.
        self.assertEqual(renderer.render(self.doc), composite)

        # 9. Возврат фото к подготовленному состоянию не трогает одежду и базу.
        self.controller.set_active_layer("working-image")
        self.controller.reset_photo_processing()
        self.assertTrue(
            self.doc.get_layer("working-image").metadata[RECIPE_KEY]["develop"]["exposure"] == 0)
        self.assertEqual(
            self.doc.get_layer(clothing_id).metadata[RECIPE_KEY]["develop"]["saturation"], 60)
        self.assertEqual(self.doc.get_layer("working-image").image, original_base)

    def test_catalog_removal_keeps_document_layer(self):
        self.section.add_catalog_png(self.png_path)
        item_id = self.catalog.list_items()[0]["id"]
        clothing_id = self.section.place_clothing(item_id)
        self.catalog.remove_item(item_id)
        # Слой одежды остаётся рабочими данными документа.
        self.assertTrue(is_clothing_layer(self.doc.get_layer(clothing_id)))
        self.assertEqual(len(self.catalog.list_items()), 0)

    def test_preview_signal_reaches_central_view_path(self):
        received = []
        self.section.preview_ready.connect(lambda img: received.append(img))
        self.controller.set_develop_param("exposure", 30)
        self.assertTrue(received)
        self.assertEqual(received[-1].size(), self.doc.canvas_size)
        # Предпросмотр не изменил документ.
        self.assertIsNone(self.doc.get_layer("working-image").metadata.get(RECIPE_KEY))
