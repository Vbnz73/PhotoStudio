"""Locality and memory sanity checks for retouch and the GEGL-only warp."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    import numpy as np
    from PySide6.QtGui import QColor, QImage
    from layer_recipe import apply_retouch
    from develop_engine import rgba_to_qimage, qimage_to_rgba
    from warp_engine import WarpEngine
    import gegl_warp_backend as gegl
except Exception as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QImage = QColor = None
else:
    DEPENDENCY_ERROR = None


def solid(width, height, color=(120, 90, 70)):
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(*color))
    return image


def textured(width, height):
    yy, xx = np.mgrid[0:height, 0:width]
    pixels = np.zeros((height, width, 4), np.uint8)
    pixels[:, :, 0] = (xx * 3 + yy) % 256
    pixels[:, :, 1] = (yy * 5) % 256
    pixels[:, :, 2] = ((xx + yy) * 2) % 256
    pixels[:, :, 3] = 255
    return rgba_to_qimage(pixels)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class EngineLocalityTests(unittest.TestCase):
    def test_retouch_touches_only_stroke_region(self):
        image = textured(800, 600)
        result = apply_retouch(image, {"strokes": [{
            "x": 400, "y": 300, "radius": 40, "strength": 80}]})
        before, after = qimage_to_rgba(image), qimage_to_rgba(result)
        np.testing.assert_array_equal(before[:200], after[:200])
        np.testing.assert_array_equal(before[:, :250], after[:, :250])

    def test_warp_touches_only_gegl_stroke_bounds(self):
        available, detail = gegl.availability()
        if not available:
            self.skipTest("Native GEGL ABI v2 runtime unavailable: " + detail)
        image = textured(800, 600)
        recipe = {"strokes": [{"points": [[350, 280], [430, 320]],
                               "radius": 55, "strength": 20}], "protection": []}
        result = WarpEngine.apply(image, recipe)
        before, after = qimage_to_rgba(image), qimage_to_rgba(result)
        # Check distant corners outside the GEGL operation support remain exact.
        np.testing.assert_array_equal(before[:180], after[:180])
        np.testing.assert_array_equal(before[:, :200], after[:, :200])
        self.assertFalse(np.array_equal(before[285:315, 370:410], after[285:315, 370:410]))

    def test_warp_preserves_size_and_alpha_for_transparent_layer(self):
        available, detail = gegl.availability()
        if not available:
            self.skipTest("Native GEGL ABI v2 runtime unavailable: " + detail)
        image = textured(160, 120)
        px = qimage_to_rgba(image)
        px[..., 3] = 173
        image = rgba_to_qimage(px)
        recipe = {"strokes": [{"points": [[50, 60], [110, 60]],
                               "radius": 30, "strength": 15}], "protection": []}
        output = qimage_to_rgba(WarpEngine.apply(image, recipe))
        self.assertEqual(output.shape, (120, 160, 4))
        self.assertTrue(np.all(output[..., 3] == 173))


if __name__ == "__main__":
    unittest.main()
