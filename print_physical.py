"""Physical 1:1 printing and conservative printer/paper validation.

QPrinter paints in device coordinates; one sheet pixel is mapped to
``logical printer DPI / photo PPI`` device units. No fit-to-page operation is
used. A driver can still apply its own scaling, so the selected device metrics
are checked and the user must also disable scaling in the driver dialog.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

from print_layout import PrintLayout, paint_print_layout

# Windows DEVMODE custom paper sizes are normally specified to 0.1 mm; Qt's
# page metrics can additionally be rounded to whole PostScript points.
_PAGE_MATCH_TOLERANCE_MM = 0.25
_METRIC_TOLERANCE_MM = 0.30
_EPSILON_MM = 0.00001


@dataclass(frozen=True)
class PrinterGeometry:
    name: str
    page_width_mm: float
    page_height_mm: float
    device_width_mm: float
    device_height_mm: float
    left_mm: float
    top_mm: float
    right_mm: float
    bottom_mm: float
    dpi_x: int
    dpi_y: int
    physical_dpi_x: int
    physical_dpi_y: int
    paper_support: str = "unknown"  # yes, no, unknown, or pdf

    @property
    def usable_width_mm(self):
        return min(self.page_width_mm, self.device_width_mm)

    @property
    def usable_height_mm(self):
        return min(self.page_height_mm, self.device_height_mm)

    @property
    def printable_rect_mm(self):
        return (self.left_mm, self.top_mm,
                self.usable_width_mm - self.right_mm,
                self.usable_height_mm - self.bottom_mm)


@dataclass(frozen=True)
class PrintAssessment:
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    blank_edge_outside_paper: bool


def create_printer(layout: PrintLayout):
    """Set the requested paper and orientation before opening QPrintDialog."""
    from PySide6.QtCore import QSizeF
    from PySide6.QtGui import QPageLayout, QPageSize
    from PySide6.QtPrintSupport import QPrinter

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    width, height = float(layout.sheet_width_mm), float(layout.sheet_height_mm)
    if width <= 0 or height <= 0:
        raise ValueError("У листа не задан физический размер бумаги.")
    short, long = sorted((width, height))
    paper = QPageSize(QSizeF(short, long), QPageSize.Unit.Millimeter,
                      "PhotoStudio", QPageSize.SizeMatchPolicy.ExactMatch)
    if not paper.isValid():
        raise ValueError("Невозможно задать этот размер бумаги для принтера.")
    # A printer can reject a requested size; the selected size is checked again
    # *after* the system dialog, rather than assuming setPageSize succeeded.
    printer.setPageSize(paper)
    orientation = (QPageLayout.Orientation.Landscape if width > height
                   else QPageLayout.Orientation.Portrait)
    printer.setPageOrientation(orientation)
    printer.setFullPage(True)
    printer.setDocName("PhotoStudio — печатный лист")
    return printer


def _paper_support(printer, width_mm, height_mm):
    """Ask Qt's printer capabilities; unavailable reports remain unknown."""
    from PySide6.QtGui import QPageSize
    from PySide6.QtPrintSupport import QPrinter, QPrinterInfo

    if printer.outputFormat() == QPrinter.OutputFormat.PdfFormat:
        return "pdf"
    info = QPrinterInfo.printerInfo(printer.printerName())
    if info.isNull():
        return "unknown"
    sides = sorted((width_mm, height_mm))
    sizes = info.supportedPageSizes()
    for page in sizes:
        size = page.size(QPageSize.Unit.Millimeter)
        offered = sorted((size.width(), size.height()))
        if all(abs(a - b) <= _PAGE_MATCH_TOLERANCE_MM for a, b in zip(sides, offered)):
            return "yes"
    if info.supportsCustomPageSizes():
        minimum = info.minimumPhysicalPageSize().size(QPageSize.Unit.Millimeter)
        maximum = info.maximumPhysicalPageSize().size(QPageSize.Unit.Millimeter)
        lower = sorted((minimum.width(), minimum.height()))
        upper = sorted((maximum.width(), maximum.height()))
        if all(v > 0 for v in lower + upper):
            if all(lo - _PAGE_MATCH_TOLERANCE_MM <= value <= hi + _PAGE_MATCH_TOLERANCE_MM
                   for value, lo, hi in zip(sides, lower, upper)):
                return "yes"
            return "no"
        return "unknown"
    return "no" if sizes else "unknown"


