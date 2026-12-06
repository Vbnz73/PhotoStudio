"""Local, continuous, non-destructive feathering for grayscale foreground masks."""

from functools import lru_cache
from math import ceil
from typing import Optional, Tuple

import cv2
import numpy as np


Rect = Tuple[int, int, int, int]

# Matches the 10%-90% transition width of the previous [-radius, +radius]
# smoothstep on hard 0/255 edges while remaining C-infinity smooth, monotone
# and Lipschitz-1 on arbitrary 0..255 masks (including soft brush strokes).
_SIGMA_PER_RADIUS = 0.45
_MIN_SIGMA = 0.05
_APPLY_TILE_SIZE = 256


@lru_cache(maxsize=128)
def _gaussian_kernel_1d(sigma_key: int) -> Tuple[int, np.ndarray]:
    """Return ``(half_width, float64 1D normalized Gaussian kernel)``."""
    sigma = sigma_key / 10000.0
    half = max(1, int(ceil(3.0 * sigma)))
    ksize = half * 2 + 1
    kernel = cv2.getGaussianKernel(ksize, sigma, cv2.CV_64F).reshape(-1)
    total = float(kernel.sum())
    if total > 0.0:
        kernel = kernel / total
    return half, np.ascontiguousarray(kernel, dtype=np.float64)


