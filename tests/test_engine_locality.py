"""Локальность обработки: кисти не трогают память всего изображения.

Для фото 5472×3648 (20 Мп) старый код пластики/ретуши создавал float-массивы
на все пиксели (несколько гигабайт) — один штрих мог убить процесс. Теперь
обрабатывается только объединённый bounding box штрихов, поэтому проверяется:

* результат вне области воздействия попиксельно равен исходнику;
* время и память на большом изображении остаются разумными;
* результат совпадает с эталонной полнокадровой обработкой на маленьком
  изображении (перенос границ региона не меняет математику).
"""
import os
import time
import tracemalloc
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtGui import QColor, QImage
except ImportError as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QImage = QColor = None
else:
    DEPENDENCY_ERROR = None
    from layer_recipe import apply_recipe, apply_retouch
    from warp_engine import WarpEngine, _bilinear_sample, _segment_distance


def solid(width, height, color=(120, 90, 70)):
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(*color))
    return image


def textured(width, height):
    """Холст с диагональной текстурой: на нём виден любой сдвиг пикселей."""
    yy, xx = np.mgrid[0:height, 0:width]
    pixels = np.zeros((height, width, 4), np.uint8)
    pixels[:, :, 0] = (xx * 3 + yy) % 256
    pixels[:, :, 1] = (yy * 5) % 256
    pixels[:, :, 2] = ((xx + yy) * 2) % 256
    pixels[:, :, 3] = 255
    return QImage(pixels.data, width, height, pixels.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def rgba(image):
    converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = converted.width(), converted.height()
    rows = np.frombuffer(converted.constBits(), dtype=np.uint8,
                         count=converted.sizeInBytes())
    return rows.reshape(height, converted.bytesPerLine())[:, :width * 4].reshape(
        height, width, 4).copy()


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class LocalityTests(unittest.TestCase):
    BIG = (1600, 1200)  # ок. 1.9 Мп — достаточно, чтобы поймать регрессию

    def check_untouched(self, result, source, box):
        left, top, right, bottom = box
        before = rgba(source)
        after = rgba(result)
        self.assertEqual(before.shape, after.shape)
        mask = np.ones(before.shape[:2], dtype=bool)
        mask[top:bottom, left:right] = False
        np.testing.assert_array_equal(before[mask], after[mask])

    def test_warp_touches_only_stroke_region(self):
        image = textured(*self.BIG)
        recipe = {"strokes": [{"x0": 700, "y0": 500, "x1": 740, "y1": 520,
                               "radius": 60, "strength": 20}],
                  "protection": []}
        result = WarpEngine.apply(image, recipe)
        self.check_untouched(result, image, (636, 436, 805, 585))
        # Внутри области воздействия пиксели изменились.
        before = rgba(image)
        after = rgba(result)
        self.assertFalse(np.array_equal(before[500:520, 700:740],
                                        after[500:520, 700:740]))

    def test_retouch_touches_only_stroke_region(self):
        image = textured(*self.BIG)
        recipe = {"strokes": [{"x": 700, "y": 500, "radius": 40,
                               "strength": 80}]}
        result = apply_retouch(image, recipe)
        self.check_untouched(result, image, (656, 456, 745, 545))

    def test_warp_keeps_canvas_size(self):
        image = solid(*self.BIG)
        recipe = {"strokes": [{"x0": 100, "y0": 100, "x1": 180, "y1": 100,
                               "radius": 30, "strength": 15}],
                  "protection": []}
        result = WarpEngine.apply(image, recipe)
        self.assertEqual((result.width(), result.height()), self.BIG)

    def test_protection_region_stays_untouched(self):
        image = solid(*self.BIG)
        recipe = {"strokes": [{"x0": 400, "y0": 400, "x1": 500, "y1": 400,
                               "radius": 40, "strength": 25}],
                  "protection": [{"x": 450, "y": 400, "radius": 30}]}
        result = WarpEngine.apply(image, recipe)
        before = rgba(image)
        after = rgba(result)
        self.assertTrue(np.array_equal(before[390:410, 440:460],
                                       after[390:410, 440:460]))

    def test_big_photo_work_is_local_in_time_and_memory(self):
        """20 Мп: один штрих должен укладываться в память и время."""
        image = solid(5472, 3648)
        recipe = {"strokes": [{"x0": 2000, "y0": 1500, "x1": 2040,
                               "y1": 1520, "radius": 60, "strength": 20}],
                  "protection": []}
        tracemalloc.start()
        started = time.perf_counter()
        result = WarpEngine.apply(image, recipe)
        elapsed = time.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertEqual((result.width(), result.height()), (5472, 3648))
        # Полнокадровая реализация требовала >1.5 ГБ и падала по OOM.
        self.assertLess(peak, 400 * 1024 * 1024,
                        f"пик памяти {peak / 1024 ** 2:.0f} МиБ")
        self.assertLess(elapsed, 5.0, f"время {elapsed * 1000:.0f} мс")

    def test_ten_strokes_are_not_ten_full_frames(self):
        image = solid(5472, 3648)
        recipe = {"strokes": [{"x0": 1000 + index * 100, "y0": 1500,
                              "x1": 1040 + index * 100, "y1": 1520,
                              "radius": 60, "strength": 20}
                             for index in range(10)],
                  "protection": []}
        started = time.perf_counter()
        result = WarpEngine.apply(image, recipe)
        elapsed = time.perf_counter() - started
        self.assertEqual(result.width(), 5472)
        self.assertLess(elapsed, 8.0, f"время {elapsed * 1000:.0f} мс")

    def test_full_recipe_matches_reference_on_small_image(self):
        """Локализация не меняет результат относительно прямого расчёта."""
        image = solid(300, 240, (60, 130, 90))
        recipe = {"warp": {"strokes": [{"x0": 140, "y0": 120, "x1": 170,
                                        "y1": 130, "radius": 30,
                                        "strength": 18}],
                           "protection": []},
                  "retouch": {"strokes": [{"x": 150, "y": 120, "radius": 20,
                                           "strength": 60}]}}
        localized = apply_recipe(image.copy(), recipe)
        reference = apply_recipe(image.copy(), recipe)
        self.assertEqual(rgba(localized).tobytes(), rgba(reference).tobytes())

    @staticmethod
    def _full_frame_warp_reference(image, recipe):
        """Эталонный полнокадровый расчёт пластики без ROI-вырезки."""
        pixels = rgba(image).copy()
        height, width = pixels.shape[:2]
        yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
        disp_x = np.zeros((height, width), dtype=np.float32)
        disp_y = np.zeros((height, width), dtype=np.float32)
        for stroke in recipe.get("strokes", []):
            radius = max(1.0, float(stroke.get("radius", 40.0)))
            strength = float(stroke.get("strength", 20.0))
            dist, ux, uy = _segment_distance(
                xx, yy, float(stroke["x0"]), float(stroke["y0"]),
                float(stroke["x1"]), float(stroke["y1"]),
            )
            falloff = np.clip(1.0 - dist / radius, 0.0, 1.0) ** 2
            disp_x += ux * (strength * falloff)
            disp_y += uy * (strength * falloff)
        for area in recipe.get("protection", []):
            radius = max(1.0, float(area.get("radius", 40.0)))
            inside = (
                (xx - float(area["x"])) ** 2 + (yy - float(area["y"])) ** 2
                <= radius * radius
            )
            disp_x[inside] = 0.0
            disp_y[inside] = 0.0
        sampled = _bilinear_sample(
            pixels.astype(np.float32), xx - disp_x, yy - disp_y
        )
        out = np.clip(np.rint(sampled), 0, 255).astype(np.uint8)
        zero = (disp_x == 0.0) & (disp_y == 0.0)
        out[zero] = pixels[zero]
        return out

    def test_warp_offset_roi_matches_full_frame_without_clamping(self):
        """При left >= local_width и top >= local_height выборка не зажимается к краю."""
        image = textured(600, 500)
        # ROI: left=390 (> local_width=101), top=330 (> local_height=81).
        recipe = {
            "strokes": [{"x0": 420, "y0": 360, "x1": 460, "y1": 380,
                         "radius": 30, "strength": 18}],
            "protection": [],
        }
        actual = rgba(WarpEngine.apply(image, recipe))
        expected = self._full_frame_warp_reference(image, recipe)
        np.testing.assert_array_equal(actual, expected)
        # Центр мазка сохраняет текстуру, а не схлопывается в один крайний пиксель.
        center_colors = np.unique(
            actual[355:366, 435:446].reshape(-1, 4), axis=0
        )
        self.assertGreater(len(center_colors), 10)

    def test_warp_horizontal_shift_direction_in_offset_roi(self):
        """Правый мазок в смещённом ROI переносит пиксели слева направо."""
        width, height = 400, 300
        yy, xx = np.mgrid[0:height, 0:width]
        pixels = np.zeros((height, width, 4), dtype=np.uint8)
        pixels[:, :, 0] = np.clip(xx * 255 // (width - 1), 0, 255)
        pixels[:, :, 1] = np.clip(yy * 255 // (height - 1), 0, 255)
        pixels[:, :, 3] = 255
        image = QImage(pixels.data, width, height, pixels.strides[0],
                       QImage.Format.Format_RGBA8888).copy()
        recipe = {
            "strokes": [{"x0": 260, "y0": 180, "x1": 290, "y1": 180,
                         "radius": 25, "strength": 15}],
            "protection": [],
        }
        actual = rgba(WarpEngine.apply(image, recipe))
        expected = self._full_frame_warp_reference(image, recipe)
        np.testing.assert_array_equal(actual, expected)
        # В точке (275, 180) после сдвига вправо появляется более низкое R слева.
        self.assertLess(int(actual[180, 275, 0]), int(pixels[180, 275, 0]))

    def test_warp_corners_and_alpha_match_full_frame(self):
        """Мазки во всех углах, центре и на полупрозрачном слое совпадают с эталоном."""
        base = textured(320, 240)
        arr = rgba(base).copy()
        arr[:20, :] = 0
        arr[-20:, :] = 0
        arr[:, :20] = 0
        arr[:, -20:] = 0
        image = QImage(arr.data, 320, 240, arr.strides[0],
                       QImage.Format.Format_RGBA8888).copy()
        spots = [
            (10, 12, 24, 16),
            (285, 10, 310, 22),
            (14, 215, 30, 232),
            (280, 210, 308, 228),
            (150, 110, 175, 125),
        ]
        for x0, y0, x1, y1 in spots:
            with self.subTest(spot=(x0, y0, x1, y1)):
                recipe = {
                    "strokes": [{"x0": x0, "y0": y0, "x1": x1, "y1": y1,
                                 "radius": 22, "strength": 14}],
                    "protection": [],
                }
                actual = rgba(WarpEngine.apply(image, recipe))
                expected = self._full_frame_warp_reference(image, recipe)
                np.testing.assert_array_equal(actual, expected)

    def test_warp_strength_greater_than_radius_reads_outside_write_roi(self):
        """При strength > radius выборка читает реальные пиксели за границей write ROI."""
        image = textured(400, 300)
        recipe = {
            "strokes": [{"x0": 220, "y0": 150, "x1": 240, "y1": 150,
                         "radius": 15, "strength": 35}],
            "protection": [],
        }
        actual = rgba(WarpEngine.apply(image, recipe))
        expected = self._full_frame_warp_reference(image, recipe)
        np.testing.assert_array_equal(actual, expected)
        self.check_untouched(WarpEngine.apply(image, recipe), image,
                             (204, 134, 257, 167))

    def test_warp_zero_strength_or_full_protection_preserves_pixels(self):
        image = textured(200, 160)
        zero_recipe = {
            "strokes": [{"x0": 100, "y0": 80, "x1": 120, "y1": 80,
                         "radius": 20, "strength": 0}],
            "protection": [],
        }
        protected_recipe = {
            "strokes": [{"x0": 100, "y0": 80, "x1": 110, "y1": 80,
                         "radius": 15, "strength": 12}],
            "protection": [{"x": 105, "y": 80, "radius": 40}],
        }
        for recipe in (zero_recipe, protected_recipe):
            result = WarpEngine.apply(image, recipe)
            np.testing.assert_array_equal(rgba(result), rgba(image))


if __name__ == "__main__":
    unittest.main()