def printer_geometry(printer) -> PrinterGeometry:
    """Read the selected printer, paper, full-page device and reported margins.

    Reapply its selected resolution before painting. In Qt's Windows engine
    this establishes the logical-to-physical X/Y device transforms even on a
    printer with different horizontal and vertical hardware resolutions.
    """
    from PySide6.QtGui import QPageLayout

    if not printer.isValid():
        raise ValueError("Принтер недоступен или не выбран.")
    printer.setFullPage(True)
    resolution = printer.resolution()
    if resolution <= 0:
        raise ValueError("Принтер не сообщил разрешение.")
    printer.setResolution(resolution)
    if not printer.fullPage():
        raise ValueError("Принтер не предоставил координаты полного листа.")
    page = printer.pageLayout()
    if not page.isValid():
        raise ValueError("Принтер не сообщил параметры бумаги.")
    page.setUnits(QPageLayout.Unit.Millimeter)
    full = page.fullRect(QPageLayout.Unit.Millimeter)
    margin = page.minimumMargins()
    dpi_x, dpi_y = printer.logicalDpiX(), printer.logicalDpiY()
    physical_x, physical_y = printer.physicalDpiX(), printer.physicalDpiY()
    if min(dpi_x, dpi_y, physical_x, physical_y, printer.width(), printer.height()) <= 0:
        raise ValueError("Принтер не сообщил действительные размеры или разрешение страницы.")
    values = (full.width(), full.height(), margin.left(), margin.top(), margin.right(), margin.bottom())
    if (any(not math.isfinite(value) for value in values) or full.width() <= 0 or
            full.height() <= 0 or any(value < 0 for value in values[2:])):
        raise ValueError("Принтер сообщил некорректную область бумаги.")
    geometry = PrinterGeometry(
        name=printer.printerName() or (printer.outputFileName() or "Печать в файл"),
        page_width_mm=full.width(), page_height_mm=full.height(),
        device_width_mm=printer.width() * 25.4 / dpi_x,
        device_height_mm=printer.height() * 25.4 / dpi_y,
        left_mm=margin.left(), top_mm=margin.top(),
        right_mm=margin.right(), bottom_mm=margin.bottom(),
        dpi_x=dpi_x, dpi_y=dpi_y, physical_dpi_x=physical_x, physical_dpi_y=physical_y,
        paper_support=_paper_support(printer, full.width(), full.height()),
    )
    x0, y0, x1, y1 = geometry.printable_rect_mm
    if x1 <= x0 or y1 <= y0:
        raise ValueError("Принтер не сообщил допустимую печатаемую область.")
    return geometry


