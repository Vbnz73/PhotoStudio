import numpy as np
from PySide6.QtGui import QImage

from develop_engine import qimage_to_rgba, rgba_to_qimage
from warp_engine import WarpAccumulator, WarpEngine, _affected_region


def _base_image(width=48, height=40):
    yy, xx = np.mgrid[0:height, 0:width]
    pixels = np.empty((height, width, 4), dtype=np.uint8)
    pixels[..., 0] = xx * 3
    pixels[..., 1] = yy * 4
    pixels[..., 2] = (xx + yy) * 2
    pixels[..., 3] = 255
    return pixels


def test_empty_accumulator_skips_full_array_any_scan(monkeypatch):
    accumulator = WarpAccumulator(48, 40)
    base = _base_image()

    def unexpected_scan(*args, **kwargs):
        raise AssertionError("apply_to_region must not scan full displacement arrays")

    monkeypatch.setattr(np, "any", unexpected_scan)
    actual = accumulator.apply_to_region(base, 0, 0, 48, 40, 48, 40)

    assert np.array_equal(actual, base)


def test_zero_strength_stroke_keeps_empty_fast_path(monkeypatch):
    accumulator = WarpAccumulator(48, 40)
    accumulator.add_strokes(
        [{"x0": 8.0, "y0": 10.0, "x1": 24.0, "y1": 20.0,
          "radius": 12.0, "strength": 0.0}],
        0, 0, 48, 40,
    )
    assert not accumulator._has_displacement

    base = _base_image()

    def unexpected_scan(*args, **kwargs):
        raise AssertionError("zero-strength stroke must keep the empty fast path")

    monkeypatch.setattr(np, "any", unexpected_scan)
    actual = accumulator.apply_to_region(base, 0, 0, 48, 40, 48, 40)
    assert np.array_equal(actual, base)


def test_nonzero_stroke_uses_cached_flag_and_reset_clears_it(monkeypatch):
    accumulator = WarpAccumulator(48, 40)
    accumulator.add_strokes(
        [{"x0": 8.0, "y0": 10.0, "x1": 24.0, "y1": 20.0,
          "radius": 12.0, "strength": 5.0}],
        0, 0, 48, 40,
    )
    assert accumulator._has_displacement

    base = _base_image()

    def unexpected_scan(*args, **kwargs):
        raise AssertionError("active accumulator must not scan full displacement arrays")

    monkeypatch.setattr(np, "any", unexpected_scan)
    actual = accumulator.apply_to_region(base, 0, 0, 48, 40, 48, 40)
    assert actual.shape == base.shape
    assert np.count_nonzero(actual != base) > 0

    accumulator.reset()
    assert not accumulator._has_displacement



def _reference_apply(accumulator, base, left, top, right, bottom):
    # Прежняя реализация: полноразмерные сетки и int64-индексы.
    if not (np.any(accumulator.disp_x) or np.any(accumulator.disp_y)):
        return base[top:bottom, left:right].copy()
    yy, xx = np.mgrid[top:bottom, left:right].astype(np.float32)
    mx = xx - accumulator.disp_x[top:bottom, left:right]
    my = yy - accumulator.disp_y[top:bottom, left:right]
    mx = np.clip(mx, 0.0, float(base.shape[1] - 1))
    my = np.clip(my, 0.0, float(base.shape[0] - 1))
    x0 = np.floor(mx).astype(np.int64)
    y0 = np.floor(my).astype(np.int64)
    x1 = np.clip(x0 + 1, 0, base.shape[1] - 1)
    y1 = np.clip(y0 + 1, 0, base.shape[0] - 1)
    x0 = np.clip(x0, 0, base.shape[1] - 1)
    y0 = np.clip(y0, 0, base.shape[0] - 1)
    fx = (mx - x0)[..., None]
    fy = (my - y0)[..., None]
    top_s = base[y0, x0] * (1.0 - fx) + base[y0, x1] * fx
    bottom_s = base[y1, x0] * (1.0 - fx) + base[y1, x1] * fx
    sampled = top_s * (1.0 - fy) + bottom_s * fy
    out = np.clip(np.rint(sampled), 0, 255).astype(np.uint8)
    zero = (
        (accumulator.disp_x[top:bottom, left:right] == 0.0)
        & (accumulator.disp_y[top:bottom, left:right] == 0.0)
    )
    out[zero] = base[top:bottom, left:right][zero]
    return out


def test_compact_coordinate_grids_and_int32_indices_are_pixel_exact():
    accumulator = WarpAccumulator(48, 40)
    accumulator.add_strokes(
        [
            {"x0": 7.0, "y0": 9.0, "x1": 27.0, "y1": 18.0,
             "radius": 15.0, "strength": 6.25},
            {"x0": 32.0, "y0": 11.0, "x1": 17.0, "y1": 29.0,
             "radius": 10.0, "strength": -3.5},
        ],
        0, 0, 48, 40,
    )
    accumulator.add_protection(
        [{"x": 20.0, "y": 17.0, "radius": 4.0}],
        0, 0, 48, 40,
    )
    base = _base_image()
    left, top, right, bottom = 5, 6, 43, 36

    expected = _reference_apply(
        accumulator, base, left, top, right, bottom
    )
    actual = accumulator.apply_to_region(
        base, left, top, right, bottom, 48, 40
    )

    assert np.array_equal(actual, expected)



def test_partial_warp_result_writes_only_roi_and_preserves_source():
    base = _base_image()
    image = rgba_to_qimage(base)
    recipe = {
        "strokes": [
            {"x0": 15.0, "y0": 13.0, "x1": 28.0, "y1": 22.0,
             "radius": 8.0, "strength": 5.0}
        ],
        "protection": [],
    }
    region = _affected_region(recipe["strokes"], [], 48, 40)
    assert region is not None
    left, top, right, bottom = region

    accumulator = WarpAccumulator(48, 40)
    accumulator.add_strokes(recipe["strokes"], 0, 0, 48, 40)
    expected_pixels = base.copy()
    expected_pixels[top:bottom, left:right] = accumulator.apply_to_region(
        base, left, top, right, bottom, 48, 40
    )

    actual = WarpEngine._apply_locked(image, recipe)

    assert np.array_equal(qimage_to_rgba(actual), expected_pixels)
    assert np.array_equal(qimage_to_rgba(image), base)
    assert actual.format() == QImage.Format.Format_RGBA8888
