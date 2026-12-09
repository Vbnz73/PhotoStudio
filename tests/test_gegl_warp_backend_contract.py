"""ctypes ABI and input guards, independent of an installed GEGL runtime."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import numpy as np
    import gegl_warp_backend as backend
except Exception as exc:
    DEPENDENCY_ERROR = str(exc)
else:
    DEPENDENCY_ERROR = None


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR or "NumPy unavailable")
class GeglWarpBackendContractTests(unittest.TestCase):
    def test_ctypes_structs_and_user_strength_conversion(self):
        refs, strokes, zones = backend._validated_recipe({
            "strokes": [{"points": [[1, 2], [4, 2]], "radius": 12, "strength": 30},
                        {"points": [[1, 2], [4, 2]], "radius": 12, "strength": -30}],
            "protection": [{"x": 3, "y": 4, "radius": 5}],
        })
        self.assertEqual(len(refs), 2)
        self.assertEqual(len(strokes), 2)
        self.assertAlmostEqual(strokes[0].strength_percent, 50.0)
        self.assertAlmostEqual(strokes[1].strength_percent, -50.0)
        self.assertEqual(strokes[0].point_count, 2)
        self.assertEqual(len(zones), 1)
        self.assertIsInstance(strokes[0].points.contents, backend.Point)

    def test_old_segment_recipes_are_rejected_without_legacy_conversion(self):
        with self.assertRaisesRegex(ValueError, "ordered GEGL polyline"):
            backend._validated_recipe({"strokes": [{
                "x0": 1, "y0": 2, "x1": 4, "y1": 2,
                "radius": 12, "strength": 20,
            }]})

    def test_nonfinite_values_and_bad_counts_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "finite"):
            backend._validated_recipe({"strokes": [{
                "points": [[1, 2], [float("nan"), 4]], "radius": 5, "strength": 20,
            }]})
        with self.assertRaisesRegex(ValueError, "radius"):
            backend._validated_recipe({"strokes": [{
                "points": [[1, 2], [4, 2]], "radius": 0, "strength": 20,
            }]})

    def test_absent_dll_is_a_clean_unavailable_state(self):
        with patch.object(backend, "_load_library", return_value=None), \
             patch.object(backend, "_load_error", "bridge DLL missing"):
            self.assertEqual(backend.availability(), (False, "bridge DLL missing"))


if __name__ == "__main__":
    unittest.main()
