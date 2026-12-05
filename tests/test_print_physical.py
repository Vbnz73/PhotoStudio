"""Real QPrinter/PDF output and conservative physical-printer checks."""

import os
import re
import tempfile
import unittest
import zlib
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from photo_export import calculate_export_size
from print_layout import AdvertisingBlock, PixelRect, calculate_print_layout, layout_with_edits, selected_block
from print_physical import PrinterGeometry, assess_print

try:
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QColor, QImage, QPageLayout, QPageSize
    from PySide6.QtPrintSupport import QPrinter
    from PySide6.QtWidgets import QApplication
    import print_physical
except ImportError as error:
    QT_ERROR = str(error)
else:
    QT_ERROR = None


def geometry(**changes):
    initial = PrinterGeometry(name="test", page_width_mm=100, page_height_mm=150,
                              device_width_mm=100, device_height_mm=150,
                              left_mm=0, top_mm=0, right_mm=0, bottom_mm=0,
                              dpi_x=600, dpi_y=600, physical_dpi_x=600, physical_dpi_y=600,
                              paper_support="yes")
    return replace(initial, **changes)


def decoded_pdf_streams(raw):
    result = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.DOTALL):
        try:
            result.append(zlib.decompress(match.group(1)))
        except zlib.error:
            continue
    return b"\n".join(result)


class PrinterAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.size = calculate_export_size(30, 40, "mm", 300)
        self.layout = calculate_print_layout(100, 150, self.size)

    def test_only_blank_ceil_edge_may_extend_after_confirmation(self):
        assessment = assess_print(self.layout, geometry())
        self.assertFalse(assessment.errors)
        self.assertTrue(assessment.blank_edge_outside_paper)
        self.assertIn("только белый край", " ".join(assessment.warnings))
        self.assertIn("отключите подгонку", " ".join(assessment.warnings))
        at_254 = calculate_export_size(30, 40, "mm", 254)
        exact = calculate_print_layout(100, 150, at_254, show_crop_marks=False)
        assessment = assess_print(exact, geometry())
        self.assertFalse(assessment.errors)
        self.assertFalse(assessment.blank_edge_outside_paper)

    def test_margins_never_silently_clip_photo_marks_or_ad(self):
        safe = assess_print(self.layout, geometry(top_mm=0.5))
        self.assertFalse(safe.errors)
        marks_hit = assess_print(self.layout, geometry(top_mm=1.0))
        self.assertTrue(any("непечатаемую область" in error for error in marks_hit.errors))
        without = calculate_print_layout(100, 150, self.size, show_crop_marks=False)
        photo_hit = assess_print(without, geometry(top_mm=4))
        self.assertTrue(any("непечатаемую область" in error for error in photo_hit.errors))
        self.assertFalse(assess_print(without, geometry(top_mm=2)).errors)

    def test_advertising_is_also_checked_against_nonprintable_margins(self):
        base = calculate_print_layout(100, 150, self.size, show_crop_marks=False)
        ad = AdvertisingBlock(PixelRect(120, 1620, 800, 100), "Реклама")
        layout = layout_with_edits(base, advertisement=ad)
        self.assertFalse(layout.validation_errors)
        self.assertFalse(assess_print(layout, geometry(bottom_mm=3)).errors)
        self.assertTrue(any("непечатаемую область" in error
                            for error in assess_print(layout, geometry(bottom_mm=5)).errors))

    def test_content_outside_physical_paper_is_rejected_even_if_only_by_one_pixel(self):
        base = calculate_print_layout(100, 150, self.size, columns=1, rows=1,
                                      top_mm=0, bottom_mm=0, left_mm=0, right_mm=0,
                                      show_crop_marks=False)
        moved = layout_with_edits(base, positions=[(0, 0, base.sheet_size.width_px - self.size.width_px, 0)])
        self.assertFalse(moved.validation_errors)
        assessment = assess_print(moved, geometry())
        self.assertTrue(any("физические границы" in error for error in assessment.errors))

    def test_wrong_paper_orientation_driver_scaling_and_unsupported_sizes_are_rejected(self):
        for change, message in ((dict(page_width_mm=150, page_height_mm=100,
                                      device_width_mm=150, device_height_mm=100), "Выбрана бумага"),
                                (dict(device_width_mm=101), "другую физическую страницу"),
                                (dict(paper_support="no"), "не подтверждает поддержку")):
            with self.subTest(change=change):
                report = assess_print(self.layout, geometry(**change))
                self.assertTrue(any(message in error for error in report.errors), report.errors)
        unknown = assess_print(self.layout, geometry(paper_support="unknown"))
        self.assertFalse(unknown.errors)
        self.assertTrue(any("Не удалось проверить поддержку" in warning for warning in unknown.warnings))

    def test_selected_block_does_not_include_hidden_photos(self):
        selected = selected_block(self.layout, {(0, 0)})
        self.assertEqual(selected.count, 1)
        self.assertFalse(assess_print(selected, geometry()).errors)


