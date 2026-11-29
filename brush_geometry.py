"""Shared full-resolution brush geometry for strokes and their cursor outline."""

from functools import lru_cache
from math import ceil
import os

import cv2
import numpy as np

from background_brush import _validated_fixedpoint_kernel


# Slider units are fractions of the short image side, not source pixels.
# At a fit where that side is 600 logical pixels, 30 units are about 30 px.
_BRUSH_REFERENCE_SIDE = 600.0


def brush_backend():
    ipp = bool(getattr(getattr(cv2, "ipp", None), "useIPP", lambda: False)())
    hint = getattr(cv2, "getDefaultAlgorithmHint", lambda: None)()
    check = os.environ.get("OPENCV_GAUSSIANBLUR_CHECK_BITEXACT_KERNELS", "").lower()
    return cv2.__version__, cv2.useOptimized(), ipp, hint, check


def brush_raster_outline(bitmap, origin):
    """Return the exact pixel-cell boundary relative to a source point."""
    contours, _ = cv2.findContours(bitmap, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return np.empty((0, 4), dtype=np.int32)
    height, width = bitmap.shape
    points = np.concatenate(contours).reshape(-1, 2)
    indices = np.unique(points[:, 1].astype(np.int64) * width + points[:, 0])
    ys, xs = indices // width, indices % width
    padded = np.pad(bitmap, 1)
    segments = []
    for dy, dx, (x0, y0, x1, y1) in (
        (-1, 0, (0, 0, 1, 0)), (0, 1, (1, 0, 1, 1)),
        (1, 0, (1, 1, 0, 1)), (0, -1, (0, 1, 0, 0)),
    ):
        edge = padded[1 + ys + dy, 1 + xs + dx] == 0
        x, y = xs[edge] - origin[0], ys[edge] - origin[1]
        segments.append(np.column_stack((x + x0, y + y0, x + x1, y + y1)))
    return np.concatenate(segments).astype(np.int32, copy=False)


@lru_cache(maxsize=128)
def _stamp_geometry(radius, softness, version, optimized, ipp, hint, check):
    sigma = max(0.1, radius * softness / 100.0) if softness else 0.0
    weights = None
    if (softness and version == "5.0.0" and hint == getattr(cv2, "ALGO_HINT_ACCURATE", object())
            and check in ("", "0", "false", "no", "off")):
        weights = _validated_fixedpoint_kernel(sigma, version, optimized, ipp)

    if weights is not None:
        try:
            # For a filled circle the horizontal convolution is a difference
            # of 1-D kernel prefix sums. A single vertical FFT then computes
            # exactly which pixels round to nonzero. The result is the same
            # integer fixed-point Gaussian used for the actual brush, not a
            # scaled thumbnail or an ellipse guessed from the nominal radius.
            kernel = weights.astype(np.int64)
            half = len(kernel) // 2
            center = radius + half
            circle = np.zeros((2 * radius + 1, 2 * radius + 1), np.uint8)
            cv2.circle(circle, (radius, radius), radius, 255, -1)
            left = np.argmax(circle > 0, axis=1) - radius
            right = radius - np.argmax(circle[:, ::-1] > 0, axis=1)
            xs = np.arange(center + 1)
            prefix = np.r_[0, np.cumsum(kernel)]
            low = np.clip(half + xs[:, None] - right[None, :], 0, len(kernel))
            high = np.clip(half + xs[:, None] - left[None, :] + 1, 0, len(kernel))
            horizontal = (255 * (prefix[high] - prefix[low])).T
            fft_size = cv2.getOptimalDFTSize(2 * center + 1)
            if fft_size < 2 * center + 1:
                raise ValueError("Brush outline FFT is too large")
            spectrum = np.fft.rfft(kernel.astype(np.float64), n=fft_size)
            result = np.fft.irfft(
                np.fft.rfft(horizontal.astype(np.float64), n=fft_size, axis=0)
                * spectrum[:, None], n=fft_size, axis=0,
            )[center:2 * center + 1]
            rounded = np.rint(result)
            if (not np.all(np.isfinite(result))
                    or np.any(np.abs(result - rounded) >= 0.125)
                    or np.any(rounded < -0.125) or np.any(rounded > 16711680)):
                raise ValueError("Non-exact brush outline intermediate")
            quadrant = rounded >= 32768
            rows = np.concatenate((quadrant[:0:-1], quadrant), axis=0)
            bitmap = np.concatenate((rows[:, :0:-1], rows), axis=1).astype(np.uint8)
        except Exception:
            weights = None

    if weights is None:
        # Unknown/numerically different OpenCV builds use the actual Gaussian
        # rather than an approximation. This rare, slower fallback is cached.
        center = radius + (int(ceil(3.0 * sigma)) + 3 if sigma else 0)
        bitmap = np.zeros((2 * center + 1, 2 * center + 1), np.uint8)
        cv2.circle(bitmap, (center, center), radius, 255, -1)
        if sigma:
            bitmap = cv2.GaussianBlur(bitmap, (0, 0), sigmaX=sigma, sigmaY=sigma)
        bitmap = (bitmap > 0).astype(np.uint8)

    x, y, width, height = cv2.boundingRect(bitmap)
    support = max(center - x, x + width - 1 - center,
                  center - y, y + height - 1 - center)
    return support, brush_raster_outline(bitmap, (center, center))


def brush_diameter(width, height, size, softness):
    """Calculate the integer hard-core diameter without rendering a stamp."""
    short_side = max(1, min(int(width), int(height)))
    size = max(1, int(size))
    softness = max(0, min(100, int(softness)))
    outer_radius = size * short_side / (2.0 * _BRUSH_REFERENCE_SIDE)
    radius = max(1, int(round(outer_radius / (1.0 + 3.0 * softness / 100.0))))
    return radius * 2


def brush_geometry(width, height, size, softness):
    """Return source-pixel diameter and actual outer support of a brush.

    The nominal outer diameter is relative to the short side of the photo.
    The Gaussian algorithm remains unchanged; its softness is included when
    choosing the hard core so the full feathered stamp fits the cursor.
    """
    softness = max(0, min(100, int(softness)))
    diameter = brush_diameter(width, height, size, softness)
    support, _ = _stamp_geometry(diameter // 2, softness, *brush_backend())
    return diameter, support


def brush_outline_segments(diameter, softness):
    """Pixel-cell boundary of the exact unbounded stamp, in source pixels."""
    radius = max(1, int(diameter / 2))
    softness = max(0, min(100, int(softness)))
    return _stamp_geometry(radius, softness, *brush_backend())[1]