class MaskFeather:
    """Derive a smooth, continuous feathered mask without altering raw input.

    Unlike a binary distance-transform restricted to ``mask in (0, 255)``,
    local separable Gaussian feathering acts smoothly across the entire
    ``0..255`` range:

    * flat ``0`` and ``255`` interiors are skipped untouched (no contour drift);
    * changing any pixel by ``±1`` (e.g. ``255 -> 254`` or ``0 -> 1`` from a
      soft brush tail) changes the output by at most ``1`` (no abrupt cliffs);
    * non-negative weights guarantee strict monotonicity — erasing never makes
      a feathered edge pixel more opaque, and painting never makes it more
      transparent;
    * ``apply_region`` uses an exact halo of ``half`` pixels with
      ``BORDER_REPLICATE``, matching ``apply`` bit-for-bit on any rectangle.
    """

    def __init__(self, max_width_fraction: float = 0.005):
        self.max_width_fraction = max(0.0, float(max_width_fraction))
        self.reset()

    def reset(self) -> None:
        self._shape: Optional[Tuple[int, int]] = None
        self._max_radius = 0.0
        self._max_half = 0
        self._protected_exclusion: Optional[np.ndarray] = None
        self._ready = False

    @property
    def ready(self) -> bool:
        return self._ready

    @staticmethod
    def _validate_mask(mask: np.ndarray) -> np.ndarray:
        result = np.asarray(mask)
        if result.ndim != 2:
            raise ValueError("MaskFeather expects a two-dimensional mask")
        if result.dtype != np.uint8:
            result = np.clip(result, 0, 255).astype(np.uint8)
        return np.ascontiguousarray(result)

    def _radius_for_shape(self, shape: Tuple[int, int]) -> float:
        height, width = shape
        return self.max_width_fraction * min(height, width)

    @staticmethod
    def _sigma_for_radius(radius: float) -> float:
        return float(radius) * _SIGMA_PER_RADIUS

    @classmethod
    def _kernel_for_radius(cls, radius: float) -> Tuple[int, Optional[np.ndarray]]:
        sigma = cls._sigma_for_radius(radius)
        if sigma < _MIN_SIGMA:
            return 0, None
        sigma_key = max(1, int(round(sigma * 10000.0)))
        return _gaussian_kernel_1d(sigma_key)

    @staticmethod
    def _make_protected_exclusion(
        mask_shape: Tuple[int, int],
        protected_mask,
        pad_px: int,
    ) -> Optional[np.ndarray]:
        if protected_mask is None:
            return None
        protected = np.asarray(protected_mask)
        if protected.shape != mask_shape:
            return None

        protected_bin = (protected > 0).astype(np.uint8)
        if not np.any(protected_bin):
            return None

        pad = max(1, int(pad_px) + 1)
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE,
            (pad * 2 + 1, pad * 2 + 1),
        )
        return cv2.dilate(protected_bin, kernel) > 0

    @staticmethod
    def _clip_rect(rect: Rect, width: int, height: int) -> Rect:
        x, y, rect_width, rect_height = rect
        left = max(0, min(width, int(x)))
        top = max(0, min(height, int(y)))
        right = max(left, min(width, int(x + rect_width)))
        bottom = max(top, min(height, int(y + rect_height)))
        return left, top, right, bottom

    def prepare(self, mask: np.ndarray, protected_mask=None) -> None:
        """Initialize cached shape, halo width, and protected-corner exclusion."""
        source = self._validate_mask(mask)
        self.reset()
        self._shape = source.shape
        self._max_radius = self._radius_for_shape(source.shape)
        self._max_half, _ = self._kernel_for_radius(self._max_radius)
        if self._max_half > 0:
            self._protected_exclusion = self._make_protected_exclusion(
                source.shape, protected_mask, self._max_half
            )
        self._ready = True

    def update_region(
        self,
        mask: np.ndarray,
        changed_rect: Rect,
        protected_mask=None,
    ) -> Rect:
        """Return the exact rectangle whose feathered pixels can change."""
        source = self._validate_mask(mask)
        if not self._ready or source.shape != self._shape:
            self.prepare(source, protected_mask)
            return (0, 0, source.shape[1], source.shape[0])

        height, width = source.shape
        bx0, by0, bx1, by1 = self._clip_rect(changed_rect, width, height)
        if bx0 >= bx1 or by0 >= by1:
            return (0, 0, 0, 0)

        pad = self._max_half
        ux0, uy0, ux1, uy1 = self._clip_rect(
            (bx0 - pad, by0 - pad, (bx1 - bx0) + pad * 2, (by1 - by0) + pad * 2),
            width,
            height,
        )
        return (ux0, uy0, ux1 - ux0, uy1 - uy0)

    def _blur_box(
        self,
        source: np.ndarray,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        half: int,
        kernel: np.ndarray,
    ) -> np.ndarray:
        height, width = source.shape
        cx0 = max(0, x0 - half)
        cy0 = max(0, y0 - half)
        cx1 = min(width, x1 + half)
        cy1 = min(height, y1 + half)
        ctx = source[cy0:cy1, cx0:cx1]
        if int(ctx.min()) == int(ctx.max()):
            # Constant region (e.g. solid background 0 or solid foreground 255):
            # normalized kernel leaves every pixel strictly unchanged.
            return source[y0:y1, x0:x1].copy()

        filtered = cv2.sepFilter2D(
            ctx.astype(np.float64),
            cv2.CV_64F,
            kernel,
            kernel,
            borderType=cv2.BORDER_REPLICATE,
        )
        core = filtered[y0 - cy0:y1 - cy0, x0 - cx0:x1 - cx0]
        result = np.clip(np.rint(core), 0, 255).astype(np.uint8)
        if self._protected_exclusion is not None:
            excl = self._protected_exclusion[y0:y1, x0:x1]
            if np.any(excl):
                raw_core = source[y0:y1, x0:x1]
                result[excl] = raw_core[excl]
        return result

    def apply_region(
        self,
        mask: np.ndarray,
        percentage: int,
        rect: Rect,
        protected_mask=None,
    ) -> np.ndarray:
        """Derive the exact same feathered pixels as ``apply`` in one ROI."""
        source = self._validate_mask(mask)
        height, width = source.shape
        x0, y0, x1, y1 = self._clip_rect(rect, width, height)
        if x0 >= x1 or y0 >= y1:
            return source[y0:y1, x0:x1].copy()
        value = max(0, min(100, int(percentage)))
        if value == 0:
            return source[y0:y1, x0:x1].copy()
        if not self._ready or source.shape != self._shape:
            self.prepare(source, protected_mask)

        radius = self._max_radius * (value / 100.0)
        half, kernel = self._kernel_for_radius(radius)
        if kernel is None or half <= 0:
            return source[y0:y1, x0:x1].copy()

        # Process large ROIs in bounded tiles so uniform 0/255 areas are skipped.
        rw, rh = x1 - x0, y1 - y0
        if rw <= _APPLY_TILE_SIZE * 2 and rh <= _APPLY_TILE_SIZE * 2:
            return self._blur_box(source, x0, y0, x1, y1, half, kernel)

        output = np.empty((rh, rw), dtype=np.uint8)
        for ty in range(y0, y1, _APPLY_TILE_SIZE):
            ty1 = min(y1, ty + _APPLY_TILE_SIZE)
            oy0, oy1 = ty - y0, ty1 - y0
            for tx in range(x0, x1, _APPLY_TILE_SIZE):
                tx1 = min(x1, tx + _APPLY_TILE_SIZE)
                ox0, ox1 = tx - x0, tx1 - x0
                output[oy0:oy1, ox0:ox1] = self._blur_box(
                    source, tx, ty, tx1, ty1, half, kernel
                )
        return output

    def apply(
        self,
        mask: np.ndarray,
        percentage: int,
        protected_mask=None,
    ) -> np.ndarray:
        """Return a fresh mask with continuous local Gaussian edge feathering."""
        source = self._validate_mask(mask)
        height, width = source.shape
        return self.apply_region(
            source, percentage, (0, 0, width, height), protected_mask
        )
