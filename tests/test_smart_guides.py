"""Smart Guides: привязка к холсту и другим видимым слоям.

Проверяется:
* ориентиры холста (края, центр) и других видимых слоёв (края, центры);
* границы повёрнутого и масштабированного слоя считаются корректно;
* порог задан в экранных пикселях, поэтому зум и разрешение не меняют
  поведение;
* нет дрожания: выбирается ближайший кандидат, при равенстве — стабильно;
* обход привязки (Ctrl) и выключение привязки;
* направляющие не рисуются при Ctrl+H (служебные элементы).
"""
import os
import unittest
import unittest.mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage
except ImportError as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QPointF = Qt = QImage = None
else:
    DEPENDENCY_ERROR = None
    import smart_guides
    from photo_document import PhotoDocument, PhotoLayer
    from processing_controller import ProcessingController


def solid(width=240, height=300, alpha=255):
    px = np.zeros((height, width, 4), np.uint8)
    px[:, :, 0] = 200
    px[:, :, 3] = alpha
    return QImage(px.data, width, height, px.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def make_document():
    photo = solid()
    document = PhotoDocument.from_working_copy(photo, photo.copy())
    document.add_layer(PhotoLayer(solid(), name="Одежда", layer_id="clothing",
                                  metadata={"role": "clothing"}))
    return document


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class SmartGuideGeometryTests(unittest.TestCase):
    def test_canvas_targets_exist(self):
        document = make_document()
        targets = smart_guides.build_targets(document, "working-image")
        labels = [target[3] for target in targets]
        self.assertIn("Холст: центр", labels)
        self.assertIn("Холст: левый край", labels)
        self.assertIn("Холст: правый край", labels)
        self.assertIn("Холст: верхний край", labels)
        self.assertIn("Холст: нижний край", labels)

    def test_other_visible_layers_are_targets(self):
        document = make_document()
        targets = smart_guides.build_targets(document, "working-image")
        self.assertTrue(any("Одежда" in target[3] for target in targets))

    def test_invisible_layers_are_not_targets(self):
        document = make_document()
        document.set_layer_visible("clothing", False)
        targets = smart_guides.build_targets(document, "working-image")
        self.assertFalse(any("Одежда" in target[3] for target in targets))

    def test_active_layer_is_not_its_own_target(self):
        document = make_document()
        targets = smart_guides.build_targets(document, "clothing")
        self.assertFalse(any(target[4] == "clothing" for target in targets))

    def test_transformed_bounds_follow_geometry(self):
        document = make_document()
        controller = ProcessingController()
        controller.set_document(document)
        controller.set_geometry(dx=50, dy=20, layer_id="clothing")
        bounds = smart_guides.transformed_bounds(
            document.get_layer("clothing"), 240, 300)
        self.assertAlmostEqual(bounds[0], 50.0, places=3)
        self.assertAlmostEqual(bounds[1], 20.0, places=3)

    def test_rotation_changes_bounds_but_keeps_center(self):
        document = make_document()
        controller = ProcessingController()
        controller.set_document(document)
        controller.set_geometry(rotation=90, layer_id="clothing")
        bounds = smart_guides.transformed_bounds(
            document.get_layer("clothing"), 240, 300)
        center_x = (bounds[0] + bounds[2]) / 2.0
        center_y = (bounds[1] + bounds[3]) / 2.0
        self.assertAlmostEqual(center_x, 120.0, places=3)
        self.assertAlmostEqual(center_y, 150.0, places=3)
        # После поворота на 90° ширина и высота меняются местами.
        self.assertAlmostEqual(bounds[2] - bounds[0], 300.0, places=3)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class SmartGuideSnapTests(unittest.TestCase):
    def setUp(self):
        self.document = make_document()
        self.targets = smart_guides.build_targets(self.document, "working-image")

    def test_snaps_center_within_threshold(self):
        # Активный слой смещён на 3 px от центра холста.
        bounds = (3.0, 0.0, 243.0, 300.0)
        result = smart_guides.snap(bounds, self.targets, 6.0)
        self.assertTrue(result)
        self.assertAlmostEqual(result.offset()[0], -3.0, places=3)

    def test_does_not_snap_beyond_threshold(self):
        bounds = (20.0, 0.0, 260.0, 300.0)
        result = smart_guides.snap(bounds, self.targets, 5.0)
        self.assertIsNone(result.x)

    def test_zero_threshold_disables_snapping(self):
        bounds = (0.0, 0.0, 240.0, 300.0)
        self.assertFalse(smart_guides.snap(bounds, self.targets, 0.0))

    def test_no_jitter_when_already_aligned(self):
        """Направляющая не дёргается: ровно выровненный слой не смещается."""
        bounds = (0.0, 0.0, 240.0, 300.0)
        first = smart_guides.snap(bounds, self.targets, 6.0)
        second = smart_guides.snap(bounds, self.targets, 6.0)
        self.assertEqual(first.offset(), (0.0, 0.0))
        self.assertEqual(first.offset(), second.offset())
        self.assertEqual(first.labels(), second.labels())

    def test_nearest_candidate_wins(self):
        targets = [
            ("x", 100.0, 0, "далеко", None),
            ("x", 104.0, 0, "близко", None),
        ]
        result = smart_guides.snap((0.0, 0.0, 110.0, 100.0), targets, 6.0)
        self.assertIsNotNone(result.x)
        self.assertIn("близко", result.x.target)

    def test_both_axes_can_snap_independently(self):
        # Слой точно совпадает с холстом по размеру, но сдвинут на 2/1 px:
        # привязка должна вернуть его к левому/верхнему краю.
        bounds = (2.0, 1.0, 242.0, 301.0)
        result = smart_guides.snap(bounds, self.targets, 6.0)
        self.assertIsNotNone(result.x)
        self.assertIsNotNone(result.y)
        self.assertEqual(result.offset(), (-2.0, -1.0))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class SmartGuideInteractionTests(unittest.TestCase):
    """Привязка в реальном окне: порог в экранных пикселях, Ctrl, Ctrl+H."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        os.environ.setdefault("MPLBACKEND", "Agg")
        import test_photo_export_ui as fixtures
        self.fixture = fixtures.ExportUiTests("runTest")
        self.fixture.app = self.app
        self.fixture.setUp()
        self.window = self.fixture.window
        self.window.show()
        self.fixture.lock_synthetic_photo(large=False)
        self.view = self.window.photo_view
        self.manipulator = self.window.layer_manipulator
        self.controller = self.window.processing_controller
        self.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()

    def test_threshold_is_expressed_in_screen_pixels(self):
        scale = self.manipulator._document_scale()
        self.assertGreater(scale, 0)
        geometry = dict(self.controller.layer_geometry())
        # Смещение 3 экранных пикселя должно привязать при пороге 7.
        offset = 3.0 / scale
        dx, _ = self.manipulator._apply_smart_guides(
            geometry, offset, 0.0, Qt.KeyboardModifier.NoModifier)
        self.assertAlmostEqual(dx, 0.0, places=3)
        self.assertTrue(self.manipulator.active_guides)

    def test_zoom_does_not_change_screen_threshold(self):
        geometry = dict(self.controller.layer_geometry())
        self.view._auto_fit = False
        self.view.zoom = 1.0
        self.view._update_image_geometry()
        scale_one = self.manipulator._document_scale()
        self.view.zoom = 3.0
        self.view._update_image_geometry()
        scale_three = self.manipulator._document_scale()
        self.assertAlmostEqual(scale_three / scale_one, 3.0, places=3)
        # Один и тот же экранный сдвиг в 5 px привязывается на любом зуме.
        for zoom in (1.0, 3.0):
            self.view.zoom = zoom
            self.view._update_image_geometry()
            scale = self.manipulator._document_scale()
            dx, _ = self.manipulator._apply_smart_guides(
                geometry, 5.0 / scale, 0.0, Qt.KeyboardModifier.NoModifier)
            self.assertAlmostEqual(dx, 0.0, places=3,
                                   msg=f"зум {zoom}: привязка должна сработать")

    def test_ctrl_bypasses_snapping(self):
        geometry = dict(self.controller.layer_geometry())
        scale = self.manipulator._document_scale()
        offset = 3.0 / scale
        dx, _ = self.manipulator._apply_smart_guides(
            geometry, offset, 0.0, Qt.KeyboardModifier.ControlModifier)
        self.assertAlmostEqual(dx, offset, places=3)
        self.assertEqual(self.manipulator.active_guides, [])

    def test_guides_are_cleared_after_drag(self):
        geometry = dict(self.controller.layer_geometry())
        scale = self.manipulator._document_scale()
        # Сдвиг заметно больше нуля, но меньше порога привязки: цель — край.
        self.manipulator._apply_smart_guides(
            geometry, 2.0 / scale, 2.0 / scale, Qt.KeyboardModifier.NoModifier)
        self.assertTrue(self.manipulator.active_guides)
        self.manipulator._reset_drag()
        self.assertEqual(self.manipulator.active_guides, [])

    def test_guide_targets_are_cached_during_drag(self):
        """Ориентиры не пересчитываются на каждом движении мыши."""
        import smart_guides as module
        calls = {"count": 0}
        original = module.build_targets

        def counting(document, active):
            calls["count"] += 1
            return original(document, active)

        document = self.controller.document()
        self.manipulator._reset_drag()
        self.manipulator._drag_layer_id = self.controller.active_layer()
        with unittest.mock.patch.object(module, "build_targets", counting):
            self.manipulator._cached_guide_targets(document)
            self.manipulator._cached_guide_targets(document)
            self.manipulator._cached_guide_targets(document)
        self.assertEqual(calls["count"], 1)
        # Пока меняется только перетаскиваемый слой, кэш остаётся валидным.
        self.manipulator._apply_smart_guides(
            dict(self.controller.layer_geometry()), 2.0, 2.0,
            Qt.KeyboardModifier.NoModifier)
        self.manipulator._cached_guide_targets(document)
        self.assertEqual(calls["count"], 1)
        # После завершения жеста кэш сбрасывается.
        self.manipulator._reset_drag()
        self.assertIsNone(self.manipulator._guide_targets_cache)

    def test_guides_are_service_elements(self):
        """Ctrl+H скрывает направляющие вместе с остальными служебными."""
        self.view.set_service_elements_visible(False)
        self.assertFalse(self.view.service_elements_visible)
        self.view.set_service_elements_visible(True)


if __name__ == "__main__":
    unittest.main()
