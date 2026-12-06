"""Mouse editing, templates, advertising and the real Qt print action."""

import base64
import os
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import test_photo_export_ui as export_tests
import test_print_layout_ui as previous_tests

if export_tests.DEPENDENCY_ERROR is None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtPrintSupport import QPrinter
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QMessageBox
    import main as studio
    import print_physical
    from print_layout_ui import AdvertisingDialog, PrintConfirmationDialog, PrintLayoutPanel, PrintPhotoFormatDialog, PrintSheetPreview
    from print_template import decode_template, encode_template
    from test_print_physical import decoded_pdf_streams


@unittest.skipIf(export_tests.DEPENDENCY_ERROR is not None,
                 f"Для GUI-раскладки недоступны зависимости: {export_tests.DEPENDENCY_ERROR}")
class InteractivePrintUiTests(unittest.TestCase):
    select_format = export_tests.ExportUiTests.select_format
    read_image = export_tests.ExportUiTests.read_image
    assert_rgb_close = export_tests.ExportUiTests.assert_rgb_close
    lock_three_by_four = previous_tests.PrintLayoutUiTests.lock_three_by_four
    choose_photo_size = previous_tests.PrintLayoutUiTests.choose_photo_size
    save_sheet = previous_tests.PrintLayoutUiTests.save_sheet
    export_single = export_tests.ExportUiTests.export
    assert_succeeded = previous_tests.PrintLayoutUiTests.assert_succeeded

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        export_tests.ExportUiTests.setUp(self)
        self.lock_three_by_four()
        self.window.resize(1250, 900)
        self.window.show()
        self.window.change_mode("print")
        self.app.processEvents()
        self.panel = self.window.print_panel
        self.preview = self.window.print_preview

    def tearDown(self):
        export_tests.ExportUiTests.tearDown(self)

    def preview_point(self, x, y):
        origin_x, origin_y, scale, _, _ = self.preview._frame()
        return QPoint(round(origin_x + x * scale), round(origin_y + y * scale))

    def cell_center(self, row, column):
        rect = self.panel.current_layout.photo_rect(row, column)
        return self.preview_point(rect.x + rect.width / 2, rect.y + rect.height / 2)

    def test_mouse_drag_multiselect_delete_restore_and_automatic_reset(self):
        panel, preview = self.panel, self.preview
        original = panel.current_layout.photo_rect(0, 0)
        start = self.cell_center(0, 0)
        finish = self.preview_point(original.x + original.width / 2 - 90,
                                    original.y + original.height / 2 + 8)
        QTest.mousePress(preview, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(preview, finish, 10)
        QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, finish)
        self.app.processEvents()
        moved = panel.current_layout.photo_rect(0, 0)
        self.assertLess(moved.x, original.x - 80)
        self.assertGreater(moved.y, original.y)
        self.assertFalse(panel.auto_check.isChecked())
        self.assertEqual(preview.selected_slots, {(0, 0)})
        self.assertFalse(panel.current_layout.validation_errors)
        self.assertIs(preview.current_layout, panel.current_layout)

        panel.mark_style_combo.setCurrentIndex(panel.mark_style_combo.findData("crosses"))
        self.assertEqual(panel.current_layout.photo_rect(0, 0), moved)
        panel.gap_x_spin.setValue(2.5)
        self.assertEqual(panel.current_layout.photo_rect(0, 0), moved)
        self.assert_succeeded(self.save_sheet(self.folder / "moved.png"))
        sheet = self.read_image(self.folder / "moved.png")
        self.assertEqual(sheet.pixelColor(moved.x + 250, moved.y + 250), QColor("red"))
        self.assertEqual(sheet.pixelColor(original.right - 8, original.y + 200), QColor("white"))

        QTest.mouseClick(preview, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
                         self.cell_center(1, 0))
        self.assertEqual(preview.selected_slots, {(0, 0), (1, 0)})
        self.assertTrue(panel.print_blocks_button.isEnabled())
        QTest.keyClick(preview, Qt.Key.Key_Delete)
        self.assertEqual(panel.current_layout.count, 4)
        self.assertFalse(panel.current_layout.occupied(0, 0))
        self.assertFalse(panel.current_layout.occupied(1, 0))
        self.assertFalse(panel.print_blocks_button.isEnabled())
        cell = panel.current_layout.cell_rect(0, 0)
        point = self.preview_point(cell.x + cell.width / 2, cell.y + cell.height / 2)
        QTest.mouseDClick(preview, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        self.assertEqual(panel.current_layout.count, 5)
        self.assertEqual(panel.current_layout.photo_rect(0, 0), moved)
        panel.auto_button.click()
        self.assertTrue(panel.auto_check.isChecked())
        self.assertEqual(panel.current_layout.count, 6)
        self.assertTrue(panel.current_layout.regular_full_grid)
        self.assertEqual(panel.current_layout.origin_y, panel.current_layout.top_px)
        self.assertEqual(panel.current_layout.photo_rect(0, 0), panel.current_layout.cell_rect(0, 0))

    def test_delete_shortcut_still_works_in_file_grid_while_editing_sheet(self):
        # A window-level Delete shortcut must not steal Delete from the sheet,
        # but must continue to work when the file grid or folder tree has focus.
        self.window.activateWindow()
        for name in ("files_list", "folder_tree"):
            widget = getattr(self.window, name)
            with self.subTest(widget=name), patch.object(self.window, "delete_selected_photos") as delete:
                widget.setFocus(Qt.FocusReason.OtherFocusReason)
                self.app.processEvents()
                self.assertTrue(self.window.photo_grid_has_focus())
                QTest.keyClick(widget, Qt.Key.Key_Delete)
                delete.assert_called_once()

    def test_drag_is_clamped_to_margins_and_cannot_overlap_a_neighbour(self):
        panel = self.panel
        first = panel.current_layout.photo_rect(0, 0)
        self.assertFalse(panel.current_layout.can_place(0, 0, panel.current_layout.photo_rect(0, 1).x,
                                                        panel.current_layout.photo_rect(0, 1).y))
        panel._move_photo(0, 0, -500, -500)
        moved = panel.current_layout.photo_rect(0, 0)
        self.assertEqual((moved.x, moved.y), (panel.current_layout.left_px, panel.current_layout.top_px))
        second = panel.current_layout.photo_rect(0, 1)
        panel._move_photo(0, 0, second.x, second.y)
        self.assertEqual(panel.current_layout.photo_rect(0, 0), moved)
        self.assertIn("не должно перекрывать", panel.info_label.text())
        self.assertNotEqual(moved, first)

    def test_rows_columns_and_count_include_zero_and_nonuniform_empty_cells(self):
        panel = self.panel
        panel.auto_check.setChecked(False)
        panel.rows_spin.setValue(2)
        panel.columns_spin.setValue(2)
        self.assertEqual(panel.current_layout.count, 4)
        panel.count_spin.setValue(2)
        self.assertEqual(panel.current_layout.count, 2)
        self.assertTrue(panel.current_layout.occupied(0, 0))
        self.assertFalse(panel.current_layout.occupied(1, 1))
        panel._restore_slot(1, 1)
        self.assertEqual(panel.current_layout.count, 3)
        self.assertTrue(panel.current_layout.occupied(1, 1))
        self.assertFalse(panel.current_layout.occupied(1, 0))
        panel.count_spin.setValue(0)
        self.assertEqual(panel.current_layout.count, 0)
        self.assertFalse(panel.save_button.isEnabled())
        self.assertFalse(panel.print_button.isEnabled())
        panel.count_spin.setValue(3)
        self.assertEqual(panel.current_layout.count, 3)
        panel.auto_button.click()
        self.assertEqual(panel.current_layout.count, 6)

    def test_manual_position_survives_ppi_change_without_resampling_photo(self):
        panel = self.panel
        rect = panel.current_layout.photo_rect(0, 0)
        panel._move_photo(0, 0, rect.x - 80, rect.y + 5)
        moved = panel.current_layout.photo_rect(0, 0)
        pixels = bytes(self.window._print_image.constBits())
        with patch.object(studio, "prepare_export_image", side_effect=AssertionError("resampled")):
            self.assert_succeeded(self.choose_photo_size(600))
        self.assertEqual(bytes(self.window._print_image.constBits()), pixels)
        after = panel.current_layout.photo_rect(0, 0)
        self.assertEqual((after.x, after.y), (moved.x * 2, moved.y * 2))
        self.assertEqual((after.width, after.height), (moved.width, moved.height))
        self.assertFalse(panel.current_layout.validation_errors)

    def test_changing_photo_format_is_sheet_only_and_preserves_locked_export(self):
        document = self.window.photo_document
        original_metadata = document.metadata
        original_composite = self.window.composite_renderer.render(document)

        def choose_format(dialog):
            self.assertIsInstance(dialog, PrintPhotoFormatDialog)
            dialog.format_combo.setCurrentIndex(dialog.format_combo.count() - 1)
            dialog.custom_width.setValue(35)
            dialog.custom_height.setValue(45)
            dialog.ppi_spin.setValue(300)
            self.assertEqual((dialog.selected()[1].width_px, dialog.selected()[1].height_px), (414, 532))
            return QDialog.DialogCode.Accepted

        with patch.object(PrintPhotoFormatDialog, "exec", new=choose_format), \
             patch.object(studio.QMessageBox, "warning") as warning, \
             patch.object(studio.QMessageBox, "critical") as critical:
            self.panel.photo_format_button.click()
        warning.assert_not_called()
        critical.assert_not_called()
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px), (414, 532))
        self.assertIn("Пользовательский", self.panel.format_label.text())
        self.assertEqual(document.metadata, original_metadata)
        self.assertEqual(self.window.composite_renderer.render(document), original_composite)
        self.assertIsNone(self.window._export_size)
        result = self.export_single(self.folder / "locked-single.png")
        self.assert_succeeded(result)
        single = self.read_image(self.folder / "locked-single.png")
        self.assertEqual((single.width(), single.height()), (355, 473))
        self.window.change_mode("processing")
        self.window.change_mode("print")
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px), (414, 532))
        self.assertIn("Пользовательский", self.panel.format_label.text())
        self.assert_succeeded(self.choose_photo_size(600))
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px), (414, 532))
        self.assertEqual(document.metadata, original_metadata)

    def test_rotation_and_all_marker_styles_flow_through_saved_files(self):
        panel = self.panel
        panel.rotate_check.setChecked(True)
        self.assertEqual((panel.current_layout.photo_size.width_px, panel.current_layout.photo_size.height_px),
                         (473, 355))
        self.assertEqual(panel.current_layout.count, 8)
        for style in ("ordinary", "lines", "crosses"):
            panel.mark_style_combo.setCurrentIndex(panel.mark_style_combo.findData(style))
            layout = panel.current_layout
            path = self.folder / f"{style}.png"
            self.assert_succeeded(self.save_sheet(path))
            image = self.read_image(path)
            rect = layout.photo_rect(0, 0)
            # Former bottom-left becomes top-left after clockwise rotation;
            # former top-left blue corner becomes top-right, without resampling.
            self.assertEqual(image.pixelColor(rect.right - 20, rect.y + 20), QColor("blue"))
            if style == "lines":
                self.assertEqual(image.pixelColor(rect.x + 200, rect.y), QColor("#404040"))
            else:
                self.assertNotEqual(image.pixelColor(rect.x + 200, rect.y), QColor("#404040"))
            if style == "crosses":
                self.assertEqual(image.pixelColor(rect.x + 10, rect.y), QColor("#404040"))

    def test_advertising_defaults_logo_dialog_and_png_jpeg_outputs(self):
        panel = self.panel
        panel.ad_check.setChecked(True)
        self.assertFalse(panel.current_layout.validation_errors, panel.current_layout.validation_errors)
        logo_path = self.folder / "logo.png"
        logo = QImage(40, 40, QImage.Format.Format_RGB32)
        logo.fill(QColor("blue"))
        self.assertTrue(logo.save(str(logo_path), "PNG"))

        def edit_ad(dialog):
            self.assertIsInstance(dialog, AdvertisingDialog)
            dialog.text_edit.setPlainText("Фото на документы")
            with patch.object(studio.QFileDialog, "getOpenFileName", return_value=(str(logo_path), "")):
                dialog._choose_logo()
            self.assertTrue(dialog.logo_png)
            return QDialog.DialogCode.Accepted

        with patch.object(AdvertisingDialog, "exec", new=edit_ad):
            panel.ad_button.click()
        self.assertFalse(panel.current_layout.validation_errors)
        ad = panel.current_layout.advertisement
        self.assertEqual(ad.text, "Фото на документы")
        self.assertTrue(ad.logo_png.startswith(b"\x89PNG"))
        for extension in ("png", "jpg"):
            path = self.folder / f"advertising.{extension}"
            self.assert_succeeded(self.save_sheet(path))
            image = self.read_image(path)
            x = ad.rect.x + int(ad.rect.width * 0.175)
            y = ad.rect.y + ad.rect.height // 2
            self.assert_rgb_close(image, (x, y), (0, 0, 255), 12)
        panel._ad["x_mm"] = panel.current_layout.photo_rect(0, 0).x * 25.4 / 300
        panel._ad["y_mm"] = panel.current_layout.photo_rect(0, 0).y * 25.4 / 300
        panel._update_layout()
        self.assertTrue(panel.current_layout.validation_errors)
        self.assertFalse(panel.print_button.isEnabled())
        self.assertFalse(panel.save_button.isEnabled())

    def test_template_file_roundtrip_keeps_holes_positions_logo_and_settings(self):
        panel = self.panel
        rect = panel.current_layout.photo_rect(0, 0)
        panel._move_photo(0, 0, rect.x - 90, rect.y)
        panel.preview.set_selection({(1, 1)})
        panel._remove_selected()
        panel.mark_style_combo.setCurrentIndex(panel.mark_style_combo.findData("crosses"))
        panel.paper_combo.setCurrentIndex(panel.paper_combo.findData("matte"))
        panel.ad_check.setChecked(True)
        self.assertFalse(panel.current_layout.validation_errors)
        logo_path = self.folder / "portable-logo.png"
        logo = QImage(20, 20, QImage.Format.Format_RGB32)
        logo.fill(QColor("blue"))
        self.assertTrue(logo.save(str(logo_path), "PNG"))
        panel._ad["logo_png"] = logo_path.read_bytes()
        panel._ad["text"] = "Мастерская"
        panel._update_layout()
        original_data = panel.template_data()
        original_layout = panel.current_layout
        template_path = self.folder / "шаблон.json"
        with patch.object(studio.QFileDialog, "getSaveFileName", return_value=(str(template_path), "")), \
             patch.object(studio.QMessageBox, "critical") as critical:
            panel.save_template_button.click()
        critical.assert_not_called()
        self.assertTrue(template_path.exists())
        self.assertEqual(decode_template(template_path.read_bytes()), decode_template(encode_template(original_data)))
        # The template embeds the image rather than depending on its old path.
        logo_path.unlink()
        panel.distribute_automatically()
        panel.ad_check.setChecked(False)
        panel.mark_style_combo.setCurrentIndex(panel.mark_style_combo.findData("ordinary"))
        with patch.object(studio.QFileDialog, "getOpenFileName", return_value=(str(template_path), "")), \
             patch.object(studio.QMessageBox, "warning") as warning:
            panel.load_template_button.click()
        warning.assert_not_called()
        self.assertEqual(panel.current_layout, original_layout)
        self.assertEqual(panel.template_data(), original_data)
        self.assert_succeeded(self.save_sheet(self.folder / "from-template.png"))
        self.assertEqual(panel.paper_combo.currentData(), "matte")

    def test_template_can_be_loaded_before_photo_and_recovers_manual_grid(self):
        panel = self.panel
        panel.auto_check.setChecked(False)
        panel.columns_spin.setValue(1)
        panel.rows_spin.setValue(2)
        rect = panel.current_layout.photo_rect(0, 0)
        panel._move_photo(0, 0, rect.x - 30, rect.y + 5)
        data = decode_template(encode_template(panel.template_data()))
        detached_preview = PrintSheetPreview()
        detached = PrintLayoutPanel(detached_preview)
        try:
            detached.apply_template(data)
            self.assertIsNone(detached.current_layout)
            # Re-saving before a photo is available must not replace the
            # deferred manual dimensions with the disabled controls' zeros.
            resaved = decode_template(encode_template(detached.template_data()))
            self.assertEqual(resaved["grid"], data["grid"])
            self.assertEqual(resaved["photo"], data["photo"])
            detached.apply_template(resaved)
            detached.set_photo(self.window._print_size, self.window._print_image, {"name": "3×4"})
            self.assertEqual(detached.current_layout, panel.current_layout)
            self.assertEqual((detached.columns_spin.value(), detached.rows_spin.value()), (1, 2))
        finally:
            detached.close()
            detached_preview.close()
            detached.deleteLater()
            detached_preview.deleteLater()

    def test_template_restores_saved_photo_raster_and_ppi_without_changing_export(self):
        panel = self.panel
        original_metadata = self.window.photo_document.metadata

        def choose_format(dialog):
            dialog.format_combo.setCurrentIndex(dialog.format_combo.count() - 1)
            dialog.custom_width.setValue(35)
            dialog.custom_height.setValue(45)
            return QDialog.DialogCode.Accepted

        with patch.object(PrintPhotoFormatDialog, "exec", new=choose_format):
            panel.photo_format_button.click()
        self.assert_succeeded(self.choose_photo_size(600))
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px,
                          self.window._print_size.dpi), (414, 532, 600))
        saved = decode_template(encode_template(panel.template_data()))
        saved_layout = panel.current_layout
        self.assertEqual(saved["photo"]["width_px"], 414)
        self.assertEqual(saved["photo"]["dpi"], 600)
        self.assert_succeeded(self.choose_photo_size(300, recalculate=True))
        self.assertEqual(self.window._print_size.dpi, 300)
        panel.apply_template(saved)
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px,
                          self.window._print_size.dpi), (414, 532, 600))
        self.assertEqual(panel.current_layout, saved_layout)
        self.assertEqual(self.window.photo_document.metadata, original_metadata)
        self.assertIsNone(self.window._export_size)

        # The same saved raster is deferred until a photo is available.
        self.window.change_mode("processing")
        self.window._forget_print_photo()
        panel.clear_photo()
        panel.apply_template(saved)
        self.assertIsNotNone(panel.pending_template_photo)
        self.window.change_mode("print")
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px,
                          self.window._print_size.dpi), (414, 532, 600))
        self.assertIsNone(panel.pending_template_photo)
        self.assertEqual(panel.current_layout, saved_layout)
        self.assertEqual(self.window.photo_document.metadata, original_metadata)

    def test_explicit_size_or_format_can_replace_a_failed_deferred_template_photo(self):
        panel = self.panel
        saved = decode_template(encode_template(panel.template_data()))
        saved["photo"]["width_px"] = 800
        saved["photo"]["height_px"] = 900

        for choice in ("size", "format"):
            with self.subTest(choice=choice):
                self.window.change_mode("processing")
                self.window._forget_print_photo()
                panel.clear_photo()
                panel.apply_template(saved)
                with patch.object(studio, "prepare_export_image", side_effect=MemoryError("test")):
                    self.window.change_mode("print")
                self.assertEqual(panel.pending_template_photo, saved["photo"])
                self.assertIsNone(panel.photo_size)
                self.assertTrue(panel.size_button.isEnabled())
                self.assertTrue(panel.photo_format_button.isEnabled())
                # A failed replacement must leave the deferred specification
                # and the main window's prepared-photo state untouched.
                with patch.object(panel, "set_photo", side_effect=ValueError("test")):
                    failed = self.choose_photo_size(300)
                self.assertTrue(failed["critical"].called)
                self.assertEqual(panel.pending_template_photo, saved["photo"])
                self.assertIsNone(self.window._print_document)
                self.assertIsNone(panel.photo_size)

                if choice == "size":
                    self.assert_succeeded(self.choose_photo_size(300))
                    expected = (355, 473)
                else:
                    def choose_format(dialog):
                        dialog.format_combo.setCurrentIndex(dialog.format_combo.count() - 1)
                        dialog.custom_width.setValue(35)
                        dialog.custom_height.setValue(45)
                        return QDialog.DialogCode.Accepted

                    with patch.object(PrintPhotoFormatDialog, "exec", new=choose_format), \
                         patch.object(studio.QMessageBox, "warning") as warning, \
                         patch.object(studio.QMessageBox, "critical") as critical:
                        panel.photo_format_button.click()
                    warning.assert_not_called()
                    critical.assert_not_called()
                    expected = (414, 532)
                self.assertIsNone(panel.pending_template_photo)
                self.assertEqual((panel.photo_size.width_px, panel.photo_size.height_px), expected)
                self.assertEqual(self.window._print_size, panel.photo_size)
                self.assertIs(self.window._print_image, panel.photo)

    def test_invalid_template_does_not_partially_change_ui_and_source_is_protected(self):
        panel = self.panel
        before = panel.template_data()
        corrupt = self.folder / "bad.json"
        corrupt.write_text('{"version": 1, "sheet": {}}', encoding="utf-8")
        with patch.object(studio.QFileDialog, "getOpenFileName", return_value=(str(corrupt), "")), \
             patch.object(studio.QMessageBox, "warning") as warning:
            panel.load_template_button.click()
        self.assertTrue(warning.called)
        self.assertEqual(panel.template_data(), before)
        # Even an image with a .json name remains protected as the source.
        disguised = self.folder / "source.json"
        disguised.write_bytes(self.source_bytes)
        panel.source_paths = (str(disguised),)
        with patch.object(studio.QFileDialog, "getSaveFileName", return_value=(str(disguised), "")), \
             patch.object(studio.QMessageBox, "warning") as warning:
            panel.save_template_button.click()
        self.assertTrue(warning.called)
        self.assertEqual(disguised.read_bytes(), self.source_bytes)

    def test_template_cannot_overwrite_a_new_source_before_it_is_locked(self):
        # The source may be an image with a .json suffix. Loading it replaces
        # the previous photo before there is a new PhotoDocument to consult.
        disguised = self.folder / "new-source.json"
        disguised.write_bytes(self.source_bytes)
        self.window.load_photo(str(disguised))
        self.window.change_mode("print")
        self.assertIsNotNone(self.window.photo_document)
        self.assertIsNone(self.window.composition_document)
        self.assertFalse(self.window.photo_view.composition_locked)
        with patch.object(studio.QFileDialog, "getSaveFileName", return_value=(str(disguised), "")), \
             patch.object(studio.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
             patch.object(studio.QMessageBox, "warning") as warning:
            self.panel.save_template_button.click()
        self.assertTrue(warning.called)
        self.assertEqual(disguised.read_bytes(), self.source_bytes)

    def test_template_rechecks_source_after_overwrite_confirmation(self):
        disguised = self.folder / "selected-during-confirmation.json"
        disguised.write_bytes(self.source_bytes)

        def change_source(*_args):
            self.window.load_photo(str(disguised))
            return QMessageBox.StandardButton.Yes

        with patch.object(studio.QFileDialog, "getSaveFileName", return_value=(str(disguised), "")), \
             patch.object(studio.QMessageBox, "question", side_effect=change_source), \
             patch.object(studio.QMessageBox, "warning") as warning:
            self.panel.save_template_button.click()
        self.assertTrue(warning.called)
        self.assertEqual(disguised.read_bytes(), self.source_bytes)

    def test_actual_print_actions_use_pdf_device_and_selected_block(self):
        panel = self.panel
        path = self.folder / "printed.pdf"
        actual_create = print_physical.create_printer

        def create(layout):
            printer = actual_create(layout)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(path))
            printer.setResolution(600)
            return printer

        def choose_printer(dialog):
            self.assertEqual(dialog.windowTitle(), "Печать листа")
            return QDialog.DialogCode.Accepted

        def approve(dialog):
            self.assertIsInstance(dialog, PrintConfirmationDialog)
            self.assertTrue(dialog.blank_check is not None)
            self.assertFalse(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
            dialog.driver_check.setChecked(True)
            dialog.blank_check.setChecked(True)
            self.assertTrue(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
            return QDialog.DialogCode.Accepted

        with patch.object(studio, "create_printer", side_effect=create), \
             patch.object(studio.QPrintDialog, "exec", new=choose_printer), \
             patch.object(PrintConfirmationDialog, "exec", new=approve), \
             patch.object(studio.QMessageBox, "warning") as warning, \
             patch.object(studio.QMessageBox, "critical") as critical:
            panel.print_button.click()
        warning.assert_not_called()
        critical.assert_not_called()
        self.assertTrue(path.read_bytes().startswith(b"%PDF"))
        stream = decoded_pdf_streams(path.read_bytes())
        self.assertEqual(len(re.findall(rb"/Im\d+\s+Do", stream)), 6)
        self.assertIn("Задание отправлено", self.window.statusBar().currentMessage())

        block_path = self.folder / "block.pdf"
        path = block_path
        panel.preview.set_selection({(0, 0), (2, 1)})
        self.assertTrue(panel.print_blocks_button.isEnabled())
        with patch.object(studio, "create_printer", side_effect=create), \
             patch.object(studio.QPrintDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
             patch.object(PrintConfirmationDialog, "exec", new=approve), \
             patch.object(studio.QMessageBox, "warning") as warning, \
             patch.object(studio.QMessageBox, "critical") as critical:
            panel.print_blocks_button.click()
        warning.assert_not_called()
        critical.assert_not_called()
        self.assertEqual(len(re.findall(rb"/Im\d+\s+Do", decoded_pdf_streams(block_path.read_bytes()))), 2)
        self.assertIn("2 фото", self.window.statusBar().currentMessage())

    def test_cancelling_either_print_dialog_never_spools(self):
        path = self.folder / "cancelled.pdf"
        actual_create = print_physical.create_printer

        def create(layout):
            printer = actual_create(layout)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(path))
            return printer

        with patch.object(studio, "create_printer", side_effect=create), \
             patch.object(studio.QPrintDialog, "exec", return_value=QDialog.DialogCode.Rejected), \
             patch.object(studio.QMessageBox, "warning") as warning:
            self.panel.print_button.click()
        warning.assert_not_called()
        self.assertFalse(path.exists())
        with patch.object(studio, "create_printer", side_effect=create), \
             patch.object(studio.QPrintDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
             patch.object(PrintConfirmationDialog, "exec", return_value=QDialog.DialogCode.Rejected), \
             patch.object(studio.QMessageBox, "warning") as warning:
            self.panel.print_button.click()
        warning.assert_not_called()
        self.assertFalse(path.exists())

    def test_print_to_file_cannot_overwrite_the_source(self):
        actual_create = print_physical.create_printer

        def create(layout):
            printer = actual_create(layout)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(self.source_path))
            return printer

        with patch.object(studio, "create_printer", side_effect=create), \
             patch.object(studio.QPrintDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
             patch.object(studio.QMessageBox, "warning") as warning, \
             patch.object(PrintConfirmationDialog, "exec") as confirm:
            self.panel.print_button.click()
        self.assertTrue(warning.called)
        self.assertIn("исходную фотографию", warning.call_args.args[2])
        confirm.assert_not_called()
        self.assertEqual(self.source_path.read_bytes(), self.source_bytes)

    def test_print_rejects_stale_layout_and_unprintable_area_before_spooling(self):
        panel = self.panel
        path = self.folder / "never-created.pdf"
        actual_create = print_physical.create_printer

        def create(layout):
            printer = actual_create(layout)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(path))
            return printer

        def change_layout(dialog):
            panel.gap_x_spin.setValue(5)
            return QDialog.DialogCode.Accepted

        with patch.object(studio, "create_printer", side_effect=create), \
             patch.object(studio.QPrintDialog, "exec", new=change_layout), \
             patch.object(studio.QMessageBox, "warning") as warning:
            panel.print_button.click()
        self.assertTrue(warning.called)
        self.assertFalse(path.exists())
        actual_geometry = print_physical.printer_geometry

        def wrong_margins(printer):
            from dataclasses import replace
            return replace(actual_geometry(printer), top_mm=5)

        with patch.object(studio, "create_printer", side_effect=create), \
             patch.object(studio, "printer_geometry", side_effect=wrong_margins), \
             patch.object(studio.QPrintDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
             patch.object(studio.QMessageBox, "warning") as warning, \
             patch.object(PrintConfirmationDialog, "exec") as confirm:
            panel.print_button.click()
        self.assertTrue(warning.called)
        self.assertIn("непечатаемую область", warning.call_args.args[2])
        confirm.assert_not_called()
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
