"""Курсор кистей Пластики/Ретуши/Резинки: видимый контур, масштаб, экспорт.

Требования задания:

* видимый контур кисти во всех трёх кистевых разделах;
* диаметр контура соответствует реальному размеру кисти и масштабируется
  вместе с зумом, а не зависит от разрешения фотографии;
* мягкость понятна (внутренний круг — зона полного действия);
* контур не попадает в экспорт;
* контур не мешает панорамированию пробелом и не появляется без кисти.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

import test_photo_export_ui as fixtures

if fixtures.DEPENDENCY_ERROR is None:
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication
    from photo_export import prepare_export_image


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class BrushCursorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.fixture = fixtures.ExportUiTests("runTest")
        self.fixture.app = self.app
        self.fixture.setUp()
        self.window = self.fixture.window
        self.window.show()
        self.fixture.lock_synthetic_photo(large=False)
        self.controller = self.window.processing_controller
        self.section = self.window.processing_section
        self.view = self.window.photo_view
        self.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()

    def enable(self, section, property_name):
        self.controller.set_active_section(section)
        getattr(self.section, property_name).setChecked(True)
        self.app.processEvents()

    def disable(self, property_name):
        getattr(self.section, property_name).setChecked(False)
        self.app.processEvents()

    def test_cursor_appears_only_for_active_brush(self):
        self.assertIsNone(self.view.processing_brush_cursor)
        self.enable("retouch", "retouch_brush_button")
        self.assertIsNotNone(self.view.processing_brush_cursor)
        self.disable("retouch_brush_button")
        self.assertIsNone(self.view.processing_brush_cursor)

    def test_every_brush_section_has_a_cursor(self):
        for section, button in (("warp", "warp_brush_button"),
                                ("retouch", "retouch_brush_button"),
                                ("eraser", "eraser_brush_button")):
            with self.subTest(section=section):
                self.enable(section, button)
                self.assertIsNotNone(self.view.processing_brush_cursor)
                self.disable(button)

    def test_radius_comes_from_section_and_scales_with_zoom(self):
        self.enable("eraser", "eraser_brush_button")
        self.section.eraser_radius.setValue(60)
        self.app.processEvents()
        self.window._update_processing_brush_cursor()
        self.app.processEvents()
        radius, _ = self.view.processing_brush_cursor
        self.assertEqual(radius, 60.0)
        # Радиус задан в пикселях изображения: при увеличении зума контур
        # увеличивается ровно во столько же раз.
        self.view._auto_fit = False
        self.view.zoom = 1.0
        self.view._update_image_geometry()
        scale_one = self.view.image_rect.width() / self.view.pixmap.width()
        self.view.zoom = 2.0
        self.view._update_image_geometry()
        scale_two = self.view.image_rect.width() / self.view.pixmap.width()
        self.assertAlmostEqual(scale_two / scale_one, 2.0, places=4)

    def test_softness_is_exposed(self):
        self.enable("eraser", "eraser_brush_button")
        self.section.eraser_softness.setValue(0)
        self.window._update_processing_brush_cursor()
        self.app.processEvents()
        _, softness = self.view.processing_brush_cursor
        self.assertEqual(softness, 0.0)
        self.section.eraser_softness.setValue(100)
        self.window._update_processing_brush_cursor()
        self.app.processEvents()
        _, softness = self.view.processing_brush_cursor
        self.assertEqual(softness, 1.0)

    def test_space_pan_takes_priority_over_cursor(self):
        self.enable("eraser", "eraser_brush_button")
        self.view.set_space_pan(True)
        self.assertEqual(self.view.cursor().shape(), Qt.CursorShape.OpenHandCursor)
        self.view.set_space_pan(False)

    def test_cursor_is_never_exported(self):
        """Оверлеи и контур — служебные элементы и не входят в экспорт."""
        self.enable("eraser", "eraser_brush_button")
        self.view._last_cursor_view_pos = QPointF(
            self.view.image_rect.center())
        self.view.processing_brush_cursor = (200.0, 1.0)
        self.view.update()
        self.app.processEvents()
        export = prepare_export_image(
            self.window.photo_document, 40, 50, "px", 300, image_format="png")
        # Синтетическое фото — сплошной красный; контур не должен изменить
        # ни один пиксель экспорта.
        self.assertEqual(export.pixelColor(20, 25).name(), QColor("red").name())

    def test_cursor_disappears_when_composition_unlocked(self):
        self.enable("eraser", "eraser_brush_button")
        self.assertIsNotNone(self.view.processing_brush_cursor)
        self.window.unlock_composition()
        self.app.processEvents()
        self.assertIsNone(self.view.processing_brush_cursor)


if __name__ == "__main__":
    unittest.main()
