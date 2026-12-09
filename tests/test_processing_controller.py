"""Контроллер обработки: сессии проявки/пластики/ретуши/геометрии (Э3/Э4).

Критерии приёмки: предпросмотр не мутирует живой документ; «Принять» пишет
рецепт в документ (revision растёт, база цела); «Отменить» не меняет
подтверждённое состояние; сброс проявки/пластики независим; проявка и пластика
фотографии и одежды независимы; защищённые слои недоступны; фон исключён из
проявки; переключение разделов не теряет подтверждённое; before/after;
возврат фото к подготовленному состоянию сохраняет базу.
"""
import os
import sys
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
    from photo_document import PhotoDocument, PhotoLayer, CompositeRenderer
    from processing_controller import ProcessingController, is_protected
    from clothing_import import import_clothing


_WARP_TEST_CLEANUP = None


def setUpModule():
    global _WARP_TEST_CLEANUP
    if DEPENDENCY_ERROR is None:
        from warp_test_support import install_identity_gegl_if_unavailable
        _WARP_TEST_CLEANUP = install_identity_gegl_if_unavailable()


def tearDownModule():
    if _WARP_TEST_CLEANUP is not None:
        _WARP_TEST_CLEANUP()


def gradient(width, height, alpha=255):
    yy, xx = np.mgrid[0:height, 0:width]
    px = np.zeros((height, width, 4), np.uint8)
    px[:, :, 0] = (xx * 255 // max(1, width - 1)).astype(np.uint8)
    px[:, :, 1] = (yy * 255 // max(1, height - 1)).astype(np.uint8)
    px[:, :, 2] = 128
    px[:, :, 3] = alpha
    return QImage(px.data, width, height, px.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def make_controller():
    photo = gradient(48, 32)
    doc = PhotoDocument.from_working_copy(photo, photo.copy())
    clothing = PhotoLayer(gradient(48, 32, alpha=200), name="Одежда",
                          layer_id="clothing-1", metadata={"role": "clothing"})
    doc.add_layer(clothing)
    controller = ProcessingController()
    controller.set_document(doc)
    return controller, doc


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class ControllerDevelopTests(unittest.TestCase):
    def test_default_layer_is_photo(self):
        controller, _ = make_controller()
        self.assertEqual(controller.active_layer(), "working-image")

    def test_preview_does_not_mutate_document(self):
        controller, doc = make_controller()
        revision = doc.revision
        controller.set_develop_param("exposure", 50)
        self.assertEqual(doc.revision, revision)
        self.assertIsNone(doc.get_layer("working-image").metadata.get("recipe"))
        self.assertTrue(controller.has_pending())

    def test_accept_commits_recipe_base_intact(self):
        controller, doc = make_controller()
        base = doc.get_layer("working-image").image
        controller.set_develop_param("exposure", 50)
        controller.accept()
        self.assertFalse(controller.has_pending())
        recipe = doc.get_layer("working-image").metadata.get("recipe")
        self.assertEqual(recipe["develop"]["exposure"], 50)
        self.assertEqual(doc.get_layer("working-image").image, base)

    def test_cancel_discards_pending(self):
        controller, doc = make_controller()
        controller.set_develop_param("brightness", 40)
        controller.cancel()
        self.assertFalse(controller.has_pending())
        self.assertIsNone(doc.get_layer("working-image").metadata.get("recipe"))

    def test_reset_develop(self):
        controller, _ = make_controller()
        controller.set_develop_param("contrast", 60)
        controller.reset_develop()
        self.assertEqual(controller.pending_recipe()["develop"]["contrast"], 0)

    def test_develop_photo_independent_of_clothing(self):
        controller, doc = make_controller()
        controller.set_active_layer("working-image")
        controller.set_develop_param("saturation", 80)
        controller.accept()
        self.assertIsNone(doc.get_layer("clothing-1").metadata.get("recipe"))

    def test_develop_clothing_independent_of_photo(self):
        controller, doc = make_controller()
        controller.set_active_layer("clothing-1")
        controller.set_develop_param("exposure", 30)
        controller.accept()
        self.assertIsNone(doc.get_layer("working-image").metadata.get("recipe"))
        self.assertEqual(
            doc.get_layer("clothing-1").metadata["recipe"]["develop"]["exposure"], 30)

    def test_reedit_after_accept_recomputes_from_base(self):
        controller, doc = make_controller()
        base = doc.get_layer("working-image").image
        controller.set_develop_param("exposure", 60)
        controller.accept()
        controller.set_develop_param("exposure", 0)
        controller.accept()
        recipe = doc.get_layer("working-image").metadata["recipe"]
        self.assertEqual(recipe["develop"]["exposure"], 0)
        self.assertEqual(doc.get_layer("working-image").image, base)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class ControllerWarpTests(unittest.TestCase):
    def test_warp_preview_and_accept(self):
        controller, doc = make_controller()
        base = doc.get_layer("working-image").image
        revision = doc.revision
        controller.add_warp_stroke(10, 10, 20, 12, 8, 6)
        self.assertEqual(doc.revision, revision)
        controller.accept()
        recipe = doc.get_layer("working-image").metadata["recipe"]
        self.assertEqual(len(recipe["warp"]["strokes"]), 1)
        self.assertEqual(doc.get_layer("working-image").image, base)

    def test_sequential_strokes_accumulate_in_recipe(self):
        controller, _ = make_controller()
        controller.add_warp_stroke(10, 10, 18, 10, 8, 5)
        controller.add_warp_stroke(30, 16, 38, 16, 8, 5)
        self.assertEqual(len(controller.pending_recipe()["warp"]["strokes"]), 2)

    def test_pending_warp_is_committed_before_later_layer_move(self):
        controller, doc = make_controller()
        controller.add_warp_stroke(10, 10, 18, 12, 8, 6)
        self.assertTrue(controller.has_pending())

        controller.set_geometry(dx=9, dy=3, layer_id="working-image")
        self.assertFalse(controller.has_pending())
        self.assertEqual(len(controller.history().entries()), 2)

        # Первая отмена убирает только более позднее перемещение.
        self.assertTrue(controller.undo())
        recipe = doc.get_layer("working-image").metadata["recipe"]
        self.assertEqual(recipe["geometry"]["dx"], 0.0)
        self.assertEqual(len(recipe["warp"]["strokes"]), 1)
        # Вторая отмена убирает более раннюю пластику.
        self.assertTrue(controller.undo())
        self.assertIsNone(doc.get_layer("working-image").metadata.get("recipe"))

    def test_interactive_warp_preview_runs_in_worker_on_scaled_copy(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        photo = gradient(2400, 1600)
        doc = PhotoDocument.from_working_copy(photo, photo.copy())
        controller = ProcessingController()
        controller.set_document(doc)
        frames = []
        controller.interactive_preview_changed.connect(frames.append)

        try:
            controller.begin_interactive_preview(kind="warp")
            controller.add_warp_stroke(500, 350, 540, 365, 110, 22)
            self.assertTrue(controller._interactive_dirty)
            self.assertTrue(controller.wait_for_interactive_preview(timeout=10.0))
            app.processEvents()
            self.assertTrue(frames, "Фоновый предпросмотр пластики не выдал кадр")
            self.assertEqual(max(frames[-1].width(), frames[-1].height()),
                             controller.INTERACTIVE_PREVIEW_MAX_SIDE)
            controller.end_interactive_preview()
            self.assertFalse(controller._interactive_dirty)
            self.assertTrue(controller.has_pending())
        finally:
            controller.shutdown_preview_worker()

    def test_warp_protection_recorded(self):
        controller, _ = make_controller()
        controller.add_warp_protection(24, 16, 10)
        self.assertEqual(len(controller.pending_recipe()["warp"]["protection"]), 1)

    def test_reset_warp(self):
        controller, _ = make_controller()
        controller.add_warp_stroke(10, 10, 18, 10, 8, 5)
        controller.reset_warp()
        self.assertEqual(controller.pending_recipe()["warp"]["strokes"], [])

    def test_warp_clothing_independent_of_photo(self):
        controller, doc = make_controller()
        controller.set_active_layer("clothing-1")
        controller.add_warp_stroke(24, 16, 30, 16, 8, 6)
        controller.accept()
        self.assertIsNone(doc.get_layer("working-image").metadata.get("recipe"))
        self.assertEqual(
            len(doc.get_layer("clothing-1").metadata["recipe"]["warp"]["strokes"]), 1)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class ControllerSessionTests(unittest.TestCase):
    def test_compatibility_matrix_per_layer_kind(self):
        """Единая матрица: проявка = все пользовательские слои (включая фон)."""
        controller, doc = make_controller()
        protected = PhotoLayer(gradient(48, 32), layer_id="corner",
                               metadata={"role": "protected-stamp-corner"})
        doc.add_layer(protected)
        background = PhotoLayer(gradient(48, 32), layer_id="background-fill",
                                metadata={"role": "replaceable-background"})
        doc.add_layer(background)
        controller.refresh()
        develop_ids = [l.layer_id for l in controller.compatible_layers("develop")]
        self.assertIn("working-image", develop_ids)
        self.assertIn("clothing-1", develop_ids)
        self.assertIn("background-fill", develop_ids)
        self.assertNotIn("corner", develop_ids)
        # Фон не ретушируется и не пластикуется; одежда — только раздел «Одежда».
        for section in ("retouch", "warp"):
            ids = [l.layer_id for l in controller.compatible_layers(section)]
            self.assertNotIn("background-fill", ids)
            self.assertIn("working-image", ids)
            self.assertIn("clothing-1", ids)
        self.assertEqual(
            [l.layer_id for l in controller.compatible_layers("clothing")],
            ["clothing-1"],
        )
        self.assertNotIn("corner", [l.layer_id
                                    for l in controller.compatible_layers("background")])

    def test_set_active_layer_rejects_protected(self):
        controller, doc = make_controller()
        doc.add_layer(PhotoLayer(gradient(48, 32), layer_id="corner",
                                 metadata={"role": "protected-stamp-corner"}))
        controller.refresh()
        with self.assertRaises(ValueError):
            controller.set_active_layer("corner")

    def test_section_switch_keeps_committed(self):
        controller, doc = make_controller()
        controller.set_develop_param("exposure", 40)
        controller.accept()
        controller.set_active_section("warp")
        controller.set_active_section("develop")
        self.assertEqual(
            doc.get_layer("working-image").metadata["recipe"]["develop"]["exposure"], 40)

    def test_before_after_shows_committed(self):
        controller, doc = make_controller()
        controller.set_develop_param("exposure", 80)
        images = []
        controller.preview_changed.connect(lambda img: images.append(img))
        controller.set_before_after(True)
        before = images[-1]
        controller.set_before_after(False)
        after = images[-1]
        self.assertNotEqual(before, after)
        self.assertEqual(before, CompositeRenderer().render(doc))

    def test_geometry_and_retouch(self):
        controller, _ = make_controller()
        controller.set_active_layer("clothing-1")
        controller.set_geometry(dx=5, scale=1.2)
        self.assertEqual(controller.pending_recipe()["geometry"]["dx"], 5)
        controller.add_retouch_stroke(24, 16, 8, 60)
        self.assertEqual(len(controller.pending_recipe()["retouch"]["strokes"]), 1)

    def test_reset_photo_processing_keeps_base(self):
        controller, doc = make_controller()
        base = doc.get_layer("working-image").image
        controller.set_develop_param("exposure", 70)
        controller.add_warp_stroke(10, 10, 18, 10, 8, 5)
        controller.accept()
        controller.reset_photo_processing()
        recipe = doc.get_layer("working-image").metadata["recipe"]
        self.assertEqual(recipe["develop"]["exposure"], 0)
        self.assertEqual(recipe["warp"]["strokes"], [])
        self.assertEqual(doc.get_layer("working-image").image, base)


if __name__ == "__main__":
    unittest.main()
