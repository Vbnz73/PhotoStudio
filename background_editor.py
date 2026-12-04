"""Full-resolution, sequential background-mask work away from the GUI thread."""

from copy import deepcopy
import cv2
import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QPainter

from layer_recipe import (
    RECIPE_KEY,
    apply_recipe,
    is_neutral_geometry,
    is_neutral_recipe,
    is_neutral_retouch,
    is_neutral_warp,
    recipe_fingerprint,
)
from photo_document import CompositeRenderer


_TILE_SIZE = 256
_HISTORY_PATCH_MAX = 768


def _history_regions(tiles):
    """Merge adjacent saved tiles into bounded patches, never a huge union."""
    runs = []
    for x, y, before, _ in sorted(tiles, key=lambda tile: (tile[1], tile[0])):
        height, width = before.shape
        if (runs and runs[-1][1] == y and runs[-1][3] == height
                and runs[-1][0] + runs[-1][2] == x
                and runs[-1][2] + width <= _HISTORY_PATCH_MAX):
            old_x, old_y, old_width, old_height = runs[-1]
            runs[-1] = (old_x, old_y, old_width + width, old_height)
        else:
            runs.append((x, y, width, height))
    regions = []
    last_by_width = {}
    for x, y, width, height in runs:
        key = (x, width)
        index = last_by_width.get(key)
        if index is not None:
            old_x, old_y, old_width, old_height = regions[index]
            if old_y + old_height == y and old_height + height <= _HISTORY_PATCH_MAX:
                regions[index] = (old_x, old_y, old_width, old_height + height)
                continue
        last_by_width[key] = len(regions)
        regions.append((x, y, width, height))
    return regions


def _union(first, second):
    if first is None:
        return second
    if second is None:
        return first
    x0 = min(first[0], second[0])
    y0 = min(first[1], second[1])
    x1 = max(first[0] + first[2], second[0] + second[2])
    y1 = max(first[1] + first[3], second[1] + second[3])
    return (x0, y0, x1 - x0, y1 - y0)


