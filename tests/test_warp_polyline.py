"""GEGL-only warp integration and failure-path tests."""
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
    from warp_engine import WarpBackendError, WarpEngine
    import gegl_warp_backend as gegl
    AVAILABLE = True
except Exception as exc:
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


def require_native(test):
    def wrapped(self, *args, **kwargs):
        available, detail = gegl.availability()
        if not available:
            self.skipTest("Native GEGL ABI v2 runtime unavailable: " + detail)
        return test(self, *args, **kwargs)
    return wrapped


@unittest.skipUnless(AVAILABLE, "Requires Qt and NumPy: " + (DEPENDENCY if not AVAILABLE else ""))
class GeglWarpIntegrationTests(unittest.TestCase):
    @require_native
    def test_single_and_sequential_strokes_and_neutral_identity(self):
        source = qimage_to_rgba(gradient())
        first = {"strokes": [{"points": [[18, 30], [66, 30]],
                              "radius": 18, "strength": 18}], "protection": []}
        second_stroke = {"points": [[20, 50], [65, 48]], "radius": 15, "strength": -12}
        single, _ = gegl.process_rgba(source, first)
        multiple, _ = gegl.process_rgba(source, {
            "strokes": first["strokes"] + [second_stroke], "protection": []})
        neutral, neutral_field = gegl.process_rgba(source, {"strokes": [], "protection": []})
        self.assertFalse(np.array_equal(single, source))
        self.assertFalse(np.array_equal(multiple, single))
        np.testing.assert_array_equal(neutral, source)
        self.assertTrue(np.all(neutral_field == 0.0))

    @require_native
    def test_reverse_direction_protection_alpha_and_shared_coordinate_field(self):
        source = qimage_to_rgba(gradient())
        forward_recipe = {
            "strokes": [{"points": [[14, 30], [78, 30]], "radius": 22, "strength": 15}],
            "protection": [{"x": 46, "y": 30, "radius": 8}],
        }
        reverse_recipe = {
            "strokes": [{"points": [[14, 30], [78, 30]], "radius": 22, "strength": -15}],
            "protection": forward_recipe["protection"],
        }
        result, field = gegl.process_rgba(source, forward_recipe)
        _, reverse_field = gegl.process_rgba(source, reverse_recipe)
        self.assertLess(float(field[30, 26, 0]), 0.0)
        self.assertGreater(float(reverse_field[30, 26, 0]), 0.0)
        np.testing.assert_array_equal(field[30, 46], np.zeros(2, dtype=np.float32))
        self.assertTrue(np.all(result[..., 3] == 173))

        # warp_source_coords samples this same cached ABI field, bilinearly.
        x, y, moved = warp_engine.warp_source_coords(
            np.array([26.0, 46.0], np.float32), np.array([30.0, 30.0], np.float32),
            forward_recipe, source.shape[1], source.shape[0])
        self.assertTrue(bool(moved[0]))
        self.assertAlmostEqual(float(x[0]), 26.0 + float(field[30, 26, 0]), places=4)
        self.assertAlmostEqual(float(y[0]), 30.0 + float(field[30, 26, 1]), places=4)
        self.assertFalse(bool(moved[1]))

    @require_native
    def test_collinear_event_subdivision_is_deterministic(self):
        source = qimage_to_rgba(gradient())
        common = {"radius": 18.0, "strength": 18.0}
        one = {"strokes": [{**common, "points": [[18, 30], [66, 30]]}], "protection": []}
        many = {"strokes": [{**common, "points": [[18, 30], [27, 30], [39, 30], [54, 30], [66, 30]]}], "protection": []}
        image_a, field_a = gegl.process_rgba(source, one)
        image_b, field_b = gegl.process_rgba(source, many)
        np.testing.assert_allclose(field_a, field_b, rtol=0.0, atol=1e-4)
        np.testing.assert_allclose(image_a, image_b, rtol=0.0, atol=1)

    def test_warp_engine_always_calls_gegl_and_has_no_backend_selector(self):
        image = gradient()
        source = qimage_to_rgba(image)
        recipe = {"strokes": [{"points": [[18, 30], [66, 30]],
                               "radius": 18, "strength": 12}], "protection": []}
        fake_field = np.zeros((*source.shape[:2], 2), dtype=np.float32)
        self.assertFalse(hasattr(warp_engine, "_gegl_selected"))
        with (
            patch.object(gegl, "availability", return_value=(True, "probe passed")),
            patch.object(gegl, "process_rgba", return_value=(source.copy(), fake_field)) as process,
        ):
            result = WarpEngine.apply(image, recipe)
        process.assert_called_once()
        self.assertEqual(result.size(), image.size())
        np.testing.assert_array_equal(qimage_to_rgba(result), source)

    def test_native_load_or_process_error_never_falls_back(self):
        image = gradient()
        recipe = {"strokes": [{"points": [[18, 30], [66, 30]],
                               "radius": 18, "strength": 12}], "protection": []}
        reported = []
        warp_engine.set_error_handler(reported.append)
        try:
            with patch.object(gegl, "availability", return_value=(False, "bridge DLL missing")), \
                 patch.object(gegl, "process_rgba", side_effect=AssertionError("must not run")):
                with self.assertRaisesRegex(WarpBackendError, "GEGL.*не выполнена"):
                    WarpEngine.apply(image, recipe)
            with patch.object(gegl, "availability", return_value=(True, "probe passed")), \
                 patch.object(gegl, "process_rgba", side_effect=RuntimeError("native status 3")):
                with self.assertRaisesRegex(WarpBackendError, "native status 3"):
                    WarpEngine.apply(image, recipe)
        finally:
            warp_engine.set_error_handler(None)
        self.assertEqual(len(reported), 2)
        self.assertIn("bridge DLL missing", reported[0])
        self.assertIn("native status 3", reported[1])

    def test_old_segment_recipes_are_rejected_instead_of_using_legacy(self):
        with self.assertRaisesRegex(ValueError, "ordered GEGL polyline"):
            gegl._validated_recipe({"strokes": [{
                "x0": 1, "y0": 2, "x1": 4, "y1": 2,
                "radius": 12, "strength": 20,
            }]})


if __name__ == "__main__":
    unittest.main()
