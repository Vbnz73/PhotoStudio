"""Тесты Qt-free движка обработки: цвет, пластика, ретушь, фон."""

import numpy as np
import pytest

from processing_engine import (
    COLOR_PARAM_RANGES,
    ColorCorrectionParams,
    LiquifyStroke,
    RetouchStroke,
    apply_color_correction,
    apply_liquify,
    apply_retouch,
    auto_skin_retouch,
    composite_background,
    composite_overlays,
)


def _solid(width=64, height=64, rgb=(100, 120, 140), alpha=255):
    image = np.zeros((height, width, 4), dtype=np.uint8)
    image[:, :, :3] = rgb
    image[:, :, 3] = alpha
    return image


def test_neutral_correction_returns_independent_copy():
    image = _solid()
    result = apply_color_correction(image, ColorCorrectionParams())
    assert np.array_equal(result, image)
    assert result is not image
    result[0, 0, 0] = 0
    assert image[0, 0, 0] == 100


def test_brightness_changes_rgb_but_not_alpha():
    image = _solid(alpha=77)
    result = apply_color_correction(
        image, ColorCorrectionParams(brightness=20)
    )
    assert result[0, 0, 0] > image[0, 0, 0]
    assert result[0, 0, 3] == 77
    # Вход не изменяется.
    assert image[0, 0, 0] == 100


def test_contrast_and_saturation():
    image = _solid(rgb=(100, 150, 200))
    contrasted = apply_color_correction(
        image, ColorCorrectionParams(contrast=50)
    )
    assert contrasted[0, 0, 0] < 100
    assert contrasted[0, 0, 2] > 200 or contrasted[0, 0, 2] == 255

    gray = apply_color_correction(
        image, ColorCorrectionParams(saturation=-100)
    )
    assert abs(int(gray[0, 0, 0]) - int(gray[0, 0, 1])) <= 1
    assert abs(int(gray[0, 0, 1]) - int(gray[0, 0, 2])) <= 1


def test_temperature_and_channel_balance():
    image = _solid(rgb=(120, 120, 120))
    warm = apply_color_correction(
        image, ColorCorrectionParams(temperature=100)
    )
    assert warm[0, 0, 0] > warm[0, 0, 2]

    red = apply_color_correction(
        image, ColorCorrectionParams(balance_r=100)
    )
    assert red[0, 0, 0] > red[0, 0, 1]


def test_param_clamping_and_reset():
    params = ColorCorrectionParams(brightness=500)
    assert params.brightness == COLOR_PARAM_RANGES["brightness"][1]
    params.reset("brightness")
    assert params.brightness == 0.0
    params.exposure = 20
    params.contrast = 30
    params.reset()
    assert params.is_neutral()


def test_invalid_param_values():
    with pytest.raises(ValueError):
        ColorCorrectionParams(exposure=float("nan"))
    with pytest.raises(KeyError):
        ColorCorrectionParams().reset("unknown")


def test_liquify_push_moves_content_in_drag_direction():
    image = _solid(200, 200, rgb=(0, 0, 0))
    image[80:120, 70:110, :3] = 255

    def centroid_x(array):
        gray = array[:, :, 0].astype(np.float64)
        _ys, xs = np.mgrid[:gray.shape[0], :gray.shape[1]]
        return float((gray * xs).sum() / gray.sum())

    stroke = LiquifyStroke(
        tool="push", points=[(90, 100), (140, 100)], radius=55, strength=1.0
    )
    result, mask = apply_liquify(image, [stroke])
    assert centroid_x(result) > centroid_x(image) + 5
    assert mask is None
    assert image[80:120, 70:110, 0].mean() == 255  # вход не изменён


def test_liquify_restore_reduces_deformation():
    image = _solid(200, 200, rgb=(0, 0, 0))
    image[80:120, 70:110, :3] = 255
    push = LiquifyStroke(
        tool="push", points=[(90, 100), (140, 100)], radius=55, strength=1.0
    )
    restore = LiquifyStroke(
        tool="restore", points=[(90, 100), (140, 100)], radius=60, strength=1.0
    )
    pushed, _ = apply_liquify(image, [push])
    restored, _ = apply_liquify(image, [push, restore])
    pushed_error = np.mean((pushed.astype(np.float32) - image) ** 2)
    restored_error = np.mean((restored.astype(np.float32) - image) ** 2)
    assert restored_error < pushed_error


