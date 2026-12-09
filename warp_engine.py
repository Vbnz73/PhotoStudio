"""Пластика PhotoStudio через единственный нативный GEGL Warp backend."""
from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

import numpy as np
from PySide6.QtGui import QImage

from develop_engine import qimage_to_rgba, rgba_to_qimage

_LOG = logging.getLogger(__name__)
_diagnostics = None
_error_handler = None
_reported_failures = set()


def set_error_handler(handler) -> None:
    """Register a UI-safe emitter for user-visible GEGL failures."""
    global _error_handler
    _error_handler = handler


def _record_warp_failure(exc: Exception, *, stage: str, user_message: str) -> None:
    global _diagnostics
    try:
        if _diagnostics is None:
            from diagnostics import PhotoDiagnostics
            _diagnostics = PhotoDiagnostics()
        _diagnostics.event(
            "warp.gegl_failed", stage=stage,
            error_type=type(exc).__name__, error=str(exc),
        )
    except Exception:
        pass
    if user_message not in _reported_failures:
        _reported_failures.add(user_message)
        if _error_handler is not None:
            try:
                _error_handler(user_message)
            except Exception:
                _LOG.exception("Failed to notify the UI about GEGL Warp failure")


def empty_warp() -> Dict[str, List]:
    return {"strokes": [], "protection": []}


def is_neutral_warp(recipe: Optional[Dict]) -> bool:
    return not recipe or not recipe.get("strokes")


def _affected_region(strokes, protection, width: int, height: int):
    """Ограничивающая область рецепта; геометрия, не отдельный warp-движок."""
    boxes = []
    for stroke in strokes:
        points = np.asarray(stroke.get("points", ()), dtype=np.float32)
        if points.size == 0 or points.ndim != 2 or points.shape[1] != 2:
            # Force routing through GEGL validation rather than the mask path's
            # ordinary affine shortcut; malformed old recipes must not be
            # treated as if their warp were absent.
            boxes.append((0.0, 0.0, float(max(0, width - 1)), float(max(0, height - 1))))
            continue
        radius = max(1.0, float(stroke.get("radius", 40.0)))
        boxes.append((float(points[:, 0].min()) - radius,
                      float(points[:, 1].min()) - radius,
                      float(points[:, 0].max()) + radius,
                      float(points[:, 1].max()) + radius))
    for area in protection:
        radius = max(1.0, float(area.get("radius", 40.0)))
        cx, cy = float(area["x"]), float(area["y"])
        boxes.append((cx - radius, cy - radius, cx + radius, cy + radius))
    if not boxes:
        return None
    left = max(0, int(np.floor(min(box[0] for box in boxes))))
    top = max(0, int(np.floor(min(box[1] for box in boxes))))
    right = min(width, int(np.ceil(max(box[2] for box in boxes))) + 1)
    bottom = min(height, int(np.ceil(max(box[3] for box in boxes))) + 1)
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


class WarpBackendError(RuntimeError):
    """User-visible failure; never converted to a different warp algorithm."""


def _backend_error(exc: Exception) -> WarpBackendError:
    detail = str(exc).strip() or type(exc).__name__
    return WarpBackendError(
        "Пластика GEGL не выполнена. Проверьте GEGL runtime и ABI v2. "
        f"Подробности: {detail}"
    )


def warp_source_coords(xx: np.ndarray, yy: np.ndarray, recipe: Optional[Dict],
                       width: int, height: int):
    """Преобразовать видимые точки в source coords по полю самого GEGL Warp.

    Это то же самое float2 поле, которое GEGL использует для рендера пикселей;
    отдельной CPU-формулы и fallback-маршрута нет.
    """
    xx_f = np.asarray(xx, dtype=np.float32)
    yy_f = np.asarray(yy, dtype=np.float32)
    if is_neutral_warp(recipe) or xx_f.size == 0:
        return xx_f.copy(), yy_f.copy(), np.zeros(xx_f.shape, dtype=bool)
    try:
        from gegl_warp_backend import displacement_for_recipe
        field = displacement_for_recipe(recipe or {}, int(width), int(height))
    except Exception as exc:
        _LOG.exception("GEGL Warp field request failed while mapping image coordinates")
        failure = _backend_error(exc)
        _record_warp_failure(
            exc, stage="coordinate_field", user_message=str(failure)
        )
        raise failure from exc
    qx = np.clip(xx_f, 0.0, float(max(0, int(width) - 1)))
    qy = np.clip(yy_f, 0.0, float(max(0, int(height) - 1)))
    x0 = np.floor(qx).astype(np.int32)
    y0 = np.floor(qy).astype(np.int32)
    x1 = np.minimum(x0 + 1, int(width) - 1)
    y1 = np.minimum(y0 + 1, int(height) - 1)
    fx = (qx - x0)[..., None]
    fy = (qy - y0)[..., None]
    top = field[y0, x0] * (1.0 - fx) + field[y0, x1] * fx
    bottom = field[y1, x0] * (1.0 - fx) + field[y1, x1] * fx
    sampled = top * (1.0 - fy) + bottom * fy
    src_x = xx_f + sampled[..., 0]
    src_y = yy_f + sampled[..., 1]
    moved = (sampled[..., 0] != 0.0) | (sampled[..., 1] != 0.0)
    return src_x.astype(np.float32, copy=False), src_y.astype(np.float32, copy=False), moved


class WarpEngine:
    """GEGL ABI v2 is mandatory for every non-neutral plasticity operation."""

    @staticmethod
    def apply(image: QImage, recipe: Optional[Dict], *, diagnostic: bool = True) -> QImage:
        if is_neutral_warp(recipe):
            return image
        try:
            from gegl_warp_backend import availability, process_rgba
            ready, detail = availability()
            if not ready:
                raise RuntimeError(detail)
            rgba = qimage_to_rgba(image)
            out, _field = process_rgba(rgba, recipe or {}, diagnostic=diagnostic)
            return rgba_to_qimage(out)
        except WarpBackendError:
            raise
        except Exception as exc:
            _LOG.exception("GEGL Warp v2 image processing failed")
            failure = _backend_error(exc)
            _record_warp_failure(
                exc, stage="image_processing", user_message=str(failure)
            )
            raise failure from exc
