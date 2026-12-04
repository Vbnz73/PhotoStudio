"""Правая панель редактора: пять разделов обработки (этап Э5).

ProcessingSection размещает вкладки Проявка/Фон/Ретушь/Пластика/Одежда,
выбор целевого слоя, параметры с ползунками/числами/сбросом и закреплённую
панель действий (До/После, Отменить, Принять, Сброс). Подключается к
ProcessingController и ToolDispatcher; предпросмотр транслируется сигналом
preview_ready в центральное представление фотографии.

Раздел «Фон» предоставляет контейнер, куда существующие элементы удаления
фона перепомещаются без изменения их алгоритмов/сигналов. Каталог одежды
управляет исходными PNG и импортом рабочих слоёв.

Модуль cv2-free (PySide6), тестируется headless (offscreen).
"""

import os
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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
    QDoubleSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from clothing_catalog import ClothingCatalog
from clothing_import import import_clothing, remove_clothing, replace_clothing
from processing_controller import ProcessingController
from tool_dispatcher import ToolDispatcher
from tool_registry import ToolRegistry, DEVELOP_PARAMS


class ProcessingSection(QWidget):
    """Панель обработки с пятью разделами и общей панелью действий."""

    preview_ready = Signal(QImage)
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
        self._geometry_controls = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)

        # Выбор целевого слоя.
        layer_row = QHBoxLayout()
        layer_row.addWidget(QLabel("Слой:"))
        self.layer_selector = QComboBox()
        self.layer_selector.currentIndexChanged.connect(self._on_layer_selected)
        layer_row.addWidget(self.layer_selector, 1)
        root.addLayout(layer_row)
        self.layer_hint = QLabel("")
        self.layer_hint.setWordWrap(True)
        self.layer_hint.setStyleSheet("color: #888;")
        root.addWidget(self.layer_hint)

        # Вкладки разделов.
        self.tabs = QTabWidget()
        self.develop_page = self._build_develop_tab()
        self.background_page = self._build_background_tab()
        self.retouch_page = self._build_retouch_tab()
        self.warp_page = self._build_warp_tab()
        self.clothing_page = self._build_clothing_tab()
        root.addWidget(self.tabs, 1)

        # Закреплённая панель действий.
        actions = QHBoxLayout()
        self.before_after_button = QPushButton("До/После")
        self.before_after_button.setCheckable(True)
        self.before_after_button.toggled.connect(self.controller.set_before_after)
        self.cancel_button = QPushButton("Отменить")
        self.cancel_button.clicked.connect(self.controller.cancel)
        self.accept_button = QPushButton("Принять")
        self.accept_button.clicked.connect(self.controller.accept)
        self.reset_button = QPushButton("Сброс")
        self.reset_button.clicked.connect(self._on_reset)
        actions.addWidget(self.before_after_button)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.accept_button)
        actions.addWidget(self.reset_button)
        root.addLayout(actions)

        # Отдельное явное действие: возврат фото к подготовленному состоянию.
        # Не подменяет отмену предпросмотра; кадрирование/выравнивание глаз
        # сохраняются (сбрасывается только рецепт обработки working-image).
        self.reset_photo_button = QPushButton("Вернуть исходное фото…")
        self.reset_photo_button.setToolTip(
            "Сбросить проявку/пластику/ретушь фотографии. "
            "Кадрирование и выравнивание глаз сохраняются.")
        self.reset_photo_button.clicked.connect(self._on_reset_photo)
        root.addWidget(self.reset_photo_button)

        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.controller.preview_changed.connect(self._on_preview_changed)
        self.controller.state_changed.connect(self._sync_from_controller)
        self._sync_from_controller()

    def _on_preview_changed(self, image: QImage) -> None:
        self.preview_ready.emit(image)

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
            slider.valueChanged.connect(self._on_develop_slider_sender)
            spin.valueChanged.connect(self._on_develop_spin_sender)
            reset.clicked.connect(self._on_develop_reset_sender)
            row.addWidget(slider, 0, 1)
            row.addWidget(spin, 0, 2)
            row.addWidget(reset, 0, 3)
            layout.addLayout(row)
            self._develop_controls[key] = (slider, spin)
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
        layout.addWidget(QLabel("Рисуйте кистью по фотографии в центральной области."))
        self.retouch_radius = self._make_spin(layout, "Размер кисти", 3, 120, 20)
        self.retouch_strength = self._make_spin(layout, "Сила", 0, 100, 50)
        layout.addStretch(1)
        page = self._scroll(inner)
        self.tabs.addTab(page, "Ретушь")
        return page

    def _build_warp_tab(self):
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.addWidget(QLabel("Пластика: локальная деформация кистью"))
        layout.addWidget(QLabel("Рисуйте по фото; одежда и фото деформируются независимо."))
        self.warp_radius = self._make_spin(layout, "Размер кисти", 5, 200, 50)
        self.warp_strength = self._make_spin(layout, "Сила", 1, 60, 20)
        self.warp_protect = QCheckBox("Защищать область (режим защиты)")
        layout.addWidget(self.warp_protect)
        layout.addStretch(1)
        page = self._scroll(inner)
        self.tabs.addTab(page, "Пластика")
        return page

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

        geometry = QGroupBox("Положение и масштаб слоя одежды")
        grid = QGridLayout(geometry)
        self._geometry_controls["dx"] = self._make_double(grid, "Сдвиг X", -2000, 2000, 0, 0)
        self._geometry_controls["dy"] = self._make_double(grid, "Сдвиг Y", -2000, 2000, 0, 1)
        self._geometry_controls["scale"] = self._make_double(grid, "Масштаб", 0.1, 5.0, 1.0, 2, 0.05)
        self._geometry_controls["rotation"] = self._make_double(grid, "Поворот°", -180, 180, 0, 3)
        for key, spin in self._geometry_controls.items():
            spin.setProperty("geometry_key", key)
            spin.valueChanged.connect(self._on_geometry_sender)
        layout.addWidget(geometry)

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

    def _make_double(self, grid, label, minimum, maximum, default, row, step=1.0):
        grid.addWidget(QLabel(label), row, 0)
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSingleStep(step)
        spin.setValue(default)
        grid.addWidget(spin, row, 1)
        return spin

    # ---- обработчики проявки ---------------------------------------------
    def _on_develop_slider_sender(self, value):
        self._on_develop_slider(self.sender().property("develop_key"), value)

    def _on_develop_spin_sender(self, value):
        self._on_develop_spin(self.sender().property("develop_key"), value)

    def _on_develop_reset_sender(self, _checked=False):
        self._on_develop_reset(self.sender().property("develop_key"))

    def _on_geometry_sender(self, value):
        self._on_geometry(self.sender().property("geometry_key"), value)

    def _on_develop_slider(self, key, value):
        if self._updating:
            return
        slider, spin = self._develop_controls[key]
        spin.blockSignals(True)
        spin.setValue(value)
        spin.blockSignals(False)
        self.dispatcher.develop_param(key, value)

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

    # ---- геометрия --------------------------------------------------------
    def _on_geometry(self, key, value):
        if self._updating:
            return
        self.dispatcher.geometry(**{key: value})

    # ---- выбор слоя / вкладки --------------------------------------------
    def _on_layer_selected(self, index):
        if self._updating:
            return
        layer_id = self.layer_selector.itemData(index)
        if layer_id:
            try:
                self.controller.set_active_layer(layer_id)
            except ValueError as error:
                QMessageBox.warning(self, "Слой недоступен", str(error))
                self._sync_from_controller()

    def _on_tab_changed(self, index):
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
            "Кадрирование и выравнивание глаз сохранятся. Это действие не "
            "является обычной отменой предпросмотра.\n\nПродолжить?",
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
        image = self.catalog.load_original(item_id)
        item = self.catalog.item(item_id)
        layer_id = import_clothing(document, image, name=item["name"] if item else "Одежда")
        self.controller.refresh()
        self.controller.set_active_layer(layer_id)
        self.clothing_changed.emit()
        return layer_id

    def place_clothing_from_path(self, path, name="Одежда"):
        document = self.controller.document()
        if document is None:
            return None
        layer_id = import_clothing(document, path, name=name)
        self.controller.refresh()
        self.controller.set_active_layer(layer_id)
        self.clothing_changed.emit()
        return layer_id

    def _on_toggle_visibility(self):
        document = self.controller.document()
        layer_id = self.controller.active_layer()
        if document is None or layer_id is None:
            return
        layer = document.get_layer(layer_id)
        document.set_layer_visible(layer_id, not layer.visible)
        self.controller.refresh()
        self.clothing_changed.emit()

    def _on_replace_clothing(self):
        document = self.controller.document()
        layer_id = self.controller.active_layer()
        if document is None or layer_id is None:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Заменить одежду PNG", "", "PNG (*.png)")
        if path:
            replace_clothing(document, layer_id, path)
            self.controller.refresh()
            self.clothing_changed.emit()

    def _on_delete_clothing(self):
        document = self.controller.document()
        layer_id = self.controller.active_layer()
        if document is None or layer_id is None:
            return
        try:
            remove_clothing(document, layer_id)
        except ValueError as error:
            QMessageBox.warning(self, "Удаление слоя", str(error))
            return
        self.controller.refresh()
        self.clothing_changed.emit()

    # ---- синхронизация с контроллером ------------------------------------
    def _sync_from_controller(self):
        self._updating = True
        try:
            document = self.controller.document()
            section = self.controller.active_section()
            # Вкладка.
            section_ids = [s[0] for s in self.registry.sections()]
            if section in section_ids:
                self.tabs.setCurrentIndex(section_ids.index(section))
            # Селектор слоя.
            self.layer_selector.clear()
            active = self.controller.active_layer()
            for layer in self.controller.compatible_layers(section):
                self.layer_selector.addItem(layer.name, layer.layer_id)
            if active is not None:
                idx = self.layer_selector.findData(active)
                if idx >= 0:
                    self.layer_selector.setCurrentIndex(idx)
            compatible = self.registry.is_compatible(
                section, document.get_layer(active) if document and active else None)
            self.layer_hint.setText(
                "" if compatible else self.registry.incompatibility_reason(
                    section, document.get_layer(active) if document and active else None))
            # Ползунки проявки.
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
            # Геометрия.
            geometry = recipe.get("geometry", {})
            for key, spin in self._geometry_controls.items():
                default = 1.0 if key == "scale" else 0.0
                spin.blockSignals(True)
                spin.setValue(float(geometry.get(key, default)))
                spin.blockSignals(False)
            self.accept_button.setEnabled(self.controller.has_pending())
            self.cancel_button.setEnabled(self.controller.has_pending())
        finally:
            self._updating = False
