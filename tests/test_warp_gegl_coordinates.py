"""Support geometry and coordinate routing for the sole GEGL warp backend."""
import numpy as np
from unittest.mock import patch

from warp_engine import _affected_region, warp_source_coords


def test_gegl_polyline_bounds_include_radius_and_clip_to_canvas():
    recipe = [{"points": [[12.0, 15.0], [32.0, 20.0]], "radius": 8.0}]
    assert _affected_region(recipe, [], 48, 40) == (4, 7, 41, 29)


def test_protection_only_bounds_are_retained_for_mask_routing():
    region = _affected_region([], [{"x": 2.0, "y": 5.0, "radius": 8.0}], 48, 40)
    assert region == (0, 0, 11, 14)


def test_coordinate_mapping_samples_the_cached_gegl_field():
    field = np.zeros((8, 10, 2), dtype=np.float32)
    field[..., 0] = -2.0
    field[..., 1] = 1.5
    recipe = {"strokes": [{"points": [[1, 1], [8, 1]],
                           "radius": 4, "strength": 10}], "protection": []}
    with patch("gegl_warp_backend.displacement_for_recipe", return_value=field) as process:
        x, y, moved = warp_source_coords(
            np.array([4.0, 5.0], np.float32), np.array([3.0, 4.0], np.float32),
            recipe, 10, 8)
    process.assert_called_once_with(recipe, 10, 8)
    np.testing.assert_array_equal(x, [2.0, 3.0])
    np.testing.assert_array_equal(y, [4.5, 5.5])
    np.testing.assert_array_equal(moved, [True, True])
