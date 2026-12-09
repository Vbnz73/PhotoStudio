import numpy as np

from warp_engine import WarpAccumulator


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
