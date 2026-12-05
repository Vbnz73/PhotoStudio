"""Brush size and cursor support use the same full-resolution raster geometry."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    import cv2
    import numpy as np
    from brush_geometry import brush_geometry, brush_outline_segments
    from test_background_brush import original_footprint
except ImportError as error:
    DEPENDENCY_ERROR = str(error)
else:
    DEPENDENCY_ERROR = None


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR)
class BrushGeometryTests(unittest.TestCase):
    def test_outline_bounds_equal_original_soft_and_hard_stamps(self):
        cases = [(782, 1106, 1, 0), (782, 1106, 30, 50),
                 (782, 1106, 200, 100), (3648, 2432, 30, 0),
                 (3648, 2432, 200, 50), (5472, 3648, 30, 50),
                 (5472, 3648, 200, 100)]
        for width, height, size, softness in cases:
            diameter, support = brush_geometry(width, height, size, softness)
            radius = diameter // 2
            sigma = radius * softness / 100.0
            pad = radius + int(np.ceil(3 * sigma)) + 5
            shape = (2 * pad + 1, 2 * pad + 1)
            stamp = original_footprint(shape, None, (pad, pad), diameter, softness)
            x, y, w, h = cv2.boundingRect(stamp)
            with self.subTest(width=width, height=height, size=size, softness=softness):
                self.assertEqual((x, y, w, h),
                                 (pad - support, pad - support, 2 * support + 1, 2 * support + 1))

    def test_outline_follows_every_pixel_cell_not_just_a_circular_bounding_box(self):
        for diameter, softness in ((2, 0), (60, 50), (152, 100), (304, 100)):
            radius = diameter // 2
            sigma = radius * softness / 100.0
            center = radius + int(np.ceil(3 * sigma)) + 5
            stamp = original_footprint((2 * center + 1, 2 * center + 1),
                                       None, (center, center), diameter, softness)
            bitmap = stamp > 0
            padded = np.pad(bitmap, 1)
            expected = set()
            for dy, dx, (x0, y0, x1, y1) in (
                (-1, 0, (0, 0, 1, 0)), (0, 1, (1, 0, 1, 1)),
                (1, 0, (1, 1, 0, 1)), (0, -1, (0, 1, 0, 0)),
            ):
                ys, xs = np.nonzero(bitmap & ~padded[
                    1 + dy:1 + dy + bitmap.shape[0], 1 + dx:1 + dx + bitmap.shape[1]
                ])
                expected.update(zip(xs - center + x0, ys - center + y0,
                                    xs - center + x1, ys - center + y1))
            actual = {tuple(segment) for segment in brush_outline_segments(diameter, softness)}
            with self.subTest(diameter=diameter, softness=softness):
                self.assertEqual(actual, expected)

    def test_relative_size_tracks_photo_and_softness_not_source_pixels(self):
        # Same short-side ratio even though the files have very different
        # resolution; the small error is full-resolution pixel quantization.
        for size, softness in ((30, 0), (30, 50), (100, 25), (200, 100)):
            ratios = []
            for width, height in ((782, 1106), (3648, 2432), (5472, 3648)):
                _, support = brush_geometry(width, height, size, softness)
                ratios.append((support * 2 + 1) / min(width, height))
            with self.subTest(size=size, softness=softness):
                self.assertLess(max(ratios) - min(ratios), 0.008)
        small = brush_geometry(782, 1106, 200, 50)[1]
        large = brush_geometry(5472, 3648, 200, 50)[1]
        self.assertGreater(large, small * 4)
