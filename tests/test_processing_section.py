"""Интерфейс редактора: ProcessingSection/ToolRegistry/ToolDispatcher (Э5).

Headless-проверка (offscreen): пять разделов, ползунки проявки управляют
контроллером, выбор слоя и совместимость, панель действий (принять/отменить/
сброс), каталог одежды и импорт рабочего слоя, геометрия, переключение
разделов не теряет подтверждённое. Интеграция с main.py проверяется отдельно
(среда Arena не запускает полный GUI из-за cv2).
"""
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication, QSlider
except ImportError as error:
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QSize = Qt = QColor = QImage = QApplication = QSlider = None
else:
    DEPENDENCY_ERROR = None
    from photo_document import PhotoDocument, PhotoLayer
    from processing_controller import ProcessingController
    from processing_section import ProcessingSection
    from clothing_catalog import ClothingCatalog
    from tool_registry import ToolRegistry
    from tool_dispatcher import ToolDispatcher


def gradient(width, height, alpha=255):
    yy, xx = np.mgrid[0:height, 0:width]
    px = np.zeros((height, width, 4), np.uint8)
    px[:, :, 0] = (xx * 255 // max(1, width - 1)).astype(np.uint8)
    px[:, :, 1] = 100
    px[:, :, 2] = 150
    px[:, :, 3] = alpha
    return QImage(px.data, width, height, px.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def make_png(path, alpha=180):
    image = QImage(30, 40, QImage.Format.Format_RGBA8888)
    image.fill(QColor(40, 80, 140, alpha))
    image.save(path, "PNG")
    return path


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class ProcessingSectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.catalog = ClothingCatalog(os.path.join(self.tmp.name, "clothing"))
        photo = gradient(48, 32)
        self.doc = PhotoDocument.from_working_copy(photo, photo.copy())
        self.controller = ProcessingController()
        self.controller.set_document(self.doc)
        self.section = ProcessingSection(self.controller, catalog=self.catalog)

    def tearDown(self):
        import shiboken6
        try:
            self.controller.preview_changed.disconnect(self.section._on_preview_changed)
            self.controller.state_changed.disconnect(self.section._sync_from_controller)
        except (RuntimeError, TypeError):
            pass
        if shiboken6.isValid(self.section):
            shiboken6.delete(self.section)
        self.section = None
        self.controller = None
        self.doc = None
        QApplication.processEvents()
        import gc
        gc.collect()
        QApplication.processEvents()
        self.tmp.cleanup()

    def test_six_sections(self):
        names = [self.section.tabs.tabText(i) for i in range(self.section.tabs.count())]
        self.assertEqual(
            names,
            ["Проявка", "Фон", "Ретушь", "Пластика", "Одежда", "Резинка"],
        )

    def test_develop_slider_drives_controller(self):
        slider, spin = self.section._develop_controls["exposure"]
        slider.setValue(45)
        self.assertEqual(self.controller.pending_recipe()["develop"]["exposure"], 45)
        self.assertTrue(self.controller.has_pending())

    def test_all_brushes_use_horizontal_sliders_for_size_and_softness(self):
        controls = (
            self.section.retouch_radius,
            self.section.retouch_strength,
            self.section.warp_radius,
            self.section.warp_strength,
            self.section.eraser_radius,
            self.section.eraser_softness,
        )
        for control in controls:
            with self.subTest(control=control):
                self.assertIsInstance(control, QSlider)
                self.assertEqual(control.orientation(), Qt.Orientation.Horizontal)

    def test_develop_reset_button(self):
        slider, _ = self.section._develop_controls["contrast"]
        slider.setValue(60)
        self.section._on_develop_reset("contrast")
        self.assertEqual(self.controller.pending_recipe()["develop"]["contrast"], 0)

    def test_accept_button_commits(self):
        slider, _ = self.section._develop_controls["brightness"]
        slider.setValue(30)
        self.section.accept_button.click()
        self.assertFalse(self.controller.has_pending())
        self.assertEqual(
            self.doc.get_layer("working-image").metadata["recipe"]["develop"]["brightness"], 30)

    def test_cancel_button_discards(self):
        slider, _ = self.section._develop_controls["saturation"]
        slider.setValue(50)
        self.section.cancel_button.click()
        self.assertFalse(self.controller.has_pending())
        self.assertIsNone(self.doc.get_layer("working-image").metadata.get("recipe"))

    def test_layer_selector_lists_compatible(self):
        self.doc.add_layer(PhotoLayer(gradient(48, 32), layer_id="corner",
                                      metadata={"role": "protected-stamp-corner"}))
        self.controller.refresh()
        ids = [self.section.layer_selector.itemData(i)
               for i in range(self.section.layer_selector.count())]
        self.assertIn("working-image", ids)
        self.assertNotIn("corner", ids)

    def test_catalog_add_and_place(self):
        png = make_png(os.path.join(self.tmp.name, "shirt.png"))
        self.section.add_catalog_png(png, name="Рубашка")
        self.assertEqual(self.section.catalog_list.count(), 1)
        self.section.catalog_list.setCurrentRow(0)
        layer_id = self.section._on_place_clothing()
        self.assertIsNotNone(self.doc.get_layer(layer_id))
        self.assertEqual(self.doc.get_layer(layer_id).metadata["role"], "clothing")

    def test_clothing_placement_and_layer_move_undo_in_strict_reverse_order(self):
        png = make_png(os.path.join(self.tmp.name, "shirt.png"))
        self.section.add_catalog_png(png, name="Рубашка")
        self.section.catalog_list.setCurrentRow(0)
        initial_mask = self.doc.get_layer("working-image").mask
        self.assertTrue(self.controller.erase_stroke(12, 10, 12, 10, 4, 0.0))
        layer_id = self.section.place_clothing(self.section._selected_catalog_id())

        self.controller.set_geometry(dx=17.0, dy=4.0, layer_id=layer_id)
        self.assertEqual(
            self.controller.history().labels(),
            ["\u0420\u0435\u0437\u0438\u043d\u043a\u0430", "\u0420\u0430\u0437\u043c\u0435\u0449\u0435\u043d\u0438\u0435 \u043e\u0434\u0435\u0436\u0434\u044b", "\u041f\u0435\u0440\u0435\u043c\u0435\u0449\u0435\u043d\u0438\u0435 \u0441\u043b\u043e\u044f"],
        )

        # Три отмены идут строго назад: движение, размещение, затем резинка.
        self.assertTrue(self.controller.undo())
        self.assertEqual(self.controller.layer_geometry(layer_id)["dx"], 0.0)
        self.assertTrue(self.controller.undo())
        with self.assertRaises(KeyError):
            self.doc.get_layer(layer_id)
        self.assertNotEqual(self.doc.get_layer("working-image").mask, initial_mask)
        self.assertTrue(self.controller.undo())
        self.assertEqual(self.doc.get_layer("working-image").mask, initial_mask)

        self.assertTrue(self.controller.redo())
        self.assertNotEqual(self.doc.get_layer("working-image").mask, initial_mask)
        self.assertTrue(self.controller.redo())
        self.assertIsNotNone(self.doc.get_layer(layer_id))
        self.assertTrue(self.controller.redo())
        self.assertEqual(self.controller.layer_geometry(layer_id)["dx"], 17.0)

    def test_warp_brush_maximum_is_500(self):
        self.assertEqual(self.section.warp_radius.maximum(), 500)

    def test_catalog_remove_keeps_layer(self):
        png = make_png(os.path.join(self.tmp.name, "shirt.png"))
        self.section.add_catalog_png(png)
        self.section.catalog_list.setCurrentRow(0)
        layer_id = self.section._on_place_clothing()
        base = self.doc.get_layer(layer_id).image
        self.section._on_remove_catalog()
        self.assertEqual(self.section.catalog_list.count(), 0)
        self.assertEqual(self.doc.get_layer(layer_id).image, base)

    def test_geometry_control_drives_controller(self):
        png = make_png(os.path.join(self.tmp.name, "shirt.png"))
        self.section.add_catalog_png(png)
        self.section.catalog_list.setCurrentRow(0)
        layer_id = self.section._on_place_clothing()
        self.section._geometry_controls["dx"].setValue(12.0)
        self.assertEqual(self.controller.pending_recipe(layer_id)["geometry"]["dx"], 12.0)

    def test_tab_switch_keeps_committed(self):
        slider, _ = self.section._develop_controls["exposure"]
        slider.setValue(40)
        self.section.accept_button.click()
        self.section.tabs.setCurrentIndex(3)  # Пластика
        self.section.tabs.setCurrentIndex(0)  # Проявка
        self.assertEqual(
            self.doc.get_layer("working-image").metadata["recipe"]["develop"]["exposure"], 40)

    def test_preview_signal_emitted(self):
        images = []
        self.section.preview_ready.connect(lambda img: images.append(img))
        slider, _ = self.section._develop_controls["exposure"]
        slider.setValue(20)
        self.assertTrue(images)
        self.assertFalse(images[-1].isNull())


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class RegistryDispatcherTests(unittest.TestCase):
    def test_registry_compatibility(self):
        registry = ToolRegistry()
        photo = PhotoLayer(gradient(8, 8), layer_id="working-image")
        clothing = PhotoLayer(gradient(8, 8), layer_id="c", metadata={"role": "clothing"})
        background = PhotoLayer(gradient(8, 8), layer_id="bg",
                                metadata={"role": "replaceable-background"})
        protected = PhotoLayer(gradient(8, 8), layer_id="corner",
                               metadata={"role": "protected-stamp-corner"})
        # Проявка доступна и фону (требование доработки), и фото, и одежде.
        self.assertTrue(registry.is_compatible("develop", photo))
        self.assertTrue(registry.is_compatible("develop", clothing))
        self.assertTrue(registry.is_compatible("develop", background))
        self.assertFalse(registry.is_compatible("warp", protected))
        self.assertFalse(registry.is_compatible("retouch", background))
        self.assertFalse(registry.is_compatible("warp", background))
        self.assertTrue(registry.is_compatible("clothing", clothing))
        self.assertFalse(registry.is_compatible("clothing", photo))
        self.assertTrue(registry.is_compatible("background", photo))
        self.assertFalse(registry.is_compatible("background", background))
        for section in ("develop", "background", "retouch", "warp",
                        "clothing", "eraser"):
            self.assertTrue(registry.is_compatible(section, photo)
                            or section in ("clothing",))
        self.assertTrue(registry.incompatibility_reason("retouch", background))
        self.assertTrue(registry.incompatibility_reason("clothing", photo))

    def test_dispatcher_routes(self):
        photo = gradient(16, 16)
        doc = PhotoDocument.from_working_copy(photo, photo.copy())
        controller = ProcessingController()
        controller.set_document(doc)
        dispatcher = ToolDispatcher(controller)
        dispatcher.develop_param("exposure", 25)
        self.assertEqual(controller.pending_recipe()["develop"]["exposure"], 25)
        dispatcher.brush_stroke("warp", 4, 4, 8, 4, 6, 5)
        self.assertEqual(len(controller.pending_recipe()["warp"]["strokes"]), 1)
        dispatcher.brush_stroke("warp", 8, 8, 8, 8, 6, 5, protect=True)
        self.assertEqual(len(controller.pending_recipe()["warp"]["protection"]), 1)
        dispatcher.brush_stroke("retouch", 4, 4, 6, 6, 5, 50)
        self.assertEqual(len(controller.pending_recipe()["retouch"]["strokes"]), 1)
        dispatcher.accept()
        self.assertFalse(controller.has_pending())


if __name__ == "__main__":
    unittest.main()
