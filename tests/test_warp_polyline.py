"""Polyline warp invariants and optional GEGL bridge integration checks."""
from __future__ import annotations
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    import numpy as np
    from PySide6.QtGui import QImage
    from develop_engine import qimage_to_rgba, rgba_to_qimage
    import warp_engine
    from warp_engine import WarpEngine
    import gegl_warp_backend as gegl
    AVAILABLE = True
except Exception as exc:  # Qt/NumPy are installation dependencies, absent in some CI images.
    AVAILABLE = False
    DEPENDENCY = str(exc)
else:
    DEPENDENCY = ""


def gradient(w=96, h=72, alpha=True):
    y, x = np.mgrid[:h, :w]
    pixels = np.empty((h, w, 4), np.uint8)
    pixels[..., 0] = x * 255 // max(w - 1, 1)
    pixels[..., 1] = y * 255 // max(h - 1, 1)
    pixels[..., 2] = 90
    pixels[..., 3] = 173 if alpha else 255
    return rgba_to_qimage(pixels)


@unittest.skipUnless(AVAILABLE, "Requires Qt and NumPy: " + (DEPENDENCY if not AVAILABLE else ""))
class PolylineWarpTests(unittest.TestCase):
    def test_different_event_subdivision_same_geometric_path_is_equal(self):
        image = gradient()
        a = {"strokes": [{"points": [[18, 30], [66, 30]], "radius": 18, "strength": 20}], "protection": []}
        b = {"strokes": [{"points": [[18, 30], [27, 30], [39, 30], [54, 30], [66, 30]], "radius": 18, "strength": 20}], "protection": []}
        np.testing.assert_array_equal(qimage_to_rgba(WarpEngine.apply(image, a)),
                                      qimage_to_rgba(WarpEngine.apply(image, b)))

    def test_positive_and_negative_strength_reverse_direction(self):
        yy, xx = np.mgrid[:72, :96].astype(np.float32)
        forward = {"strokes": [{"points": [[20, 30], [65, 30]], "radius": 20, "strength": 18}], "protection": []}
        backward = {"strokes": [{"points": [[20, 30], [65, 30]], "radius": 20, "strength": -18}], "protection": []}
        fx, fy = warp_engine.warp_displacement(xx, yy, forward)
        bx, by = warp_engine.warp_displacement(xx, yy, backward)
        self.assertGreater(float(fx[30, 42]), 0)
        self.assertLess(float(bx[30, 42]), 0)
        self.assertAlmostEqual(float(fy[30, 42]), 0.0, places=5)
        self.assertAlmostEqual(float(by[30, 42]), 0.0, places=5)

    def test_protection_cancels_displacement_and_alpha_survives(self):
        image = gradient()
        recipe = {"strokes": [{"points": [[15, 34], [78, 34]], "radius": 22, "strength": 20}],
                  "protection": [{"x": 46, "y": 34, "radius": 8}]}
        dx, dy = warp_engine.warp_displacement(np.array([[46]], np.float32),
                                               np.array([[34]], np.float32), recipe)
        self.assertEqual(float(dx[0, 0]), 0.0)
        self.assertEqual(float(dy[0, 0]), 0.0)
        output = qimage_to_rgba(WarpEngine.apply(image, recipe))
        self.assertTrue(np.all(output[..., 3] == 173))

    def test_no_strokes_is_exact_identity(self):
        image = gradient()
        out = WarpEngine.apply(image, {"strokes": [], "protection": []})
        np.testing.assert_array_equal(qimage_to_rgba(out), qimage_to_rgba(image))

    def test_old_segment_recipe_remains_legacy_compatible(self):
        image = gradient()
        old = {"strokes": [{"x0": 18, "y0": 30, "x1": 66, "y1": 30,
                             "radius": 18, "strength": 12}], "protection": []}
        out = WarpEngine.apply(image, old)
        self.assertEqual(out.size(), image.size())
        self.assertFalse(np.array_equal(qimage_to_rgba(out), qimage_to_rgba(image)))

    def test_legacy_records_are_never_auto_migrated_to_gegl(self):
        image = gradient()
        old = {"strokes": [{"x0": 18, "y0": 30, "x1": 66, "y1": 30,
                             "radius": 18, "strength": 12}], "protection": []}
        with patch.dict(os.environ, {"PHOTOSTUDIO_WARP_BACKEND": "gegl"}), \
             patch.object(gegl, "process_rgba", side_effect=AssertionError("must not route old recipes")):
            routed = qimage_to_rgba(WarpEngine.apply(image, old))
        legacy = qimage_to_rgba(WarpEngine.apply(image, old))
        np.testing.assert_array_equal(routed, legacy)

    def test_missing_dll_falls_back_to_cpu_backend(self):
        image = gradient()
        recipe = {"strokes": [{"points": [[18, 30], [66, 30]], "radius": 18, "strength": 12}],
                  "protection": []}
        with patch.dict(os.environ, {"PHOTOSTUDIO_WARP_BACKEND": "gegl"}), \
             patch.object(gegl, "_load_library", return_value=None), \
             patch.object(gegl, "_load_error", "DLL missing"):
            warp_engine._gegl_fallback_logged = True
            result = WarpEngine.apply(image, recipe)
        self.assertEqual(result.size(), image.size())
        self.assertFalse(np.array_equal(qimage_to_rgba(result), qimage_to_rgba(image)))

    def test_gegl_collinear_event_subdivision_is_comparable(self):
        available, why = gegl.availability()
        if not available:
            self.skipTest("Native GEGL v2 bridge unavailable: " + why)
        source = qimage_to_rgba(gradient())
        common = {"radius": 18.0, "strength": 18.0}
        one = {"strokes": [{**common, "points": [[18, 30], [66, 30]]}], "protection": []}
        many = {"strokes": [{**common, "points": [[18, 30], [27, 30], [39, 30], [54, 30], [66, 30]]}], "protection": []}
        image_a, field_a = gegl.process_rgba(source, one)
        image_b, field_b = gegl.process_rgba(source, many)
        np.testing.assert_allclose(field_a, field_b, rtol=0.0, atol=1e-4)
        np.testing.assert_allclose(image_a, image_b, rtol=0.0, atol=1)

    def test_gegl_field_matches_rendered_coordinate_ramp(self):
        available, why = gegl.availability()
        if not available:
            self.skipTest("Native GEGL v2 bridge unavailable: " + why)
        h, w = 72, 96
        y, x = np.mgrid[:h, :w]
        carrier = np.zeros((h, w, 4), np.uint8)
        carrier[..., 0] = x * 255 // (w - 1)
        carrier[..., 1] = y * 255 // (h - 1)
        carrier[..., 3] = 255
        recipe = {"strokes": [{"points": [[18, 30], [66, 30]], "radius": 18, "strength": 18}],
                  "protection": []}
        image, field = gegl.process_rgba(carrier, recipe)
        identity, zero_field = gegl.process_rgba(carrier, {"strokes": [], "protection": []})
        np.testing.assert_array_equal(identity, carrier)
        self.assertTrue(np.all(zero_field == 0.0))
        # The bridge contract says field = source coordinate - output coordinate.
        # For an encoded ramp, rendered RGB therefore follows output+field.
        px, py = 42, 30
        expected_x = (px + float(field[py, px, 0])) * 255 / (w - 1)
        expected_y = (py + float(field[py, px, 1])) * 255 / (h - 1)
        self.assertLessEqual(abs(float(image[py, px, 0]) - expected_x), 2.0)
        self.assertLessEqual(abs(float(image[py, px, 1]) - expected_y), 2.0)

    def test_gegl_direction_protection_alpha_and_legacy_coordinate_route(self):
        available, why = gegl.availability()
        if not available:
            self.skipTest("Native GEGL v2 bridge unavailable: " + why)
        image = gradient()
        recipe = {"strokes": [{"points": [[14, 30], [78, 30]], "radius": 22, "strength": 15}],
                  "protection": [{"x": 46, "y": 30, "radius": 8}]}
        source = qimage_to_rgba(image)
        rgba, field = gegl.process_rgba(source, recipe)
        reverse = {"strokes": [{"points": [[14, 30], [78, 30]], "radius": 22, "strength": -15}],
                   "protection": recipe["protection"]}
        _reverse_rgba, reverse_field = gegl.process_rgba(source, reverse)
        # gegl:warp records previous minus current path position; map-relative
        # adds that negative horizontal delta to the source sample coordinate.
        self.assertLess(float(field[30, 26, 0]), 0.0)
        self.assertGreater(float(reverse_field[30, 26, 0]), 0.0)
        self.assertEqual(float(field[30, 46, 0]), 0.0)
        self.assertTrue(np.all(rgba[..., 3] == 173))
        with patch.dict(os.environ, {"PHOTOSTUDIO_WARP_BACKEND": "gegl"}):
            x, y, moved = warp_engine.warp_source_coords(
                np.array([26.0, 46.0], np.float32), np.array([30.0, 30.0], np.float32),
                recipe, image.width(), image.height())
        self.assertTrue(bool(moved[0]))
        self.assertAlmostEqual(float(x[0]), 26.0 + float(field[30, 26, 0]), places=4)
        self.assertAlmostEqual(float(x[1]), 46.0, places=4)
        self.assertAlmostEqual(float(y[0]), 30.0, places=4)
        self.assertAlmostEqual(float(y[1]), 30.0 + float(field[30, 46, 1]), places=4)


if __name__ == "__main__":
    unittest.main()
