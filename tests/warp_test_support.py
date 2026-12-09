"""Test-only identity ABI stub for non-native UI/controller regression suites.

Native behavior is exercised by test_warp_polyline.py and the CTest bridge
smoke test. This stub only lets unrelated history/layout tests run in CI images
without a private GEGL DLL; it is never imported by the application.
"""
from __future__ import annotations

from unittest.mock import patch

import numpy as np
import gegl_warp_backend


def install_identity_gegl_if_unavailable():
    available, _detail = gegl_warp_backend.availability()
    if available:
        return lambda: None

    def process(rgba, recipe, *, diagnostic=False):
        pixels = np.ascontiguousarray(rgba, dtype=np.uint8)
        return pixels.copy(), np.zeros((*pixels.shape[:2], 2), dtype=np.float32)

    patches = [
        patch.object(gegl_warp_backend, "availability", return_value=(True, "test identity ABI")),
        patch.object(gegl_warp_backend, "process_rgba", side_effect=process),
        patch.object(gegl_warp_backend, "displacement_for_recipe",
                     side_effect=lambda recipe, width, height: np.zeros((height, width, 2), np.float32)),
    ]
    for item in patches:
        item.start()

    def cleanup():
        for item in reversed(patches):
            item.stop()

    return cleanup
