"""Widgets for the print-sheet mode; all geometry lives in print_layout."""

from PySide6.QtCore import QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QGroupBox,
    QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from photo_export import MAX_SIDE_PX, MIN_DPI, estimate_print_size_mm
from print_layout import calculate_print_layout, paint_print_layout

# No larger physical side can fit the export pixel-side limit at any legal PPI.
_MAX_MM = MAX_SIDE_PX * 25.4 / MIN_DPI


class PrintSheetPreview(QWidget):
    """Fit the complete sheet using one display scale, not a second layout."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(150, 150)
        self.current_layout = None
        self.photo = None
        self.message = "Зафиксируйте фотографию для подготовки листа."

    def set_content(self, layout, photo, message=""):
        self.current_layout = layout
        self.photo = photo
        self.message = message
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor("#5b6066"))
            layout = self.current_layout
            if layout is None or self.photo is None:
                painter.setPen(QColor("white"))
                painter.drawText(self.rect().adjusted(20, 20, -20, -20),
                                 Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                                 self.message)
                return
            sheet = layout.sheet_size
            available_w = max(1, self.width() - 44)
            available_h = max(1, self.height() - 44)
            scale = min(available_w / sheet.width_px, available_h / sheet.height_px)
            width, height = sheet.width_px * scale, sheet.height_px * scale
            x, y = (self.width() - width) / 2, (self.height() - height) / 2
            painter.fillRect(QRectF(x + 3, y + 4, width, height), QColor("#303438"))
            painter.save()
            try:
                painter.translate(x, y)
                painter.scale(scale, scale)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                paint_print_layout(painter, layout, self.photo)
            finally:
                painter.restore()
        finally:
            painter.end()


class PrintLayoutPanel(QWidget):
    """Sheet controls whose changes immediately recalculate the shared layout."""

    sizeRequested = Signal()
    saveRequested = Signal()

    def __init__(self, preview: PrintSheetPreview, parent=None):
        super().__init__(parent)
        self.preview = preview
        self.photo_size = None
        self.photo = None
        self.current_layout = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        title = QLabel("Раскладка на печатном листе")
        title.setWordWrap(True)
        outer.addWidget(title)

        self.format_label = QLabel("Сначала зафиксируйте композицию.")
        self.format_label.setTextFormat(Qt.TextFormat.PlainText)
        self.format_label.setWordWrap(True)
        outer.addWidget(self.format_label)
        self.size_button = QPushButton("Размер фотографии и PPI…")
        self.size_button.setToolTip(
            "Используются те же параметры размера и PPI, что при экспорте фотографии."
        )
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
        sheet_form.addRow("Формат:", self.sheet_combo)
        self.orientation_combo = QComboBox()
        self.orientation_combo.addItem("Книжная", "portrait")
        self.orientation_combo.addItem("Альбомная", "landscape")
        sheet_form.addRow("Ориентация:", self.orientation_combo)
        self.custom_width_spin = self._mm_spin(0.01, _MAX_MM, 100)
        self.custom_height_spin = self._mm_spin(0.01, _MAX_MM, 150)
        self.custom_width_label = QLabel("Сторона A, мм:")
        self.custom_height_label = QLabel("Сторона B, мм:")
        sheet_form.addRow(self.custom_width_label, self.custom_width_spin)
        sheet_form.addRow(self.custom_height_label, self.custom_height_spin)
        self.custom_note = QLabel("Ориентация определяет, какая сторона будет шириной листа.")
        self.custom_note.setWordWrap(True)
        sheet_form.addRow(self.custom_note)
        outer.addWidget(self.sheet_group)

        self.spacing_group = QGroupBox("Поля и зазоры, мм")
        spacing = QGridLayout(self.spacing_group)
        self.top_spin = self._mm_spin(0, _MAX_MM, 3)
        self.bottom_spin = self._mm_spin(0, _MAX_MM, 3)
        self.left_spin = self._mm_spin(0, _MAX_MM, 3)
        self.right_spin = self._mm_spin(0, _MAX_MM, 3)
        self.gap_x_spin = self._mm_spin(0, _MAX_MM, 2)
        self.gap_y_spin = self._mm_spin(0, _MAX_MM, 2)
        spacing.addWidget(QLabel("Верхнее"), 0, 0)
        spacing.addWidget(self.top_spin, 0, 1)
        spacing.addWidget(QLabel("Нижнее"), 1, 0)
        spacing.addWidget(self.bottom_spin, 1, 1)
        spacing.addWidget(QLabel("Левое"), 2, 0)
        spacing.addWidget(self.left_spin, 2, 1)
        spacing.addWidget(QLabel("Правое"), 3, 0)
        spacing.addWidget(self.right_spin, 3, 1)
        spacing.addWidget(QLabel("Между столбцами"), 4, 0)
        spacing.addWidget(self.gap_x_spin, 4, 1)
        spacing.addWidget(QLabel("Между строками"), 5, 0)
        spacing.addWidget(self.gap_y_spin, 5, 1)
        outer.addWidget(self.spacing_group)

        self.grid_group = QGroupBox("Количество фотографий")
        grid_form = QFormLayout(self.grid_group)
        self.auto_check = QCheckBox("Максимум автоматически")
        self.auto_check.setChecked(True)
        grid_form.addRow(self.auto_check)
        self.columns_spin = QSpinBox()
        self.columns_spin.setRange(0, 0)
        self.rows_spin = QSpinBox()
        self.rows_spin.setRange(0, 0)
        grid_form.addRow("Столбцы:", self.columns_spin)
        grid_form.addRow("Строки:", self.rows_spin)
        self.maximum_label = QLabel()
        self.maximum_label.setWordWrap(True)
        grid_form.addRow(self.maximum_label)
        self.count_label = QLabel("Итого: 0 фото")
        self.count_label.setWordWrap(True)
        grid_form.addRow(self.count_label)
        outer.addWidget(self.grid_group)

        self.marks_check = QCheckBox("Метки реза")
        self.marks_check.setChecked(True)
        outer.addWidget(self.marks_check)
        self.info_label = QLabel()
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        self.info_label.setWordWrap(True)
        outer.addWidget(self.info_label)
        self.save_button = QPushButton("Сохранить лист…")
        self.save_button.clicked.connect(self.saveRequested)
        outer.addWidget(self.save_button)
        outer.addStretch()

        self.sheet_combo.currentIndexChanged.connect(self._update_layout)
        self.orientation_combo.currentIndexChanged.connect(self._update_layout)
        for spin in (self.custom_width_spin, self.custom_height_spin,
                     self.top_spin, self.bottom_spin, self.left_spin, self.right_spin,
                     self.gap_x_spin, self.gap_y_spin, self.columns_spin, self.rows_spin):
            spin.valueChanged.connect(self._update_layout)
        self.auto_check.toggled.connect(self._update_layout)
        self.marks_check.toggled.connect(self._update_layout)
        self._sheet_sides()
        self.clear_photo()

    @staticmethod
    def _mm_spin(minimum, maximum, value):
        spin = QDoubleSpinBox()
        spin.setDecimals(2)
        spin.setRange(minimum, maximum)
        spin.setSingleStep(0.5)
        spin.setValue(value)
        return spin

    def clear_photo(self, message="Сначала откройте фотографию и зафиксируйте композицию.",
                    can_choose_size=False):
        self.photo_size = None
        self.photo = None
        self.current_layout = None
        self.format_label.setText(message)
        self.photo_label.clear()
        self.maximum_label.clear()
        self.count_label.setText("Итого: 0 фото")
        self.info_label.clear()
        self.size_button.setEnabled(can_choose_size)
        self.sheet_group.setEnabled(False)
        self.spacing_group.setEnabled(False)
        self.grid_group.setEnabled(False)
        self.marks_check.setEnabled(False)
        self.save_button.setEnabled(False)
        self.preview.set_content(None, None, message)

    def set_photo(self, size, photo: QImage, format_info):
        self.photo_size = size
        self.photo = photo
        name = format_info.get("name", "Зафиксированный формат")
        self.format_label.setText(f"Фотография: {name}")
        self.size_button.setEnabled(True)
        self.sheet_group.setEnabled(True)
        self.spacing_group.setEnabled(True)
        self.grid_group.setEnabled(True)
        self.marks_check.setEnabled(True)
        width_mm, height_mm = estimate_print_size_mm(size.width_px, size.height_px, size.dpi)
        self.photo_label.setText(
            f"{size.width_px} × {size.height_px} px, {size.dpi} PPI\n"
            f"≈ {width_mm:.3f} × {height_mm:.3f} мм"
        )
        self._update_layout()

    def _sheet_sides(self):
        custom = self.sheet_combo.currentData() is None
        for widget in (self.custom_width_label, self.custom_width_spin,
                       self.custom_height_label, self.custom_height_spin, self.custom_note):
            widget.setVisible(custom)
        if custom:
            sides = (self.custom_width_spin.value(), self.custom_height_spin.value())
        else:
            sides = self.sheet_combo.currentData()
        short, long = sorted(sides)
        if self.orientation_combo.currentData() == "landscape":
            return long, short
        return short, long

    def _update_layout(self, *_):
        width, height = self._sheet_sides()
        if self.photo_size is None or self.photo is None:
            return
        parameters = dict(
            top_mm=self.top_spin.value(), bottom_mm=self.bottom_spin.value(),
            left_mm=self.left_spin.value(), right_mm=self.right_spin.value(),
            gap_x_mm=self.gap_x_spin.value(), gap_y_mm=self.gap_y_spin.value(),
            show_crop_marks=self.marks_check.isChecked(),
        )
        try:
            maximum = calculate_print_layout(width, height, self.photo_size, **parameters)
            fits = bool(maximum.count)
            auto = self.auto_check.isChecked()
            values = (maximum.columns, maximum.rows)
            limits = (maximum.max_columns, maximum.max_rows)
            for spin, value, limit in zip((self.columns_spin, self.rows_spin), values, limits):
                previous = spin.value()
                with QSignalBlocker(spin):
                    if fits:
                        spin.setRange(1, limit)
                        spin.setValue(value if auto or previous < 1 else min(previous, limit))
                    else:
                        spin.setRange(0, 0)
                spin.setEnabled(fits and not auto)
            if fits and not auto:
                layout = calculate_print_layout(
                    width, height, self.photo_size, columns=self.columns_spin.value(),
                    rows=self.rows_spin.value(), **parameters,
                )
            else:
                layout = maximum
            sheet_mm = estimate_print_size_mm(
                layout.sheet_size.width_px, layout.sheet_size.height_px, layout.sheet_size.dpi
            )
        except (TypeError, ValueError, OverflowError) as error:
            self.current_layout = None
            self.columns_spin.setEnabled(False)
            self.rows_spin.setEnabled(False)
            self.maximum_label.clear()
            self.count_label.setText("Итого: 0 фото")
            self.info_label.setText(f"Невозможно рассчитать лист: {error}")
            self.save_button.setEnabled(False)
            self.preview.set_content(None, None, self.info_label.text())
            return

        self.current_layout = layout
        self.maximum_label.setText(
            f"Максимум: {maximum.count} ({maximum.columns} × {maximum.rows})"
        )
        self.count_label.setText(
            f"Итого: {layout.count} фото ({layout.columns} столб. × {layout.rows} стр.)"
        )
        info = (f"Лист: {layout.sheet_size.width_px} × {layout.sheet_size.height_px} px\n"
                f"≈ {sheet_mm[0]:.3f} × {sheet_mm[1]:.3f} мм, {layout.sheet_size.dpi} PPI")
        if not layout.count:
            info += "\nФото не помещается: измените лист, размер фото или поля."
        elif layout.crop_marks_incomplete:
            info += "\nНекоторые метки не помещаются; увеличьте поля или зазоры."
        self.info_label.setText(info)
        self.save_button.setEnabled(bool(layout.count))
        self.preview.set_content(layout, self.photo)
