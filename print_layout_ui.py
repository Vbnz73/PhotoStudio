"""Interactive sheet controls, editable preview and print confirmation."""

from __future__ import annotations

import base64
import bisect
from contextlib import ExitStack
from fractions import Fraction
import os

from PySide6.QtCore import QByteArray, QBuffer, QEvent, QIODevice, QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPainterPath, QPen
from PySide6.QtCore import QSaveFile
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from photo_export import MAX_DPI, MAX_SIDE_PX, MIN_DPI, calculate_export_size, estimate_print_size_mm
from print_layout import (
    AdvertisingBlock, PixelRect, _nonnegative_mm_to_px, calculate_print_layout,
    layout_with_edits, paint_print_layout,
)
from print_template import (
    MAX_LOGO_BYTES, MAX_LOGO_PIXELS, MAX_TEMPLATE_BYTES, decode_template,
    encode_template, validate_logo_png,
)

_MAX_MM = MAX_SIDE_PX * 25.4 / MIN_DPI
_PRESETS = ("10x15", "a4", "custom", "4x6", "13x18", "a5", "letter")


def _mm_spin(minimum, maximum, value):
    spin = QDoubleSpinBox()
    spin.setDecimals(2)
    spin.setRange(minimum, maximum)
    spin.setSingleStep(0.5)
    spin.setValue(value)
    return spin


def _round_fraction(value: Fraction) -> int:
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