@unittest.skipIf(QT_ERROR is not None, f"PySide6 недоступен: {QT_ERROR}")
class ActualPrinterPdfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_real_pdf_uses_exact_ppi_transform_and_refuses_unconfirmed_blank_edge(self):
        for image_ppi, printer_ppi in ((300, 600), (300, 1200), (600, 600)):
            with self.subTest(image_ppi=image_ppi, printer_ppi=printer_ppi), tempfile.TemporaryDirectory() as folder:
                size = calculate_export_size(355, 473, "px", image_ppi)
                layout = calculate_print_layout(100, 150, size, columns=1, rows=1)
                photo = QImage(355, 473, QImage.Format.Format_RGB32)
                photo.fill(QColor("red"))
                printer = print_physical.create_printer(layout)
                printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
                printer.setOutputFileName(str(Path(folder) / "sheet.pdf"))
                printer.setResolution(printer_ppi)
                report = assess_print(layout, print_physical.printer_geometry(printer))
                self.assertFalse(report.errors)
                self.assertTrue(report.blank_edge_outside_paper)
                with self.assertRaisesRegex(ValueError, "подтверждение"):
                    print_physical.print_to_printer(printer, layout, photo)
                self.assertFalse((Path(folder) / "sheet.pdf").exists())
                observed = {}
                original = print_physical.paint_print_layout

                def capture(painter, actual_layout, actual_photo):
                    transform = painter.worldTransform()
                    observed["scale"] = (transform.m11(), transform.m22())
                    observed["offset"] = (transform.dx(), transform.dy())
                    return original(painter, actual_layout, actual_photo)

                with patch.object(print_physical, "paint_print_layout", side_effect=capture):
                    selected = print_physical.print_to_printer(printer, layout, photo, blank_edge_confirmed=True)
                self.assertEqual(observed["scale"], (printer_ppi / image_ppi, printer_ppi / image_ppi))
                self.assertEqual(observed["offset"], (0.0, 0.0))
                self.assertEqual(selected.dpi_x, printer_ppi)
                raw = (Path(folder) / "sheet.pdf").read_bytes()
                self.assertTrue(raw.startswith(b"%PDF"))
                self.assertIn(b"/MediaBox", raw)
                stream = decoded_pdf_streams(raw)
                self.assertIn(b"355 0 0 -473 0 473 cm", stream)
                self.assertIn(b" Do", stream)
                if printer_ppi != image_ppi:
                    self.assertIn(f"{printer_ppi // image_ppi} 0 0 {printer_ppi // image_ppi} 0 0 cm".encode(), stream)

    def test_each_marker_style_matches_preview_png_jpeg_and_real_pdf(self):
        from print_layout import render_print_sheet
        from print_layout_ui import PrintSheetPreview

        size = calculate_export_size(100, 120, "px", 254)
        photo = QImage(100, 120, QImage.Format.Format_RGB32)
        photo.fill(QColor("red"))
        with tempfile.TemporaryDirectory() as folder:
            for style in ("ordinary", "lines", "crosses"):
                with self.subTest(style=style):
                    layout = calculate_print_layout(20, 25, size, rows=1, columns=1, mark_style=style)
                    marks = list(layout.crop_mark_rectangles())
                    self.assertTrue(marks)
                    png_path = Path(folder) / f"{style}.png"
                    jpg_path = Path(folder) / f"{style}.jpg"
                    self.assertTrue(render_print_sheet(layout, photo, image_format="png").save(str(png_path), "PNG"))
                    self.assertTrue(render_print_sheet(layout, photo, image_format="jpeg").save(str(jpg_path), "JPEG", 100))
                    png, jpeg = QImage(str(png_path)), QImage(str(jpg_path))
                    self.assertFalse(png.isNull())
                    self.assertFalse(jpeg.isNull())

                    preview = PrintSheetPreview()
                    try:
                        preview.resize(layout.sheet_size.width_px + 44, layout.sheet_size.height_px + 44)
                        preview.set_content(layout, photo)
                        preview.show()
                        self.app.processEvents()
                        frame_x, frame_y, scale, _, _ = preview._frame()
                        self.assertAlmostEqual(scale, 1.0)
                        screenshot = preview.grab().toImage()
                        device_ratio = screenshot.devicePixelRatio()

                        printer = print_physical.create_printer(layout)
                        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
                        printer.setResolution(254)
                        path = Path(folder) / f"{style}.pdf"
                        printer.setOutputFileName(str(path))
                        self.assertFalse(assess_print(layout, print_physical.printer_geometry(printer)).errors)
                        print_physical.print_to_printer(printer, layout, photo, blank_edge_confirmed=True)
                        stream = decoded_pdf_streams(path.read_bytes())
                        for mark in marks:
                            x, y = mark.x + mark.width // 2, mark.y + mark.height // 2
                            self.assertEqual(png.pixelColor(x, y), QColor("#404040"))
                            color = jpeg.pixelColor(x, y)
                            self.assertTrue(all(abs(channel - 64) <= 12
                                                for channel in (color.red(), color.green(), color.blue())))
                            preview_x = int((frame_x + (x + 0.5) * scale) * device_ratio)
                            preview_y = int((frame_y + (y + 0.5) * scale) * device_ratio)
                            self.assertEqual(screenshot.pixelColor(preview_x, preview_y), QColor("#404040"))
                            command = f"{mark.x} {mark.y} {mark.width} {mark.height} re".encode()
                            self.assertIn(command, stream)
                    finally:
                        preview.close()
                        preview.deleteLater()
                        self.app.processEvents()

    def test_landscape_printer_and_explicitly_rotated_photo_use_correct_geometry(self):
        size = calculate_export_size(355, 473, "px", 300)
        layout = calculate_print_layout(150, 100, size, columns=1, rows=1,
                                        rotate_photo=True, mark_style="crosses")
        photo = QImage(355, 473, QImage.Format.Format_RGB32)
        photo.fill(QColor("red"))
        printer = print_physical.create_printer(layout)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "landscape.pdf"
            printer.setOutputFileName(str(path))
            measured = print_physical.printer_geometry(printer)
            self.assertEqual((measured.page_width_mm, measured.page_height_mm), (150, 100))
            self.assertFalse(assess_print(layout, measured).errors)
            print_physical.print_to_printer(printer, layout, photo, blank_edge_confirmed=True)
            stream = decoded_pdf_streams(path.read_bytes())
            self.assertIn(b"473 0 0 -355 0 355 cm", stream)
            self.assertRegex(path.read_bytes(), rb"/MediaBox\s*\[0 0 425(?:\.0+)? 283(?:\.0+)?\]")

    def test_real_printer_page_layout_reports_minimum_hardware_margins(self):
        size = calculate_export_size(30, 40, "mm", 300)
        layout = calculate_print_layout(100, 150, size)
        printer = print_physical.create_printer(layout)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        with tempfile.TemporaryDirectory() as folder:
            printer.setOutputFileName(str(Path(folder) / "margins.pdf"))
            page = printer.pageLayout()
            page.setUnits(QPageLayout.Unit.Millimeter)
            page.setMinimumMargins(QMarginsF(2, 3, 4, 5))
            self.assertTrue(printer.setPageLayout(page))
            measured = print_physical.printer_geometry(printer)
            self.assertEqual((measured.left_mm, measured.top_mm, measured.right_mm, measured.bottom_mm),
                             (2, 3, 4, 5))
            self.assertTrue(any("непечатаемую область" in error
                                for error in assess_print(layout, measured).errors))

    def test_driver_paper_capabilities_are_checked_not_just_the_dialog_choice(self):
        from types import SimpleNamespace
        printer = SimpleNamespace(outputFormat=lambda: QPrinter.OutputFormat.NativeFormat,
                                  printerName=lambda: "test")
        a4 = QPageSize(QPageSize.PageSizeId.A4)
        info = SimpleNamespace(isNull=lambda: False, supportedPageSizes=lambda: [a4],
                               supportsCustomPageSizes=lambda: False)
        with patch("PySide6.QtPrintSupport.QPrinterInfo.printerInfo", return_value=info):
            self.assertEqual(print_physical._paper_support(printer, 210, 297), "yes")
            self.assertEqual(print_physical._paper_support(printer, 100, 150), "no")
            info.supportsCustomPageSizes = lambda: True
            info.minimumPhysicalPageSize = lambda: QPageSize(QSizeF(80, 100), QPageSize.Unit.Millimeter)
            info.maximumPhysicalPageSize = lambda: QPageSize(QSizeF(210, 297), QPageSize.Unit.Millimeter)
            self.assertEqual(print_physical._paper_support(printer, 100, 150), "yes")
            self.assertEqual(print_physical._paper_support(printer, 50, 60), "no")

    def test_real_pdf_prints_selected_block_only_at_original_coordinates(self):
        with tempfile.TemporaryDirectory() as folder:
            size = calculate_export_size(30, 40, "mm", 300)
            layout = calculate_print_layout(100, 150, size)
            selected = selected_block(layout, {(0, 0), (2, 1)})
            photo = QImage(size.width_px, size.height_px, QImage.Format.Format_RGB32)
            photo.fill(QColor("red"))
            printer = print_physical.create_printer(selected)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            path = Path(folder) / "block.pdf"
            printer.setOutputFileName(str(path))
            print_physical.print_to_printer(printer, selected, photo, blank_edge_confirmed=True)
            stream = decoded_pdf_streams(path.read_bytes())
            self.assertEqual(len(re.findall(rb"/Im\d+\s+Do", stream)), 2)
            for row, col in ((0, 0), (2, 1)):
                rect = layout.photo_rect(row, col)
                self.assertIn(f"1 0 0 1 {rect.x} {rect.y} cm".encode(), stream)
            omitted = layout.photo_rect(1, 0)
            self.assertNotIn(f"1 0 0 1 {omitted.x} {omitted.y} cm".encode(), stream)


if __name__ == "__main__":
    unittest.main()
