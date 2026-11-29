"""Pixel geometry and rendering tests for print-sheet preparation."""

import math
import random
import unittest
from decimal import Decimal
from fractions import Fraction
from unittest.mock import patch

from photo_export import ExportSize, calculate_export_size, dpi_to_dots_per_meter
import print_layout
from print_layout import calculate_print_layout


class PrintLayoutGeometryTests(unittest.TestCase):
    def setUp(self):
        self.photo = calculate_export_size(30, 40, "mm", 300)

    def test_requested_3x4_example_and_no_photo_rotation(self):
        self.assertEqual((self.photo.width_px, self.photo.height_px), (355, 473))
        portrait = calculate_print_layout(100, 150, self.photo)
        landscape = calculate_print_layout(150, 100, self.photo)
        self.assertEqual((portrait.sheet_size.width_px, portrait.sheet_size.height_px), (1182, 1772))
        self.assertEqual((landscape.sheet_size.width_px, landscape.sheet_size.height_px), (1772, 1182))
        self.assertEqual((portrait.columns, portrait.rows, portrait.count), (2, 3, 6))
        self.assertEqual((landscape.columns, landscape.rows, landscape.count), (4, 2, 8))
        for layout in (portrait, landscape):
            self.assertEqual((layout.left_px, layout.right_px, layout.top_px, layout.bottom_px),
                             (36, 36, 36, 36))
            self.assertEqual((layout.gap_x_px, layout.gap_y_px), (24, 24))
            self.assertTrue(all((rect.width, rect.height) == (355, 473)
                                for rect in layout.photo_rectangles()))
            self.assertFalse(layout.crop_marks_incomplete)

    def test_a4_and_manual_grid_are_centered_in_asymmetric_available_area(self):
        maximum = calculate_print_layout(210, 297, self.photo,
                                         left_mm=4, right_mm=7, top_mm=2, bottom_mm=5,
                                         gap_x_mm=1, gap_y_mm=Decimal("2.5"))
        self.assertEqual((maximum.columns, maximum.rows, maximum.count), (6, 6, 36))
        layout = calculate_print_layout(210, 297, self.photo,
                                        left_mm=4, right_mm=7, top_mm=2, bottom_mm=5,
                                        gap_x_mm=1, gap_y_mm=Decimal("2.5"),
                                        columns=3, rows=2)
        self.assertEqual((layout.max_columns, layout.max_rows), (6, 6))
        self.assertEqual(layout.count, 6)
        left_space = layout.origin_x - layout.left_px
        right_space = (layout.sheet_size.width_px - layout.right_px -
                       layout.origin_x - layout.grid_width)
        top_space = layout.origin_y - layout.top_px
        bottom_space = (layout.sheet_size.height_px - layout.bottom_px -
                        layout.origin_y - layout.grid_height)
        self.assertIn(right_space - left_space, (0, 1))
        self.assertIn(bottom_space - top_space, (0, 1))
        first, second = layout.photo_rect(0, 0), layout.photo_rect(0, 1)
        lower = layout.photo_rect(1, 0)
        self.assertEqual(second.x - first.right, layout.gap_x_px)
        self.assertEqual(lower.y - first.bottom, layout.gap_y_px)
        with self.assertRaises(IndexError):
            layout.photo_rect(2, 0)

    def test_ceil_changes_exact_fit_at_different_ppi_without_adjusting_ppi(self):
        at_254 = calculate_export_size(30, 40, "mm", 254)
        # 3*300 + 2*20 + 2*30 == 1000 pixels exactly at 254 PPI.
        self.assertEqual(calculate_print_layout(100, 150, at_254).count, 9)
        at_300 = calculate_print_layout(100, 150, self.photo)
        self.assertEqual(at_300.count, 6)
        # Merely changing PPI retains the photo's 355 × 473 pixels.
        ppi_only = calculate_export_size(355, 473, "px", 600)
        layout = calculate_print_layout(100, 150, ppi_only)
        self.assertEqual((layout.columns, layout.rows, layout.count), (5, 6, 30))
        self.assertEqual((layout.photo_size.width_px, layout.photo_size.height_px), (355, 473))
        recalculated = calculate_export_size(30, 40, "mm", 600)
        self.assertEqual((recalculated.width_px, recalculated.height_px), (709, 945))
        self.assertEqual(calculate_print_layout(100, 150, recalculated).count, 6)
        self.assertEqual(layout.sheet_size.dpi, 600)

    def test_zero_and_tiny_margins_and_gaps(self):
        photo = calculate_export_size(10, 10, "px", 254)
        exact = calculate_print_layout(2, 2, photo, top_mm=0, bottom_mm=0,
                                       left_mm=0, right_mm=0, gap_x_mm=0, gap_y_mm=0)
        self.assertEqual((exact.columns, exact.rows, exact.count), (2, 2, 4))
        self.assertEqual((exact.left_px, exact.gap_x_px), (0, 0))
        self.assertTrue(exact.crop_marks_incomplete)
        self.assertEqual(list(exact.crop_mark_rectangles()), [])
        tiny = calculate_print_layout(5, 5, photo, top_mm=Decimal("0.00001"),
                                      bottom_mm=0, left_mm=0, right_mm=0,
                                      gap_x_mm=Decimal("0.00001"), gap_y_mm=0)
        self.assertEqual((tiny.top_px, tiny.bottom_px, tiny.gap_x_px, tiny.gap_y_px),
                         (1, 0, 1, 0))
        hidden = calculate_print_layout(2, 2, photo, top_mm=0, bottom_mm=0,
                                       left_mm=0, right_mm=0, gap_x_mm=0, gap_y_mm=0,
                                       show_crop_marks=False)
        self.assertFalse(hidden.crop_marks_incomplete)
        self.assertEqual(list(hidden.crop_mark_rectangles()), [])

    def test_no_fit_and_invalid_values_do_not_shrink_photos(self):
        layout = calculate_print_layout(20, 25, self.photo)
        self.assertEqual((layout.columns, layout.rows, layout.count), (0, 0, 0))
        self.assertEqual(list(layout.photo_rectangles()), [])
        self.assertEqual(list(layout.crop_mark_rectangles()), [])
        for options in ({"rows": 1}, {"rows": 0, "columns": 1},
                        {"rows": True, "columns": 1}, {"rows": 1, "columns": 99},
                        {"rows": 1.0, "columns": 1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                calculate_print_layout(100, 150, self.photo, **options)
        for value in (-1, float("inf"), float("nan"), True, "3"):
            with self.subTest(margin=value), self.assertRaises(ValueError):
                calculate_print_layout(100, 150, self.photo, left_mm=value)
        with self.assertRaises(ValueError):
            calculate_print_layout(100, 0, self.photo)
        with self.assertRaises(ValueError):
            calculate_print_layout(210, 297, calculate_export_size(1, 1, "px", 1200))
        invalid_size = ExportSize(355, 473, 300, 1)
        with self.assertRaises(ValueError):
            calculate_print_layout(100, 150, invalid_size)

    def test_unrotated_photo_that_does_not_fit_is_not_rotated_to_force_a_fit(self):
        photo = calculate_export_size(15, 25, "mm", 254)
        layout = calculate_print_layout(30, 20, photo, left_mm=0, right_mm=0,
                                        top_mm=0, bottom_mm=0, gap_x_mm=0, gap_y_mm=0)
        self.assertEqual(layout.count, 0)
        self.assertGreater(layout.photo_size.height_px, layout.sheet_size.height_px)
        # Rotating the photo would fit, but is deliberately not done.
        self.assertLessEqual(layout.photo_size.height_px, layout.sheet_size.width_px)
        self.assertLessEqual(layout.photo_size.width_px, layout.sheet_size.height_px)

    def test_randomized_geometry_against_independent_integer_fit(self):
        rng = random.Random(81923)
        for _ in range(1000):
            dpi = rng.choice((72, 127, 254, 300, 600))
            photo_width, photo_height = rng.randint(1, 80), rng.randint(1, 80)
            photo = calculate_export_size(photo_width, photo_height, "px", dpi)
            width, height = rng.randint(5, 30), rng.randint(5, 30)
            fields = [Decimal(rng.randrange(0, 21)) / 10 for _ in range(6)]
            layout = calculate_print_layout(width, height, photo, left_mm=fields[0],
                                            right_mm=fields[1], top_mm=fields[2],
                                            bottom_mm=fields[3], gap_x_mm=fields[4],
                                            gap_y_mm=fields[5])
            def pixels(mm):
                return math.ceil(Fraction(mm) * dpi * Fraction(5, 127))
            sheet_width, sheet_height = pixels(width), pixels(height)
            left, right, top, bottom, gap_x, gap_y = map(pixels, fields)
            self.assertEqual((layout.sheet_size.width_px, layout.sheet_size.height_px),
                             (sheet_width, sheet_height))
            self.assertEqual((layout.left_px, layout.right_px, layout.top_px,
                              layout.bottom_px, layout.gap_x_px, layout.gap_y_px),
                             (left, right, top, bottom, gap_x, gap_y))
            def fitting_count(available, side, gap):
                count, occupied = 0, 0
                while occupied + side + (gap if count else 0) <= available:
                    occupied += side + (gap if count else 0)
                    count += 1
                return count
            max_cols = fitting_count(sheet_width - left - right, photo_width, gap_x)
            max_rows = fitting_count(sheet_height - top - bottom, photo_height, gap_y)
            self.assertEqual((layout.max_columns, layout.max_rows), (max_cols, max_rows))
            self.assertEqual(layout.count, max_cols * max_rows)
            if layout.count:
                extra_x = sheet_width - left - right - layout.grid_width
                extra_y = sheet_height - top - bottom - layout.grid_height
                self.assertEqual(layout.origin_x, left + extra_x // 2)
                self.assertEqual(layout.origin_y, top + extra_y // 2)
                self.assertEqual((layout.photo_rect(0, 0).width, layout.photo_rect(0, 0).height),
                                 (photo_width, photo_height))

    def test_marks_indicate_exclusive_right_and_bottom_cut_boundaries(self):
        photo = calculate_export_size(20, 30, "px", 254)
        layout = calculate_print_layout(20, 20, photo, columns=1, rows=1)
        rect = layout.photo_rect(0, 0)
        marks = list(layout.crop_mark_rectangles())
        # At 254 PPI each mark is exactly one pixel thick.
        vertical = [mark for mark in marks if mark.width == 1]
        horizontal = [mark for mark in marks if mark.height == 1]
        self.assertEqual({mark.x for mark in vertical}, {rect.x, rect.right})
        self.assertEqual({mark.y for mark in horizontal}, {rect.y, rect.bottom})

    def test_thick_high_ppi_marks_do_not_cover_any_photo(self):
        photo = calculate_export_size(7, 9, "px", 65535)
        layout = calculate_print_layout(2, 2, photo, left_mm=0, right_mm=0,
                                        top_mm=0, bottom_mm=0, gap_x_mm=1, gap_y_mm=1)
        self.assertGreater(layout.mark_thickness_px, 1)
        marks = list(layout.crop_mark_rectangles())
        self.assertTrue(marks)
        for mark in marks:
            for rect in layout.photo_rectangles():
                self.assertFalse(mark.x < rect.right and rect.x < mark.right and
                                 mark.y < rect.bottom and rect.y < mark.bottom)

    def test_marks_never_overlap_any_photo_and_are_inside_sheet(self):
        rng = random.Random(12345)
        photo = calculate_export_size(7, 9, "px", 254)
        for _ in range(100):
            fields = [Decimal(rng.randrange(0, 15)) / 10 for _ in range(6)]
            layout = calculate_print_layout(
                5, 6, photo, left_mm=fields[0], right_mm=fields[1],
                top_mm=fields[2], bottom_mm=fields[3], gap_x_mm=fields[4], gap_y_mm=fields[5],
            )
            rectangles = list(layout.photo_rectangles())
            for mark in layout.crop_mark_rectangles():
                self.assertTrue(0 <= mark.x < mark.right <= layout.sheet_size.width_px)
                self.assertTrue(0 <= mark.y < mark.bottom <= layout.sheet_size.height_px)
                for rect in rectangles:
                    self.assertFalse(mark.x < rect.right and rect.x < mark.right and
                                     mark.y < rect.bottom and rect.y < mark.bottom,
                                     (mark, rect, layout))


try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter
except ImportError as error:
    QT_ERROR = str(error)
else:
    QT_ERROR = None


@unittest.skipIf(QT_ERROR is not None, f"PySide6 недоступен: {QT_ERROR}")
class PrintLayoutRenderingTests(unittest.TestCase):
    def setUp(self):
        self.photo = QImage(5, 7, QImage.Format.Format_ARGB32)
        self.photo.fill(QColor("red"))
        self.photo.setPixelColor(0, 0, QColor("blue"))
        self.photo.setPixelColor(4, 6, QColor("lime"))
        self.photo.setPixelColor(1, 2, QColor(0, 0, 0, 0))
        self.photo.setPixelColor(2, 2, QColor("white"))
        self.photo.setPixelColor(3, 2, QColor(20, 40, 60, 128))
        self.size = calculate_export_size(5, 7, "px", 254)

    def test_real_sheet_has_exact_unrotated_copies_and_white_paper(self):
        layout = calculate_print_layout(6, 7, self.size, left_mm=0.3, right_mm=0.4,
                                        top_mm=0.2, bottom_mm=0.5,
                                        gap_x_mm=0.2, gap_y_mm=0.1,
                                        show_crop_marks=False)
        sheet = print_layout.render_print_sheet(layout, self.photo)
        self.assertEqual((sheet.width(), sheet.height()), (60, 70))
        self.assertEqual(sheet.dotsPerMeterX(), dpi_to_dots_per_meter(254))
        self.assertEqual(sheet.dotsPerMeterY(), dpi_to_dots_per_meter(254))
        self.assertTrue(sheet.hasAlphaChannel())
        self.assertEqual(sheet.pixelColor(0, 0), QColor("white"))
        for rect in layout.photo_rectangles():
            self.assertEqual(sheet.pixelColor(rect.x, rect.y), QColor("blue"))
            self.assertEqual(sheet.pixelColor(rect.right - 1, rect.bottom - 1), QColor("lime"))
            self.assertEqual(sheet.pixelColor(rect.x + 1, rect.y + 2).alpha(), 0)
            self.assertEqual(sheet.pixelColor(rect.x + 2, rect.y + 2), QColor("white"))
            self.assertEqual(sheet.pixelColor(rect.x + 3, rect.y + 2).alpha(), 128)
            self.assertEqual(sheet.pixelColor(rect.x + 3, rect.y + 3), QColor("red"))
        jpeg = print_layout.render_print_sheet(layout, self.photo, image_format="jpeg")
        self.assertFalse(jpeg.hasAlphaChannel())
        for rect in layout.photo_rectangles():
            self.assertEqual(jpeg.pixelColor(rect.x + 1, rect.y + 2), QColor("white"))
        self.assertEqual(self.photo.pixelColor(1, 2).alpha(), 0)

    def test_direct_and_tiled_rendering_are_pixel_identical(self):
        for dimensions in ((6, 7), (2, 7), (6, 2)):
            for image_format in ("png", "jpeg"):
                with self.subTest(dimensions=dimensions, image_format=image_format):
                    layout = calculate_print_layout(*dimensions, self.size, left_mm=0.1, right_mm=0.1,
                                                    top_mm=0.1, bottom_mm=0.1,
                                                    gap_x_mm=0.2, gap_y_mm=0.1)
                    with patch.object(print_layout, "_TILED_PAINT_THRESHOLD", 999999):
                        direct = print_layout.render_print_sheet(layout, self.photo, image_format=image_format)
                    with patch.object(print_layout, "_TILED_PAINT_THRESHOLD", 0):
                        tiled = print_layout.render_print_sheet(layout, self.photo, image_format=image_format)
                    self.assertEqual(direct, tiled)

    def test_marks_are_drawn_but_never_on_photo_and_can_be_disabled(self):
        layout = calculate_print_layout(6, 7, self.size, left_mm=0.5, right_mm=0.5,
                                        top_mm=0.5, bottom_mm=0.5,
                                        gap_x_mm=0.9, gap_y_mm=0.9)
        sheet = print_layout.render_print_sheet(layout, self.photo)
        marks = list(layout.crop_mark_rectangles())
        self.assertGreater(len(marks), 0)
        for mark in marks:
            self.assertEqual(sheet.pixelColor(mark.x, mark.y), QColor("#404040"))
        for rect in layout.photo_rectangles():
            self.assertEqual(sheet.pixelColor(rect.x, rect.y), QColor("blue"))
            self.assertEqual(sheet.pixelColor(rect.right - 1, rect.bottom - 1), QColor("lime"))
        no_marks = calculate_print_layout(6, 7, self.size, left_mm=0.5, right_mm=0.5,
                                          top_mm=0.5, bottom_mm=0.5,
                                          gap_x_mm=0.9, gap_y_mm=0.9,
                                          show_crop_marks=False)
        clean = print_layout.render_print_sheet(no_marks, self.photo)
        for mark in marks:
            self.assertEqual(clean.pixelColor(mark.x, mark.y), QColor("white"))

    def test_batched_mark_rectangles_equal_naive_per_rectangle_painting(self):
        for dpi in (72, 254, 300, 600):
            size = calculate_export_size(self.photo.width(), self.photo.height(), "px", dpi)
            layout = calculate_print_layout(20, 25, size, gap_x_mm=2, gap_y_mm=2,
                                            columns=1, rows=1)
            actual = print_layout.render_print_sheet(layout, self.photo)
            reference = QImage(actual.size(), QImage.Format.Format_ARGB32_Premultiplied)
            reference.fill(QColor("white"))
            painter = QPainter(reference)
            try:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                for rect in layout.photo_rectangles():
                    painter.drawImage(rect.x, rect.y, self.photo)
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                for mark in layout.crop_mark_rectangles():
                    painter.fillRect(mark.x, mark.y, mark.width, mark.height, QColor("#404040"))
            finally:
                painter.end()
            self.assertEqual(bytes(actual.constBits()), bytes(reference.constBits()))

    def test_large_number_of_copies_and_marks_uses_bounded_batches(self):
        size = calculate_export_size(1, 1, "px", 254)
        layout = calculate_print_layout(100, 150, size, gap_x_mm=1, gap_y_mm=1)
        self.assertGreater(layout.count, 1000)
        self.assertGreater(len(list(layout.crop_mark_rectangles())), 50000)
        photo = QImage(1, 1, QImage.Format.Format_RGB32)
        photo.fill(QColor("red"))
        sheet = print_layout.render_print_sheet(layout, photo)
        for row, column in ((0, 0), (layout.rows // 2, layout.columns // 2),
                            (layout.rows - 1, layout.columns - 1)):
            rect = layout.photo_rect(row, column)
            self.assertEqual(sheet.pixelColor(rect.x, rect.y), QColor("red"))
        self.assertEqual(sheet.pixelColor(0, 0), QColor("white"))

    def test_validation_occurs_before_or_during_render(self):
        empty = calculate_print_layout(0.2, 0.2, self.size)
        with self.assertRaises(ValueError):
            print_layout.render_print_sheet(empty, self.photo)
        layout = calculate_print_layout(6, 7, self.size)
        with self.assertRaises(ValueError):
            print_layout.render_print_sheet(layout, QImage(1, 1, QImage.Format.Format_RGB32))
        with self.assertRaises(ValueError):
            print_layout.paint_print_layout(QPainter(), layout, self.photo)


if __name__ == "__main__":
    unittest.main()