class PrintSheetPreview(QWidget):
    """One shared renderer, with non-printing selection/drag and printer overlays."""

    selectionChanged = Signal(object)
    moveRequested = Signal(int, int, int, int)
    deleteRequested = Signal()
    restoreRequested = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(150, 150)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.current_layout = None
        self.photo = None
        self.message = "Зафиксируйте фотографию для подготовки листа."
        self.selected_slots = set()
        self.printer_geometry = None
        self.editable = True
        self._drag = None

    def set_content(self, layout, photo, message=""):
        self.current_layout = layout
        self.photo = photo
        self.message = message
        previous = self.selected_slots.copy()
        self.selected_slots = ({key for key in previous if layout and layout.occupied(*key)}
                               if layout else set())
        if self.selected_slots != previous:
            self.selectionChanged.emit(frozenset(self.selected_slots))
        self.update()

    def set_printer_geometry(self, geometry):
        self.printer_geometry = geometry
        self.update()

    def set_selection(self, slots):
        layout = self.current_layout
        selected = {key for key in slots if layout and layout.occupied(*key)}
        if selected != self.selected_slots:
            self.selected_slots = selected
            self.selectionChanged.emit(frozenset(selected))
            self.update()

    def _frame(self):
        sheet = self.current_layout.sheet_size
        available_w, available_h = max(1, self.width() - 44), max(1, self.height() - 44)
        scale = min(available_w / sheet.width_px, available_h / sheet.height_px)
        width, height = sheet.width_px * scale, sheet.height_px * scale
        return (self.width() - width) / 2, (self.height() - height) / 2, scale, width, height

    def _sheet_position(self, position):
        x, y, scale, _, _ = self._frame()
        return QPointF((position.x() - x) / scale, (position.y() - y) / scale)

    def _photo_at(self, point):
        layout = self.current_layout
        x, y = int(point.x() // 1), int(point.y() // 1)
        hits = list(layout.intersecting_photos(PixelRect(x, y, 1, 1)))
        if not hits:
            return None
        row, col, rect = max(hits, key=lambda item: (item[0], item[1]))
        return row, col, rect

    def _empty_cell_at(self, point):
        layout = self.current_layout
        step_x = layout.photo_size.width_px + layout.gap_x_px
        step_y = layout.photo_size.height_px + layout.gap_y_px
        col = int((point.x() - layout.origin_x) // step_x)
        row = int((point.y() - layout.origin_y) // step_y)
        if not layout.valid_slot(row, col) or layout.occupied(row, col):
            return None
        rect = layout.cell_rect(row, col)
        if rect.x <= point.x() < rect.right and rect.y <= point.y() < rect.bottom:
            return row, col
        return None

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), self.palette().dark())
            layout = self.current_layout
            if layout is None or self.photo is None:
                painter.setPen(self.palette().windowText().color())
                painter.drawText(self.rect().adjusted(20, 20, -20, -20),
                                 Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                                 self.message)
                return
            x, y, scale, width, height = self._frame()
            painter.fillRect(QRectF(x + 3, y + 4, width, height), QColor("#303438"))
            painter.save()
            try:
                painter.translate(x, y)
                painter.scale(scale, scale)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                paint_print_layout(painter, layout, self.photo)
                if self.editable and layout.columns * layout.rows <= 500:
                    # Empty-cell outlines are editing aids, never part of output.
                    pen = QPen(QColor(85, 110, 130, 155))
                    pen.setWidthF(1 / scale)
                    pen.setStyle(Qt.PenStyle.DashLine)
                    painter.setPen(pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    for row in range(layout.rows):
                        for col in range(layout.columns):
                            if not layout.occupied(row, col):
                                rect = layout.cell_rect(row, col)
                                painter.drawRect(QRectF(rect.x, rect.y, rect.width, rect.height))
                if self.editable and self.selected_slots:
                    pen = QPen(QColor("#008cff"))
                    pen.setWidthF(2 / scale)
                    painter.setPen(pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    for row, col in self.selected_slots:
                        if layout.occupied(row, col):
                            rect = layout.photo_rect(row, col)
                            painter.drawRect(QRectF(rect.x, rect.y, rect.width, rect.height))
                if self.printer_geometry is not None:
                    g = self.printer_geometry
                    factor = layout.sheet_size.dpi / 25.4
                    left, top, right, bottom = g.printable_rect_mm
                    printable = QRectF(left * factor, top * factor,
                                       max(0, right - left) * factor, max(0, bottom - top) * factor)
                    path = QPainterPath()
                    path.addRect(QRectF(0, 0, layout.sheet_size.width_px, layout.sheet_size.height_px))
                    cutout = QPainterPath()
                    cutout.addRect(printable)
                    painter.fillPath(path.subtracted(cutout), QColor(200, 35, 35, 60))
                    pen = QPen(QColor("#c52b2b"))
                    pen.setWidthF(1.5 / scale)
                    pen.setStyle(Qt.PenStyle.DashLine)
                    painter.setPen(pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRect(printable)
            finally:
                painter.restore()
        finally:
            painter.end()

    def mousePressEvent(self, event):
        if not self.editable or self.current_layout is None or event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        point = self._sheet_position(event.position())
        hit = self._photo_at(point)
        control = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if hit is None:
            if not control:
                self.set_selection(())
            self._drag = None
            return
        row, col, rect = hit
        key = (row, col)
        selected = set(self.selected_slots)
        if control:
            if key in selected:
                selected.remove(key)
                self.set_selection(selected)
                self._drag = None
                return
            selected.add(key)
        elif key not in selected:
            selected = {key}
        self.set_selection(selected)
        self._drag = (row, col, point.x() - rect.x, point.y() - rect.y)
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.editable and self._drag and self.current_layout is not None:
            row, col, dx, dy = self._drag
            point = self._sheet_position(event.position())
            self.moveRequested.emit(row, col, round(point.x() - dx), round(point.y() - dy))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag and event.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.editable and self.current_layout is not None and event.button() == Qt.MouseButton.LeftButton:
            point = self._sheet_position(event.position())
            if self._photo_at(point) is None:
                key = self._empty_cell_at(point)
                if key is not None:
                    self.restoreRequested.emit(*key)
                    event.accept()
                    return
        super().mouseDoubleClickEvent(event)

    def event(self, event):
        # Keep the window-level file Delete shortcut active when the file grid
        # has focus, but give the editable sheet priority when it has focus.
        if (self.editable and self.current_layout is not None and
                event.type() == QEvent.Type.ShortcutOverride and
                event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if self.editable and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.deleteRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class PrintPhotoFormatDialog(QDialog):
    """Explicitly select another output format for this sheet, not the document."""

    def __init__(self, formats, current_format, dpi, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Формат фотографии для листа")
        self._size = None
        self._format = None
        form = QFormLayout(self)
        note = QLabel(
            "Изменится только размер фотографии на печатном листе. Текущая композиция "
            "целиком впишется без обрезки и растягивания; разметка и уголок не заменяются. "
            "Чтобы изменить их, вернитесь в разметку и заново зафиксируйте композицию."
        )
        note.setWordWrap(True)
        form.addRow(note)
        self.format_combo = QComboBox()

        def title(item):
            return (f"{item.get('name', 'Формат')}: {item.get('width')} × "
                    f"{item.get('height')} {item.get('units', 'mm')}")

        self.format_combo.addItem(title(current_format), current_format)
        for item in formats:
            if not isinstance(item, dict) or item == current_format:
                continue
            try:
                # Invalid/incomplete database records cannot be selected as output.
                calculate_export_size(item.get("width"), item.get("height"), item.get("units", "mm"), MIN_DPI)
            except (TypeError, ValueError, OverflowError):
                continue
            self.format_combo.addItem(title(item), item)
        self.format_combo.addItem("Пользовательский размер в миллиметрах", None)
        form.addRow("Формат:", self.format_combo)
        self.custom_width = _mm_spin(0.01, _MAX_MM, 35)
        self.custom_height = _mm_spin(0.01, _MAX_MM, 45)
        self.width_label, self.height_label = QLabel("Ширина, мм:"), QLabel("Высота, мм:")
        form.addRow(self.width_label, self.custom_width)
        form.addRow(self.height_label, self.custom_height)
        self.ppi_spin = QSpinBox()
        self.ppi_spin.setRange(MIN_DPI, MAX_DPI)
        self.ppi_spin.setValue(dpi)
        form.addRow("Разрешение, PPI:", self.ppi_spin)
        self.result_label = QLabel()
        self.result_label.setWordWrap(True)
        form.addRow("Новый растр:", self.result_label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.format_combo.currentIndexChanged.connect(self._update_result)
        self.custom_width.valueChanged.connect(self._update_result)
        self.custom_height.valueChanged.connect(self._update_result)
        self.ppi_spin.valueChanged.connect(self._update_result)
        self._update_result()

    def _update_result(self, *_):
        item = self.format_combo.currentData()
        custom = item is None
        for widget in (self.width_label, self.custom_width, self.height_label, self.custom_height):
            widget.setVisible(custom)
        if custom:
            item = {"name": "Пользовательский формат для листа", "width": self.custom_width.value(),
                    "height": self.custom_height.value(), "units": "mm"}
        try:
            size = calculate_export_size(item.get("width"), item.get("height"),
                                         item.get("units", "mm"), self.ppi_spin.value())
            width_mm, height_mm = estimate_print_size_mm(size.width_px, size.height_px, size.dpi)
        except (TypeError, ValueError, OverflowError) as error:
            self._size = self._format = None
            self.result_label.setText(f"Невозможно рассчитать размер: {error}")
        else:
            self._size, self._format = size, dict(item)
            self.result_label.setText(f"{size.width_px} × {size.height_px} px, {size.dpi} PPI\n"
                                      f"≈ {width_mm:.3f} × {height_mm:.3f} мм")
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(self._size is not None)

    def selected(self):
        return self._format, self._size


class AdvertisingDialog(QDialog):
    """Edit text, an embedded logo, font size and a physical rectangle."""

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Рекламный блок")
        self.logo_png = state["logo_png"]
        form = QFormLayout(self)
        self.text_edit = QPlainTextEdit(state["text"])
        self.text_edit.setMaximumHeight(90)
        form.addRow("Текст:", self.text_edit)
        logo_row = QHBoxLayout()
        self.logo_label = QLabel("Изображение добавлено" if self.logo_png else "Без изображения")
        self.logo_label.setWordWrap(True)
        logo_row.addWidget(self.logo_label, 1)
        self.logo_button = QPushButton("Выбрать…")
        self.logo_button.clicked.connect(self._choose_logo)
        logo_row.addWidget(self.logo_button)
        remove = QPushButton("Убрать")
        remove.clicked.connect(self._remove_logo)
        logo_row.addWidget(remove)
        form.addRow("Логотип:", logo_row)
        self.x_spin = _mm_spin(0, _MAX_MM, state["x_mm"])
        self.y_spin = _mm_spin(0, _MAX_MM, state["y_mm"])
        self.width_spin = _mm_spin(0.01, _MAX_MM, state["width_mm"])
        self.height_spin = _mm_spin(0.01, _MAX_MM, state["height_mm"])
        self.font_spin = _mm_spin(1, 200, state["font_pt"])
        for name, control in (("Слева от края, мм:", self.x_spin),
                              ("Сверху от края, мм:", self.y_spin),
                              ("Ширина, мм:", self.width_spin),
                              ("Высота, мм:", self.height_spin),
                              ("Размер шрифта, пт:", self.font_spin)):
            form.addRow(name, control)
        note = QLabel("Изображение вписывается без искажения. Блок не должен перекрывать фотографии и метки.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _remove_logo(self):
        self.logo_png = b""
        self.logo_label.setText("Без изображения")

    def _choose_logo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Изображение рекламного блока", "",
                                              "Изображения (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not path:
            return
        try:
            if os.path.getsize(path) > MAX_LOGO_BYTES * 4:
                raise ValueError("Исходное изображение слишком велико.")
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            size = reader.size()
            if (not size.isValid() or size.width() * size.height() > MAX_LOGO_PIXELS or
                    size.width() > MAX_SIDE_PX or size.height() > MAX_SIDE_PX):
                raise ValueError("Размер изображения рекламного блока превышает допустимый.")
            image = reader.read()
            if image.isNull():
                raise ValueError(reader.errorString() or "Не удалось прочитать изображение.")
            data = QByteArray()
            buffer = QBuffer(data)
            if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
                raise ValueError("Не удалось подготовить изображение.")
            buffer.close()
            logo = bytes(data)
            validate_logo_png(logo)
            self.logo_png = logo
            self.logo_label.setText(os.path.basename(path))
        except (OSError, ValueError, MemoryError) as error:
            QMessageBox.warning(self, "Рекламный блок", str(error))

    def accept(self):
        text = self.text_edit.toPlainText()
        if len(text) > 4000 or (not text.strip() and not self.logo_png):
            QMessageBox.warning(self, "Рекламный блок", "Введите текст (до 4000 символов) или выберите изображение.")
            return
        super().accept()

    def values(self):
        return {"text": self.text_edit.toPlainText(), "logo_png": self.logo_png,
                "x_mm": self.x_spin.value(), "y_mm": self.y_spin.value(),
                "width_mm": self.width_spin.value(), "height_mm": self.height_spin.value(),
                "font_pt": self.font_spin.value()}


class PrintConfirmationDialog(QDialog):
    """Show driver-reported printable area and require informed confirmation."""

    def __init__(self, layout, photo, geometry, assessment, paper_type, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Проверка перед печатью")
        self.resize(720, 700)
        outer = QVBoxLayout(self)
        heading = QLabel(
            f"Принтер: {geometry.name}\nБумага: {geometry.page_width_mm:.2f} × "
            f"{geometry.page_height_mm:.2f} мм; координатное разрешение: "
            f"{geometry.dpi_x} × {geometry.dpi_y} DPI.\n"
            f"Непечатаемые поля по данным драйвера (лево / верх / право / низ): "
            f"{geometry.left_mm:.2f} / {geometry.top_mm:.2f} / "
            f"{geometry.right_mm:.2f} / {geometry.bottom_mm:.2f} мм."
        )
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setWordWrap(True)
        outer.addWidget(heading)
        self.preview = PrintSheetPreview()
        self.preview.editable = False
        self.preview.set_content(layout, photo)
        self.preview.set_printer_geometry(geometry)
        outer.addWidget(self.preview, 1)
        legend = QLabel("Красная пунктирная граница и затенение — область, которую драйвер считает непечатаемой.")
        legend.setWordWrap(True)
        outer.addWidget(legend)
        details = QLabel("\n".join(assessment.warnings))
        details.setTextFormat(Qt.TextFormat.PlainText)
        details.setWordWrap(True)
        outer.addWidget(details)
        if paper_type != "В настройках принтера":
            media_note = QLabel(f"Требуемый тип бумаги: {paper_type}. Выберите его в свойствах драйвера.")
            media_note.setTextFormat(Qt.TextFormat.PlainText)
            media_note.setWordWrap(True)
            outer.addWidget(media_note)
        self.driver_check = QCheckBox("В драйвере выбрана бумага, подгонка и увеличение отключены.")
        self.driver_check.setToolTip("PhotoStudio не может управлять всеми настройками конкретного драйвера.")
        outer.addWidget(self.driver_check)
        self.blank_check = None
        if assessment.blank_edge_outside_paper:
            self.blank_check = QCheckBox("Согласен: за физической бумагой останется только белый край листа.")
            outer.addWidget(self.blank_check)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Печатать без масштабирования")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.driver_check.toggled.connect(self._update_ok)
        if self.blank_check:
            self.blank_check.toggled.connect(self._update_ok)
        outer.addWidget(self.buttons)
        self._update_ok()

    def _update_ok(self, *_):
        okay = self.driver_check.isChecked() and (self.blank_check is None or self.blank_check.isChecked())
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(okay)

    def blank_edge_confirmed(self):
        return self.blank_check is None or self.blank_check.isChecked()


class PrintLayoutPanel(QWidget):
    """Live controls with sparse, persistent manual cell edits."""

    sizeRequested = Signal()
    photoFormatRequested = Signal()
    saveRequested = Signal()
    printRequested = Signal()
    printBlocksRequested = Signal()

    def __init__(self, preview: PrintSheetPreview, parent=None):
        super().__init__(parent)
        self.preview = preview
        self.photo_size = None
        self.photo = None
        self.photo_format_info = None
        self.pending_template_photo = None
        self.template_photo_loader = None
        self.current_layout = None
        self.source_paths = ()
        self.source_paths_provider = None
        self._hidden = set()
        self._extra = set()
        self._positions = {}  # (row, col) -> (Fraction inches, Fraction inches)
        self._slot_limit = None
        self._pending_grid = None
        self._updating = False
        self._ad_customized = False
        self._ad = {"text": "Реклама", "logo_png": b"", "x_mm": 10.0, "y_mm": 130.0,
                    "width_mm": 80.0, "height_mm": 10.0, "font_pt": 10.0}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        title = QLabel("Раскладка на печатном листе")
        title.setWordWrap(True)
        outer.addWidget(title)
        self.format_label = QLabel("Сначала зафиксируйте композицию.")
        self.format_label.setTextFormat(Qt.TextFormat.PlainText)
        self.format_label.setWordWrap(True)
        outer.addWidget(self.format_label)
        self.photo_format_button = QPushButton("Сменить формат фотографии для листа…")
        self.photo_format_button.clicked.connect(self.photoFormatRequested)
        outer.addWidget(self.photo_format_button)
        self.size_button = QPushButton("Размер фотографии и PPI…")
        self.size_button.setToolTip("Те же параметры размера и PPI, что при экспорте фотографии.")
        self.size_button.clicked.connect(self.sizeRequested)
        outer.addWidget(self.size_button)
        self.photo_label = QLabel()
        self.photo_label.setWordWrap(True)
        outer.addWidget(self.photo_label)

        self.sheet_group = QGroupBox("Лист")
        sheet_form = QFormLayout(self.sheet_group)
        self.sheet_combo = QComboBox()
        self.sheet_combo.addItem("10 × 15 см", (100, 150))
        self.sheet_combo.addItem("A4 (210 × 297 мм)", (210, 297))
        self.sheet_combo.addItem("Пользовательский", None)
        self.sheet_combo.addItem("4 × 6 дюймов (101,6 × 152,4 мм)", (101.6, 152.4))
        self.sheet_combo.addItem("13 × 18 см", (130, 180))
        self.sheet_combo.addItem("A5 (148 × 210 мм)", (148, 210))
        self.sheet_combo.addItem("Letter (215,9 × 279,4 мм)", (215.9, 279.4))
        sheet_form.addRow("Формат:", self.sheet_combo)
        self.sheet_settings_button = QPushButton("Настроить пользовательский лист…")
        self.sheet_settings_button.clicked.connect(self._configure_sheet)
        sheet_form.addRow(self.sheet_settings_button)
        self.orientation_combo = QComboBox()
        self.orientation_combo.addItem("Книжная", "portrait")
        self.orientation_combo.addItem("Альбомная", "landscape")
        sheet_form.addRow("Ориентация:", self.orientation_combo)
        self.custom_width_spin = _mm_spin(0.01, _MAX_MM, 100)
        self.custom_height_spin = _mm_spin(0.01, _MAX_MM, 150)
        self.custom_width_label, self.custom_height_label = QLabel("Сторона A, мм:"), QLabel("Сторона B, мм:")
        sheet_form.addRow(self.custom_width_label, self.custom_width_spin)
        sheet_form.addRow(self.custom_height_label, self.custom_height_spin)
        self.custom_note = QLabel("Ориентация определяет, какая сторона будет шириной листа.")
        self.custom_note.setWordWrap(True)
        sheet_form.addRow(self.custom_note)
        self.paper_combo = QComboBox()
        for label, key in (("В настройках принтера", "driver"), ("Глянцевая", "glossy"),
                           ("Матовая", "matte"), ("Обычная", "plain")):
            self.paper_combo.addItem(label, key)
        self.paper_combo.setToolTip("Тип бумаги необходимо также выбрать в свойствах драйвера принтера.")
        sheet_form.addRow("Требуемый тип бумаги:", self.paper_combo)
        outer.addWidget(self.sheet_group)

        templates = QGroupBox("Шаблоны печати")
        template_row = QHBoxLayout(templates)
        self.load_template_button = QPushButton("Выбрать шаблон…")
        self.save_template_button = QPushButton("Сохранить шаблон…")
        self.load_template_button.clicked.connect(self.load_template_dialog)
        self.save_template_button.clicked.connect(self.save_template_dialog)
        template_row.addWidget(self.load_template_button)
        template_row.addWidget(self.save_template_button)
        outer.addWidget(templates)

        self.spacing_group = QGroupBox("Поля и зазоры, мм")
        spacing = QGridLayout(self.spacing_group)
        self.top_spin, self.bottom_spin = _mm_spin(0, _MAX_MM, 3), _mm_spin(0, _MAX_MM, 3)
        self.left_spin, self.right_spin = _mm_spin(0, _MAX_MM, 3), _mm_spin(0, _MAX_MM, 3)
        self.gap_x_spin, self.gap_y_spin = _mm_spin(0, _MAX_MM, 2), _mm_spin(0, _MAX_MM, 2)
        for row, (label, spin) in enumerate((("Верхнее", self.top_spin), ("Нижнее", self.bottom_spin),
                                             ("Левое", self.left_spin), ("Правое", self.right_spin),
                                             ("Между столбцами", self.gap_x_spin),
                                             ("Между строками", self.gap_y_spin))):
            spacing.addWidget(QLabel(label), row, 0)
            spacing.addWidget(spin, row, 1)
        outer.addWidget(self.spacing_group)

        self.grid_group = QGroupBox("Фотографии")
        grid_form = QFormLayout(self.grid_group)
        self.auto_check = QCheckBox("Максимум автоматически")
        self.auto_check.setChecked(True)
        grid_form.addRow(self.auto_check)
        self.auto_button = QPushButton("Распределить автоматически")
        self.auto_button.clicked.connect(self.distribute_automatically)
        grid_form.addRow(self.auto_button)
        self.columns_spin, self.rows_spin = QSpinBox(), QSpinBox()
        self.columns_spin.setRange(0, 0)
        self.rows_spin.setRange(0, 0)
        grid_form.addRow("Столбцы:", self.columns_spin)
        grid_form.addRow("Строки:", self.rows_spin)
        self.count_spin = QSpinBox()
        self.count_spin.setRange(0, 0)
        grid_form.addRow("Число фото:", self.count_spin)
        self.rotate_check = QCheckBox("Повернуть каждую фотографию на 90°")
        grid_form.addRow(self.rotate_check)
        self.maximum_label = QLabel()
        self.maximum_label.setWordWrap(True)
        grid_form.addRow(self.maximum_label)
        self.count_label = QLabel("Итого: 0 фото")
        self.count_label.setWordWrap(True)
        grid_form.addRow(self.count_label)
        self.remove_button = QPushButton("Убрать выделенные фото")
        self.remove_button.clicked.connect(self._remove_selected)
        grid_form.addRow(self.remove_button)
        help_label = QLabel("ЛКМ — выделить и переместить; Ctrl+ЛКМ — несколько фото; "
                            "Del — убрать; двойной щелчок по пустой ячейке — вернуть.")
        help_label.setWordWrap(True)
        grid_form.addRow(help_label)
        outer.addWidget(self.grid_group)

        self.marks_check = QCheckBox("Метки реза")
        self.marks_check.setChecked(True)
        self.mark_style_combo = QComboBox()
        self.mark_style_combo.addItem("Обычные", "ordinary")
        self.mark_style_combo.addItem("Линии", "lines")
        self.mark_style_combo.addItem("Крестики", "crosses")
        marks_row = QHBoxLayout()
        marks_row.addWidget(self.marks_check)
        marks_row.addWidget(self.mark_style_combo, 1)
        outer.addLayout(marks_row)
        ad_row = QHBoxLayout()
        self.ad_check = QCheckBox("Рекламный блок")
        self.ad_button = QPushButton("Настроить…")
        self.ad_button.clicked.connect(self._configure_ad)
        ad_row.addWidget(self.ad_check)
        ad_row.addWidget(self.ad_button)
        outer.addLayout(ad_row)
        self.info_label = QLabel()
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        self.info_label.setWordWrap(True)
        outer.addWidget(self.info_label)
        self.print_button = QPushButton("Печать листа…")
        self.print_blocks_button = QPushButton("Печать блоков…")
        self.save_button = QPushButton("Сохранить лист…")
        self.print_button.clicked.connect(self.printRequested)
        self.print_blocks_button.clicked.connect(self.printBlocksRequested)
        self.save_button.clicked.connect(self.saveRequested)
        outer.addWidget(self.print_button)
        outer.addWidget(self.print_blocks_button)
        outer.addWidget(self.save_button)
        outer.addStretch()

        self.sheet_combo.currentIndexChanged.connect(self._update_layout)
        self.orientation_combo.currentIndexChanged.connect(self._update_layout)
        for spin in (self.custom_width_spin, self.custom_height_spin,
                     self.top_spin, self.bottom_spin, self.left_spin, self.right_spin,
                     self.gap_x_spin, self.gap_y_spin, self.columns_spin, self.rows_spin):
            spin.valueChanged.connect(self._update_layout)
        self.auto_check.toggled.connect(self._auto_toggled)
        self.count_spin.valueChanged.connect(self._count_changed)
        self.marks_check.toggled.connect(self._update_layout)
        self.mark_style_combo.currentIndexChanged.connect(self._update_layout)
        self.rotate_check.toggled.connect(self._update_layout)
        self.ad_check.toggled.connect(self._ad_toggled)
        self.preview.selectionChanged.connect(self._selection_changed)
        self.preview.moveRequested.connect(self._move_photo)
        self.preview.deleteRequested.connect(self._remove_selected)
        self.preview.restoreRequested.connect(self._restore_slot)
        self._sheet_sides()
        self.clear_photo()

    _mm_spin = staticmethod(_mm_spin)

    def _configure_sheet(self):
        self.sheet_combo.setCurrentIndex(_PRESETS.index("custom"))
        self.custom_width_spin.setFocus()
        self.custom_width_spin.selectAll()

    def clear_photo(self, message="Сначала откройте фотографию и зафиксируйте композицию.",
                    can_choose_size=False):
        self.photo_size = None
        self.photo = None
        self.photo_format_info = None
        self.current_layout = None
        self.format_label.setText(message)
        self.photo_label.clear()
        self.maximum_label.clear()
        self.count_label.setText("Итого: 0 фото")
        self.info_label.clear()
        self.size_button.setEnabled(can_choose_size)
        self.photo_format_button.setEnabled(can_choose_size)
        for widget in (self.sheet_group, self.spacing_group, self.grid_group, self.marks_check,
                       self.mark_style_combo, self.ad_check, self.ad_button, self.save_button,
                       self.print_button, self.print_blocks_button):
            widget.setEnabled(False)
        self.preview.set_content(None, None, message)

    def set_photo(self, size, photo: QImage, format_info):
        pending = self.pending_template_photo
        if pending is not None:
            expected = (pending["width_px"], pending["height_px"], pending["dpi"])
            if (size.width_px, size.height_px, size.dpi) != expected:
                raise ValueError("Сначала подготовьте размер фотографии, сохранённый в шаблоне.")
            format_info = pending["format"]
            self.pending_template_photo = None
        self.photo_size, self.photo = size, photo
        self.photo_format_info = dict(format_info)
        self.format_label.setText(f"Фотография: {format_info.get('name', 'Зафиксированный формат')}")
        self.size_button.setEnabled(True)
        self.photo_format_button.setEnabled(True)
        for widget in (self.sheet_group, self.spacing_group, self.grid_group, self.marks_check,
                       self.mark_style_combo, self.ad_check, self.ad_button):
            widget.setEnabled(True)
        width_mm, height_mm = estimate_print_size_mm(size.width_px, size.height_px, size.dpi)
        self.photo_label.setText(f"{size.width_px} × {size.height_px} px, {size.dpi} PPI\n"
                                 f"≈ {width_mm:.3f} × {height_mm:.3f} мм")
        self._update_layout()

    def _sheet_sides(self):
        custom = self.sheet_combo.currentData() is None
        for widget in (self.custom_width_label, self.custom_width_spin,
                       self.custom_height_label, self.custom_height_spin, self.custom_note):
            widget.setVisible(custom)
        sides = ((self.custom_width_spin.value(), self.custom_height_spin.value()) if custom
                 else self.sheet_combo.currentData())
        short, long = sorted(sides)
        return (long, short) if self.orientation_combo.currentData() == "landscape" else (short, long)

    def _advertisement(self, dpi):
        if not self.ad_check.isChecked():
            return None
        ad = self._ad
        rect = PixelRect(
            _nonnegative_mm_to_px(ad["x_mm"], dpi, "Реклама X"),
            _nonnegative_mm_to_px(ad["y_mm"], dpi, "Реклама Y"),
            _nonnegative_mm_to_px(ad["width_mm"], dpi, "Ширина рекламы"),
            _nonnegative_mm_to_px(ad["height_mm"], dpi, "Высота рекламы"),
        )
        return AdvertisingBlock(rect, ad["text"], ad["logo_png"], ad["font_pt"])

    def _update_layout(self, *_):
        if self._updating:
            return
        width, height = self._sheet_sides()
        if self.photo_size is None or self.photo is None:
            return
        self._updating = True
        try:
            parameters = dict(top_mm=self.top_spin.value(), bottom_mm=self.bottom_spin.value(),
                              left_mm=self.left_spin.value(), right_mm=self.right_spin.value(),
                              gap_x_mm=self.gap_x_spin.value(), gap_y_mm=self.gap_y_spin.value(),
                              show_crop_marks=self.marks_check.isChecked(),
                              mark_style=self.mark_style_combo.currentData(),
                              rotate_photo=self.rotate_check.isChecked())
            maximum = calculate_print_layout(width, height, self.photo_size, **parameters)
            fits, auto = bool(maximum.count), self.auto_check.isChecked()
            pending = self._pending_grid
            for i, (spin, value, limit) in enumerate(zip(
                    (self.columns_spin, self.rows_spin), (maximum.columns, maximum.rows),
                    (maximum.max_columns, maximum.max_rows))):
                previous = pending[i] if pending and pending[i] > 0 else spin.value()
                with QSignalBlocker(spin):
                    if fits:
                        spin.setRange(1, limit)
                        spin.setValue(value if auto or previous < 1 else min(previous, limit))
                    else:
                        spin.setRange(0, 0)
                spin.setEnabled(fits and not auto)
            if fits:
                self._pending_grid = None
            if fits and not auto:
                base = calculate_print_layout(width, height, self.photo_size,
                                              columns=self.columns_spin.value(), rows=self.rows_spin.value(),
                                              **parameters)
            else:
                base = maximum
            hidden = {key for key in self._hidden if base.valid_slot(*key)} if not auto else set()
            extra = {key for key in self._extra if base.valid_slot(*key)} if not auto else set()
            positions = []
            if not auto:
                for (row, col), (x, y) in self._positions.items():
                    if base.valid_slot(row, col):
                        positions.append((row, col, _round_fraction(x * self.photo_size.dpi),
                                          _round_fraction(y * self.photo_size.dpi)))
            limit = None if auto or self._slot_limit is None else min(self._slot_limit, base.columns * base.rows)
            layout = layout_with_edits(base, hidden=hidden, positions=positions, slot_limit=limit,
                                       extra_slots=extra, advertisement=self._advertisement(self.photo_size.dpi))
            sheet_mm = estimate_print_size_mm(layout.sheet_size.width_px, layout.sheet_size.height_px,
                                              layout.sheet_size.dpi)
        except (TypeError, ValueError, OverflowError) as error:
            self.current_layout = None
            self.columns_spin.setEnabled(False)
            self.rows_spin.setEnabled(False)
            self.maximum_label.clear()
            self.count_label.setText("Итого: 0 фото")
            self.info_label.setText(f"Невозможно рассчитать лист: {error}")
            for button in (self.save_button, self.print_button, self.print_blocks_button):
                button.setEnabled(False)
            self.preview.set_content(None, None, self.info_label.text())
            return
        finally:
            self._updating = False

        self.current_layout = layout
        with QSignalBlocker(self.count_spin):
            self.count_spin.setRange(0, layout.columns * layout.rows)
            self.count_spin.setValue(layout.count)
        self.count_spin.setEnabled(fits)
        self.mark_style_combo.setEnabled(self.marks_check.isChecked())
        self.maximum_label.setText(f"Максимум: {maximum.count} ({maximum.columns} × {maximum.rows})")
        self.count_label.setText(f"Итого: {layout.count} фото ({layout.columns} столб. × {layout.rows} стр.)")
        info = (f"Лист: {layout.sheet_size.width_px} × {layout.sheet_size.height_px} px\n"
                f"≈ {sheet_mm[0]:.3f} × {sheet_mm[1]:.3f} мм, {layout.sheet_size.dpi} PPI")
        errors = layout.validation_errors
        if not layout.count:
            info += "\nНет фотографий на листе: измените лист, размер фото, поля или число фото."
            if not maximum.count:
                info += " Фото не помещается."
        if errors:
            info += "\n" + "\n".join(errors)
        if layout.crop_marks_incomplete:
            info += "\nНекоторые метки не помещаются; увеличьте поля или зазоры."
        self.info_label.setText(info)
        self.preview.set_content(layout, self.photo)
        self._selection_changed(self.preview.selected_slots)

    def _selection_changed(self, slots):
        layout = self.current_layout
        enabled = bool(layout and layout.count and not layout.validation_errors)
        self.save_button.setEnabled(enabled)
        self.print_button.setEnabled(enabled)
        self.print_blocks_button.setEnabled(enabled and bool(slots))
        self.remove_button.setEnabled(bool(layout and slots))

    def _enter_manual(self):
        if self.auto_check.isChecked():
            with QSignalBlocker(self.auto_check):
                self.auto_check.setChecked(False)

    def _auto_toggled(self, checked):
        if checked:
            self._hidden.clear()
            self._extra.clear()
            self._positions.clear()
            self._slot_limit = None
            self._pending_grid = None
            self.preview.set_selection(())
        self._update_layout()

    def distribute_automatically(self):
        if self.auto_check.isChecked():
            self._auto_toggled(True)
        else:
            self.auto_check.setChecked(True)

    def _count_changed(self, target):
        if self._updating or self.current_layout is None:
            return
        self._enter_manual()
        layout = self.current_layout
        capacity = layout.columns * layout.rows
        target = min(max(0, target), capacity)
        # Explicitly increasing the total eventually restores deleted cells if
        # otherwise there would not be enough cells to reach the requested count.
        hidden_keys = sorted((r * layout.columns + c, (r, c)) for r, c in self._hidden
                             if layout.valid_slot(r, c))
        for _, key in hidden_keys[:max(0, target - (capacity - len(hidden_keys)))]:
            self._hidden.discard(key)
        hidden_indices = sorted(r * layout.columns + c for r, c in self._hidden if layout.valid_slot(r, c))
        extras = sorted((r * layout.columns + c, (r, c)) for r, c in self._extra
                        if layout.valid_slot(r, c) and (r, c) not in self._hidden)
        while len(extras) > target:
            _, key = extras.pop()
            self._extra.discard(key)
        extra_indices = [index for index, _ in extras]

        def active_before(k):
            return (k - bisect.bisect_left(hidden_indices, k) +
                    len(extra_indices) - bisect.bisect_left(extra_indices, k))

        lo, hi = 0, capacity
        while lo < hi:
            mid = (lo + hi) // 2
            if active_before(mid) < target:
                lo = mid + 1
            else:
                hi = mid
        self._slot_limit = None if lo == capacity else lo
        self._update_layout()

    def _move_photo(self, row, col, x, y):
        layout = self.current_layout
        if not layout or not layout.occupied(row, col):
            return
        area = layout.working_rect
        x = max(area.x, min(x, area.right - layout.photo_size.width_px))
        y = max(area.y, min(y, area.bottom - layout.photo_size.height_px))
        if not layout.can_place(row, col, x, y):
            self.info_label.setText(self.info_label.text().split("\nПеремещение:")[0] +
                                    "\nПеремещение: фото не должно перекрывать другие фото или рекламу.")
            return
        rect = layout.photo_rect(row, col)
        if (x, y) == (rect.x, rect.y):
            return
        self._enter_manual()
        base = layout.cell_rect(row, col)
        if (x, y) == (base.x, base.y):
            self._positions.pop((row, col), None)
        else:
            self._positions[(row, col)] = (Fraction(x, self.photo_size.dpi), Fraction(y, self.photo_size.dpi))
        self._update_layout()

    def _remove_selected(self):
        if not self.current_layout or not self.preview.selected_slots:
            return
        self._enter_manual()
        self._hidden.update(self.preview.selected_slots)
        self.preview.set_selection(())
        self._update_layout()

    def _restore_slot(self, row, col):
        layout = self.current_layout
        if not layout or layout.occupied(row, col) or not layout.valid_slot(row, col):
            return
        rect = layout.photo_rect(row, col)
        if not layout.can_place(row, col, rect.x, rect.y):
            self.info_label.setText(self.info_label.text() + "\nЯчейка занята; сначала переместите фотографию или рекламу.")
            return
        self._enter_manual()
        key = (row, col)
        self._hidden.discard(key)
        if row * layout.columns + col >= layout.effective_limit:
            self._extra.add(key)
        self._update_layout()

    def _ad_toggled(self, checked):
        if checked and not self._ad_customized:
            self._default_ad_position()
        self._update_layout()

    def _default_ad_position(self):
        width, height = self._sheet_sides()
        available_w = max(0.01, width - self.left_spin.value() - self.right_spin.value())
        available_h = max(0.01, height - self.top_spin.value() - self.bottom_spin.value())
        ad_width = min(80.0, available_w)
        # Leave a small physical reserve for independent ceil rounding of the
        # block's position, height and bottom sheet margin.
        lower = max(self.top_spin.value() + 0.01, height - self.bottom_spin.value() - 0.5)
        content_bottom = self.top_spin.value()
        if self.current_layout:
            bounds = self.current_layout.content_bounds()
            if bounds:
                content_bottom = max(content_bottom, bounds.bottom * 25.4 / self.current_layout.sheet_size.dpi + 0.5)
        free = max(0.01, lower - content_bottom)
        ad_height = min(10.0, available_h, free if free >= 2 else available_h)
        self._ad.update(x_mm=max(self.left_spin.value(), (width - ad_width) / 2),
                        y_mm=max(self.top_spin.value(), lower - ad_height),
                        width_mm=ad_width, height_mm=ad_height)

    def _configure_ad(self):
        if not self._ad_customized and not self.ad_check.isChecked():
            self._default_ad_position()
        dialog = AdvertisingDialog(self._ad, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ad = dialog.values()
        self._ad_customized = True
        if not self.ad_check.isChecked():
            self.ad_check.setChecked(True)
        else:
            self._update_layout()

    def template_data(self):
        ad = dict(self._ad)
        ad["enabled"] = self.ad_check.isChecked()
        ad["logo_png"] = base64.b64encode(ad["logo_png"]).decode("ascii")
        positions = [[r, c, x.numerator, x.denominator, y.numerator, y.denominator]
                     for (r, c), (x, y) in sorted(self._positions.items())]
        photo_spec = self.pending_template_photo
        if self.photo_size is not None and self.photo_format_info is not None:
            info = self.photo_format_info
            photo_spec = {
                "format": {"name": info.get("name", "Формат фотографии"),
                           "width": info.get("width"), "height": info.get("height"),
                           "units": info.get("units", "mm")},
                "width_px": self.photo_size.width_px, "height_px": self.photo_size.height_px,
                "dpi": self.photo_size.dpi,
            }
        # A template can be loaded before a photo or while it cannot fit. In
        # that case the disabled spin boxes do not yet contain its dimensions.
        columns, rows = (self._pending_grid if self._pending_grid is not None else
                         (self.columns_spin.value(), self.rows_spin.value()))
        return {
            "version": 1, "photo": photo_spec,
            "sheet": {"preset": _PRESETS[self.sheet_combo.currentIndex()],
                      "orientation": self.orientation_combo.currentData(),
                      "width_mm": self.custom_width_spin.value(), "height_mm": self.custom_height_spin.value()},
            "spacing": {"top": self.top_spin.value(), "bottom": self.bottom_spin.value(),
                        "left": self.left_spin.value(), "right": self.right_spin.value(),
                        "gap_x": self.gap_x_spin.value(), "gap_y": self.gap_y_spin.value()},
            "grid": {"automatic": self.auto_check.isChecked(), "rows": rows,
                     "columns": columns, "slot_limit": self._slot_limit,
                     "hidden": [list(key) for key in sorted(self._hidden)],
                     "extra": [list(key) for key in sorted(self._extra)], "positions": positions},
            "marks": {"enabled": self.marks_check.isChecked(), "style": self.mark_style_combo.currentData()},
            "rotation": self.rotate_check.isChecked(), "paper_type": self.paper_combo.currentData(),
            "advertisement": ad,
        }

    def apply_template(self, data):
        # Validate first so a corrupt template never partially changes controls.
        from print_template import validate_template
        data = validate_template(data)
        photo_spec = data["photo"]
        if photo_spec and self.photo_size is not None:
            if self.template_photo_loader is not None:
                # Prepare the saved raster first; if it fails, no template controls
                # are changed. This does not change the single-photo export.
                self.template_photo_loader(photo_spec)
            else:
                expected = (photo_spec["width_px"], photo_spec["height_px"], photo_spec["dpi"])
                if (self.photo_size.width_px, self.photo_size.height_px, self.photo_size.dpi) != expected:
                    raise ValueError("Для шаблона нужно заново подготовить фотографию.")
                self.photo_format_info = dict(photo_spec["format"])
        self.pending_template_photo = photo_spec if self.photo_size is None else None
        sheet, spacing, grid, marks, ad = (data[key] for key in ("sheet", "spacing", "grid", "marks", "advertisement"))
        widgets = (self.sheet_combo, self.orientation_combo, self.custom_width_spin, self.custom_height_spin,
                   self.top_spin, self.bottom_spin, self.left_spin, self.right_spin,
                   self.gap_x_spin, self.gap_y_spin, self.auto_check, self.columns_spin, self.rows_spin,
                   self.marks_check, self.mark_style_combo, self.rotate_check, self.paper_combo, self.ad_check)
        with ExitStack() as stack:
            for widget in widgets:
                stack.enter_context(QSignalBlocker(widget))
            self.sheet_combo.setCurrentIndex(_PRESETS.index(sheet["preset"]))
            self.orientation_combo.setCurrentIndex(self.orientation_combo.findData(sheet["orientation"]))
            self.custom_width_spin.setValue(sheet["width_mm"])
            self.custom_height_spin.setValue(sheet["height_mm"])
            for key, spin in (("top", self.top_spin), ("bottom", self.bottom_spin),
                              ("left", self.left_spin), ("right", self.right_spin),
                              ("gap_x", self.gap_x_spin), ("gap_y", self.gap_y_spin)):
                spin.setValue(spacing[key])
            self.auto_check.setChecked(grid["automatic"])
            self.marks_check.setChecked(marks["enabled"])
            self.mark_style_combo.setCurrentIndex(self.mark_style_combo.findData(marks["style"]))
            self.rotate_check.setChecked(data["rotation"])
            self.paper_combo.setCurrentIndex(self.paper_combo.findData(data["paper_type"]))
            self.ad_check.setChecked(ad["enabled"])
        self._pending_grid = (grid["columns"], grid["rows"])
        self._slot_limit = grid["slot_limit"]
        self._hidden = {tuple(key) for key in grid["hidden"]}
        self._extra = {tuple(key) for key in grid["extra"]}
        self._positions = {(row, col): (Fraction(xn, xd), Fraction(yn, yd))
                           for row, col, xn, xd, yn, yd in grid["positions"]}
        self._ad = {key: value for key, value in ad.items() if key != "enabled"}
        self._ad["logo_png"] = base64.b64decode(ad["logo_png"])
        self._ad_customized = True
        self.preview.set_selection(())
        self._update_layout()

    @staticmethod
    def _same_path(first, second):
        if not first or not second:
            return False
        try:
            if os.path.samefile(first, second):
                return True
        except OSError:
            pass
        return os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))

    def _protected_source_paths(self):
        # A photo can change while a modal save/overwrite dialog is open, or
        # before it has been locked into a document. Query the owner each time.
        current = self.source_paths_provider() if self.source_paths_provider else ()
        return (*self.source_paths, *current)

    def save_template_dialog(self):
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить шаблон печати", "",
                                              "Шаблон печати (*.json)", options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += ".json"
        if os.path.splitext(path)[1].lower() != ".json":
            QMessageBox.warning(self, "Шаблон печати", "Выберите файл с расширением .json.")
            return
        if any(self._same_path(path, source) for source in self._protected_source_paths()):
            QMessageBox.warning(self, "Шаблон печати", "Нельзя перезаписать исходную фотографию.")
            return
        if os.path.lexists(path) and QMessageBox.question(
                self, "Замена файла", f"Файл уже существует:\n{path}\n\nЗаменить его?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        # The overwrite confirmation is modal: the user may have opened a
        # different source while it was visible, so check its path again.
        if any(self._same_path(path, source) for source in self._protected_source_paths()):
            QMessageBox.warning(self, "Шаблон печати", "Нельзя перезаписать исходную фотографию.")
            return
        try:
            data = encode_template(self.template_data())
            target = QSaveFile(path)
            target.setDirectWriteFallback(False)
            if not target.open(QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(target.errorString())
            try:
                if target.write(data) != len(data) or not target.commit():
                    raise OSError(target.errorString())
            except Exception:
                target.cancelWriting()
                raise
        except (OSError, ValueError, TypeError, MemoryError) as error:
            QMessageBox.critical(self, "Шаблон печати", f"Не удалось сохранить шаблон:\n{error}")

    def load_template_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выбрать шаблон печати", "", "Шаблон печати (*.json)")
        if not path:
            return
        try:
            with open(path, "rb") as source:
                raw = source.read(MAX_TEMPLATE_BYTES + 1)
            self.apply_template(decode_template(raw))
        except (OSError, ValueError, TypeError, RuntimeError, MemoryError) as error:
            QMessageBox.warning(self, "Шаблон печати", f"Не удалось открыть шаблон:\n{error}")
