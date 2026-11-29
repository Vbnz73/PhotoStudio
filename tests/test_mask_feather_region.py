"""Regional feather updates must match the existing full-resolution path."""
import unittest

try:
    import cv2
    import numpy as np
    from mask_feather import MaskFeather
except ImportError as error:
    DEPENDENCY_ERROR = str(error)
else:
    DEPENDENCY_ERROR = None


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR)
class FeatherRegionTests(unittest.TestCase):
    def test_region_matches_full_feather_before_and_after_edits(self):
        rng = np.random.default_rng(90817)
        for height, width in ((1, 31), (45, 67), (233, 311), (621, 811)):
            protected = np.zeros((height, width), dtype=np.uint8)
            protected[max(0, height - 30):, :min(30, width)] = 255
            base = (rng.integers(0, 2, (height, width), dtype=np.uint8) * 255)
            base[:, width // 3:2 * width // 3] = 127
            base = np.maximum(base, protected)
            for border in (0, 1, 50, 100):
                mask = base.copy()
                feather = MaskFeather()
                before = feather.apply(mask, border, protected)
                for x, y, rw, rh in ((0, 0, 12, 8), (width // 3, height // 3, 23, 17),
                                     (max(0, width - 13), max(0, height - 11), 13, 11)):
                    x1, y1 = min(width, x + rw), min(height, y + rh)
                    mask[y:y1, x:x1] = 255 - mask[y:y1, x:x1]
                    np.maximum(mask, protected, out=mask)
                    dirty = feather.update_region(mask, (x, y, x1 - x, y1 - y), protected)
                    dx, dy, dw, dh = dirty
                    before[dy:dy + dh, dx:dx + dw] = feather.apply_region(mask, border, dirty, protected)
                    expected = feather.apply(mask, border, protected)
                    with self.subTest(shape=(height, width), border=border, rect=(x, y, rw, rh)):
                        np.testing.assert_array_equal(before, expected)

    def test_arbitrary_rect_is_exact_and_clipped(self):
        rng = np.random.default_rng(6019)
        mask = (rng.integers(0, 2, (103, 147), dtype=np.uint8) * 255)
        feather = MaskFeather(max_width_fraction=0.06)
        full = feather.apply(mask, 70)
        for rect in ((0, 0, 147, 103), (-5, -8, 40, 50), (30, 15, 51, 41), (140, 100, 30, 20)):
            x0, y0, x1, y1 = feather._clip_rect(rect, 147, 103)
            with self.subTest(rect=rect):
                np.testing.assert_array_equal(feather.apply_region(mask, 70, rect), full[y0:y1, x0:x1])
