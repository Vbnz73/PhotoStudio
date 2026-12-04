"""Exact brush footprints for the full-resolution editable background mask.

OpenCV's uint8 GaussianBlur has a finite kernel.  A local raster can therefore
contain every pixel that the original full-canvas raster could affect.  We keep
real image borders in the raster and leave a conservative all-zero halo at
artificial borders.  For unsupported OpenCV versions or uncertain geometry we
use the original full-canvas algorithm instead of approximating the result.
"""

from collections import OrderedDict
from functools import lru_cache
from math import ceil
import os
import threading

import cv2
import numpy as np


# Short, repeated cursor movements often have the same relative geometry. Cache
# the *exact* OpenCV result, never a rescaled/approximated stamp. Values are
# copied on return because the protected-corner code modifies its local raster.
_FOOTPRINT_CACHE = OrderedDict()
_FOOTPRINT_CACHE_BYTES = 0
_FOOTPRINT_CACHE_LIMIT = 32 * 1024 * 1024
_FOOTPRINT_CACHE_ENTRY_LIMIT = 4 * 1024 * 1024
_FOOTPRINT_CACHE_LOCK = threading.Lock()


def _fft_integer_pass(source, weights, axis, maximum):
    """Exact integer convolution via bounded double-precision FFT row blocks.

    Gaussian coefficients and inputs are integers. We round each result back
    to an integer only when every FFT residual is safely below half a unit;
    otherwise the caller falls back to the original full-canvas OpenCV path.
    Blocking bounds temporary memory even for a large full-resolution brush.
    """
    rows = source if axis == 1 else source.T
    count, width = rows.shape
    if width == 1:
        output = rows.astype(np.uint32) * 256
        return output if axis == 1 else output.T

    radius = len(weights) // 2
    fft_size = cv2.getOptimalDFTSize(width + 4 * radius)
    if fft_size < width + 4 * radius:
        raise ValueError("Gaussian FFT is too large")
    spectrum = np.fft.rfft(weights.astype(np.float64), n=fft_size)
    output = np.empty((count, width), dtype=np.uint32)
    block_rows = max(1, min(64, (24 * 1024 * 1024) // (fft_size * 32)))
    for first in range(0, count, block_rows):
        block = rows[first:first + block_rows].astype(np.float64)
        block = np.pad(block, ((0, 0), (radius, radius)), mode="reflect")
        result = np.fft.irfft(
            np.fft.rfft(block, n=fft_size, axis=1) * spectrum,
            n=fft_size, axis=1,
        )[:, len(weights) - 1:len(weights) - 1 + width]
        rounded = np.rint(result)
        if (not np.all(np.isfinite(result))
                or np.any(np.abs(result - rounded) >= 0.125)
                or np.any(rounded < 0) or np.any(rounded > maximum)):
            raise ValueError("Non-exact Gaussian FFT intermediate")
        output[first:first + block_rows] = rounded.astype(np.uint32)
    return output if axis == 1 else output.T


def _exact_fft_blur(layer, weights):
    """The same separable 8-bit fixed-point Gaussian for very large kernels."""
    horizontal = _fft_integer_pass(layer, weights, 1, 65280)
    vertical = _fft_integer_pass(horizontal, weights, 0, 16711680)
    return ((vertical + 32768) >> 16).astype(np.uint8)


def _exact_fixedpoint_blur(layer, weights):
    """OpenCV 5's accurate uint8 Gaussian, evaluated as integer sums.

    Its error-diffused symmetric kernel sums to 256. Both separable passes use
    integer coefficients, so the horizontal sums are at most 65,280 and the
    vertical sums at most 16,711,680: both are exactly representable in float32.
    The final integer +32768/shift reproduces the original uint8 rounding.
    A non-integral/out-of-range intermediate is not accepted on any backend.
    """
    one = np.array([1], dtype=np.float32)
    full = np.array([256], dtype=np.float32)
    kx = full if layer.shape[1] == 1 else weights
    ky = full if layer.shape[0] == 1 else weights
    horizontal = cv2.sepFilter2D(layer, cv2.CV_32F, kx, one)
    if (np.any(horizontal < 0) or np.any(horizontal > 65280)
            or not np.all(np.isfinite(horizontal))
            or np.any(horizontal != np.floor(horizontal))):
        raise ValueError("Non-exact horizontal Gaussian intermediate")
    vertical = cv2.sepFilter2D(horizontal, cv2.CV_32F, one, ky)
    if (np.any(vertical < 0) or np.any(vertical > 16711680)
            or not np.all(np.isfinite(vertical))
            or np.any(vertical != np.floor(vertical))):
        raise ValueError("Non-exact vertical Gaussian intermediate")
    return ((vertical.astype(np.uint32) + 32768) >> 16).astype(np.uint8)


@lru_cache(maxsize=256)
def _validated_fixedpoint_kernel(sigma, version, optimized, ipp):
    """Validate this kernel/backend against the actual OpenCV implementation.

    Unknown versions/hints never reach here. Canary images cover dense pixels,
    boundaries, and one-dimensional rasters. If any comparison fails, the
    caller uses the original full-canvas algorithm, not an approximate result.
    """
    del version, optimized, ipp  # included in the cache key
    try:
        size = int(round(sigma * 6 + 1)) | 1
        gaussian = cv2.getGaussianKernel(size, sigma, cv2.CV_64F).reshape(-1)
        coefficients = np.zeros(size, dtype=np.int32)
        error = 0.0
        total = 0
        for i in range(size // 2):
            adjusted = float(gaussian[i]) * 256.0 + error
            value = round(adjusted)
            error = adjusted - value
            coefficients[i] = coefficients[size - 1 - i] = value
            total += value
        coefficients[size // 2] = 256 - 2 * total
        if (coefficients.min() < 0 or coefficients.max() > 256
                or coefficients.sum() != 256):
            return None
        weights = coefficients.astype(np.float32)
        y, x = np.indices((17, 19))
        probe = ((x * 73 + y * 137 + x * y * 7) % 256).astype(np.uint8)
        for sample in (probe, probe[:1, :], probe[:, :1]):
            reference = cv2.GaussianBlur(sample, (0, 0), sigmaX=sigma, sigmaY=sigma)
            if not np.array_equal(_exact_fixedpoint_blur(sample, weights), reference):
                return None
        return weights
    except Exception:
        return None


def _draw_brush(layer, start, end, radius, origin=(0, 0)):
    ox, oy = origin
    target = (end[0] - ox, end[1] - oy)
    if start is None:
        cv2.circle(layer, target, radius, 255, -1)
    else:
        cv2.line(layer, (start[0] - ox, start[1] - oy), target, 255,
                 thickness=radius * 2)


def brush_footprint(shape, start, end, brush_size, brush_softness, *, force_full=False):
    """Return ``(x, y, uint8 brush)`` equivalent to the old full-canvas brush.

    Coordinates are integer image coordinates, with the caller performing the
    same rounding as before.  Pixels outside the returned rectangle are zero.
    OpenCV 5.0 uses cvRound(6*sigma+1)|1 for the uint8 auto-kernel; the halo
    below is deliberately larger than its half-width.  The padding also keeps
    reflection at an artificial crop edge from seeing the nonzero brush.
    """
    height, width = shape
    radius = max(1, int(brush_size / 2))
    softness = max(0, min(100, int(brush_softness)))
    sigma = max(0.1, radius * softness / 100) if softness else 0.0
    points = [end] if start is None else [start, end]

    # The GUI clamps points to the image, including its right/bottom boundary.
    # Keep the old behavior for arbitrary external inputs and unknown builds.
    # The pinned 5.0.0 implementation uses its bit-exact uint8 fixed-point
    # path with the accurate hint. An approximate backend or an unknown version
    # may choose different rounding for different raster sizes: do not crop it.
    supported = cv2.__version__ == "5.0.0"
    supported = supported and getattr(cv2, "getDefaultAlgorithmHint", lambda: None)() == getattr(
        cv2, "ALGO_HINT_ACCURATE", object()
    )
    check_kernel = os.environ.get("OPENCV_GAUSSIANBLUR_CHECK_BITEXACT_KERNELS", "").lower()
    supported = supported and check_kernel in ("", "0", "false", "no", "off")
    supported = supported and all(0 <= x <= width and 0 <= y <= height
                                  for x, y in points)
    ipp = bool(getattr(getattr(cv2, "ipp", None), "useIPP", lambda: False)())
    weights = None
    if supported and not force_full and sigma >= 20:
        weights = _validated_fixedpoint_kernel(sigma, cv2.__version__, cv2.useOptimized(), ipp)
        if weights is None:
            supported = False
    if force_full or not supported:
        x0, y0, x1, y1 = 0, 0, width, height
    else:
        halo = int(ceil(3.0 * sigma)) + 2 if sigma else 0
        pad = radius + 3 + halo
        x0 = max(0, min(point[0] for point in points) - pad)
        y0 = max(0, min(point[1] for point in points) - pad)
        x1 = min(width, max(point[0] for point in points) + pad + 1)
        y1 = min(height, max(point[1] for point in points) + pad + 1)

    local_shape = (y1 - y0, x1 - x0)
    cache_key = None
    if not force_full and supported and local_shape[0] * local_shape[1] <= _FOOTPRINT_CACHE_ENTRY_LIMIT:
        relative_start = None if start is None else (start[0] - x0, start[1] - y0)
        relative_end = (end[0] - x0, end[1] - y0)
        cache_key = (local_shape, relative_start, relative_end, radius, softness,
                     cv2.__version__, cv2.useOptimized(), ipp)
        with _FOOTPRINT_CACHE_LOCK:
            cached = _FOOTPRINT_CACHE.get(cache_key)
            if cached is not None:
                _FOOTPRINT_CACHE.move_to_end(cache_key)
                return x0, y0, cached.copy()

    layer = np.zeros(local_shape, dtype=np.uint8)
    _draw_brush(layer, start, end, radius, (x0, y0))
    if sigma:
        if weights is not None:
            try:
                # Separable filtering is fastest for moderate kernels; FFT
                # avoids quadratic work for a brush scaled to a large photo.
                if sigma >= 120 or layer.size > 2_000_000:
                    layer = _exact_fft_blur(layer, weights)
                else:
                    layer = _exact_fixedpoint_blur(layer, weights)
            except Exception:
                # No assumptions about unusual numerical backends or failures.
                return brush_footprint(shape, start, end, brush_size, brush_softness,
                                       force_full=True)
        else:
            layer = cv2.GaussianBlur(layer, (0, 0), sigmaX=sigma, sigmaY=sigma)
    if cache_key is not None:
        global _FOOTPRINT_CACHE_BYTES
        with _FOOTPRINT_CACHE_LOCK:
            old = _FOOTPRINT_CACHE.pop(cache_key, None)
            if old is not None:
                _FOOTPRINT_CACHE_BYTES -= old.nbytes
            _FOOTPRINT_CACHE[cache_key] = layer.copy()
            _FOOTPRINT_CACHE_BYTES += layer.nbytes
            while _FOOTPRINT_CACHE_BYTES > _FOOTPRINT_CACHE_LIMIT:
                _, evicted = _FOOTPRINT_CACHE.popitem(last=False)
                _FOOTPRINT_CACHE_BYTES -= evicted.nbytes
    return x0, y0, layer