class BrushSession:
    """Worker-owned editable mask, feather cache and immutable layer snapshots.

    All methods except construction are called sequentially by one worker.
    The UI owns its separate mask and applies only the returned dirty patches.
    Layer QImages are shallow copy-on-write snapshots: the worker never mutates
    them, and cannot read GUI widgets or QPixmaps.
    """

    def __init__(self, mask, protected, feather, border, document):
        self.mask = mask.copy()
        self.protected = protected if protected is not None and protected.shape == mask.shape else None
        self.feather = feather
        self.border = int(border)
        self.renderer = CompositeRenderer()
        self.layers = ()
        self.layer_fingerprint = None
        self._working_has_spatial_transform = False
        self._force_composite_refresh = False
        self.refresh_layers(document, initial=True)
        self._stroke_tiles = {}
        self._protection_checked = False

    @staticmethod
    def fingerprint(document):
        # The working mask changes on every patch; the worker derives it from
        # its own mask. All other layer changes invalidate the snapshot.
        return tuple((id(layer), layer._image.cacheKey(),
                      None if layer.layer_id == "working-image" else layer._mask.cacheKey(),
                      layer.visible, layer.opacity,
                      recipe_fingerprint(layer._metadata.get(RECIPE_KEY)))
                     for layer in document.layers)

    def refresh_layers(self, document, *, initial=False):
        """Replace immutable layer snapshots only while no task is running."""
        self.layer_fingerprint = self.fingerprint(document)
        self._working_has_spatial_transform = False
        snapshots = []
        for layer in document.layers:
            recipe = deepcopy(layer._metadata.get(RECIPE_KEY))
            if layer.layer_id == "working-image":
                if recipe and (
                    not is_neutral_geometry(recipe.get("geometry"))
                    or not is_neutral_warp(recipe.get("warp"))
                    or not is_neutral_retouch(recipe.get("retouch"))
                ):
                    self._working_has_spatial_transform = True
                snapshots.append(
                    (layer.layer_id, QImage(layer._image), None,
                     layer.visible, layer.opacity, recipe)
                )
            else:
                processed = self.renderer._processed_layer(layer)
                snapshots.append(
                    (layer.layer_id, QImage(processed), None,
                     layer.visible, layer.opacity, None)
                )
        self.layers = tuple(snapshots)
        if not initial:
            self._force_composite_refresh = True

    def _capture(self, stroke_id, rect):
        if stroke_id is None or rect is None:
            return
        x, y, width, height = rect
        if width <= 0 or height <= 0:
            return
        height_all, width_all = self.mask.shape
        tiles = self._stroke_tiles.setdefault(stroke_id, {})
        for top in range((y // _TILE_SIZE) * _TILE_SIZE, y + height, _TILE_SIZE):
            for left in range((x // _TILE_SIZE) * _TILE_SIZE, x + width, _TILE_SIZE):
                key = (left, top)
                if key not in tiles:
                    tiles[key] = self.mask[top:min(top + _TILE_SIZE, height_all),
                                           left:min(left + _TILE_SIZE, width_all)].copy()

    def finish_stroke(self, stroke_id):
        """Return one undoable operation, with each touched tile captured once."""
        tiles = []
        for (left, top), before in self._stroke_tiles.pop(stroke_id, {}).items():
            after = self.mask[top:top + before.shape[0], left:left + before.shape[1]].copy()
            if not np.array_equal(before, after):
                tiles.append((left, top, before, after))
        return tiles

    def _normalize_protection(self, stroke_id):
        if self._protection_checked or self.protected is None:
            self._protection_checked = True
            return None
        self._protection_checked = True
        violation = cv2.compare(self.mask, self.protected, cv2.CMP_LT)
        x, y, width, height = cv2.boundingRect(violation)
        if not width or not height:
            return None
        rect = (x, y, width, height)
        self._capture(stroke_id, rect)
        np.maximum(self.mask, self.protected, out=self.mask)
        return rect

    def apply(self, footprint, brush_type, stroke_id=None):
        """Apply one original OpenCV footprint and return exact dirty pixels."""
        x, y, brush = footprint
        if brush_type not in ("paint", "erase"):
            return None
        height, width = brush.shape
        region = np.s_[y:y + height, x:x + width]
        if self.protected is not None:
            brush[self.protected[region] > 0] = 0
        bx, by, bw, bh = cv2.boundingRect(brush)
        brush_rect = (x + bx, y + by, bw, bh) if bw and bh else None
        self._capture(stroke_id, brush_rect)
        normalized = self._normalize_protection(stroke_id)
        if brush_rect is None and normalized is None:
            if self._force_composite_refresh:
                return self._make_patch((0, 0, self.mask.shape[1], self.mask.shape[0]))
            return None
        before = self.mask[region].copy() if brush_rect is not None else None
        if brush_type == "paint":
            np.maximum(self.mask[region], brush, out=self.mask[region])
        else:
            np.minimum(self.mask[region], 255 - brush, out=self.mask[region])
        if normalized is None and np.array_equal(before, self.mask[region]):
            if self._force_composite_refresh:
                return self._make_patch((0, 0, self.mask.shape[1], self.mask.shape[0]))
            return None
        return self._make_patch(_union(brush_rect, normalized))

    def restore(self, tiles, *, redo, emit=None):
        """Restore exact tile pixels; optionally stream bounded GUI patches."""
        dirty = None
        for x, y, before, after in tiles:
            image = after if redo else before
            h, w = image.shape
            self.mask[y:y + h, x:x + w] = image
            dirty = _union(dirty, (x, y, w, h))
        if dirty is None:
            return None
        # An undo may restore previously unnormalized protected pixels. The
        # next brush must enforce the same full-mask rule as the original path.
        self._protection_checked = False
        if emit is None:
            return self._make_patch(dirty)
        for rect in _history_regions(tiles):
            patch = self._make_patch(rect)
            emit(patch)
            if patch["rect"] == (0, 0, self.mask.shape[1], self.mask.shape[0]):
                # A cache/layer rebuild already refreshed the entire canvas.
                break
        return None

    def _make_patch(self, changed_rect):
        if self._force_composite_refresh:
            changed_rect = (0, 0, self.mask.shape[1], self.mask.shape[0])
            self._force_composite_refresh = False
        # Match the existing cache lifecycle even at zero border: a previously
        # prepared cache must follow edits so that a later slider change uses
        # exactly the same distances as the established full-render path.
        if self.feather.ready:
            feather_dirty = self.feather.update_region(self.mask, changed_rect, self.protected)
        else:
            self.feather.reset()
            feather_dirty = None
        if self.border and feather_dirty is None:
            self.feather.prepare(self.mask, self.protected)
            feather_dirty = (0, 0, self.mask.shape[1], self.mask.shape[0])
        dirty = feather_dirty if self.border else changed_rect
        if self._working_has_spatial_transform:
            dirty = (0, 0, self.mask.shape[1], self.mask.shape[0])
        x, y, width, height = dirty
        feathered = self.feather.apply_region(self.mask, self.border, dirty, self.protected)
        image = self._render_region(dirty, feathered)
        return {
            "rect": dirty,
            "mask": self.mask[y:y + height, x:x + width].copy(),
            "feathered": feathered,
            "image": image,
        }

    def _render_region(self, rect, feathered):
        x, y, width, height = rect
        bounds = QRect(x, y, width, height)
        replacement_mask = QImage(
            feathered.data, width, height, feathered.strides[0],
            QImage.Format.Format_Grayscale8,
        ).copy()
        result = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        try:
            for layer_id, image, _layer_mask, visible, opacity, recipe in self.layers:
                if not visible or opacity <= 0:
                    continue
                if layer_id == "working-image":
                    if recipe and not is_neutral_recipe(recipe):
                        if self._working_has_spatial_transform:
                            masked_full = self.renderer._masked_image(image, replacement_mask)
                            local = apply_recipe(masked_full, recipe).copy(bounds)
                        else:
                            masked_local = self.renderer._masked_image(
                                image.copy(bounds), replacement_mask
                            )
                            local = apply_recipe(masked_local, recipe)
                    else:
                        local = self.renderer._masked_image(image.copy(bounds), replacement_mask)
                else:
                    local = image.copy(bounds)
                local = local.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
                painter.setOpacity(opacity)
                painter.drawImage(0, 0, local)
        finally:
            painter.end()
        return result
