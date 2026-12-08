"""Правая панель редактора: единая панель слоёв и шесть разделов обработки.

ProcessingSection отображает:
  1. Единую панель слоёв (одинаковый список слоёв документа во всех пяти
     разделах: Фотография, Фон, Одежда и другие пользовательские слои),
     переключатель видимости, непрозрачность и геометрию выбранного слоя
     (сдвиг X/Y, масштаб, поворот).
  2. Шесть вкладок разделов: Проявка, Фон, Ретушь, Пластика, Одежда, Резинка.
     Переключение раздела меняет доступные инструменты, но никогда не меняет
     выбранный слой, его геометрию, видимость или настройки обработки.
  3. Закреплённую панель действий предпросмотра обработки (До/После,
     Отменить, Принять, Сброс).

Модуль cv2-free (PySide6), тестируется headless (offscreen).
"""

import os
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from clothing_catalog import ClothingCatalog
from clothing_import import import_clothing, is_clothing_layer, remove_clothing, replace_clothing
from processing_controller import ProcessingController
from tool_dispatcher import ToolDispatcher
from tool_registry import DEVELOP_PARAMS, ToolRegistry


class WheelSpinBox(QDoubleSpinBox):
    """Поле с шагом колёсиком только под курсором.

    Стандартное поведение Qt: колёсико крутит поле, только если оно в фокусе,
    поэтому над невыбранным полем прокрутка уходит холсту, а наведённое поле
    приходится сначала выбирать. Здесь колесо обрабатывается только когда
    курсор физически над этим полем, а без Ctrl событие передаётся дальше.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._hovered = False

    def enterEvent(self, event):
        self._hovered = True
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        super().leaveEvent(event)

    def wheelEvent(self, event):
        if not self._hovered:
            event.ignore()
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            # Ctrl+колесо — мелкий шаг для точной подстройки.
            steps = event.angleDelta().y() / 120.0
            self.setValue(self.value() + steps * self.singleStep() / 10.0)
            event.accept()
            return
        super().wheelEvent(event)


class ProcessingSection(QWidget):
    """Панель обработки с единым управлением слоями и шестью разделами."""

    preview_ready = Signal(QImage)
    interactive_preview_ready = Signal(QImage)
    clothing_changed = Signal()

    def __init__(self, controller: ProcessingController,
                 catalog: Optional[ClothingCatalog] = None, parent=None):
        super().__init__(parent)
        self.controller = controller
        if controller.parent() is None:
            controller.setParent(self)
        self.dispatcher = ToolDispatcher(controller)
        self.registry = ToolRegistry()
        self.catalog = catalog if catalog is not None else ClothingCatalog()
        self._updating = False
        self._develop_controls = {}
        self._develop_reset_buttons = {}
        self._geometry_controls = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # ---- Единая панель слоёв (общая для всех 5 разделов) -------------
        self.layers_group = QGroupBox("Слой и положение")
        layers_layout = QVBoxLayout(self.layers_group)
        layers_layout.setContentsMargins(6, 6, 6, 6)
        layers_layout.setSpacing(4)

        layer_row = QHBoxLayout()
        layer_row.addWidget(QLabel("Слой:"))
        self.layer_selector = QComboBox()
        self.layer_selector.setToolTip(
            "Единый выбор активного слоя для всех разделов "
            "(также можно выбрать слой щелчком мыши по изображению)"
        )
        self.layer_selector.currentIndexChanged.connect(self._on_layer_selected)
        layer_row.addWidget(self.layer_selector, 1)

        self.layer_visible_checkbox = QCheckBox("Виден")
        self.layer_visible_checkbox.setChecked(True)
        self.layer_visible_checkbox.setToolTip("Показать или скрыть выбранный слой")
        self.layer_visible_checkbox.toggled.connect(self._on_visible_checkbox_toggled)
        layer_row.addWidget(self.layer_visible_checkbox)
        layers_layout.addLayout(layer_row)

        opacity_row = QHBoxLayout()
        opacity_row.addWidget(QLabel("Непрозрачность:"))
        self.layer_opacity_spin = QSpinBox()
        self.layer_opacity_spin.setRange(0, 100)
        self.layer_opacity_spin.setValue(100)
        self.layer_opacity_spin.setSuffix("%")
        self.layer_opacity_spin.valueChanged.connect(self._on_opacity_changed)
        opacity_row.addWidget(self.layer_opacity_spin)

        self.reset_geometry_button = QPushButton("Сбросить положение")
        self.reset_geometry_button.setToolTip(
            "Вернуть нулевой сдвиг, масштаб 1.0 и поворот 0° выбранного слоя"
        )
        self.reset_geometry_button.clicked.connect(self._on_reset_geometry)
        opacity_row.addWidget(self.reset_geometry_button)
        layers_layout.addLayout(opacity_row)

        geom_grid = QGridLayout()
        geom_grid.setHorizontalSpacing(6)
        geom_grid.setVerticalSpacing(4)
        self._geometry_controls["dx"] = self._make_compact_double(
            geom_grid, "X:", -4000, 4000, 0.0, 0, 0, step=1.0
        )
        self._geometry_controls["dy"] = self._make_compact_double(
            geom_grid, "Y:", -4000, 4000, 0.0, 0, 2, step=1.0
        )
        self._geometry_controls["scale"] = self._make_compact_double(
            geom_grid, "Масштаб:", 0.05, 5.0, 1.0, 1, 0, step=0.05
        )
        self._geometry_controls["rotation"] = self._make_compact_double(
            geom_grid, "Поворот°:", -180.0, 180.0, 0.0, 1, 2, step=1.0
        )
        for key, spin in self._geometry_controls.items():
            spin.setProperty("geometry_key", key)
            spin.valueChanged.connect(self._on_geometry_sender)
            # Пока поле в фокусе, синхронизация его не трогает; после ухода
            # фокуса показываем фактическое состояние документа — так
            # отменённый/неприменённый ввод не остаётся на экране.
            spin.editingFinished.connect(self._sync_from_controller)
        layers_layout.addLayout(geom_grid)

        self.layer_hint = QLabel("")
        self.layer_hint.setWordWrap(True)
        self.layer_hint.setStyleSheet("color: #c97a00;")
        self.layer_hint.hide()
        layers_layout.addWidget(self.layer_hint)

        root.addWidget(self.layers_group)

        # ---- Вкладки шести разделов --------------------------------------
        self.tabs = QTabWidget()
        self.develop_page = self._build_develop_tab()
        self.background_page = self._build_background_tab()
        self.retouch_page = self._build_retouch_tab()
        self.warp_page = self._build_warp_tab()
        self.clothing_page = self._build_clothing_tab()
        self.eraser_page = self._build_eraser_tab()
        root.addWidget(self.tabs, 1)

        # ---- Закреплённая панель действий предпросмотра ------------------
        actions = QHBoxLayout()
        self.before_after_button = QPushButton("До/После")
        self.before_after_button.setCheckable(True)
        self.before_after_button.toggled.connect(self.controller.set_before_after)
        self.cancel_button = QPushButton("Отменить")
        self.cancel_button.setToolTip(
            "Отменить неподтверждённый предпросмотр проявки/пластики/ретуши "
            "(положение слоёв и фон сохраняются)"
        )
        self.cancel_button.clicked.connect(self.controller.cancel)
        self.accept_button = QPushButton("Принять")
        self.accept_button.setToolTip(
            "Применить текущие изменения проявки/пластики/ретуши к документу"
        )
        self.accept_button.clicked.connect(self.controller.accept)
        self.reset_button = QPushButton("Сброс")
        self.reset_button.clicked.connect(self._on_reset)
        actions.addWidget(self.before_after_button)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.accept_button)
        actions.addWidget(self.reset_button)
        root.addLayout(actions)

        self.reset_photo_button = QPushButton("Вернуть исходное фото…")
        self.reset_photo_button.setToolTip(
            "Сбросить проявку/пластику/ретушь фотографии. "
            "Кадрирование, выравнивание глаз и положение слоёв сохраняются."
        )
        self.reset_photo_button.clicked.connect(self._on_reset_photo)
        root.addWidget(self.reset_photo_button)

        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.controller.preview_changed.connect(self._on_preview_changed)
        self.controller.interactive_preview_changed.connect(
            self._on_interactive_preview_changed
        )
        self.controller.state_changed.connect(self._sync_from_controller)
        self._sync_from_controller()

    def _on_preview_changed(self, image: QImage) -> None:
        self.preview_ready.emit(image)

    def _on_interactive_preview_changed(self, image: QImage) -> None:
        self.interactive_preview_ready.emit(image)

    # ---- построение вкладок ----------------------------------------------
    def _scroll(self, inner: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(inner)
        return area

    def _build_develop_tab(self):
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.addWidget(QLabel("Проявка (Camera Raw): базовые инструменты"))
        for key, label, minimum, maximum, default in DEVELOP_PARAMS:
            row = QGridLayout()
            row.addWidget(QLabel(label), 0, 0)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(minimum, maximum)
            slider.setValue(default)
            spin = QSpinBox()
            spin.setRange(minimum, maximum)
            spin.setValue(default)
            reset = QPushButton("⟲")
            reset.setFixedWidth(28)
            reset.setToolTip(f"Сбросить «{label}»")
            slider.setProperty("develop_key", key)
            spin.setProperty("develop_key", key)
            reset.setProperty("develop_key", key)
            slider.sliderPressed.connect(self._on_develop_slider_pressed)
            slider.sliderReleased.connect(self._on_develop_slider_released)
            slider.valueChanged.connect(self._on_develop_slider_sender)
            spin.valueChanged.connect(self._on_develop_spin_sender)
            reset.clicked.connect(self._on_develop_reset_sender)
            row.addWidget(slider, 0, 1)
            row.addWidget(spin, 0, 2)
            row.addWidget(reset, 0, 3)
            layout.addLayout(row)
            self._develop_controls[key] = (slider, spin)
            self._develop_reset_buttons[key] = reset
        layout.addStretch(1)
        page = self._scroll(inner)
        self.tabs.addTab(page, "Проявка")
        return page

    def _build_background_tab(self):
        self.background_container = QWidget()
        self.background_layout = QVBoxLayout(self.background_container)
        self.background_layout.addWidget(QLabel(
            "Удаление фона и заливка цветом (существующие инструменты)."))
        self.background_placeholder = QLabel(
            "Элементы удаления фона подключаются из главной панели.")
        self.background_placeholder.setWordWrap(True)
        self.background_layout.addWidget(self.background_placeholder)
        self.background_layout.addStretch(1)
        page = self._scroll(self.background_container)
        self.tabs.addTab(page, "Фон")
        return page

    def _build_retouch_tab(self):
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.addWidget(QLabel("Ретушь: сглаживание кожи (локальная коррекция)"))
        desc = QLabel(
            "По умолчанию мышь выбирает и перемещает слои. "
            "Включите кисть ниже для нанесения штрихов ретуши."
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)
        self.retouch_brush_button = QPushButton("Рисовать кистью ретуши")
        self.retouch_brush_button.setCheckable(True)
        self.retouch_brush_button.toggled.connect(self._on_retouch_brush_toggled)
        layout.addWidget(self.retouch_brush_button)
        # Единый вид управления всеми кистями: подпись со значением и бегунок.
        self.retouch_radius = self._make_brush_slider(
            layout, "Размер кисти", 3, 120, 20
        )
        self.retouch_strength = self._make_brush_slider(
            layout, "Сила", 0, 100, 50
        )
        self.retouch_strength.setToolTip(
            "Сила сглаживания. У ретуши нет отдельного обратного режима."
        )
        layout.addStretch(1)
        page = self._scroll(inner)
        self.tabs.addTab(page, "Ретушь")
        return page

    def _build_warp_tab(self):
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.addWidget(QLabel("Пластика: локальная деформация кистью"))
        desc = QLabel(
            "По умолчанию мышь выбирает и перемещает слои. "
            "Включите кисть пластики для локальной деформации выбранного слоя."
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)
        self.warp_brush_button = QPushButton("Рисовать кистью пластики")
        self.warp_brush_button.setCheckable(True)
        self.warp_brush_button.toggled.connect(self._on_warp_brush_toggled)
        layout.addWidget(self.warp_brush_button)
        # Размер и сила пластики оформлены так же, как параметры кисти фона.
        self.warp_radius = self._make_brush_slider(
            layout, "Размер кисти", 5, 500, 50
        )
        self.warp_strength = self._make_brush_slider(
            layout, "Сила", 1, 60, 20
        )
        self.warp_strength.setToolTip(
            "Сила деформации. Во время мазка Alt меняет направление на обратное."
        )
        self.warp_protect = QCheckBox("Защищать область (режим защиты)")
        layout.addWidget(self.warp_protect)
        layout.addStretch(1)
        page = self._scroll(inner)
        self.tabs.addTab(page, "Пластика")
        return page

    def _build_eraser_tab(self):
        """Раздел «Резинка»: редактирование альфы выбранного слоя.

        Резинка работает с обычной маской слоя: стирание уменьшает альфу,
        восстановление возвращает её в пределах исходного содержимого.
        Исходные пиксели не уничтожаются, поэтому мазок обратим общей
        историей документа.
        """
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.addWidget(QLabel("Резинка: стирание и восстановление альфы слоя", inner))
        desc = QLabel(
            "Работает на фоне, фотографии и одежде одинаково. Стирание не "
            "удаляет исходные пиксели: их можно вернуть режимом "
            "«Восстановить», но не выше исходной непрозрачности слоя."
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        self.eraser_brush_button = QPushButton("Рисовать резинкой", inner)
        self.eraser_brush_button.setCheckable(True)
        self.eraser_brush_button.toggled.connect(self._on_eraser_brush_toggled)
        layout.addWidget(self.eraser_brush_button)

        # Режим: две явные кнопки вместо выпадающего списка — состояние
        # видно сразу, а выбор не требует лишнего щелчка.
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Режим", inner))
        self.eraser_erase_button = QPushButton("Стирать", inner)
        self.eraser_erase_button.setCheckable(True)
        self.eraser_erase_button.setChecked(True)
        self.eraser_erase_button.setToolTip(
            "Стирает часть слоя. Зажмите Alt, чтобы временно восстанавливать."
        )
        self.eraser_erase_button.clicked.connect(
            lambda: self._set_eraser_mode("erase"))
        self.eraser_restore_button = QPushButton("Восстановить", inner)
        self.eraser_restore_button.setCheckable(True)
        self.eraser_restore_button.setToolTip(
            "Восстанавливает стёртое. Зажмите Alt, чтобы временно стирать."
        )
        self.eraser_restore_button.clicked.connect(
            lambda: self._set_eraser_mode("restore"))
        mode_row.addWidget(self.eraser_erase_button)
        mode_row.addWidget(self.eraser_restore_button)
        mode_row.addStretch(1)
        layout.addLayout(mode_row)

        self.eraser_radius = self._make_brush_slider(
            layout, "Размер кисти", 3, 300, 40
        )
        self.eraser_radius.setToolTip(
            "Радиус кисти в пикселях фотографии. [ / ] или Х / Ъ — изменить размер."
        )
        self.eraser_softness = self._make_brush_slider(
            layout, "Мягкость", 0, 100, 50, suffix="%"
        )

        self.eraser_alpha_label = QLabel("Альфа в точке: —", inner)
        layout.addWidget(self.eraser_alpha_label)
        self.eraser_hint = QLabel("", inner)
        self.eraser_hint.setWordWrap(True)
        self.eraser_hint.setStyleSheet("color: #c97a00;")
        self.eraser_hint.hide()
        layout.addWidget(self.eraser_hint)
        layout.addStretch(1)
        page = self._scroll(inner)
        self.tabs.addTab(page, "Резинка")
        return page

    def _on_eraser_brush_toggled(self, checked: bool):
        if self._updating:
            return
        self.controller.set_eraser_mode(self.eraser_mode())
        self.controller.set_active_tool("eraser_brush" if checked else None)

    def _set_eraser_mode(self, mode: str) -> None:
        self.eraser_erase_button.setChecked(mode != "restore")
        self.eraser_restore_button.setChecked(mode == "restore")
        if self._updating:
            return
        self.controller.set_eraser_mode(mode)

    def eraser_mode(self) -> str:
        return "restore" if self.eraser_restore_button.isChecked() else "erase"

    def _build_clothing_tab(self):
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.addWidget(QLabel("Каталог одежды (исходные PNG):"))
        self.catalog_list = QListWidget()
        self.catalog_list.setIconSize(QPixmap(96, 96).size())
        self.catalog_list.currentRowChanged.connect(self._on_catalog_selected)
        layout.addWidget(self.catalog_list, 1)

        catalog_buttons = QHBoxLayout()
        self.add_png_button = QPushButton("Добавить PNG…")
        self.add_png_button.clicked.connect(self._on_add_png)
        self.remove_catalog_button = QPushButton("Удалить из каталога")
        self.remove_catalog_button.clicked.connect(self._on_remove_catalog)
        catalog_buttons.addWidget(self.add_png_button)
        catalog_buttons.addWidget(self.remove_catalog_button)
        layout.addLayout(catalog_buttons)

        self.place_button = QPushButton("Поместить на фото")
        self.place_button.clicked.connect(self._on_place_clothing)
        layout.addWidget(self.place_button)

        layer_buttons = QHBoxLayout()
        self.visibility_button = QPushButton("Скрыть/Показать")
        self.visibility_button.clicked.connect(self._on_toggle_visibility)
        self.replace_button = QPushButton("Заменить PNG…")
        self.replace_button.clicked.connect(self._on_replace_clothing)
        self.delete_button = QPushButton("Удалить слой")
        self.delete_button.clicked.connect(self._on_delete_clothing)
        layer_buttons.addWidget(self.visibility_button)
        layer_buttons.addWidget(self.replace_button)
        layer_buttons.addWidget(self.delete_button)
        layout.addLayout(layer_buttons)

        mouse_hint = QLabel(
            "Мышь: щелчок по одежде/фото/фону выбирает слой; перетаскивание "
            "перемещает выбранный слой; углы рамки — масштаб, верхний маркер — поворот."
        )
        mouse_hint.setWordWrap(True)
        layout.addWidget(mouse_hint)

        page = self._scroll(inner)
        self.tabs.addTab(page, "Одежда")
        self._refresh_catalog()
        return page

    def _make_spin(self, layout, label, minimum, maximum, default):
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(default)
        row.addWidget(spin)
        layout.addLayout(row)
        return spin

    def _make_brush_slider(
        self, layout, label, minimum, maximum, default, *, suffix=""
    ):
        """Единый бегунок кисти с видимым текущим значением."""
        value_label = QLabel(f"{label}: {default}{suffix}")
        layout.addWidget(value_label)

        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(minimum, maximum)
        slider.setValue(default)
        slider.setTracking(True)
        shortcut_hint = (
            " Клавиши [ / ] или Х / Ъ меняют размер активной кисти."
            if label == "Размер кисти" else ""
        )
        slider.setToolTip(f"{label}.{shortcut_hint}")
        slider.valueChanged.connect(
            lambda value, target=value_label, title=label, unit=suffix:
                target.setText(f"{title}: {value}{unit}")
        )
        layout.addWidget(slider)
        return slider

    def _make_compact_double(self, grid, label, minimum, maximum, default, row, col, step=1.0):
        grid.addWidget(QLabel(label), row, col)
        spin = WheelSpinBox()
        spin.setDecimals(2)
        spin.setRange(minimum, maximum)
        spin.setSingleStep(step)
        spin.setValue(default)
        grid.addWidget(spin, row, col + 1)
        return spin

    # ---- обработчики проявки и кистей ------------------------------------
    def _on_develop_slider_sender(self, value):
        self._on_develop_slider(self.sender().property("develop_key"), value)

    def _on_develop_spin_sender(self, value):
        self._on_develop_spin(self.sender().property("develop_key"), value)

    def _on_develop_reset_sender(self, _checked=False):
        self._on_develop_reset(self.sender().property("develop_key"))

    def _on_geometry_sender(self, value):
        self._on_geometry(self.sender().property("geometry_key"), value)

    def _on_develop_slider_pressed(self):
        if self._updating:
            return
        self.controller.begin_interactive_preview()

    def _on_develop_slider_released(self):
        self.controller.end_interactive_preview()

    def _on_develop_slider(self, key, value):
        if self._updating:
            return
        slider, spin = self._develop_controls[key]
        spin.blockSignals(True)
        spin.setValue(value)
        spin.blockSignals(False)
        dragging = slider.isSliderDown()
        self.dispatcher.develop_param(
            key,
            value,
            interactive=True if dragging else None,
            coalesce_large=not dragging,
        )

    def _on_develop_spin(self, key, value):
        if self._updating:
            return
        slider, spin = self._develop_controls[key]
        slider.blockSignals(True)
        slider.setValue(value)
        slider.blockSignals(False)
        self.dispatcher.develop_param(key, value)

    def _on_develop_reset(self, key):
        self.dispatcher.develop_param(key, 0)

    def _on_retouch_brush_toggled(self, checked: bool):
        if self._updating:
            return
        self.controller.set_active_tool("smooth_brush" if checked else None)

    def _on_warp_brush_toggled(self, checked: bool):
        if self._updating:
            return
        self.controller.set_active_tool("warp_brush" if checked else None)

    # ---- геометрия, видимость, непрозрачность ----------------------------
    def _on_geometry(self, key, value):
        if self._updating:
            return
        self.dispatcher.geometry(**{key: value})

    def _on_reset_geometry(self):
        if self._updating:
            return
        self.controller.reset_geometry()

    def _on_visible_checkbox_toggled(self, checked: bool):
        if self._updating:
            return
        layer_id = self.controller.active_layer()
        if layer_id is not None:
            self.controller.set_layer_visible(layer_id, checked)
            self.clothing_changed.emit()

    def _on_opacity_changed(self, value: int):
        if self._updating:
            return
        layer_id = self.controller.active_layer()
        if layer_id is not None:
            self.controller.set_layer_opacity(layer_id, value / 100.0)
            self.clothing_changed.emit()

    # ---- выбор слоя / вкладки --------------------------------------------
    def _on_layer_selected(self, index):
        if self._updating or index < 0:
            return
        layer_id = self.layer_selector.itemData(index)
        if layer_id:
            try:
                self.controller.set_active_layer(layer_id)
            except ValueError as error:
                QMessageBox.warning(self, "Слой недоступен", str(error))
                self._sync_from_controller()

    def _on_tab_changed(self, index):
        if self._updating or index < 0:
            return
        section = self.registry.sections()[index][0]
        self.controller.set_active_section(section)
        self._sync_from_controller()

    def _on_reset(self):
        section = self.controller.active_section()
        self.dispatcher.reset_section(section)

    def _on_reset_photo(self):
        if self.controller.document() is None:
            return
        answer = QMessageBox.warning(
            self, "Вернуть исходное фото",
            "Проявка, пластика и ретушь фотографии будут сброшены к "
            "подготовленному состоянию.\n\n"
            "Кадрирование, выравнивание глаз и положение слоёв сохранятся. "
            "Это действие не является обычной отменой предпросмотра.\n\nПродолжить?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.dispatcher.reset_photo()

    # ---- каталог одежды ---------------------------------------------------
    def set_catalog(self, catalog: ClothingCatalog) -> None:
        """Подключает общий каталог одежды (используется главным окном)."""
        self.catalog = catalog
        self._refresh_catalog()

    def _refresh_catalog(self):
        self.catalog_list.clear()
        for item in self.catalog.list_items():
            entry = QListWidgetItem(item["name"])
            entry.setData(Qt.ItemDataRole.UserRole, item["id"])
            thumb = self.catalog.thumbnail_path(item["id"])
            if os.path.isfile(thumb):
                entry.setIcon(QIcon(QPixmap(thumb).scaled(
                    96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)))
            self.catalog_list.addItem(entry)

    def _selected_catalog_id(self):
        entry = self.catalog_list.currentItem()
        return entry.data(Qt.ItemDataRole.UserRole) if entry else None

    def _on_catalog_selected(self, row):
        pass

    def _on_add_png(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите PNG одежды", "", "PNG (*.png)")
        if path:
            self.add_catalog_png(path)

    def add_catalog_png(self, path, name=None):
        try:
            self.catalog.add_png(path, name=name)
        except (ValueError, FileNotFoundError) as error:
            QMessageBox.warning(self, "Импорт PNG", str(error))
            return None
        self._refresh_catalog()
        return True

    def _on_remove_catalog(self):
        item_id = self._selected_catalog_id()
        if not item_id:
            return
        self.catalog.remove_item(item_id)
        self._refresh_catalog()

    def _on_place_clothing(self):
        item_id = self._selected_catalog_id()
        if not item_id or self.controller.document() is None:
            return None
        return self.place_clothing(item_id)

    def place_clothing(self, item_id):
        document = self.controller.document()
        if document is None:
            return None
        # Сначала фиксируем накопленную обработку: размещение одежды должно
        # идти следующим пунктом общей истории, а не перескакивать через неё.
        if self.controller.has_pending():
            self.controller.accept_pending_as_history()
        before_layers = self.controller.snapshot_layers()
        image = self.catalog.load_original(item_id)
        item = self.catalog.item(item_id)
        layer_id = import_clothing(
            document, image, name=item["name"] if item else "Одежда"
        )
        self.controller.record_layer_structure_change("Размещение одежды", before_layers)
        self.controller.sync_from_document(emit_preview=False)
        self.controller.set_active_layer(layer_id)
        self.clothing_changed.emit()
        return layer_id

    def place_clothing_from_path(self, path, name="Одежда"):
        document = self.controller.document()
        if document is None:
            return None
        if self.controller.has_pending():
            self.controller.accept_pending_as_history()
        before_layers = self.controller.snapshot_layers()
        layer_id = import_clothing(document, path, name=name)
        self.controller.record_layer_structure_change("Размещение одежды", before_layers)
        self.controller.sync_from_document(emit_preview=False)
        self.controller.set_active_layer(layer_id)
        self.clothing_changed.emit()
        return layer_id

    def _on_toggle_visibility(self):
        document = self.controller.document()
        layer_id = self.controller.active_layer()
        if document is None or layer_id is None:
            return
        layer = document.get_layer(layer_id)
        self.controller.set_layer_visible(layer_id, not layer.visible)
        self.clothing_changed.emit()

    def _on_replace_clothing(self):
        document = self.controller.document()
        layer_id = self.controller.active_layer()
        if document is None or layer_id is None:
            return
        layer = document.get_layer(layer_id)
        if not is_clothing_layer(layer):
            QMessageBox.warning(
                self, "Замена одежды",
                "Выберите слой одежды для замены PNG."
            )
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Заменить одежду PNG", "", "PNG (*.png)")
        if path:
            if self.controller.has_pending():
                self.controller.accept_pending_as_history()
            before_layers = self.controller.snapshot_layers()
            replace_clothing(document, layer_id, path)
            self.controller.record_layer_structure_change("Замена одежды", before_layers)
            self.controller.refresh()
            self.clothing_changed.emit()

    def _on_delete_clothing(self):
        document = self.controller.document()
        layer_id = self.controller.active_layer()
        if document is None or layer_id is None:
            return
        if self.controller.has_pending():
            self.controller.accept_pending_as_history()
        before_layers = self.controller.snapshot_layers()
        try:
            remove_clothing(document, layer_id)
        except ValueError as error:
            QMessageBox.warning(self, "Удаление слоя", str(error))
            return
        self.controller.record_layer_structure_change("Удаление одежды", before_layers)
        self.controller.refresh()
        self.clothing_changed.emit()

    # ---- синхронизация с контроллером ------------------------------------
    def _sync_from_controller(self):
        self._updating = True
        try:
            document = self.controller.document()
            section = self.controller.active_section()

            # 1. Активная вкладка.
            section_ids = [s[0] for s in self.registry.sections()]
            if section in section_ids:
                target_tab = section_ids.index(section)
                if self.tabs.currentIndex() != target_tab:
                    self.tabs.setCurrentIndex(target_tab)

            # 2. Единый список слоёв во всех пяти разделах.
            active = self.controller.active_layer()
            entries = [
                (
                    layer.layer_id,
                    layer.name if layer.visible else f"{layer.name} (скрыт)",
                )
                for layer in self.controller.selectable_layers()
            ]
            self.layer_selector.blockSignals(True)
            if getattr(self, "_selector_entries", None) != entries:
                self._selector_entries = entries
                self.layer_selector.clear()
                for layer_id, label in entries:
                    self.layer_selector.addItem(label, layer_id)
            if active is not None:
                idx = self.layer_selector.findData(active)
                if self.layer_selector.currentIndex() != idx:
                    self.layer_selector.setCurrentIndex(idx)
            elif self.layer_selector.currentIndex() != -1:
                self.layer_selector.setCurrentIndex(-1)
            self.layer_selector.blockSignals(False)

            active_layer_obj = (
                document.get_layer(active)
                if document is not None and active is not None
                else None
            )
            has_layer = active_layer_obj is not None

            # 3. Видимость и непрозрачность активного слоя.
            self.layer_visible_checkbox.setEnabled(has_layer)
            self.layer_opacity_spin.setEnabled(has_layer)
            self.reset_geometry_button.setEnabled(has_layer)
            if has_layer:
                self.layer_visible_checkbox.blockSignals(True)
                self.layer_visible_checkbox.setChecked(active_layer_obj.visible)
                self.layer_visible_checkbox.blockSignals(False)
                self.layer_opacity_spin.blockSignals(True)
                self.layer_opacity_spin.setValue(int(round(active_layer_obj.opacity * 100)))
                self.layer_opacity_spin.blockSignals(False)

            # 4. Совместимость выбранного слоя с текущим разделом.
            compatible = self.registry.is_compatible(section, active_layer_obj)
            reason = (
                "" if compatible
                else self.registry.incompatibility_reason(section, active_layer_obj)
            )
            self.layer_hint.setText(reason)
            self.layer_hint.setVisible(bool(reason) and document is not None)

            # Доступность элементов управления разделов по выбранному слою.
            if hasattr(self, "eraser_brush_button"):
                eraser_ok = self.registry.is_compatible("eraser", active_layer_obj)
                self.eraser_brush_button.setEnabled(eraser_ok)
                self.eraser_radius.setEnabled(eraser_ok)
                self.eraser_softness.setEnabled(eraser_ok)
                self.eraser_erase_button.setEnabled(eraser_ok)
                self.eraser_restore_button.setEnabled(eraser_ok)
                eraser_mode = self.controller.eraser_mode()
                self.eraser_erase_button.blockSignals(True)
                self.eraser_restore_button.blockSignals(True)
                self.eraser_erase_button.setChecked(eraser_mode != "restore")
                self.eraser_restore_button.setChecked(eraser_mode == "restore")
                self.eraser_erase_button.blockSignals(False)
                self.eraser_restore_button.blockSignals(False)
                if not eraser_ok and document is not None:
                    self.eraser_hint.setText(
                        self.registry.incompatibility_reason(
                            "eraser", active_layer_obj))
                    self.eraser_hint.show()
                else:
                    self.eraser_hint.hide()
                self.eraser_brush_button.blockSignals(True)
                self.eraser_brush_button.setChecked(
                    eraser_ok and self.controller.active_tool() == "eraser_brush"
                )
                self.eraser_brush_button.blockSignals(False)
            develop_ok = self.registry.is_compatible("develop", active_layer_obj)
            for key, (slider, spin) in self._develop_controls.items():
                slider.setEnabled(develop_ok)
                spin.setEnabled(develop_ok)
                self._develop_reset_buttons[key].setEnabled(develop_ok)

            retouch_ok = self.registry.is_compatible("retouch", active_layer_obj)
            self.retouch_brush_button.setEnabled(retouch_ok)
            self.retouch_radius.setEnabled(retouch_ok)
            self.retouch_strength.setEnabled(retouch_ok)
            self.retouch_brush_button.blockSignals(True)
            self.retouch_brush_button.setChecked(
                retouch_ok and self.controller.active_tool() == "smooth_brush"
            )
            self.retouch_brush_button.blockSignals(False)

            warp_ok = self.registry.is_compatible("warp", active_layer_obj)
            self.warp_brush_button.setEnabled(warp_ok)
            self.warp_radius.setEnabled(warp_ok)
            self.warp_strength.setEnabled(warp_ok)
            self.warp_protect.setEnabled(warp_ok)
            self.warp_brush_button.blockSignals(True)
            self.warp_brush_button.setChecked(
                warp_ok and self.controller.active_tool() == "warp_brush"
            )
            self.warp_brush_button.blockSignals(False)

            clothing_ok = self.registry.is_compatible("clothing", active_layer_obj)
            self.place_button.setEnabled(document is not None)
            self.visibility_button.setEnabled(has_layer)
            self.replace_button.setEnabled(clothing_ok)
            self.delete_button.setEnabled(clothing_ok)

            # 5. Ползунки проявки.
            recipe = self.controller.pending_recipe() or {}
            develop = recipe.get("develop", {})
            for key, (slider, spin) in self._develop_controls.items():
                value = int(develop.get(key, 0))
                slider.blockSignals(True)
                spin.blockSignals(True)
                slider.setValue(value)
                spin.setValue(value)
                slider.blockSignals(False)
                spin.blockSignals(False)

            # 6. Геометрия активного слоя.
            geometry = self.controller.layer_geometry()
            for key, spin in self._geometry_controls.items():
                default = 1.0 if key == "scale" else 0.0
                spin.setEnabled(has_layer)
                # Не перебиваем число, которое пользователь сейчас набирает:
                # иначе курсор и выделение в поле сбрасываются на каждом
                # изменении состояния (аудит §8.1).
                if spin.hasFocus():
                    continue
                spin.blockSignals(True)
                spin.setValue(float(geometry.get(key, default)))
                spin.blockSignals(False)

            # 7. Кнопки сессии предпросмотра.
            has_pending = self.controller.has_pending()
            self.accept_button.setEnabled(has_pending)
            self.cancel_button.setEnabled(has_pending)
            self.reset_button.setEnabled(
                has_layer if section == "clothing"
                else (False if section == "eraser" else compatible)
            )
            self.reset_photo_button.setEnabled(document is not None)
        finally:
            self._updating = False
