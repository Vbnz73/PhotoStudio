"""Ctrl+H: скрытие служебных элементов без изменения документа.

Требования задания:

* скрываются ориентиры, точки, рамки, маркеры, направляющие и подписи;
* инструменты продолжают работать, состояние документа не меняется;
* служебные элементы не попадают в экспорт при любом состоянии флага;
* в текстовых полях сочетание не перехватывается.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

import test_photo_export_ui as fixtures

if fixtures.DEPENDENCY_ERROR is None:
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit, QSpinBox
    from photo_export import prepare_export_image


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class ServiceElementsTests(unittest.TestCase):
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
        self.view = self.window.photo_view
        self.controller = self.window.processing_controller
        self.section = self.window.processing_section
        self.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()

    def test_physical_key_works_in_russian_layout(self):
        """Ctrl+Р на той же физической клавише тоже переключает (аудит §11.3.2)."""
        from PySide6.QtGui import QKeyEvent
        window = self.window
        event = QKeyEvent(QKeyEvent.Type.KeyPress, ord("Р"),
                          Qt.KeyboardModifier.ControlModifier, "р")
        self.assertTrue(window._is_service_elements_key(event))
        latin = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_H,
                          Qt.KeyboardModifier.ControlModifier, "h")
        self.assertTrue(window._is_service_elements_key(latin))
        shifted = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_H,
                            Qt.KeyboardModifier.ControlModifier
                            | Qt.KeyboardModifier.ShiftModifier, "H")
        self.assertFalse(window._is_service_elements_key(shifted))
        plain = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_H,
                          Qt.KeyboardModifier.NoModifier, "h")
        self.assertFalse(window._is_service_elements_key(plain))

    def test_ctrl_h_toggles_through_event_filter(self):
        before = self.view.service_elements_visible
        self.view.setFocus()
        self.app.processEvents()
        QTest.keyClick(self.view, Qt.Key.Key_H,
                       Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertNotEqual(self.view.service_elements_visible, before)

    def test_shortcut_is_registered(self):
        self.assertEqual(self.window.shortcut_service_elements.key(),
                         QKeySequence("Ctrl+H"))

    def test_toggle_hides_and_restores_service_elements(self):
        self.assertTrue(self.view.service_elements_visible)
        self.view.toggle_service_elements()
        self.assertFalse(self.view.service_elements_visible)
        self.view.toggle_service_elements()
        self.assertTrue(self.view.service_elements_visible)

    def test_document_state_is_untouched(self):
        document = self.window.photo_document
        revision = document.revision
        layers = [layer.layer_id for layer in document.layers]
        crop = QRectF(self.view.crop_rect)
        self.window.toggle_service_elements()
        self.app.processEvents()
        self.assertEqual(document.revision, revision)
        self.assertEqual([l.layer_id for l in document.layers], layers)
        self.assertEqual(self.view.crop_rect, crop)
        self.assertTrue(self.view.composition_locked)

    def test_tools_keep_working_while_hidden(self):
        self.controller.set_active_section("eraser")
        self.window.toggle_service_elements()
        self.app.processEvents()
        self.assertTrue(self.controller.erase_stroke(15, 20, 25, 30, 6, 0.5))
        self.assertEqual(self.controller.layer_alpha_at(None, 20, 25), 0)
        self.assertEqual(self.controller.history().labels(), ["Резинка"])

    def test_brush_cursor_is_hidden_with_service_elements(self):
        self.controller.set_active_section("eraser")
        self.section.eraser_brush_button.setChecked(True)
        self.app.processEvents()
        self.assertIsNotNone(self.view.processing_brush_cursor)
        self.window.toggle_service_elements()
        self.app.processEvents()
        self.assertIsNone(self.view.processing_brush_cursor)
        self.window.toggle_service_elements()
        self.app.processEvents()
        self.assertIsNotNone(self.view.processing_brush_cursor)
        self.section.eraser_brush_button.setChecked(False)

    def test_text_field_is_not_hijacked(self):
        before = self.view.service_elements_visible
        editor = QLineEdit(self.window)
        editor.setText("текст")
        editor.show()
        editor.setFocus()
        self.app.processEvents()
        QTest.keyClick(editor, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(self.view.service_elements_visible, before)
        editor.close()
        editor.deleteLater()

    def test_spin_box_is_not_hijacked(self):
        before = self.view.service_elements_visible
        spin = QSpinBox(self.window)
        spin.setValue(3)
        spin.show()
        spin.setFocus()
        self.app.processEvents()
        QTest.keyClick(spin, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(self.view.service_elements_visible, before)
        spin.close()
        spin.deleteLater()

    def test_export_is_identical_in_both_states(self):
        """Служебные элементы не попадают в экспорт ни при каком флаге."""
        visible_export = prepare_export_image(
            self.window.photo_document, 40, 50, "px", 300, image_format="png")
        self.window.toggle_service_elements()
        self.app.processEvents()
        hidden_export = prepare_export_image(
            self.window.photo_document, 40, 50, "px", 300, image_format="png")
        self.assertEqual(
            visible_export.convertToFormat(visible_export.Format.Format_RGBA8888),
            hidden_export.convertToFormat(hidden_export.Format.Format_RGBA8888),
        )


if __name__ == "__main__":
    unittest.main()
