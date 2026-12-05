"""The optimized footprint must be byte-identical to the original algorithm."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import cv2
    import numpy as np
    import background_brush
except ImportError as error:
    DEPENDENCY_ERROR = str(error)
else:
    DEPENDENCY_ERROR = None


def original_footprint(shape, start, end, size, softness):
    layer = np.zeros(shape, dtype=np.uint8)
    radius = max(1, int(size / 2))
    if start is None:
        cv2.circle(layer, end, radius, 255, -1)
    else:
        cv2.line(layer, start, end, 255, thickness=radius * 2)
    softness = max(0, min(100, int(softness)))
    if softness:
        sigma = max(0.1, radius * softness / 100)
        layer = cv2.GaussianBlur(layer, (0, 0), sigmaX=sigma, sigmaY=sigma)
    return layer


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR)
class ExactFootprintTests(unittest.TestCase):
    def compare(self, shape, start, end, size, softness):
        expected = original_footprint(shape, start, end, size, softness)
        x, y, local = background_brush.brush_footprint(shape, start, end, size, softness)
        result = np.zeros(shape, dtype=np.uint8)
        result[y:y + local.shape[0], x:x + local.shape[1]] = local
        np.testing.assert_array_equal(result, expected)
        return (x, y, local.shape)

    def test_edges_corners_small_images_and_softness(self):
        for shape in ((1, 1), (2, 3), (71, 93), (301, 401), (701, 901)):
            h, w = shape
            for size in (1, 6, 30, 80, 200):
                for softness in (0, 1, 25, 50, 100):
                    for start, end in ((None, (0, 0)), (None, (w // 2, h // 2)),
                                       ((0, 0), (w, h)), ((w // 2, 0), (w, h // 2))):
                        with self.subTest(shape=shape, size=size, softness=softness,
                                          start=start, end=end):
                            self.compare(shape, start, end, size, softness)

    def test_seeded_random_strokes_are_exact(self):
        rng = np.random.default_rng(685742)
        for _ in range(180):
            h, w = (int(x) for x in rng.integers(25, 550, size=2))
            end = (int(rng.integers(0, w + 1)), int(rng.integers(0, h + 1)))
            start = None if rng.integers(3) == 0 else (
                int(rng.integers(0, w + 1)), int(rng.integers(0, h + 1))
            )
            size, softness = int(rng.integers(1, 201)), int(rng.integers(0, 101))
            with self.subTest(shape=(h, w), start=start, end=end, size=size, softness=softness):
                self.compare((h, w), start, end, size, softness)

    def test_large_interior_actually_uses_local_raster(self):
        x, y, shape = self.compare((1500, 2000), (1000, 750), (1007, 753), 200, 100)
        self.assertGreater(x, 0)
        self.assertGreater(y, 0)
        self.assertLess(shape[0] * shape[1], 1500 * 2000)

    def test_repeated_translated_footprints_reuse_exact_immutable_result(self):
        if (cv2.__version__ != "5.0.0" or not hasattr(cv2, "getDefaultAlgorithmHint")
                or cv2.getDefaultAlgorithmHint() != cv2.ALGO_HINT_ACCURATE):
            self.skipTest("optimized exact OpenCV path not available")
        with background_brush._FOOTPRINT_CACHE_LOCK:
            background_brush._FOOTPRINT_CACHE.clear()
            background_brush._FOOTPRINT_CACHE_BYTES = 0
        shape, start, end = (1400, 1600), (700, 700), (711, 713)
        ipp = bool(getattr(getattr(cv2, "ipp", None), "useIPP", lambda: False)())
        self.assertIsNotNone(background_brush._validated_fixedpoint_kernel(
            56.25, cv2.__version__, cv2.useOptimized(), ipp
        ))
        with patch.object(background_brush, "_exact_fixedpoint_blur",
                          wraps=background_brush._exact_fixedpoint_blur) as blur:
            x1, y1, first = background_brush.brush_footprint(shape, start, end, 150, 75)
            x2, y2, second = background_brush.brush_footprint(
                shape, (900, 800), (911, 813), 150, 75
            )
            self.assertEqual(blur.call_count, 1)
        np.testing.assert_array_equal(first, second)
        first[:] = 0  # corner protection or other caller mutations cannot corrupt cache
        x3, y3, third = background_brush.brush_footprint(shape, start, end, 150, 75)
        full = original_footprint(shape, start, end, 150, 75)
        reconstructed = np.zeros(shape, np.uint8)
        reconstructed[y3:y3 + third.shape[0], x3:x3 + third.shape[1]] = third
        np.testing.assert_array_equal(reconstructed, full)
        self.assertEqual((x2 - x1, y2 - y1), (200, 100))

    def test_all_soft_brush_sigmas_match_opencv_fixedpoint(self):
        if (cv2.__version__ != "5.0.0" or not hasattr(cv2, "getDefaultAlgorithmHint")
                or cv2.getDefaultAlgorithmHint() != cv2.ALGO_HINT_ACCURATE):
            self.skipTest("optimized exact OpenCV path not available")
        rng = np.random.default_rng(4817)
        sample = rng.integers(0, 256, (15, 19), dtype=np.uint8)
        ipp = bool(getattr(getattr(cv2, "ipp", None), "useIPP", lambda: False)())
        sigmas = {max(0.1, radius * softness / 100)
                  for radius in range(1, 101) for softness in range(1, 101)}
        for sigma in sorted(value for value in sigmas if value >= 20):
            weights = background_brush._validated_fixedpoint_kernel(
                sigma, cv2.__version__, cv2.useOptimized(), ipp
            )
            if weights is None:
                # Unrecognized numerical behavior is safe: it uses full OpenCV.
                with patch.object(background_brush, "_validated_fixedpoint_kernel", return_value=None):
                    x, y, result = background_brush.brush_footprint((15, 19), None, (9, 7), 200, 100)
                self.assertEqual((x, y, result.shape), (0, 0, (15, 19)))
                continue
            reference = cv2.GaussianBlur(sample, (0, 0), sigmaX=sigma, sigmaY=sigma)
            actual = background_brush._exact_fixedpoint_blur(sample, weights)
            self.assertTrue(np.array_equal(actual, reference), f"sigma={sigma}")

    def test_fixedpoint_blur_matches_large_dense_inputs_and_backend_settings(self):
        if (cv2.__version__ != "5.0.0" or not hasattr(cv2, "getDefaultAlgorithmHint")
                or cv2.getDefaultAlgorithmHint() != cv2.ALGO_HINT_ACCURATE):
            self.skipTest("optimized exact OpenCV path not available")
        rng = np.random.default_rng(77342)
        sample = rng.integers(0, 256, (711, 731), dtype=np.uint8)
        was_optimized = cv2.useOptimized()
        try:
            for optimized in (True, False):
                cv2.setUseOptimized(optimized)
                ipp = bool(getattr(getattr(cv2, "ipp", None), "useIPP", lambda: False)())
                for sigma in (20.0, 35.23, 50.0, 75.0, 100.0):
                    weights = background_brush._validated_fixedpoint_kernel(
                        sigma, cv2.__version__, cv2.useOptimized(), ipp
                    )
                    if weights is None:
                        continue  # backend was not recognized, so production falls back
                    with self.subTest(optimized=optimized, sigma=sigma):
                        expected = cv2.GaussianBlur(sample, (0, 0), sigmaX=sigma, sigmaY=sigma)
                        np.testing.assert_array_equal(
                            background_brush._exact_fixedpoint_blur(sample, weights), expected
                        )
        finally:
            cv2.setUseOptimized(was_optimized)

    def test_large_scaled_brushes_and_fft_are_byte_exact(self):
        if (cv2.__version__ != "5.0.0" or not hasattr(cv2, "getDefaultAlgorithmHint")
                or cv2.getDefaultAlgorithmHint() != cv2.ALGO_HINT_ACCURATE):
            self.skipTest("optimized exact OpenCV path not available")
        rng = np.random.default_rng(7689)
        ipp = bool(getattr(getattr(cv2, "ipp", None), "useIPP", lambda: False)())
        was_optimized = cv2.useOptimized()
        try:
            for optimized in (True, False):
                cv2.setUseOptimized(optimized)
                for sigma in (120.0, 152.0, 200.0):
                    weights = background_brush._validated_fixedpoint_kernel(
                        sigma, cv2.__version__, cv2.useOptimized(), ipp
                    )
                    if weights is None:
                        continue
                    for shape in ((1, 337), (313, 1), (241, 279)):
                        sample = rng.integers(0, 256, shape, dtype=np.uint8)
                        expected = cv2.GaussianBlur(sample, (0, 0), sigmaX=sigma, sigmaY=sigma)
                        with self.subTest(optimized=optimized, sigma=sigma, shape=shape):
                            np.testing.assert_array_equal(
                                background_brush._exact_fft_blur(sample, weights), expected
                            )
            for start, end in ((None, (460, 340)), ((0, 0), (160, 200)),
                               ((890, 680), (920, 700))):
                with self.subTest(start=start, end=end):
                    self.compare((700, 920), start, end, 304, 100)
        finally:
            cv2.setUseOptimized(was_optimized)

    def test_failed_kernel_or_intermediate_uses_original_full_algorithm(self):
        shape, point = (1000, 1200), (600, 500)
        with patch.object(background_brush, "_validated_fixedpoint_kernel", return_value=None):
            x, y, layer = background_brush.brush_footprint(shape, None, point, 200, 100)
        self.assertEqual((x, y, layer.shape), (0, 0, shape))
        np.testing.assert_array_equal(layer, original_footprint(shape, None, point, 200, 100))
        if cv2.__version__ == "5.0.0" and hasattr(cv2, "getDefaultAlgorithmHint"):
            with patch.object(background_brush, "_exact_fixedpoint_blur", side_effect=ValueError("backend")):
                x, y, layer = background_brush.brush_footprint(shape, None, point, 200, 100)
            self.assertEqual((x, y, layer.shape), (0, 0, shape))
            np.testing.assert_array_equal(layer, original_footprint(shape, None, point, 200, 100))
            with patch.object(background_brush, "_exact_fft_blur", side_effect=ValueError("FFT")):
                x, y, layer = background_brush.brush_footprint(shape, None, point, 260, 100)
            self.assertEqual((x, y, layer.shape), (0, 0, shape))
            np.testing.assert_array_equal(layer, original_footprint(shape, None, point, 260, 100))

    def test_unknown_opencv_and_outside_points_use_original_full_raster(self):
        shape, start, end = (83, 123), (-200, 20), (160, 70)
        x, y, local = background_brush.brush_footprint(shape, start, end, 30, 50)
        self.assertEqual((x, y, local.shape), (0, 0, shape))
        np.testing.assert_array_equal(local, original_footprint(shape, start, end, 30, 50))
        with patch.object(background_brush.cv2, "__version__", "4.99.0"):
            x, y, local = background_brush.brush_footprint(shape, None, (50, 40), 6, 50)
        self.assertEqual((x, y, local.shape), (0, 0, shape))
        np.testing.assert_array_equal(local, original_footprint(shape, None, (50, 40), 6, 50))
        if hasattr(background_brush.cv2, "getDefaultAlgorithmHint"):
            with patch.object(background_brush.cv2, "getDefaultAlgorithmHint",
                              return_value=background_brush.cv2.ALGO_HINT_APPROX):
                x, y, local = background_brush.brush_footprint(shape, None, (50, 40), 6, 50)
            self.assertEqual((x, y, local.shape), (0, 0, shape))
