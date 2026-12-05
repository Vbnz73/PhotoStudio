"""Pixel-accurate sheet geometry shared by preview, image export and printing.

The photo raster is never resized to fit a sheet. Sheet dimensions, margins
and gaps use the export module's ceil-to-pixels rule at the photo's PPI.
Automatic grids are horizontally centred and start at the top margin. Sparse
cell overrides retain holes and independently moved photos without allocating
an object for every cell of a potentially large regular grid.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Context, Decimal, InvalidOperation, localcontext
from functools import cached_property
from typing import TYPE_CHECKING, Iterator, Optional

from photo_export import ExportSize, calculate_export_size, estimate_print_size_mm, set_image_dpi

if TYPE_CHECKING:
    from PySide6.QtGui import QImage


@dataclass(frozen=True)
class PixelRect:
    """An integer rectangle with exclusive right and bottom edges."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def intersects(self, other: PixelRect) -> bool:
        return (self.x < other.right and other.x < self.right and
                self.y < other.bottom and other.y < self.bottom)

    def contains(self, other: PixelRect) -> bool:
        return (self.x <= other.x and self.y <= other.y and
                other.right <= self.right and other.bottom <= self.bottom)

    def intersection(self, other: PixelRect) -> Optional[PixelRect]:
        left, top = max(self.x, other.x), max(self.y, other.y)
        right, bottom = min(self.right, other.right), min(self.bottom, other.bottom)
        return PixelRect(left, top, right - left, bottom - top) if left < right and top < bottom else None

    def expanded(self, amount: int) -> PixelRect:
        return PixelRect(self.x - amount, self.y - amount,
                         self.width + 2 * amount, self.height + 2 * amount)


@dataclass(frozen=True)
class AdvertisingBlock:
    """A portable text/logo block; its PNG is optional and never changes photos."""

    rect: PixelRect
    text: str = ""
    logo_png: bytes = b""
    font_pt: float = 10.0


MARK_STYLES = frozenset({"none", "ordinary", "lines", "crosses"})


