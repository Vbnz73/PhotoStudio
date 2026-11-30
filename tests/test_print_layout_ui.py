"""Real Qt integration and PNG/JPEG files for the print-sheet mode."""

import os
import unittest
from unittest.mock import patch

import test_photo_export_ui as export_tests

if export_tests.DEPENDENCY_ERROR is None:
    import numpy as np
    from PySide6.QtCore import QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

    import main as studio
    import photo_export
    import print_layout
    from photo_export import calculate_export_size
    from print_layout_ui import PrintSheetPreview
    from test_photo_export_dpi_files import read_jpeg_jfif, read_png_phys


@unittest.skipIf(export_tests.DEPENDENCY_ERROR is not None,
                 f"Для GUI-раскладки недоступны зависимости: {export_tests.DEPENDENCY_ERROR}")
class PrintLayoutUiTests(unittest.TestCase):
    # Reuse the editor fixture without inheriting all single-export test cases.
    select_format = export_tests.ExportUiTests.select_format
    read_image = export_tests.ExportUiTests.read_image
    assert_rgb_close = export_tests.ExportUiTests.assert_rgb_close
    export_single = export_tests.ExportUiTests.export
    lock_corner_photo = export_tests.ExportUiTests.lock_synthetic_photo

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        export_tests.ExportUiTests.setUp(self)

    def tearDown(self):
        export_tests.ExportUiTests.tearDown(self)

    def lock_three_by_four(self):
        target = dict(self.target_format, name="Тестовый 3×4", width=30, height=40,
                      _favorite_id="print-three-four", corner_enabled=False)
        self.window.formats.append(target)
        self.window.refresh_format_list()
        self.select_format("custom:print-three-four")
        source = QImage(30, 40, QImage.Format.Format_RGBA8888)
        source.fill(QColor("red"))
        for y in range(4):
            for x in range(4):
                source.setPixelColor(x, y, QColor("blue"))
                source.setPixelColor(29 - x, 39 - y, QColor("lime"))
        for y in range(10, 15):
            for x in range(10, 15):
                source.setPixelColor(x, y, QColor(0, 0, 0, 0))
        self.source_path = self.folder / "исходник.png"
        self.assertTrue(source.save(str(self.source_path), "PNG"))
        self.source_bytes = self.source_path.read_bytes()
        self.window.load_photo(str(self.source_path))
        self.window.photo_view.crop_rect = QRectF(0, 0, 30, 40)
        self.window.lock_composition()
        self.assertTrue(self.window.photo_view.composition_locked)
        return self.window.photo_document

    def choose_photo_size(self, dpi, recalculate=None):
        captured = {}

        def choose(dialog):
            captured["dialog"] = dialog
            dialog.ppi_spin.setValue(dpi)
            if recalculate is not None:
                dialog.recalculate_check.setChecked(recalculate)
            return QDialog.DialogCode.Accepted

        with patch.object(studio.ExportOptionsDialog, "exec", new=choose), \
             patch.object(studio.QMessageBox, "warning") as warning, \
             patch.object(studio.QMessageBox, "critical") as critical:
            self.window.choose_print_photo_size()
        captured.update(warning=warning, critical=critical)
        return captured

    def save_sheet(self, path, *, selected_filter=None, answer=None, file_hook=None):
        if selected_filter is None:
            selected_filter = studio.EXPORT_PNG_FILTER
        if answer is None:
            answer = QMessageBox.StandardButton.Yes

        def choose_file(*args, **kwargs):
            if file_hook:
                file_hook()
            return (str(path) if path is not None else "", selected_filter)

        with patch.object(studio.QFileDialog, "getSaveFileName", side_effect=choose_file) as dialog, \
             patch.object(studio.QMessageBox, "warning") as warning, \
             patch.object(studio.QMessageBox, "critical") as critical, \
             patch.object(studio.QMessageBox, "question", return_value=answer) as question:
            self.window.save_print_sheet()
        return dict(dialog=dialog, warning=warning, critical=critical, question=question)

    def assert_succeeded(self, result):
        self.assertFalse(result["warning"].called, result["warning"].call_args_list)
        self.assertFalse(result["critical"].called, result["critical"].call_args_list)

    def test_mode_is_available_from_menu_and_toolbar_without_a_photo(self):
        menu = self.window.menuBar().actions()[1].menu()
        action = next(a for a in menu.actions() if a.text() == "Раскладка на печатном листе")
        action.trigger()
        self.assertEqual(self.window.mode_combo.currentText(), "Раскладка на печатном листе")
        self.assertIs(self.window.view_stack.currentWidget(), self.window.print_preview)
        self.assertIn("зафиксируйте", self.window.print_panel.format_label.text())
        self.assertFalse(self.window.print_panel.save_button.isEnabled())
        self.assertFalse(self.window.print_dock.isHidden())
        self.window.mode_combo.setCurrentText("Разметка")
        self.assertIs(self.window.view_stack.currentWidget(), self.window.photo_view)
        self.assertTrue(self.window.print_dock.isHidden())
        self.assertTrue(self.window.photo_view.markup_enabled)

    def test_example_auto_manual_custom_and_live_updates_without_resampling(self):
        self.lock_three_by_four()
        self.window.mode_combo.setCurrentText("Раскладка на печатном листе")
        panel = self.window.print_panel
        self.assertEqual((panel.current_layout.columns, panel.current_layout.rows,
                          panel.current_layout.count), (2, 3, 6))
        self.assertIn("Итого: 6", panel.count_label.text())
        self.assertEqual((panel.left_spin.value(), panel.right_spin.value(),
                          panel.top_spin.value(), panel.bottom_spin.value()), (3, 3, 3, 3))
        self.assertEqual((panel.gap_x_spin.value(), panel.gap_y_spin.value()), (2, 2))
        self.assertFalse(panel.columns_spin.isEnabled())
        with patch.object(studio, "prepare_export_image", side_effect=AssertionError("resampled")), \
             patch.object(photo_export, "_resample_composite", side_effect=AssertionError("resampled")):
            panel.orientation_combo.setCurrentIndex(1)
            self.assertEqual((panel.current_layout.columns, panel.current_layout.rows,
                              panel.current_layout.count), (4, 2, 8))
            self.assertIs(panel.preview.current_layout, panel.current_layout)
            panel.auto_check.setChecked(False)
            self.assertTrue(panel.columns_spin.isEnabled())
            panel.columns_spin.setValue(2)
            panel.rows_spin.setValue(1)
            self.assertEqual(panel.current_layout.count, 2)
            self.assertIn("Итого: 2", panel.count_label.text())
            panel.left_spin.setValue(5)
            self.assertEqual(panel.current_layout.left_px, 60)
            panel.auto_check.setChecked(True)
            self.assertEqual(panel.current_layout.count, 8)
            panel.sheet_combo.setCurrentIndex(1)
            self.assertEqual((panel.current_layout.sheet_size.width_px,
                              panel.current_layout.sheet_size.height_px), (3508, 2481))
            self.assertEqual(panel.current_layout.count, 36)
            panel.sheet_combo.setCurrentIndex(2)
            panel.custom_width_spin.setValue(80)
            panel.custom_height_spin.setValue(120)
            self.assertEqual((panel.current_layout.sheet_size.width_px,
                              panel.current_layout.sheet_size.height_px), (1418, 945))
            panel.orientation_combo.setCurrentIndex(0)
            self.assertEqual((panel.current_layout.sheet_size.width_px,
                              panel.current_layout.sheet_size.height_px), (945, 1418))
            panel.custom_width_spin.setValue(10)
            panel.custom_height_spin.setValue(15)
            self.assertEqual(panel.current_layout.count, 0)
            self.assertFalse(panel.save_button.isEnabled())
            self.assertIn("не помещается", panel.info_label.text())
            panel.custom_width_spin.setValue(80)
            panel.custom_height_spin.setValue(120)
            self.assertTrue(panel.save_button.isEnabled())

    def test_manual_count_clamps_to_fit_and_missing_marks_are_reported(self):
        self.lock_three_by_four()
        self.window.change_mode("print")
        panel = self.window.print_panel
        panel.auto_check.setChecked(False)
        self.assertEqual(panel.current_layout.count, 6)
        panel.left_spin.setValue(40)
        self.assertEqual((panel.current_layout.columns, panel.current_layout.rows), (1, 3))
        self.assertEqual((panel.columns_spin.value(), panel.columns_spin.maximum()), (1, 1))
        self.assertEqual(panel.current_layout.photo_size.width_px, 355)
        panel.left_spin.setValue(0)
        panel.right_spin.setValue(0)
        panel.top_spin.setValue(0)
        panel.bottom_spin.setValue(0)
        panel.gap_x_spin.setValue(0)
        panel.gap_y_spin.setValue(0)
        panel.auto_check.setChecked(True)
        self.assertEqual(panel.current_layout.count, 9)
        self.assertTrue(panel.current_layout.crop_marks_incomplete)
        self.assertIn("метки не помещаются", panel.info_label.text())
        panel.marks_check.setChecked(False)
        self.assertFalse(panel.current_layout.crop_marks_incomplete)
        self.assertNotIn("метки не помещаются", panel.info_label.text())
        panel.sheet_combo.setCurrentIndex(2)
        panel.custom_width_spin.setValue(10000)
        panel.custom_height_spin.setValue(10000)
        self.assertIsNone(panel.current_layout)
        self.assertFalse(panel.save_button.isEnabled())
        self.assertIn("Невозможно рассчитать лист", panel.info_label.text())

    def test_ppi_only_preserves_pixels_and_explicit_recalculation_resamples(self):
        self.lock_three_by_four()
        self.window.change_mode("print")
        before = bytes(self.window._print_image.constBits())
        original_size = self.window._print_size
        self.assertEqual((original_size.width_px, original_size.height_px), (355, 473))
        with patch.object(studio, "prepare_export_image", side_effect=AssertionError("rebuilt")), \
             patch.object(photo_export, "_resample_composite", side_effect=AssertionError("resampled")):
            result = self.choose_photo_size(600)
        self.assert_succeeded(result)
        self.assertFalse(result["dialog"].recalculate_check.isChecked())
        self.assertEqual(bytes(self.window._print_image.constBits()), before)
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px),
                         (355, 473))
        self.assertEqual(self.window._print_size.dpi, 600)
        self.assertEqual(self.window.print_panel.current_layout.count, 30)
        self.assertIn("≈ 15.028 × 20.024 мм", self.window.print_panel.photo_label.text())
        with patch.object(photo_export, "_resample_composite", wraps=photo_export._resample_composite) as resample:
            result = self.choose_photo_size(600, recalculate=True)
        self.assert_succeeded(result)
        self.assertTrue(resample.called)
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px),
                         (709, 945))
        self.assertEqual(self.window.print_panel.current_layout.count, 6)
        self.assertIsNone(self.window._export_size)  # Sheet options do not alter single export.

    def test_reuses_unchanged_single_export_raster_and_its_size(self):
        self.lock_three_by_four()
        result = self.export_single(self.folder / "single.png")
        self.assert_succeeded(result)
        cached = self.window._export_cache["image"]
        with patch.object(studio, "prepare_export_image", side_effect=AssertionError("rebuilt")), \
             patch.object(photo_export, "_resample_composite", side_effect=AssertionError("resampled")):
            self.window.change_mode("print")
            self.assertEqual(bytes(self.window._print_image.constBits()), bytes(cached.constBits()))
            result = self.choose_photo_size(600)
        self.assert_succeeded(result)
        self.assertEqual(bytes(self.window._print_image.constBits()), bytes(cached.constBits()))
        self.assertEqual(self.window._export_size.dpi, 300)
        self.assertEqual(self.window._print_size.dpi, 600)

    def test_jpeg_cache_is_not_reused_when_png_photo_alpha_is_needed(self):
        self.lock_three_by_four()
        self.assert_succeeded(self.export_single(self.folder / "single.jpg",
                                                 selected_filter=studio.EXPORT_JPEG_FILTER))
        self.assertEqual(self.window._export_cache["format"], "jpeg")
        with patch.object(studio, "prepare_export_image", wraps=studio.prepare_export_image) as prepare:
            self.window.change_mode("print")
        self.assertEqual(prepare.call_args.kwargs["image_format"], "png")
        self.assertTrue(self.window._print_image.hasAlphaChannel())
        before = bytes(self.window._print_image.constBits())
        with patch.object(studio, "prepare_export_image", side_effect=AssertionError("rebuilt")), \
             patch.object(photo_export, "_resample_composite", side_effect=AssertionError("resampled")):
            self.assert_succeeded(self.choose_photo_size(600))
        self.assertEqual(bytes(self.window._print_image.constBits()), before)
        self.assert_succeeded(self.save_sheet(self.folder / "sheet.png"))
        sheet = self.read_image(self.folder / "sheet.png")
        rect = self.window.print_panel.current_layout.photo_rect(0, 0)
        self.assertEqual(sheet.pixelColor(rect.x + 145, rect.y + 145).alpha(), 0)
        self.assertEqual(sheet.pixelColor(rect.x + 250, rect.y + 250), QColor("red"))

    def test_real_png_and_jpeg_match_layout_with_white_paper_and_ppi(self):
        document = self.lock_three_by_four()
        before = self.window.composite_renderer.render(document)
        self.window.change_mode("print")
        panel = self.window.print_panel
        panel.orientation_combo.setCurrentIndex(1)
        layout = panel.current_layout
        self.assertEqual(layout.count, 8)
        output_png = self.folder / "фото лист.png"
        result = self.save_sheet(self.folder / "фото лист")
        self.assert_succeeded(result)
        self.assertEqual(result["dialog"].call_args.args[5], studio.QFileDialog.Option.DontConfirmOverwrite)
        self.assertEqual(read_png_phys(output_png.read_bytes()), (11811, 11811, 1))
        png = self.read_image(output_png)
        self.assertEqual((png.width(), png.height()), (1772, 1182))
        self.assertTrue(png.hasAlphaChannel())
        self.assertEqual(png.pixelColor(0, 0), QColor("white"))
        for rect in layout.photo_rectangles():
            self.assertEqual(png.pixelColor(rect.x + 10, rect.y + 10), QColor("blue"))
            self.assertEqual(png.pixelColor(rect.right - 10, rect.bottom - 10), QColor("lime"))
            self.assertEqual(png.pixelColor(rect.x + 145, rect.y + 145).alpha(), 0)
            self.assertEqual(png.pixelColor(rect.x + 250, rect.y + 250), QColor("red"))
        mark = next(layout.crop_mark_rectangles())
        self.assertEqual(png.pixelColor(mark.x, mark.y), QColor("#404040"))
        output_jpeg = self.folder / "лист.JPEG"
        result = self.save_sheet(output_jpeg, selected_filter=studio.EXPORT_PNG_FILTER)
        self.assert_succeeded(result)
        self.assertEqual(read_jpeg_jfif(output_jpeg.read_bytes()), (1, 300, 300, False))
        jpeg = self.read_image(output_jpeg)
        self.assertEqual((jpeg.width(), jpeg.height()), (1772, 1182))
        for rect in layout.photo_rectangles():
            self.assert_rgb_close(jpeg, (rect.x + 20, rect.y + 20), (0, 0, 255), 10)
            self.assert_rgb_close(jpeg, (rect.right - 20, rect.bottom - 20), (0, 255, 0), 10)
            self.assert_rgb_close(jpeg, (rect.x + 145, rect.y + 145), (255, 255, 255), 10)
            self.assert_rgb_close(jpeg, (rect.x + 250, rect.y + 250), (255, 0, 0), 10)
        self.assertEqual(self.source_path.read_bytes(), self.source_bytes)
        self.assertEqual(self.window.composite_renderer.render(document), before)
        self.assertTrue(self.window.photo_view.composition_locked)
        self.assertIsNone(self.window._export_size)
        self.assertIn(str(output_jpeg), self.window.statusBar().currentMessage())

    def test_protected_corner_and_full_composition_are_present_on_every_copy(self):
        self.lock_corner_photo()
        self.window.change_mode("print")
        result = self.save_sheet(self.folder / "corner.png")
        self.assert_succeeded(result)
        image = self.read_image(self.folder / "corner.png")
        layout = self.window.print_panel.current_layout
        self.assertEqual(layout.count, 6)
        for rect in layout.photo_rectangles():
            self.assertEqual(image.pixelColor(rect.x + 5, rect.y + 250), QColor("white"))
            self.assertEqual(image.pixelColor(rect.x + 100, rect.y + 115).alpha(), 0)
            self.assertEqual(image.pixelColor(rect.x + 250, rect.y + 250), QColor("red"))
            self.assertEqual(image.pixelColor(rect.x + 60, rect.y + 470), QColor("white"))

    def test_preview_at_one_to_one_uses_exactly_the_saved_sheet_geometry(self):
        photo = QImage(20, 30, QImage.Format.Format_ARGB32)
        photo.fill(QColor("red"))
        photo.setPixelColor(0, 0, QColor("blue"))
        photo.setPixelColor(19, 29, QColor("lime"))
        photo.setPixelColor(10, 10, QColor(0, 0, 0, 0))
        photo.setPixelColor(5, 5, QColor(20, 40, 60, 128))
        size = calculate_export_size(20, 30, "px", 254)
        layout = print_layout.calculate_print_layout(20, 20, size, left_mm=1, right_mm=2,
                                                      top_mm=2, bottom_mm=1,
                                                      gap_x_mm=0.5, gap_y_mm=0.5)
        expected = print_layout.render_print_sheet(layout, photo, image_format="jpeg")
        png = print_layout.render_print_sheet(layout, photo, image_format="png")
        # On white, the PNG's transparency must look exactly like the preview/JPEG raster.
        on_white = QImage(png.size(), QImage.Format.Format_RGB32)
        on_white.fill(QColor("white"))
        painter = QPainter(on_white)
        painter.drawImage(0, 0, png)
        painter.end()
        self.assertEqual(bytes(on_white.constBits()), bytes(expected.constBits()))
        preview = PrintSheetPreview()
        preview.resize(244, 244)  # 22-pixel surrounding area; the 200 × 200 sheet is 1:1.
        preview.set_content(layout, photo)
        preview.show()
        try:
            self.app.processEvents()
            observed = preview.grab().toImage().copy(22, 22, 200, 200)
            observed = observed.convertToFormat(QImage.Format.Format_RGB32)
            self.assertEqual(bytes(observed.constBits()), bytes(expected.constBits()))
        finally:
            preview.close()
            preview.deleteLater()

    def test_real_png_600_ppi_and_jpeg_127_ppi(self):
        self.lock_three_by_four()
        self.window.change_mode("print")
        self.assert_succeeded(self.choose_photo_size(600))  # PPI only; the photo pixels stay fixed.
        png_path = self.folder / "лист-600.png"
        self.assert_succeeded(self.save_sheet(png_path))
        self.assertEqual(read_png_phys(png_path.read_bytes()), (23622, 23622, 1))
        png = self.read_image(png_path)
        self.assertEqual((png.width(), png.height()), (2363, 3544))
        self.assertEqual(self.window.print_panel.current_layout.count, 30)
        del png

        self.assert_succeeded(self.choose_photo_size(127, recalculate=True))
        jpeg_path = self.folder / "лист-127.jpg"
        self.assert_succeeded(self.save_sheet(jpeg_path, selected_filter=studio.EXPORT_JPEG_FILTER))
        unit, x_density, y_density, has_extra = read_jpeg_jfif(jpeg_path.read_bytes())
        self.assertFalse(has_extra)
        self.assertIn(unit, (1, 2))
        factor = 1.0 if unit == 1 else 2.54
        self.assertAlmostEqual(x_density * factor, 127, places=6)
        self.assertAlmostEqual(y_density * factor, 127, places=6)
        jpeg = self.read_image(jpeg_path)
        self.assertEqual((jpeg.width(), jpeg.height()), (500, 750))
        self.assertEqual(self.window.print_panel.current_layout.count, 9)

    def test_actual_qt_size_dialog_is_wired_to_the_panel(self):
        self.lock_three_by_four()
        self.window.show()
        self.app.processEvents()
        self.window.change_mode("print")
        self.app.processEvents()
        calls = []
        watchdog = QTimer(self.window)
        watchdog.setSingleShot(True)

        def abort_if_stuck():
            calls.append("timeout")
            dialog = self.app.activeModalWidget()
            if dialog is not None:
                dialog.reject()

        def choose_size():
            dialog = self.app.activeModalWidget()
            calls.append(type(dialog).__name__)
            if isinstance(dialog, studio.ExportOptionsDialog):
                dialog.ppi_spin.setValue(600)
                dialog.accept()
            elif dialog is not None:
                dialog.reject()

        watchdog.timeout.connect(abort_if_stuck)
        watchdog.start(5000)
        QTimer.singleShot(0, choose_size)
        try:
            with patch.object(studio.QMessageBox, "warning") as warning, \
                 patch.object(studio.QMessageBox, "critical") as critical:
                self.window.print_panel.size_button.click()
            warning.assert_not_called()
            critical.assert_not_called()
        finally:
            watchdog.stop()
        self.assertEqual(calls, ["ExportOptionsDialog"])
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px,
                          self.window._print_size.dpi), (355, 473, 600))
        self.assertEqual(self.window.print_panel.current_layout.count, 30)

    def test_actual_qt_save_dialog_chooses_jpeg_and_extension(self):
        self.lock_three_by_four()
        self.window.show()
        self.app.processEvents()
        self.window.change_mode("print")
        self.app.processEvents()
        output = self.folder / "через-диалог.jpg"
        calls = []
        attribute = Qt.ApplicationAttribute.AA_DontUseNativeDialogs
        old_attribute = QApplication.testAttribute(attribute)
        QApplication.setAttribute(attribute, True)
        watchdog = QTimer(self.window)
        watchdog.setSingleShot(True)

        def abort_if_stuck():
            calls.append("timeout")
            dialog = self.app.activeModalWidget()
            if dialog is not None:
                dialog.reject()

        def choose_file():
            dialog = self.app.activeModalWidget()
            calls.append(type(dialog).__name__)
            if isinstance(dialog, studio.QFileDialog):
                dialog.selectNameFilter(studio.EXPORT_JPEG_FILTER)
                dialog.selectFile(str(self.folder / "через-диалог"))
                dialog.accept()
            elif dialog is not None:
                dialog.reject()

        watchdog.timeout.connect(abort_if_stuck)
        watchdog.start(5000)
        QTimer.singleShot(0, choose_file)
        try:
            with patch.object(studio.QMessageBox, "warning") as warning, \
                 patch.object(studio.QMessageBox, "critical") as critical:
                self.window.print_panel.save_button.click()
            warning.assert_not_called()
            critical.assert_not_called()
        finally:
            watchdog.stop()
            QApplication.setAttribute(attribute, old_attribute)
        self.assertEqual(calls, ["QFileDialog"])
        self.assertEqual(read_jpeg_jfif(output.read_bytes()), (1, 300, 300, False))
        image = self.read_image(output)
        self.assertEqual((image.width(), image.height()), (1182, 1772))

    def test_source_protection_overwrite_rejection_and_cancel(self):
        self.lock_three_by_four()
        self.window.change_mode("print")
        result = self.save_sheet(self.source_path, selected_filter=studio.EXPORT_JPEG_FILTER)
        self.assertTrue(result["warning"].called)
        self.assertEqual(self.source_path.read_bytes(), self.source_bytes)
        target = self.folder / "existing.png"
        target.write_bytes(b"existing contents")
        result = self.save_sheet(target, answer=QMessageBox.StandardButton.No)
        self.assertEqual(result["question"].call_count, 1)
        self.assertEqual(target.read_bytes(), b"existing contents")
        self.assertFalse(result["critical"].called)
        result = self.save_sheet(self.folder / "wrong.tiff")
        self.assertTrue(result["warning"].called)
        self.assertFalse((self.folder / "wrong.tiff").exists())
        result = self.save_sheet(None)
        self.assert_succeeded(result)
        for name, make_link in (("hard.png", os.link), ("symbolic.png", os.symlink)):
            alias = self.folder / name
            try:
                make_link(self.source_path, alias)
            except (OSError, NotImplementedError):
                continue  # Symlinks may require special permissions on Windows.
            result = self.save_sheet(alias)
            self.assertTrue(result["warning"].called, name)
            self.assertEqual(self.source_path.read_bytes(), self.source_bytes)
        self.assertEqual(self.source_path.read_bytes(), self.source_bytes)

    def test_confirmed_overwrite_and_unwritable_destination(self):
        document = self.lock_three_by_four()
        before = self.window.composite_renderer.render(document)
        self.window.change_mode("print")
        existing = self.folder / "replace.png"
        existing.write_bytes(b"old content")
        result = self.save_sheet(existing, answer=QMessageBox.StandardButton.Yes)
        self.assert_succeeded(result)
        self.assertEqual(result["question"].call_count, 1)
        self.assertEqual(read_png_phys(existing.read_bytes()), (11811, 11811, 1))
        missing = self.folder / "no-such-directory" / "sheet.png"
        result = self.save_sheet(missing)
        self.assertTrue(result["critical"].called)
        self.assertFalse(missing.exists())
        self.assertEqual(self.window.composite_renderer.render(document), before)
        self.assertEqual(self.source_path.read_bytes(), self.source_bytes)

    def test_layout_or_document_change_during_file_dialog_never_saves_stale_preview(self):
        document = self.lock_three_by_four()
        self.window.change_mode("print")
        panel = self.window.print_panel
        first = self.folder / "stale-layout.png"
        result = self.save_sheet(first, file_hook=lambda: panel.orientation_combo.setCurrentIndex(1))
        self.assertTrue(result["warning"].called)
        self.assertFalse(first.exists())
        self.assertEqual(panel.current_layout.count, 8)

        def edit_document():
            layer = document.get_layer("working-image")
            changed = layer.image
            changed.fill(QColor("blue"))
            document.replace_layer_image("working-image", changed)

        second = self.folder / "stale-composite.png"
        result = self.save_sheet(second, file_hook=edit_document)
        self.assertTrue(result["warning"].called)
        self.assertIn("Предпросмотр обновлён", result["warning"].call_args.args[2])
        self.assertFalse(second.exists())
        result = self.save_sheet(second)
        self.assert_succeeded(result)
        rect = panel.current_layout.photo_rect(0, 0)
        self.assertEqual(self.read_image(second).pixelColor(rect.x + 250, rect.y + 250), QColor("blue"))

    def test_invalid_300_ppi_baseline_can_be_recovered_with_a_valid_ppi(self):
        target = dict(self.target_format, name="Очень широкий формат", width=6000, height=0.1,
                      _favorite_id="wide-print", corner_enabled=False)
        self.window.formats.append(target)
        self.window.refresh_format_list()
        self.select_format("custom:wide-print")
        source = QImage(30, 40, QImage.Format.Format_RGB32)
        source.fill(QColor("red"))
        path = self.folder / "wide-source.png"
        self.assertTrue(source.save(str(path), "PNG"))
        self.window.load_photo(str(path))
        self.window.photo_view.crop_rect = QRectF(0, 0, 30, 40)
        self.window.lock_composition()
        self.window.change_mode("print")
        panel = self.window.print_panel
        self.assertIsNone(panel.current_layout)
        self.assertTrue(panel.size_button.isEnabled())
        self.assertIn("300 PPI недоступен", panel.format_label.text())
        result = self.choose_photo_size(1)
        self.assert_succeeded(result)
        self.assertTrue(result["dialog"].recalculate_check.isChecked())
        self.assertFalse(result["dialog"].recalculate_check.isEnabled())
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px,
                          self.window._print_size.dpi), (237, 1, 1))
        self.assertEqual(panel.current_layout.count, 0)
        self.assertFalse(panel.save_button.isEnabled())

    def test_format_selected_after_lock_does_not_change_print_photo(self):
        self.lock_three_by_four()
        self.select_format("custom:export-test-format")
        self.window.change_mode("print")
        self.assertEqual((self.window._print_size.width_px, self.window._print_size.height_px),
                         (355, 473))
        self.assertIn("Тестовый 3×4", self.window.print_panel.format_label.text())
        result = self.choose_photo_size(300)
        self.assert_succeeded(result)
        notices = [label.text() for label in result["dialog"].findChildren(studio.QLabel)]
        self.assertTrue(any("Формат в списке изменён после фиксации" in text for text in notices))

    def test_actual_background_processing_and_pending_feather_reach_every_copy(self):
        document = self.lock_corner_photo(large=True)
        self.window.background_source_pixmap = QPixmap.fromImage(
            document.get_layer("working-image").image
        )
        mask = np.zeros((400, 400), dtype=np.uint8)
        mask[:, :200] = 255
        self.window._set_background_mask_edit(mask)
        self.window.background_replacement_color = QColor("blue")
        self.window._refresh_background_border_preview()
        old_mask_value = document.get_layer("working-image").mask.pixelColor(199, 200).red()
        self.window.background_border_slider.setValue(100)
        self.assertTrue(self.window.background_border_preview_timer.isActive())
        with patch.object(self.window, "_refresh_background_border_preview",
                          wraps=self.window._refresh_background_border_preview) as refresh:
            self.window.change_mode("print")
        refresh.assert_called_once()
        self.assertFalse(self.window.background_border_preview_timer.isActive())
        self.assertLess(document.get_layer("working-image").mask.pixelColor(199, 200).red(),
                        old_mask_value)
        reference = photo_export.prepare_export_image(document, 414, 532, "px", 300)
        self.assert_succeeded(self.save_sheet(self.folder / "processed.png"))
        sheet = self.read_image(self.folder / "processed.png")
        for rect in self.window.print_panel.current_layout.photo_rectangles():
            edge = sheet.pixelColor(rect.x + 206, rect.y + 266)
            self.assertEqual(edge, reference.pixelColor(206, 266))
            self.assertGreater(edge.red(), 0)
            self.assertGreater(edge.blue(), 0)

    def test_pending_background_is_applied_or_retried_and_dragging_is_rejected(self):
        document = self.lock_three_by_four()
        timer = self.window.background_border_preview_timer
        timer.start()
        layer = document.get_layer("working-image")

        def apply_pending():
            image = layer.image
            image.fill(QColor("blue"))
            document.replace_layer_image("working-image", image)

        with patch.object(self.window, "_refresh_background_border_preview", side_effect=apply_pending) as refresh:
            self.window.change_mode("print")
        self.assertEqual(refresh.call_count, 1)
        self.assertFalse(timer.isActive())
        self.assertEqual(self.window._print_image.pixelColor(250, 250), QColor("blue"))

        self.window.change_mode("processing")
        timer.start()
        with patch.object(self.window, "_refresh_background_border_preview", side_effect=RuntimeError("ошибка")):
            self.window.change_mode("print")
        self.assertTrue(timer.isActive())
        self.assertIsNone(self.window.print_panel.current_layout)
        self.assertIn("ошибка", self.window.print_panel.format_label.text())
        timer.stop()
        self.window.change_mode("processing")
        self.window._background_border_slider_dragging = True
        with patch.object(studio.QMessageBox, "warning") as warning:
            self.window.change_mode("print")
        self.assertTrue(warning.called)
        self.assertEqual(self.window.mode_combo.currentText(), "Обработка")
        self.assertIs(self.window.view_stack.currentWidget(), self.window.photo_view)
        self.window._background_border_slider_dragging = False

    def test_reopening_after_print_restores_regular_docks_without_stale_sheet(self):
        self.lock_three_by_four()
        self.window.show()
        self.app.processEvents()
        self.assertFalse(self.window.format_dock.isHidden())
        self.window.change_mode("print")
        settings = self.window.settings
        old_window = self.window
        old_window.close()
        with patch.object(studio, "QSettings", return_value=settings):
            from contextlib import redirect_stdout
            from io import StringIO
            with redirect_stdout(StringIO()):
                self.window = studio.PhotoStudio()
        old_window.deleteLater()
        self.assertEqual(self.window.mode_combo.currentText(), "Форматы фотографий")
        self.assertIs(self.window.view_stack.currentWidget(), self.window.photo_view)
        self.assertTrue(self.window.print_dock.isHidden())
        self.assertFalse(self.window.format_dock.isHidden())
        self.assertIsNone(self.window._print_document)

    def test_new_photo_invalidates_print_snapshot_and_returns_to_markup(self):
        self.lock_three_by_four()
        self.window.change_mode("print")
        other = self.folder / "new.png"
        image = QImage(40, 40, QImage.Format.Format_RGB32)
        image.fill(QColor("blue"))
        self.assertTrue(image.save(str(other)))
        self.window.load_photo(str(other))
        self.assertEqual(self.window.mode_combo.currentText(), "Разметка")
        self.assertIs(self.window.view_stack.currentWidget(), self.window.photo_view)
        self.assertIsNone(self.window._print_document)
        self.assertIsNone(self.window._print_image)
        self.assertFalse(self.window.photo_view.composition_locked)


if __name__ == "__main__":
    unittest.main()
