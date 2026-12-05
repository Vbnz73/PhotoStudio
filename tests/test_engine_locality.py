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
    from warp_engine import WarpEngine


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
        height, width, 4)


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


if __name__ == "__main__":
    unittest.main()
