"""End-to-end coverage of the shared appearance, actions and brush history UI."""
import io
import os
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

import test_photo_export_ui as fixtures

if fixtures.DEPENDENCY_ERROR is None:
    import numpy as np
    from PySide6.QtCore import QEventLoop, QPoint, QPointF, QRectF, QSettings, QTimer, Qt
    from PySide6.QtGui import QColor, QImage, QPalette, QPixmap
    from PySide6.QtTest import QSignalSpy, QTest
    from PySide6.QtWidgets import QApplication, QDialog, QStyle, QStyleOptionSlider, QToolButton
    import photo_export
    from print_layout_ui import AdvertisingDialog
    from ui_appearance import SHORTCUT_GROUPS, THEMES, ShortcutsDialog


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class InterfaceAppearanceTests(unittest.TestCase):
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
        self.app.processEvents()

    def tearDown(self):
        self.fixture.window = self.window
        self.fixture.tearDown()

    def wait_until(self, predicate, timeout=10000):
        if predicate():
            return
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if predicate() else None)
        timer.start(5)
        QTimer.singleShot(timeout, loop.quit)
        loop.exec()
        timer.stop()
        self.assertTrue(predicate(), "timed out waiting for brush work")

    def prepare_background(self):
        w = self.window
        self.fixture.lock_synthetic_photo(large=True)
        w.background_source_pixmap = QPixmap.fromImage(w.photo_document.get_layer("working-image").image)
        mask = np.zeros((400, 400), np.uint8)
        mask[:, 200:] = 255
        mask = np.maximum(mask, w.background_protected_mask)
        w._set_background_mask_edit(mask)
        w.background_replacement_color = QColor("blue")
        w._refresh_background_border_preview()
        self.app.processEvents()
        return mask

    def gesture(self, x=180, y=200, mode="paint"):
        self.window.queue_background_brush(None, QPointF(x, y), mode, 40, 50)
        self.window.finish_background_brush()
        self.wait_until(lambda: not self.window._brush_work_pending())

    def reopened(self):
        old = self.window
        settings_path = old.settings.fileName()
        old.close()
        settings = QSettings(settings_path, QSettings.Format.IniFormat)
        with patch.object(fixtures.studio, "QSettings", return_value=settings), redirect_stdout(io.StringIO()):
            self.window = fixtures.studio.PhotoStudio()
        self.fixture.window = self.window
        old.deleteLater()
        self.window.show()
        self.app.processEvents()
        return self.window

    def test_toolbar_menu_actions_icons_and_mode_state_are_synchronized(self):
        w = self.window
        self.assertEqual([a.text() for a in w.menuBar().actions()], ["Файл", "Режим", "Вид", "Справка"])
        menus = [w.file_menu, w.mode_menu, w.view_menu, w.help_menu]
        self.assertEqual([a.text() for a in menus[0].actions() if not a.isSeparator()], [
            "Открыть фотографию", "Открыть папку с фотографиями",
            "Открыть проект…", "Сохранить проект…",
            "Экспорт композиции…",
            "Сохранить печатный лист…", "Печать листа…", "Выход",
        ])
        self.assertEqual([a.text() for a in menus[2].actions() if not a.isSeparator()][:2],
                         ["Светлая тема", "Тёмная тема"])
        self.assertEqual(menus[3].actions()[0].text(), "Горячие клавиши")
        self.assertEqual(w.open_photo_action.shortcut().toString(), "Ctrl+O")
        self.assertEqual(w.export_action.shortcut().toString(), "Ctrl+Shift+S")
        self.assertEqual(w.save_project_action.shortcut().toString(), "Ctrl+S")
        self.assertEqual(w.open_project_action.shortcut().toString(), "Ctrl+Shift+O")
        self.assertEqual(w.shortcuts_action.shortcut().toString(), "F1")
        self.assertTrue(w.mode_combo.isHidden())
        for action, _ in w._icon_actions:
            self.assertFalse(action.icon().isNull(), action.text())
            self.assertTrue(action.toolTip(), action.text())
        for mode, expected in (("markup", "Разметка"), ("processing", "Обработка"),
                               ("print", "Раскладка на печатном листе"),
                               ("formats", "Форматы фотографий")):
            button = w.main_toolbar.widgetForAction(w.mode_actions[mode])
            self.assertIsInstance(button, QToolButton)
            self.assertTrue(button.text())
            self.assertTrue(button.toolTip())
            button.click()
            self.assertEqual(w.mode_combo.currentText(), expected)
            self.assertEqual([name for name, a in w.mode_actions.items() if a.isChecked()], [mode])
        w.mode_combo.setCurrentText("Разметка")
        self.assertTrue(w.mode_actions["markup"].isChecked())
        w.change_mode("processing")
        self.assertTrue(w.mode_actions["processing"].isChecked())

    def test_file_menu_uses_existing_folder_save_and_print_handlers(self):
        w = self.window
        file_menu = w.file_menu
        by_text = {action.text(): action for action in file_menu.actions()}
        with patch.object(fixtures.studio.QFileDialog, "getExistingDirectory", return_value="") as folder:
            by_text["Открыть папку с фотографиями"].trigger()
            folder.assert_called_once()
        with patch.object(fixtures.studio.QMessageBox, "warning") as warning:
            by_text["Сохранить печатный лист…"].trigger()
            by_text["Печать листа…"].trigger()
            self.assertEqual(warning.call_count, 2)

        self.fixture.lock_synthetic_photo()
        w.mode_actions["print"].trigger()
        output = self.fixture.folder / "sheet-from-menu.png"
        with patch.object(fixtures.studio.QFileDialog, "getSaveFileName",
                          return_value=(str(output), fixtures.studio.EXPORT_PNG_FILTER)) as save, \
             patch.object(fixtures.studio.QMessageBox, "warning") as warning, \
             patch.object(fixtures.studio.QMessageBox, "critical") as critical:
            by_text["Сохранить печатный лист…"].trigger()
            save.assert_called_once()
            warning.assert_not_called()
            critical.assert_not_called()
        saved = QImage(str(output))
        self.assertFalse(saved.isNull())
        self.assertEqual((saved.width(), saved.height()),
                         (w.print_panel.current_layout.sheet_size.width_px,
                          w.print_panel.current_layout.sheet_size.height_px))
        with patch.object(fixtures.studio, "create_printer") as printer, \
             patch.object(fixtures.studio, "QPrintDialog") as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
            by_text["Печать листа…"].trigger()
            printer.assert_called_once()
            dialog.return_value.exec.assert_called_once()

    def test_view_menu_keeps_dock_visibility_actions_and_theme_icons(self):
        w = self.window
        action = w.files_dock.toggleViewAction()
        self.assertIn(action, w.view_menu.actions())
        self.assertFalse(action.icon().isNull())
        self.assertTrue(action.isChecked())
        action.trigger()
        self.assertTrue(w.files_dock.isHidden())
        self.assertFalse(action.isChecked())
        action.trigger()
        self.assertFalse(w.files_dock.isHidden())
        self.assertTrue(action.isChecked())
        self.assertIn("QMenu::item:checked", self.app.styleSheet())

    def test_text_and_selection_colors_are_contrasting(self):
        def luminance(color):
            channels = [getattr(QColor(color), name)() / 255 for name in ("red", "green", "blue")]
            linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in channels]
            return sum(a * b for a, b in zip(linear, (.2126, .7152, .0722)))

        def contrast(first, second):
            a, b = sorted((luminance(first), luminance(second)))
            return (b + .05) / (a + .05)

        for name, colors in THEMES.items():
            for background in ("window", "surface", "panel", "hover", "selected"):
                with self.subTest(theme=name, background=background):
                    self.assertGreaterEqual(contrast(colors["text"], colors[background]), 4.5)
            self.assertGreaterEqual(contrast(colors["accent_text"], colors["accent"]), 4.5)

    def test_reselecting_current_mode_does_not_reinitialize_print_or_processing(self):
        w = self.window
        self.fixture.lock_synthetic_photo()
        w.mode_actions["processing"].trigger()
        with patch.object(w, "change_mode", wraps=w.change_mode) as change:
            w.mode_actions["processing"].trigger()
            change.assert_not_called()
        w.mode_actions["print"].trigger()
        layout = w.print_panel.current_layout
        self.assertIsNotNone(layout)
        with patch.object(w, "_enter_print_layout", wraps=w._enter_print_layout) as enter:
            w.mode_actions["print"].trigger()
            enter.assert_not_called()
        self.assertIs(w.print_panel.current_layout, layout)
        w.mode_actions["processing"].trigger()
        w.processing_dock.hide()
        self.assertTrue(w.processing_dock.isHidden())
        with patch.object(w, "change_mode", wraps=w.change_mode) as change:
            w.mode_actions["processing"].trigger()
            change.assert_not_called()
        self.assertFalse(w.processing_dock.isHidden())

    def test_locked_composition_returns_to_markup_and_keeps_button_sync_on_cancel(self):
        w = self.window
        self.fixture.lock_synthetic_photo()
        # Без правок поверх кадрированной копии переход в разметку открывает её сразу.
        w.mode_actions["markup"].trigger()
        self.assertFalse(w.photo_view.composition_locked)
        self.assertTrue(w.photo_view.markup_enabled)
        self.assertEqual(w.mode_combo.currentText(), "Разметка")
        self.assertTrue(w.mode_actions["markup"].isChecked())

        # При несохранённых правках поверх зафиксированной копии и отмене диалога
        # активная кнопка и список режимов остаются на «Обработке».
        w.lock_composition()
        w.processing_controller.begin_gesture("Сдвиг")
        w.processing_controller.set_geometry(dx=4, dy=0)
        w.processing_controller.end_gesture()
        w.mode_actions["processing"].trigger()
        with patch.object(w, "_confirm_discard_processing", return_value=False):
            w.mode_actions["markup"].trigger()
            self.assertTrue(w.photo_view.composition_locked)
            self.assertEqual(w.mode_combo.currentText(), "Обработка")
            self.assertTrue(w.mode_actions["processing"].isChecked())
            self.assertFalse(w.mode_actions["markup"].isChecked())
            w.mode_combo.setCurrentText("Разметка")
            self.assertEqual(w.mode_combo.currentText(), "Обработка")
            self.assertTrue(w.mode_actions["processing"].isChecked())

    def test_keyboard_open_and_help_actions_match_the_help_contents(self):
        w = self.window
        w.activateWindow()
        w.photo_view.setFocus()
        self.app.processEvents()
        with patch.object(fixtures.studio.QFileDialog, "getOpenFileName", return_value=("", "")) as file_dialog:
            QTest.keyClick(w.photo_view, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(file_dialog.call_count, 1)
        QTest.keyClick(w.photo_view, Qt.Key.Key_F1)
        self.app.processEvents()
        dialog = w._shortcuts_dialog
        self.assertIsInstance(dialog, ShortcutsDialog)
        self.assertTrue(dialog.isVisible())
        text = dialog.content.toPlainText()
        for title, entries in SHORTCUT_GROUPS:
            self.assertIn(title, text)
            for key, _ in entries:
                self.assertIn(key, text)
        for important in ("Ctrl+Shift+S", "Ctrl+Z", "Ctrl+Shift+Z", "Space", "Alt+Shift", "Delete", "Backspace", "F2"):
            self.assertIn(important, text)
        self.assertIn("отдельной горячей клавиши нет", text)
        dialog.close()
        w.shortcuts_action.trigger()
        self.assertIs(w._shortcuts_dialog, dialog)
        self.assertTrue(dialog.isVisible())
        dialog.close()
        w.activateWindow()
        w.format_search.setFocus()
        self.app.processEvents()
        QTest.keyClick(w.format_search, Qt.Key.Key_F1)
        self.assertTrue(dialog.isVisible())
        dialog.close()
        self.fixture.lock_synthetic_photo()
        w.activateWindow()
        w.photo_view.setFocus()
        self.app.processEvents()
        with patch.object(fixtures.studio.ExportOptionsDialog, "exec",
                          return_value=QDialog.DialogCode.Rejected) as options:
            QTest.keyClick(w.photo_view, Qt.Key.Key_S,
                           Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            options.assert_called_once()

    def test_documented_file_shortcuts_respect_the_focused_area(self):
        w = self.window
        w.activateWindow()
        rename = QSignalSpy(w.shortcut_rename.activated)
        with patch.object(w, "copy_selected_photos") as copy, \
             patch.object(w, "cut_selected_photos") as cut, \
             patch.object(w, "paste_photos") as paste, \
             patch.object(w, "delete_selected_photos") as delete:
            for target in (w.files_list, w.folder_tree):
                target.setFocus()
                self.app.processEvents()
                for key in (Qt.Key.Key_C, Qt.Key.Key_X, Qt.Key.Key_V):
                    QTest.keyClick(target, key, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClick(target, Qt.Key.Key_Delete)
            self.assertEqual((copy.call_count, cut.call_count, paste.call_count, delete.call_count), (2, 2, 2, 2))
            w.files_list.setFocus()
            self.app.processEvents()
            QTest.keyClick(w.files_list, Qt.Key.Key_F2)
            self.assertEqual(rename.count(), 1)
            w.photo_view.setFocus()
            self.app.processEvents()
            QTest.keyClick(w.photo_view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(w.photo_view, Qt.Key.Key_Delete)
            QTest.keyClick(w.photo_view, Qt.Key.Key_F2)
            self.assertEqual((copy.call_count, delete.call_count, rename.count()), (2, 2, 1))

    def test_themes_are_centralized_live_and_persist_across_restart(self):
        w = self.window
        self.assertEqual(w._theme, "light")
        self.assertTrue(w.light_theme_action.isChecked())
        self.assertEqual(self.app.palette().color(QPalette.ColorRole.Window).name(), THEMES["light"]["window"])
        light_icon = w.theme_toggle_action.icon().pixmap(24, 24).toImage()
        w.mode_combo.setCurrentText("Разметка")
        w.dark_theme_action.trigger()
        self.assertEqual(w._theme, "dark")
        self.assertTrue(w.dark_theme_action.isChecked())
        self.assertEqual(self.app.palette().color(QPalette.ColorRole.Base).name(), THEMES["dark"]["surface"])
        self.assertIn(THEMES["dark"]["panel"], self.app.styleSheet())
        self.assertIn("светлая", w.theme_toggle_action.toolTip())
        self.assertNotEqual(light_icon, w.theme_toggle_action.icon().pixmap(24, 24).toImage())
        self.assertEqual(w.settings.value("appearance/theme"), "dark")
        self.assertEqual(w.mode_combo.currentText(), "Разметка")
        self.assertTrue(w.mode_actions["markup"].isChecked())
        w = self.reopened()
        self.assertEqual(w._theme, "dark")
        self.assertEqual(self.app.palette().color(QPalette.ColorRole.Window).name(), THEMES["dark"]["window"])
        self.assertTrue(w.dark_theme_action.isChecked())
        self.assertTrue(w.mode_actions["markup"].isChecked())
        w.main_toolbar.widgetForAction(w.theme_toggle_action).click()
        self.assertEqual(w._theme, "light")
        self.assertTrue(w.light_theme_action.isChecked())
        self.assertEqual(w.settings.value("appearance/theme"), "light")
        w = self.reopened()
        self.assertEqual(w._theme, "light")
        self.assertTrue(w.light_theme_action.isChecked())

    def test_bad_stored_theme_falls_back_to_light_and_dialogs_restyle(self):
        w = self.window
        w.settings.setValue("appearance/theme", "unknown")
        w = self.reopened()
        self.assertEqual(w._theme, "light")
        w.show_shortcuts()
        dialog = w._shortcuts_dialog
        self.assertEqual(dialog.palette().color(QPalette.ColorRole.Window).name(), THEMES["light"]["window"])
        self.assertEqual(dialog.content.palette().color(QPalette.ColorRole.Base).name(), THEMES["light"]["surface"])
        w.set_theme("dark")
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.palette().color(QPalette.ColorRole.Window).name(), THEMES["dark"]["window"])
        self.assertEqual(dialog.content.palette().color(QPalette.ColorRole.Base).name(), THEMES["dark"]["surface"])
        self.assertEqual(dialog.content.palette().color(QPalette.ColorRole.Text).name(), THEMES["dark"]["text"])
        dialog.close()

    def test_open_qt_dialog_and_workspace_follow_live_theme_without_resetting_fields(self):
        w = self.window
        dialog = fixtures.studio.ExportOptionsDialog(self.fixture.target_format, parent=w)
        dialog.show()
        dialog.ppi_spin.setValue(450)
        dialog.recalculate_check.setChecked(True)
        for theme in ("dark", "light"):
            w.set_theme(theme)
            self.app.processEvents()
            self.assertEqual(dialog.palette().color(QPalette.ColorRole.Window).name(), THEMES[theme]["window"])
            self.assertEqual(dialog.ppi_spin.palette().color(QPalette.ColorRole.Base).name(), THEMES[theme]["surface"])
            self.assertEqual(w.photo_view.palette().color(QPalette.ColorRole.Dark).name(), THEMES[theme]["canvas"])
            self.assertEqual(w.print_preview.palette().color(QPalette.ColorRole.Dark).name(), THEMES[theme]["canvas"])
            self.assertEqual(dialog.ppi_spin.value(), 450)
            self.assertTrue(dialog.recalculate_check.isChecked())
        dialog.close()

    def test_real_text_lists_and_dropdowns_follow_live_theme_changes(self):
        w = self.window
        w.format_search.setText("Тестовый")
        w.format_recent_list.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(w.format_recent_list.count(), 1)
        selected_format = w.get_format_identity(w.format_combo.currentData())
        self.assertEqual(selected_format, "custom:export-test-format")

        settings = fixtures.studio.FormatSettingsDialog(w.formats, parent=w)
        advertising = AdvertisingDialog(w.print_panel._ad, parent=w)
        try:
            settings.show()
            settings.search_edit.setText("Тестовый")
            advertising.show()
            advertising.text_edit.setPlainText("Проверка рекламы")
            advertising.text_edit.selectAll()
            self.app.processEvents()
            self.assertIsNotNone(settings.format_list.currentItem())
            catalog_row = settings.format_list.currentRow()
            name = settings.name_edit.text()
            self.assertEqual(name, self.fixture.target_format["name"])

            for theme in ("dark", "light", "dark"):
                w.set_theme(theme)
                self.app.processEvents()
                for widget in (w.format_search, w.format_combo, w.format_recent_list,
                               w.folder_tree, w.files_list, settings.search_edit,
                               settings.name_edit, settings.country_combo, settings.format_list,
                               advertising.text_edit):
                    with self.subTest(theme=theme, widget=type(widget).__name__):
                        palette = widget.palette()
                        self.assertEqual(palette.color(QPalette.ColorRole.Base).name(), THEMES[theme]["surface"])
                        self.assertEqual(palette.color(QPalette.ColorRole.Text).name(), THEMES[theme]["text"])
                        area = widget.viewport() if hasattr(widget, "viewport") else widget
                        image = area.grab().toImage()
                        scale = image.devicePixelRatio()
                        # Sample the lower-right interior, away from text and arrows.
                        x, y = area.width() - 40, area.height() - 8
                        self.assertGreaterEqual(x, 0)
                        self.assertGreaterEqual(y, 0)
                        self.assertEqual(image.pixelColor(int((x + .5) * scale),
                                                          int((y + .5) * scale)).name(), THEMES[theme]["surface"])
                self.assertEqual(w.format_search.text(), "Тестовый")
                self.assertEqual(w.get_format_identity(w.format_combo.currentData()), selected_format)
                self.assertEqual(w.format_recent_list.currentRow(), 0)
                self.assertEqual(settings.search_edit.text(), "Тестовый")
                self.assertEqual(settings.name_edit.text(), name)
                self.assertEqual(settings.format_list.currentRow(), catalog_row)
                self.assertEqual(advertising.text_edit.toPlainText(), "Проверка рекламы")
                self.assertEqual(advertising.text_edit.textCursor().selectedText(), "Проверка рекламы")

                # The real format dropdown contains a disabled section heading.
                w.format_combo.showPopup()
                self.app.processEvents()
                view = w.format_combo.view()
                self.assertTrue(view.isVisible())
                self.assertFalse(view.model().flags(view.model().index(0, 0)) & Qt.ItemFlag.ItemIsEnabled)
                self.assertTrue(view.selectionModel().isSelected(view.currentIndex()))
                w.format_combo.hidePopup()

                settings.search_edit.setEnabled(False)
                self.app.processEvents()
                self.assertEqual(settings.search_edit.palette().color(QPalette.ColorGroup.Disabled,
                                                                      QPalette.ColorRole.Text).name(),
                                 THEMES[theme]["muted"])
                self.assertEqual(settings.search_edit.palette().color(QPalette.ColorGroup.Disabled,
                                                                      QPalette.ColorRole.Base).name(),
                                 THEMES[theme]["window"])
                settings.search_edit.setEnabled(True)
        finally:
            w.format_combo.hidePopup()
            advertising.close()
            settings.close()

    def test_print_numeric_fields_follow_the_theme_without_changing_values(self):
        w = self.window
        self.fixture.lock_synthetic_photo()
        w.mode_actions["print"].trigger()
        panel = w.print_panel
        fields = {name: getattr(panel, f"{name}_spin") for name in (
            "top", "bottom", "left", "right", "gap_x", "gap_y", "columns", "rows", "count",
        )}
        values = {name: field.value() for name, field in fields.items()}
        self.assertTrue(panel.top_spin.isEnabled())
        self.assertFalse(panel.columns_spin.isEnabled())  # automatic layout

        for theme in ("dark", "light", "dark"):
            w.set_theme(theme)
            self.app.processEvents()
            for name, field in fields.items():
                with self.subTest(theme=theme, field=name):
                    image = field.grab().toImage()
                    scale = image.devicePixelRatio()
                    background = image.pixelColor(int((field.width() // 2 + .5) * scale),
                                                  int((field.height() // 2 + .5) * scale))
                    role = "surface" if field.isEnabled() else "window"
                    self.assertEqual(background.name(), THEMES[theme][role])
                    group = (QPalette.ColorGroup.Active if field.isEnabled()
                             else QPalette.ColorGroup.Disabled)
                    text = field.lineEdit().palette().color(group, QPalette.ColorRole.Text)
                    self.assertEqual(text.name(), THEMES[theme]["text" if field.isEnabled() else "muted"])
                    self.assertEqual(field.value(), values[name])

    def test_modes_and_themes_preserve_unlocked_photo_crop_and_marks(self):
        w = self.window
        source = QImage(80, 100, QImage.Format.Format_RGB32)
        source.fill(QColor("#c64439"))
        path = self.fixture.folder / "markup.png"
        self.assertTrue(source.save(str(path)))
        w.load_photo(str(path))
        view = w.photo_view
        view.crop_rect = QRectF(5, 7, 40, 50)
        view.left_eye = QPointF(16, 20)
        view.right_eye = QPointF(38, 20)
        view.head_top = QPointF(28, 11)
        view.chin = QPointF(28, 48)
        original = view.pixmap.toImage().copy()
        original_document = w.photo_document
        crop = QRectF(view.crop_rect)
        markers = tuple(QPointF(p) for p in (view.left_eye, view.right_eye, view.head_top, view.chin))
        for mode, theme in (("formats", "dark"), ("processing", "light"), ("markup", "dark")):
            w.mode_actions[mode].trigger()
            w.set_theme(theme)
        self.assertIs(w.photo_document, original_document)
        self.assertEqual(view.pixmap.toImage(), original)
        self.assertEqual(view.crop_rect, crop)
        self.assertEqual((view.left_eye, view.right_eye, view.head_top, view.chin), markers)
        self.assertTrue(view.markup_enabled)

    def test_theme_and_mode_changes_preserve_document_mask_history_and_export(self):
        w = self.window
        initial = self.prepare_background()
        self.gesture()
        before_mask = w.background_mask_edit.copy()
        self.assertFalse(np.array_equal(before_mask, initial))
        undo_entry = w._brush_undo_stack[0]
        document = w.photo_document
        source_bytes = self.fixture.source_path.read_bytes()
        current = w.current_pixmap.toImage().copy()
        before_export = photo_export.prepare_export_image(document, 400, 400, "px", 300, image_format="png")
        before_crop = QRectF(w.photo_view.crop_rect)
        before_saved_markup = w.markup_state_before_lock
        w.background_brush_size_slider.setValue(47)
        w.background_brush_softness_slider.setValue(67)
        w.background_paint_button.click()
        view = w.photo_view
        view._auto_fit = False
        view.zoom = 1.3
        view.pan_offset = QPointF(23, -17)
        view._update_image_geometry()
        before_view = QRectF(view.image_rect)
        w.dark_theme_action.trigger()
        w.mode_actions["formats"].trigger()
        w.mode_actions["processing"].trigger()
        w.theme_toggle_action.trigger()
        w.mode_actions["print"].trigger()
        w.mode_actions["processing"].trigger()
        self.app.processEvents()
        self.assertTrue(view.background_brush_enabled)
        self.assertEqual(view.background_brush_type, "paint")
        self.assertEqual((view.background_brush_size, view.background_brush_softness), (47, 67))
        for actual, previous in ((view.image_rect.x(), before_view.x()),
                                 (view.image_rect.y(), before_view.y()),
                                 (view.image_rect.width(), before_view.width()),
                                 (view.image_rect.height(), before_view.height())):
            self.assertAlmostEqual(actual, previous, places=6)
        self.assertIs(w.photo_document, document)
        self.assertIs(w.markup_state_before_lock, before_saved_markup)
        self.assertEqual(w.photo_view.crop_rect, before_crop)
        self.assertEqual(w.current_pixmap.toImage(), current)
        np.testing.assert_array_equal(w.background_mask_edit, before_mask)
        self.assertEqual(len(w._brush_undo_stack), 1)
        self.assertIs(w._brush_undo_stack[0], undo_entry)
        self.assertEqual(w._brush_redo_stack, [])
        self.assertEqual(self.fixture.source_path.read_bytes(), source_bytes)
        self.assertEqual(photo_export.prepare_export_image(document, 400, 400, "px", 300, image_format="png"), before_export)
        self.assertTrue(w.background_undo_button.isEnabled())

    def test_history_buttons_and_keyboard_share_one_document_history(self):
        """Кнопки ↶/↷ и Ctrl+Z работают с единой историей документа.

        Отдельного стека мазков больше нет: undo/redo идут через общую
        историю, поэтому после отмены мазка доступен повтор, а клавиши
        управляют тем же состоянием, что и кнопки.
        """
        w = self.window
        initial = self.prepare_background()
        undo, redo = w.background_undo_button, w.background_redo_button
        self.assertFalse(undo.isEnabled())
        self.assertFalse(redo.isEnabled())
        real = fixtures.studio.brush_footprint

        def slow(*args, **kwargs):
            time.sleep(0.10)
            return real(*args, **kwargs)

        with patch.object(fixtures.studio, "brush_footprint", side_effect=slow):
            w.queue_background_brush(None, QPointF(180, 200), "paint", 40, 50)
            w.finish_background_brush()
            self.wait_until(lambda: not w._brush_work_pending())
        painted = w.background_mask_edit.copy()
        self.assertFalse(np.array_equal(painted, initial))
        self.assertTrue(undo.isEnabled())
        self.assertFalse(redo.isEnabled())
        QTest.mouseClick(undo, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        np.testing.assert_array_equal(w.background_mask_edit, initial)
        self.assertFalse(undo.isEnabled())
        self.assertTrue(redo.isEnabled())
        # Ctrl+Shift+Z на холсте повторяет отменённый мазок.
        w.photo_view.setFocus()
        self.app.processEvents()
        QTest.keyClick(w.photo_view, Qt.Key.Key_Z,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.app.processEvents()
        np.testing.assert_array_equal(w.background_mask_edit, painted)
        self.assertTrue(undo.isEnabled())
        self.assertFalse(redo.isEnabled())
        QTest.keyClick(w.photo_view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertTrue(redo.isEnabled())

    def test_noop_brush_keeps_redo_and_new_photo_invalidates_history(self):
        """Пустой мазок не создаёт пункт и не стирает доступный повтор."""
        w = self.window
        self.prepare_background()
        self.gesture()
        history = w.processing_controller.history()
        w.background_undo_button.click()
        self.app.processEvents()
        self.assertTrue(w.background_redo_button.isEnabled())
        entries = len(history.entries())
        self.gesture(60, 200, "erase")  # already empty, so no new history entry
        self.assertEqual(len(history.entries()), entries,
                         "заведомо пустой мазок не должен добавлять пункт")
        self.assertTrue(w.background_redo_button.isEnabled(),
                        "доступный повтор не должен теряться")
        # Новый документ полностью сбрасывает историю.
        other = QImage(80, 100, QImage.Format.Format_RGB32)
        other.fill(QColor("green"))
        path = self.fixture.folder / "another.png"
        self.assertTrue(other.save(str(path)))
        w.load_photo(str(path))
        self.assertEqual(history.entries(), [])
        self.assertFalse(w.background_undo_button.isEnabled())
        self.assertFalse(w.background_redo_button.isEnabled())

    def test_processing_controls_remain_scrollable_in_a_small_window(self):
        w = self.window
        w.resize(1000, 700)
        w.mode_actions["processing"].trigger()
        self.app.processEvents()
        scroll = w.processing_scroll
        self.assertIs(scroll.widget(), w.processing_panel)
        self.assertIs(w.format_scroll.widget(), w.format_panel)
        scroll.ensureWidgetVisible(w.background_brush_softness_slider)
        self.app.processEvents()
        center = w.background_brush_softness_slider.mapTo(
            scroll.viewport(), w.background_brush_softness_slider.rect().center())
        self.assertTrue(scroll.viewport().rect().contains(center))

    def test_themed_sliders_and_both_brush_toggles_remain_interactive(self):
        w = self.window
        self.prepare_background()
        w.resize(1250, 900)
        for theme in ("light", "dark"):
            w.set_theme(theme)
            for slider, view_attribute in ((w.background_brush_size_slider, "background_brush_size"),
                                           (w.background_brush_softness_slider, "background_brush_softness")):
                slider.setValue(slider.minimum() + (slider.maximum() - slider.minimum()) // 4)
                w.processing_scroll.ensureWidgetVisible(slider)
                self.app.processEvents()
                option = QStyleOptionSlider()
                slider.initStyleOption(option)
                handle = slider.style().subControlRect(
                    QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, slider)
                start = handle.center()
                previous = slider.value()
                preview = w.background_brush_preview.pixmap().toImage().copy()
                QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
                QTest.mouseMove(slider, start + QPoint(45, 0))
                QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                                   start + QPoint(45, 0))
                self.assertGreater(slider.value(), previous)
                self.assertEqual(getattr(w.photo_view, view_attribute), slider.value())
                self.assertNotEqual(w.background_brush_preview.pixmap().toImage(), preview)
            w.background_paint_button.click()
            self.assertEqual(w.photo_view.background_brush_type, "paint")
            self.assertTrue(w.photo_view.background_brush_enabled)
            w.background_erase_button.click()
            self.assertEqual(w.photo_view.background_brush_type, "erase")
            self.assertTrue(w.photo_view.background_brush_enabled)
            self.assertFalse(w.background_paint_button.isChecked())
            self.assertTrue(w.background_erase_button.isChecked())

    def test_theme_switch_during_pending_brush_preserves_gesture_and_state(self):
        w = self.window
        initial = self.prepare_background()
        real = fixtures.studio.brush_footprint

        def slow(*args, **kwargs):
            time.sleep(0.12)
            return real(*args, **kwargs)

        with patch.object(fixtures.studio, "brush_footprint", side_effect=slow):
            w.queue_background_brush(None, QPointF(180, 200), "paint", 40, 50)
            w.finish_background_brush()
            self.assertTrue(w._brush_work_pending())
            w.theme_toggle_action.trigger()
            self.assertEqual(w._theme, "dark")
            self.assertFalse(w.background_undo_button.isEnabled())
            self.wait_until(lambda: not w._brush_work_pending())
        self.assertTrue(w.background_undo_button.isEnabled())
        self.assertEqual(len(w._brush_undo_stack), 1)
        self.assertFalse(np.array_equal(w.background_mask_edit, initial))
        w.background_undo_button.click()
        self.wait_until(lambda: not w._brush_work_pending())
        np.testing.assert_array_equal(w.background_mask_edit, initial)

    def test_reselecting_processing_cancels_a_deferred_print_request(self):
        w = self.window
        self.prepare_background()
        w.mode_actions["processing"].trigger()
        real = fixtures.studio.brush_footprint

        def slow(*args, **kwargs):
            time.sleep(0.12)
            return real(*args, **kwargs)

        with patch.object(fixtures.studio, "brush_footprint", side_effect=slow):
            w.queue_background_brush(None, QPointF(180, 200), "paint", 40, 50)
            w.mode_actions["print"].trigger()
            self.assertIn("print-layout", w._brush_deferred_actions)
            self.assertTrue(w.mode_actions["processing"].isChecked())
            w.mode_actions["processing"].trigger()
            self.assertNotIn("print-layout", w._brush_deferred_actions)
            self.wait_until(lambda: not w._brush_work_pending())
            self.app.processEvents()
        self.assertIs(w.view_stack.currentWidget(), w.photo_view)
        self.assertTrue(w.mode_actions["processing"].isChecked())

    def test_failed_brush_work_keeps_history_and_legacy_edit_clears_it(self):
        """Ошибка мазка сохраняет историю; замена маски (legacy) её сбрасывает."""
        w = self.window
        self.prepare_background()
        self.gesture()
        self.assertTrue(w.background_undo_button.isEnabled())
        history_before = len(w.processing_controller.history().entries())
        with patch.object(fixtures.studio, "brush_footprint", side_effect=RuntimeError("worker error")), \
             patch.object(fixtures.studio.QMessageBox, "warning") as warning:
            w.queue_background_brush(None, QPointF(160, 200), "paint", 40, 50)
            w.finish_background_brush()
            self.wait_until(lambda: not w._brush_work_pending())
            warning.assert_called_once()
        # История не обнулена: сбой одного мазка её не трогает.
        self.assertEqual(
            len(w.processing_controller.history().entries()), history_before)
        self.assertTrue(w.background_undo_button.isEnabled())
        self.assertFalse(w.background_redo_button.isEnabled())
        self.gesture(160, 200)
        self.assertTrue(w.background_undo_button.isEnabled())
        # Новая маска из внешнего алгоритма — не мазок: историю кисти она
        # действительно должна сбросить, иначе отмена вернула бы чужие тайлы.
        w.apply_background_brush(None, QPointF(150, 190), "paint", 40, 50)
        # Замена маски внешним алгоритмом начинается с чистой истории:
        # иначе отмена вернула бы тайлы другой маски.
        self.assertEqual(w._brush_undo_stack, [])
        self.assertFalse(w.background_redo_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
