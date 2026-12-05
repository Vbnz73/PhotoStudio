"""Manual geometry, three marker styles, rotation and advertising on real rasters."""

import random
import unittest
from dataclasses import replace

from photo_export import calculate_export_size
from print_layout import (
    AdvertisingBlock, PixelRect, calculate_print_layout, layout_with_edits,
    selected_block,
)

try:
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
except ImportError as error:
    QT_ERROR = str(error)
else:
    QT_ERROR = None
    from print_layout import render_print_sheet


class ExtendedGeometryTests(unittest.TestCase):
    def setUp(self):
        self.size = calculate_export_size(100, 120, "px", 254)
        self.base = calculate_print_layout(30, 40, self.size, columns=2, rows=2,
                                           gap_x_mm=2, gap_y_mm=2)

    def test_all_styles_match_their_distinct_geometries(self):
        one = calculate_print_layout(20, 25, self.size, columns=1, rows=1)
        rect = one.photo_rect(0, 0)
        ordinary = list(one.crop_mark_rectangles())
        self.assertEqual(len(ordinary), 8)
        self.assertTrue(all(not mark.intersects(rect) for mark in ordinary))
        lines = calculate_print_layout(20, 25, self.size, columns=1, rows=1, mark_style="lines")
        outline = list(lines.crop_mark_rectangles())
        self.assertEqual(len(outline), 4)
        self.assertTrue(any(m.y == rect.y and m.width >= rect.width for m in outline))
        self.assertTrue(any(m.x == rect.right and m.height >= rect.height for m in outline))
        crosses = calculate_print_layout(20, 25, self.size, columns=1, rows=1, mark_style="crosses")
        arms = list(crosses.crop_mark_rectangles())
        self.assertEqual(len(arms), 8)
        self.assertTrue(any(m.intersects(rect) for m in arms))
        self.assertTrue(any(m.x < rect.x and m.right > rect.x and m.y == rect.y for m in arms))
        self.assertTrue(any(m.y < rect.y and m.bottom > rect.y and m.x == rect.x for m in arms))
        no_marks = calculate_print_layout(20, 25, self.size, columns=1, rows=1, mark_style="none")
        self.assertFalse(no_marks.show_crop_marks)
        self.assertFalse(list(no_marks.crop_mark_rectangles()))
        with self.assertRaises(ValueError):
            calculate_print_layout(20, 25, self.size, mark_style="other")

    def test_sparse_holes_free_positions_and_selected_block_keep_original_marks(self):
        base = self.base
        first = base.photo_rect(0, 0)
        manual = layout_with_edits(base, hidden={(0, 1)}, positions=[(0, 0, first.x, first.y + 20)])
        self.assertEqual(manual.count, 3)
        self.assertFalse(manual.occupied(0, 1))
        self.assertEqual(manual.photo_rect(0, 0).y, first.y + 20)
        self.assertFalse(manual.validation_errors)
        self.assertTrue(manual.can_place(0, 0, first.x + 10, first.y + 10))
        other = manual.photo_rect(1, 0)
        self.assertFalse(manual.can_place(0, 0, other.x, other.y))
        self.assertFalse(manual.can_place(0, 0, -1, 0))
        selected = selected_block(manual, {(0, 0), (1, 1)})
        self.assertEqual(selected.count, 2)
        self.assertEqual(list(selected.photo_rectangles()), [manual.photo_rect(0, 0), manual.photo_rect(1, 1)])
        expected_marks = []
        for row, col in ((0, 0), (1, 1)):
            expected_marks.extend(manual._marks_for_photo(row, col, manual.photo_rect(row, col)))
        self.assertEqual(list(selected.crop_mark_rectangles()), expected_marks)
        self.assertIsNone(selected.advertisement)
        with self.assertRaises(ValueError):
            selected_block(manual, {(0, 1)})

    def test_placements_are_retained_and_invalid_geometry_is_reported(self):
        base = self.base
        second = base.photo_rect(0, 1)
        outside = layout_with_edits(base, positions=[(0, 0, -1, 20)])
        self.assertIn("пределами рабочей области", outside.validation_errors[0])
        overlapping = layout_with_edits(base, positions=[(0, 0, second.x, second.y)])
        self.assertIn("перекрываются", overlapping.validation_errors[0])
        self.assertEqual(overlapping.photo_rect(0, 0), second)
        with self.assertRaises(ValueError):
            layout_with_edits(base, hidden={(99, 99)})
        with self.assertRaises(ValueError):
            layout_with_edits(base, positions=[(0, 0, 10, 20), (0, 0, 30, 40)])

    def test_prefix_plus_sparse_extra_represents_large_incomplete_grid(self):
        tiny = calculate_export_size(1, 1, "px", 254)
        full = calculate_print_layout(20, 20, tiny, left_mm=0, right_mm=0, top_mm=0,
                                      bottom_mm=0, gap_x_mm=0, gap_y_mm=0, show_crop_marks=False)
        self.assertEqual(full.count, 40000)
        partial = layout_with_edits(full, slot_limit=3, hidden={(0, 1)}, extra_slots={(100, 100)})
        self.assertEqual(partial.count, 3)
        self.assertEqual([(r, c) for r, c, _ in partial.photos()], [(0, 0), (0, 2), (100, 100)])
        self.assertTrue(partial.can_place(0, 0, 10, 10))
        self.assertFalse(partial.can_place(0, 0, 100, 100))

    def test_spatial_queries_match_naive_overlap_in_irregular_grids(self):
        rng = random.Random(643)
        for _ in range(160):
            base = self.base
            hidden = {(r, c) for r in range(base.rows) for c in range(base.columns) if rng.random() < .2}
            positions = [(0, 0, rng.randrange(0, 200), rng.randrange(0, 280))]
            limit = rng.randrange(base.columns * base.rows + 1)
            extras = {(1, 1)} if rng.random() < .5 else set()
            layout = layout_with_edits(base, hidden=hidden, positions=positions, slot_limit=limit, extra_slots=extras)
            area = PixelRect(rng.randrange(0, 300), rng.randrange(0, 400), rng.randrange(1, 80), rng.randrange(1, 80))
            actual = {(r, c, rect) for r, c, rect in layout.intersecting_photos(area)}
            expected = {(r, c, rect) for r, c, rect in layout.photos() if rect.intersects(area)}
            self.assertEqual(actual, expected)

    def test_content_bounds_equal_union_of_actual_photos_and_marks(self):
        for style in ("ordinary", "lines", "crosses", "none"):
            for rows in (1, 2, 3):
                for columns in (1, 2):
                    with self.subTest(style=style, rows=rows, columns=columns):
                        layout = calculate_print_layout(30, 50, self.size, rows=rows, columns=columns,
                                                        mark_style=style)
                        rects = list(layout.photo_rectangles()) + list(layout.crop_mark_rectangles())
                        x, y = min(r.x for r in rects), min(r.y for r in rects)
                        right, bottom = max(r.right for r in rects), max(r.bottom for r in rects)
                        self.assertEqual(layout.content_bounds(), PixelRect(x, y, right - x, bottom - y))


