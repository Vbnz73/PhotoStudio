"""Pixel-accurate print-sheet layout for a prepared, unrotated photo.

The sheet and the photo use the same nominal PPI. Physical sheet dimensions,
minimum margins and minimum gaps are rounded up to whole pixels through the
existing photo-export calculations. Layout, preview and output share the same
integer rectangles; no photo is rotated, cropped or resized by this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Context, Decimal, InvalidOperation, localcontext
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


@dataclass(frozen=True)
class PrintLayout:
    sheet_size: ExportSize
    photo_size: ExportSize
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

    @property
    def count(self) -> int:
        return self.columns * self.rows

    @property
    def grid_width(self) -> int:
        return (self.columns * self.photo_size.width_px +
                max(0, self.columns - 1) * self.gap_x_px)

    @property
    def grid_height(self) -> int:
        return (self.rows * self.photo_size.height_px +
                max(0, self.rows - 1) * self.gap_y_px)

    def photo_rect(self, row: int, column: int) -> PixelRect:
        if not (0 <= row < self.rows and 0 <= column < self.columns):
            raise IndexError("Фотография находится за пределами раскладки")
        return PixelRect(
            self.origin_x + column * (self.photo_size.width_px + self.gap_x_px),
            self.origin_y + row * (self.photo_size.height_px + self.gap_y_px),
            self.photo_size.width_px,
            self.photo_size.height_px,
        )

    def photo_rectangles(self) -> Iterator[PixelRect]:
        for row in range(self.rows):
            for column in range(self.columns):
                yield self.photo_rect(row, column)

    @property
    def crop_marks_incomplete(self) -> bool:
        """Whether some marks have no free pixels outside the photographs."""
        if not self.show_crop_marks or not self.count:
            return False
        spaces = [
            self.origin_x,
            self.sheet_size.width_px - self.origin_x - self.grid_width,
            self.origin_y,
            self.sheet_size.height_px - self.origin_y - self.grid_height,
        ]
        if self.columns > 1:
            spaces.extend((self.gap_x_px // 2, self.gap_x_px - self.gap_x_px // 2))
        if self.rows > 1:
            spaces.extend((self.gap_y_px // 2, self.gap_y_px - self.gap_y_px // 2))
        return any(space <= self.mark_offset_px for space in spaces)

    def crop_mark_rectangles(self) -> Iterator[PixelRect]:
        """Yield cut marks only in white gaps and around the outside of the grid."""
        if not self.show_crop_marks or not self.count:
            return

        sheet_w = self.sheet_size.width_px
        sheet_h = self.sheet_size.height_px
        width = self.photo_size.width_px
        height = self.photo_size.height_px
        thickness = self.mark_thickness_px
        offset = self.mark_offset_px

        def mark_length(space):
            return min(self.mark_length_px, max(0, space - offset))

        def vertical(x, y, length):
            left = max(0, x - thickness // 2)
            right = min(sheet_w, x - thickness // 2 + thickness)
            top, bottom = max(0, y), min(sheet_h, y + length)
            if left < right and top < bottom:
                return PixelRect(left, top, right - left, bottom - top)
            return None

        def horizontal(x, y, length):
            left, right = max(0, x), min(sheet_w, x + length)
            top = max(0, y - thickness // 2)
            bottom = min(sheet_h, y - thickness // 2 + thickness)
            if left < right and top < bottom:
                return PixelRect(left, top, right - left, bottom - top)
            return None

        # Iterate only rows that have room for vertical marks. With no
        # inter-row gap, this avoids visiting every cell just to skip it.
        for row in range(self.rows):
            y = self.origin_y + row * (height + self.gap_y_px)
            top_space = y if row == 0 else self.gap_y_px // 2
            bottom_space = (sheet_h - y - height if row == self.rows - 1
                            else self.gap_y_px - self.gap_y_px // 2)
            top_length, bottom_length = mark_length(top_space), mark_length(bottom_space)
            if not top_length and not bottom_length:
                continue
            for column in range(self.columns):
                x = self.origin_x + column * (width + self.gap_x_px)
                # The right edge is exclusive: the cut is at x + width,
                # not through the final pixel column of the photo.
                for edge_x in (x, x + width):
                    if top_length:
                        mark = vertical(edge_x, y - offset - top_length, top_length)
                        if mark:
                            yield mark
                    if bottom_length:
                        mark = vertical(edge_x, y + height + offset, bottom_length)
                        if mark:
                            yield mark

        # Likewise, horizontal marks are made only in available column gaps.
        for column in range(self.columns):
            x = self.origin_x + column * (width + self.gap_x_px)
            left_space = x if column == 0 else self.gap_x_px // 2
            right_space = (sheet_w - x - width if column == self.columns - 1
                           else self.gap_x_px - self.gap_x_px // 2)
            left_length, right_length = mark_length(left_space), mark_length(right_space)
            if not left_length and not right_length:
                continue
            for row in range(self.rows):
                y = self.origin_y + row * (height + self.gap_y_px)
                for edge_y in (y, y + height):
                    if left_length:
                        mark = horizontal(x - offset - left_length, edge_y, left_length)
                        if mark:
                            yield mark
                    if right_length:
                        mark = horizontal(x + width + offset, edge_y, right_length)
                        if mark:
                            yield mark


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
    # The export API validates both sides and their area. A half-pixel second
    # side keeps that side exactly one pixel even for very long thin sheets.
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
) -> PrintLayout:
    """Calculate a centred grid, without ever changing photo orientation.

    ``columns`` and ``rows`` are both omitted for maximum automatic capacity.
    Manual values must both fit; zero available capacity produces an empty
    automatic layout instead of shrinking or rotating the photo.
    """
    if not isinstance(photo_size, ExportSize):
        raise TypeError("Для фотографии требуется ExportSize")
    validated_photo = calculate_export_size(
        photo_size.width_px, photo_size.height_px, "px", photo_size.dpi
    )
    if validated_photo != photo_size:
        raise ValueError("Параметры пикселей и PPI фотографии не согласованы")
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
    max_columns = ((available_w + gap_x) // (photo_size.width_px + gap_x)
                   if available_w >= photo_size.width_px else 0)
    max_rows = ((available_h + gap_y) // (photo_size.height_px + gap_y)
                if available_h >= photo_size.height_px else 0)

    if columns is None and rows is None:
        actual_columns, actual_rows = (max_columns, max_rows) if max_columns and max_rows else (0, 0)
    else:
        if (isinstance(columns, bool) or not isinstance(columns, int) or
                isinstance(rows, bool) or not isinstance(rows, int)):
            raise ValueError("Строки и столбцы должны быть целыми числами")
        if not (1 <= columns <= max_columns and 1 <= rows <= max_rows):
            raise ValueError("Указанное число строк или столбцов не помещается на листе")
        actual_columns, actual_rows = columns, rows

    grid_w = (actual_columns * photo_size.width_px +
              max(0, actual_columns - 1) * gap_x)
    grid_h = (actual_rows * photo_size.height_px +
              max(0, actual_rows - 1) * gap_y)
    origin_x = left + (available_w - grid_w) // 2 if actual_columns else left
    origin_y = top + (available_h - grid_h) // 2 if actual_rows else top
    return PrintLayout(
        sheet_size=sheet_size, photo_size=validated_photo,
        left_px=left, right_px=right, top_px=top, bottom_px=bottom,
        gap_x_px=gap_x, gap_y_px=gap_y,
        max_columns=max_columns, max_rows=max_rows,
        columns=actual_columns, rows=actual_rows,
        origin_x=origin_x, origin_y=origin_y,
        mark_length_px=_nonnegative_mm_to_px(Decimal("2"), dpi, "Длина метки"),
        mark_offset_px=_nonnegative_mm_to_px(Decimal("0.25"), dpi, "Отступ метки"),
        mark_thickness_px=_nonnegative_mm_to_px(Decimal("0.1"), dpi, "Толщина метки"),
        show_crop_marks=bool(show_crop_marks),
    )


# Large layouts are painted with a repeating tile rather than a Python loop.
_TILED_PAINT_THRESHOLD = 32


def paint_print_layout(painter, layout: PrintLayout, photo: QImage, *,
                       preserve_photo_alpha: bool = False) -> None:
    """Paint in sheet-pixel coordinates, both to a preview and to a file.

    The caller can apply a uniform transform for display. The white sheet,
    photo positions and cut marks themselves always use the same geometry.
    PNG can retain alpha inside photos; the preview and JPEG show it on white.
    """
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QBrush, QColor, QImage, QPainter

    if not isinstance(layout, PrintLayout):
        raise TypeError("Ожидается рассчитанная раскладка")
    if not isinstance(photo, QImage) or photo.isNull():
        raise ValueError("Для раскладки требуется готовая фотография")
    if (photo.width(), photo.height()) != (layout.photo_size.width_px, layout.photo_size.height_px):
        raise ValueError("Пиксельный размер фотографии не совпадает с раскладкой")
    if not isinstance(painter, QPainter) or not painter.isActive():
        raise ValueError("Для раскладки требуется активный QPainter")

    painter.save()
    try:
        painter.setClipRect(0, 0, layout.sheet_size.width_px, layout.sheet_size.height_px)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(0, 0, layout.sheet_size.width_px, layout.sheet_size.height_px,
                         Qt.GlobalColor.white)
        photo_mode = (QPainter.CompositionMode.CompositionMode_Source if preserve_photo_alpha
                      else QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setCompositionMode(photo_mode)
        if layout.count >= _TILED_PAINT_THRESHOLD:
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
        # Large sheets can contain many thousands of guides. Batch the Qt
        # calls (and bound temporary memory) rather than invoking fillRect for
        # every guide; the rectangles still come from the same geometry.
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
    preserve_alpha = image_format.lower() == "png"
    # Validate before allocating, even if a PrintLayout was constructed by hand.
    calculate_export_size(layout.sheet_size.width_px, layout.sheet_size.height_px,
                          "px", layout.sheet_size.dpi)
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