def test_liquify_deforms_background_mask_with_image():
    image = _solid(120, 100, rgb=(10, 20, 30))
    mask = np.zeros((100, 120), dtype=np.uint8)
    mask[:, 60:] = 255
    stroke = LiquifyStroke(
        tool="bloat", points=[(60, 50)], radius=40, strength=1.0
    )
    result, warped_mask = apply_liquify(image, [stroke], mask)
    assert result.shape == image.shape
    assert warped_mask.shape == mask.shape
    assert not np.array_equal(warped_mask, mask)


def test_liquify_out_of_bounds_is_safe():
    image = _solid(32, 24)
    stroke = LiquifyStroke(
        tool="pinch", points=[(-100, -100), (500, 500)], radius=30
    )
    result, _ = apply_liquify(image, [stroke])
    assert result.shape == image.shape


def test_retouch_heal_removes_dark_spot():
    image = _solid(100, 100, rgb=(180, 180, 180))
    image[45:55, 45:55, :3] = 30
    result = apply_retouch(
        image, [RetouchStroke(tool="heal", points=[(50, 50)], radius=12)]
    )
    assert abs(float(result[50, 50, 0]) - 180) < 20
    assert image[50, 50, 0] == 30


def test_retouch_clone_copies_source_patch():
    image = _solid(120, 80)
    image[:, :60, :3] = (255, 0, 0)
    image[:, 60:, :3] = (0, 0, 255)
    stroke = RetouchStroke(
        tool="clone",
        points=[(90, 40)],
        radius=12,
        strength=1.0,
        source_offset=(-60, 0),
    )
    result = apply_retouch(image, [stroke])
    assert tuple(result[40, 90, :3]) == (255, 0, 0)
    # Нулевой сдвиг ничего не меняет.
    unchanged = apply_retouch(
        image,
        [RetouchStroke(tool="clone", points=[(90, 40)], radius=12)],
    )
    assert np.array_equal(unchanged, image)


def test_retouch_blur_softens_noise():
    rng = np.random.default_rng(42)
    rgb = rng.integers(0, 256, size=(80, 80, 3), dtype=np.uint8)
    image = np.dstack([rgb, np.full((80, 80), 255, dtype=np.uint8)])
    result = apply_retouch(
        image,
        [RetouchStroke(tool="blur", points=[(40, 40)], radius=25, strength=1.0)],
    )
    assert result[:, :, :3].std() < image[:, :, :3].std()


def test_auto_skin_retouch_detects_and_heals_spots():
    image = _solid(120, 120, rgb=(210, 170, 140))
    image[30:34, 30:34, :3] = 60
    image[70:73, 80:83, :3] = 70
    result, count = auto_skin_retouch(image)
    assert count == 2
    assert abs(float(result[31, 31, 0]) - 210) < 40
    assert np.array_equal(image[31, 31, :3], np.array([60, 60, 60]))
    # Повтор даёт тот же результат (детерминизм для кэша сессии).
    again, count_again = auto_skin_retouch(image)
    assert count_again == count
    assert np.array_equal(again, result)


def test_auto_skin_retouch_ignores_non_skin():
    image = _solid(80, 80, rgb=(20, 40, 200))
    image[20:24, 20:24, :3] = 0
    result, count = auto_skin_retouch(image)
    assert count == 0
    assert np.array_equal(result, image)


def test_composite_background_and_alpha():
    image = _solid(20, 10, rgb=(100, 100, 100))
    mask = np.zeros((10, 20), dtype=np.uint8)
    mask[:, 10:] = 255
    result = composite_background(image, mask, (255, 0, 0))
    assert tuple(result[0, 0, :3]) == (255, 0, 0)
    assert tuple(result[0, 15, :3]) == (100, 100, 100)
    assert np.all(result[:, :, 3] == 255)


def test_composite_background_validates_shapes():
    image = _solid(20, 10)
    with pytest.raises(ValueError):
        composite_background(image, np.zeros((5, 5), dtype=np.uint8), (0, 0, 0))


def test_composite_overlays_keeps_white_over_color():
    base = _solid(20, 10, rgb=(10, 20, 30))
    white = _solid(20, 10, rgb=(255, 255, 255))
    mask = np.zeros((10, 20), dtype=np.uint8)
    mask[:, :10] = 255
    result = composite_overlays(base, [(white, mask, 1.0)])
    assert tuple(result[0, 0, :3]) == (255, 255, 255)
    assert tuple(result[0, 15, :3]) == (10, 20, 30)
    # Неправильный размер оверлея игнорируется, а не роняет рендер.
    wrong = composite_overlays(base, [(white[:5], mask[:5], 1.0)])
    assert np.array_equal(wrong, base)