def assess_print(layout: PrintLayout, geometry: PrinterGeometry) -> PrintAssessment:
    """Reject anything that could crop content or change the intended size."""
    errors = list(layout.validation_errors)
    warnings = []
    if not layout.count:
        errors.append("На листе нет фотографий.")
    requested_w, requested_h = float(layout.sheet_width_mm), float(layout.sheet_height_mm)
    if (abs(geometry.page_width_mm - requested_w) > _PAGE_MATCH_TOLERANCE_MM or
            abs(geometry.page_height_mm - requested_h) > _PAGE_MATCH_TOLERANCE_MM):
        errors.append(
            f"Выбрана бумага {geometry.page_width_mm:.2f} × {geometry.page_height_mm:.2f} мм, "
            f"а раскладка рассчитана для {requested_w:.2f} × {requested_h:.2f} мм. "
            "Выберите в диалоге соответствующий формат и ориентацию; подгонка запрещена."
        )
    if (abs(geometry.page_width_mm - geometry.device_width_mm) > _METRIC_TOLERANCE_MM or
            abs(geometry.page_height_mm - geometry.device_height_mm) > _METRIC_TOLERANCE_MM):
        errors.append(
            f"Драйвер сообщает другую физическую страницу: {geometry.device_width_mm:.2f} × "
            f"{geometry.device_height_mm:.2f} мм. Проверьте размер и отключите масштабирование драйвера."
        )
    if geometry.paper_support == "no":
        errors.append("Драйвер не подтверждает поддержку выбранного формата бумаги.")
    elif geometry.paper_support == "unknown":
        warnings.append("Не удалось проверить поддержку формата по списку драйвера; проверьте её в свойствах принтера.")
    x0, y0, x1, y1 = geometry.printable_rect_mm
    bounds = layout.content_bounds()
    if bounds:
        factor = 25.4 / layout.sheet_size.dpi
        left, top = bounds.x * factor, bounds.y * factor
        right, bottom = bounds.right * factor, bounds.bottom * factor
        if (left < -_EPSILON_MM or top < -_EPSILON_MM or
                right > geometry.usable_width_mm + _EPSILON_MM or
                bottom > geometry.usable_height_mm + _EPSILON_MM):
            errors.append("Фотографии, метки или рекламный блок выходят за физические границы бумаги.")
        elif (left < x0 - _EPSILON_MM or top < y0 - _EPSILON_MM or
                right > x1 + _EPSILON_MM or bottom > y1 + _EPSILON_MM):
            errors.append(
                "Фотографии, метки или рекламный блок попадают в непечатаемую область. "
                "Увеличьте поля, переместите содержимое или выберите подходящую бумагу/принтер."
            )
    sheet_w = layout.sheet_size.width_px * 25.4 / layout.sheet_size.dpi
    sheet_h = layout.sheet_size.height_px * 25.4 / layout.sheet_size.dpi
    blank_edge = (sheet_w > geometry.usable_width_mm + _EPSILON_MM or
                  sheet_h > geometry.usable_height_mm + _EPSILON_MM)
    if blank_edge and not errors:
        warnings.append(
            f"Из-за округления растр листа {sheet_w:.3f} × {sheet_h:.3f} мм "
            "немного выходит за бумагу. За границей находится только белый край; "
            "содержимое не масштабируется и не обрезается."
        )
    warnings.append(
        "Поля показаны по данным Qt и драйвера; режим без полей и настройки драйвера могут "
        "изменить их. В свойствах принтера отключите подгонку, масштаб и печать без полей "
        "с увеличением; проверьте пробный отпечаток линейкой."
    )
    return PrintAssessment(tuple(errors), tuple(warnings), blank_edge)


def print_to_printer(printer, layout: PrintLayout, photo, *, blank_edge_confirmed=False):
    """Send exactly one page; return after the driver accepts the print job."""
    from PySide6.QtGui import QPainter
    from PySide6.QtPrintSupport import QPrinter

    geometry = printer_geometry(printer)
    assessment = assess_print(layout, geometry)
    if assessment.errors:
        raise ValueError("\n".join(assessment.errors))
    if assessment.blank_edge_outside_paper and not blank_edge_confirmed:
        raise ValueError("Требуется подтверждение выхода белого края за бумагу.")
    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError("Не удалось начать печать на выбранном принтере.")
    success = False
    try:
        # Source sheet pixels retain their nominal physical size; there is no
        # translation to margins and no fit-to-page or independent photo resize.
        painter.scale(geometry.dpi_x / layout.sheet_size.dpi,
                      geometry.dpi_y / layout.sheet_size.dpi)
        paint_print_layout(painter, layout, photo)
        success = True
    finally:
        if not success:
            printer.abort()
        ended = painter.end()
    if not ended or printer.printerState() in (QPrinter.PrinterState.Error, QPrinter.PrinterState.Aborted):
        raise RuntimeError("Драйвер не принял печатное задание.")
    return geometry
