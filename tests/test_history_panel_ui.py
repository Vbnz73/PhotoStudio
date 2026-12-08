"""Панель «История» и Ctrl+Z / Ctrl+Shift+Z в реальном окне.

Проверяется:
* панель показывает «Исходное состояние» и каждый пункт истории;
* щелчок по пункту переводит документ в это состояние;
* кнопки ↶/↷ синхронизированы с историей и меняют документ;
* смена раздела не сбрасывает панель;
* Ctrl+Z/Ctrl+Shift+Z работают через окно, но НЕ перехватываются в полях
  ввода (там отмена обязана остаться текстовой).
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

import test_photo_export_ui as fixtures

if fixtures.DEPENDENCY_ERROR is None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence, QColor, QPalette
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit, QSpinBox
    from history_panel import ORIGIN_LABEL


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class HistoryPanelUiTests(unittest.TestCase):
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
        self.panel = self.window.history_panel
        self.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()

    def add_entry(self, value=12, label="Проявка"):
        self.controller.begin_gesture(label)
        self.controller.set_develop_param("exposure", value)
        self.controller.end_gesture()
        self.controller.accept()
        self.app.processEvents()

    def test_panel_starts_with_origin_and_disabled_buttons(self):
        self.assertEqual(self.panel.list_widget.count(), 1)
        self.assertEqual(self.panel.list_widget.item(0).text(), ORIGIN_LABEL)
        self.assertFalse(self.panel.undo_button.isEnabled())
        self.assertFalse(self.panel.redo_button.isEnabled())

    def test_panel_lists_and_jumps_to_state(self):
        self.add_entry(10)
        self.add_entry(25)
        self.assertEqual(self.panel.list_widget.count(), 3)
        self.assertEqual(
            [self.panel.list_widget.item(i).text() for i in range(1, 3)],
            ["Проявка", "Проявка"],
        )
        self.assertTrue(self.panel.undo_button.isEnabled())
        def committed_exposure():
            raw = self.window.photo_document.get_layer(
                "working-image").metadata.get("recipe") or {}
            return (raw.get("develop") or {}).get("exposure")

        # Переход к исходному состоянию через список: рецепта нет вовсе.
        self.panel.list_widget.setCurrentRow(0)
        self.app.processEvents()
        self.assertIsNone(committed_exposure())
        self.assertTrue(self.panel.redo_button.isEnabled())
        # И обратно — к состоянию после первого пункта.
        self.panel.list_widget.setCurrentRow(1)
        self.app.processEvents()
        self.assertEqual(committed_exposure(), 10)
        self.panel.list_widget.setCurrentRow(2)
        self.app.processEvents()
        self.assertEqual(committed_exposure(), 25)

    def test_panel_buttons_undo_redo(self):
        self.add_entry(10)
        self.panel.undo_button.click()
        self.app.processEvents()
        self.assertEqual(self.controller.history().index(), 0)
        self.assertTrue(self.panel.redo_button.isEnabled())
        self.panel.redo_button.click()
        self.app.processEvents()
        self.assertEqual(self.controller.history().index(), 1)

    def test_panel_survives_section_switch(self):
        self.add_entry(10)
        for index in range(self.window.processing_section.tabs.count()):
            self.window.processing_section.tabs.setCurrentIndex(index)
            self.app.processEvents()
        self.assertEqual(self.panel.list_widget.count(), 2)
        self.assertTrue(self.panel.undo_button.isEnabled())

    def test_ctrl_z_and_ctrl_shift_z_via_shortcuts(self):
        self.add_entry(33)
        before = self.controller.history().index()
        QTest.keyClick(self.window, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(self.controller.history().index(), before - 1)
        QTest.keyClick(self.window, Qt.Key.Key_Z,
                       Qt.KeyboardModifier.ControlModifier
                       | Qt.KeyboardModifier.ShiftModifier)
        self.app.processEvents()
        self.assertEqual(self.controller.history().index(), before)

    def test_shortcut_does_not_hijack_text_editing(self):
        self.add_entry(33)
        index_before = self.controller.history().index()
        editor = QLineEdit(self.window)
        editor.setText("текст")
        editor.show()
        editor.setFocus()
        self.app.processEvents()
        QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(self.controller.history().index(), index_before,
                         "Ctrl+Z в поле ввода не должен менять документ")
        editor.close()
        editor.deleteLater()
        self.app.processEvents()

    def test_shortcut_does_not_hijack_spinbox(self):
        self.add_entry(33)
        index_before = self.controller.history().index()
        spin = QSpinBox(self.window)
        spin.setValue(5)
        spin.show()
        spin.setFocus()
        self.app.processEvents()
        QTest.keyClick(spin, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(self.controller.history().index(), index_before)
        spin.close()
        spin.deleteLater()
        self.app.processEvents()

    def test_shortcuts_are_registered(self):
        self.assertEqual(self.window.shortcut_undo.key(), QKeySequence("Ctrl+Z"))
        self.assertEqual(self.window.shortcut_redo.key(),
                         QKeySequence("Ctrl+Shift+Z"))

    def test_current_history_item_is_selected_and_scrolled_into_view(self):
        listing = self.panel.list_widget
        listing.setFixedHeight(100)
        for value in range(1, 26):
            self.add_entry(value)
        self.app.processEvents()

        current = self.controller.history().index()
        self.assertEqual(listing.currentRow(), current)
        rect = listing.visualItemRect(listing.item(current))
        self.assertTrue(rect.isValid())
        self.assertTrue(listing.viewport().rect().contains(rect))

    def test_history_text_uses_the_active_theme_palette(self):
        listing = self.panel.list_widget
        palette = listing.palette()
        palette.setColor(QPalette.ColorGroup.Active, QPalette.ColorRole.Text,
                         QColor("#f0f0f0"))
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text,
                         QColor("#888888"))
        listing.setPalette(palette)

        self.add_entry(10)
        self.add_entry(20)
        self.controller.undo()
        self.app.processEvents()

        applied = listing.item(1)
        undone = listing.item(2)
        self.assertEqual(listing.palette().color(
            QPalette.ColorGroup.Active, QPalette.ColorRole.Text).name(), "#f0f0f0")
        # Applied entries have no hard-coded foreground override.
        self.assertEqual(applied.foreground().style(), Qt.BrushStyle.NoBrush)
        self.assertEqual(undone.foreground().color().name(), "#888888")


if __name__ == "__main__":
    unittest.main()