@unittest.skipIf(QT_ERROR is not None, f"PySide6 недоступен: {QT_ERROR}")
class ExtendedRenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_style_pixels_are_different_and_ordinary_does_not_cover_photo(self):
        photo = QImage(100, 120, QImage.Format.Format_RGB32)
        photo.fill(QColor("red"))
        size = calculate_export_size(100, 120, "px", 254)
        for style in ("ordinary", "lines", "crosses"):
            layout = calculate_print_layout(20, 25, size, columns=1, rows=1, mark_style=style)
            rect = layout.photo_rect(0, 0)
            image = render_print_sheet(layout, photo)
            with self.subTest(style=style):
                self.assertEqual(image.pixelColor(rect.x + 50, rect.y),
                                 QColor("#404040") if style == "lines" else QColor("red"))
                self.assertEqual(image.pixelColor(rect.x + 5, rect.y),
                                 QColor("#404040") if style in ("lines", "crosses") else QColor("red"))
                self.assertEqual(image.pixelColor(rect.x + 50, rect.y + 50), QColor("red"))
                if style == "ordinary":
                    self.assertEqual(image.pixelColor(rect.x, rect.y - 5), QColor("#404040"))

    def test_exact_clockwise_rotation_is_a_pixel_permutation_with_alpha(self):
        photo = QImage(3, 2, QImage.Format.Format_ARGB32)
        colors = [[QColor("red"), QColor("green"), QColor("blue")],
                  [QColor("yellow"), QColor(0, 0, 0, 0), QColor("magenta")]]
        for y, row in enumerate(colors):
            for x, color in enumerate(row):
                photo.setPixelColor(x, y, color)
        before = bytes(photo.constBits())
        size = calculate_export_size(3, 2, "px", 254)
        layout = calculate_print_layout(5, 5, size, columns=1, rows=1,
                                        left_mm=1, right_mm=1, top_mm=1, bottom_mm=1,
                                        rotate_photo=True, show_crop_marks=False)
        self.assertEqual((layout.photo_size.width_px, layout.photo_size.height_px), (2, 3))
        sheet = render_print_sheet(layout, photo)
        rect = layout.photo_rect(0, 0)
        for y, row in enumerate(colors):
            for x, color in enumerate(row):
                self.assertEqual(sheet.pixelColor(rect.x + (1 - y), rect.y + x), color)
        self.assertEqual(bytes(photo.constBits()), before)

    def test_advertising_logo_and_text_are_part_of_sheet_and_cannot_cover_photo(self):
        photo = QImage(50, 60, QImage.Format.Format_RGB32)
        photo.fill(QColor("red"))
        logo = QImage(10, 10, QImage.Format.Format_RGB32)
        logo.fill(QColor("blue"))
        data = QByteArray()
        buffer = QBuffer(data)
        self.assertTrue(buffer.open(QIODevice.OpenModeFlag.WriteOnly))
        self.assertTrue(logo.save(buffer, "PNG"))
        buffer.close()
        size = calculate_export_size(50, 60, "px", 254)
        base = calculate_print_layout(20, 25, size, columns=1, rows=1, show_crop_marks=False)
        ad = AdvertisingBlock(PixelRect(40, 150, 120, 50), "Фото", bytes(data), 10)
        layout = layout_with_edits(base, advertisement=ad)
        self.assertFalse(layout.validation_errors)
        output = render_print_sheet(layout, photo)
        self.assertEqual(output.pixelColor(60, 175), QColor("blue"))
        self.assertEqual(output.pixelColor(base.photo_rect(0, 0).x + 10,
                                           base.photo_rect(0, 0).y + 10), QColor("red"))
        overlap = layout_with_edits(base, advertisement=replace(ad, rect=base.photo_rect(0, 0)))
        self.assertTrue(overlap.validation_errors)
        with self.assertRaises(ValueError):
            render_print_sheet(overlap, photo)


if __name__ == "__main__":
    unittest.main()