@dataclass(frozen=True)
class PrintLayout:
    sheet_size: ExportSize
    photo_size: ExportSize  # Dimensions after the optional 90-degree rotation.
    left_px: int
    right_px: int
    top_px: int
    bottom_px: int
    gap_x_px: int
    gap_y_px: int
    max_columns: int
    max_rows: int
    columns: int
    rows: int
    origin_x: int
    origin_y: int
    mark_length_px: int
    mark_offset_px: int
    mark_thickness_px: int
    show_crop_marks: bool
    sheet_width_mm: Decimal = Decimal(0)   # The requested, not rounded-up, paper.
    sheet_height_mm: Decimal = Decimal(0)
    mark_style: str = "ordinary"
    rotated: bool = False
    hidden_slots: frozenset[tuple[int, int]] = frozenset()
    # A row-major prefix plus sparse additions represents partial grids without
    # allocating one Python object per empty cell on very large sheets.
    slot_limit: Optional[int] = None
    extra_slots: frozenset[tuple[int, int]] = frozenset()
    # (row, column, absolute sheet x, absolute sheet y), only for moved cells.
    moved_positions: tuple[tuple[int, int, int, int], ...] = ()
    # Used for printing a selected block without materialising all other cells.
    only_slots: Optional[frozenset[tuple[int, int]]] = None
    # Keep exactly the marks shown on the full sheet for selected-block output.
    mark_reference: Optional[PrintLayout] = None
    advertisement: Optional[AdvertisingBlock] = None

    @cached_property
    def position_map(self):
        return {(row, col): (x, y) for row, col, x, y in self.moved_positions}

    def valid_slot(self, row: int, column: int) -> bool:
        return 0 <= row < self.rows and 0 <= column < self.columns

    @property
    def effective_limit(self) -> int:
        capacity = self.columns * self.rows
        return capacity if self.slot_limit is None else min(max(0, self.slot_limit), capacity)

    def occupied(self, row: int, column: int) -> bool:
        key = (row, column)
        return (self.valid_slot(row, column) and key not in self.hidden_slots and
                (row * self.columns + column < self.effective_limit or key in self.extra_slots) and
                (self.only_slots is None or key in self.only_slots))

    @property
    def count(self) -> int:
        if self.only_slots is not None:
            return sum(self.occupied(row, col) for row, col in self.only_slots)
        limit = self.effective_limit
        hidden = sum(self.valid_slot(row, col) and row * self.columns + col < limit
                     for row, col in self.hidden_slots)
        extras = sum(self.valid_slot(row, col) and row * self.columns + col >= limit and
                     (row, col) not in self.hidden_slots for row, col in self.extra_slots)
        return limit - hidden + extras

    @property
    def grid_width(self) -> int:
        return (self.columns * self.photo_size.width_px +
                max(0, self.columns - 1) * self.gap_x_px)

    @property
    def grid_height(self) -> int:
        return (self.rows * self.photo_size.height_px +
                max(0, self.rows - 1) * self.gap_y_px)

    @property
    def working_rect(self) -> PixelRect:
        return PixelRect(self.left_px, self.top_px,
                         max(0, self.sheet_size.width_px - self.left_px - self.right_px),
                         max(0, self.sheet_size.height_px - self.top_px - self.bottom_px))

    @property
    def sheet_rect(self) -> PixelRect:
        return PixelRect(0, 0, self.sheet_size.width_px, self.sheet_size.height_px)

    @property
    def regular_full_grid(self) -> bool:
        return (self.effective_limit == self.columns * self.rows and not self.hidden_slots and
                not self.moved_positions and self.only_slots is None)

    def cell_rect(self, row: int, column: int) -> PixelRect:
        if not self.valid_slot(row, column):
            raise IndexError("Ячейка находится за пределами раскладки")
        return PixelRect(
            self.origin_x + column * (self.photo_size.width_px + self.gap_x_px),
            self.origin_y + row * (self.photo_size.height_px + self.gap_y_px),
            self.photo_size.width_px, self.photo_size.height_px,
        )

    def photo_rect(self, row: int, column: int) -> PixelRect:
        base = self.cell_rect(row, column)
        x, y = self.position_map.get((row, column), (base.x, base.y))
        return PixelRect(x, y, base.width, base.height)

    def photos(self) -> Iterator[tuple[int, int, PixelRect]]:
        if self.only_slots is not None:
            for row, column in sorted(self.only_slots):
                if self.occupied(row, column):
                    yield row, column, self.photo_rect(row, column)
            return
        if not self.columns:
            return
        for index in range(self.effective_limit):
            row, column = divmod(index, self.columns)
            if self.occupied(row, column):
                yield row, column, self.photo_rect(row, column)
        for row, column in sorted(self.extra_slots):
            if (self.valid_slot(row, column) and row * self.columns + column >= self.effective_limit
                    and self.occupied(row, column)):
                yield row, column, self.photo_rect(row, column)

    def photo_rectangles(self) -> Iterator[PixelRect]:
        for _, _, rect in self.photos():
            yield rect

    def intersecting_photos(self, area: PixelRect, *, ignore=None):
        """Find overlapping grid or moved photos without scanning the whole grid."""
        if area.width <= 0 or area.height <= 0:
            return
        for (row, col), (x, y) in self.position_map.items():
            if (row, col) == ignore or not self.occupied(row, col):
                continue
            rect = PixelRect(x, y, self.photo_size.width_px, self.photo_size.height_px)
            if rect.intersects(area):
                yield row, col, rect
        if not self.rows or not self.columns:
            return
        width, height = self.photo_size.width_px, self.photo_size.height_px
        step_x, step_y = width + self.gap_x_px, height + self.gap_y_px
        first_col = max(0, (area.x - self.origin_x - width) // step_x + 1)
        last_col = min(self.columns - 1, (area.right - 1 - self.origin_x) // step_x)
        first_row = max(0, (area.y - self.origin_y - height) // step_y + 1)
        last_row = min(self.rows - 1, (area.bottom - 1 - self.origin_y) // step_y)
        for row in range(first_row, last_row + 1):
            for col in range(first_col, last_col + 1):
                if ((row, col) == ignore or (row, col) in self.position_map or
                        not self.occupied(row, col)):
                    continue
                rect = self.cell_rect(row, col)
                if rect.intersects(area):
                    yield row, col, rect

    def can_place(self, row: int, column: int, x: int, y: int) -> bool:
        if (not self.valid_slot(row, column) or any(isinstance(value, bool) or not isinstance(value, int)
                                                    for value in (x, y))):
            return False
        rect = PixelRect(x, y, self.photo_size.width_px, self.photo_size.height_px)
        if not self.working_rect.contains(rect):
            return False
        if self.advertisement and rect.intersects(self.advertisement.rect):
            return False
        return next(self.intersecting_photos(rect, ignore=(row, column)), None) is None

    @property
    def validation_errors(self) -> tuple[str, ...]:
        """Detect invalid manual placements without resetting the user's work."""
        errors = []
        for (row, col), (x, y) in self.position_map.items():
            if not self.occupied(row, col):
                continue
            rect = PixelRect(x, y, self.photo_size.width_px, self.photo_size.height_px)
            if not self.working_rect.contains(rect):
                errors.append("Перемещённое фото находится за пределами рабочей области.")
                break
            if next(self.intersecting_photos(rect, ignore=(row, col)), None) is not None:
                errors.append("Фотографии перекрываются; переместите их или распределите автоматически.")
                break
        ad = self.advertisement
        if ad:
            if (ad.rect.width <= 0 or ad.rect.height <= 0 or
                    not self.working_rect.contains(ad.rect)):
                errors.append("Рекламный блок должен целиком находиться внутри полей листа.")
            elif next(self.intersecting_photos(ad.rect), None) is not None:
                errors.append("Рекламный блок перекрывает фотографию; измените его положение или число фото.")
            elif self.show_crop_marks:
                # Check only nearby cells rather than every mark on a large sheet.
                extent = self.mark_length_px + self.mark_offset_px + self.mark_thickness_px + 1
                for row, col, rect in self.intersecting_photos(ad.rect.expanded(extent)):
                    for mark in self._marks_for_photo(row, col, rect):
                        if mark.intersects(ad.rect):
                            errors.append("Рекламный блок перекрывает метки реза; измените его положение.")
                            break
                    if errors:
                        break
        return tuple(errors)

    def _clip(self, rect: PixelRect) -> Optional[PixelRect]:
        return rect.intersection(self.sheet_rect)

    def _ordinary_candidates(self, row: int, col: int, rect: PixelRect, *, grid_limits=False):
        length, offset, thick = self.mark_length_px, self.mark_offset_px, self.mark_thickness_px
        if grid_limits:
            left_space = rect.x if col == 0 else self.gap_x_px // 2
            right_space = (self.sheet_size.width_px - rect.right if col == self.columns - 1
                           else self.gap_x_px - self.gap_x_px // 2)
            top_space = rect.y if row == 0 else self.gap_y_px // 2
            bottom_space = (self.sheet_size.height_px - rect.bottom if row == self.rows - 1
                            else self.gap_y_px - self.gap_y_px // 2)
            left_len, right_len, top_len, bottom_len = (
                min(length, max(0, space - offset))
                for space in (left_space, right_space, top_space, bottom_space)
            )
        else:
            left_len = right_len = top_len = bottom_len = length
        for x in (rect.x, rect.right):
            yield PixelRect(x - thick // 2, rect.y - offset - top_len, thick, top_len)
            yield PixelRect(x - thick // 2, rect.bottom + offset, thick, bottom_len)
        for y in (rect.y, rect.bottom):
            yield PixelRect(rect.x - offset - left_len, y - thick // 2, left_len, thick)
            yield PixelRect(rect.right + offset, y - thick // 2, right_len, thick)

    def _edge_candidates(self, rect: PixelRect):
        t, arm = self.mark_thickness_px, self.mark_length_px
        if self.mark_style == "lines":
            # The right/bottom cuts are the exclusive edges of the photo.
            yield PixelRect(rect.x - t // 2, rect.y - t // 2, rect.width + t, t)
            yield PixelRect(rect.x - t // 2, rect.bottom - t // 2, rect.width + t, t)
            yield PixelRect(rect.x - t // 2, rect.y - t // 2, t, rect.height + t)
            yield PixelRect(rect.right - t // 2, rect.y - t // 2, t, rect.height + t)
        elif self.mark_style == "crosses":
            for x in (rect.x, rect.right):
                for y in (rect.y, rect.bottom):
                    yield PixelRect(x - arm, y - t // 2, 2 * arm + 1, t)
                    yield PixelRect(x - t // 2, y - arm, t, 2 * arm + 1)

    @staticmethod
    def _subtract(rect: PixelRect, obstacle: PixelRect):
        overlap = rect.intersection(obstacle)
        if not overlap:
            return [rect]
        parts = []
        if rect.y < overlap.y:
            parts.append(PixelRect(rect.x, rect.y, rect.width, overlap.y - rect.y))
        if overlap.bottom < rect.bottom:
            parts.append(PixelRect(rect.x, overlap.bottom, rect.width, rect.bottom - overlap.bottom))
        if rect.x < overlap.x:
            parts.append(PixelRect(rect.x, overlap.y, overlap.x - rect.x, overlap.height))
        if overlap.right < rect.right:
            parts.append(PixelRect(overlap.right, overlap.y, rect.right - overlap.right, overlap.height))
        return parts

    def _marks_for_photo(self, row: int, col: int, rect: PixelRect):
        if not self.show_crop_marks:
            return
        if self.mark_reference is not None:
            reference = self.mark_reference
            yield from reference._marks_for_photo(row, col, reference.photo_rect(row, col))
            return
        if self.mark_style in ("lines", "crosses"):
            for candidate in self._edge_candidates(rect):
                mark = self._clip(candidate)
                if mark:
                    yield mark
            return
        # In a regular grid half of each gap belongs to each neighbouring photo.
        regular = self.regular_full_grid
        for candidate in self._ordinary_candidates(row, col, rect, grid_limits=regular):
            mark = self._clip(candidate)
            if not mark:
                continue
            if regular:
                yield mark
                continue
            # With free placements, stop visible guides from painting over any photo.
            parts = [mark]
            for _, _, obstacle in self.intersecting_photos(mark):
                parts = [piece for part in parts for piece in self._subtract(part, obstacle)]
                if not parts:
                    break
            yield from parts

    @property
    def crop_marks_incomplete(self) -> bool:
        """Report missing ordinary marks or crosses clipped at the sheet edge."""
        if not self.show_crop_marks or not self.count:
            return False
        if self.mark_style == "ordinary" and self.regular_full_grid:
            spaces = [self.origin_x, self.sheet_size.width_px - self.origin_x - self.grid_width,
                      self.origin_y, self.sheet_size.height_px - self.origin_y - self.grid_height]
            if self.columns > 1:
                spaces.extend((self.gap_x_px // 2, self.gap_x_px - self.gap_x_px // 2))
            if self.rows > 1:
                spaces.extend((self.gap_y_px // 2, self.gap_y_px - self.gap_y_px // 2))
            return any(space <= self.mark_offset_px for space in spaces)
        if self.mark_style in ("lines", "crosses"):
            # In a regular grid only the outermost cells can touch a sheet edge.
            if self.regular_full_grid:
                rectangles = (self.cell_rect(row, col)
                              for row in {0, self.rows - 1}
                              for col in {0, self.columns - 1})
            else:
                rectangles = self.photo_rectangles()
            return any(not self.sheet_rect.contains(mark) for rect in rectangles
                       for mark in self._edge_candidates(rect))
        for row, col, rect in self.photos():
            for candidate in self._ordinary_candidates(row, col, rect):
                mark = self._clip(candidate)
                if not mark:
                    return True
                parts = [mark]
                for _, _, obstacle in self.intersecting_photos(mark):
                    parts = [piece for part in parts for piece in self._subtract(part, obstacle)]
                if not parts:
                    return True
        return False

    def crop_mark_rectangles(self) -> Iterator[PixelRect]:
        if not self.show_crop_marks or not self.count:
            return
        if self.regular_full_grid and self.mark_style == "ordinary":
            # Skip entire rows/columns with no space; important for dense grids.
            for row in range(self.rows):
                y = self.origin_y + row * (self.photo_size.height_px + self.gap_y_px)
                top = y if row == 0 else self.gap_y_px // 2
                bottom = (self.sheet_size.height_px - y - self.photo_size.height_px
                          if row == self.rows - 1 else self.gap_y_px - self.gap_y_px // 2)
                if top <= self.mark_offset_px and bottom <= self.mark_offset_px:
                    continue
                for col in range(self.columns):
                    rect = self.cell_rect(row, col)
                    for candidate in list(self._ordinary_candidates(row, col, rect, grid_limits=True))[:4]:
                        mark = self._clip(candidate)
                        if mark:
                            yield mark
            for col in range(self.columns):
                x = self.origin_x + col * (self.photo_size.width_px + self.gap_x_px)
                left = x if col == 0 else self.gap_x_px // 2
                right = (self.sheet_size.width_px - x - self.photo_size.width_px
                         if col == self.columns - 1 else self.gap_x_px - self.gap_x_px // 2)
                if left <= self.mark_offset_px and right <= self.mark_offset_px:
                    continue
                for row in range(self.rows):
                    rect = self.cell_rect(row, col)
                    for candidate in list(self._ordinary_candidates(row, col, rect, grid_limits=True))[4:]:
                        mark = self._clip(candidate)
                        if mark:
                            yield mark
            return
        for row, col, rect in self.photos():
            yield from self._marks_for_photo(row, col, rect)

    def content_bounds(self) -> Optional[PixelRect]:
        """Bounding box of printable content, excluding the white sheet background."""
        bounds = None

        def add(rect):
            nonlocal bounds
            if not rect or rect.width <= 0 or rect.height <= 0:
                return
            if bounds is None:
                bounds = rect
            else:
                x, y = min(bounds.x, rect.x), min(bounds.y, rect.y)
                right, bottom = max(bounds.right, rect.right), max(bounds.bottom, rect.bottom)
                bounds = PixelRect(x, y, right - x, bottom - y)

        if self.count and self.regular_full_grid:
            add(PixelRect(self.origin_x, self.origin_y, self.grid_width, self.grid_height))
            # Extremes of a regular grid are represented by outer/interior rows and columns.
            if self.show_crop_marks:
                for row in {0, self.rows // 2, self.rows - 1}:
                    for col in {0, self.columns // 2, self.columns - 1}:
                        rect = self.cell_rect(row, col)
                        for mark in self._marks_for_photo(row, col, rect):
                            add(mark)
        else:
            for rect in self.photo_rectangles():
                add(rect)
            for mark in self.crop_mark_rectangles():
                add(mark)
        if self.advertisement:
            add(self.advertisement.rect)
        return bounds


def layout_with_edits(layout: PrintLayout, *, hidden=(), positions=(), only_slots=None,
                      slot_limit=None, extra_slots=(), advertisement=None) -> PrintLayout:
    """Apply sparse cell edits. Invalid *positions* remain visible for correction."""
    hidden = frozenset(hidden)
    extras = frozenset(extra_slots)
    positions = tuple(positions)
    only = None if only_slots is None else frozenset(only_slots)
    if (slot_limit is not None and (isinstance(slot_limit, bool) or not isinstance(slot_limit, int)
                                    or not 0 <= slot_limit <= layout.columns * layout.rows)):
        raise ValueError("Некорректное число ячеек")
    for key in hidden | extras | (only or frozenset()):
        if (not isinstance(key, tuple) or len(key) != 2 or
                any(isinstance(v, bool) or not isinstance(v, int) for v in key) or
                not layout.valid_slot(*key)):
            raise ValueError("Некорректный номер ячейки")
    seen = set()
    for entry in positions:
        if (not isinstance(entry, tuple) or len(entry) != 4 or
                any(isinstance(v, bool) or not isinstance(v, int) for v in entry) or
                not layout.valid_slot(entry[0], entry[1]) or entry[:2] in seen):
            raise ValueError("Некорректное положение фотографии")
        seen.add(entry[:2])
    positions = tuple(sorted(positions))
    if advertisement is not None:
        if (not isinstance(advertisement, AdvertisingBlock) or
                not isinstance(advertisement.rect, PixelRect) or
                not isinstance(advertisement.text, str) or
                not isinstance(advertisement.logo_png, bytes) or
                not 1 <= advertisement.font_pt <= 200):
            raise ValueError("Некорректный рекламный блок")
    return replace(layout, hidden_slots=hidden, moved_positions=positions,
                   only_slots=only, slot_limit=slot_limit, extra_slots=extras,
                   advertisement=advertisement)


def selected_block(layout: PrintLayout, slots) -> PrintLayout:
    """Print only selected photographs and their marks, in their sheet positions."""
    selected = frozenset(key for key in slots if layout.occupied(*key))
    if not selected:
        raise ValueError("Выделите хотя бы одну фотографию для печати блока.")
    return replace(layout, only_slots=selected, mark_reference=layout, advertisement=None)


def _nonnegative_mm_to_px(value, dpi: int, name: str) -> int:
    """Convert a margin or gap with the existing export rounding and limits."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{name}: требуется число")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, OverflowError) as error:
        raise ValueError(f"{name}: некорректное число") from error
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{name}: требуется неотрицательное конечное число")
    if amount == 0:
        return 0
    with localcontext(Context(prec=28)):
        half_pixel_mm = estimate_print_size_mm(1, 1, dpi)[0] / Decimal(2)
    try:
        return calculate_export_size(amount, half_pixel_mm, "mm", dpi).width_px
    except ValueError as error:
        raise ValueError(f"{name}: {error}") from error


def calculate_print_layout(
    sheet_width_mm, sheet_height_mm, photo_size: ExportSize, *,
    top_mm=3, bottom_mm=3, left_mm=3, right_mm=3,
    gap_x_mm=2, gap_y_mm=2, columns: Optional[int] = None,
    rows: Optional[int] = None, show_crop_marks: bool = True,
    mark_style: str = "ordinary", rotate_photo: bool = False,
) -> PrintLayout:
    """Calculate the maximum or a requested grid, starting at the top margin.

    A photo rotates only on explicit request, by exactly 90 degrees. Manual
    values must fit; zero automatic capacity produces an empty layout.
    """
    if not isinstance(photo_size, ExportSize):
        raise TypeError("Для фотографии требуется ExportSize")
    validated_photo = calculate_export_size(photo_size.width_px, photo_size.height_px, "px", photo_size.dpi)
    if validated_photo != photo_size:
        raise ValueError("Параметры пикселей и PPI фотографии не согласованы")
    if not isinstance(rotate_photo, bool):
        raise ValueError("Поворот фотографии должен быть включён или выключен")
    if not isinstance(mark_style, str) or mark_style not in MARK_STYLES:
        raise ValueError("Неизвестный тип меток реза")
    if rotate_photo:
        validated_photo = calculate_export_size(photo_size.height_px, photo_size.width_px, "px", photo_size.dpi)
    dpi = photo_size.dpi
    sheet_size = calculate_export_size(sheet_width_mm, sheet_height_mm, "mm", dpi)
    top = _nonnegative_mm_to_px(top_mm, dpi, "Верхнее поле")
    bottom = _nonnegative_mm_to_px(bottom_mm, dpi, "Нижнее поле")
    left = _nonnegative_mm_to_px(left_mm, dpi, "Левое поле")
    right = _nonnegative_mm_to_px(right_mm, dpi, "Правое поле")
    gap_x = _nonnegative_mm_to_px(gap_x_mm, dpi, "Горизонтальный зазор")
    gap_y = _nonnegative_mm_to_px(gap_y_mm, dpi, "Вертикальный зазор")

    available_w = sheet_size.width_px - left - right
    available_h = sheet_size.height_px - top - bottom
    max_columns = ((available_w + gap_x) // (validated_photo.width_px + gap_x)
                   if available_w >= validated_photo.width_px else 0)
    max_rows = ((available_h + gap_y) // (validated_photo.height_px + gap_y)
                if available_h >= validated_photo.height_px else 0)
    if columns is None and rows is None:
        actual_columns, actual_rows = (max_columns, max_rows) if max_columns and max_rows else (0, 0)
    else:
        if (isinstance(columns, bool) or not isinstance(columns, int) or
                isinstance(rows, bool) or not isinstance(rows, int)):
            raise ValueError("Строки и столбцы должны быть целыми числами")
        if not (1 <= columns <= max_columns and 1 <= rows <= max_rows):
            raise ValueError("Указанное число строк или столбцов не помещается на листе")
        actual_columns, actual_rows = columns, rows

    grid_w = actual_columns * validated_photo.width_px + max(0, actual_columns - 1) * gap_x
    origin_x = left + (available_w - grid_w) // 2 if actual_columns else left
    return PrintLayout(
        sheet_size=sheet_size, photo_size=validated_photo,
        left_px=left, right_px=right, top_px=top, bottom_px=bottom,
        gap_x_px=gap_x, gap_y_px=gap_y,
        max_columns=max_columns, max_rows=max_rows,
        columns=actual_columns, rows=actual_rows, origin_x=origin_x, origin_y=top,
        mark_length_px=_nonnegative_mm_to_px(Decimal("2"), dpi, "Длина метки"),
        mark_offset_px=_nonnegative_mm_to_px(Decimal("0.25"), dpi, "Отступ метки"),
        mark_thickness_px=_nonnegative_mm_to_px(Decimal("0.1"), dpi, "Толщина метки"),
        show_crop_marks=bool(show_crop_marks) and mark_style != "none",
        sheet_width_mm=Decimal(str(sheet_width_mm)), sheet_height_mm=Decimal(str(sheet_height_mm)),
        mark_style=mark_style, rotated=rotate_photo,
    )


# Large regular layouts are painted with a repeating tile rather than a Python loop.
_TILED_PAINT_THRESHOLD = 32


def paint_print_layout(painter, layout: PrintLayout, photo: QImage, *,
                       preserve_photo_alpha: bool = False) -> None:
    """Paint in sheet-pixel coordinates, using the identical geometry everywhere."""
    from PySide6.QtCore import QRect, QRectF, Qt
    from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QTransform

    if not isinstance(layout, PrintLayout):
        raise TypeError("Ожидается рассчитанная раскладка")
    if not isinstance(photo, QImage) or photo.isNull():
        raise ValueError("Для раскладки требуется готовая фотография")
    expected = ((layout.photo_size.height_px, layout.photo_size.width_px) if layout.rotated
                else (layout.photo_size.width_px, layout.photo_size.height_px))
    if (photo.width(), photo.height()) != expected:
        raise ValueError("Пиксельный размер фотографии не совпадает с раскладкой")
    if not isinstance(painter, QPainter) or not painter.isActive():
        raise ValueError("Для раскладки требуется активный QPainter")
    if layout.rotated:
        # A right-angle FastTransformation is an exact integer-pixel permutation.
        photo = photo.transformed(QTransform().rotate(90), Qt.TransformationMode.FastTransformation)
        if photo.isNull():
            raise MemoryError("Не удалось повернуть фотографию")

    painter.save()
    try:
        painter.setClipRect(0, 0, layout.sheet_size.width_px, layout.sheet_size.height_px)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(0, 0, layout.sheet_size.width_px, layout.sheet_size.height_px,
                         Qt.GlobalColor.white)
        photo_mode = (QPainter.CompositionMode.CompositionMode_Source if preserve_photo_alpha
                      else QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setCompositionMode(photo_mode)
        if layout.regular_full_grid and layout.count >= _TILED_PAINT_THRESHOLD:
            tile_w = photo.width() + (layout.gap_x_px if layout.columns > 1 else 0)
            tile_h = photo.height() + (layout.gap_y_px if layout.rows > 1 else 0)
            tile_format = (QImage.Format.Format_ARGB32_Premultiplied if preserve_photo_alpha
                           else QImage.Format.Format_RGB32)
            tile = QImage(tile_w, tile_h, tile_format)
            if tile.isNull():
                raise MemoryError("Не удалось подготовить повторяющуюся фотографию")
            tile.fill(Qt.GlobalColor.white)
            tile_painter = QPainter(tile)
            if not tile_painter.isActive():
                raise RuntimeError("Не удалось подготовить повторяющуюся фотографию")
            try:
                tile_painter.setCompositionMode(photo_mode)
                tile_painter.drawImage(0, 0, photo)
            finally:
                tile_painter.end()
            painter.setBrushOrigin(layout.origin_x, layout.origin_y)
            painter.fillRect(QRect(layout.origin_x, layout.origin_y,
                                   layout.grid_width, layout.grid_height), QBrush(tile))
        else:
            for rect in layout.photo_rectangles():
                painter.drawImage(rect.x, rect.y, photo)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#404040"))
        marks = []
        for rect in layout.crop_mark_rectangles():
            marks.append(QRect(rect.x, rect.y, rect.width, rect.height))
            if len(marks) == 8192:
                painter.drawRects(marks)
                marks.clear()
        if marks:
            painter.drawRects(marks)

        ad = layout.advertisement
        if ad:
            r = ad.rect
            painter.save()
            try:
                painter.setClipRect(r.x, r.y, r.width, r.height, Qt.ClipOperation.IntersectClip)
                area = QRectF(r.x, r.y, r.width, r.height)
                logo = QImage.fromData(ad.logo_png, "PNG") if ad.logo_png else QImage()
                if ad.logo_png and logo.isNull():
                    raise ValueError("Не удалось прочитать изображение рекламного блока")
                if not logo.isNull():
                    logo_area = QRectF(area)
                    if ad.text:
                        logo_area.setWidth(area.width() * 0.35)
                        area.setLeft(logo_area.right() + max(1.0, r.width * 0.03))
                    scale = min(logo_area.width() / logo.width(), logo_area.height() / logo.height())
                    w, h = logo.width() * scale, logo.height() * scale
                    target = QRectF(logo_area.center().x() - w / 2, logo_area.center().y() - h / 2, w, h)
                    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                    painter.drawImage(target, logo, QRectF(0, 0, logo.width(), logo.height()))
                if ad.text:
                    font = QFont()
                    font.setPixelSize(max(1, round(ad.font_pt * layout.sheet_size.dpi / 72)))
                    painter.setFont(font)
                    painter.setPen(QColor("#202020"))
                    painter.drawText(area, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, ad.text)
            finally:
                painter.restore()
    finally:
        painter.restore()


def render_print_sheet(layout: PrintLayout, photo: QImage, *, image_format="png") -> QImage:
    """Render the preview geometry, preserving PNG photo alpha or flattening JPEG."""
    from PySide6.QtGui import QImage, QPainter

    if not isinstance(layout, PrintLayout):
        raise TypeError("Ожидается рассчитанная раскладка")
    if not isinstance(image_format, str) or image_format.lower() not in {"png", "jpeg", "jpg"}:
        raise ValueError("Формат изображения должен быть PNG или JPEG")
    if not layout.count:
        raise ValueError("На листе не помещается ни одна фотография")
    if layout.validation_errors:
        raise ValueError(" ".join(layout.validation_errors))
    preserve_alpha = image_format.lower() == "png"
    calculate_export_size(layout.sheet_size.width_px, layout.sheet_size.height_px, "px", layout.sheet_size.dpi)
    sheet_format = (QImage.Format.Format_ARGB32_Premultiplied if preserve_alpha
                    else QImage.Format.Format_RGB32)
    sheet = QImage(layout.sheet_size.width_px, layout.sheet_size.height_px, sheet_format)
    if sheet.isNull():
        raise MemoryError("Не удалось создать печатный лист")
    painter = QPainter(sheet)
    if not painter.isActive():
        raise RuntimeError("Не удалось нарисовать печатный лист")
    try:
        paint_print_layout(painter, layout, photo, preserve_photo_alpha=preserve_alpha)
    finally:
        painter.end()
    return set_image_dpi(sheet, layout.sheet_size.dpi)
