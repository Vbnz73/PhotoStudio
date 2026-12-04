"""Панель режима «Обработка»: коррекция, ретушь, пластика, история.

Панель не владеет состоянием обработки — она только отображает
ProcessingSession главного окна и передаёт ему действия пользователя.
"""

from __future__ import annotations

from typing import Dict, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImageWriter
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from processing_engine import COLOR_PARAM_LABELS_RU, COLOR_PARAM_RANGES

# Порядок параметров в панели: тон, цвет, детализация.
CORRECTION_ORDER = (
    "exposure", "brightness", "contrast", "gamma", "highlights", "shadows",
    "saturation", "vibrance", "temperature", "tint",
    "balance_r", "balance_g", "balance_b", "sharpness",
)

RETOUCH_TOOLS = (
    ("retouch_heal", "Восстановление"),
    ("retouch_clone", "Клонирование"),
    ("retouch_blur", "Размытие"),
)

LIQUIFY_TOOLS = (
    ("liquify_push", "Сдвиг"),
    ("liquify_pull", "Втягивание"),
    ("liquify_bloat", "Вздутие"),
    ("liquify_pinch", "Вдавливание"),
    ("liquify_restore", "Восстановление"),
)


class ProcessingPanel(QWidget):
    """Группы инструментов обработки для дока «Обработка»."""

    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.window = window
        self._sliders: Dict[str, QSlider] = {}
        self._value_labels: Dict[str, QLabel] = {}
        self._reset_buttons: Dict[str, QPushButton] = {}
        self._tool_buttons: Dict[str, QPushButton] = {}
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(60)
        self._preview_timer.timeout.connect(self._render_preview)
        # Изменения с клавиатуры/колеса не имеют sliderReleased —
        # фиксируем их в истории после короткой паузы.
        self._commit_timer = QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(400)
        self._commit_timer.timeout.connect(self._commit_adjustment)
        # Одна группа для ретуши и пластики: активен только один инструмент.
        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        self._build_ui()
        self.set_available(False, "Сначала выполните разметку и нажмите «Всё, успокойся…».")

    # -- построение ----------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        layout.addWidget(self._build_correction_group())
        layout.addWidget(self._build_retouch_group())
        layout.addWidget(self._build_liquify_group())
        layout.addWidget(self._build_history_group())
        layout.addStretch()

    def _build_correction_group(self) -> QGroupBox:
        group = QGroupBox("Коррекция цвета")
        body = QVBoxLayout(group)

        for name in CORRECTION_ORDER:
            low, high, _default = COLOR_PARAM_RANGES[name]
            row = QHBoxLayout()
            row.addWidget(QLabel(COLOR_PARAM_LABELS_RU[name]), 0)

            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(int(low), int(high))
            slider.setValue(0)
            slider.setToolTip(
                f"{COLOR_PARAM_LABELS_RU[name]}. Двойной щелчок — сброс."
            )
            slider.valueChanged.connect(
                lambda value, param=name: self._on_correction_changed(param, value)
            )
            slider.sliderPressed.connect(
                lambda: self._on_correction_pressed()
            )
            slider.sliderReleased.connect(
                lambda param=name: self._on_correction_released(param)
            )
            slider.mouseDoubleClickEvent = lambda event, param=name: self._reset_one(param)
            row.addWidget(slider, 1)

            value_label = QLabel("0")
            value_label.setFixedWidth(34)
            row.addWidget(value_label)

            reset_button = QPushButton("↺")
            reset_button.setFixedWidth(28)
            reset_button.setToolTip(f"Сбросить: {COLOR_PARAM_LABELS_RU[name]}")
            reset_button.clicked.connect(
                lambda _checked=False, param=name: self._reset_one(param)
            )
            row.addWidget(reset_button)
            body.addLayout(row)

            self._sliders[name] = slider
            self._value_labels[name] = value_label
            self._reset_buttons[name] = reset_button

        reset_color = QPushButton("Сбросить коррекцию")
        reset_color.clicked.connect(self._reset_color)
        body.addWidget(reset_color)
        return group

    def _build_retouch_group(self) -> QGroupBox:
        group = QGroupBox("Ретушь")
        body = QVBoxLayout(group)

        row = QHBoxLayout()
        for brush_type, title in RETOUCH_TOOLS:
            button = QPushButton(title)
            button.setCheckable(True)
            button.setToolTip(f"Инструмент ретуши: {title}")
            button.clicked.connect(
                lambda checked=False, kind=brush_type: self._on_tool_toggled(kind, checked)
            )
            self._tool_group.addButton(button)
            self._tool_buttons[brush_type] = button
            row.addWidget(button)
        body.addLayout(row)

        self.retouch_size_slider, self.retouch_size_label = self._brush_row(
            body, "Размер кисти", 1, 200, 30
        )
        self.retouch_strength_slider, self.retouch_strength_label = self._brush_row(
            body, "Сила", 1, 100, 50
        )
        self.retouch_size_slider.valueChanged.connect(
            lambda _value: self._update_active_brush_settings()
        )
        self.retouch_strength_slider.valueChanged.connect(
            lambda _value: self._update_active_brush_settings()
        )

        self.auto_skin_checkbox = QCheckBox("Авторетушь кожи (пятна)")
        self.auto_skin_checkbox.setToolTip(
            "Автоматически находит мелкие пятна на коже и закрашивает их."
        )
        self.auto_skin_checkbox.toggled.connect(self._on_auto_skin_toggled)
        body.addWidget(self.auto_skin_checkbox)

        clone_row = QHBoxLayout()
        self.clone_source_button = QPushButton("Сбросить источник клонирования")
        self.clone_source_button.clicked.connect(self._reset_clone_source)
        clone_row.addWidget(self.clone_source_button)
        body.addLayout(clone_row)

        reset_retouch = QPushButton("Сбросить ретушь")
        reset_retouch.clicked.connect(self._reset_retouch)
        body.addWidget(reset_retouch)
        return group

    def _build_liquify_group(self) -> QGroupBox:
        group = QGroupBox("Пластика")
        body = QVBoxLayout(group)

        row = QHBoxLayout()
        for brush_type, title in LIQUIFY_TOOLS:
            button = QPushButton(title)
            button.setCheckable(True)
            button.setToolTip(f"Инструмент пластики: {title}")
            button.clicked.connect(
                lambda checked=False, kind=brush_type: self._on_tool_toggled(kind, checked)
            )
            self._tool_group.addButton(button)
            self._tool_buttons[brush_type] = button
            row.addWidget(button)
        body.addLayout(row)

        self.liquify_size_slider, self.liquify_size_label = self._brush_row(
            body, "Размер кисти", 5, 300, 60
        )
        self.liquify_strength_slider, self.liquify_strength_label = self._brush_row(
            body, "Сила", 1, 100, 50
        )
        self.liquify_size_slider.valueChanged.connect(
            lambda _value: self._update_active_brush_settings()
        )
        self.liquify_strength_slider.valueChanged.connect(
            lambda _value: self._update_active_brush_settings()
        )

        reset_liquify = QPushButton("Сбросить пластику")
        reset_liquify.clicked.connect(self._reset_liquify)
        body.addWidget(reset_liquify)
        return group

    def _build_history_group(self) -> QGroupBox:
        group = QGroupBox("История и сохранение")
        body = QVBoxLayout(group)

        nav_row = QHBoxLayout()
        self.undo_button = QPushButton("Отменить")
        self.undo_button.setToolTip("Отменить (Ctrl+Z)")
        self.undo_button.clicked.connect(self._undo)
        nav_row.addWidget(self.undo_button)

        self.redo_button = QPushButton("Повторить")
        self.redo_button.setToolTip("Повторить (Ctrl+Shift+Z / Ctrl+Y)")
        self.redo_button.clicked.connect(self._redo)
        nav_row.addWidget(self.redo_button)
        body.addLayout(nav_row)

        self.history_list = QListWidget()
        self.history_list.setFixedHeight(110)
        self.history_list.itemClicked.connect(self._on_history_clicked)
        body.addWidget(self.history_list)

        self.compare_button = QPushButton("Сравнить с оригиналом")
        self.compare_button.setCheckable(True)
        self.compare_button.setToolTip(
            "Включено — показан исходный кадр без обработки."
        )
        self.compare_button.toggled.connect(self._on_compare_toggled)
        body.addWidget(self.compare_button)

        self.reset_background_button = QPushButton("Сбросить фон")
        self.reset_background_button.clicked.connect(self._reset_background)
        body.addWidget(self.reset_background_button)

        self.reset_all_button = QPushButton("Сбросить все изменения")
        self.reset_all_button.clicked.connect(self._reset_all)
        body.addWidget(self.reset_all_button)

        save_row = QHBoxLayout()
        self.save_format_combo = QComboBox()
        formats = ["JPG", "PNG", "BMP", "TIFF"]
        supported = {
            bytes(fmt).decode("ascii", errors="ignore").upper()
            for fmt in QImageWriter.supportedImageFormats()
        }
        if "WEBP" in supported:
            formats.append("WEBP")
        self.save_format_combo.addItems(formats)
        self.save_format_combo.setToolTip("Формат сохранения результата")
        save_row.addWidget(self.save_format_combo)

        self.save_quality_slider = QSlider(Qt.Orientation.Horizontal)
        self.save_quality_slider.setRange(50, 100)
        self.save_quality_slider.setValue(95)
        self.save_quality_slider.setToolTip("Качество JPEG (50–100)")
        save_row.addWidget(self.save_quality_slider, 1)
        body.addLayout(save_row)

        self.save_button = QPushButton("Сохранить результат")
        self.save_button.clicked.connect(self._save)
        body.addWidget(self.save_button)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        body.addWidget(self.status_label)
        return group

    def _brush_row(self, body: QVBoxLayout, title: str, low: int, high: int, value: int):
        row = QHBoxLayout()
        row.addWidget(QLabel(title), 0)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setValue(value)
        row.addWidget(slider, 1)
        label = QLabel(str(value))
        label.setFixedWidth(34)
        row.addWidget(label)
        body.addLayout(row)
        slider.valueChanged.connect(lambda v: label.setText(str(v)))
        return slider, label

    # -- доступность -----------------------------------------------------------

    def set_available(self, available: bool, hint: str = "") -> None:
        for widget in self.findChildren(QWidget):
            if widget is self.hint_label:
                continue
            widget.setEnabled(bool(available))
        self.hint_label.setText(hint or "")
        # set_available(True) не должно включать «Отменить/Повторить»
        # при пустой истории — синхронизируем их состояние.
        self.refresh_history()

    def session(self):
        return getattr(self.window, "processing_session", None)

    # -- коррекция -------------------------------------------------------------

    def _on_correction_pressed(self) -> None:
        self._commit_timer.stop()
        session = self.session()
        if session is not None:
            session.begin_adjustment()

    def _on_correction_changed(self, name: str, value: int) -> None:
        session = self.session()
        if session is None:
            return
        self._value_labels[name].setText(str(int(value)))
        session.set_color_param(name, float(value), live=False)
        self._preview_timer.start()
        slider = self._sliders[name]
        if not slider.isSliderDown():
            self._commit_timer.start()

    def _on_correction_released(self, name: str) -> None:
        session = self.session()
        if session is None:
            return
        self._preview_timer.stop()
        self._commit_timer.stop()
        session.end_adjustment()
        self.refresh_history()
        self._update_status(f"Применено: {COLOR_PARAM_LABELS_RU[name]}")

    def _commit_adjustment(self) -> None:
        session = self.session()
        if session is None:
            return
        self._preview_timer.stop()
        if session.end_adjustment():
            self.refresh_history()
            self._update_status("Коррекция применена")

    def _render_preview(self) -> None:
        session = self.session()
        if session is not None:
            session.refresh_preview()

    def _reset_one(self, name: str) -> None:
        session = self.session()
        if session is None:
            return
        session.reset_param(name)
        self.sync_from_session()
        self.refresh_history()
        self._update_status(f"Сброшено: {COLOR_PARAM_LABELS_RU[name]}")

    def _reset_color(self) -> None:
        session = self.session()
        if session is None:
            return
        session.reset_color()
        self.sync_from_session()
        self.refresh_history()
        self._update_status("Коррекция сброшена")

    # -- инструменты -------------------------------------------------------------

    def _on_tool_toggled(self, brush_type: str, checked: bool) -> None:
        if checked:
            size, strength = self._current_brush_settings(brush_type)
            self.window.set_active_processing_brush(brush_type, size, strength)
            if brush_type == "retouch_clone":
                self._update_status(
                    "Клонирование: щелкните, чтобы задать источник, затем рисуйте."
                )
            else:
                self._update_status(f"Инструмент: {brush_type}")
        else:
            self.window.set_active_processing_brush(None)

    def _current_brush_settings(self, brush_type: str):
        if brush_type.startswith("retouch"):
            size = self.retouch_size_slider.value()
            strength = self.retouch_strength_slider.value() / 100.0
        else:
            size = self.liquify_size_slider.value()
            strength = self.liquify_strength_slider.value() / 100.0
        return size, strength

    def _update_active_brush_settings(self) -> None:
        view = getattr(self.window, "photo_view", None)
        if view is None or not view.processing_brush_enabled:
            return
        size, strength = self._current_brush_settings(
            view.processing_brush_type
        )
        self.window.update_active_processing_brush_settings(size, strength)

    def _on_auto_skin_toggled(self, checked: bool) -> None:
        session = self.session()
        if session is None:
            return
        session.toggle_auto_skin(bool(checked))
        self.refresh_history()
        self._update_status("Авторетушь кожи включена" if checked else "Авторетушь кожи выключена")

    def _reset_clone_source(self) -> None:
        self.window.reset_clone_source()
        self._update_status("Источник клонирования сброшен")

    def _reset_retouch(self) -> None:
        session = self.session()
        if session is None:
            return
        session.reset_retouch()
        self.auto_skin_checkbox.setChecked(False)
        self.refresh_history()
        self._update_status("Ретушь сброшена")

    def _reset_liquify(self) -> None:
        session = self.session()
        if session is None:
            return
        session.reset_liquify()
        self.refresh_history()
        self._update_status("Пластика сброшена")

    def refresh_brush_buttons(self, active_type: Optional[str]) -> None:
        for brush_type, button in self._tool_buttons.items():
            button.setChecked(brush_type == active_type)

    # -- история -----------------------------------------------------------------

    def _undo(self) -> None:
        session = self.session()
        if session is None:
            return
        if session.undo():
            self.window.sync_processing_background_ui()
            self.sync_from_session()
            self.refresh_history()
            self._update_status("Отменено")

    def _redo(self) -> None:
        session = self.session()
        if session is None:
            return
        if session.redo():
            self.window.sync_processing_background_ui()
            self.sync_from_session()
            self.refresh_history()
            self._update_status("Повторено")

    def _on_history_clicked(self, item) -> None:
        session = self.session()
        if session is None:
            return
        index = self.history_list.row(item)
        label = item.text()
        if session.jump_to(index):
            self.window.sync_processing_background_ui()
            self.sync_from_session()
            self.refresh_history()
            self._update_status(f"История: {label}")

    def _on_compare_toggled(self, checked: bool) -> None:
        self.window.set_compare_original(bool(checked))
        self._update_status(
            "Сравнение: показан оригинал" if checked else "Сравнение: показан результат"
        )

    def _reset_all(self) -> None:
        session = self.session()
        if session is None:
            return
        if self.compare_button.isChecked():
            self.compare_button.setChecked(False)
        session.reset_all()
        self.window.reset_processing_background()
        self.sync_from_session()
        self.refresh_history()
        self._update_status("Все изменения сброшены")

    def _reset_background(self) -> None:
        session = self.session()
        if session is None:
            return
        session.reset_background()
        self.window.reset_processing_background()
        self.refresh_history()
        self._update_status("Фон сброшен")

    def _save(self) -> None:
        self.window.save_processed_image(
            self.save_format_combo.currentText(),
            self.save_quality_slider.value(),
        )

    # -- синхронизация -------------------------------------------------------------

    def sync_from_session(self) -> None:
        session = self.session()
        if session is None:
            return
        for name, slider in self._sliders.items():
            value = int(round(getattr(session.state.color, name)))
            slider.blockSignals(True)
            slider.setValue(value)
            slider.blockSignals(False)
            self._value_labels[name].setText(str(value))
        self.auto_skin_checkbox.blockSignals(True)
        self.auto_skin_checkbox.setChecked(bool(session.state.auto_skin))
        self.auto_skin_checkbox.blockSignals(False)
        self.refresh_history()

    def refresh_history(self) -> None:
        session = self.session()
        if session is None:
            self.history_list.clear()
            self.undo_button.setEnabled(False)
            self.redo_button.setEnabled(False)
            return
        self.history_list.blockSignals(True)
        self.history_list.clear()
        for label in session.history.labels():
            self.history_list.addItem(label)
        self.history_list.setCurrentRow(session.history.index)
        self.history_list.blockSignals(False)
        self.undo_button.setEnabled(session.history.can_undo())
        self.redo_button.setEnabled(session.history.can_redo())

    def _update_status(self, text: str) -> None:
        self.status_label.setText(text)
