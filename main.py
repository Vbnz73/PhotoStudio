import sys
import os
import time


def _configure_stdio_utf8() -> None:
    """Prevent UnicodeEncodeError when stdout/stderr use cp1252/cp866 on Windows."""
    for name in ("stdout", "stderr", "__stdout__", "__stderr__"):
        stream = getattr(sys, name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_configure_stdio_utf8()

import ctypes
from ctypes import wintypes
import shutil
import math
import json
import hashlib
import cv2
import face_landmarker_lite
import numpy as np
import xml.etree.ElementTree as ET
import copy
import uuid
import weakref
import concurrent.futures.thread
from collections import OrderedDict, deque
concurrent.futures.ThreadPoolExecutor = concurrent.futures.thread.ThreadPoolExecutor

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton,
    QFileDialog, QListWidget, QVBoxLayout, QHBoxLayout,
    QSplitter, QComboBox, QLineEdit, QGroupBox, QDockWidget,
    QToolBar, QMessageBox, QDialog, QFormLayout, QInputDialog,
    QDoubleSpinBox, QDialogButtonBox, QListWidgetItem,
    QTreeView, QFileSystemModel, QListView,
    QTabWidget, QSpinBox, QCheckBox, QTableWidget,
    QTableWidgetItem,
    QButtonGroup,
    QColorDialog,    
    QSlider,
    QAbstractItemView, QMenu,
    QStatusBar,
    QSizePolicy, QScrollArea, QStackedWidget, QAbstractSpinBox,
    QGridLayout, QTextEdit, QPlainTextEdit,
)
from PySide6.QtGui import (
    QAction, QPixmap, QImage, QPainter, QPen, QColor, QPainterPath,
    QIcon, QTransform, QImageReader, QImageWriter, QKeySequence, QDrag, QShortcut,
    QActionGroup,
)
from pathlib import Path
import zipfile

from PySide6.QtCore import (
    QFile, QSaveFile, QIODevice, QEvent,
    Qt, QPointF, QRect, QRectF, QDir, QSize, QSettings, QTimer,
    QPoint, QObject, QRunnable, QThreadPool, Signal, QModelIndex,
    QMimeData, QUrl, qVersion, QStandardPaths
)
from thumbnail_provider import get_thumbnail
from photo_grid import PhotoGrid, THUMBNAIL_SIZE
import psphoto
import recovery
from markup_view import MarkupView
from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer
from layer_recipe import (
    RECIPE_KEY,
    is_neutral_geometry,
    is_neutral_recipe,
    is_neutral_retouch,
    is_neutral_warp,
    recipe_fingerprint,
)
from layer_interaction import CanvasLayerManipulator
from processing_controller import (
    BACKGROUND_ROLE,
    PROTECTED_ROLES,
    ProcessingController,
    is_protected,
    layer_role,
)
from processing_section import ProcessingSection
from warp_engine import set_error_handler as set_warp_error_handler
from clothing_catalog import ClothingCatalog
from photo_export import (
    MIN_DPI, MAX_DPI, calculate_export_size, estimate_print_size_mm,
    prepare_export_image, set_image_dpi,
)
from print_layout import render_print_sheet, selected_block
from print_layout_ui import PrintConfirmationDialog, PrintLayoutPanel, PrintPhotoFormatDialog, PrintSheetPreview
from print_physical import assess_print, create_printer, print_to_printer, printer_geometry
from PySide6.QtPrintSupport import QPrintDialog
from mask_feather import MaskFeather
from background_brush import brush_footprint
from background_editor import BrushSession, _history_regions as _brush_history_regions
from document_history import CallableStep
from brush_geometry import brush_diameter
from diagnostics import PhotoDiagnostics
from ui_appearance import THEMES, ShortcutsDialog, apply_theme, themed_icon


BASE_FORMATS = [
    {"name": "Паспорт РФ", "width": 35, "height": 45, "note": ""},
    {"name": "Загранпаспорт", "width": 35, "height": 45, "note": ""},
    {"name": "Анкета на загранпаспорт", "width": 35, "height": 45, "note": ""},
    {"name": "Вид на жительство", "width": 35, "height": 45, "note": ""},
    {"name": "Временная регистрация в Москве", "width": 0, "height": 0, "note": "Размер требует уточнения"},
    {"name": "Разрешение на работу", "width": 30, "height": 40, "note": "Предварительный размер"},
    {"name": "Медицинская книжка", "width": 30, "height": 40, "note": "Предварительный размер"},
    {"name": "Пенсионное удостоверение", "width": 21, "height": 30, "note": "Для новой модели; уточнить"},
    {"name": "Студенческий билет", "width": 30, "height": 40, "note": "Предварительный размер"},
    {"name": "Ветеран войны", "width": 30, "height": 40, "note": "Предварительный размер"},
    {"name": "Военный билет", "width": 30, "height": 40, "note": "Предварительный размер"},
    {"name": "Паспорт моряка", "width": 0, "height": 0, "note": "Размер требует уточнения"},
    {"name": "Водительское удостоверение", "width": 35, "height": 45, "note": ""},
    {"name": "Мать-одиночка", "width": 0, "height": 0, "note": "Размер требует уточнения"},
    {"name": "Пропуск 6×9", "width": 60, "height": 90, "note": ""},
    {"name": "3×4 с уголком слева", "width": 30, "height": 40, "note": ""},
    {"name": "3×4 с уголком справа", "width": 30, "height": 40, "note": ""},
    {"name": "3×4 цветная", "width": 30, "height": 40, "note": ""},
    {"name": "3,5×4,5 цветная", "width": 35, "height": 45, "note": ""},
    {"name": "4×6 чёрно-белая", "width": 40, "height": 60, "note": ""},
    {"name": "Green Card / США", "width": 51, "height": 51, "note": ""},
    {"name": "Шенгенская виза", "width": 35, "height": 45, "note": ""},
    {"name": "Финляндия", "width": 36, "height": 47, "note": "Серый фон"},
    {"name": "Китай", "width": 33, "height": 48, "note": ""},
    {"name": "Канада — виза", "width": 35, "height": 45, "note": ""},
    {"name": "Канада — паспорт", "width": 50, "height": 70, "note": ""},
    {"name": "Англия, ОАЭ, Болгария", "width": 0, "height": 0, "note": "Размер требует уточнения"},
]


# ---------------------------------------------------------
# НАСТРОЙКИ БЫСТРОГО ПРОСМОТРА ФОТОГРАФИЙ
# ---------------------------------------------------------

# Размер миниатюры в сетке.


# Limit concurrent full-image decodes so opening a folder does not launch
# twelve large JPEG decoders at once. Only visible thumbnails are requested.
WORKERS = 4
THUMBNAIL_CACHE_LIMIT = 512

# Размер одной ячейки сетки фотографий.
ITEM_WIDTH = 90
ITEM_HEIGHT = 95

# Поддерживаемые форматы фотографий.
IMAGE_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".bmp",
    ".webp", ".tif", ".tiff"
)

PROJECT_FILTER = ("Проект PhotoStudio (*.psphoto *.pstudio);;"
                  "Самодостаточный проект (*.psphoto);;"
                  "Старый проект JSON (*.pstudio)")
EXPORT_PNG_FILTER = "PNG (*.png)"
EXPORT_JPEG_FILTER = "JPEG (*.jpg *.jpeg)"


# ---------------------------------------------------------
# СЕТКА ФОТОГРАФИЙ С ПОДДЕРЖКОЙ ПЕРЕТАСКИВАНИЯ
# ---------------------------------------------------------


# ---------------------------------------------------------
# СИГНАЛЫ ДЛЯ ПЕРЕДАЧИ ГОТОВЫХ МИНИАТЮР
# ---------------------------------------------------------

class ThumbnailSignals(QObject):
    # A generation and file stamp prevent stale workers from replacing new items.
    finished = Signal(str, object, int, object)


# ---------------------------------------------------------
# ЗАДАЧА ЗАГРУЗКИ ОДНОЙ МИНИАТЮРЫ
# ---------------------------------------------------------

def _thumbnail_file_stamp(path):
    """Identify the file version without reading the photo into the UI thread."""
    try:
        stat = os.stat(path)
        return (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)
    except OSError:
        return None


def _transparent_shell_thumbnail(image):
    """Some HBITMAPs carry RGB data but an entirely unset alpha channel.

    The Shell's bitmap is ambiguous in that case. Decode the source instead of
    treating a non-null yet invisible icon as a successfully loaded thumbnail.
    Genuine transparency is preserved by the source decoder.
    """
    if image is None or image.isNull():
        return True
    if not image.hasAlphaChannel():
        return False
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    pixels = np.frombuffer(rgba.constBits(), dtype=np.uint8).reshape(
        rgba.height(), rgba.bytesPerLine()
    )[:, :rgba.width() * 4].reshape(rgba.height(), rgba.width(), 4)
    return not np.any(pixels[:, :, 3])


class ThumbnailTask(QRunnable):
    """Load an image off-thread and always return a completion to the model."""

    def __init__(self, path, signals, generation, stamp, diagnostics):
        super().__init__()
        self.path = path
        self.signals = signals
        self.generation = generation
        self.stamp = stamp
        self.diagnostics = diagnostics

    def run(self):
        image = None
        try:
            with self.diagnostics.trace("thumbnail.load", self.path, generation=self.generation) as trace:
                try:
                    with trace.stage("shell"):
                        image = get_thumbnail(self.path, THUMBNAIL_SIZE, THUMBNAIL_SIZE)
                        if _transparent_shell_thumbnail(image):
                            image = None
                    trace.set_result(shell="empty" if image is None else "ok")
                except Exception as error:
                    # Shell errors must not leave a path permanently marked loading.
                    trace.set_result(shell="error", shell_error=type(error).__name__)
                    image = None
                if image is None:
                    with trace.stage("source_decode"):
                        reader = QImageReader(self.path)
                        reader.setAutoTransform(True)
                        source_size = reader.size()
                        if source_size.isValid():
                            source_size.scale(QSize(THUMBNAIL_SIZE, THUMBNAIL_SIZE),
                                              Qt.AspectRatioMode.KeepAspectRatio)
                            reader.setScaledSize(source_size)
                        image = reader.read()
                        if image.isNull():
                            # The decoder's free-form error text can contain a full path.
                            trace.set_result(outcome="unreadable", decoder_error=reader.error().name)
                if image is not None and not image.isNull():
                    if image.width() > THUMBNAIL_SIZE or image.height() > THUMBNAIL_SIZE:
                        image = image.scaled(
                            THUMBNAIL_SIZE, THUMBNAIL_SIZE,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    trace.set_result(width=image.width(), height=image.height())
        except Exception:
            image = None
        try:
            self.signals.finished.emit(self.path, image, self.generation, self.stamp)
        except RuntimeError:
            # A closing window may already have destroyed its signal receiver.
            pass

class BrushSignals(QObject):
    patch = Signal(object, object)
    finished = Signal(object, object, object)


class BrushTask(QRunnable):
    """Calculate and composite one exact mask update without touching widgets."""

    def __init__(self, job, signals, session=None):
        super().__init__()
        self.job = job
        self.signals = signals
        self.session = session

    def run(self):
        result = None
        error = None
        try:
            kind = self.job.get("kind", "brush")
            if kind == "brush":
                footprint = brush_footprint(
                    self.job["shape"], self.job["start"], self.job["end"],
                    self.job["size"], self.job["softness"],
                )
                result = (self.session.apply(footprint, self.job["type"],
                                             self.job.get("stroke_id"))
                          if self.session is not None else footprint)
            elif kind == "finish":
                result = self.session.finish_stroke(self.job["stroke_id"]) if self.session else []
            elif kind == "history":
                # История документа исполняется в GUI-потоке (см. очередь).
                result = None
            else:
                raise ValueError(f"Unknown brush operation: {kind}")
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        try:
            self.signals.finished.emit(self.job, result, error)
        except RuntimeError:
            # The window can have been closed while OpenCV was working.
            pass


# ---------------------------------------------------------
# МОДЕЛЬ ДЕРЕВА ПАПОК
# ---------------------------------------------------------

class FolderOnlyFileSystemModel(QFileSystemModel):
    """Hide expanders on empty folders only after Qt's async scan completes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loaded_directories = set()
        self.directoryLoaded.connect(self._directory_loaded)

    @staticmethod
    def _directory_key(path):
        return os.path.normcase(os.path.normpath(os.path.abspath(path)))

    def _directory_loaded(self, path):
        self._loaded_directories.add(self._directory_key(path))
        index = self.index(path)
        if index.isValid():
            # Tell the tree to reconsider just this expander, not the window.
            self.dataChanged.emit(index, index, [])

    def hasChildren(self, parent=QModelIndex()):
        if not parent.isValid():
            return super().hasChildren(parent)
        if parent.column() != 0 or not self.isDir(parent):
            return False
        key = self._directory_key(self.filePath(parent))
        if self.canFetchMore(parent):
            self._loaded_directories.discard(key)
            self.fetchMore(parent)
            return True
        if key not in self._loaded_directories:
            # fetchMore is asynchronous: rowCount() is not authoritative yet.
            return True
        return any(self.isDir(self.index(row, 0, parent))
                   for row in range(self.rowCount(parent)))

# ---------------------------------------------------------
# ДЕРЕВО ПАПОК С ПОДДЕРЖКОЙ ПЕРЕМЕЩЕНИЯ ФОТОГРАФИЙ
# ---------------------------------------------------------

class PhotoFolderTree(QTreeView):

    def __init__(self, move_callback, parent=None):
        super().__init__(parent)

        # Сохраняем функцию перемещения файлов.
        self.move_callback = move_callback

    def dragEnterEvent(self, event):
        # Принимаем только перетаскивание файлов.
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        # Разрешаем перетаскивание над папками.
        index = self.indexAt(event.position().toPoint())

        if index.isValid() and self.model().isDir(index):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        # Определяем папку, на которую бросили фотографии.
        index = self.indexAt(event.position().toPoint())

        if not index.isValid():
            event.ignore()
            return

        if not self.model().isDir(index):
            event.ignore()
            return

        destination_folder = self.model().filePath(index)

        # Получаем пути перетаскиваемых файлов.
        source_paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile()
        ]

        if not source_paths:
            event.ignore()
            return

        # Передаём файлы главному окну для перемещения.
        self.move_callback(
            source_paths,
            destination_folder
        )

        event.acceptProposedAction()

class FormatDialog(QDialog):
    def __init__(self, parent=None, data=None):
        super().__init__(parent)

        self.setWindowTitle("Параметры формата")
        self.setMinimumWidth(320)

        data = data or {}
        self.original_data = dict(data)
        self.units = data.get("units", "mm")

        unit_suffixes = {
            "mm": " мм",
            "in": " ″",
            "px": " px"
        }
        unit_suffix = unit_suffixes.get(self.units, " ед.")

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.markup_combo = QComboBox()
        self.markup_combo.addItems([
            "Разметка по двум точкам",
            "Разметка по трём точкам (ГОСТ)"
        ])

        saved_markup = data.get("markup_type", "Разметка по двум точкам")
        if saved_markup not in [
            "Разметка по двум точкам",
            "Разметка по трём точкам (ГОСТ)",
            "Как Бог на душу положит"
        ]:
            saved_markup = "Разметка по двум точкам"

        self.markup_combo.setCurrentText(saved_markup)

        self.name_edit = QLineEdit(data.get("name", ""))

        self.width_spin = QDoubleSpinBox()
        self.width_spin.setRange(0, 1000)
        self.width_spin.setDecimals(1)
        self.width_spin.setSuffix(unit_suffix)
        
        width_value = data.get("width", 35)
        try:
            width_value = float(width_value) if width_value else 0.0
        except (TypeError, ValueError):
            width_value = 35.0
        self.width_spin.setValue(width_value)

        self.height_spin = QDoubleSpinBox()
        self.height_spin.setRange(0, 1000)
        self.height_spin.setDecimals(1)
        self.height_spin.setSuffix(unit_suffix)

        height_value = data.get("height", 45)
        try:
            height_value = float(height_value) if height_value else 0.0
        except (TypeError, ValueError):
            height_value = 45.0
        self.height_spin.setValue(height_value)
        self.top_margin_spin = QDoubleSpinBox()
        self.top_margin_spin.setRange(0, 999999.9)
        self.top_margin_spin.setDecimals(1)
        self.top_margin_spin.setSingleStep(0.1)
        self.top_margin_spin.setSuffix(unit_suffix)
        self.top_margin_spin.setValue(float(data.get("top_margin", 3.0) or 0))

        self.head_size_spin = QDoubleSpinBox()
        self.head_size_spin.setRange(0, 999999.9)
        self.head_size_spin.setDecimals(1)
        self.head_size_spin.setSingleStep(0.1)
        self.head_size_spin.setSuffix(unit_suffix)
        head_value = data.get("head_size")

        if head_value is None or head_value == "":
            try:
                head_value = (
                    self.height_spin.value()
                    - self.top_margin_spin.value()
                    - float(data.get("bottom_margin", 0) or 0)
                )
            except (TypeError, ValueError):
                head_value = 0

        try:
            head_value = float(head_value)
        except (TypeError, ValueError):
            head_value = 0

        self.head_size_spin.setValue(max(0, head_value))

        self.face_size_spin = QDoubleSpinBox()
        self.face_size_spin.setRange(0, 999999.9)
        self.face_size_spin.setDecimals(1)
        self.face_size_spin.setSingleStep(0.1)
        self.face_size_spin.setSuffix(unit_suffix)
        self.face_size_spin.setValue(
            float(data.get("face_size", data.get("front_size", 0)) or 0)
        )

        self.bottom_margin_spin = QDoubleSpinBox()
        self.bottom_margin_spin.setRange(0, 999999.9)
        self.bottom_margin_spin.setDecimals(1)
        self.bottom_margin_spin.setSingleStep(0.1)
        self.bottom_margin_spin.setSuffix(unit_suffix)
        self.bottom_margin_spin.setValue(float(data.get("bottom_margin", 3.0) or 0))

        self.note_edit = QLineEdit(data.get("note", ""))

        self.head_size_spin.setMaximum(
            max(0, self.height_spin.value() - self.top_margin_spin.value())
        )
        self.recalculate_bottom_margin()

        self.height_spin.valueChanged.connect(self.recalculate_head_size)
        self.top_margin_spin.valueChanged.connect(self.recalculate_head_size)
        self.bottom_margin_spin.valueChanged.connect(self.recalculate_head_size)
        self.head_size_spin.valueChanged.connect(self.recalculate_bottom_margin)

        self.markup_combo.currentTextChanged.connect(self.update_markup_fields)
        self.update_markup_fields()
        
        form.addRow("Тип разметки:", self.markup_combo)        
        form.addRow("Название:", self.name_edit)
        form.addRow("Ширина:", self.width_spin)
        form.addRow("Высота:", self.height_spin)
        form.addRow("Верхнее поле:", self.top_margin_spin)
        form.addRow("Размер головы:", self.head_size_spin)
        form.addRow("Лицевая часть:", self.face_size_spin)
        form.addRow("Нижнее поле:", self.bottom_margin_spin)
        form.addRow("Примечание:", self.note_edit)

        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def update_markup_fields(self, _text=None):
        markup_type = self.markup_combo.currentText()

        if markup_type == "Разметка по двум точкам":
            self.top_margin_spin.setEnabled(True)
            self.bottom_margin_spin.setEnabled(True)
            self.face_size_spin.setEnabled(False)
            self.head_size_spin.setEnabled(True)

        elif markup_type == "Разметка по трём точкам (ГОСТ)":
            self.top_margin_spin.setEnabled(True)
            self.bottom_margin_spin.setEnabled(False)
            self.face_size_spin.setEnabled(True)
            self.head_size_spin.setEnabled(False)

        else:
            self.top_margin_spin.setEnabled(True)
            self.bottom_margin_spin.setEnabled(True)
            self.face_size_spin.setEnabled(True)
            self.head_size_spin.setEnabled(True)

    def recalculate_head_size(self, _value=None):
        if self.markup_combo.currentText() != "Разметка по двум точкам":
            return

        height = self.height_spin.value()
        top = self.top_margin_spin.value()
        bottom = self.bottom_margin_spin.value()

        new_head = max(0, height - top - bottom)

        self.head_size_spin.blockSignals(True)
        self.head_size_spin.setValue(new_head)
        self.head_size_spin.blockSignals(False)

    def recalculate_bottom_margin(self, _value=None):
        if self.markup_combo.currentText() != "Разметка по двум точкам":
            return

        height = self.height_spin.value()
        top = self.top_margin_spin.value()
        head = self.head_size_spin.value()

        new_bottom = max(0, height - top - head)

        self.bottom_margin_spin.blockSignals(True)
        self.bottom_margin_spin.setValue(new_bottom)
        self.bottom_margin_spin.blockSignals(False)

    def get_data(self):
        result = dict(self.original_data)
        result.update({
            "name": self.name_edit.text().strip(),
            "width": self.width_spin.value(),
            "height": self.height_spin.value(),
            "markup_type": self.markup_combo.currentText(),
            "top_margin": self.top_margin_spin.value(),
            "head_size": self.head_size_spin.value(),
            "face_size": self.face_size_spin.value(),
            "bottom_margin": self.bottom_margin_spin.value(),
            "note": self.note_edit.text().strip(),
        })
        return result


_face_landmarker = None



def detect_head_top_on_white_background(
    image_data, face_rect, left_eye, right_eye, nose_bridge
):
    height, width = image_data.shape[:2]

    # 1. Берём синий канал RGB-изображения.
    blue = image_data[:, :, 2]

    # 2. Сглаживаем небольшие шумы.
    blurred = cv2.GaussianBlur(blue, (5, 5), 0)

    # 3. Отделяем человека от белого фона методом Otsu.
    threshold_value = 180

    _, mask = cv2.threshold(
        blurred,
        threshold_value,
        255,
        cv2.THRESH_BINARY_INV
    )

    print("Порог Otsu:", threshold_value)

    # 4. Убираем мелкий шум и соединяем небольшие разрывы.
    mask = cv2.morphologyEx(
        mask,
        cv2.MORPH_CLOSE,
        np.ones((3, 3), np.uint8)
    )

    mask = cv2.morphologyEx(
        mask,
        cv2.MORPH_OPEN,
        np.ones((3, 3), np.uint8)
    )

    # Временная диагностическая функция.
    # Она только сохраняет изображение и не меняет алгоритм.
    def save_debug(
        selected=0,
        labels=None,
        seed_point=None,
        head_point=None
    ):
        import os

        original = cv2.cvtColor(
            image_data.copy(),
            cv2.COLOR_RGB2BGR
        )

        panel_original = original.copy()
        panel_result = original.copy()

        panel_mask = cv2.cvtColor(
            mask,
            cv2.COLOR_GRAY2BGR
        )

        eye_left = (
            int(round(left_eye.x())),
            int(round(left_eye.y()))
        )

        eye_right = (
            int(round(right_eye.x())),
            int(round(right_eye.y()))
        )

        bridge = (
            int(round(nose_bridge.x())),
            int(round(nose_bridge.y()))
        )

        midpoint_x = (left_eye.x() + right_eye.x()) / 2
        midpoint_y = (left_eye.y() + right_eye.y()) / 2

        eye_dx = right_eye.x() - left_eye.x()
        eye_dy = right_eye.y() - left_eye.y()
        eye_distance = math.hypot(eye_dx, eye_dy)

        if eye_distance >= 10:
            up_x = eye_dy / eye_distance
            up_y = -eye_dx / eye_distance

            side_x = -up_y
            side_y = up_x

            corridor = eye_distance * 0.35
            max_distance = face_rect.height() * 1.5

            # Центральная линия через середину глаз.
            axis_start = (
                int(round(midpoint_x)),
                int(round(midpoint_y))
            )

            axis_end = (
                int(round(midpoint_x + up_x * max_distance)),
                int(round(midpoint_y + up_y * max_distance))
            )

            # Текущий коридор алгоритма начинается от переносицы.
            start_distance = eye_distance * 0.15

            p1 = (
                int(round(
                    nose_bridge.x()
                    + up_x * start_distance
                    + side_x * corridor
                )),
                int(round(
                    nose_bridge.y()
                    + up_y * start_distance
                    + side_y * corridor
                ))
            )

            p2 = (
                int(round(
                    nose_bridge.x()
                    + up_x * start_distance
                    - side_x * corridor
                )),
                int(round(
                    nose_bridge.y()
                    + up_y * start_distance
                    - side_y * corridor
                ))
            )

            p3 = (
                int(round(
                    nose_bridge.x()
                    + up_x * max_distance
                    - side_x * corridor
                )),
                int(round(
                    nose_bridge.y()
                    + up_y * max_distance
                    - side_y * corridor
                ))
            )

            p4 = (
                int(round(
                    nose_bridge.x()
                    + up_x * max_distance
                    + side_x * corridor
                )),
                int(round(
                    nose_bridge.y()
                    + up_y * max_distance
                    + side_y * corridor
                ))
            )

            polygon = np.array(
                [p1, p2, p3, p4],
                dtype=np.int32
            )

            # Синяя линия — перпендикуляр через середину глаз.
            cv2.line(
                panel_original,
                axis_start,
                axis_end,
                (255, 0, 0),
                2
            )

            cv2.line(
                panel_result,
                axis_start,
                axis_end,
                (255, 0, 0),
                2
            )

            # Зелёный контур — фактический коридор поиска.
            cv2.polylines(
                panel_original,
                [polygon],
                True,
                (0, 255, 0),
                2
            )

            cv2.polylines(
                panel_result,
                [polygon],
                True,
                (0, 255, 0),
                2
            )

        # Жёлтая линия — линия глаз.
        cv2.line(
            panel_original,
            eye_left,
            eye_right,
            (0, 255, 255),
            2
        )

        cv2.line(
            panel_result,
            eye_left,
            eye_right,
            (0, 255, 255),
            2
        )

        # Отмечаем глаза.
        cv2.circle(panel_original, eye_left, 5, (0, 255, 255), -1)
        cv2.circle(panel_original, eye_right, 5, (0, 255, 255), -1)

        cv2.circle(panel_result, eye_left, 5, (0, 255, 255), -1)
        cv2.circle(panel_result, eye_right, 5, (0, 255, 255), -1)

        # Розовая точка — переносица.
        cv2.circle(panel_original, bridge, 6, (255, 0, 255), -1)
        cv2.circle(panel_result, bridge, 6, (255, 0, 255), -1)

        # Оранжевая точка — контрольная точка выбора компонента.
        if seed_point is not None:
            seed = (
                int(round(seed_point[0])),
                int(round(seed_point[1]))
            )

            cv2.circle(
                panel_original,
                seed,
                6,
                (0, 165, 255),
                2
            )

            cv2.circle(
                panel_result,
                seed,
                6,
                (0, 165, 255),
                2
            )

        # Выделяем выбранный компонент силуэта.
        if labels is not None and selected > 0:
            component = labels == selected

            panel_mask[component] = (0, 180, 255)

        # Красная точка — найденная макушка.
        if head_point is not None:
            head = (
                int(round(head_point[0])),
                int(round(head_point[1]))
            )

            cv2.circle(
                panel_result,
                head,
                9,
                (0, 0, 255),
                3
            )

            cv2.drawMarker(
                panel_result,
                head,
                (0, 0, 255),
                cv2.MARKER_CROSS,
                20,
                2
            )

        # Подписи панелей.
        cv2.putText(
            panel_original,
            "GEOMETRY",
            (15, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (255, 255, 255),
            2
        )

        cv2.putText(
            panel_mask,
            "MASK / COMPONENT",
            (15, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 0, 255),
            2
        )

        cv2.putText(
            panel_result,
            "DETECTED HEAD TOP",
            (15, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (255, 255, 255),
            2
        )

        # Объединяем три изображения рядом.
        debug_image = np.hstack((
            panel_original,
            panel_mask,
            panel_result
        ))

        # Если изображение слишком широкое — уменьшаем его.
        if debug_image.shape[1] > 2400:
            scale = 2400 / debug_image.shape[1]

            debug_image = cv2.resize(
                debug_image,
                None,
                fx=scale,
                fy=scale,
                interpolation=cv2.INTER_AREA
            )

        debug_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "head_top_debug.png"
        )

        try:
            cv2.imwrite(debug_path, debug_image)
        except Exception:
            pass

    # 5. Проверяем расстояние между глазами.
    eye_dx = right_eye.x() - left_eye.x()
    eye_dy = right_eye.y() - left_eye.y()

    eye_distance = math.hypot(eye_dx, eye_dy)

    if eye_distance < 10:
        save_debug()
        return None

    # 6. Строим единичный вектор перпендикулярно линии глаз.
    up_x = eye_dy / eye_distance
    up_y = -eye_dx / eye_distance

    side_x = -up_y
    side_y = up_x

    # 7. Выбираем компонент силуэта в области лица.
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(
        mask,
        connectivity=8
    )

    seed_x = int(round(nose_bridge.x()))
    seed_y = int(round(nose_bridge.y() - up_y * eye_distance * 0.25))

    seed_x = max(0, min(width - 1, seed_x))
    seed_y = max(0, min(height - 1, seed_y))

    selected = int(labels[seed_y, seed_x])

    # Если контрольная точка попала на разрыв маски,
    # ищем ближайший компонент в небольшой области.
    if selected == 0:
        radius = max(3, int(eye_distance * 0.25))

        x1 = max(0, seed_x - radius)
        x2 = min(width, seed_x + radius + 1)
        y1 = max(0, seed_y - radius)
        y2 = min(height, seed_y + radius + 1)

        nearby = labels[y1:y2, x1:x2]

        values, counts = np.unique(
            nearby[nearby > 0],
            return_counts=True
        )

        if len(values):
            selected = int(values[np.argmax(counts)])

    if selected == 0:
        save_debug(
            selected=selected,
            labels=labels,
            seed_point=(seed_x, seed_y)
        )
        return None

    # 8. Получаем координаты пикселей выбранного силуэта.
    component_y, component_x = np.where(labels == selected)

    # 9. Рассчитываем положение каждого пикселя.
    rel_x = component_x.astype(np.float32) - nose_bridge.x()
    rel_y = component_y.astype(np.float32) - nose_bridge.y()

    distance_up = rel_x * up_x + rel_y * up_y
    distance_side = rel_x * side_x + rel_y * side_y

    # 10. Ограничиваем область поиска коридором.
    face_height = face_rect.height()

    if face_height <= 0:
        save_debug(
            selected=selected,
            labels=labels,
            seed_point=(seed_x, seed_y)
        )
        return None

    corridor = eye_distance * 0.35
    max_distance = face_height * 1.5

    region = (
        (distance_up > eye_distance * 0.15) &
        (distance_up < max_distance) &
        (np.abs(distance_side) <= corridor)
    )

    if not np.any(region):
        save_debug(
            selected=selected,
            labels=labels,
            seed_point=(seed_x, seed_y)
        )
        return None

    # 11. Находим самую верхнюю часть силуэта в коридоре.
    candidate_x = component_x[region]
    candidate_y = component_y[region]
    candidate_distance = distance_up[region]

    top_distance = float(np.max(candidate_distance))

    top_band = max(2.0, eye_distance * 0.06)

    top_indices = candidate_distance >= top_distance - top_band

    top_x = float(np.median(candidate_x[top_indices]))
    top_y = float(np.median(candidate_y[top_indices]))

    # 12. Дополнительная проверка положения макушки.
    if top_y >= nose_bridge.y():
        save_debug(
            selected=selected,
            labels=labels,
            seed_point=(seed_x, seed_y),
            head_point=(top_x, top_y)
        )
        return None

    if top_distance < eye_distance * 0.2:
        save_debug(
            selected=selected,
            labels=labels,
            seed_point=(seed_x, seed_y),
            head_point=(top_x, top_y)
        )
        return None

    if top_distance > max_distance:
        save_debug(
            selected=selected,
            labels=labels,
            seed_point=(seed_x, seed_y),
            head_point=(top_x, top_y)
        )
        return None

    # Сохраняем диагностику успешного определения.
    save_debug(
        selected=selected,
        labels=labels,
        seed_point=(seed_x, seed_y),
        head_point=(top_x, top_y)
    )

    return QPointF(top_x, top_y)


def detect_face_and_eyes(pixmap):
    global _face_landmarker

    if _face_landmarker is None:
        _smoke_stage(log_path, "SVG: done; model lookup: start")
        model_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "face_landmarker.task"
        )
        if not os.path.isfile(model_path):
            raise FileNotFoundError(
                f"Не найдена модель распознавания лица:\n{model_path}\n\n"
                "Файл face_landmarker.task должен находиться рядом с main.py."
            )
        try:
            _face_landmarker = face_landmarker_lite.FaceLandmarker(model_path)
        except Exception as e:
            raise RuntimeError(f"Ошибка инициализации модели: {e}")

    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGB888)
    width = image.width()
    height = image.height()
    stride = image.bytesPerLine()
    ptr = image.bits()
    data = np.frombuffer(ptr, dtype=np.uint8)
    data = data.reshape((height, stride))
    data = data[:, :width * 3]
    data = data.reshape((height, width, 3))
    data = np.ascontiguousarray(data)

    result = _face_landmarker.detect(data)

    if not result.face_landmarks:
        return None

    landmarks = result.face_landmarks[0]
    points = [
        QPointF(point.x * width, point.y * height)
        for point in landmarks
    ]

    min_x = min(point.x() for point in points)
    max_x = max(point.x() for point in points)
    min_y = min(point.y() for point in points)
    max_y = max(point.y() for point in points)

    face_rect = QRectF(
        min_x, min_y,
        max_x - min_x,
        max_y - min_y
    )

    def safe_iris_center(indices):
        valid = [i for i in indices if i < len(points)]
        if not valid:
            return None
        return QPointF(
            sum(points[i].x() for i in valid) / len(valid),
            sum(points[i].y() for i in valid) / len(valid)
        )

    eye1 = safe_iris_center(range(468, 473))
    eye2 = safe_iris_center(range(473, 478))

    if eye1 is None:
        if len(points) > 133 and len(points) > 33:
            eye1 = QPointF((points[33].x() + points[133].x()) / 2, (points[33].y() + points[133].y()) / 2)
    if eye2 is None:
        if len(points) > 362 and len(points) > 263:
            eye2 = QPointF((points[362].x() + points[263].x()) / 2, (points[362].y() + points[263].y()) / 2)

    if eye1 is None or eye2 is None:
        return None

    eyes = sorted([eye1, eye2], key=lambda p: p.x())
    left_eye = eyes[0]
    right_eye = eyes[1]

    chin = points[152] if len(points) > 152 else None
    nose_bridge = points[168] if len(points) > 168 else None
    eye_center = QPointF(
        (left_eye.x() + right_eye.x()) / 2,
        (left_eye.y() + right_eye.y()) / 2
    )

    if chin is not None:
        # Линия между глазами
        eye_dx = right_eye.x() - left_eye.x()
        eye_dy = right_eye.y() - left_eye.y()

        eye_distance = math.hypot(eye_dx, eye_dy)

        if eye_distance > 1:
            # Строго 90 градусов к линии глаз
            perp_x = -eye_dy / eye_distance
            perp_y = eye_dx / eye_distance

            # Направляем перпендикуляр от глаз ВВЕРХ,
            # то есть в сторону, противоположную подбородку
            chin_dx = chin.x() - eye_center.x()
            chin_dy = chin.y() - eye_center.y()

            if perp_x * chin_dx + perp_y * chin_dy > 0:
                perp_x = -perp_x
                perp_y = -perp_y

            # Область поиска макушки.
            # Ищем только в узком коридоре вокруг
            # перпендикуляра от центра глаз.
            search_half_width = eye_distance * 0.45
            search_length = eye_distance * 2.5

            # Точка, до которой разрешён поиск
            search_end = QPointF(
                eye_center.x() + perp_x * search_length,
                eye_center.y() + perp_y * search_length
            )

            # Ограничиваем область поиска координатами изображения
            search_x_min = max(
                0.0,
                min(eye_center.x(), search_end.x()) - search_half_width
            )
            search_x_max = min(
                float(width),
                max(eye_center.x(), search_end.x()) + search_half_width
            )
            search_y_min = max(
                0.0,
                min(eye_center.y(), search_end.y()) - search_half_width
            )
            search_y_max = min(
                float(height),
                max(eye_center.y(), search_end.y()) + search_half_width
            )

            # Сначала берём приблизительную макушку
            # по геометрии: от центра глаз по перпендикуляру.
            head_top = search_end

            # Проверяем, что точка действительно находится
            # выше глаз и в пределах фотографии.
            if (
                head_top.y() >= eye_center.y()
                or head_top.x() < search_x_min
                or head_top.x() > search_x_max
                or head_top.y() < search_y_min
                or head_top.y() > search_y_max
            ):
                head_top = QPointF(
                    eye_center.x() + perp_x * eye_distance * 1.8,
                    eye_center.y() + perp_y * eye_distance * 1.8
                )
        else:
            head_top = None
    else:
        head_top = None

    # Пытаемся определить настоящую макушку по силуэту.
    if nose_bridge is not None:
        try:
            silhouette_head_top = detect_head_top_on_white_background(
                data,
                face_rect,
                left_eye,
                right_eye,
                nose_bridge
            )

            if silhouette_head_top is not None:
                head_top = silhouette_head_top

        except Exception as e:
            print(f"Ошибка определения макушки: {e}")

    return face_rect, left_eye, right_eye, head_top, chin


class FormatPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.pixmap = QPixmap()
        self.aspect_ratio = 35 / 45

        self.head_top = None
        self.chin = None
        self.left_eye = None
        self.right_eye = None

        self.top_margin = 5
        self.head_size = 30
        self.face_size = 9
        self.markup_type = "Разметка по двум точкам"
        self.format_height = 45
        self.black_white = False

        # Параметры уголка для отображения в образце.
        self.corner_enabled = False
        self.corner_width = 0
        self.corner_height = 0
        self.corner_type = 0
        self.corner_shape = "Прямой срез"

        self.setMinimumSize(180, 230)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )

    def set_photo(self, pixmap):
        self.pixmap = pixmap
        self.update()

    def set_format(
        self,
        width,
        height,
        top_margin,
        head_size,
        face_size,
        markup_type
    ):
        if width > 0 and height > 0:
            self.aspect_ratio = width / height
            self.format_height = height

        self.top_margin = top_margin
        self.head_size = head_size
        self.face_size = face_size
        self.markup_type = markup_type

        self.update()

    def set_landmarks(self, head_top, chin, left_eye, right_eye):
        self.head_top = head_top
        self.chin = chin
        self.left_eye = left_eye
        self.right_eye = right_eye
        self.update()

    def set_corner(self, enabled, width, height, corner_type, shape):
        # Получаем настройки уголка из окна «Форматы».
        self.corner_enabled = enabled
        self.corner_width = width
        self.corner_height = height
        self.corner_type = corner_type
        self.corner_shape = shape

        # Перерисовываем образец с новыми параметрами.
        self.update()

    def set_black_white(self, enabled):
        self.black_white = enabled
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().dark())

        if self.pixmap.isNull():
            return

        image = self.pixmap.toImage()

        if self.black_white:
            image = image.convertToFormat(
                QImage.Format.Format_Grayscale8
            )

        source = QRectF(
            0, 0,
            image.width(),
            image.height()
        )

        if (
            self.head_top is not None
            and self.chin is not None
            and self.head_top.y() < self.chin.y()
            and self.head_size > 0
            and self.top_margin >= 0
        ):
            head_height = self.chin.y() - self.head_top.y()

            if self.markup_type == "Разметка по трём точкам (ГОСТ)":
                eye_line_y = (
                    self.left_eye.y() + self.right_eye.y()
                ) / 2 if (
                    self.left_eye is not None
                    and self.right_eye is not None
                ) else self.head_top.y() + head_height * 0.48

                face_height = self.chin.y() - eye_line_y
                reference_size = self.face_size

                if face_height <= 0:
                    return

                crop_height = (
                    face_height
                    * self.format_height
                    / reference_size
                )
            else:
                reference_size = self.head_size

                if reference_size <= 0:
                    return

                crop_height = (
                    head_height
                    * self.format_height
                    / reference_size
                )

            if self.format_height <= 0:
                return

            crop_width = crop_height * self.aspect_ratio

            eye_center_x = (
                (self.left_eye.x() + self.right_eye.x()) / 2
                if self.left_eye is not None
                and self.right_eye is not None
                else self.head_top.x()
            )

            crop_x = eye_center_x - crop_width / 2

            crop_y = self.head_top.y() - (
                crop_height * self.top_margin
                / self.format_height
            )

            source = QRectF(
                crop_x,
                crop_y,
                crop_width,
                crop_height
            )


        if source.isEmpty():
            return

        # Сохраняем пропорции кадра без растягивания фотографии.
        if source.width() / source.height() > self.aspect_ratio:
            new_width = source.height() * self.aspect_ratio
            source.setX(source.center().x() - new_width / 2)
            source.setWidth(new_width)
        else:
            new_height = source.width() / self.aspect_ratio
            source.setY(source.center().y() - new_height / 2)
            source.setHeight(new_height)

        # Если кадр больше исходной фотографии, уменьшаем его целиком.
        scale = min(
            1.0,
            image.width() / source.width(),
            image.height() / source.height()
        )

        if scale < 1.0:
            new_width = source.width() * scale
            new_height = source.height() * scale
            source.setSize(QSize(
                round(new_width),
                round(new_height)
            ))

        # Перемещаем кадр внутрь фотографии, не меняя его пропорции.
        source.setX(max(0, min(
            source.x(),
            image.width() - source.width()
        )))
        source.setY(max(0, min(
            source.y(),
            image.height() - source.height()
        )))


        target = QRectF(self.rect())

        if target.width() / target.height() > self.aspect_ratio:
            target_width = target.height() * self.aspect_ratio
            target.setX(
                target.x() + (target.width() - target_width) / 2
            )
            target.setWidth(target_width)
        else:
            target_height = target.width() / self.aspect_ratio
            target.setY(
                target.y() + (target.height() - target_height) / 2
            )
            target.setHeight(target_height)

        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(target, image, source)

        # -------------------------------------------------
        # ОТОБРАЖЕНИЕ УГОЛКА НА ОБРАЗЦЕ ФОТОГРАФИИ
        # -------------------------------------------------

        if (
            self.corner_enabled
            and self.corner_type in (4, 5)
            and self.corner_width > 0
            and self.corner_height > 0
            and self.format_height > 0
        ):
            # Переводим размеры уголка из единиц формата в пиксели.
            format_width = self.format_height * self.aspect_ratio

            corner_w = (
                target.width()
                * self.corner_width
                / format_width
            )

            corner_h = (
                target.height()
                * self.corner_height
                / self.format_height
            )


            # Выбираем левый или правый НИЖНИЙ угол фотографии.
            if self.corner_type == 4:
                corner_x = target.left()
            else:
                corner_x = target.right()

            corner_y = target.bottom()

            # Белая заливка срезанного участка.
            painter.save()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#FFFFFF"))

            corner_path = QPainterPath()

            if self.corner_shape == "Закруглённый срез":

                # Границы окружности с центром в нижнем углу фотографии.
                arc_rect = QRectF(
                    corner_x - corner_w,
                    corner_y - corner_h,
                    corner_w * 2,
                    corner_h * 2
                )

                if self.corner_type == 4:
                    # Левый нижний угол.
                    # Центр окружности — левый нижний угол фотографии.
                    corner_path.moveTo(corner_x, corner_y)
                    corner_path.lineTo(
                        corner_x + corner_w,
                        corner_y
                    )
                    corner_path.arcTo(
                        arc_rect,
                        0,
                        90
                    )

                else:
                    # Правый нижний угол.
                    # Центр окружности — правый нижний угол фотографии.
                    corner_path.moveTo(corner_x, corner_y)
                    corner_path.lineTo(
                        corner_x,
                        corner_y - corner_h
                    )
                    corner_path.arcTo(
                        arc_rect,
                        90,
                        90
                    )

            else:
                # Прямой срез — равнобедренный прямоугольный треугольник.
                if self.corner_type == 4:
                    # Левый нижний угол.
                    corner_path.moveTo(corner_x, corner_y)
                    corner_path.lineTo(
                        corner_x + corner_w,
                        corner_y
                    )
                    corner_path.lineTo(
                        corner_x,
                        corner_y - corner_h
                    )

                else:
                    # Правый нижний угол.
                    corner_path.moveTo(corner_x, corner_y)
                    corner_path.lineTo(
                        corner_x - corner_w,
                        corner_y
                    )
                    corner_path.lineTo(
                        corner_x,
                        corner_y - corner_h
                    )

            corner_path.closeSubpath()
            painter.drawPath(corner_path)
            painter.restore()



class FormatSettingsDialog(QDialog):
    def __init__(self, formats, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Форматы")
        self.resize(1100, 700)
        self.formats = copy.deepcopy(formats)
        self.current_index = -1

        main_layout = QVBoxLayout(self)
        columns = QHBoxLayout()
        main_layout.addLayout(columns)

        left_panel = QVBoxLayout()
        columns.addLayout(left_panel, 2)
        left_panel.addWidget(QLabel("Каталог форматов:"))
        self.country_combo = QComboBox()
        self.country_combo.addItems([
            "Базовые форматы",
            "Мои форматы",
            "Все форматы"
        ])
        self.country_combo.setCurrentText("Все форматы")
        left_panel.addWidget(self.country_combo)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Поиск формата...")
        left_panel.addWidget(self.search_edit)

        self.format_list = QListWidget()
        left_panel.addWidget(self.format_list)

        catalog_buttons = QHBoxLayout()
        add_button = QPushButton("Добавить")
        duplicate_button = QPushButton("Дублировать")
        delete_button = QPushButton("✖")
        catalog_buttons.addWidget(add_button)
        catalog_buttons.addWidget(duplicate_button)
        catalog_buttons.addWidget(delete_button)
        left_panel.addLayout(catalog_buttons)

        center_panel = QVBoxLayout()
        columns.addLayout(center_panel, 3)
        center_panel.addWidget(QLabel("Настройки формата:"))
        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.background_combo = QComboBox()
        self.background_combo.addItems([
            "Однотонный фон светлее лица",
            "Светлый фон",
            "Белый фон",
            "Серый фон",
            "Другой фон"
        ])
        self.width_spin = QDoubleSpinBox()
        self.width_spin.setRange(0, 1000)
        self.width_spin.setSuffix(" мм")
        self.width_spin.setDecimals(1)
        self.height_spin = QDoubleSpinBox()
        self.height_spin.setRange(0, 1000)
        self.height_spin.setSuffix(" мм")
        self.height_spin.setDecimals(1)
        form.addRow("Название:", self.name_edit)
        form.addRow("Фон:", self.background_combo)
        form.addRow("Ширина:", self.width_spin)
        form.addRow("Высота:", self.height_spin)
        center_panel.addLayout(form)

        self.tabs = QTabWidget()
        center_panel.addWidget(self.tabs)

        basic_tab = QWidget()
        basic_layout = QFormLayout(basic_tab)
        self.markup_combo = QComboBox()
        self.markup_combo.addItems([
            "Разметка по двум точкам",
            "Разметка по трём точкам (ГОСТ)"
        ])
        self.top_margin = QDoubleSpinBox()
        self.bottom_margin = QDoubleSpinBox()
        self.face_size = QDoubleSpinBox()
        self.head_size = QDoubleSpinBox()
        for spin in (
            self.top_margin,
            self.bottom_margin,
            self.face_size,
            self.head_size
        ):
            spin.setRange(0, 1000)
            spin.setDecimals(1)
        basic_layout.addRow("Тип разметки:", self.markup_combo)
        basic_layout.addRow("Верхнее поле:", self.top_margin)
        basic_layout.addRow("Нижнее поле:", self.bottom_margin)
        basic_layout.addRow("Лицевая часть:", self.face_size)
        basic_layout.addRow("Размер головы:", self.head_size)
        self.tabs.addTab(basic_tab, "Основное")

        # Вкладка «Уголок».
        # Здесь хранятся размеры и тип уголка из исходной базы форматов.
        corner_tab = QWidget()
        corner_layout = QFormLayout(corner_tab)

        # Главный переключатель: использовать уголок для этого формата или нет.
        self.corner_enabled_check = QCheckBox("Уголок вкл./выкл.")
        corner_layout.addRow(self.corner_enabled_check)

        # Ширина уголка в единицах выбранного формата.
        self.corner_width_spin = QDoubleSpinBox()
        self.corner_width_spin.setRange(0, 1000)
        self.corner_width_spin.setDecimals(1)

        # Высота уголка в единицах выбранного формата.
        self.corner_height_spin = QDoubleSpinBox()
        self.corner_height_spin.setRange(0, 1000)
        self.corner_height_spin.setDecimals(1)

        # Тип уголка: левый или правый.
        # Внутри программы левый хранится как 4, правый как 5.
        self.corner_type_combo = QComboBox()
        self.corner_type_combo.addItem("Левый", 4)
        self.corner_type_combo.addItem("Правый", 5)

        corner_layout.addRow("Ширина уголка:", self.corner_width_spin)
        corner_layout.addRow("Высота уголка:", self.corner_height_spin)
        corner_layout.addRow("Тип уголка:", self.corner_type_combo)

        # Форма среза уголка: прямой или закруглённый.
        self.corner_shape_combo = QComboBox()
        self.corner_shape_combo.addItems([
            "Закруглённый срез",
            "Прямой срез"
        ])

        corner_layout.addRow(
            "Форма среза:",
            self.corner_shape_combo
        )

        # При выключенном уголке поля остаются видимыми, но становятся недоступными.
        self.corner_enabled_check.toggled.connect(
            self.corner_width_spin.setEnabled
        )
        self.corner_enabled_check.toggled.connect(
            self.corner_height_spin.setEnabled
        )
        self.corner_enabled_check.toggled.connect(
            self.corner_type_combo.setEnabled
        )

        self.corner_enabled_check.toggled.connect(
            self.corner_shape_combo.setEnabled
        )
        
        # Обновляем образец при изменении настроек уголка.
        self.corner_enabled_check.toggled.connect(
            self.update_sample_preview
        )
        self.corner_width_spin.valueChanged.connect(
            self.update_sample_preview
        )
        self.corner_height_spin.valueChanged.connect(
            self.update_sample_preview
        )
        self.corner_type_combo.currentIndexChanged.connect(
            self.update_sample_preview
        )
        self.corner_shape_combo.currentTextChanged.connect(
            self.update_sample_preview
        )

        self.tabs.addTab(corner_tab, "Уголок")

        extra_tab = QWidget()
        extra_layout = QVBoxLayout(extra_tab)
        extra_layout.addWidget(
            QLabel("Дополнительные параметры формата.")
        )
        self.tabs.addTab(extra_tab, "Дополнительно")


        right_panel = QVBoxLayout()
        columns.addLayout(right_panel, 2)

        right_panel.addWidget(QLabel("Образец фотографии:"))


        self.sample_photo = FormatPreview()

        preview_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "format_preview.png"
        )

        self.sample_photo_pixmap = QPixmap(preview_path)

        if not self.sample_photo_pixmap.isNull():
            self.sample_photo.set_photo(self.sample_photo_pixmap)


            self.sample_photo.set_landmarks(
                QPointF(300, 147),
                QPointF(300, 340),
                QPointF(274, 239),
                QPointF(326, 239)
            )


        self.sample_photo.set_format(
            self.width_spin.value(),
            self.height_spin.value(),
            self.top_margin.value(),
            self.head_size.value(),
            self.face_size.value(),
            self.markup_combo.currentText()
        )

        right_panel.addWidget(self.sample_photo, 1)

        self.black_white = QCheckBox("Черно-белое фото")
        self.black_white.toggled.connect(
            self.sample_photo.set_black_white
        )
        right_panel.addWidget(self.black_white)


        buttons = QDialogButtonBox()

        buttons.addButton(
            "Сохранить",
            QDialogButtonBox.ButtonRole.AcceptRole
        )
        buttons.addButton(
            "Отмена",
            QDialogButtonBox.ButtonRole.RejectRole
        )

        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        main_layout.addWidget(buttons)

        self.format_list.currentRowChanged.connect(self.load_selected_format)
        self.country_combo.currentTextChanged.connect(self.refresh_list)
        self.search_edit.textChanged.connect(self.refresh_list)
        self.markup_combo.currentTextChanged.connect(self.update_markup_fields)
        self.top_margin.valueChanged.connect(self.recalculate_head_size)
        self.bottom_margin.valueChanged.connect(self.recalculate_head_size)
        self.head_size.valueChanged.connect(self.recalculate_bottom_margin)
        self.height_spin.valueChanged.connect(self.recalculate_head_size)

        self.top_margin.valueChanged.connect(self.update_sample_preview)
        self.bottom_margin.valueChanged.connect(self.update_sample_preview)
        self.head_size.valueChanged.connect(self.update_sample_preview)
        self.face_size.valueChanged.connect(self.update_sample_preview)
        self.width_spin.valueChanged.connect(self.update_sample_preview)
        self.height_spin.valueChanged.connect(self.update_sample_preview)
        add_button.clicked.connect(self.add_format)
        duplicate_button.clicked.connect(self.duplicate_format)
        delete_button.clicked.connect(self.delete_format)
        self.refresh_list()


    def update_sample_preview(self, *_):
        width = self.width_spin.value()
        height = self.height_spin.value()

        if width <= 0 or height <= 0:
            return

        self.sample_photo.set_format(
            width,
            height,
            self.top_margin.value(),
            self.head_size.value(),
            self.face_size.value(),
            self.markup_combo.currentText()
        )

        # Передаём настройки уголка в образец фотографии.
        self.sample_photo.set_corner(
            self.corner_enabled_check.isChecked(),
            self.corner_width_spin.value(),
            self.corner_height_spin.value(),
            self.corner_type_combo.currentData(),
            self.corner_shape_combo.currentText()
        )


    def _set_combo_value(self, combo, value, default):
        # Получаем все варианты, доступные именно в этом списке.
        allowed_values = [
            combo.itemText(i)
            for i in range(combo.count())
        ]

        # Если сохранённое значение существует в списке — восстанавливаем его.
        if value not in allowed_values:
            value = default

        # Проверяем, что значение по умолчанию тоже существует.
        if default not in allowed_values:
            if allowed_values:
                value = allowed_values[0]
            else:
                return

        combo.setCurrentText(value)

    def update_markup_fields(self, _text=None):
        markup_type = self.markup_combo.currentText()

        if markup_type == "Разметка по двум точкам":
            self.top_margin.setEnabled(True)
            self.bottom_margin.setEnabled(True)
            self.face_size.setEnabled(False)
            self.head_size.setEnabled(True)

        elif markup_type == "Разметка по трём точкам (ГОСТ)":
            self.top_margin.setEnabled(True)
            self.bottom_margin.setEnabled(False)
            self.face_size.setEnabled(True)
            self.head_size.setEnabled(False)

        else:
            self.top_margin.setEnabled(True)
            self.bottom_margin.setEnabled(True)
            self.face_size.setEnabled(True)
            self.head_size.setEnabled(True)
            
    def recalculate_head_size(self, _value=None):
        if getattr(self, "_loading_format", False):
            return

        if self.current_index < 0:
            return

        if self.markup_combo.currentText() != "Разметка по двум точкам":
            return

        height = self.height_spin.value()
        height = self.height_spin.value()
        top = self.top_margin.value()
        bottom = self.bottom_margin.value()

        new_head = max(0, height - top - bottom)

        self.head_size.blockSignals(True)
        self.head_size.setValue(new_head)
        self.head_size.blockSignals(False)

    def recalculate_bottom_margin(self, _value=None):
        if getattr(self, "_loading_format", False):
            return

        if self.current_index < 0:
            return

        if self.markup_combo.currentText() != "Разметка по двум точкам":
            return

        height = self.height_spin.value()
        top = self.top_margin.value()
        head = self.head_size.value()

        new_bottom = max(0, height - top - head)

        self.bottom_margin.blockSignals(True)
        self.bottom_margin.setValue(new_bottom)
        self.bottom_margin.blockSignals(False)

    def select_format_by_index(self, format_index):
        for row in range(self.format_list.count()):
            list_item = self.format_list.item(row)

            if list_item.data(Qt.ItemDataRole.UserRole) == format_index:
                self.format_list.setCurrentRow(row)
                return

    def refresh_list(self, *_):
        self.save_current_format()
        self.format_list.blockSignals(True)
        self.format_list.clear()
        self.current_index = -1

        catalog_mode = self.country_combo.currentText()

        base_items = [
            (index, item)
            for index, item in enumerate(self.formats)
            if item.get("_is_base")
        ]

        custom_items = [
            (index, item)
            for index, item in enumerate(self.formats)
            if not item.get("_is_base")
        ]

        search_text = self.search_edit.text().strip().casefold()

        base_items = [
            (index, item)
            for index, item in base_items
            if search_text in str(item.get("name", "")).casefold()
        ]

        custom_items = [
            (index, item)
            for index, item in custom_items
            if search_text in str(item.get("name", "")).casefold()
        ]

        base_items.sort(
            key=lambda pair: pair[1].get("name", "").casefold()
        )
        custom_items.sort(
            key=lambda pair: pair[1].get("name", "").casefold()
        )

        groups = []

        if catalog_mode in ("Базовые форматы", "Все форматы"):
            groups.append(("БАЗОВЫЕ ФОРМАТЫ", base_items))

        if catalog_mode in ("Мои форматы", "Все форматы"):
            groups.append(("МОИ ФОРМАТЫ", custom_items))

        for title, items in groups:
            if not items:
                continue

            header = QListWidgetItem(title)
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            self.format_list.addItem(header)

            for index, item in items:
                list_item = QListWidgetItem(
                    item.get("name", "Без названия")
                )
                list_item.setData(Qt.ItemDataRole.UserRole, index)

                source_base_name = item.get("source_base_name")
                if source_base_name:
                    list_item.setToolTip(
                        f"Создана на основе базового формата: {source_base_name}"
                    )

                if not item.get("_is_base"):
                    font = list_item.font()
                    font.setItalic(True)
                    list_item.setFont(font)

                self.format_list.addItem(list_item)

        if self.format_list.count() > 0:
            for row in range(self.format_list.count()):
                if self.format_list.item(row).data(
                    Qt.ItemDataRole.UserRole
                ) is not None:
                    self.format_list.setCurrentRow(row)
                    break

        self.format_list.blockSignals(False)

        if self.format_list.currentRow() >= 0:
            self.load_selected_format(self.format_list.currentRow())

    def load_selected_format(self, row):
        if row < 0:
            return

        list_item = self.format_list.item(row)
        if list_item is None:
            return

        index = list_item.data(Qt.ItemDataRole.UserRole)
        if index is None:
            return

        index = int(index)
        if index < 0 or index >= len(self.formats):
            return
        if (
            self.current_index >= 0
            and self.current_index < len(self.formats)
            and self.current_index != index
        ):
            self.save_current_format()

        self.current_index = index
        self._loading_format = True
        item = self.formats[index]

        units = item.get("units", "mm")
        unit_suffixes = {
            "mm": " мм",
            "in": " ″",
            "px": " px"
        }
        unit_suffix = unit_suffixes.get(units, " ед.")

        for spin in (
            self.width_spin,
            self.height_spin,
            self.top_margin,
            self.corner_width_spin,
            self.corner_height_spin,            
            self.bottom_margin,
            self.face_size,
            self.head_size
        ):
            spin.setSuffix(unit_suffix)

        self.name_edit.setText(item.get("name", ""))

        # Загружаем параметры уголка из исходных XML-данных формата.
        xml_data = item.get("xml_data", {})
        if not isinstance(xml_data, dict):
            xml_data = {}

        try:
            self.corner_width_spin.setValue(
                float(xml_data.get("CornerW", 0))
            )
        except (TypeError, ValueError):
            self.corner_width_spin.setValue(0)

        try:
            self.corner_height_spin.setValue(
                float(xml_data.get("CornerH", 0))
            )
        except (TypeError, ValueError):
            self.corner_height_spin.setValue(0)

        try:
            corner_type = int(xml_data.get("CornerType", 0))

            # Выбираем левый или правый уголок по значению из базы.
            index = self.corner_type_combo.findData(corner_type)
            self.corner_type_combo.setCurrentIndex(index)

        except (TypeError, ValueError):
            self.corner_type_combo.setCurrentIndex(-1)

        # Загружаем форму среза уголка.
        self._set_combo_value(
            self.corner_shape_combo,
            item.get("corner_shape"),
            "Закруглённый срез"
        )

        # Загружаем состояние переключателя уголка.
        # Для старых форматов включаем его только при известных типах 4 и 5.
        if "corner_enabled" in item:
            corner_enabled = bool(item["corner_enabled"])
        else:
            corner_enabled = self.corner_type_combo.currentData() in (4, 5)

        self.corner_enabled_check.setChecked(corner_enabled)

        # Обновляем доступность полей после загрузки формата.
        self.corner_width_spin.setEnabled(corner_enabled)
        self.corner_height_spin.setEnabled(corner_enabled)
        self.corner_type_combo.setEnabled(corner_enabled)

        width_val = item.get("width", 0)
        if width_val is None: width_val = 0
        try:
            self.width_spin.setValue(float(width_val))
        except (TypeError, ValueError):
            self.width_spin.setValue(0)

        height_val = item.get("height", 0)
        if height_val is None: height_val = 0
        try:
            self.height_spin.setValue(float(height_val))
        except (TypeError, ValueError):
            self.height_spin.setValue(0)
        self._set_combo_value(
            self.background_combo,
            item.get("background"),
            "Однотонный фон светлее лица"
        )
        self._set_combo_value(
            self.markup_combo,
            item.get("markup_type"),
            "Разметка по двум точкам"
        )

        self.update_markup_fields()

        val_top = item.get("top_margin")
        if val_top is None: val_top = item.get("border_top", 0)
        try: self.top_margin.setValue(float(val_top))
        except: self.top_margin.setValue(0)

        val_bot = item.get("bottom_margin")
        if val_bot is None: val_bot = item.get("border_bottom", 0)
        try: self.bottom_margin.setValue(float(val_bot))
        except: self.bottom_margin.setValue(0)

        val_face = item.get("face_size")
        if val_face is None: val_face = item.get("front_size", 0)
        try: self.face_size.setValue(float(val_face))
        except: self.face_size.setValue(0)

        val_head = item.get("head_size")

        if val_head is None:
            val_head = (
                self.height_spin.value()
                - self.top_margin.value()
                - self.bottom_margin.value()
            )

        try:
            self.head_size.setValue(float(val_head))
        except (TypeError, ValueError):
            self.head_size.setValue(0)
        self.update_sample_preview()
        self._loading_format = False
        self._loaded_format_values = self.get_editor_values()

    def get_editor_values(self):
        return {
            "name": self.name_edit.text().strip(),
            "width": self.width_spin.value(),
            "height": self.height_spin.value(),

            # Параметры уголка.
            "corner_width": self.corner_width_spin.value(),
            "corner_height": self.corner_height_spin.value(),
            "corner_type": self.corner_type_combo.currentData(),
            "corner_shape": self.corner_shape_combo.currentText(),

            "corner_enabled": self.corner_enabled_check.isChecked(),

            "background": self.background_combo.currentText(),
            "markup_type": self.markup_combo.currentText(),
            "top_margin": self.top_margin.value(),
            "bottom_margin": self.bottom_margin.value(),
            "face_size": self.face_size.value(),
            "head_size": self.head_size.value(),
        }

    def save_current_format(self):
        index = self.current_index

        if index < 0 or index >= len(self.formats):
            return

        item = self.formats[index]
        current_values = self.get_editor_values()

        if item.get("_is_base"):
            original_values = getattr(
                self,
                "_loaded_format_values",
                None
            )

            if current_values == original_values:
                return

        item.update(current_values)

        # Обновляем исходные XML-параметры уголка.
        # Остальные XML-данные формата сохраняем без изменений.
        xml_data = item.get("xml_data")

        if not isinstance(xml_data, dict):
            xml_data = {}

        xml_data["CornerW"] = str(current_values["corner_width"])
        xml_data["CornerH"] = str(current_values["corner_height"])
        xml_data["CornerType"] = str(current_values["corner_type"])

        item["xml_data"] = xml_data

        self._loaded_format_values = current_values.copy()

    def add_format(self):
        self.save_current_format()

        new_item = {
            "name": "Новый формат",
            "width": 35,    
            "height": 45,
            "background": "Белый фон",
            "markup_type": "Разметка по двум точкам",
            "top_margin": 5,
            "bottom_margin": 10,
            "head_size": 30,
            "note": "",
        }

        self.formats.append(new_item)
        new_index = len(self.formats) - 1

        self.country_combo.setCurrentText("Мои форматы")
        self.refresh_list()
        self.select_format_by_index(new_index)

        self.name_edit.selectAll()
        self.name_edit.setFocus()

    def duplicate_format(self):
        self.save_current_format()

        if self.current_index < 0:
            return

        new_item = copy.deepcopy(self.formats[self.current_index])

        new_item.pop("_is_base", None)
        new_item.pop("source_id", None)
        new_item.pop("_original_base", None)

        new_item["name"] = new_item.get("name", "Без названия") + " (копия)"

        self.formats.append(new_item)
        new_index = len(self.formats) - 1

        self.country_combo.setCurrentText("Мои форматы")
        self.refresh_list()
        self.select_format_by_index(new_index)

    def delete_format(self):
        index = self.current_index
        if index < 0:
            return
        self.save_current_format()
        answer = QMessageBox.question(
            self,
            "Удалить формат?",
            "Удалить выбранный формат?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.formats.pop(index)
        self.current_index = -1
        self.refresh_list()

    def get_formats(self):
        self.save_current_format()

        converted_copies = []

        base_data = {}

        try:
            with open(self.parent().base_formats_file, "r", encoding="utf-8") as file:
                data = json.load(file)

            for item in data.get("formats", []):
                source_id = str(item.get("source_id", ""))
                if source_id:
                    base_data[source_id] = item

        except (OSError, json.JSONDecodeError):
            return self.formats

        for index, item in enumerate(self.formats):
            if not item.get("_is_base"):
                continue

            source_id = str(item.get("source_id", ""))

            if not source_id or source_id not in base_data:
                continue

            original_item = base_data[source_id]

            current_data = copy.deepcopy(item)
            original_data = copy.deepcopy(original_item)

            for key in ("_is_base", "_original_base"):
                current_data.pop(key, None)
                original_data.pop(key, None)

            current_data.pop("source_id", None)
            original_data.pop("source_id", None)

            current_data.pop("_is_base", None)
            original_data.pop("_is_base", None)

            if current_data == original_data:
                continue

            new_item = copy.deepcopy(item)

            new_item.pop("_is_base", None)
            new_item.pop("source_id", None)
            new_item.pop("_original_base", None)

            new_item["source_base_id"] = source_id
            new_item["source_base_name"] = original_item.get("name", "")

            # Подбираем свободное название для копии формата.
            # Первая копия — «(копия)», следующие — «(копия2)», «(копия3)» и т. д.
            base_name = new_item.get("name", "Без названия")

            # Убираем старое обозначение копии, если оно уже есть.
            import re
            base_name = re.sub(r" \(копия\d*\)$", "", base_name)

            existing_names = {
                fmt.get("name", "").strip().casefold()
                for fmt in self.formats
                if fmt is not item
            }

            copy_number = 1

            while True:
                if copy_number == 1:
                    copy_name = f"{base_name} (копия)"
                else:
                    copy_name = f"{base_name} (копия{copy_number})"

                if copy_name.strip().casefold() not in existing_names:
                    break

                copy_number += 1

            new_item["name"] = copy_name

            restored_item = copy.deepcopy(original_item)
            restored_item["_is_base"] = True
            restored_item["source_id"] = source_id

            self.formats[index] = restored_item
            converted_copies.append(new_item)

        self.formats.extend(converted_copies)

        return self.formats

class ScreenColorPicker(QWidget):
    # Сигнал передаёт выбранный цвет обратно в PhotoStudio.
    colorSelected = Signal(QColor)

    def __init__(self):
        super().__init__()

        # Получаем список всех подключённых мониторов.
        self.screen_captures = []
        screens = QApplication.screens()

        # Определяем общую область всех мониторов.
        virtual_geometry = screens[0].geometry()

        for screen in screens:
            geometry = screen.geometry()
            virtual_geometry = virtual_geometry.united(geometry)

            # Снимаем изображение экрана до появления пипетки.
            pixmap = screen.grabWindow(0)

            if not pixmap.isNull():
                image = pixmap.toImage().convertToFormat(
                    QImage.Format.Format_RGB32
                )

                self.screen_captures.append({
                    "geometry": geometry,
                    "image": image
                })

        # Пипетка располагается поверх всех окон.
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )

        self.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground,
            True
        )

        self.setGeometry(virtual_geometry)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)

        # Текущая позиция курсора.
        self.cursor_global = QPoint(-1, -1)

        # Цвет под курсором.
        self.current_color = None

    def get_color_at(self, global_pos):
        # Ищем монитор, на котором находится курсор.
        for capture in self.screen_captures:
            geometry = capture["geometry"]

            if geometry.contains(global_pos):
                image = capture["image"]

                # Переводим координаты экрана в координаты изображения.
                scale_x = image.width() / geometry.width()
                scale_y = image.height() / geometry.height()

                x = int((global_pos.x() - geometry.x()) * scale_x)
                y = int((global_pos.y() - geometry.y()) * scale_y)

                x = max(0, min(x, image.width() - 1))
                y = max(0, min(y, image.height() - 1))

                return image.pixelColor(x, y)

        return None

    def mouseMoveEvent(self, event):
        # Запоминаем положение курсора на экране.
        self.cursor_global = event.globalPosition().toPoint()

        # Получаем цвет под курсором.
        self.current_color = self.get_color_at(
            self.cursor_global
        )

        self.update()

    def mousePressEvent(self, event):
        # Правая кнопка мыши отменяет выбор.
        if event.button() == Qt.MouseButton.RightButton:
            self.close()
            return

        # Левая кнопка выбирает цвет.
        if event.button() == Qt.MouseButton.LeftButton:
            color = self.get_color_at(
                event.globalPosition().toPoint()
            )

            if color is not None:
                self.colorSelected.emit(color)
                self.close()

    def keyPressEvent(self, event):
        # Esc отменяет работу пипетки.
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return

        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)

        # Слегка затемняем экран.
        painter.fillRect(
            self.rect(),
            QColor(0, 0, 0, 70)
        )

        if self.current_color is None:
            return

        # Находим монитор под курсором.
        capture = None

        for item in self.screen_captures:
            if item["geometry"].contains(self.cursor_global):
                capture = item
                break

        if capture is None:
            return

        geometry = capture["geometry"]
        image = capture["image"]

        # Координаты курсора на изображении монитора.
        scale_x = image.width() / geometry.width()
        scale_y = image.height() / geometry.height()

        x = int((self.cursor_global.x() - geometry.x()) * scale_x)
        y = int((self.cursor_global.y() - geometry.y()) * scale_y)

        # Вырезаем небольшую область вокруг курсора.
        radius = 12

        left = max(0, x - radius)
        top = max(0, y - radius)

        right = min(image.width(), x + radius + 1)
        bottom = min(image.height(), y + radius + 1)

        crop = image.copy(
            left,
            top,
            right - left,
            bottom - top
        )

        magnifier = QPixmap.fromImage(crop)

        # Размещаем увеличительное окно рядом с курсором.
        local_pos = self.cursor_global - self.geometry().topLeft()

        magnifier_x = local_pos.x() + 25
        magnifier_y = local_pos.y() + 25

        magnifier_size = 180

        if magnifier_x + magnifier_size > self.width():
            magnifier_x = local_pos.x() - magnifier_size - 25

        if magnifier_y + magnifier_size > self.height():
            magnifier_y = local_pos.y() - magnifier_size - 25

        magnifier_x = max(5, magnifier_x)
        magnifier_y = max(5, magnifier_y)

        # Рисуем увеличенную область.
        target = QRectF(
            magnifier_x,
            magnifier_y,
            magnifier_size,
            magnifier_size
        )

        painter.drawPixmap(
            target,
            magnifier,
            QRectF(magnifier.rect())
        )

        # Рамка увеличительного окна.
        painter.setPen(QPen(Qt.GlobalColor.white, 3))
        painter.drawRect(target)

        # Показываем цвет и его код.
        color_text = (
            f"{self.current_color.name()}  "
            f"RGB: {self.current_color.red()}, "
            f"{self.current_color.green()}, "
            f"{self.current_color.blue()}"
        )

        painter.setPen(Qt.GlobalColor.white)

        painter.drawText(
            QRectF(
                magnifier_x,
                magnifier_y + magnifier_size + 8,
                330,
                30
            ),
            Qt.AlignmentFlag.AlignLeft,
            color_text
        )

        painter.drawText(
            QRectF(
                magnifier_x,
                magnifier_y + magnifier_size + 32,
                330,
                30
            ),
            Qt.AlignmentFlag.AlignLeft,
            "ЛКМ — выбрать цвет, Esc — отмена"
        )

    def start_picker(self):
        # Показываем пипетку и передаём ей фокус.
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()


class ExportOptionsDialog(QDialog):
    """PPI and explicit re-selection of the locked physical format."""

    def __init__(self, format_info, previous_size=None, parent=None,
                 selection_changed=False, for_print=False):
        super().__init__(parent)
        self.setWindowTitle("Параметры фотографии для листа" if for_print else "Параметры экспорта")
        self.format_info = format_info
        self.previous_size = previous_size
        self._size = None
        try:
            # При первом открытии формат выбирается с исходным PPI 300.
            # Дальнейшее изменение одного PPI сохраняет этот растр.
            self.baseline_size = previous_size or calculate_export_size(
                format_info.get("width"), format_info.get("height"),
                format_info.get("units", "mm"), 300,
            )
        except (ValueError, TypeError, OverflowError):
            # Если 300 PPI не даёт допустимого растра, сначала нужен
            # явный расчёт формата при другом разрешении.
            self.baseline_size = None

        layout = QFormLayout(self)
        description = QLabel(
            f"{format_info.get('name', 'Выбранный формат')}: "
            f"{format_info.get('width')} × {format_info.get('height')} "
            f"{format_info.get('units', 'mm')}"
        )
        description.setTextFormat(Qt.TextFormat.PlainText)
        description.setWordWrap(True)
        layout.addRow("Формат для листа:" if for_print else "Зафиксированный формат:", description)
        if selection_changed:
            notice = QLabel(
                "Формат в списке изменён после фиксации. "
                "Экспортируется формат зафиксированной композиции."
            )
            notice.setWordWrap(True)
            layout.addRow(notice)

        self.ppi_spin = QSpinBox(self)
        self.ppi_spin.setRange(MIN_DPI, MAX_DPI)
        self.ppi_spin.setValue(previous_size.dpi if previous_size else 300)
        layout.addRow("Разрешение, PPI:", self.ppi_spin)

        self.recalculate_check = QCheckBox(
            "Пересчитать пиксели по формату листа" if for_print
            else "Пересчитать пиксели по зафиксированному формату", self
        )
        self.recalculate_check.setChecked(self.baseline_size is None)
        self.recalculate_check.setEnabled(self.baseline_size is not None)
        self.recalculate_check.setToolTip(
            "Без повторного выбора формата изменение PPI не меняет размер в пикселях."
        )
        layout.addRow(self.recalculate_check)

        self.preview_label = QLabel(self)
        self.preview_label.setWordWrap(True)
        layout.addRow("Результат:", self.preview_label)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Далее")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.ppi_spin.valueChanged.connect(self._update_preview)
        self.recalculate_check.toggled.connect(self._update_preview)
        self._update_preview()

    def _update_preview(self, *_):
        try:
            dpi = self.ppi_spin.value()
            if self.baseline_size is not None and not self.recalculate_check.isChecked():
                size = calculate_export_size(
                    self.baseline_size.width_px, self.baseline_size.height_px, "px", dpi
                )
            else:
                size = calculate_export_size(
                    self.format_info.get("width"), self.format_info.get("height"),
                    self.format_info.get("units", "mm"), dpi,
                )
            width_mm, height_mm = estimate_print_size_mm(size.width_px, size.height_px, dpi)
        except (ValueError, TypeError, OverflowError) as error:
            self._size = None
            self.preview_label.setText(f"Невозможно рассчитать размер: {error}")
        else:
            self._size = size
            self.preview_label.setText(
                f"{size.width_px} × {size.height_px} px\n"
                f"При {dpi} PPI ≈ {width_mm:.6f} × {height_mm:.6f} мм"
            )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(self._size is not None)

    def selected_size(self):
        return self._size


def _export_target_path(path, selected_filter):
    """Choose the encoder by explicit extension, or append the selected one."""
    extension = os.path.splitext(path)[1].lower()
    if extension == ".png":
        return path, "png"
    if extension in (".jpg", ".jpeg"):
        return path, "jpeg"
    if extension:
        raise ValueError("Выберите файл с расширением .png, .jpg или .jpeg.")
    if selected_filter == EXPORT_JPEG_FILTER:
        return path + ".jpg", "jpeg"
    return path + ".png", "png"


def _same_export_path(first, second):
    """Protect the source even if the chosen path is a link or alias."""
    if not first or not second:
        return False
    try:
        if os.path.samefile(first, second):
            return True
    except OSError:
        pass
    return os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))


def _write_export_image(path, image, image_format):
    """Write the prepared image atomically; leave an existing file intact on failure."""
    target = QSaveFile(path)
    target.setDirectWriteFallback(False)
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(target.errorString())
    try:
        writer = QImageWriter(target, b"JPEG" if image_format == "jpeg" else b"PNG")
        if image_format == "jpeg":
            writer.setQuality(95)
        if not writer.write(image):
            raise OSError(writer.errorString())
        if not target.commit():
            raise OSError(target.errorString())
    except Exception:
        if target.isOpen():
            # cancelWriting only marks an error; commit closes the device and
            # discards its temporary file even if something retains QSaveFile.
            target.cancelWriting()
            target.commit()
        raise


class _ProcessingScrollArea(QScrollArea):
    """Внешняя область прокрутки панели обработки, учитывающая вкладки разделов."""

    def __init__(self, section=None, parent=None):
        super().__init__(parent)
        self._section = section

    def ensureWidgetVisible(self, childWidget, xmargin=50, ymargin=50):
        if self._section is not None and childWidget is not None:
            tabs = self._section.tabs
            for index in range(tabs.count()):
                page = tabs.widget(index)
                if page is childWidget or page.isAncestorOf(childWidget):
                    if tabs.currentIndex() != index:
                        tabs.setCurrentIndex(index)
                    if isinstance(page, QScrollArea):
                        page.ensureWidgetVisible(childWidget, xmargin, ymargin)
                    break
        super().ensureWidgetVisible(childWidget, xmargin, ymargin)


class _BackgroundMaskStep:
    """Обратимый шаг единой истории для мазка кисти фона.

    Хранит только изменённые тайлы *исходной* (нерастушёванной) редактируемой
    маски ``background_mask_edit``. При отмене/повторе обновляет сырую маску и
    локально пересчитывает производную растушёванную маску слоя ``working-image``
    с учётом текущей настройки «Граница», не загрязняя исходную маску.
    """

    def __init__(self, window, document_id: str, tiles):
        self._window_ref = weakref.ref(window)
        self.document_id = str(document_id)
        self.tiles = tuple(
            (
                int(x),
                int(y),
                np.ascontiguousarray(before, dtype=np.uint8),
                np.ascontiguousarray(after, dtype=np.uint8),
            )
            for x, y, before, after in tiles
        )

    def _apply(self, host, *, redo: bool) -> None:
        window = self._window_ref()
        if (
            window is not None
            and window.photo_document is not None
            and window.photo_document.document_id == self.document_id
            and window.background_mask_edit is not None
        ):
            update_pixmap = bool(getattr(window, "_local_brush_history_repaint", False))
            window._apply_background_mask_tiles(
                self.tiles, redo=redo, update_pixmap=update_pixmap
            )
            return
        # Резервный путь (если редактор фона уже не привязан к документу).
        for x, y, before, after in self.tiles:
            patch = after if redo else before
            host.write_mask_region(
                "working-image",
                (x, y, patch.shape[1], patch.shape[0]),
                patch,
            )

    def undo(self, host) -> None:
        self._apply(host, redo=False)

    def redo(self, host) -> None:
        self._apply(host, redo=True)

    def bytes_used(self) -> int:
        return sum(int(before.nbytes + after.nbytes) for _, _, before, after in self.tiles)


class _ProjectDocumentView:
    """Немутирующая обёртка PhotoDocument с актуальными метаданными разметки.

    Позволяет сохранять проект и снимок автосохранения без копирования
    растров и без увеличения ревизии рабочего документа обработки.
    """

    def __init__(self, document, *, composition_rect, metadata, deferred_bg_raw_mask=None):
        self._document = document
        self.composition_rect = QRectF(composition_rect)
        self.metadata = metadata
        self._deferred_bg_raw_mask = deferred_bg_raw_mask

    def __getattr__(self, name):
        return getattr(self._document, name)


class PhotoStudio(QMainWindow):
    gegl_warp_error = Signal(str)

    def __init__(self):
        super().__init__()
        self.gegl_warp_error.connect(
            self._show_warp_error, Qt.ConnectionType.QueuedConnection
        )
        self._shown_warp_errors = set()
        set_warp_error_handler(self.gegl_warp_error.emit)
        self.diagnostics = PhotoDiagnostics()
        self.diagnostics.event(
            "app.start", platform=sys.platform, python=sys.version.split()[0],
            qt=qVersion(), opencv=cv2.__version__, numpy=np.__version__,
        )
        # resizeEvent может прийти до открытия первой фотографии.
        self.current_pixmap = QPixmap()
        self.settings = QSettings("PhotoStudio", "PhotoStudio")
        # Этап 7: восстановление несохранённой сессии. Снимок пишется не на
        # каждое действие, а по троттлингу, и удаляется после сохранения.
        self.recovery_dir = Path(
            QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.AppDataLocation)
            or Path.home() / ".photostudio"
        )
        self._recovery_throttle = recovery.AutosaveThrottle(20.0)
        self._recovery_writer = recovery.BackgroundSnapshotWriter(fast_png=True)
        self._recovery_restoring = False
        self._recovery_pending = False
        self._markup_render_cache = None
        self._local_brush_history_repaint = False
        self._last_pixmap_layer_fingerprint = None
        self.setWindowTitle("Фото на документы — PhotoStudio")

        geometry = self.settings.value("window_geometry")
        if geometry:
            self.restoreGeometry(geometry)
        else:
            self.resize(1250, 780)

        # Формат папки может открыть фото ещё до первого выбора формата.
        self.current_markup_type = "Разметка по двум точкам"
        self.photo_document = None
        # Разделение этапов:
        # processing_document — полнокадровый документ обработки (создаётся сразу при открытии фото).
        # composition_document — кадрированный документ зафиксированной композиции (для экспорта/печати).
        self.processing_document = None
        self.composition_document = None
        self._processing_session = None
        self._locked_markup_snapshot = None
        self._composition_initial_revision = None
        self._composition_initial_fingerprint = None
        self._composition_source_state = None
        self._combo_format_when_locked = None
        self._editing_processing_while_locked = False
        self._restored_legacy_composition = False
        self._processing_view_state = None
        self._markup_view_state = None
        self._canvas_view_kind = "processing"
        self._last_exported_processing_state = None
        self._last_project_save_succeeded = False
        self._export_size = None
        self._export_cache = None
        self._print_document = None
        self._print_size = None
        self._print_signature = None
        self._print_image = None
        self._print_format_info = None
        self._format_dock_was_visible = None
        self.composite_renderer = CompositeRenderer()
        # background_mask_edit is M_edit: the source mask modified by brushes.
        # background_mask remains a compatibility alias used by older handlers.
        self.background_mask_edit = None
        self.background_mask = None
        self.background_feathered_mask = None
        self.background_mask_feather = MaskFeather()
        self.background_protected_mask = None
        self._background_composite_cache = None
        self._brush_generation = 0
        self._brush_queue = deque()
        self._brush_active = None
        self._brush_session = None
        self._brush_stroke_id = None
        self._brush_next_stroke_id = 0
        self._brush_undo_stack = []
        self._brush_redo_stack = []
        # Маска редактора станет частью слоя документа после первого мазка;
        # до этого она выводится из пикселей (удаление/замена фона).
        self._background_mask_layer_written = False
        self._brush_history_limit = 256 * 1024 * 1024
        self._brush_deferred_actions = {}
        self._brush_closed = False
        self._brush_preview_timer = QTimer(self)
        self._brush_preview_timer.setSingleShot(True)
        self._brush_preview_timer.setInterval(120)
        self._brush_preview_timer.timeout.connect(self._refresh_brush_side_preview)
        self.brush_thread_pool = QThreadPool(self)
        self.brush_thread_pool.setMaxThreadCount(1)
        self.brush_signals = BrushSignals(self)
        self.brush_signals.patch.connect(self._on_brush_task_patch)
        self.brush_signals.finished.connect(self._on_brush_task_finished)

        # Сохранённый масштаб и положение оригинала в режиме разметки.
        self.markup_state_before_lock = None
        self.markup_saved_zoom = 1.0
        self.markup_saved_pan_x = 0.0
        self.markup_saved_pan_y = 0.0
        
        self.current_folder = None

        # -------------------------------------------------
        # НАСТРОЙКИ БЫСТРОЙ ЗАГРУЗКИ МИНИАТЮР
        # -------------------------------------------------

        # Пул потоков для параллельной загрузки миниатюр.
        self.thread_pool = QThreadPool(self)
        self.thread_pool.setMaxThreadCount(WORKERS)

        # Signals and an owned coalescing timer update individual model items.
        self.thumbnail_signals = ThumbnailSignals(self)
        self.thumbnail_signals.finished.connect(self.on_thumbnail_loaded)
        self.thumbnail_timer = QTimer(self)
        self.thumbnail_timer.setSingleShot(True)
        self.thumbnail_timer.setInterval(50)
        self.thumbnail_timer.timeout.connect(self.load_visible_thumbnails)
        self._thumbnail_generation = 0
        self._thumbnail_cache = OrderedDict()
        self._thumbnail_item_stamps = {}
        self._thumbnail_failures = {}

        # Список фотографий текущей папки.
        self.photo_files = []

        # Связь полного пути к фотографии с элементом сетки.
        self.items_by_path = {}

        # Path -> (folder generation, file stamp) for in-flight requests.
        self.loading_paths = {}

        # Последний обработанный видимый диапазон сетки.
        self.last_visible_range = (-1, -1)


        self.formats = []
        # Последние 8 использованных форматов и избранное
        self.recent_format_ids = self.settings.value(
            "recent_format_ids", [], type=list
        )
        self.favorite_format_ids = self.settings.value(
            "favorite_format_ids", [], type=list
        )

        app_data_dir = os.path.join(
            os.environ.get("APPDATA", os.path.expanduser("~")),
            "PhotoStudio"
        )
        os.makedirs(app_data_dir, exist_ok=True)

        self.formats_file = os.path.join(
            app_data_dir,
            "formats_custom.json"
        )

        old_formats_file = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "formats_custom.json"
        )
        if (
            not os.path.exists(self.formats_file)
            and os.path.isfile(old_formats_file)
        ):
            with open(old_formats_file, "rb") as source_file:
                initial_data = source_file.read()
            with open(self.formats_file, "wb") as target_file:
                target_file.write(initial_data)

        self.base_formats_file = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "formats_ru.json"
        )
        self._deleted_base_ids = []
        self._shortcuts_dialog = None
        self.load_formats()
        self.create_menu()
        self.create_interface()
        self.set_theme(self.settings.value("appearance/theme", "light", type=str), persist=False)

        saved_mode = self.settings.value("current_mode", "Форматы фотографий")
        if saved_mode in ("Форматы фотографий", "Обработка", "Разметка"):
            self.mode_combo.setCurrentText(saved_mode)

        dock_state = self.settings.value("dock_state")
        if dock_state:
            self.restoreState(dock_state)
        # Печатный режим нельзя восстановить без заново открытой композиции.
        self.print_dock.hide()

        last_folder = self.settings.value("last_folder", "")
        if last_folder and os.path.isdir(last_folder):
            index = self.folder_model.index(last_folder)
            if index.isValid():
                self.folder_tree.setCurrentIndex(index)
                self.folder_tree.scrollTo(index)
                self.on_folder_selected(index)
        self.refresh_format_list()
        # Physical brush keys must also work when a brush button/slider has
        # focus, without stealing shortcuts from text fields or the file grid.
        QApplication.instance().installEventFilter(self)

    @staticmethod
    def _native_physical_key(event, windows_scan, xkb_scan, mac_key):
        """Match the keyboard position, independently of the active layout."""
        scan = int(event.nativeScanCode())
        virtual = int(event.nativeVirtualKey())
        if sys.platform == "win32":
            return (scan & 0xff) == windows_scan if scan else False
        if sys.platform == "darwin":
            return virtual == mac_key if virtual else False
        # Qt's XKB keycodes use the evdev scan code plus 8 (X11/Wayland).
        return scan == xkb_scan if scan else False

    def _layer_arrow_step(self, event):
        """Направление и шаг перемещения активного слоя стрелками.

        Аудит §8.2: стрелки не работали нигде, кроме прокрутки списков.
        Возвращает ``(dx, dy)`` или None, если клавиша не стрелка либо
        перемещать нечего (нет документа / защищённый слой / идёт жест).
        """
        if event.modifiers() & (Qt.KeyboardModifier.AltModifier
                                | Qt.KeyboardModifier.MetaModifier):
            return None
        keys = {
            Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1),
        }
        step = keys.get(event.key())
        if step is None:
            return None
        controller = getattr(self, "processing_controller", None)
        if controller is None or controller.document() is None:
            return None
        checker = getattr(self.photo_view, "is_processing_active", None)
        canvas_ready = (
            bool(checker())
            if callable(checker)
            else getattr(self.photo_view, "composition_locked", False) is True
        )
        if not canvas_ready:
            return None
        layer_id = controller.active_layer()
        if layer_id is None:
            return None
        try:
            if is_protected(controller.document().get_layer(layer_id)):
                return None
        except (KeyError, ValueError):
            return None
        size = 1.0
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            size = 10.0
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            size = 0.1
        return step[0] * size, step[1] * size

    def _move_active_layer_by_arrows(self, dx, dy):
        controller = self.processing_controller
        layer_id = controller.active_layer()
        if layer_id is None:
            return
        # Серия нажатий — один пункт истории; пауза закрывает жест.
        if not getattr(self, "_arrow_gesture_open", False):
            controller.begin_gesture("Перемещение слоя", coalesce_key="arrows")
            self._arrow_gesture_open = True
        controller.move_layer_by(dx, dy, layer_id=layer_id)
        if getattr(self, "_arrow_gesture_timer", None) is None:
            self._arrow_gesture_timer = QTimer(self)
            self._arrow_gesture_timer.setSingleShot(True)
            self._arrow_gesture_timer.setInterval(500)
            self._arrow_gesture_timer.timeout.connect(self._finish_arrow_gesture)
        self._arrow_gesture_timer.start()

    def _finish_arrow_gesture(self):
        if not getattr(self, "_arrow_gesture_open", False):
            return
        self._arrow_gesture_open = False
        self.processing_controller.end_gesture()

    @classmethod
    def _brush_key_direction(cls, event):
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                | Qt.KeyboardModifier.AltModifier
                                | Qt.KeyboardModifier.MetaModifier):
            return 0
        key, text = event.key(), event.text().lower()
        if cls._native_physical_key(event, 0x1a, 34, 33):
            return -1
        if cls._native_physical_key(event, 0x1b, 35, 30):
            return 1
        if (key in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BraceLeft, ord("Х"), ord("х"))
                or text in ("[", "{", "х")):
            return -1
        if (key in (Qt.Key.Key_BracketRight, Qt.Key.Key_BraceRight, ord("Ъ"), ord("ъ"))
                or text in ("]", "}", "ъ")):
            return 1
        return 0

    @classmethod
    def _is_service_elements_key(cls, event):
        """Ctrl+H по позиции клавиши: H (0x23/43/4) и физическая Р русской
        раскладки на той же позиции. Аудит §11.3.2."""
        modifiers = event.modifiers()
        # Сравнивать с 0 нельзя: QKeyEvent.modifiers() возвращает флаг-
        # контейнер, а не число (проверено: приведение не даёт 0).
        if not modifiers & Qt.KeyboardModifier.ControlModifier:
            return False
        if modifiers & (Qt.KeyboardModifier.AltModifier
                        | Qt.KeyboardModifier.MetaModifier
                        | Qt.KeyboardModifier.ShiftModifier):
            return False
        if event.key() in (Qt.Key.Key_H, ord("Р"), ord("р")):
            # Ctrl уже проверен выше, поэтому простое «h» не срабатывает.
            return True
        return cls._native_physical_key(event, 0x23, 43, 4)

    @classmethod
    def _is_history_key(cls, event):
        modifiers = event.modifiers()
        if not modifiers & Qt.KeyboardModifier.ControlModifier or modifiers & (
                Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier):
            return False
        return (cls._native_physical_key(event, 0x2c, 52, 6)
                or event.key() in (Qt.Key.Key_Z, ord("Я"), ord("я")))

    @staticmethod
    def _is_text_or_list_target(widget):
        while widget is not None:
            if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit,
                                   QAbstractSpinBox, QAbstractItemView)):
                return True
            widget = widget.parentWidget()
        return False

    def eventFilter(self, watched, event):
        if not hasattr(self, "photo_view") or self._brush_closed:
            return super().eventFilter(watched, event)
        view = self.photo_view
        if watched is self and event.type() == QEvent.Type.WindowDeactivate:
            if view._space_down:
                view.set_space_pan(False)
            # Потеря фокуса окна: незаконченный мазок пластики фиксируется
            # отдельной записью — он не теряется и не сливается со следующим.
            controller = getattr(self, "processing_controller", None)
            if controller is not None:
                controller.finish_warp_gesture_if_open()
            return False
        if (not isinstance(watched, QWidget) or watched.window() is not self
                or QApplication.activeModalWidget() is not None
                or self.view_stack.currentWidget() is not view):
            return super().eventFilter(watched, event)
        event_type = event.type()
        if event_type == QEvent.Type.KeyRelease and event.key() == Qt.Key.Key_Space and view._space_down:
            if not event.isAutoRepeat():
                view.set_space_pan(False)
            event.accept()
            return True
        if event_type not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return super().eventFilter(watched, event)
        focus = QApplication.focusWidget()
        if (self._is_text_or_list_target(watched)
                or (focus is not None and focus.window() is self and self._is_text_or_list_target(focus))):
            return super().eventFilter(watched, event)

        # Клавиши [-] / [Х-Ъ] изменяют размер кисти любого активного инструмента
        # (замена фона, ретушь, пластика, резинка).
        direction = self._brush_key_direction(event)
        # Ctrl+Z/Ctrl+Shift+Z — единая история документа (только вне режима разметки).
        history = (self._is_history_key(event)
                   and self.processing_controller.document() is not None
                   and not getattr(view, "markup_enabled", False))
        arrow = self._layer_arrow_step(event) if not direction else None
        # Ctrl+H — служебные элементы. Обрабатывается и физическая клавиша,
        # поэтому сочетание работает и на русской раскладке (Ctrl+Р).
        service_hotkey = self._is_service_elements_key(event)
        space = (event.key() == Qt.Key.Key_Space and not view.pixmap.isNull()
                 and not event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                               | Qt.KeyboardModifier.AltModifier
                                               | Qt.KeyboardModifier.MetaModifier)
                 and (watched is view or view.hasFocus() or view.underMouse()))
        if not (direction or history or space or arrow or service_hotkey):
            return super().eventFilter(watched, event)
        event.accept()
        if event_type == QEvent.Type.ShortcutOverride:
            return True
        if direction:
            # Определяем какой слайдер размера кисти менять в зависимости от
            # активного инструмента (фон / ретушь / пластика / резинка).
            slider = None
            softness = 0
            if view.background_brush_enabled:
                slider = self.background_brush_size_slider
                softness = view.background_brush_softness
            else:
                controller = self.processing_controller
                section = self.processing_section
                if (controller is not None and section is not None
                        and controller.document() is not None):
                    tool = controller.active_tool()
                    sec = controller.active_section()
                    if tool == "warp_brush" and sec == "warp":
                        slider = section.warp_radius
                        softness = 0.0
                    elif tool == "smooth_brush" and sec == "retouch":
                        slider = section.retouch_radius
                        softness = section.retouch_strength.value() / 100.0
                    elif tool == "eraser_brush" and sec == "eraser":
                        slider = section.eraser_radius
                        softness = section.eraser_softness.value() / 100.0
            if slider is not None:
                old = slider.value()
                value = max(slider.minimum(), min(slider.maximum(), old + direction * 5))
                if not view.pixmap.isNull():
                    width, height = view.pixmap.width(), view.pixmap.height()
                    previous = brush_diameter(width, height, old, softness)
                    # Skip slider values that quantize to the same source pixels,
                    # so each key press visibly changes the actual brush if possible.
                    while (slider.minimum() < value < slider.maximum()
                           and brush_diameter(width, height, value, softness) == previous):
                        value += direction
                slider.setValue(value)
        elif service_hotkey:
            self.toggle_service_elements()
        elif arrow is not None:
            # Стрелки двигают активный слой: ±1 px, Shift — ±10, Ctrl — 0.1.
            self._move_active_layer_by_arrows(*arrow)
        elif history:
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.redo_document_action()
            else:
                self.undo_document_action()
        elif not event.isAutoRepeat():
            view.set_space_pan(True)
        return True

    # -----------------------------------------------------
    # ПРИЁМ ФОТОГРАФИЙ ИЗ ПРОВОДНИКА WINDOWS
    # -----------------------------------------------------

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if not hasattr(self, "files_list"):
            event.ignore()
            return

        position = self.files_list.viewport().mapFrom(
            self,
            event.position().toPoint()
        )

        if (
            self.files_list.viewport().rect().contains(position)
            and event.mimeData().hasUrls()
        ):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        position = self.files_list.viewport().mapFrom(
            self,
            event.position().toPoint()
        )

        if not self.files_list.viewport().rect().contains(position):
            event.ignore()
            return

        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile()
        ]

        if paths:
            self.copy_dropped_photos(paths)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def closeEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        self._brush_closed = True
        self._invalidate_pending_brush_work()
        self._brush_preview_timer.stop()
        self.thumbnail_timer.stop()
        self._thumbnail_generation += 1
        self.thread_pool.clear()
        self.loading_paths.clear()
        self.diagnostics.event("app.close")
        if self.view_stack.currentWidget() is self.print_preview:
            # На новом запуске документа нет: сохраняем расположение обычных панелей.
            self.print_dock.hide()
            if self._format_dock_was_visible is not None:
                self.format_dock.setVisible(self._format_dock_was_visible)
        # Этап 7: перед закрытием пишем свежий снимок, чтобы следующий
        # запуск мог продолжить обработку, даже если результат не сохранён.
        if self._recovery_is_active():
            self._recovery_throttle.reset()
            self._schedule_recovery_snapshot(force=True)
        writer = getattr(self, "_recovery_writer", None)
        if writer is not None:
            writer.shutdown()
        controller = getattr(self, "processing_controller", None)
        if controller is not None and hasattr(controller, "shutdown_preview_worker"):
            controller.shutdown_preview_worker()
        self.settings.setValue("window_geometry", self.saveGeometry())
        self.settings.setValue("dock_state", self.saveState())
        self.settings.setValue("current_mode", self.mode_combo.currentText())
        self.settings.sync()
        event.accept()        

    def auto_detect_face(self):
        # Двойной щелчок не должен повторно включать разметку
        # поверх уже зафиксированной рабочей копии.
        if self.photo_view.composition_locked:
            return

        if self.current_pixmap.isNull():
            QMessageBox.warning(
                self,
                "Нет фотографии",
                "Сначала открой фотографию."
            )
            return
        

        # Поиск выполняем только внутри текущей рамки кадрирования.
        view = self.photo_view

        image_bounds = QRectF(
            0,
            0,
            view.pixmap.width(),
            view.pixmap.height()
        )

        search_rect = view.crop_rect.intersected(image_bounds)
        search_rect_int = search_rect.toAlignedRect()

        if search_rect_int.isEmpty():
            QMessageBox.warning(
                self,
                "Некорректная рамка",
                "Рамка кадрирования не попадает в фотографию."
            )
            return

        # Вырезаем только область внутри рамки.
        search_pixmap = view.pixmap.copy(search_rect_int)

        try:
            result = detect_face_and_eyes(search_pixmap)
        except Exception as error:
            QMessageBox.critical(
                self,
                "Ошибка распознавания",
                f"Не удалось выполнить распознавание лица:\n{error}"
            )
            return


        if result is None:
            QMessageBox.information(
                self,
                "Распознавание",
                "Не удалось найти лицо и оба глаза. "
                "Попробуй фотографию, где лицо хорошо видно."
            )
            return

        face_rect, left_eye, right_eye, head_top, chin = result

        # Переводим координаты из вырезанной области
        # обратно в координаты всей фотографии.
        offset_x = search_rect_int.x()
        offset_y = search_rect_int.y()

        face_rect.translate(offset_x, offset_y)

        left_eye += QPointF(offset_x, offset_y)
        right_eye += QPointF(offset_x, offset_y)

        if head_top is not None:
            head_top += QPointF(offset_x, offset_y)

        if chin is not None:
            chin += QPointF(offset_x, offset_y)

        self.photo_view.face_rect = face_rect
        self.photo_view.left_eye = left_eye
        self.photo_view.right_eye = right_eye
        self.photo_view.head_top = head_top
        self.photo_view.chin = chin

        self.mode_combo.setCurrentText("Разметка")
        self.photo_view.set_markup_enabled(True)
        self.photo_view.update()

    def load_formats(self):
        print("ФАЙЛ ФОРМАТОВ:", self.formats_file)

        self.formats = []
        self._deleted_base_ids = []
        custom_formats = []

        if os.path.exists(self.formats_file):
            try:
                with open(self.formats_file, "r", encoding="utf-8") as file:
                    saved_data = json.load(file)

                if isinstance(saved_data, list):
                    custom_formats = saved_data

                elif isinstance(saved_data, dict):
                    custom_formats = saved_data.get("custom_formats", [])
                    self._deleted_base_ids = saved_data.get(
                        "deleted_base_ids", []
                    )

            except (OSError, json.JSONDecodeError):
                QMessageBox.warning(
                    self,
                    "Предупреждение",
                    "Не удалось прочитать formats_custom.json."
                )

        if not os.path.exists(self.base_formats_file):
            QMessageBox.critical(
                self,
                "Нет базы форматов",
                "Не найден файл formats_ru.json.\n"
                "Положи его рядом с main.py."
            )
            return

        try:
            with open(self.base_formats_file, "r", encoding="utf-8") as file:
                base_data = json.load(file)

            base_formats = base_data.get("formats", [])

            for source_item in base_formats:
                item = dict(source_item)

                source_id = str(item.get("source_id", ""))

                if source_id in self._deleted_base_ids:
                    continue

                item["_is_base"] = True
                item["source_id"] = source_id

                self.formats.append(item)

        except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
            QMessageBox.critical(
                self,
                "Ошибка базы форматов",
                f"Не удалось загрузить formats_ru.json:\n{error}"
            )
            return

        # Проверяем, пришлось ли создавать новые ID форматов.
        favorite_ids_created = False

        for item in custom_formats:
            if not item.get("custom", True):
                continue

            # Если у формата нет постоянного ID — создаём его.
            if not item.get("_favorite_id"):
                item["_favorite_id"] = str(uuid.uuid4())
                favorite_ids_created = True

            self.formats.append(item)

        # Сразу сохраняем новые ID, чтобы при следующем запуске
        # они не создавались заново и избранное не теряло связь.
        if favorite_ids_created:
            self.save_formats()

    def save_formats(self):
        custom_formats = []

        for item in self.formats:
            if not item.get("_is_base"):
                custom_formats.append(item)

        saved_data = {
            "custom_formats": custom_formats,
            "deleted_base_ids": self._deleted_base_ids
        }

        try:
            with open(self.formats_file, "w", encoding="utf-8") as file:
                json.dump(
                    saved_data,
                    file,
                    ensure_ascii=False,
                    indent=4
                )

        except OSError as error:
            QMessageBox.critical(
                self,
                "Ошибка сохранения",
                f"Не удалось сохранить форматы:\n{error}"
            )

    def create_menu(self):
        menu_bar = self.menuBar()
        self._icon_actions = []

        def action(text, icon, callback, *, shortcut=None, tooltip=None):
            item = QAction(text, self)
            item.triggered.connect(callback)
            if shortcut:
                item.setShortcut(QKeySequence(shortcut))
            item.setToolTip(tooltip or text)
            self._icon_actions.append((item, icon))
            return item

        # Меню хранится на окне: иначе Qt удаляет объект QMenu, и тесты/код,
        # обращающиеся к пунктам меню, получают «C++ object already deleted».
        file_menu = menu_bar.addMenu("Файл")
        self.file_menu = file_menu
        self.open_photo_action = action("Открыть фотографию", "open_photo", self.open_photo,
                                        shortcut="Ctrl+O")
        self.open_photo_action.setIconText("Открыть фото")
        self.open_folder_action = action("Открыть папку с фотографиями", "folder", self.open_folder)
        self.open_folder_action.setIconText("Папка")
        file_menu.addAction(self.open_photo_action)
        file_menu.addAction(self.open_folder_action)
        file_menu.addSeparator()
        self.open_project_action = action("Открыть проект…", "folder",
                                          self.open_project,
                                          shortcut="Ctrl+Shift+O")
        self.save_project_action = action("Сохранить проект…", "export",
                                          self.save_project,
                                          shortcut="Ctrl+S")
        file_menu.addAction(self.open_project_action)
        file_menu.addAction(self.save_project_action)
        file_menu.addSeparator()
        self.export_action = action("Экспорт композиции…", "export", self.export_composition,
                                    shortcut="Ctrl+Shift+S")
        file_menu.addAction(self.export_action)
        file_menu.addAction(action("Сохранить печатный лист…", "sheet", self.save_print_sheet))
        file_menu.addAction(action("Печать листа…", "print", self.print_sheet))
        file_menu.addSeparator()
        file_menu.addAction(action("Выход", "exit", self.close))

        mode_menu = menu_bar.addMenu("Режим")
        self.mode_menu = mode_menu
        self.mode_action_group = QActionGroup(self)
        self.mode_action_group.setExclusive(True)
        self.mode_actions = {}
        for mode, label, icon, tooltip in (
                ("formats", "Фотографии", "photos", "Фотографии и выбор формата"),
                ("processing", "Обработка", "processing", "Обработка фотографии и коррекция фона"),
                ("markup", "Разметка", "markup", "Выбор формата, разметка и кадрирование"),
                ("print", "Раскладка на печатном листе", "print", "Раскладка фотографий на листе")):
            item = action(label, icon, lambda checked=False, mode=mode: self._request_mode(mode),
                          tooltip=tooltip)
            item.setCheckable(True)
            self.mode_action_group.addAction(item)
            self.mode_actions[mode] = item
            mode_menu.addAction(item)
        self.mode_actions["print"].setIconText("Печать")
        self.mode_actions["formats"].setChecked(True)

        self.view_menu = menu_bar.addMenu("Вид")
        theme_group = QActionGroup(self)
        theme_group.setExclusive(True)
        self.light_theme_action = action("Светлая тема", "light", lambda: self.set_theme("light"))
        self.dark_theme_action = action("Тёмная тема", "dark", lambda: self.set_theme("dark"))
        for item in (self.light_theme_action, self.dark_theme_action):
            item.setCheckable(True)
            theme_group.addAction(item)
            self.view_menu.addAction(item)
        self.theme_action_group = theme_group
        self.view_menu.addSeparator()
        self.theme_toggle_action = QAction(self)
        self.theme_toggle_action.triggered.connect(lambda: self.toggle_theme())

        help_menu = menu_bar.addMenu("Справка")
        self.help_menu = help_menu
        self.shortcuts_action = action("Горячие клавиши", "help", self.show_shortcuts,
                                       shortcut="F1", tooltip="Горячие клавиши и управление (F1)")
        self.shortcuts_action.setIconText("Справка")
        help_menu.addAction(self.shortcuts_action)

    def set_theme(self, theme, *, persist=True):
        theme = theme if theme in THEMES else "light"
        self._theme = theme
        apply_theme(QApplication.instance(), theme)
        for item, icon_name in self._icon_actions:
            item.setIcon(themed_icon(icon_name, theme))
        self.light_theme_action.setChecked(theme == "light")
        self.dark_theme_action.setChecked(theme == "dark")
        next_theme = "dark" if theme == "light" else "light"
        next_label = "Тёмная тема" if next_theme == "dark" else "Светлая тема"
        self.theme_toggle_action.setText(next_label)
        self.theme_toggle_action.setIconText(next_label)
        self.theme_toggle_action.setToolTip(f"Переключить на: {next_label.lower()}")
        self.theme_toggle_action.setIcon(themed_icon(next_theme, theme))
        if persist:
            self.settings.setValue("appearance/theme", theme)
            self.settings.sync()

    def toggle_theme(self):
        self.set_theme("dark" if self._theme == "light" else "light")

    def show_shortcuts(self):
        if self._shortcuts_dialog is None:
            self._shortcuts_dialog = ShortcutsDialog(self)
        self._shortcuts_dialog.show()
        self._shortcuts_dialog.raise_()
        self._shortcuts_dialog.activateWindow()

    def _request_mode(self, mode):
        names = {"formats": "Форматы фотографий", "markup": "Разметка",
                 "processing": "Обработка", "print": "Раскладка на печатном листе"}
        unlock_needed = (mode == "markup" and getattr(self.photo_view, "composition_locked", False))
        if (not unlock_needed
                and self.mode_combo.currentText() == names[mode]
                and not (mode != "print" and "print-layout" in self._brush_deferred_actions)
                and not (mode != "markup" and "markup-mode" in self._brush_deferred_actions)):
            # Reopen/raise the relevant dock without rebuilding the document or
            # resetting a prepared sheet when the current mode is clicked.
            dock = {"formats": self.format_dock, "markup": self.markup_dock,
                    "processing": self.processing_dock, "print": self.print_dock}[mode]
            dock.show()
            dock.raise_()
            self.mode_actions[mode].setChecked(True)
            return
        self.change_mode(mode)

    def _sync_mode_actions(self, mode):
        self.mode_actions.get(mode, self.mode_actions["formats"]).setChecked(True)

    def _current_export_target(self):
        if self._editing_processing_while_locked and self.composition_document is not None:
            return self.composition_document
        return self.photo_document

    def export_composition(self):
        self.finish_background_brush()
        if self._defer_until_brush_finished("export", self.export_composition):
            return
        document = self._current_export_target()
        if document is None or not self.photo_view.composition_locked:
            QMessageBox.warning(
                self, "Экспорт композиции",
                "Сначала откройте фотографию и зафиксируйте композицию."
            )
            return
        if self._background_border_slider_dragging:
            QMessageBox.warning(
                self, "Экспорт композиции",
                "Отпустите ползунок границы фона перед экспортом."
            )
            return

        format_info = document.metadata.get("export_format")
        if not isinstance(format_info, dict):
            QMessageBox.warning(
                self, "Экспорт композиции",
                "У зафиксированной композиции нет формата. Вернитесь в разметку, "
                "выберите формат и зафиксируйте композицию заново."
            )
            return

        options = ExportOptionsDialog(
            format_info, self._export_size, self,
            selection_changed=format_info != self.format_combo.currentData(),
        )
        if options.exec() != QDialog.DialogCode.Accepted:
            return
        size = options.selected_size()
        if size is None:
            QMessageBox.warning(self, "Экспорт композиции", "Некорректный размер экспорта.")
            return
        if self._current_export_target() is not document or not self.photo_view.composition_locked:
            QMessageBox.warning(
                self, "Экспорт композиции", "Композиция изменилась. Начните экспорт заново."
            )
            return

        source_path = getattr(self, "current_photo_path", None) or document.source_path
        if source_path:
            name = os.path.splitext(os.path.basename(source_path))[0] + "_готово"
            suggested_path = os.path.join(os.path.dirname(source_path), name)
        else:
            suggested_path = ""
        default_filter = (
            EXPORT_PNG_FILTER
            if self._export_cache is not None and self._export_cache["format"] == "png"
            else EXPORT_JPEG_FILTER
        )
        path, selected_filter = QFileDialog.getSaveFileName(
            self, "Экспорт композиции", suggested_path,
            f"{EXPORT_JPEG_FILTER};;{EXPORT_PNG_FILTER}",
            default_filter, QFileDialog.Option.DontConfirmOverwrite,
        )
        if not path:
            return
        try:
            path, image_format = _export_target_path(path, selected_filter or default_filter)
        except ValueError as error:
            QMessageBox.warning(self, "Экспорт композиции", str(error))
            return

        def is_source_path():
            return any(
                _same_export_path(path, source)
                for source in (document.source_path, getattr(self, "current_photo_path", None))
            )

        if is_source_path():
            QMessageBox.warning(
                self, "Экспорт композиции",
                "Нельзя перезаписать исходную фотографию. Выберите другое имя."
            )
            return
        if os.path.lexists(path):
            answer = QMessageBox.question(
                self, "Замена файла", f"Файл уже существует:\n{path}\n\nЗаменить его?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        # Модальные диалоги обрабатывают события: перед снимком проверяем
        # документ и применяем последнее ожидающее обновление ползунка.
        if self._brush_work_pending():
            QMessageBox.warning(
                self, "Экспорт композиции", "Дождитесь завершения мазков и повторите экспорт."
            )
            return
        if self._current_export_target() is not document or not self.photo_view.composition_locked:
            QMessageBox.warning(
                self, "Экспорт композиции", "Композиция изменилась. Начните экспорт заново."
            )
            return
        if self._background_border_slider_dragging:
            QMessageBox.warning(
                self, "Экспорт композиции", "Отпустите ползунок границы фона перед экспортом."
            )
            return
        if is_source_path():
            QMessageBox.warning(
                self, "Экспорт композиции",
                "Нельзя перезаписать исходную фотографию. Выберите другое имя."
            )
            return

        try:
            if self.background_border_preview_timer.isActive():
                self.background_border_preview_timer.stop()
                try:
                    self._refresh_background_border_preview()
                except Exception:
                    # Не теряем отложенное изменение при ошибке подготовки.
                    self.background_border_preview_timer.start()
                    raise

            if self._editing_processing_while_locked:
                controller = getattr(self, "processing_controller", None)
                if controller is not None and controller.has_pending():
                    controller.accept_pending_as_history()
                document = self._rebuild_locked_composition_if_stale()
                if document is None:
                    raise RuntimeError("Не удалось обновить зафиксированную композицию")

            # Проверяем размер холста до выделения памяти под композит.
            canvas = document.canvas_size
            calculate_export_size(canvas.width(), canvas.height(), "px", size.dpi)
            # Сверяем хэш пикселей композита, а не предпросмотр виджета:
            # изменения слоёв, масок или видимости обновляют кэш экспорта.
            composite = self.composite_renderer.render(document)
            if composite.isNull() or composite.size() != document.canvas_size:
                raise RuntimeError("Не удалось создать композит документа")
            signature = hashlib.sha256(composite.constBits()).digest()
            del composite
            cache = self._export_cache
            if (
                cache is not None
                and cache["document"] is document
                and cache["format"] == image_format
                and cache["image"].size() == QSize(size.width_px, size.height_px)
                and cache["signature"] == signature
            ):
                # Изменение только PPI готового растра не вызывает ресэмплинг.
                image = set_image_dpi(cache["image"], size.dpi)
            else:
                image = prepare_export_image(
                    document, size.width_px, size.height_px, "px", size.dpi,
                    image_format=image_format,
                )
            _write_export_image(path, image, image_format)
        except Exception as error:
            QMessageBox.critical(
                self, "Ошибка экспорта",
                f"Не удалось сохранить композицию:\n{str(error) or type(error).__name__}",
            )
            return

        self._export_size = size
        self._export_cache = {
            "document": document, "format": image_format,
            "signature": signature, "image": image,
        }
        self._last_export_succeeded = True
        self._last_exported_doc_state = (document.document_id, document.revision)
        if self.processing_document is not None:
            self._last_exported_processing_state = (
                self.processing_document.document_id,
                self.processing_document.revision,
            )
        # Результат сохранён пользователем: восстанавливать нечего.
        self._clear_recovery_snapshot()
        self.statusBar().showMessage(
            f"Сохранено: {path} ({size.width_px} × {size.height_px} px, {size.dpi} PPI)"
        )

    def _forget_print_photo(self):
        self._print_document = None
        self._print_size = None
        self._print_signature = None
        self._print_image = None
        self._print_format_info = None

    def _print_source_signature(self, document, dpi):
        """Apply pending background work and identify the actual composite."""
        if self._brush_work_pending():
            raise ValueError("Дождитесь завершения обработки мазков перед печатью.")
        if self.photo_document is not document or not self.photo_view.composition_locked:
            raise ValueError("Композиция изменилась. Зафиксируйте фотографию заново.")
        if self._background_border_slider_dragging:
            raise ValueError("Отпустите ползунок границы фона перед раскладкой.")
        if self.background_border_preview_timer.isActive():
            self.background_border_preview_timer.stop()
            try:
                self._refresh_background_border_preview()
            except Exception:
                self.background_border_preview_timer.start()
                raise
        canvas = document.canvas_size
        calculate_export_size(canvas.width(), canvas.height(), "px", dpi)
        composite = self.composite_renderer.render(document)
        if composite.isNull() or composite.size() != canvas:
            raise RuntimeError("Не удалось создать композит документа")
        return hashlib.sha256(composite.constBits()).digest()

    def _set_print_photo(self, document, size, signature, format_info, *, replace_pending=False):
        """Reuse a prepared raster when only PPI changes; never resample copies."""
        image = None
        same_print_raster = (
            self._print_document is document and self._print_signature == signature
            and self._print_image is not None
            and self._print_image.size() == QSize(size.width_px, size.height_px)
        )
        cache = self._export_cache
        same_export_raster = (
            cache is not None and cache["document"] is document
            and cache["format"] == "png" and cache["signature"] == signature
            and cache["image"].size() == QSize(size.width_px, size.height_px)
        )
        if same_print_raster:
            image = (self._print_image if self._print_size.dpi == size.dpi
                     else set_image_dpi(self._print_image, size.dpi))
        elif same_export_raster:
            # Только PNG сохраняет возможную внутреннюю прозрачность фотографии.
            image = set_image_dpi(cache["image"], size.dpi)
        else:
            image = prepare_export_image(
                document, size.width_px, size.height_px, "px", size.dpi,
                image_format="png",
            )
        # An explicit user choice can replace a deferred template photo (e.g.
        # when preparing its saved raster failed). Keep it on failure and only
        # publish the new main-window state after the panel accepted the image.
        panel = self.print_panel
        pending = panel.pending_template_photo
        if replace_pending:
            panel.pending_template_photo = None
        try:
            panel.set_photo(size, image, format_info)
        except Exception:
            panel.pending_template_photo = pending
            raise
        self._print_document = document
        self._print_size = size
        self._print_signature = signature
        self._print_image = image
        self._print_format_info = copy.deepcopy(panel.photo_format_info)
        panel.source_paths = (document.source_path, getattr(self, "current_photo_path", None))

    def _enter_print_layout(self):
        document = self.photo_document
        self.print_panel.source_paths = (document.source_path if document else None,
                                         getattr(self, "current_photo_path", None))
        if document is None or not self.photo_view.composition_locked:
            self._forget_print_photo()
            self.print_panel.clear_photo()
            return
        if self._print_document is not document:
            self._forget_print_photo()
        pending_photo = self.print_panel.pending_template_photo
        format_info = (pending_photo["format"] if pending_photo else
                       self._print_format_info or document.metadata.get("export_format"))
        if not isinstance(format_info, dict):
            self.print_panel.clear_photo(
                "У композиции нет формата. Вернитесь в разметку, выберите формат "
                "и зафиксируйте композицию заново."
            )
            return
        try:
            if pending_photo:
                size = calculate_export_size(pending_photo["width_px"], pending_photo["height_px"],
                                             "px", pending_photo["dpi"])
            else:
                size = self._print_size or self._export_size or calculate_export_size(
                    format_info.get("width"), format_info.get("height"),
                    format_info.get("units", "mm"), 300,
                )
        except (ValueError, TypeError, OverflowError) as error:
            self.print_panel.clear_photo(
                f"Размер при 300 PPI недоступен: {error}\nВыберите размер и PPI вручную.",
                can_choose_size=True,
            )
            return
        try:
            signature = self._print_source_signature(document, size.dpi)
            self._set_print_photo(document, size, signature, format_info)
        except Exception as error:
            self._forget_print_photo()
            self.print_panel.clear_photo(
                f"Не удалось подготовить фотографию: {str(error) or type(error).__name__}\n"
                "Повторите выбор размера и PPI.", can_choose_size=True,
            )

    def _apply_print_template_photo(self, spec):
        """Prepare a template's saved raster and format, without touching single export."""
        document = self.photo_document
        if document is None or not self.photo_view.composition_locked:
            raise ValueError("Сначала зафиксируйте композицию для шаблона.")
        size = calculate_export_size(spec["width_px"], spec["height_px"], "px", spec["dpi"])
        signature = self._print_source_signature(document, size.dpi)
        self._set_print_photo(document, size, signature, spec["format"])

    def choose_print_photo_format(self):
        """Choose a separate output size for this sheet, without changing the document/export."""
        document = self.photo_document
        if document is None or not self.photo_view.composition_locked:
            QMessageBox.warning(self, "Печатный лист", "Сначала зафиксируйте композицию.")
            return
        if self._print_document is document and not self._print_preview_is_fresh():
            return
        format_info = self._print_format_info or document.metadata.get("export_format")
        if not isinstance(format_info, dict):
            QMessageBox.warning(self, "Печатный лист", "У композиции нет формата.")
            return
        dpi = self._print_size.dpi if self._print_document is document and self._print_size else 300
        dialog = PrintPhotoFormatDialog(self.formats, format_info, dpi, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen_format, size = dialog.selected()
        if not isinstance(chosen_format, dict) or size is None:
            QMessageBox.warning(self, "Печатный лист", "Некорректный формат фотографии.")
            return
        if self.photo_document is not document or not self.photo_view.composition_locked:
            QMessageBox.warning(self, "Печатный лист", "Композиция изменилась. Начните заново.")
            return
        try:
            signature = self._print_source_signature(document, size.dpi)
            self._set_print_photo(document, size, signature, chosen_format, replace_pending=True)
        except Exception as error:
            QMessageBox.critical(
                self, "Печатный лист",
                f"Не удалось подготовить фотографию:\n{str(error) or type(error).__name__}",
            )

    def choose_print_photo_size(self):
        document = self.photo_document
        if document is None or not self.photo_view.composition_locked:
            QMessageBox.warning(self, "Печатный лист", "Сначала зафиксируйте композицию.")
            return
        locked_format = document.metadata.get("export_format")
        format_info = (self._print_format_info if self._print_document is document
                       else locked_format) or locked_format
        if not isinstance(format_info, dict):
            QMessageBox.warning(self, "Печатный лист", "У композиции нет формата.")
            return
        previous_size = self._print_size if self._print_document is document else self._export_size
        options = ExportOptionsDialog(
            format_info, previous_size, self,
            selection_changed=(format_info == locked_format and format_info != self.format_combo.currentData()),
            for_print=True,
        )
        if options.exec() != QDialog.DialogCode.Accepted:
            return
        size = options.selected_size()
        if size is None:
            QMessageBox.warning(self, "Печатный лист", "Некорректный размер фотографии.")
            return
        if self.photo_document is not document or not self.photo_view.composition_locked:
            QMessageBox.warning(self, "Печатный лист", "Композиция изменилась. Начните заново.")
            return
        try:
            signature = self._print_source_signature(document, size.dpi)
            self._set_print_photo(document, size, signature, format_info, replace_pending=True)
        except Exception as error:
            QMessageBox.critical(
                self, "Печатный лист",
                f"Не удалось подготовить фотографию:\n{str(error) or type(error).__name__}",
            )

    def _print_preview_is_fresh(self):
        document = self._print_document
        if (document is None or self._print_size is None or self._print_image is None
                or self.photo_document is not document or not self.photo_view.composition_locked):
            self._forget_print_photo()
            self.print_panel.clear_photo()
            QMessageBox.warning(self, "Печатный лист", "Композиция изменилась. Начните заново.")
            return False
        if self._background_border_slider_dragging:
            QMessageBox.warning(self, "Печатный лист", "Отпустите ползунок границы фона.")
            return False
        try:
            signature = self._print_source_signature(document, self._print_size.dpi)
            if signature != self._print_signature:
                format_info = self._print_format_info or document.metadata.get("export_format")
                if not isinstance(format_info, dict):
                    raise ValueError("У композиции нет формата.")
                self._set_print_photo(document, self._print_size, signature, format_info)
                QMessageBox.warning(
                    self, "Печатный лист",
                    "Композиция изменилась. Предпросмотр обновлён; проверьте его и сохраните лист снова.",
                )
                return False
        except Exception as error:
            QMessageBox.critical(
                self, "Печатный лист",
                f"Не удалось проверить композицию:\n{str(error) or type(error).__name__}",
            )
            return False
        return True

    def save_print_sheet(self):
        layout = self.print_panel.current_layout
        if layout is None or not layout.count or self._print_image is None:
            QMessageBox.warning(self, "Печатный лист", "На листе нет подготовленных фотографий.")
            return
        if layout.validation_errors:
            QMessageBox.warning(self, "Печатный лист", "\n".join(layout.validation_errors))
            return
        if not self._print_preview_is_fresh():
            return
        document = self._print_document
        photo = self._print_image
        source_path = getattr(self, "current_photo_path", None) or document.source_path
        suggested_path = ""
        if source_path:
            name = os.path.splitext(os.path.basename(source_path))[0] + "_лист"
            suggested_path = os.path.join(os.path.dirname(source_path), name)
        path, selected_filter = QFileDialog.getSaveFileName(
            self, "Сохранить печатный лист", suggested_path,
            f"{EXPORT_JPEG_FILTER};;{EXPORT_PNG_FILTER}",
            EXPORT_JPEG_FILTER, QFileDialog.Option.DontConfirmOverwrite,
        )
        if not path:
            return
        try:
            path, image_format = _export_target_path(path, selected_filter or EXPORT_JPEG_FILTER)
        except ValueError as error:
            QMessageBox.warning(self, "Печатный лист", str(error))
            return

        def is_source_path():
            return any(
                _same_export_path(path, source)
                for source in (document.source_path, getattr(self, "current_photo_path", None))
            )

        if is_source_path():
            QMessageBox.warning(
                self, "Печатный лист", "Нельзя перезаписать исходную фотографию. Выберите другое имя."
            )
            return
        if os.path.lexists(path):
            answer = QMessageBox.question(
                self, "Замена файла", f"Файл уже существует:\n{path}\n\nЗаменить его?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        # Модальные диалоги могут обработать события и изменить документ/настройки.
        if not self._print_preview_is_fresh():
            return
        if (self._print_document is not document or self._print_image is not photo
                or self.print_panel.current_layout != layout):
            QMessageBox.warning(
                self, "Печатный лист", "Раскладка изменилась. Проверьте предпросмотр и сохраните снова."
            )
            return
        if is_source_path():
            QMessageBox.warning(
                self, "Печатный лист", "Нельзя перезаписать исходную фотографию. Выберите другое имя."
            )
            return
        try:
            sheet = render_print_sheet(layout, photo, image_format=image_format)
            _write_export_image(path, sheet, image_format)
        except Exception as error:
            QMessageBox.critical(
                self, "Ошибка сохранения листа",
                f"Не удалось сохранить лист:\n{str(error) or type(error).__name__}",
            )
            return
        self.statusBar().showMessage(
            f"Сохранён лист: {path} ({layout.count} фото, "
            f"{layout.sheet_size.width_px} × {layout.sheet_size.height_px} px, "
            f"{layout.sheet_size.dpi} PPI)"
        )

    def print_sheet(self, *, selected_only=False):
        """Use the native print dialog and send the current geometry at 100%."""
        panel = self.print_panel
        layout = panel.current_layout
        if layout is None or not layout.count or self._print_image is None:
            QMessageBox.warning(self, "Печать", "На листе нет подготовленных фотографий.")
            return
        if layout.validation_errors:
            QMessageBox.warning(self, "Печать", "\n".join(layout.validation_errors))
            return
        if not self._print_preview_is_fresh():
            return
        selected = frozenset(panel.preview.selected_slots)
        try:
            output_layout = selected_block(layout, selected) if selected_only else layout
        except ValueError as error:
            QMessageBox.warning(self, "Печать блоков", str(error))
            return
        document, photo = self._print_document, self._print_image
        paper_type = panel.paper_combo.currentData()
        paper_label = panel.paper_combo.currentText()

        def snapshot_is_current():
            if not self._print_preview_is_fresh():
                return False
            if (self._print_document is not document or self._print_image is not photo or
                    panel.current_layout != layout or panel.paper_combo.currentData() != paper_type or
                    (selected_only and frozenset(panel.preview.selected_slots) != selected)):
                QMessageBox.warning(
                    self, "Печать", "Раскладка или настройки изменились. Проверьте предпросмотр и начните печать снова."
                )
                return False
            return True

        try:
            printer = create_printer(output_layout)
            dialog = QPrintDialog(printer, self)
            dialog.setWindowTitle("Печать выбранных фото" if selected_only else "Печать листа")
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            # Native print dialogs and confirmation dialogs process UI events.
            if not snapshot_is_current():
                return
            output_path = printer.outputFileName()
            if output_path and any(_same_export_path(output_path, source) for source in (
                    document.source_path, getattr(self, "current_photo_path", None))):
                QMessageBox.warning(self, "Печать", "Нельзя перезаписать исходную фотографию печатью в файл.")
                return
            geometry = printer_geometry(printer)
            assessment = assess_print(output_layout, geometry)
            if assessment.errors:
                QMessageBox.warning(self, "Печать невозможна", "\n\n".join(assessment.errors))
                return
            confirmation = PrintConfirmationDialog(output_layout, photo, geometry, assessment, paper_label, self)
            if confirmation.exec() != QDialog.DialogCode.Accepted:
                return
            if not snapshot_is_current():
                return
            if (printer.outputFileName() != output_path or printer_geometry(printer) != geometry):
                QMessageBox.warning(self, "Печать", "Настройки принтера изменились. Начните печать снова.")
                return
            if output_path and any(_same_export_path(output_path, source) for source in (
                    document.source_path, getattr(self, "current_photo_path", None))):
                QMessageBox.warning(self, "Печать", "Нельзя перезаписать исходную фотографию печатью в файл.")
                return
            print_to_printer(printer, output_layout, photo,
                             blank_edge_confirmed=confirmation.blank_edge_confirmed())
        except Exception as error:
            QMessageBox.critical(self, "Ошибка печати", f"Не удалось отправить лист:\n{str(error) or type(error).__name__}")
            return
        self.statusBar().showMessage(
            f"Задание отправлено на принтер: {geometry.name} ({output_layout.count} фото, "
            f"масштаб 100%, {output_layout.sheet_size.dpi} PPI)"
        )

    def print_selected_blocks(self):
        self.print_sheet(selected_only=True)

    def open_format_settings(self):
        dialog = FormatSettingsDialog(self.formats, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        old_base_ids = {
            item.get("source_id")
            for item in self.formats
            if item.get("_is_base")
        }
        new_formats = dialog.get_formats()
        new_base_ids = {
            item.get("source_id")
            for item in new_formats
            if item.get("_is_base")
        }
        for source_id in old_base_ids - new_base_ids:
            if source_id and source_id not in self._deleted_base_ids:
                self._deleted_base_ids.append(source_id)

        self.formats = new_formats
        self.save_formats()
        self.refresh_format_list()

    def create_interface(self):
        # Минимум окна прототипа: фото в центре, панель справа, файлы слева.
        self.setMinimumSize(960, 600)
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        toolbar = QToolBar("Основная панель")
        toolbar.setObjectName("main_toolbar")
        toolbar.setMovable(False)
        toolbar.setIconSize(QSize(20, 20))
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(toolbar)
        self.main_toolbar = toolbar
        toolbar.addAction(self.open_photo_action)
        toolbar.addAction(self.open_folder_action)
        toolbar.addSeparator()
        for mode in ("formats", "processing", "markup", "print"):
            toolbar.addAction(self.mode_actions[mode])
        spacer = QWidget(toolbar)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)
        toolbar.addAction(self.theme_toggle_action)
        toolbar.addAction(self.shortcuts_action)

        # Preserve the existing mode/state interface; visible actions above
        # share the same change_mode path and stay synchronized with it.
        self.mode_combo = QComboBox(toolbar)
        self.mode_combo.addItems([
            "Форматы фотографий",
            "Обработка",
            "Разметка",
            "Раскладка на печатном листе",
        ])
        self.mode_combo.currentTextChanged.connect(self.on_mode_combo_changed)
        self.mode_combo.hide()

        splitter = QSplitter(Qt.Orientation.Horizontal)
        main_layout.addWidget(splitter)

        work_splitter = QSplitter(Qt.Orientation.Vertical)
        work_splitter.setChildrenCollapsible(False)
        work_splitter.setHandleWidth(8)

        self.files_panel = QWidget()
        files_layout = QVBoxLayout(self.files_panel)
        files_title = QLabel("Проводник")
        files_layout.addWidget(files_title)

        self.left_splitter = QSplitter(Qt.Orientation.Vertical)

        self.left_splitter.setAcceptDrops(True)

        self.left_splitter.setChildrenCollapsible(False)
        self.left_splitter.setHandleWidth(7)

        # Модель папок с проверкой наличия вложенных папок.
        self.folder_model = FolderOnlyFileSystemModel(self)
        self.folder_model.setRootPath("")
        self.folder_model.setFilter(
            QDir.Filter.AllDirs |
            QDir.Filter.NoDotAndDotDot |
            QDir.Filter.Drives
        )
        # Дерево папок с поддержкой перетаскивания фотографий.
        self.folder_tree = PhotoFolderTree(
            self.move_photos_to_folder
        )
        self.folder_tree.setModel(self.folder_model)

        # Разрешаем принимать фотографии, перетащенные из сетки.
        self.folder_tree.setAcceptDrops(True)
        self.folder_tree.setDropIndicatorShown(True)
        self.folder_tree.setDragDropMode(
            QAbstractItemView.DragDropMode.DropOnly
        )

        self.folder_tree.setRootIndex(self.folder_model.index(""))
        self.folder_tree.setHeaderHidden(True)
        self.folder_tree.hideColumn(1)
        self.folder_tree.hideColumn(2)
        self.folder_tree.hideColumn(3)
        self.folder_tree.clicked.connect(self.on_folder_selected)
        self.left_splitter.addWidget(self.folder_tree)

        # Сетка фотографий с поддержкой перетаскивания.
        self.files_list = PhotoGrid()
        
        # Обработчик фотографий, перетащенных из Проводника Windows.
        self.files_list.drop_callback = self.copy_dropped_photos
        
        # Разрешаем выделять несколько фотографий.
        self.files_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.files_list.setViewMode(QListView.ViewMode.IconMode)
        self.files_list.setIconSize(QSize(THUMBNAIL_SIZE, THUMBNAIL_SIZE))
        self.files_list.setGridSize(QSize(ITEM_WIDTH, ITEM_HEIGHT))
        self.files_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.files_list.setMovement(QListView.Movement.Static)
        self.files_list.setWordWrap(True)
        self.files_list.setWrapping(True)
        self.files_list.setSpacing(8)
        self.files_list.setUniformItemSizes(True)

        # Один щелчок только выбирает фотографию.
        self.files_list.currentItemChanged.connect(
            self.on_current_item_changed
        )

        # Scroll, layout and resize can all expose new cells. Coalesce bursts.
        self.files_list.verticalScrollBar().valueChanged.connect(self.schedule_thumbnail_loading)
        self.files_list.verticalScrollBar().rangeChanged.connect(self.schedule_thumbnail_loading)
        self.files_list.horizontalScrollBar().valueChanged.connect(self.schedule_thumbnail_loading)
        self.files_list.visibleAreaChanged.connect(self.schedule_thumbnail_loading)

        # Двойной щелчок открывает фотографию в редакторе.
        self.files_list.itemDoubleClicked.connect(
            self.open_selected_photo
        )

        # Вызов контекстного меню правой кнопкой мыши.
        self.files_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )

        self.files_list.customContextMenuRequested.connect(
            self.show_photo_context_menu
        )

        self.left_splitter.addWidget(self.files_list)

        self.file_preview = QLabel("Предпросмотр")
        self.file_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.file_preview.setMinimumHeight(80)
        self.file_preview.setObjectName("filePreview")
        self.left_splitter.addWidget(self.file_preview)

        self.left_splitter.setStretchFactor(0, 3)
        self.left_splitter.setStretchFactor(1, 3)
        self.left_splitter.setStretchFactor(2, 2)
        self.left_splitter.setSizes([250, 250, 160])
        files_layout.addWidget(self.left_splitter)
        self.files_dock = QDockWidget("Проводник", self)
        self.files_dock.setObjectName("files_dock")
        self.files_dock.setAllowedAreas(
            Qt.DockWidgetArea.AllDockWidgetAreas
        )
        self.files_dock.setWidget(self.files_panel)
        self.addDockWidget(
            Qt.DockWidgetArea.LeftDockWidgetArea,
            self.files_dock
        )

        self.photo_view = MarkupView()
        self.print_preview = PrintSheetPreview()
        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(self.photo_view)
        self.view_stack.addWidget(self.print_preview)
        self.setCentralWidget(self.view_stack)
        self.photo_view.double_click_callback = self.auto_detect_face

        # Подключаем ручную коррекцию маски удаления фона.
        self.photo_view.background_brush_callback = self.queue_background_brush
        self.photo_view.background_brush_end_callback = self.finish_background_brush

        self.detect_button = QPushButton("Найти лицо и глаза")
        self.detect_button.clicked.connect(self.auto_detect_face)

        self.format_panel = QWidget()
        format_layout = QVBoxLayout(self.format_panel)
        format_title = QLabel("Формат фотографии")
        format_layout.addWidget(format_title)

        self.format_settings_button = QPushButton("Настройка")
        self.format_settings_button.clicked.connect(self.open_format_settings)
        format_layout.addWidget(self.format_settings_button)        

        self.format_search = QLineEdit()
        self.format_search.setPlaceholderText("Поиск формата...")
        self.format_search.textChanged.connect(self.refresh_format_list)
        format_layout.addWidget(self.format_search)

        self.format_recent_list = QListWidget()
        self.format_recent_list.setFixedHeight(76)
        self.format_recent_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.format_recent_list.itemClicked.connect(
            self.on_format_preview_clicked
        )
        format_layout.addWidget(self.format_recent_list)

        format_row = QHBoxLayout()

        self.format_combo = QComboBox()
        self.format_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.format_combo.setMinimumContentsLength(18)
        self.format_combo.setMaxVisibleItems(8)
        self.format_combo.currentIndexChanged.connect(self.on_format_selected)
        format_row.addWidget(self.format_combo, 1)

        self.favorite_format_button = QPushButton("☆")
        self.favorite_format_button.setToolTip(
            "Добавить формат в избранное"
        )
        self.favorite_format_button.setFixedWidth(38)
        self.favorite_format_button.clicked.connect(
            self.toggle_favorite_format
        )
        format_row.addWidget(self.favorite_format_button)

        format_layout.addLayout(format_row)

        self.format_info = QLabel()
        self.format_info.setWordWrap(True)
        self.format_info.setMinimumHeight(65)
        format_layout.addWidget(self.format_info)

        edit_buttons = QHBoxLayout()
        self.edit_format_button = QPushButton("Изменить")
        self.edit_format_button.clicked.connect(self.edit_format)
        edit_buttons.addWidget(self.edit_format_button)

        self.add_format_button = QPushButton("Добавить")
        self.add_format_button.clicked.connect(self.add_format)
        edit_buttons.addWidget(self.add_format_button)
        format_layout.addLayout(edit_buttons)

        self.delete_format_button = QPushButton("Удалить формат")
        self.delete_format_button.clicked.connect(self.delete_format)
        format_layout.addWidget(self.delete_format_button)

        format_layout.addStretch()
        # Правая боковая панель с настройками выбранного формата.
        self.format_dock = QDockWidget("Формат", self)
        self.format_dock.setObjectName("format_dock")
        self.format_dock.setAllowedAreas(
            Qt.DockWidgetArea.AllDockWidgetAreas
        )
        self.format_scroll = QScrollArea()
        self.format_scroll.setWidgetResizable(True)
        self.format_scroll.setWidget(self.format_panel)
        self.format_dock.setWidget(self.format_scroll)
        self.addDockWidget(
            Qt.DockWidgetArea.RightDockWidgetArea,
            self.format_dock
        )


        self.markup_group = QGroupBox("Разметка фотографии")
        markup_layout = QVBoxLayout(self.markup_group)
        markup_layout.addWidget(self.detect_button)

        # Первый ряд: рамка и две точки горизонтали.
        markup_row1 = QHBoxLayout()


        self.left_eye_button = QPushButton(
            "Раз глаз"
        )
        self.left_eye_button.clicked.connect(
            lambda: self.set_markup_tool("left_eye")
        )
        markup_row1.addWidget(self.left_eye_button)

        self.right_eye_button = QPushButton(
            "Два глаз"
        )
        self.right_eye_button.clicked.connect(
            lambda: self.set_markup_tool("right_eye")
        )
        markup_row1.addWidget(self.right_eye_button)

        markup_layout.addLayout(markup_row1)

        # Второй ряд: макушка, подбородок и горизонталь.
        markup_row2 = QHBoxLayout()

        self.head_top_button = QPushButton("Макушка")
        self.head_top_button.clicked.connect(
            lambda: self.set_markup_tool("head_top")
        )
        markup_row2.addWidget(self.head_top_button)

        self.chin_button = QPushButton("Подбородок")
        self.chin_button.clicked.connect(
            lambda: self.set_markup_tool("chin")
        )
        markup_row2.addWidget(self.chin_button)

        self.align_eyes_button = QPushButton("По горизонту")
        self.align_eyes_button.clicked.connect(
            self.align_photo_by_eyes
        )
        markup_row2.addWidget(self.align_eyes_button)

        markup_layout.addLayout(markup_row2)

        # Третий ряд: вертикаль и сброс.
        markup_row3 = QHBoxLayout()

        self.align_vertical_button = QPushButton(
            "По вертикальной оси"
        )
        self.align_vertical_button.clicked.connect(
            self.align_photo_by_vertical_axis
        )
        markup_row3.addWidget(self.align_vertical_button)

        self.reset_marks_button = QPushButton("Разметить снова")
        self.reset_marks_button.clicked.connect(self.reset_markup)
        markup_row3.addWidget(self.reset_marks_button)

        markup_layout.addLayout(markup_row3)

        # Подгонка верхнего/нижнего полей и размеров головы/лицевой части.
        # Компактная сетка и ограниченная ширина spinbox (при сохранении
        # полного диапазона 0.0..999999.9) не дают полям обрезать подписи
        # и кнопку «Применить» даже в узкой боковой панели «Разметка».
        margin_grid = QGridLayout()
        margin_grid.setHorizontalSpacing(8)
        margin_grid.setVerticalSpacing(4)

        self.top_margin_label = QLabel("Верхнее поле, мм:")
        self.top_margin_input = QDoubleSpinBox()
        self.top_margin_input.setRange(0.0, 999999.9)
        self.top_margin_input.setDecimals(1)
        self.top_margin_input.setSingleStep(0.1)
        self.top_margin_input.setValue(3.0)

        self.bottom_margin_label = QLabel("Нижнее поле, мм:")
        self.bottom_margin_input = QDoubleSpinBox()
        self.bottom_margin_input.setRange(0.0, 999999.9)
        self.bottom_margin_input.setDecimals(1)
        self.bottom_margin_input.setSingleStep(0.1)
        self.bottom_margin_input.setValue(3.0)

        self.apply_margins_button = QPushButton("Применить")
        self.apply_margins_button.clicked.connect(
            self.apply_face_margins
        )

        self.head_size_label = QLabel("Размер головы, мм:")
        self.head_size_input = QDoubleSpinBox()
        self.head_size_input.setRange(0.0, 999999.9)
        self.head_size_input.setDecimals(1)
        self.head_size_input.setSingleStep(0.1)
        self.head_size_input.setValue(0.0)

        self.face_size_label = QLabel("Лицевая часть, мм:")
        self.face_size_input = QDoubleSpinBox()
        self.face_size_input.setRange(0.0, 999999.9)
        self.face_size_input.setDecimals(1)
        self.face_size_input.setSingleStep(0.1)
        self.face_size_input.setValue(0.0)
        self.head_size_input.valueChanged.connect(
            self.recalculate_markup_bottom_margin
        )
        self.bottom_margin_input.valueChanged.connect(
            self.recalculate_markup_head_size
        )
        self.top_margin_input.valueChanged.connect(
            self.recalculate_markup_head_size
        )

        margin_grid.addWidget(self.top_margin_label, 0, 0)
        margin_grid.addWidget(self.top_margin_input, 0, 1)
        margin_grid.addWidget(
            self.apply_margins_button, 0, 2, 2, 1, Qt.AlignmentFlag.AlignVCenter
        )
        margin_grid.addWidget(self.bottom_margin_label, 1, 0)
        margin_grid.addWidget(self.bottom_margin_input, 1, 1)
        margin_grid.addWidget(self.head_size_label, 2, 0)
        margin_grid.addWidget(self.head_size_input, 2, 1)
        margin_grid.addWidget(self.face_size_label, 3, 0)
        margin_grid.addWidget(self.face_size_input, 3, 1)
        margin_grid.setColumnStretch(0, 0)
        margin_grid.setColumnStretch(1, 0)
        margin_grid.setColumnStretch(2, 0)
        margin_grid.setColumnStretch(3, 1)

        markup_layout.addLayout(margin_grid)

        self.margin_fit_status = QLabel("Поля ещё не применены")
        markup_layout.addWidget(self.margin_fit_status)

        # Четвёртый ряд: блокировка композиции.
        self.lock_composition_button = QPushButton(
            "Всё, успокойся, лучше уже не сделаешь"
        )
        self.lock_composition_button.clicked.connect(
            self.lock_composition
        )
        markup_layout.addWidget(self.lock_composition_button)

        # Пятый ряд: разблокировка композиции.
        self.unlock_composition_button = QPushButton(
            "Вернуть как было до того, как я решил, что лучше уже не сделаю"
        )
        self.unlock_composition_button.clicked.connect(
            self.unlock_composition
        )
        markup_layout.addWidget(self.unlock_composition_button)

        self.unlock_composition_button.setEnabled(False)


        # -------------------------------------------------
        # АДАПТАЦИЯ ШИРИНЫ ПАНЕЛИ «РАЗМЕТКА»
        # Длинный текст не должен растягивать панель.
        # Полный текст показывается при наведении.
        # -------------------------------------------------

        self.markup_group.setMinimumWidth(0)

        # Разрешаем панели сжиматься по горизонтали.
        group_policy = self.markup_group.sizePolicy()
        group_policy.setHorizontalPolicy(
            QSizePolicy.Policy.Ignored
        )
        self.markup_group.setSizePolicy(group_policy)

        # Убираем ограничения ширины у кнопок и подписей, но сохраняем
        # полную читаемость подписей полей и кнопки «Применить».
        keep_full_labels = {
            self.top_margin_label,
            self.bottom_margin_label,
            self.head_size_label,
            self.face_size_label,
        }
        for widget in self.markup_group.findChildren(QWidget):

            if widget is self.apply_margins_button:
                widget.setSizePolicy(
                    QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
                )
                widget.setMinimumWidth(widget.sizeHint().width())
                widget.setToolTip(widget.text())
            elif widget in keep_full_labels:
                widget.setSizePolicy(
                    QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
                )
                widget.setMinimumWidth(widget.sizeHint().width())
                widget.setToolTip(widget.text())
            elif isinstance(widget, (QPushButton, QLabel)):
                widget.setMinimumWidth(0)

                widget_policy = widget.sizePolicy()
                widget_policy.setHorizontalPolicy(
                    QSizePolicy.Policy.Ignored
                )
                widget.setSizePolicy(widget_policy)

                # Полная надпись доступна при наведении.
                widget.setToolTip(widget.text())

            elif isinstance(widget, QDoubleSpinBox):
                # Широкий диапазон 0..999999.9 не должен раздувать поле ввода.
                widget.setMinimumWidth(64)
                widget.setMaximumWidth(84)
                widget.setSizePolicy(
                    QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
                )


        self.markup_dock = QDockWidget("Разметка", self)
        self.markup_dock.setObjectName("markup_dock")
        self.markup_dock.setAllowedAreas(
            Qt.DockWidgetArea.AllDockWidgetAreas
        )
        self.markup_dock.setWidget(self.markup_group)
        self.addDockWidget(
            Qt.DockWidgetArea.BottomDockWidgetArea,
            self.markup_dock
        )
        self.markup_dock.hide()
        
        # -------------------------------------------------
        # ПАНЕЛЬ ОБРАБОТКИ ФОТОГРАФИИ
        # -------------------------------------------------

        self.processing_panel = QWidget()
        processing_layout = QVBoxLayout(self.processing_panel)

        processing_title = QLabel("Инструменты обработки")
        processing_layout.addWidget(processing_title)

        # Пока добавляем первый инструмент — удаление фона.
        background_group = QGroupBox("Удаление фона")
        background_layout = QVBoxLayout(background_group)

        self.background_color_button = QPushButton(
            "Выбрать цвет исходного фона"
        )
        self.background_color_button.clicked.connect(
            self.choose_background_color
        )
        background_layout.addWidget(self.background_color_button)

        # -------------------------------------------------
        # ЦВЕТ ДЛЯ ЗАМЕНЫ УДАЛЁННОГО ФОНА
        # -------------------------------------------------

        replacement_color_title = QLabel(
            "Цвет для замены фона:"
        )
        background_layout.addWidget(replacement_color_title)

        # Пять образцов цвета нового фона и выбор произвольного цвета.
        replacement_colors_row = QHBoxLayout()
        self.background_replacement_color_button = QPushButton(
            "Свой цвет"
        )
        self.background_replacement_color_button.setToolTip(
            "Выбрать произвольный цвет с экрана"
        )
        self.background_replacement_color_button.clicked.connect(
            self.choose_background_replacement_color
        )
        replacement_colors_row.addWidget(
            self.background_replacement_color_button
        )

        self.background_replacement_color_group = QButtonGroup(self)
        # The active sample is set by _update_background_replacement_color_controls,
        # including clearing every sample for a custom color.
        self.background_replacement_color_group.setExclusive(False)
        self.background_replacement_color_buttons = []

        replacement_color_presets = (
            ("Белый", "#FFFFFF", "replacement_white_button"),
            ("Серый", "#D9D9D9", "replacement_gray_button"),
            ("Серо-голубой", "#C8DCE8", "replacement_blue_gray_button"),
            ("Светло-лиловый", "#F0E2FC", "replacement_lilac_button"),
            ("Светло-голубой", "#C4F4FF", "replacement_light_blue_button"),
        )

        for color_name, color_value, attribute_name in replacement_color_presets:
            button = QPushButton()
            button.setFixedSize(25, 24)
            button.setCheckable(True)
            button.setToolTip(f"{color_name} ({color_value})")
            button.setAccessibleName(f"Цвет фона: {color_name}")
            button.setStyleSheet(
                f"QPushButton {{ background-color: {color_value}; "
                "border: 1px solid #777; border-radius: 2px; }"
                "QPushButton:checked { border: 2px solid #218838; }"
            )
            button.clicked.connect(
                lambda checked=False, selected_color=color_value:
                    self.set_background_replacement_color(selected_color)
            )
            self.background_replacement_color_group.addButton(button)
            self.background_replacement_color_buttons.append(
                (QColor(color_value), button)
            )
            setattr(self, attribute_name, button)
            replacement_colors_row.addWidget(button)

        background_layout.addLayout(replacement_colors_row)
        self._update_background_replacement_color_controls()

        # Первый параметр — порог по цвету RGB.
        self.background_threshold_label = QLabel("Порог по цвету: 30")
        background_layout.addWidget(self.background_threshold_label)

        self.background_threshold = QSlider(
            Qt.Orientation.Horizontal
        )
        self.background_threshold.setRange(1, 150)
        self.background_threshold.setValue(30)

        self.background_threshold.valueChanged.connect(
            lambda value: self.background_threshold_label.setText(
                f"Порог по цвету: {value}"
            )
        )

        background_layout.addWidget(self.background_threshold)

        # Второй параметр — порог по оттенку HSV.
        # 100% означает, что оттенок не ограничивается.
        self.background_hue_threshold_label = QLabel(
            "Порог по оттенку: 100%"
        )
        background_layout.addWidget(
            self.background_hue_threshold_label
        )

        self.background_hue_threshold = QSlider(
            Qt.Orientation.Horizontal
        )
        self.background_hue_threshold.setRange(0, 100)
        self.background_hue_threshold.setValue(100)

        self.background_hue_threshold.valueChanged.connect(
            lambda value: self.background_hue_threshold_label.setText(
                f"Порог по оттенку: {value}%"
            )
        )

        background_layout.addWidget(
            self.background_hue_threshold
        )

        # Смягчаем край уже построенной/отредактированной маски.
        self.background_border_label = QLabel("Граница: 0%")
        background_layout.addWidget(self.background_border_label)

        self.background_border_slider = QSlider(
            Qt.Orientation.Horizontal
        )
        self.background_border_slider.setRange(0, 100)
        self.background_border_slider.setValue(0)
        self._background_border_slider_dragging = False
        self._background_border_history_value = int(self.background_border_slider.value())
        self._applying_background_border_history = False
        self.background_border_preview_timer = QTimer(self)
        self.background_border_preview_timer.setSingleShot(True)
        self.background_border_preview_timer.setInterval(100)
        self.background_border_preview_timer.timeout.connect(
            self._refresh_background_border_preview
        )
        self.background_border_slider.sliderPressed.connect(
            self._on_background_border_slider_pressed
        )
        self.background_border_slider.sliderReleased.connect(
            self._on_background_border_slider_released
        )
        self.background_border_slider.valueChanged.connect(
            self.on_background_border_changed
        )
        background_layout.addWidget(self.background_border_slider)

        self.background_apply_button = QPushButton("Удалить фон")
        self.background_apply_button.clicked.connect(
            self.remove_background
        )
        background_layout.addWidget(self.background_apply_button)

        # -------------------------------------------------
        # РУЧНАЯ КОРРЕКЦИЯ МАСКИ УДАЛЕНИЯ ФОНА
        # -------------------------------------------------

        brush_group = QGroupBox("Ручная коррекция")
        brush_layout = QVBoxLayout(brush_group)

        # Предпросмотр внешнего вида и размера кисти.
        brush_preview_title = QLabel("Предпросмотр кисти:")
        brush_layout.addWidget(brush_preview_title)

        self.background_brush_preview = QLabel()
        self.background_brush_preview.setFixedSize(180, 100)
        brush_layout.addWidget(self.background_brush_preview)

        # Выбор типа кисти.
        self.background_paint_button = QPushButton("Кисть окраски")
        self.background_paint_button.setCheckable(True)
        self.background_paint_button.setToolTip(
            "Сохранять область маской. Зажмите Alt, чтобы временно стирать."
        )
        self.background_paint_button.clicked.connect(
            lambda checked: self.set_background_brush_type(
                "paint", checked
            )
        )
        brush_layout.addWidget(self.background_paint_button)

        self.background_erase_button = QPushButton("Кисть отмены")
        self.background_erase_button.setCheckable(True)
        self.background_erase_button.setToolTip(
            "Удалять область из маски. Зажмите Alt, чтобы временно сохранять."
        )
        self.background_erase_button.clicked.connect(
            lambda checked: self.set_background_brush_type(
                "erase", checked
            )
        )
        brush_layout.addWidget(self.background_erase_button)

        # Кнопки истории мазков в разделе «Фон»: те же отмена/повтор, что и
        # в единой истории документа, поэтому мазок, проявка и перемещение
        # отменяются в общем порядке действий пользователя.
        history_row = QHBoxLayout()
        self.background_undo_button = QPushButton("↶ Отменить")
        self.background_undo_button.setToolTip(
            "Отменить последнее действие документа (Ctrl+Z)"
        )
        self.background_undo_button.setEnabled(False)
        self.background_undo_button.clicked.connect(self.undo_document_action)
        history_row.addWidget(self.background_undo_button)
        self.background_redo_button = QPushButton("↷ Повторить")
        self.background_redo_button.setToolTip(
            "Повторить отменённое действие документа (Ctrl+Shift+Z)"
        )
        self.background_redo_button.setEnabled(False)
        self.background_redo_button.clicked.connect(self.redo_document_action)
        history_row.addWidget(self.background_redo_button)
        brush_layout.addLayout(history_row)

        # Размер кисти.
        self.background_brush_size_label = QLabel("Размер кисти: 30")
        brush_layout.addWidget(self.background_brush_size_label)

        self.background_brush_size_slider = QSlider(
            Qt.Orientation.Horizontal
        )
        self.background_brush_size_slider.setRange(1, 200)
        self.background_brush_size_slider.setToolTip(
            "Х / [ — уменьшить, Ъ / ] — увеличить. Размер относительно фотографии."
        )
        self.background_brush_size_slider.setValue(30)
        self.background_brush_size_slider.valueChanged.connect(
            self.update_background_brush_settings
        )
        brush_layout.addWidget(self.background_brush_size_slider)

        # Мягкость края кисти.
        self.background_brush_softness_label = QLabel(
            "Мягкость кисти: 50%"
        )
        brush_layout.addWidget(
            self.background_brush_softness_label
        )

        self.background_brush_softness_slider = QSlider(
            Qt.Orientation.Horizontal
        )
        self.background_brush_softness_slider.setRange(0, 100)
        self.background_brush_softness_slider.setValue(50)
        self.background_brush_softness_slider.valueChanged.connect(
            self.update_background_brush_settings
        )
        brush_layout.addWidget(
            self.background_brush_softness_slider
        )

        background_layout.addWidget(brush_group)        

        # Э5: разделы обработки. Фон сохраняет все существующие контролы,
        # перенесённые во вкладку «Фон»; остальные разделы — проявка, ретушь,
        # пластика, одежда. Подтверждённые рецепты и геометрия принадлежат документу.
        self.processing_controller = ProcessingController()
        self.processing_controller.setParent(self)
        self.clothing_catalog = ClothingCatalog()
        self.processing_section = ProcessingSection(
            self.processing_controller, catalog=self.clothing_catalog)
        processing_layout.addWidget(self.processing_section, 1)
        background_group.setParent(self.processing_section.background_container)
        self.processing_section.background_layout.addWidget(background_group)
        self.processing_section.background_placeholder.hide()
        self.processing_section.preview_ready.connect(self._show_processing_preview)
        self.processing_section.interactive_preview_ready.connect(
            self._show_interactive_processing_preview
        )
        self.processing_section.clothing_changed.connect(self._on_clothing_changed)
        self.processing_controller.committed.connect(self._on_processing_committed)
        self.processing_controller.warp_error.connect(self._show_warp_error)
        # Контур кисти должен появляться/исчезать синхронно с включением
        # инструмента, сменой слоя и изменением размера/мягкости кисти.
        self.processing_controller.state_changed.connect(
            self._update_processing_brush_cursor
        )
        for spin in (
            self.processing_section.eraser_radius,
            self.processing_section.eraser_softness,
            self.processing_section.warp_radius,
            self.processing_section.retouch_radius,
            self.processing_section.retouch_strength,
        ):
            spin.valueChanged.connect(self._update_processing_brush_cursor)
        # Смена раздела завершает незавершённый мазок фон-кисти и выключает её,
        # чтобы в остальных разделах мышь выбирала и перемещала слои.
        self.processing_section.tabs.currentChanged.connect(
            self._on_processing_tab_changed
        )
        self._processing_preview_active = False
        # Полноценный выбор, перемещение, масштабирование и поворот слоёв мышью,
        # а также маршрутизация активных кистей пластики/ретуши.
        self.layer_manipulator = CanvasLayerManipulator(
            self.photo_view,
            self.processing_controller,
            stroke_handler=self._processing_stroke_event,
            on_layer_picked=self._on_canvas_layer_picked,
        )
        self.photo_view.layer_overlay_provider = self.layer_manipulator.paint_overlay
        self.photo_view.installEventFilter(self.layer_manipulator)

        # Единая история документа: панель «История» доступна во всех
        # разделах и не имеет собственных стеков — только DocumentHistory.
        # Панель истории импортируется здесь же: модуль не зависит от
        # главного окна и не создаёт цикла импортов при старте.
        from history_panel import HistoryPanel

        self.history_panel = HistoryPanel(self.processing_controller)
        self.history_dock = QDockWidget("История", self)
        self.history_dock.setObjectName("history_dock")
        self.history_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.history_dock.setWidget(self.history_panel)
        self.history_dock.setMinimumWidth(240)

        self.processing_dock = QDockWidget("Обработка", self)
        self.processing_dock.setObjectName("processing_dock")
        self.processing_dock.setAllowedAreas(
            Qt.DockWidgetArea.AllDockWidgetAreas
        )

        # Устанавливаем начальные настройки предпросмотра кисти.
        self.update_background_brush_settings()

        # Внешняя прокрутка сохраняет доступность элементов и на небольшом окне.
        self.processing_scroll = _ProcessingScrollArea(self.processing_section)
        self.processing_scroll.setWidgetResizable(True)
        self.processing_scroll.setMinimumWidth(360)
        self.processing_scroll.setWidget(self.processing_panel)
        self.processing_dock.setWidget(self.processing_scroll)
        self.processing_dock.setMinimumWidth(360)

        self.addDockWidget(
            Qt.DockWidgetArea.RightDockWidgetArea,
            self.processing_dock
        )
        # Both panels remain available as tabs, while the active tool gets
        # the full vertical space instead of squeezing the brush controls.
        self.tabifyDockWidget(self.format_dock, self.processing_dock)
        self.addDockWidget(
            Qt.DockWidgetArea.RightDockWidgetArea, self.history_dock
        )
        self.tabifyDockWidget(self.processing_dock, self.history_dock)
        self.processing_dock.hide()

        self.print_panel = PrintLayoutPanel(self.print_preview)
        self.print_panel.source_paths_provider = lambda: (
            self.photo_document.source_path if self.photo_document else None,
            getattr(self, "current_photo_path", None),
        )
        self.print_panel.template_photo_loader = self._apply_print_template_photo
        self.print_panel.photoFormatRequested.connect(self.choose_print_photo_format)
        self.print_panel.sizeRequested.connect(self.choose_print_photo_size)
        self.print_panel.saveRequested.connect(self.save_print_sheet)
        self.print_panel.printRequested.connect(self.print_sheet)
        self.print_panel.printBlocksRequested.connect(self.print_selected_blocks)
        print_scroll = QScrollArea()
        print_scroll.setWidgetResizable(True)
        print_scroll.setWidget(self.print_panel)
        # Действия доступны и при небольшой высоте окна; прокручиваются настройки.
        for button in (self.print_panel.print_button, self.print_panel.print_blocks_button,
                       self.print_panel.save_button):
            self.print_panel.layout().removeWidget(button)
        print_container = QWidget()
        print_container_layout = QVBoxLayout(print_container)
        print_container_layout.setContentsMargins(0, 0, 0, 0)
        print_container_layout.addWidget(print_scroll, 1)
        print_actions = QHBoxLayout()
        print_actions.addWidget(self.print_panel.print_button)
        print_actions.addWidget(self.print_panel.print_blocks_button)
        print_container_layout.addLayout(print_actions)
        print_container_layout.addWidget(self.print_panel.save_button)
        self.print_dock = QDockWidget("Печатный лист", self)
        self.print_dock.setObjectName("print_dock")
        self.print_dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable |
            QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )
        self.print_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.print_dock.setWidget(print_container)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.print_dock)
        self.print_dock.hide()

        for dock, icon_name in ((self.files_dock, "folder"), (self.format_dock, "sheet"),
                                (self.markup_dock, "markup"), (self.processing_dock, "processing")):
            dock_action = dock.toggleViewAction()
            self._icon_actions.append((dock_action, icon_name))
            self.view_menu.addAction(dock_action)
        self.statusBar().showMessage("Готово")
        # -------------------------------------------------
        # ГОРЯЧИЕ КЛАВИШИ ДЛЯ РАБОТЫ С ФОТОГРАФИЯМИ
        # -------------------------------------------------

        # Ctrl+C — копировать выбранные фотографии.
        self.shortcut_copy = QShortcut(
            QKeySequence("Ctrl+C"), self
        )
        self.shortcut_copy.activated.connect(
            lambda: self.copy_selected_photos()
            if self.photo_grid_has_focus() else None
        )

        # Ctrl+X — вырезать выбранные фотографии.
        self.shortcut_cut = QShortcut(
            QKeySequence("Ctrl+X"), self
        )
        self.shortcut_cut.activated.connect(
            lambda: self.cut_selected_photos()
            if self.photo_grid_has_focus() else None
        )

        # Ctrl+V — вставить фотографии в текущую папку.
        self.shortcut_paste = QShortcut(
            QKeySequence("Ctrl+V"), self
        )
        self.shortcut_paste.activated.connect(
            lambda: self.paste_photos()
            if self.photo_grid_has_focus() else None
        )

        # Delete — удалить выбранные фотографии.
        self.shortcut_delete = QShortcut(
            QKeySequence("Delete"), self
        )
        self.shortcut_delete.activated.connect(
            lambda: self.delete_selected_photos()
            if self.photo_grid_has_focus() else None
        )

        # F2 — переименовать выбранную фотографию.
        # Сочетание работает, когда фокус находится в сетке фотографий.
        self.shortcut_rename = QShortcut(
            QKeySequence("F2"), self.files_list
        )
        self.shortcut_rename.setContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self.shortcut_rename.activated.connect(
            self.rename_selected_photo
        )

        # -------------------------------------------------
        # ЕДИНАЯ ИСТОРИЯ ДОКУМЕНТА: Ctrl+Z / Ctrl+Shift+Z
        # -------------------------------------------------
        # Одна история на документ, без отдельных стеков фона/ретуши.
        # В полях ввода сочетания не перехватываются (шорткаты окна с
        # WidgetWithChildren и проверкой фокуса), чтобы не мешать правке
        # текста: при активном редактировании работает стандартная отмена.
        self.shortcut_undo = QShortcut(QKeySequence("Ctrl+Z"), self)
        self.shortcut_undo.setContext(Qt.ShortcutContext.WindowShortcut)
        self.shortcut_undo.activated.connect(self.undo_document_action)
        self.shortcut_redo = QShortcut(QKeySequence("Ctrl+Shift+Z"), self)
        self.shortcut_redo.setContext(Qt.ShortcutContext.WindowShortcut)
        self.shortcut_redo.activated.connect(self.redo_document_action)
        # Ctrl+H — скрыть/показать служебные элементы (ориентиры, маркеры,
        # рамки, направляющие, подписи, контур кисти). В полях ввода не
        # перехватывается: там сочетание может быть занято редактором.
        # Основной путь — eventFilter (физическая клавиша, работает и в
        # русской раскладке); QShortcut оставлен как запасной для меню.
        self.shortcut_service_elements = QShortcut(QKeySequence("Ctrl+H"), self)
        self.shortcut_service_elements.setContext(
            Qt.ShortcutContext.WindowShortcut)
        self.shortcut_service_elements.activated.connect(
            self.toggle_service_elements)

    # ---- единая история документа ---------------------------------------
    @staticmethod
    def _editing_text_widget():
        """Вернуть виджет, если пользователь сейчас редактирует текст.

        Горячие клавиши истории не должны перехватываться в полях ввода:
        там Ctrl+Z обязан отменять ввод символов, а необратимо менять
        документ. Проверяются и поля окна, и всплывающие редакторы.
        """
        app = QApplication.instance()
        if app is None:
            return None
        widget = app.focusWidget()
        while widget is not None:
            if widget.inherits("QLineEdit") or widget.inherits("QAbstractSpinBox") \
                    or widget.inherits("QTextEdit") or widget.inherits("QPlainTextEdit") \
                    or widget.inherits("QComboBox"):
                if getattr(widget, "isReadOnly", lambda: False)() is False:
                    return widget
            widget = widget.parentWidget()
        return None

    def _brush_history_available(self):
        """Нужно ли проводить отмену через очередь кистей."""
        return (getattr(self, "background_mask_edit", None) is not None
                and getattr(self, "photo_document", None) is not None
                and not getattr(self, "_brush_closed", True))

    def _sync_editor_after_history(self):
        """После отмены/повтора привести кистевой редактор к документу."""
        if getattr(self, "background_mask_edit", None) is None:
            return
        document = getattr(self, "photo_document", None)
        if document is None:
            return
        try:
            layer = document.get_layer("working-image")
        except (KeyError, ValueError):
            return
        if not getattr(self, "_background_mask_layer_written", False):
            # Маска выведена из изображения (удаление/замена фона), а не
            # хранится в слое: её восстанавливает обновление композиции.
            return
        mask = layer.mask
        if (mask.height(), mask.width()) != self.background_mask_edit.shape:
            return
        pixels = np.frombuffer(mask.bits(), dtype=np.uint8,
                               count=mask.sizeInBytes())
        rows = pixels.reshape(mask.height(), mask.bytesPerLine())
        gray = rows[:, :mask.width()]
        # Если маска слоя совпадает с актуальной производной (растушёванной)
        # маской, исходная редактируемая маска не менялась — нельзя
        # перезаписывать её растушёванными значениями.
        derived = self.background_feathered_mask
        if derived is not None and derived.shape == gray.shape:
            if np.array_equal(gray, derived):
                return
            # Внешний шаг (например, вкладка «Резинка») изменил часть маски слоя:
            # переносим в исходную маску только реально изменённые пиксели, не
            # перезаписывая нетронутые растушёванные края.
            changed = gray != derived
            updated_raw = self.background_mask_edit.copy()
            updated_raw[changed] = gray[changed]
            self._apply_history_mask_entry(updated_raw, reset_history=False)
            return
        if np.array_equal(gray, self.background_mask_edit):
            return
        self._apply_history_mask_entry(gray.copy(), reset_history=False)

    # ---- этап 7: восстановление несохранённой сессии -------------------
    def _recovery_is_active(self) -> bool:
        """Снимок имеет смысл при зафиксированной композиции или изменённой обработке."""
        if getattr(self, "_recovery_restoring", False):
            return False
        document = getattr(self, "photo_document", None)
        if document is None or not self.view_stack or \
                self.view_stack.currentWidget() is not self.photo_view:
            return False
        if bool(getattr(self.photo_view, "composition_locked", False)):
            return True
        controller = getattr(self, "processing_controller", None)
        if controller is not None and (
            controller.has_pending() or controller.history().can_undo()
        ):
            return True
        return document.revision > 0 or self._has_unsaved_processing()

    def _schedule_recovery_snapshot(self, force: bool = False):
        """Автосохранение после значащего изменения (с троттлингом).

        Не пишет на каждый штрих: снимок делается не чаще раза в 20 секунд,
        а ``force`` используется при закрытии окна. Обычные снимки кодируются
        и записываются в фоновом потоке, не блокируя интерфейс.
        """
        if not self._recovery_is_active():
            return
        if not self._recovery_throttle.should_save(force=force):
            return
        self._write_recovery_snapshot(sync=bool(force))

    def _serialize_background_editor_state(self, target_doc, *, encode_raw_mask: bool):
        """Собрать метаданные редактора фона для проекта/снимка восстановления."""
        use_live = (
            self.photo_document is target_doc
            and (
                target_doc is not self.processing_document
                or self._canvas_view_kind == "processing"
                or self._processing_session is None
                or self._processing_session.get("document") is not target_doc
            )
        )
        session = self._processing_session if not use_live else None
        if session is not None and session.get("document") is target_doc:
            raw_mask = session.get("background_mask_edit")
            border = int(session.get("background_border_value", 0))
            repl_color = session.get("background_replacement_color")
            src_color = session.get("background_color")
        else:
            raw_mask = self.background_mask_edit if self.photo_document is target_doc else None
            border = (
                int(self.background_border_slider.value())
                if hasattr(self, "background_border_slider") and self.photo_document is target_doc
                else 0
            )
            repl_color = getattr(self, "background_replacement_color", None)
            src_color = getattr(self, "background_color", None)

        bg_meta = {"has_mask": raw_mask is not None, "border": max(0, min(100, border))}
        if isinstance(repl_color, QColor) and repl_color.isValid():
            bg_meta["replacement_color"] = repl_color.name(QColor.NameFormat.HexArgb)
        else:
            try:
                bg_layer = target_doc.get_layer("background-fill")
                if not bg_layer._image.isNull():
                    c = bg_layer._image.pixelColor(0, 0)
                    if c.isValid():
                        bg_meta["replacement_color"] = c.name(QColor.NameFormat.HexArgb)
            except (KeyError, ValueError):
                pass
        if isinstance(src_color, QColor) and src_color.isValid():
            bg_meta["source_color"] = src_color.name(QColor.NameFormat.HexArgb)

        deferred_raw = None
        if raw_mask is not None and bg_meta["border"] > 0:
            raw_qimg = self._grayscale_qimage_from_array(raw_mask)
            if encode_raw_mask:
                bg_meta["raw_mask_png"] = recovery._encode_image(raw_qimg, fast=True).hex()
            else:
                deferred_raw = raw_qimg
        return bg_meta, deferred_raw

    def _restore_background_editor_state_from_document(self, document):
        """Восстановить исходник, редактируемую маску и цвет фона из документа.

        Не создаёт фиктивную маску и не запускает удаление фона автоматически:
        редактируемая маска подключается только если она реально сохранена или
        в слое ``working-image`` уже есть прозрачность.
        """
        meta = document.metadata or {}
        bg_meta = meta.get("background_editor")
        if not isinstance(bg_meta, dict):
            bg_meta = {}

        # 1. Текущий цвет заливки фона.
        restored_repl = None
        repl_name = bg_meta.get("replacement_color")
        if isinstance(repl_name, str) and repl_name:
            candidate = QColor(repl_name)
            if candidate.isValid():
                restored_repl = candidate
        if restored_repl is None:
            try:
                bg_layer = document.get_layer("background-fill")
                if not bg_layer._image.isNull():
                    candidate = bg_layer._image.pixelColor(0, 0)
                    if candidate.isValid():
                        restored_repl = candidate
            except (KeyError, ValueError):
                pass
        if restored_repl is not None:
            self.background_replacement_color = restored_repl
            self._update_background_replacement_color_controls()

        src_name = bg_meta.get("source_color")
        if isinstance(src_name, str) and src_name:
            candidate = QColor(src_name)
            if candidate.isValid():
                self.background_color = candidate

        # 2. Исходное изображение и редактируемая маска (если маска реально есть).
        try:
            working = document.get_layer("working-image")
        except (KeyError, ValueError):
            self.background_source_pixmap = None
            self.photo_view.background_mask = None
            self._set_background_mask_edit(None)
            return

        gray_qimg = working._mask.convertToFormat(QImage.Format.Format_Grayscale8)
        if gray_qimg.isNull() or gray_qimg.width() <= 0 or gray_qimg.height() <= 0:
            self.background_source_pixmap = None
            self.photo_view.background_mask = None
            self._set_background_mask_edit(None)
            return
        rows = np.frombuffer(
            gray_qimg.constBits(), dtype=np.uint8, count=gray_qimg.sizeInBytes()
        ).reshape(gray_qimg.height(), gray_qimg.bytesPerLine())
        layer_mask = rows[:, :gray_qimg.width()].copy()

        raw_mask = None
        restored_border = 0
        raw_hex = bg_meta.get("raw_mask_png")
        if isinstance(raw_hex, str) and raw_hex:
            try:
                raw_img = QImage.fromData(bytes.fromhex(raw_hex), "PNG")
                if not raw_img.isNull():
                    raw_gray = raw_img.convertToFormat(QImage.Format.Format_Grayscale8)
                    if (raw_gray.height(), raw_gray.width()) == layer_mask.shape:
                        r_rows = np.frombuffer(
                            raw_gray.constBits(), dtype=np.uint8, count=raw_gray.sizeInBytes()
                        ).reshape(raw_gray.height(), raw_gray.bytesPerLine())
                        raw_mask = r_rows[:, :raw_gray.width()].copy()
                        restored_border = max(0, min(100, int(bg_meta.get("border", 0))))
            except (ValueError, TypeError):
                raw_mask = None
                restored_border = 0

        has_real_mask = (
            raw_mask is not None
            or bool(bg_meta.get("has_mask", False))
            or bool(np.any(layer_mask < 255))
        )
        if not has_real_mask:
            self.background_source_pixmap = None
            self.photo_view.background_mask = None
            self._set_background_mask_edit(None)
            return

        self.background_source_pixmap = QPixmap.fromImage(working._image)
        self._set_background_mask_edit(raw_mask if raw_mask is not None else layer_mask)
        if hasattr(self, "background_border_slider"):
            self.background_border_slider.blockSignals(True)
            self.background_border_slider.setValue(restored_border)
            self.background_border_slider.blockSignals(False)
            if hasattr(self, "background_border_label"):
                self.background_border_label.setText(f"Граница: {restored_border}%")
            self._background_border_history_value = restored_border
        if raw_mask is not None and restored_border > 0:
            self.background_feathered_mask = self._get_background_feathered_mask()
        else:
            # Для старых проектов без отдельной сырой маски сохраняем точную
            # маску слоя и border=0, чтобы не размывать край повторно.
            self.background_feathered_mask = layer_mask.copy()
        self.photo_view.set_editor_background_mask(self.background_feathered_mask.copy())
        self._background_mask_layer_written = True

    def _project_snapshot_target(self, *, commit_pending: bool = False, encode_raw_mask: bool = True):
        """Выбрать документ и метаданные активного слоя для проекта/автосохранения."""
        controller = getattr(self, "processing_controller", None)
        if self.photo_view.composition_locked and self._has_post_lock_edits():
            doc = self.composition_document or self.photo_document
            if doc is None:
                return None, None, "develop"
            active_layer = controller.active_layer() if controller is not None else None
            section = controller.active_section() if controller is not None else "develop"
            bg_meta, deferred_raw = self._serialize_background_editor_state(
                doc, encode_raw_mask=encode_raw_mask
            )
            metadata = copy.deepcopy(doc.metadata or {})
            metadata["background_editor"] = bg_meta
            wrapped = _ProjectDocumentView(
                doc,
                composition_rect=doc.composition_rect,
                metadata=metadata,
                deferred_bg_raw_mask=deferred_raw,
            )
            return wrapped, active_layer, section

        proc_doc = self.processing_document
        if proc_doc is None:
            doc = self.photo_document
            if doc is None:
                return None, None, "develop"
            active_layer = controller.active_layer() if controller is not None else None
            section = controller.active_section() if controller is not None else "develop"
            bg_meta, deferred_raw = self._serialize_background_editor_state(
                doc, encode_raw_mask=encode_raw_mask
            )
            metadata = copy.deepcopy(doc.metadata or {})
            metadata["background_editor"] = bg_meta
            wrapped = _ProjectDocumentView(
                doc,
                composition_rect=doc.composition_rect,
                metadata=metadata,
                deferred_bg_raw_mask=deferred_raw,
            )
            return wrapped, active_layer, section

        if (
            commit_pending
            and controller is not None
            and controller.document() is proc_doc
            and controller.has_pending()
        ):
            controller.accept_pending_as_history()

        is_locked = bool(getattr(self.photo_view, "composition_locked", False))
        locked_snap = self._locked_markup_snapshot if is_locked else None
        markup_state = self._serialize_markup_state()
        if locked_snap is not None:
            crop_rect = QRectF(locked_snap["crop_rect"])
            export_format = copy.deepcopy(locked_snap.get("export_format"))
        else:
            crop_rect = QRectF(self.photo_view.crop_rect)
            export_format = copy.deepcopy(self.format_combo.currentData())
        metadata = copy.deepcopy(proc_doc.metadata or {})
        metadata["workflow_version"] = 2
        metadata["composition_locked"] = is_locked
        metadata["export_format"] = export_format
        metadata["markup_state"] = markup_state
        bg_meta, deferred_raw = self._serialize_background_editor_state(
            proc_doc, encode_raw_mask=encode_raw_mask
        )
        metadata["background_editor"] = bg_meta
        snapshot_doc = _ProjectDocumentView(
            proc_doc,
            composition_rect=crop_rect,
            metadata=metadata,
            deferred_bg_raw_mask=deferred_raw,
        )
        if controller is not None and controller.document() is proc_doc:
            active_layer = controller.active_layer()
            section = controller.active_section()
        elif self._processing_session is not None:
            ctrl_state = self._processing_session.get("controller") or {}
            active_layer = ctrl_state.get("active_layer")
            section = ctrl_state.get("active_section", "develop")
        else:
            active_layer = None
            section = "develop"
        return snapshot_doc, active_layer, section

    def _write_recovery_snapshot(self, *, sync: bool = False):
        document, active_layer, section = self._project_snapshot_target(
            commit_pending=False, encode_raw_mask=False
        )
        if document is None:
            return
        try:
            snapshot_input = recovery.capture_snapshot_input(
                document,
                source_path=getattr(self, "current_photo_path", None),
                active_layer=active_layer,
                section=section,
            )
        except (OSError, ValueError, RuntimeError):
            self.diagnostics.event("recovery.write_failed")
            return
        target_dir = Path(self.recovery_dir)
        diag = self.diagnostics
        on_done = lambda count: diag.event("recovery.snapshot", bytes=count)
        on_error = lambda _err: diag.event("recovery.write_failed")
        writer = getattr(self, "_recovery_writer", None)
        if writer is None:
            try:
                payload = recovery.serialize_snapshot_input(snapshot_input, fast=True)
                recovery.write_snapshot(target_dir, payload)
                on_done(len(payload["layers"]))
            except (OSError, ValueError, RuntimeError) as err:
                on_error(err)
            return
        if sync:
            writer.write_sync(target_dir, snapshot_input, on_done=on_done, on_error=on_error)
        else:
            writer.submit(target_dir, snapshot_input, on_done=on_done, on_error=on_error)

    def wait_for_recovery_snapshot(self, timeout: float = 30.0) -> bool:
        """Дождаться завершения фоновой записи recovery-снимка."""
        writer = getattr(self, "_recovery_writer", None)
        if writer is None:
            return True
        return writer.flush(timeout=timeout)

    def _clear_recovery_snapshot(self):
        writer = getattr(self, "_recovery_writer", None)
        if writer is not None:
            writer.clear(self.recovery_dir)
        else:
            recovery.remove_snapshot(self.recovery_dir)
        self._recovery_throttle.reset()

    # ---- этап 8: сохранение и переоткрытие проекта ---------------------
    def _project_payload(self):
        """Текущий документ в формате проекта (или None)."""
        document, active_layer, section = self._project_snapshot_target(commit_pending=True)
        if document is None:
            QMessageBox.warning(
                self, "Проект",
                "Сначала откройте фотографию.")
            return None
        return recovery.dump_project(
            document,
            source_path=getattr(self, "current_photo_path", None),
            active_layer=active_layer,
            section=section,
        )

    def save_project(self):
        """Ctrl+S: сохранить проект со всеми слоями, рецептами и разметкой."""
        self._last_project_save_succeeded = False
        document, active_layer, section = self._project_snapshot_target(commit_pending=True)
        if document is None:
            QMessageBox.warning(
                self, "Проект",
                "Сначала откройте фотографию.")
            return
        source_path = getattr(self, "current_photo_path", None)
        source = source_path or "проект"
        suggested = str(Path(source).with_suffix(".pstudio"))
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить проект", suggested, PROJECT_FILTER)
        if not path:
            return
        lower = path.lower()
        if not lower.endswith((".psphoto", ".pstudio")):
            path += psphoto.EXTENSION
            lower = path.lower()
        try:
            if lower.endswith(psphoto.EXTENSION):
                # Самодостаточный архив: фото, базы слоёв и маски внутри.
                psphoto.save_psphoto(
                    path, document,
                    source_path=source_path,
                    active_layer=active_layer,
                    section=section,
                )
            else:
                recovery.save_project(
                    path, document,
                    source_path=source_path,
                    active_layer=active_layer,
                    section=section,
                )
        except (OSError, ValueError) as error:
            QMessageBox.critical(
                self, "Не удалось сохранить проект",
                f"{str(error) or type(error).__name__}")
            return
        self._last_project_save_succeeded = True
        if self.processing_document is not None:
            self._last_exported_processing_state = (
                self.processing_document.document_id,
                self.processing_document.revision,
            )
        if self.composition_document is not None:
            self._last_exported_doc_state = (
                self.composition_document.document_id,
                self.composition_document.revision,
            )
        self._recovery_throttle.reset()
        # Результат сохранён в проект: сессия считается сохранённой.
        self._clear_recovery_snapshot()
        self.statusBar().showMessage(f"Проект сохранён: {path}")

    def open_project(self):
        """Ctrl+Shift+O: открыть проект и продолжить обработку."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Открыть проект", "", PROJECT_FILTER)
        if not path:
            return
        if path.lower().endswith(psphoto.EXTENSION):
            try:
                payload = psphoto.read_psphoto(path)
            except (OSError, ValueError, zipfile.BadZipFile) as error:
                QMessageBox.warning(
                    self, "Проект",
                    f"Не удалось открыть проект:\n{error}")
                return
        else:
            payload = recovery.open_project(path)
            if payload is None:
                QMessageBox.warning(
                    self, "Проект",
                    "Файл не является проектом PhotoStudio или повреждён.")
                return
        if self.photo_document is not None or self.processing_document is not None:
            if not self._confirm_discard_processing(
                "Открыть проект",
                "Текущая обработка будет закрыта. Продолжить открытие проекта?",
            ):
                return
        # Архив .psphoto собирается в документ отдельным путём (ресурсы
        # лежат отдельными файлами внутри ZIP), JSON-проект — общим.
        if path.lower().endswith(psphoto.EXTENSION):
            try:
                document = psphoto.build_document(payload)
            except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
                QMessageBox.warning(
                    self, "Проект",
                    f"Не удалось собрать проект:\n{error}")
                return
            manifest = payload["manifest"]
            if self._open_restored_document(document, {
                "active_layer": manifest.get("active_layer"),
                "section": manifest.get("section"),
            }):
                self.statusBar().showMessage(f"Проект открыт: {path}", 4000)
            return
        if self._load_document_from_payload(payload):
            self.statusBar().showMessage(f"Проект открыт: {path}", 4000)

    def _maybe_offer_recovery(self):
        """При старте предложить продолжить несохранённую сессию."""
        payload = recovery.read_snapshot(self.recovery_dir)
        if payload is None:
            return
        try:
            description = recovery.describe_snapshot(payload)
            answer = QMessageBox.question(
                self,
                "Восстановить сессию",
                "После прошлого запуска осталась несохранённая обработка:\n"
                f"{description}\n\nПродолжить с места остановки?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
        except RuntimeError:
            return
        if answer != QMessageBox.StandardButton.Yes:
            self._clear_recovery_snapshot()
            return
        self._restore_recovery_snapshot(payload)

    def _restore_recovery_snapshot(self, payload):
        """Продолжить сессию из снимка (см. _load_document_from_payload)."""
        if not self._load_document_from_payload(payload):
            return
        self._recovery_throttle.reset()
        recovery.remove_snapshot(self.recovery_dir)
        self.statusBar().showMessage("Сессия восстановлена", 4000)

    def _load_document_from_payload(self, payload) -> bool:
        """Собрать документ из снимка/проекта и открыть его в окне.

        Документ собирается целиком из payload (базовый кадр и все слои с
        масками и рецептами), поэтому не зависит от текущей разметки и
        выбранного формата. История начинается заново: отменять действия
        прошлого запуска нельзя, но вся обработка на месте.
        Возвращает True при успехе; при ошибке открытые данные не трогаются.
        """
        try:
            snapshot = recovery.decode_snapshot(payload)
            source = snapshot.source_path
            if source and not Path(source).is_file():
                raise ValueError("Исходный файл больше недоступен")
            canvas = QImage.fromData(snapshot.original_png, "PNG")
            if canvas.isNull():
                raise ValueError("Повреждён кадр снимка")
            canvas = canvas.convertToFormat(QImage.Format.Format_RGBA8888)
            layers = [
                PhotoLayer(
                    entry["image"],
                    name=entry["name"],
                    layer_id=entry["layer_id"],
                    mask=entry["mask"],
                    visible=entry["visible"],
                    opacity=entry["opacity"],
                    metadata=entry["metadata"],
                )
                for entry in snapshot.layers
            ]
            canvas_width = getattr(snapshot, "canvas_width", None)
            canvas_height = getattr(snapshot, "canvas_height", None)
            if canvas_width is not None and canvas_height is not None:
                canvas_size = QSize(int(canvas_width), int(canvas_height))
            elif layers:
                canvas_size = layers[0].image.size()
            else:
                canvas_size = QSize(int(canvas.width()), int(canvas.height()))
            if snapshot.composition_rect:
                composition = QRectF(*snapshot.composition_rect)
            else:
                composition = QRectF(
                    0, 0, canvas_size.width(), canvas_size.height()
                )
            # Metadata композиции (формат экспорта и т.п.) берём из снимка.
            metadata = dict(getattr(snapshot, "metadata", None) or {})
            document = PhotoDocument(
                original_image=canvas,
                canvas_size=canvas_size,
                layers=layers,
                composition_rect=composition,
                source_path=source,
                metadata=metadata,
            )
        except (ValueError, KeyError, TypeError) as error:
            self.diagnostics.event("recovery.decode_failed", error=str(error))
            QMessageBox.warning(
                self,
                "Восстановление не удалось",
                "Снимок повреждён или несовместим. Файл снимка оставлен на "
                f"диске для разбора.\n\n{error}",
            )
            return False

        return self._open_restored_document(
            document,
            {"active_layer": snapshot.active_layer, "section": snapshot.section},
        )

    def _open_restored_document(self, document, options) -> bool:
        """Показать уже собранный документ и продолжить с того же места.

        Общий путь для восстановления сессии и для проекта `.psphoto`:
        документ приходит готовым (слои, маски, рецепты), здесь только
        подключаются окно, контроллер и представление.
        Возвращает True при успехе; при ошибке открытые данные не трогаются.
        """
        self._recovery_restoring = True
        try:
            options = options or {}
            canvas = document.original_image
            if canvas.isNull():
                raise ValueError("Повреждён кадр документа")
            canvas = canvas.convertToFormat(QImage.Format.Format_RGBA8888)
            source = document.source_path
            rect = QRectF(document.composition_rect)
            if rect.isEmpty():
                rect = QRectF(
                    0, 0,
                    document.canvas_size.width(),
                    document.canvas_size.height(),
                )
            pixmap = QPixmap.fromImage(canvas)
            rendered = QPixmap.fromImage(self.composite_renderer.render(document))
            if rendered.isNull():
                raise ValueError("Повреждён кадр документа")
            corner_mask = None
            for layer in document.layers:
                role = (layer.metadata or {}).get("role")
                if layer.layer_id == "protected-stamp-corner" or role == "protected-stamp-corner":
                    if layer.mask is not None and not layer.mask.isNull():
                        gray = layer.mask.convertToFormat(QImage.Format.Format_Grayscale8)
                        if not gray.isNull() and gray.width() > 0 and gray.height() > 0:
                            rows = np.frombuffer(
                                gray.constBits(), dtype=np.uint8, count=gray.sizeInBytes()
                            ).reshape(gray.height(), gray.bytesPerLine())
                            corner_mask = rows[:, :gray.width()].copy()
                    break
            self.current_photo_path = source
            self.original_pixmap = pixmap.copy()
            self.background_source_pixmap = None
            self._export_size = None
            self._export_cache = None
            self._forget_print_photo()
            self._processing_view_state = None
            self._markup_view_state = None
            self._last_exported_doc_state = None
            self._last_exported_processing_state = None
            self._processing_session = None
            self._locked_markup_snapshot = None
            self._composition_initial_revision = None
            self._composition_initial_fingerprint = None
            self._composition_source_state = None
            self._combo_format_when_locked = None
            self._editing_processing_while_locked = False
            self._restored_legacy_composition = False
            self._background_mask_layer_written = False
            self._markup_render_cache = None
            self._last_pixmap_layer_fingerprint = None

            meta = document.metadata or {}
            if meta.get("workflow_version") == 2:
                self.current_pixmap = rendered.copy()
                self.working_pixmap = rendered.copy()
                self.background_protected_mask = None
                self.photo_view.set_photo(pixmap)
                markup_state = meta.get("markup_state")
                if isinstance(markup_state, dict):
                    self._apply_serialized_markup_state(markup_state)
                elif not rect.isEmpty():
                    self.photo_view.crop_rect = QRectF(rect)
                self.processing_document = document
                self.photo_document = document
                self._restore_background_editor_state_from_document(document)
                self.processing_controller.load_recovered_document(
                    document,
                    active_layer=options.get("active_layer"),
                    section=options.get("section"),
                )
                was_locked = bool(meta.get("composition_locked", False))
                export_format = meta.get("export_format")
                if was_locked:
                    prepared = self._render_markup_pixmap()
                    crop_rect = QRectF(self.photo_view.crop_rect)
                    if crop_rect.isEmpty() or crop_rect.width() <= 0 or crop_rect.height() <= 0:
                        crop_rect = QRectF(rect)
                    corner_settings = self._capture_corner_settings()
                    comp_doc = self._build_composition_document(
                        prepared,
                        crop_rect,
                        copy.deepcopy(export_format) if isinstance(export_format, dict) else export_format,
                        corner_settings,
                        update_protected_mask=False,
                    )
                    if comp_doc is not None:
                        self.composition_document = comp_doc
                        self._composition_initial_revision = comp_doc.revision
                        self._composition_initial_fingerprint = self._background_document_fingerprint(comp_doc)
                        self._composition_source_state = (document.document_id, document.revision)
                        self._combo_format_when_locked = copy.deepcopy(self.format_combo.currentData())
                        self._locked_markup_snapshot = {
                            "crop_rect": QRectF(crop_rect),
                            "markup_ops": copy.deepcopy(self.photo_view._markup_ops),
                            "export_format": copy.deepcopy(export_format),
                            "corner": copy.deepcopy(corner_settings),
                        }
                        self.markup_state_before_lock = self._snapshot_markup_view_state(prepared)
                        self.photo_view.composition_locked = True
                        self._editing_processing_while_locked = True
                        self._set_markup_controls_enabled(False)
                        if hasattr(self, "unlock_composition_button"):
                            self.unlock_composition_button.setEnabled(True)
                    else:
                        was_locked = False
                if not was_locked:
                    self.composition_document = None
                    self.markup_state_before_lock = None
                    self.photo_view.composition_locked = False
                    self._set_markup_controls_enabled(True)
                    if hasattr(self, "unlock_composition_button"):
                        self.unlock_composition_button.setEnabled(False)
                self._last_pixmap_layer_fingerprint = BrushSession.fingerprint(document)
                self.photo_view.update_photo_pixels(rendered)
                self.photo_view.fit_photo()
                self._canvas_view_kind = "processing"
                self._capture_processing_session(detach_feather=False)
                self.change_mode("processing")
                self.update_file_preview(self.working_pixmap)
                self._refresh_history_panel()
                return True

            self.current_pixmap = rendered.copy()
            self.working_pixmap = rendered.copy()
            self.background_protected_mask = corner_mask
            self.markup_state_before_lock = {
                "pixmap": pixmap.copy(),
                "crop_rect": QRectF(rect),
                "left_eye": None,
                "right_eye": None,
                "head_top": None,
                "chin": None,
                "face_rect": None,
                "rotation_angle": 0.0,
                "markup_ops": [],
                "zoom": 1.0,
                "fit_scale": None,
                "pan_offset": QPointF(0, 0),
                "auto_fit": True,
                "view_metrics": None,
                "crop_ratio_locked": False,
                "margin_fit_applied": False,
                "show_markup_points": True,
                "active_tool": "move",
            }
            self.photo_view.set_photo(pixmap)
            self.photo_view.crop_rect = rect
            self.photo_view.composition_locked = True
            self.processing_document = None
            self.composition_document = document
            self.photo_document = document
            self._restore_background_editor_state_from_document(document)
            self._restored_legacy_composition = True
            self._composition_initial_revision = document.revision
            self._composition_initial_fingerprint = self._background_document_fingerprint(document)
            self._combo_format_when_locked = copy.deepcopy(self.format_combo.currentData())
            self.processing_controller.load_recovered_document(
                document,
                active_layer=options.get("active_layer"),
                section=options.get("section"),
            )
            self._last_pixmap_layer_fingerprint = BrushSession.fingerprint(document)
            self.photo_view.update_photo_pixels(rendered)
            self.photo_view.fit_photo()
            self._canvas_view_kind = "processing"
            self._set_markup_controls_enabled(False)
            if hasattr(self, "unlock_composition_button"):
                self.unlock_composition_button.setEnabled(True)
            self.change_mode("processing")
            self.update_file_preview(self.working_pixmap)
            self._refresh_history_panel()
        except (RuntimeError, ValueError) as error:
            self.diagnostics.event("recovery.restore_failed", error=str(error))
            QMessageBox.warning(
                self,
                "Восстановление не удалось",
                "Не удалось продолжить сессию; открытых изменений не "
                f"затронуто.\n\n{error}",
            )
            return False
        finally:
            self._recovery_restoring = False
        return True

    def _refresh_history_panel(self):
        """Безопасно обновить панель истории (она может быть уже удалена)."""
        panel = getattr(self, "history_panel", None)
        if panel is None:
            return
        try:
            panel.refresh()
        except RuntimeError:
            # C++ объект панели уже удалён — обновлять нечего.
            pass
        # Любой пункт истории — значащее изменение обработки.
        schedule = getattr(self, "_schedule_recovery_snapshot", None)
        if schedule is not None:
            schedule()

    def undo_document_action(self):
        """Ctrl+Z: отменить последнее действие во всей истории документа."""
        if self._editing_text_widget() is not None:
            return
        if getattr(self.photo_view, "markup_enabled", False):
            return
        if self.processing_controller.document() is None:
            return
        # Отмена встаёт в конец очереди мазков, а не обгоняет её: порядок
        # действий пользователя сохраняется даже при быстрых жестах.
        if self._brush_history_available():
            self._queue_history_action(redo=False)
        else:
            self.processing_controller.undo()
            self._sync_editor_after_history()
        self._refresh_history_panel()

    def redo_document_action(self):
        """Ctrl+Shift+Z: повторить отменённое действие истории документа."""
        if self._editing_text_widget() is not None:
            return
        if getattr(self.photo_view, "markup_enabled", False):
            return
        if self.processing_controller.document() is None:
            return
        if self._brush_history_available():
            self._queue_history_action(redo=True)
        else:
            self.processing_controller.redo()
            self._sync_editor_after_history()
        self._refresh_history_panel()

    def toggle_service_elements(self):
        """Ctrl+H: скрыть/показать служебные элементы отображения.

        Инструменты продолжают работать, состояние документа не меняется,
        а служебные элементы никогда не входят в экспорт — скрывается только
        их отрисовка на холсте.
        """
        if self._editing_text_widget() is not None:
            return
        view = getattr(self, "photo_view", None)
        if view is None:
            return
        visible = view.toggle_service_elements()
        # Курсор кисти — тоже служебный элемент: при скрытии он пропадает.
        self._update_processing_brush_cursor()
        self.statusBar().showMessage(
            "Служебные элементы показаны" if visible
            else "Служебные элементы скрыты (Ctrl+H — вернуть)", 2500
        )

    def on_mode_combo_changed(self, text):
        if text == "Разметка":
            self.change_mode("markup")
        elif text == "Обработка":
            self.change_mode("processing")
        elif text == "Раскладка на печатном листе":
            self.change_mode("print")
        else:
            self.change_mode("formats")

    def change_mode(self, mode):
        text_to_mode = {
            "Форматы фотографий": "formats",
            "Обработка": "processing",
            "Разметка": "markup",
            "Раскладка на печатном листе": "print",
        }
        mode_to_text = {value: key for key, value in text_to_mode.items()}
        previous_mode = next(
            (key for key, item in self.mode_actions.items() if item.isChecked()),
            text_to_mode.get(self.mode_combo.currentText(), "formats"),
        )
        fallback_mode = (
            previous_mode
            if previous_mode != mode
            else ("processing" if self.photo_document is not None else "formats")
        )

        if mode in ("print", "markup"):
            self.finish_background_brush()
        if mode != "print":
            # An explicit change of mode cancels a still-pending print request.
            self._brush_deferred_actions.pop("print-layout", None)
        if mode != "markup":
            self._brush_deferred_actions.pop("markup-mode", None)

        if mode == "print" and self._defer_until_brush_finished(
            "print-layout", lambda: self.change_mode("print")
        ):
            if self.mode_combo.currentText() == "Раскладка на печатном листе":
                self.mode_combo.blockSignals(True)
                self.mode_combo.setCurrentText(
                    "Обработка" if self.photo_document is not None else "Форматы фотографий"
                )
                self.mode_combo.blockSignals(False)
            self._sync_mode_actions(text_to_mode[self.mode_combo.currentText()])
            return

        if mode == "markup" and self._defer_until_brush_finished(
            "markup-mode", lambda: self.change_mode("markup")
        ):
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentText(mode_to_text[fallback_mode])
            self.mode_combo.blockSignals(False)
            self._sync_mode_actions(fallback_mode)
            return

        # Повторный вход в разметку после фиксации снимает фиксацию и сохраняет
        # всю выполненную обработку (подтверждение нужно только при правках
        # поверх уже кадрированной копии).
        if mode == "markup" and self.photo_view.composition_locked:
            if not self.unlock_composition():
                self.mode_combo.blockSignals(True)
                self.mode_combo.setCurrentText(mode_to_text[fallback_mode])
                self.mode_combo.blockSignals(False)
                self._sync_mode_actions(fallback_mode)
            return

        if mode == "print" and self._background_border_slider_dragging:
            QMessageBox.warning(
                self, "Печатный лист", "Отпустите ползунок границы фона перед раскладкой."
            )
            mode = "processing" if self.photo_document is not None else "formats"

        if mode == "markup" and self._background_border_slider_dragging:
            QMessageBox.warning(
                self, "Разметка", "Отпустите ползунок границы фона перед переходом к разметке."
            )
            mode = "processing" if self.photo_document is not None else "formats"

        if mode == "print" and self.photo_view.composition_locked and self._editing_processing_while_locked:
            self._sync_output_composition_for_print()

        was_print = self.view_stack.currentWidget() is self.print_preview
        if mode == "print":
            if not was_print:
                self._format_dock_was_visible = not self.format_dock.isHidden()
                self.format_dock.hide()
            self.view_stack.setCurrentWidget(self.print_preview)
            self.print_dock.show()
            self.print_dock.raise_()
        elif was_print:
            self.print_dock.hide()
            self.view_stack.setCurrentWidget(self.photo_view)
            if self._format_dock_was_visible is not None:
                self.format_dock.setVisible(self._format_dock_was_visible)
                self._format_dock_was_visible = None
            expected_print_doc = (
                self.composition_document
                if self.photo_view.composition_locked
                else self.photo_document
            )
            if self._print_document is not expected_print_doc:
                self._forget_print_photo()
                self.print_panel.clear_photo()

        # The markup panel belongs to its own mode; in processing it would
        # otherwise take space from the brush controls. It remains available
        # via the mode and View menu without recreating any of its state.
        self.photo_view.set_markup_enabled(False)
        self.photo_view.set_processing_active(False)
        self.markup_dock.hide()

        if hasattr(self, "processing_dock"):
            self.processing_dock.hide()

        if mode == "markup":
            if self.processing_document is not None and not self.photo_view.composition_locked:
                self._prepare_canvas_for_markup()
            self.markup_dock.show()
            self.photo_view.set_markup_enabled(True)
            self._update_processing_brush_cursor()
            self.statusBar().showMessage(
                "Разметка: выбор формата, настройка рамки и отметок"
            )
            target_text = "Разметка"

        elif mode == "processing":
            if self.photo_view.composition_locked:
                if (
                    self.processing_document is not None
                    and not self._has_post_lock_edits()
                    and not self._editing_processing_while_locked
                ):
                    self._enter_processing_from_locked()
            elif self.processing_document is not None and self._canvas_view_kind == "markup":
                self._prepare_canvas_for_processing()
            if self.photo_document is not None:
                self.photo_view.set_processing_active(True)
            if hasattr(self, "processing_dock"):
                self.processing_dock.show()
                self.processing_dock.raise_()
            self._update_processing_brush_cursor()
            self._update_brush_history_controls()
            self.statusBar().showMessage(
                "Режим обработки фотографий"
            )
            target_text = "Обработка"

        elif mode == "print":
            self._update_processing_brush_cursor()
            self._enter_print_layout()
            self.statusBar().showMessage("Раскладка на печатном листе")
            target_text = "Раскладка на печатном листе"

        else:
            self._update_processing_brush_cursor()
            self.statusBar().showMessage(
                "Режим выбора форматов"
            )
            target_text = "Форматы фотографий"

        # Синхронизируем верхний переключатель с текущим режимом.
        if self.mode_combo.currentText() != target_text:
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentText(target_text)
            self.mode_combo.blockSignals(False)
        self._sync_mode_actions(mode)

    def choose_background_color(self):
        # Запускаем глобальную пипетку, которая позволяет выбрать
        # цвет не только в PhotoStudio, но и в любом месте экрана.
        self.screen_color_picker = ScreenColorPicker()

        # Передаём выбранный цвет в метод сохранения.
        self.screen_color_picker.colorSelected.connect(
            self.set_background_color
        )

        # Показываем пипетку поверх остальных окон.
        self.screen_color_picker.start_picker()

    def _refresh_document_from_processing_result(
        self, result_pixmap, *, layers_already_rendered=False
    ):
        """Sync a legacy tool result into the transitional document layer."""
        if self.photo_document is None:
            return result_pixmap

        layer_ids = {
            layer.layer_id for layer in self.photo_document.layers
        }
        if {"background-fill", "working-image"}.issubset(layer_ids):
            # create_background_replacement_pixmap has already rendered this
            # exact unchanged document. Other callers retain the old behavior.
            if layers_already_rendered:
                return result_pixmap
            return QPixmap.fromImage(
                self.composite_renderer.render(self.photo_document)
            )

        self.photo_document.replace_layer_image(
            "working-image", result_pixmap.toImage()
        )
        rendered = self.composite_renderer.render(self.photo_document)
        return QPixmap.fromImage(rendered)

    def set_background_replacement_color(self, color):
        color = QColor(color)
        self.finish_background_brush()
        if self._defer_until_brush_finished(
            "background-color", lambda color=color: self.set_background_replacement_color(color)
        ):
            return
        self._brush_session = None
        # Сохраняем выбранный цвет нового фона.
        self.background_replacement_color = color
        self._update_background_replacement_color_controls()

        # Если маска уже создана, сразу обновляем фотографию.
        if (
            self.background_mask_edit is not None
            and self.background_source_pixmap is not None
        ):
            if hasattr(self, "background_border_preview_timer"):
                self.background_border_preview_timer.stop()
            result_pixmap = self.create_background_replacement_pixmap()

            if result_pixmap is not None:
                result_pixmap = self._refresh_document_from_processing_result(
                    result_pixmap, layers_already_rendered=True
                )
                result_pixmap = self._sync_controller_after_background_change(
                    result_pixmap
                )
                self.current_pixmap = result_pixmap
                self.working_pixmap = result_pixmap.copy()

                self.photo_view.update_photo_pixels(result_pixmap)
                self.update_file_preview(result_pixmap)

                self.photo_view.set_editor_background_mask(
                    self.background_feathered_mask.copy()
                )
                self.photo_view.update()
        elif self.photo_document is not None:
            # Если слой background-fill уже есть (например, после восстановления
            # проекта или частичного стирания/сдвига слоя), обновляем заливку
            # напрямую без повторного запуска «Удалить фон».
            try:
                bg_layer = self.photo_document.get_layer("background-fill")
            except (KeyError, ValueError):
                bg_layer = None
            if bg_layer is not None and not bg_layer._image.isNull():
                fill_image = QImage(
                    bg_layer._image.width(),
                    bg_layer._image.height(),
                    QImage.Format.Format_RGBA8888,
                )
                fill_image.fill(color)
                self.photo_document.replace_layer_image("background-fill", fill_image)
                self._background_composite_cache = None
                self._markup_render_cache = None
                rendered = self.composite_renderer.render(self.photo_document)
                result_pixmap = QPixmap.fromImage(rendered)
                result_pixmap = self._sync_controller_after_background_change(
                    result_pixmap
                )
                self._last_pixmap_layer_fingerprint = BrushSession.fingerprint(
                    self.photo_document
                )
                self.current_pixmap = result_pixmap
                self.working_pixmap = QPixmap(result_pixmap)
                self.photo_view.update_photo_pixels(result_pixmap)
                self.update_file_preview(result_pixmap)
                self.photo_view.update()

        self.statusBar().showMessage(
            f"Цвет замены фона: "
            f"{self.background_replacement_color.name()}"
        )

    def _update_background_replacement_color_controls(self):
        """Show the active preset and the current custom color sample."""
        color = QColor(
            getattr(self, "background_replacement_color", QColor("#FFFFFF"))
        )

        for preset_color, button in getattr(
            self, "background_replacement_color_buttons", []
        ):
            button.setChecked(color == preset_color)

        if not hasattr(self, "background_replacement_color_button"):
            return

        color_sample = QPixmap(18, 18)
        color_sample.fill(color)
        painter = QPainter(color_sample)
        painter.setPen(QPen(QColor("#666666")))
        painter.drawRect(0, 0, 17, 17)
        painter.end()

        self.background_replacement_color_button.setIcon(
            QIcon(color_sample)
        )
        self.background_replacement_color_button.setIconSize(QSize(18, 18))

    def _brush_work_pending(self):
        active = self._brush_active
        return bool((active is not None and active["generation"] == self._brush_generation)
                    or any(job["generation"] == self._brush_generation for job in self._brush_queue))

    def _invalidate_pending_brush_work(self):
        """Discard old-image tasks; a running worker only owns its own raster."""
        self._brush_generation += 1
        self._brush_queue.clear()
        self._brush_deferred_actions.clear()
        self._brush_session = None
        self._brush_stroke_id = None
        self._brush_undo_stack.clear()
        self._brush_redo_stack.clear()
        self._update_brush_history_controls()

    def _update_brush_history_controls(self):
        """Кнопки ↶/↷ отражают единую историю документа.

        Отдельного стека мазков для пользователя больше нет: доступность
        определяется общей историей, поэтому отменить можно любое действие,
        а не только последний жест кисти.
        """
        if not hasattr(self, "background_undo_button"):
            return
        controller = getattr(self, "processing_controller", None)
        if controller is None or controller.document() is None:
            self.background_undo_button.setEnabled(False)
            self.background_redo_button.setEnabled(False)
            return
        busy = self._brush_stroke_id is not None or self._brush_work_pending()
        history = controller.history()
        self.background_undo_button.setEnabled(bool(history.can_undo() and not busy))
        self.background_redo_button.setEnabled(bool(history.can_redo() and not busy))

    def _disable_brush_history_controls(self):
        self.background_undo_button.setEnabled(False)
        self.background_redo_button.setEnabled(False)

    def _ensure_brush_session(self):
        if self._brush_session is not None:
            if self._brush_session.layer_fingerprint != BrushSession.fingerprint(self.photo_document):
                self._brush_session.refresh_layers(self.photo_document)
            return self._brush_session
        if self.photo_document is None or self.background_mask_edit is None:
            return None
        if not any(layer.layer_id == "working-image" for layer in self.photo_document.layers):
            return None
        if self.background_feathered_mask is None:
            self._get_background_feathered_mask()
        self._brush_session = BrushSession(
            self.background_mask_edit, self.background_protected_mask,
            self.background_mask_feather, self.background_border_slider.value(),
            self.photo_document,
        )
        if (
            self._last_pixmap_layer_fingerprint is not None
            and self._last_pixmap_layer_fingerprint != self._brush_session.layer_fingerprint
        ):
            self._brush_session._force_composite_refresh = True
        return self._brush_session

    def queue_background_brush(self, start_pos, end_pos, brush_type, brush_size, brush_softness):
        """Queue every input segment in order without blocking the Qt event loop."""
        if self.background_mask_edit is None or self.background_source_pixmap is None:
            return
        start = (int(round(start_pos.x())), int(round(start_pos.y()))) if start_pos is not None else None
        end = (int(round(end_pos.x())), int(round(end_pos.y())))
        if start is None and self._brush_stroke_id is not None:
            self.finish_background_brush()
        if self._brush_stroke_id is None:
            self._brush_next_stroke_id += 1
            self._brush_stroke_id = self._brush_next_stroke_id
            # Only touch the controls once per gesture, not on every segment.
            self._disable_brush_history_controls()
        job = self._new_brush_job("brush")
        job.update(start=start, end=end, type=brush_type, size=brush_size,
                   softness=brush_softness, stroke_id=self._brush_stroke_id)
        self._enqueue_brush_job(job)

    def _new_brush_job(self, kind):
        return {"kind": kind, "generation": self._brush_generation,
                "document": self.photo_document, "shape": self.background_mask_edit.shape}

    def _enqueue_brush_job(self, job):
        self._brush_queue.append(job)
        active = int(self._brush_active is not None
                     and self._brush_active["generation"] == self._brush_generation)
        self.statusBar().showMessage(
            f"Кисть: обработка мазков, осталось {len(self._brush_queue) + active}"
        )
        if self._brush_active is None:
            self._start_next_brush_task()

    def finish_background_brush(self):
        """End one mouse gesture after all of its ordered input segments."""
        stroke_id, self._brush_stroke_id = self._brush_stroke_id, None
        if stroke_id is not None and self.background_mask_edit is not None:
            job = self._new_brush_job("finish")
            job["stroke_id"] = stroke_id
            self._enqueue_brush_job(job)

    def undo_background_brush(self, *, redo=False):
        """Queue a document-history undo/redo in strict input order.

        Входная точка совместимости (кнопки раздела «Фон», старые вызовы):
        отмена выполняется через единую историю, но строго в порядке
        очереди мазков, чтобы не обгонять ещё не применённые штрихи.
        """
        if self.background_mask_edit is None or self.photo_document is None:
            return
        self._queue_history_action(redo=redo)

    def _queue_history_action(self, *, redo=False):
        """Выполнить отмену/повтор истории в порядке очереди мазков.

        Очередь мазков и история документа — разные последовательности:
        если поставить отмену сразу, она обгонит ещё не применённые мазки и
        результат станет неопределённым. Поэтому отмена становится заданием
        очереди, а сам документ меняется только когда до неё дошла очередь.
        """
        if self.background_mask_edit is None or self.photo_document is None:
            return False
        self.finish_background_brush()
        self._disable_brush_history_controls()
        job = self._new_brush_job("history")
        job["redo"] = bool(redo)
        self._enqueue_brush_job(job)
        return True

    def _target_history_entry(self, redo: bool):
        controller = getattr(self, "processing_controller", None)
        if controller is None:
            return None
        history = controller.history()
        entries = history.entries()
        position = history.index() if redo else history.index() - 1
        if position < 0 or position >= len(entries):
            return None
        return entries[position]

    def _can_local_brush_history_repaint(self) -> bool:
        document = getattr(self, "photo_document", None)
        controller = getattr(self, "processing_controller", None)
        if (
            document is None
            or controller is None
            or controller.document() is not document
            or controller.has_pending()
            or getattr(controller, "_before_after", False)
            or self.background_mask_edit is None
            or self.current_pixmap.isNull()
            or self.current_pixmap.size() != document.canvas_size
            or getattr(self.photo_view, "markup_enabled", False)
        ):
            return False
        try:
            working = document.get_layer("working-image")
        except (KeyError, ValueError):
            return False
        recipe = working._metadata.get(RECIPE_KEY)
        if recipe and (
            not is_neutral_geometry(recipe.get("geometry"))
            or not is_neutral_warp(recipe.get("warp"))
            or not is_neutral_retouch(recipe.get("retouch"))
        ):
            return False
        if (
            self._last_pixmap_layer_fingerprint is not None
            and self._last_pixmap_layer_fingerprint != BrushSession.fingerprint(document)
        ):
            return False
        return True

    def _apply_background_mask_tiles(self, tiles, *, redo: bool, update_pixmap: bool = False):
        """Применить тайлы исходной маски и локально обновить производную feather-маску."""
        raw = self.background_mask_edit
        document = self.photo_document
        if raw is None or document is None or not tiles:
            return
        height, width = raw.shape
        session = getattr(self, "_brush_session", None)
        for x, y, before, after in tiles:
            patch = after if redo else before
            ph, pw = patch.shape
            raw[y:y + ph, x:x + pw] = patch
            if session is not None and session.mask.shape == raw.shape:
                session.mask[y:y + ph, x:x + pw] = patch
        self.background_mask = raw
        if session is not None:
            session._protection_checked = False

        border = (
            int(self.background_border_slider.value())
            if hasattr(self, "background_border_slider")
            else 0
        )
        if session is not None:
            session.border = border
        protected = self.background_protected_mask
        feather = self.background_mask_feather
        full_rect = (0, 0, width, height)

        if self.background_feathered_mask is None or self.background_feathered_mask.shape != raw.shape:
            if border and not feather.ready:
                feather.prepare(raw, protected)
            self.background_feathered_mask = feather.apply(raw, border, protected)
            regions = [full_rect]
            already_prepared = True
        else:
            regions = _brush_history_regions(tiles)
            already_prepared = False

        painted_any = False
        painter = None
        if update_pixmap:
            painter = QPainter(self.current_pixmap)
            if not painter.isActive():
                painter = None
            else:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        try:
            for rect in regions:
                if already_prepared:
                    dirty = full_rect
                    feathered = self.background_feathered_mask
                else:
                    if feather.ready:
                        feather_dirty = feather.update_region(raw, rect, protected)
                    else:
                        feather.reset()
                        feather_dirty = None
                    if border and feather_dirty is None:
                        feather.prepare(raw, protected)
                        feather_dirty = full_rect
                    dirty = feather_dirty if border else rect
                    dx, dy, dw, dh = dirty
                    if dw <= 0 or dh <= 0:
                        continue
                    feathered = feather.apply_region(raw, border, dirty, protected)
                    self.background_feathered_mask[dy:dy + dh, dx:dx + dw] = feathered
                dx, dy, dw, dh = dirty
                if dw <= 0 or dh <= 0:
                    continue
                document.replace_layer_mask_region(
                    "working-image", QRect(dx, dy, dw, dh), feathered
                )
                if not self.photo_view.has_background_mask():
                    self.photo_view.set_editor_background_mask(
                        self.background_feathered_mask.copy()
                    )
                else:
                    self.photo_view.update_background_mask_region(dirty, feathered)
                if painter is not None:
                    patch_img = self.composite_renderer.render_region(
                        document, QRect(dx, dy, dw, dh)
                    )
                    painter.drawImage(dx, dy, patch_img)
                    painted_any = True
                if dirty == full_rect:
                    break
        finally:
            if painter is not None:
                painter.end()

        self._background_composite_cache = None
        self._markup_render_cache = None
        if painted_any:
            self.working_pixmap = self.current_pixmap
            self.photo_view.update_photo_pixels(self.current_pixmap)
            self._brush_preview_timer.start()

    def _finish_history_job(self, job):
        controller = getattr(self, "processing_controller", None)
        if controller is None or controller.document() is not self.photo_document:
            return
        redo = bool(job.get("redo"))
        entry = self._target_history_entry(redo)
        native = bool(entry is not None and getattr(entry, "is_brush", False))
        is_bg_brush = bool(entry is not None and getattr(entry, "is_background_brush", False))
        if is_bg_brush and self._can_local_brush_history_repaint():
            history = controller.history()
            self._local_brush_history_repaint = True
            controller.begin_local_history_update()
            try:
                moved = history.redo() if redo else history.undo()
            finally:
                controller.end_local_history_update()
                self._local_brush_history_repaint = False
        else:
            moved = controller.redo() if redo else controller.undo()
            if not is_bg_brush:
                self._sync_editor_after_history()
        self._mirror_brush_stack_after_history(redo, moved, native)
        self._update_brush_history_controls()

    def _mirror_brush_stack_after_history(self, redo, moved, native):
        """Держать локальный список мазков в согласии с единой историей.

        Отдельной пользовательской истории мазков нет: источник правды —
        ``DocumentHistory``. Список тайлов остаётся зеркалом применённых
        мазков (для лимита памяти кисти и совместимости с прежними
        сценариями) и обновляется вместе с историей.
        """
        if not moved or not native:
            return
        if redo:
            if self._brush_redo_stack:
                self._brush_undo_stack.append(self._brush_redo_stack.pop())
        else:
            if self._brush_undo_stack:
                self._brush_redo_stack.append(self._brush_undo_stack.pop())

    def _history_entry_is_brush(self, redo):
        """Пункт истории, который сейчас отменится/повторится, — мазок?"""
        controller = getattr(self, "processing_controller", None)
        if controller is None:
            return False
        history = controller.history()
        entries = history.entries()
        position = history.index() if redo else history.index() - 1
        if position < 0 or position >= len(entries):
            return False
        return bool(getattr(entries[position], "is_brush", False))

    @staticmethod
    def _brush_history_bytes(entry):
        return sum(before.nbytes + after.nbytes for _, _, before, after in entry)

    def _trim_brush_history(self):
        total = sum(self._brush_history_bytes(entry) for entry in self._brush_undo_stack)
        # Always retain at least the most recent operation, even if it alone
        # exceeds the cap. Dropping only the oldest gestures bounds memory.
        while total > self._brush_history_limit and len(self._brush_undo_stack) > 1:
            total -= self._brush_history_bytes(self._brush_undo_stack.pop(0))

    def _start_next_brush_task(self, *, report_finished=False):
        if self._brush_active is not None or self._brush_closed:
            return
        while self._brush_queue:
            job = self._brush_queue.popleft()
            if job["generation"] != self._brush_generation:
                continue
            kind = job["kind"]
            if kind == "history":
                # Отмена/повтор истории документа — не работа для потока:
                # к этому моменту все ранее поставленные мазки уже применены
                # (очередь строго последовательна), поэтому операция истории
                # выполняется сразу и в правильном порядке.
                self._brush_active = job
                try:
                    self._finish_history_job(job)
                finally:
                    self._brush_active = None
                continue
            self._brush_active = job
            self.statusBar().showMessage(
                f"Кисть: обработка мазков, осталось {len(self._brush_queue) + 1}"
            )
            try:
                session = self._ensure_brush_session()
                job["session"] = session
                self.brush_thread_pool.start(BrushTask(job, self.brush_signals, session))
            except Exception as exc:
                self._on_brush_task_finished(job, None, f"{type(exc).__name__}: {exc}")
            return
        actions = list(self._brush_deferred_actions.items())
        for key, action in actions:
            def invoke(key=key, action=action):
                # Keep the request cancellable until its posted callback runs.
                # A replacement request with the same key must not run twice.
                if self._brush_deferred_actions.get(key) is not action:
                    return
                del self._brush_deferred_actions[key]
                generation, document, callback = action
                if (not self._brush_closed and generation == self._brush_generation
                        and self.photo_document is document):
                    callback()
            QTimer.singleShot(0, invoke)
        if not actions and report_finished:
            self.statusBar().showMessage("Коррекция маски завершена", 2000)
        self._update_brush_history_controls()

    def _brush_job_is_current(self, job):
        return (not self._brush_closed and job["generation"] == self._brush_generation
                and job["document"] is self.photo_document
                and self.background_mask_edit is not None
                and job["shape"] == self.background_mask_edit.shape)

    def _record_brush_entry(self, job, tiles):
        """Записать завершённый жест кисти в единую историю документа.

        ``tiles`` — список ``(x, y, до, после)`` областей *исходной*
        (нерастушёванной) редактируемой маски. Шаг ``_BackgroundMaskStep``
        записывается без повторного ``redo()``, потому что мазок уже применён
        к маске, слою (с учётом «Границы») и ``current_pixmap`` во время
        обработки патчей — это исключает перезапись растушёванной маски
        жёсткими тайлами и лишний полнокадровый рендер.
        """
        if not tiles:
            return None
        controller = getattr(self, "processing_controller", None)
        document = getattr(self, "photo_document", None)
        if controller is None or document is None:
            return None
        if controller.document() is not document:
            return None
        self._background_mask_layer_written = True
        controller.invalidate_eraser_ceiling("working-image")
        step = _BackgroundMaskStep(self, document.document_id, tiles)
        history = controller.history()
        controller.begin_local_history_update()
        try:
            history.begin("Кисть фона")
            history.record(step)
            entry = history.commit()
        finally:
            controller.end_local_history_update()
        if entry is not None:
            entry.is_brush = True
            entry.is_background_brush = True
        job["history_entry"] = entry
        return entry

    def _apply_history_mask_entry(self, mask_array, *, reset_history=True):
        """Синхронизировать экранную маску с документом после undo/redo.

        История меняет документ напрямую дельтами; кистевой редактор держит
        собственный рабочий массив маски, который обязан отражать то же
        состояние. Полная перерисовка композиции не требуется.
        """
        if self.background_mask_edit is None or mask_array is None:
            return
        if mask_array.shape != self.background_mask_edit.shape:
            return
        self.background_mask_edit[:] = mask_array
        self.background_mask = self.background_mask_edit
        self.background_feathered_mask = None
        self.background_mask_feather.reset()
        if hasattr(self, "_brush_session") and self._brush_session is not None:
            self._brush_session.mask[:] = mask_array
        if reset_history:
            # Внешняя замена маски делает старые тайлы непригодными; при
            # синхронизации после отмены/повтора общая история — источник
            # правды, и зеркало мазков обновляет сама история.
            self._brush_undo_stack.clear()
            self._brush_redo_stack.clear()
        self._update_brush_history_controls()
        feathered = self._get_background_feathered_mask()
        self.photo_view.set_editor_background_mask(feathered.copy())
        self.photo_view.update()

    def _on_brush_task_patch(self, job, patch):
        if self._brush_active is not job or not self._brush_job_is_current(job) or job.get("patch_error"):
            return
        try:
            self._apply_background_brush_patch(patch)
        except Exception as exc:
            job["patch_error"] = f"{type(exc).__name__}: {exc}"

    def _on_brush_task_finished(self, job, result, error):
        if self._brush_active is not job:
            return
        self._brush_active = None
        current = self._brush_job_is_current(job)
        error = error or job.get("patch_error")
        if current and not error:
            try:
                kind = job["kind"]
                if kind == "finish":
                    if result:
                        # Один жест кисти = один пункт единой истории документа.
                        # Дельта — только изменённые области маски (без копий
                        # многомегапиксельного изображения).
                        self._record_brush_entry(job, result)
                        self._brush_undo_stack.append(result)
                        self._brush_redo_stack.clear()
                        self._trim_brush_history()
                    # При наличии незавершённых настроек обработки полный
                    # предпросмотр обновляем один раз после всего жеста.
                    self._flush_background_brush_preview_sync()
                elif kind == "brush" and job.get("session") is None:
                    self._apply_background_brush_footprint(*result, job["type"])
                elif kind == "history":
                    self._finish_history_job(job)
                else:
                    if result is not None:
                        self._apply_background_brush_patch(result)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
        if current and error:
            # Сбой одного мазка не должен молча уничтожать очередь, историю и
            # состояние документа. Откатываем только незавершённый жест,
            # сохраняем сессию и уже накопленную историю, продолжаем очередь.
            failed_stroke = job.get("stroke_id")
            self._brush_stroke_id = None
            self._brush_session = None
            if failed_stroke is not None and self._brush_active is None:
                # Сессия потеряна вместе со своим рабочим массивом: следующий
                # мазок создаст новую из текущей (уже откатанной) маски.
                pass
            try:
                self._flush_background_brush_preview_sync()
            except Exception:
                # Не скрываем исходную ошибку обработки мазка ошибкой предпросмотра.
                pass
            self._update_brush_history_controls()
            self.statusBar().showMessage("Не удалось применить мазок")
            QMessageBox.warning(
                self, "Кисть",
                f"Не удалось применить мазок; он отменён, остальные изменения "
                f"сохранены. Повторите мазок.\n{error}",
            )
            self._start_next_brush_task(report_finished=False)
            return
        self._start_next_brush_task(report_finished=current)

    def _defer_until_brush_finished(self, key, callback):
        if not self._brush_work_pending():
            # A direct request supersedes any callback posted after queue drain.
            self._brush_deferred_actions.pop(key, None)
            return False
        self._brush_deferred_actions[key] = (
            self._brush_generation, self.photo_document, callback
        )
        self.statusBar().showMessage("Дождитесь завершения обработки мазков…")
        return True

    def _apply_background_brush_patch(self, patch):
        """Commit a worker's exact pixels without full-canvas recomposition.

        Патч применяется атомарно: если обновление документа или отрисовка
        не удались, маска, документ и экранный оверлей возвращаются к
        предыдущему достоверному состоянию. Сбой одного патча не должен
        оставлять документ частично изменённым.
        """
        x, y, width, height = patch["rect"]
        region = np.s_[y:y + height, x:x + width]
        document = self.photo_document
        previous_mask = self.background_mask_edit[region].copy()
        if self.background_feathered_mask is None:
            self._get_background_feathered_mask()
        previous_feather = self.background_feathered_mask[region].copy()
        self.background_mask_edit[region] = patch["mask"]
        self.background_mask = self.background_mask_edit
        self.background_feathered_mask[region] = patch["feathered"]
        if not self.photo_view.has_background_mask():
            self.photo_view.set_editor_background_mask(self.background_feathered_mask.copy())
        else:
            self.photo_view.update_background_mask_region(patch["rect"], patch["feathered"])
        try:
            document.replace_layer_mask_region(
                "working-image", QRect(x, y, width, height), patch["feathered"]
            )
            painter = QPainter(self.current_pixmap)
            if not painter.isActive():
                raise RuntimeError("Не удалось обновить фотографию")
            try:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                painter.drawImage(x, y, patch["image"])
            finally:
                painter.end()
        except Exception:
            # Откат уже применённых к маске и документу изменений патча.
            self.background_mask_edit[region] = previous_mask
            if previous_feather is not None:
                self.background_feathered_mask[region] = previous_feather
            if not self.photo_view.has_background_mask():
                self.photo_view.set_editor_background_mask(
                    self.background_feathered_mask.copy()
                )
            else:
                self.photo_view.update_background_mask_region(
                    patch["rect"], previous_feather if previous_feather is not None
                    else previous_mask
                )
            raise
        self._last_pixmap_layer_fingerprint = BrushSession.fingerprint(document)
        self._background_composite_cache = None
        # All three references intentionally share this private, mutable pixmap.
        # The immutable source and document layers remain separate.
        self.working_pixmap = self.current_pixmap
        controller = getattr(self, "processing_controller", None)
        if (
            controller is not None
            and controller.document() is self.photo_document
            and controller.has_pending()
        ):
            # Полный preview дорогой. Отложим его до finish-job этого жеста.
            self._background_brush_preview_sync_pending = True
        else:
            self.photo_view.update_photo_pixels(self.current_pixmap)
            self._brush_preview_timer.start()

    def _flush_background_brush_preview_sync(self):
        """Обновить предпросмотр после жеста, если у контроллера есть pending."""
        if not getattr(self, "_background_brush_preview_sync_pending", False):
            return
        self._background_brush_preview_sync_pending = False
        controller = getattr(self, "processing_controller", None)
        if (
            controller is not None
            and controller.document() is self.photo_document
            and controller.has_pending()
        ):
            controller.sync_from_document(emit_preview=True)
        else:
            self.photo_view.update_photo_pixels(self.current_pixmap)
        self._brush_preview_timer.start()

    def _refresh_brush_side_preview(self):
        if self._brush_work_pending():
            self._brush_preview_timer.start()
        elif not self.current_pixmap.isNull() and not self._brush_closed:
            self.update_file_preview(self.current_pixmap)

    def _set_background_mask_edit(self, mask, changed_rect=None, *, brush_update=False):
        """Set M_edit while keeping the legacy mask name synchronized."""
        if not brush_update:
            active_session = self._brush_active.get("session") if self._brush_active else None
            self._invalidate_pending_brush_work()
            # A stale worker may still own the previous feather cache.
            if active_session is not None and active_session.feather is self.background_mask_feather:
                self.background_mask_feather = MaskFeather(
                    self.background_mask_feather.max_width_fraction
                )
        if mask is None:
            self.background_mask_edit = None
            self.background_mask = None
            self.background_feathered_mask = None
            self.background_mask_feather.reset()
            self._background_composite_cache = None
            if hasattr(self, "background_border_preview_timer"):
                self.background_border_preview_timer.stop()
            if hasattr(self, "background_border_slider"):
                self.background_border_slider.blockSignals(True)
                self.background_border_slider.setValue(0)
                self.background_border_slider.blockSignals(False)
                self.background_border_label.setText("Граница: 0%")
                self._background_border_history_value = 0
            return

        edit_mask = np.ascontiguousarray(np.asarray(mask, dtype=np.uint8))
        # A brush update passes its newly allocated, privately owned array.
        # Other callers retain the original defensive-copy behavior.
        if not brush_update:
            edit_mask = edit_mask.copy()
        if edit_mask.ndim != 2:
            raise ValueError("Background edit mask must be two-dimensional")

        self.background_mask_edit = edit_mask
        self.background_mask = self.background_mask_edit
        self.background_feathered_mask = None
        # Маска редактора синхронизируется с документом только если она была
        # создана как маска слоя (кисти/резинка), а не выведена из пикселей
        # рабочего изображения (удаление фона).
        if not getattr(self, "_background_mask_layer_written", False):
            self._background_mask_layer_written = False

        if changed_rect is not None and self.background_mask_feather.ready:
            self.background_mask_feather.update_region(
                self.background_mask_edit,
                changed_rect,
                self.background_protected_mask,
            )
        else:
            self.background_mask_feather.reset()

    def _get_background_feathered_mask(self):
        """Return a fresh mask derived from M_edit and the slider value."""
        if self.background_mask_edit is None:
            self.background_feathered_mask = None
            return None

        percentage = (
            self.background_border_slider.value()
            if hasattr(self, "background_border_slider")
            else 0
        )
        self.background_feathered_mask = self.background_mask_feather.apply(
            self.background_mask_edit,
            percentage,
            self.background_protected_mask,
        )
        return self.background_feathered_mask

    def on_background_border_changed(self, value):
        """Re-render from M_edit; this does not run color segmentation."""
        self.background_border_label.setText(f"Граница: {int(value)}%")
        if (
            self.background_mask_edit is None
            or self.background_source_pixmap is None
        ):
            return

        if not self._background_border_slider_dragging:
            self.background_border_preview_timer.start()

    def _on_background_border_slider_pressed(self):
        self._background_border_slider_dragging = True
        self.background_border_preview_timer.stop()

    def _on_background_border_slider_released(self):
        self._background_border_slider_dragging = False
        if (
            self.background_mask_edit is not None
            and self.background_source_pixmap is not None
        ):
            self.background_border_preview_timer.start()

    def _refresh_background_border_preview(self):
        """Render the latest slider value once after rapid changes settle."""
        if hasattr(self, "background_border_preview_timer"):
            self.background_border_preview_timer.stop()
        self.finish_background_brush()
        if self._defer_until_brush_finished("background-border", self._refresh_background_border_preview):
            return
        self._brush_session = None
        if (
            self.background_mask_edit is None
            or self.background_source_pixmap is None
        ):
            return

        feathered_mask = self._get_background_feathered_mask()
        if feathered_mask is None:
            return

        result_pixmap = self.create_background_replacement_pixmap(feathered_mask)
        if result_pixmap is None:
            return

        result_pixmap = self._refresh_document_from_processing_result(
            result_pixmap, layers_already_rendered=True
        )
        result_pixmap = self._sync_controller_after_background_change(
            result_pixmap
        )
        self.current_pixmap = result_pixmap
        self.working_pixmap = result_pixmap.copy()
        self.photo_view.update_photo_pixels(result_pixmap)
        self.photo_view.set_editor_background_mask(feathered_mask.copy())
        self.photo_view.update()
        self.update_file_preview(result_pixmap)

        # Изменения бегунка за один жест объединяются в один пункт истории.
        current_border = int(self.background_border_slider.value())
        previous_border = int(getattr(
            self, "_background_border_history_value", current_border
        ))
        if current_border != previous_border:
            self._background_border_history_value = current_border
            if not getattr(self, "_applying_background_border_history", False):
                controller = getattr(self, "processing_controller", None)
                if controller is not None and controller.document() is self.photo_document:
                    if controller.has_pending():
                        controller.accept_pending_as_history()
                    window_ref = weakref.ref(self)
                    document_id = self.photo_document.document_id

                    def apply_border(value):
                        window = window_ref()
                        if (
                            window is not None
                            and window.photo_document is not None
                            and window.photo_document.document_id == document_id
                        ):
                            window._apply_background_border_history(value)

                    step = CallableStep(
                        lambda value=previous_border: apply_border(value),
                        lambda value=current_border: apply_border(value),
                        cost=128,
                    )
                    controller.begin_local_history_update()
                    try:
                        history = controller.history()
                        history.begin("Граница фона")
                        history.record(step)
                        history.commit()
                    finally:
                        controller.end_local_history_update()

    def _apply_background_border_history(self, value):
        """Восстановить значение «Границы» без создания новой записи истории."""
        self._applying_background_border_history = True
        try:
            self.background_border_preview_timer.stop()
            self.background_border_slider.blockSignals(True)
            self.background_border_slider.setValue(int(value))
            self.background_border_slider.blockSignals(False)
            self.background_border_label.setText(f"Граница: {int(value)}%")
            self._refresh_background_border_preview()
            self._background_border_history_value = int(value)
        finally:
            self._applying_background_border_history = False

    def choose_background_replacement_color(self):
        # Запускаем отдельную глобальную пипетку
        # для выбора цвета нового фона.
        self.screen_replacement_color_picker = ScreenColorPicker()

        self.screen_replacement_color_picker.colorSelected.connect(
            self.set_background_replacement_color
        )

        self.screen_replacement_color_picker.start_picker()

    def set_background_color(self, color):
        # Сохраняем цвет, выбранный глобальной пипеткой.
        self.background_color = color

        # Показываем выбранный цвет в строке состояния.
        self.statusBar().showMessage(
            f"Выбран цвет фона: {color.name()}"
        )

    def set_background_brush_type(self, brush_type, enabled):
        if self.photo_view.background_brush_dragging:
            self.finish_background_brush()
            self.photo_view.background_brush_dragging = False
            self.photo_view.background_brush_last_pos = None
        # Включаем или выключаем выбранную кисть.
        self.photo_view.background_brush_enabled = enabled

        if enabled:
            self.photo_view.background_brush_type = brush_type
            controller = getattr(self, "processing_controller", None)
            if controller is not None and controller.active_tool() is not None:
                controller.set_active_tool(None)

        # Одновременно активной может быть только одна кисть.
        self.background_paint_button.setChecked(
            enabled and brush_type == "paint"
        )
        self.background_erase_button.setChecked(
            enabled and brush_type == "erase"
        )

        if enabled:
            self.photo_view.setFocus(Qt.FocusReason.OtherFocusReason)
        self.photo_view.set_space_pan(self.photo_view._space_down)

    def update_background_brush_settings(self, value=None):
        # Получаем текущие настройки кисти из ползунков.
        size = self.background_brush_size_slider.value()
        softness = self.background_brush_softness_slider.value()

        self.background_brush_size_label.setText(
            f"Размер кисти: {size}"
        )

        self.background_brush_softness_label.setText(
            f"Мягкость кисти: {softness}%"
        )

        # Передаём настройки в рабочую область фотографии.
        self.photo_view.background_brush_size = size
        self.photo_view.background_brush_softness = softness
        # Repaint the outline immediately, including when changed by keyboard.
        self.photo_view.update()

        # Обновляем окно предпросмотра.
        self.update_background_brush_preview()

    def update_background_brush_preview(self):
        # Создаём изображение для окна предпросмотра.
        preview = QPixmap(180, 100)
        preview.fill(QColor("#303030"))

        painter = QPainter(preview)
        painter.setRenderHint(
            QPainter.RenderHint.Antialiasing
        )

        size = self.background_brush_size_slider.value()
        softness = self.background_brush_softness_slider.value()

        # Переводим размер кисти в размер круга предпросмотра.
        radius = max(3, min(42, size * 0.4))

        center_x = 90
        center_y = 50

        # Рисуем мягкий край несколькими полупрозрачными кругами.
        inner_radius = radius * (1 - softness / 100 * 0.65)

        for step in range(20, 0, -1):
            factor = step / 20
            current_radius = inner_radius + (
                radius - inner_radius
            ) * factor

            alpha = int(
                255 * math.exp(-((1 - factor) * 3) ** 2)
            )

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(
                QColor(255, 255, 255, alpha)
            )

            painter.drawEllipse(
                QRectF(
                    center_x - current_radius,
                    center_y - current_radius,
                    current_radius * 2,
                    current_radius * 2
                )
            )

        painter.end()

        self.background_brush_preview.setPixmap(preview)

    @staticmethod
    def _background_document_fingerprint(document):
        """Cheaply detect any layer change that would invalidate the composite."""
        return tuple(
            (id(layer), layer._image.cacheKey(), layer._mask.cacheKey(),
             layer.visible, layer.opacity,
             recipe_fingerprint(layer._metadata.get(RECIPE_KEY)))
            for layer in document.layers
        )

    def _remember_background_composite(self, document, image, render_mask):
        self._last_pixmap_layer_fingerprint = BrushSession.fingerprint(document)
        self._background_composite_cache = {
            "document": document,
            "layers": self._background_document_fingerprint(document),
            "color": self.background_replacement_color.rgba(),
            "mask": render_mask.copy(),
            "image": image,
        }

    def create_background_replacement_pixmap(self, render_mask=None):
        # Проверяем наличие исходной фотографии и маски.
        if (
            self.background_source_pixmap is None
            or self.background_mask_edit is None
        ):
            return None

        if render_mask is None:
            render_mask = self._get_background_feathered_mask()
        if render_mask is None:
            return None

        layer_ids = (
            {layer.layer_id for layer in self.photo_document.layers}
            if self.photo_document is not None
            else set()
        )

        if {"background-fill", "working-image"}.issubset(layer_ids):
            document = self.photo_document
            working_recipe = document.get_layer("working-image")._metadata.get(RECIPE_KEY)
            working_spatial = bool(
                working_recipe and (
                    not is_neutral_geometry(working_recipe.get("geometry"))
                    or not is_neutral_warp(working_recipe.get("warp"))
                    or not is_neutral_retouch(working_recipe.get("retouch"))
                )
            )
            cache = self._background_composite_cache
            cache_valid = (
                cache is not None and cache["document"] is document
                and cache["layers"] == self._background_document_fingerprint(document)
                and cache["color"] == self.background_replacement_color.rgba()
                and cache["mask"].shape == render_mask.shape
            )
            changed = None
            if cache_valid:
                difference = cv2.compare(cache["mask"], render_mask, cv2.CMP_NE)
                x, y, width, height = cv2.boundingRect(difference)
                if width == 0 or height == 0:
                    return QPixmap.fromImage(cache["image"])
                changed = QRect(x, y, width, height)

            # Keep source pixels, mask and fill apart as in the full renderer.
            document.replace_layer_mask(
                "working-image", self._grayscale_qimage_from_array(render_mask)
            )
            canvas_area = render_mask.shape[0] * render_mask.shape[0 if len(render_mask.shape) < 2 else 1]
            if (
                cache_valid
                and not working_spatial
                and changed.width() * changed.height() < canvas_area // 2
            ):
                # The full mask comparison above includes every feathered pixel.
                # Recompose from transparent, in the same layer order and pixel
                # formats; Source replaces rather than blends the old rectangle.
                patch = self.composite_renderer.render_region(document, changed)
                image = cache["image"]
                painter = QPainter(image)
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                painter.drawImage(changed.topLeft(), patch)
                painter.end()
            else:
                # Any changed layer, colour, large dirty region or missing cache
                # uses the original full composition path.
                fill_image = QImage(
                    render_mask.shape[1], render_mask.shape[0],
                    QImage.Format.Format_RGBA8888,
                )
                fill_image.fill(self.background_replacement_color)
                document.replace_layer_image("background-fill", fill_image)
                image = self.composite_renderer.render(document)

            self._remember_background_composite(document, image, render_mask)
            return QPixmap.fromImage(image)

        # Получаем исходные пиксели фотографии.
        image = self.background_source_pixmap.toImage().convertToFormat(
            QImage.Format.Format_RGBA8888
        )

        width = image.width()
        height = image.height()

        pixels = np.frombuffer(
            image.bits(),
            dtype=np.uint8,
            count=image.sizeInBytes()
        ).reshape((height, width, 4)).copy()

        # Переводим маску в диапазон от 0 до 1.
        alpha = render_mask.astype(np.float32) / 255.0

        # Получаем выбранный цвет нового фона.
        color = self.background_replacement_color

        replacement = np.array(
            [color.red(), color.green(), color.blue()],
            dtype=np.float32
        )

        # Смешиваем исходную фотографию с новым фоном.
        # Белая часть маски сохраняет человека.
        # Чёрная часть маски заменяется новым цветом.
        original_rgb = pixels[:, :, :3].astype(np.float32)

        result_rgb = (
            original_rgb * alpha[:, :, None]
            + replacement[None, None, :] * (1 - alpha[:, :, None])
        )

        pixels[:, :, :3] = np.clip(
            result_rgb, 0, 255
        ).astype(np.uint8)

        # Итоговое изображение полностью непрозрачное.
        pixels[:, :, 3] = 255

        result_image = QImage(
            pixels.data,
            width,
            height,
            pixels.strides[0],
            QImage.Format.Format_RGBA8888
        ).copy()

        return QPixmap.fromImage(result_image)

    def apply_background_brush(
        self,
        start_pos,
        end_pos,
        brush_type,
        brush_size,
        brush_softness
    ):
        # Проверяем, создана ли маска удаления фона.
        if (
            self.background_mask_edit is None
            or self.background_source_pixmap is None
        ):
            return
        if self._brush_stroke_id is not None:
            self.finish_background_brush()
        if self._brush_work_pending():
            self.queue_background_brush(start_pos, end_pos, brush_type, brush_size, brush_softness)
            return
        # Compatibility entry point for callers expecting a synchronous edit.
        # It cannot share a worker session/history with the legacy full render.
        self._brush_session = None
        self._brush_undo_stack.clear()
        self._brush_redo_stack.clear()
        self._update_brush_history_controls()

        start = (int(round(start_pos.x())), int(round(start_pos.y()))) if start_pos is not None else None
        end = (int(round(end_pos.x())), int(round(end_pos.y())))
        x0, y0, brush_layer = brush_footprint(
            self.background_mask_edit.shape, start, end, brush_size, brush_softness
        )
        self._apply_background_brush_footprint(x0, y0, brush_layer, brush_type)

    def _apply_background_brush_footprint(self, x0, y0, brush_layer, brush_type):
        """Apply the exact footprint and update the full-resolution document."""
        if self.background_mask_edit is None or self.background_source_pixmap is None:
            return
        if brush_type not in ("paint", "erase"):
            return

        height, width = brush_layer.shape
        region = np.s_[y0:y0 + height, x0:x0 + width]
        protected = self.background_protected_mask
        has_protection = protected is not None and protected.shape == self.background_mask_edit.shape
        if has_protection:
            brush_layer[protected[region] > 0] = 0

        edited_mask = self.background_mask_edit.copy()
        if brush_type == "paint":
            np.maximum(edited_mask[region], brush_layer, out=edited_mask[region])
        else:
            np.minimum(edited_mask[region], 255 - brush_layer, out=edited_mask[region])
        if has_protection:
            np.maximum(edited_mask, protected, out=edited_mask)

        brush_x, brush_y, brush_width, brush_height = cv2.boundingRect(brush_layer)
        changed_rect = (
            (x0 + brush_x, y0 + brush_y, brush_width, brush_height)
            if brush_width > 0 and brush_height > 0
            else None
        )
        self._set_background_mask_edit(
            edited_mask,
            changed_rect=changed_rect,
            brush_update=True,
        )

        # Передаём обновлённую маску в область фотографии.
        feathered_mask = self._get_background_feathered_mask()
        self.photo_view.set_editor_background_mask(feathered_mask.copy())
        self.photo_view.update()

        # Создаём результат с выбранным цветом нового фона.
        result_pixmap = self.create_background_replacement_pixmap(feathered_mask)

        if result_pixmap is None:
            return

        result_pixmap = self._refresh_document_from_processing_result(
            result_pixmap, layers_already_rendered=True
        )
        result_pixmap = self._sync_controller_after_background_change(
            result_pixmap
        )
        self.current_pixmap = result_pixmap
        self.working_pixmap = result_pixmap.copy()

        # Обновляем фотографию без сброса кадрирования и масштаба.
        self.photo_view.update_photo_pixels(result_pixmap)

        # The same feathered overlay was already assigned above.

        # Обновляем миниатюру.
        self.update_file_preview(result_pixmap)

    def remove_background(self):
        self.finish_background_brush()
        if self._defer_until_brush_finished("remove-background", self.remove_background):
            return
        # Проверяем наличие рабочей копии для обработки.
        if (
            self.working_pixmap is None
            or self.working_pixmap.isNull()
        ):
            QMessageBox.warning(
                self,
                "Удаление фона",
                "Сначала откройте фотографию."
            )
            return

        # Проверяем, выбран ли цвет фона.
        if self.background_color is None:
            QMessageBox.warning(
                self,
                "Удаление фона",
                "Сначала выберите цвет фона."
            )
            return

        # Сохраняем чистую рабочую копию до обработки фона.
        # Повторные запуски используют её, не накапливая изменения.
        if self.background_source_pixmap is None:
            if self.photo_document is not None:
                source_layer = self.photo_document.get_layer("working-image")
                self.background_source_pixmap = QPixmap.fromImage(
                    source_layer.image
                )
            else:
                self.background_source_pixmap = (
                    self.working_pixmap.copy()
                )

        image = self.background_source_pixmap.toImage().convertToFormat(
            QImage.Format.Format_RGBA8888
        )

        width = image.width()
        height = image.height()

        # Копируем пиксели в массив OpenCV.
        pointer = image.bits()
        pixels = np.frombuffer(
            pointer,
            dtype=np.uint8,
            count=image.sizeInBytes()
        ).reshape((height, width, 4)).copy()

        # Получаем выбранный цвет.
        color = self.background_color
        target_color = np.array(
            [color.red(), color.green(), color.blue()],
            dtype=np.int32
        )

        # Сравниваем цвет каждого пикселя с выбранным цветом.
        # int32 предотвращает переполнение при возведении разности в квадрат.
        rgb = pixels[:, :, :3].astype(np.int32)

        difference = np.sqrt(
            np.sum((rgb - target_color) ** 2, axis=2)
        )

        # Первый параметр — допустимое отличие цвета RGB.
        threshold = self.background_threshold.value()

        # Переводим фотографию в цветовую модель HSV.
        hsv_pixels = cv2.cvtColor(
            pixels[:, :, :3],
            cv2.COLOR_RGB2HSV
        )

        # Получаем оттенок выбранного пипеткой цвета.
        target_rgb = np.uint8([[
            [color.red(), color.green(), color.blue()]
        ]])

        target_hsv = cv2.cvtColor(
            target_rgb,
            cv2.COLOR_RGB2HSV
        )

        target_hue = int(target_hsv[0, 0, 0])

        # Считаем разницу оттенков с учётом перехода
        # через границу цветового круга.
        pixel_hue = hsv_pixels[:, :, 0].astype(np.int16)

        hue_difference = np.abs(pixel_hue - target_hue)
        hue_difference = np.minimum(
            hue_difference,
            180 - hue_difference
        )

        # Второй параметр — допустимое отличие оттенка.
        # Максимальная разница оттенков в OpenCV равна 90.
        hue_threshold = (
            self.background_hue_threshold.value() * 0.9
        )

        hue_mask = hue_difference <= hue_threshold

        # Для серых и почти серых цветов оттенок ненадёжен.
        # Поэтому не ограничиваем такие пиксели по Hue.
        low_saturation = (
            (hsv_pixels[:, :, 1] < 15)
            | (int(target_hsv[0, 0, 1]) < 15)
        )

        hue_mask = hue_mask | low_saturation

        # Удаляем только пиксели, прошедшие оба условия.
        color_mask = (
            (difference <= threshold) & hue_mask
        ).astype(np.uint8)

        # Оставляем только области, соединённые с краями фотографии.
        count, labels = cv2.connectedComponents(color_mask)

        background_mask = np.zeros(
            (height, width),
            dtype=np.uint8
        )

        edge_labels = np.unique(
            np.concatenate([
                labels[0, :],
                labels[-1, :],
                labels[:, 0],
                labels[:, -1]
            ])
        )

        for label in edge_labels:
            if label != 0:
                background_mask[labels == label] = 255

        # Создаём общую маску объекта.
        # 255 — оставить пиксель фотографии.
        # 0 — сделать пиксель прозрачным.
        editable_mask = pixels[:, :, 3].copy()

        # Автоматически удаляем найденный фон из маски.
        editable_mask[background_mask == 255] = 0

        # Уголок остаётся сохранённым в маске и на отдельном белом слое.
        if (
            self.background_protected_mask is not None
            and self.background_protected_mask.shape == editable_mask.shape
        ):
            editable_mask = np.maximum(
                editable_mask,
                self.background_protected_mask
            )

        self._set_background_mask_edit(editable_mask)

        # Передаём начальную маску в область фотографии.
        feathered_mask = self._get_background_feathered_mask()
        self.photo_view.set_editor_background_mask(feathered_mask.copy())

        # Создаём фотографию с выбранным цветом нового фона.
        result_pixmap = self.create_background_replacement_pixmap(feathered_mask)

        if result_pixmap is None:
            return

        # Сохраняем результат обработки.
        result_pixmap = self._refresh_document_from_processing_result(
            result_pixmap, layers_already_rendered=True
        )
        result_pixmap = self._sync_controller_after_background_change(
            result_pixmap
        )
        if getattr(self, "processing_controller", None) is not None:
            self.processing_controller.invalidate_eraser_ceiling("working-image")
        self.current_pixmap = result_pixmap
        self.working_pixmap = result_pixmap.copy()

        # Обновляем пиксели без сброса кадрирования и разметки.
        self.photo_view.update_photo_pixels(result_pixmap)

        # Обновляем миниатюру фотографии.
        self.update_file_preview(result_pixmap)

        self.statusBar().showMessage(
            "Удаление фона завершено. Исходный файл не изменён."
        )

    def align_photo_by_eyes(self):
        view = self.photo_view
        if view.left_eye is None or view.right_eye is None:
            QMessageBox.warning(
                self,
                "Выравнивание по глазам",
                "Сначала отметьте оба глаза."
            )
            return
        if math.hypot(
            view.right_eye.x() - view.left_eye.x(),
            view.right_eye.y() - view.left_eye.y()
        ) < 1:
            QMessageBox.warning(
                self,
                "Выравнивание по глазам",
                "Метки глаз слишком близко друг к другу. Поставьте их точнее."
            )
            return
        if view.align_eyes():
            self.statusBar().showMessage("Фотография выровнена по глазам.")

    def align_photo_by_vertical_axis(self):
        view = self.photo_view
        if view.head_top is None or view.chin is None:
            QMessageBox.warning(
                self,
                "Выравнивание по вертикальной оси",
                "Сначала отметьте макушку и подбородок."
            )
            return
        if math.hypot(
            view.chin.x() - view.head_top.x(),
            view.chin.y() - view.head_top.y()
        ) < 1:
            QMessageBox.warning(
                self,
                "Выравнивание по вертикальной оси",
                "Метки макушки и подбородка слишком близко. Поставьте их точнее."
            )
            return
        if view.align_vertical_axis():
            self.statusBar().showMessage(
                "Фотография выровнена по вертикальной оси."
            )

    def set_markup_tool(self, tool):
        self.photo_view.set_tool(tool)
        if tool == "move":
            self.statusBar().showMessage(
                "Зажми левую кнопку мыши на рамке и перетащи её"
            )
        elif tool == "left_eye":
            self.statusBar().showMessage(
                "Щёлкни по левой точке горизонтали на фотографии"
            )
        elif tool == "right_eye":
            self.statusBar().showMessage(
                "Щёлкни по правой точке горизонтали на фотографии"
            )
        elif tool == "head_top":
            self.statusBar().showMessage(
                "Щёлкни по самой верхней внешней границе причёски"
            )
        elif tool == "chin":
            self.statusBar().showMessage("Щёлкни по самой нижней точке подбородка")

    def apply_face_margins(self):
        view = self.photo_view

        if view.pixmap.isNull():
            QMessageBox.warning(
                self,
                "Нет фотографии",
                "Сначала открой фотографию."
            )
            return

        if view.head_top is None or view.chin is None:
            QMessageBox.warning(
                self,
                "Не хватает меток",
                "Сначала отметь верх головы и подбородок."
            )
            return

        top_mm = self.top_margin_input.value()
        bottom_mm = self.bottom_margin_input.value()

        format_height = view.format_height_mm
        format_width = view.format_width_mm

        markup_type = getattr(
            self,
            "current_markup_type",
            "Разметка по двум точкам"
        )

        image_width = view.pixmap.width()
        image_height = view.pixmap.height()

        if markup_type == "Разметка по трём точкам (ГОСТ)":

            if view.left_eye is None or view.right_eye is None:
                QMessageBox.warning(
                    self,
                    "Не хватает меток",
                    "Для разметки ГОСТ отметь левый и правый глаз."
                )
                return

            face_size = self.face_size_input.value()

            if face_size <= 0:
                QMessageBox.warning(
                    self,
                    "Не задан размер лицевой части",
                    "Укажи размер лицевой части в настройках формата."
                )
                return

            eye_y = (
                view.left_eye.y() + view.right_eye.y()
            ) / 2

            face_height = view.chin.y() - eye_y

            if face_height <= 0:
                QMessageBox.warning(
                    self,
                    "Неверные метки",
                    "Уровень глаз должен находиться выше подбородка."
                )
                return

            scale = face_height / face_size

            crop_height = format_height * scale
            crop_width = crop_height * format_width / format_height

            center_x = (
                view.head_top.x() + view.chin.x()
            ) / 2

            crop_x = center_x - crop_width / 2
            crop_y = view.head_top.y() - top_mm * scale

            bottom_mm = 0

            points_to_check = (
                view.head_top,
                view.chin,
                view.left_eye,
                view.right_eye
            )

        else:
            usable_height = (
                format_height - top_mm - bottom_mm
            )

            if usable_height <= 0:
                QMessageBox.warning(
                    self,
                    "Неверные поля",
                    "Сумма верхнего и нижнего полей должна быть "
                    "меньше высоты формата."
                )
                return

            face_height = view.chin.y() - view.head_top.y()

            if face_height <= 0:
                QMessageBox.warning(
                    self,
                    "Неверные метки",
                    "Подбородок должен находиться ниже макушки."
                )
                return

            crop_height = face_height * format_height / usable_height
            crop_width = crop_height * format_width / format_height

            center_x = (
                view.head_top.x() + view.chin.x()
            ) / 2

            crop_x = center_x - crop_width / 2
            crop_y = (
                view.head_top.y()
                - crop_height * top_mm / format_height
            )

            points_to_check = (
                view.head_top,
                view.chin
            )

        for point in points_to_check:
            if not (
                0 <= point.x() <= image_width
                and 0 <= point.y() <= image_height
            ):
                QMessageBox.warning(
                    self,
                    "Метки вне фотографии",
                    "Одна из меток находится за границами изображения."
                )
                return
        
        print(
            f"DEBUG: фото {image_width}x{image_height}; "
            f"рамка x={crop_x:.1f}, y={crop_y:.1f}, "
            f"ширина={crop_width:.1f}, высота={crop_height:.1f}; "
            f"правая граница={crop_x + crop_width:.1f}, "
            f"нижняя граница={crop_y + crop_height:.1f}"
        )

        if (
            crop_x < 0
            or crop_y < 0
            or crop_x + crop_width > image_width
            or crop_y + crop_height > image_height
            ):
            pass

        view.crop_rect = QRectF(
            crop_x,
            crop_y,
            crop_width,
            crop_height
        )

        view.margin_fit_applied = True

        # После применения разметки фиксируем пропорции выбранного формата.
        view.crop_ratio_locked = True

        # После «Применить» видна и центрирована вся фотография. Рамка и
        # отметки остаются в исходных координатах изображения.
        view.fit_photo()

        unit_labels = {
            "mm": "мм",
            "in": "″",
            "px": "px"
        }
        unit_label = unit_labels.get(
            getattr(self, "current_format_units", "mm"), "ед."
        )

        self.margin_fit_status.setText(
            f"Поля применены: верхнее {top_mm:.1f} {unit_label}, "
            f"нижнее {bottom_mm:.1f} {unit_label}"
        )

        self.statusBar().showMessage(
            "Верхнее и нижнее поля применены."
        )

    def create_working_copy(self, include_corner=True, *, source_pixmap=None, crop=None):
        # Рамка задана в координатах текущего изображения в рабочей области.
        if source_pixmap is None:
            if not hasattr(self, "photo_view") or self.photo_view.pixmap.isNull():
                return None
            source_pixmap = self.photo_view.pixmap
        elif source_pixmap.isNull():
            return None

        if crop is None:
            crop = self.photo_view.crop_rect

        if crop.isEmpty() or crop.width() <= 0 or crop.height() <= 0:
            return None

        # Округляем границы наружу, сохраняя всю сформированную рамку.
        left = int(np.floor(crop.x()))
        top = int(np.floor(crop.y()))
        right = int(np.ceil(crop.x() + crop.width()))
        bottom = int(np.ceil(crop.y() + crop.height()))

        width = right - left
        height = bottom - top

        if width <= 0 or height <= 0:
            return None

        # Области рамки за пределами текущего изображения будут белыми.
        result = np.full(
            (height, width, 4),
            [255, 255, 255, 255],
            dtype=np.uint8
        )

        image = source_pixmap.toImage().convertToFormat(
            QImage.Format.Format_RGBA8888
        )
        source_width = image.width()
        source_height = image.height()

        pixels = np.frombuffer(
            image.bits(),
            dtype=np.uint8,
            count=image.sizeInBytes()
        ).reshape((source_height, source_width, 4))

        source_left = max(0, left)
        source_top = max(0, top)
        source_right = min(source_width, right)
        source_bottom = min(source_height, bottom)

        if source_right > source_left and source_bottom > source_top:
            dest_left = source_left - left
            dest_top = source_top - top
            dest_right = dest_left + (source_right - source_left)
            dest_bottom = dest_top + (source_bottom - source_top)
            result[dest_top:dest_bottom, dest_left:dest_right] = pixels[
                source_top:source_bottom,
                source_left:source_right
            ]

        result_image = QImage(
            result.data,
            width,
            height,
            result.strides[0],
            QImage.Format.Format_RGBA8888
        ).copy()
        result_pixmap = QPixmap.fromImage(result_image)

        if include_corner:
            # Старый сценарий сохраняется для вызовов без параметра.
            painter = QPainter(result_pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            crop_in_result = QRectF(
                crop.x() - left,
                crop.y() - top,
                crop.width(),
                crop.height()
            )
            self.photo_view.draw_format_corner(painter, crop_in_result)
            painter.end()
        return result_pixmap
    @staticmethod
    def _grayscale_qimage_from_array(mask):
        """Make an independent grayscale QImage from a NumPy mask."""
        mask = np.ascontiguousarray(mask, dtype=np.uint8)
        height, width = mask.shape
        return QImage(
            mask.data,
            width,
            height,
            mask.strides[0],
            QImage.Format.Format_Grayscale8
        ).copy()

    def _make_protected_working_layers(
        self,
        working_pixmap,
        crop,
        *,
        source_size=None,
        corner_settings=None,
        update_protected_mask=True,
    ):
        """Build the source, outside-white and protected-corner layers."""
        width = working_pixmap.width()
        height = working_pixmap.height()

        background_image = QImage(
            width, height, QImage.Format.Format_RGBA8888
        )
        background_image.fill(Qt.GlobalColor.transparent)
        background_layer = PhotoLayer(
            background_image,
            name="Фон",
            layer_id="background-fill",
            metadata={"role": "replaceable-background"},
        )

        crop_left = int(np.floor(crop.x()))
        crop_top = int(np.floor(crop.y()))
        crop_right = crop_left + width
        crop_bottom = crop_top + height

        if source_size is not None:
            source_width = source_size.width()
            source_height = source_size.height()
        else:
            source_width = self.photo_view.pixmap.width()
            source_height = self.photo_view.pixmap.height()
        source_left = max(0, crop_left)
        source_top = max(0, crop_top)
        source_right = min(source_width, crop_right)
        source_bottom = min(source_height, crop_bottom)

        outside_mask = np.full((height, width), 255, dtype=np.uint8)
        if source_right > source_left and source_bottom > source_top:
            dest_left = source_left - crop_left
            dest_top = source_top - crop_top
            dest_right = dest_left + source_right - source_left
            dest_bottom = dest_top + source_bottom - source_top
            outside_mask[dest_top:dest_bottom, dest_left:dest_right] = 0

        white_image = QImage(
            width, height, QImage.Format.Format_RGBA8888
        )
        white_image.fill(QColor("#FFFFFF"))
        white_canvas_layer = PhotoLayer(
            white_image,
            name="Белый холст за пределами оригинала",
            layer_id="white-canvas",
            mask=self._grayscale_qimage_from_array(outside_mask),
            metadata={
                "role": "outside-original-white-canvas",
                "source_bounds": (
                    source_left, source_top, source_right, source_bottom
                ),
            },
        )

        previous_corner = None
        if corner_settings is not None:
            previous_corner = self._capture_corner_settings()
            self._apply_corner_settings(corner_settings)
        try:
            crop_in_result = QRectF(
                crop.x() - crop_left,
                crop.y() - crop_top,
                crop.width(),
                crop.height()
            )
            rasterized_corner = QImage(
                width, height, QImage.Format.Format_RGBA8888
            )
            rasterized_corner.fill(Qt.GlobalColor.transparent)
            painter = QPainter(rasterized_corner)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.photo_view.draw_format_corner(painter, crop_in_result)
            painter.end()

            rasterized_corner = rasterized_corner.convertToFormat(
                QImage.Format.Format_RGBA8888
            )
            corner_rows = np.frombuffer(
                rasterized_corner.constBits(),
                dtype=np.uint8,
                count=rasterized_corner.sizeInBytes()
            ).reshape(height, rasterized_corner.bytesPerLine())
            corner_pixels = corner_rows[:, :width * 4].reshape(
                height, width, 4
            )
            corner_mask = corner_pixels[:, :, 3].copy()

            corner_image = QImage(
                width, height, QImage.Format.Format_RGBA8888
            )
            corner_image.fill(QColor("#FFFFFF"))
            corner_layer = PhotoLayer(
                corner_image,
                name="Защищённый белый уголок для штампа",
                layer_id="protected-stamp-corner",
                mask=self._grayscale_qimage_from_array(corner_mask),
                metadata={
                    "role": "protected-stamp-corner",
                    "enabled": bool(self.photo_view.corner_enabled),
                    "width_mm": float(self.photo_view.corner_width_mm),
                    "height_mm": float(self.photo_view.corner_height_mm),
                    "format_width_mm": float(self.photo_view.format_width_mm),
                    "format_height_mm": float(self.photo_view.format_height_mm),
                    "corner_type": int(self.photo_view.corner_type),
                    "corner_shape": str(self.photo_view.corner_shape),
                    "position": (
                        "left-bottom"
                        if self.photo_view.corner_type == 4
                        else "right-bottom"
                    ),
                    "frame_rect": (
                        crop_in_result.x(),
                        crop_in_result.y(),
                        crop_in_result.width(),
                        crop_in_result.height(),
                    ),
                },
            )
        finally:
            if previous_corner is not None:
                self._apply_corner_settings(previous_corner)

        if update_protected_mask:
            self.background_protected_mask = corner_mask.copy()
        return [
            background_layer,
            PhotoLayer(
                working_pixmap.toImage(),
                name="Фотография",
                layer_id="working-image",
            ),
            white_canvas_layer,
            corner_layer,
        ]

    # ------------------------------------------------------------------
    # Разделение состояния обработки и геометрической разметки.
    # ------------------------------------------------------------------
    def _create_processing_document(self, pixmap, source_path):
        """Создать полнокадровый рабочий документ сразу при открытии фото (без разметки)."""
        source_image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        width, height = source_image.width(), source_image.height()
        bg_image = QImage(width, height, QImage.Format.Format_RGBA8888)
        bg_image.fill(Qt.GlobalColor.transparent)
        layers = [
            PhotoLayer(
                bg_image,
                name="Фон",
                layer_id="background-fill",
                metadata={"role": "replaceable-background"},
            ),
            PhotoLayer(
                source_image.copy(),
                name="Фотография",
                layer_id="working-image",
            ),
        ]
        return PhotoDocument(
            original_image=source_image,
            canvas_size=QSize(width, height),
            layers=layers,
            composition_rect=QRectF(0, 0, width, height),
            source_path=source_path,
            metadata={},
        )

    def _capture_view_transform(self):
        view = self.photo_view
        view._update_image_geometry()
        return {
            "zoom": view.zoom,
            "fit_scale": view.fit_scale,
            "pan_offset": QPointF(view.pan_offset),
            "auto_fit": view._auto_fit,
            "view_metrics": view._view_metrics,
        }

    def _restore_view_transform(self, state):
        if state is None:
            return
        view = self.photo_view
        view.zoom = state["zoom"]
        view.fit_scale = state["fit_scale"]
        view.pan_offset = QPointF(state["pan_offset"])
        view._auto_fit = state["auto_fit"]
        view._view_metrics = state["view_metrics"]
        view._update_image_geometry()
        view.update()

    def _capture_corner_settings(self):
        view = self.photo_view
        return {
            "enabled": bool(view.corner_enabled),
            "width_mm": float(view.corner_width_mm),
            "height_mm": float(view.corner_height_mm),
            "format_width_mm": float(view.format_width_mm),
            "format_height_mm": float(getattr(view, "format_height_mm", 45.0)),
            "aspect_ratio": float(getattr(view, "aspect_ratio", 35.0 / 45.0)),
            "corner_type": int(view.corner_type),
            "corner_shape": str(view.corner_shape),
        }

    def _apply_corner_settings(self, settings):
        if not isinstance(settings, dict):
            return
        view = self.photo_view
        view.corner_enabled = bool(settings.get("enabled", False))
        view.corner_width_mm = float(settings.get("width_mm", 0.0))
        view.corner_height_mm = float(settings.get("height_mm", 0.0))
        view.format_width_mm = float(settings.get("format_width_mm", 35.0))
        view.format_height_mm = float(settings.get("format_height_mm", 45.0))
        if "aspect_ratio" in settings and settings["aspect_ratio"]:
            view.aspect_ratio = float(settings["aspect_ratio"])
        view.corner_type = int(settings.get("corner_type", 4))
        view.corner_shape = str(settings.get("corner_shape", "Закруглённый срез"))

    def _serialize_markup_state(self):
        def _pt(point):
            return [float(point.x()), float(point.y())] if point is not None else None

        def _rect(rect):
            if rect is None or rect.isEmpty():
                return None
            return [float(rect.x()), float(rect.y()), float(rect.width()), float(rect.height())]

        view = self.photo_view
        state_src = (
            self.markup_state_before_lock
            if getattr(view, "composition_locked", False) and self.markup_state_before_lock is not None
            else None
        )
        if state_src is not None:
            crop_rect = state_src.get("crop_rect")
            left_eye = state_src.get("left_eye")
            right_eye = state_src.get("right_eye")
            head_top = state_src.get("head_top")
            chin = state_src.get("chin")
            face_rect = state_src.get("face_rect")
            rotation_angle = float(state_src.get("rotation_angle", 0.0))
            markup_ops = copy.deepcopy(state_src.get("markup_ops", []))
            crop_ratio_locked = bool(state_src.get("crop_ratio_locked", False))
            margin_fit_applied = bool(state_src.get("margin_fit_applied", False))
            show_markup_points = bool(state_src.get("show_markup_points", True))
            active_tool = str(state_src.get("active_tool", "move"))
        else:
            crop_rect = view.crop_rect
            left_eye = view.left_eye
            right_eye = view.right_eye
            head_top = view.head_top
            chin = view.chin
            face_rect = view.face_rect
            rotation_angle = float(view.rotation_angle)
            markup_ops = copy.deepcopy(getattr(view, "_markup_ops", []))
            crop_ratio_locked = bool(view.crop_ratio_locked)
            margin_fit_applied = bool(view.margin_fit_applied)
            show_markup_points = bool(view.show_markup_points)
            active_tool = str(view.active_tool)

        corner = (
            copy.deepcopy(self._locked_markup_snapshot["corner"])
            if getattr(view, "composition_locked", False) and self._locked_markup_snapshot is not None
            else self._capture_corner_settings()
        )
        return {
            "crop_rect": _rect(crop_rect),
            "left_eye": _pt(left_eye),
            "right_eye": _pt(right_eye),
            "head_top": _pt(head_top),
            "chin": _pt(chin),
            "face_rect": _rect(face_rect),
            "rotation_angle": rotation_angle,
            "markup_ops": markup_ops,
            "crop_ratio_locked": crop_ratio_locked,
            "margin_fit_applied": margin_fit_applied,
            "show_markup_points": show_markup_points,
            "active_tool": active_tool,
            "corner": corner,
        }

    def _apply_serialized_markup_state(self, state):
        def _pt(raw):
            if isinstance(raw, (list, tuple)) and len(raw) == 2:
                return QPointF(float(raw[0]), float(raw[1]))
            return None

        def _rect(raw):
            if isinstance(raw, (list, tuple)) and len(raw) == 4:
                return QRectF(float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
            return None

        view = self.photo_view
        corner = state.get("corner")
        if isinstance(corner, dict):
            self._apply_corner_settings(corner)
        rect = _rect(state.get("crop_rect"))
        if rect is not None and not rect.isEmpty():
            view.crop_rect = rect
        view.left_eye = _pt(state.get("left_eye"))
        view.right_eye = _pt(state.get("right_eye"))
        view.head_top = _pt(state.get("head_top"))
        view.chin = _pt(state.get("chin"))
        view.face_rect = _rect(state.get("face_rect"))
        view.rotation_angle = float(state.get("rotation_angle", 0.0))
        raw_ops = state.get("markup_ops")
        view._markup_ops = copy.deepcopy(raw_ops) if isinstance(raw_ops, list) else []
        view.crop_ratio_locked = bool(state.get("crop_ratio_locked", False))
        view.margin_fit_applied = bool(state.get("margin_fit_applied", False))
        view.show_markup_points = bool(state.get("show_markup_points", True))
        view.set_tool(str(state.get("active_tool", "move")))

    def _snapshot_markup_view_state(self, prepared_pixmap):
        view = self.photo_view
        view._update_image_geometry()
        return {
            "pixmap": prepared_pixmap.copy(),
            "crop_rect": QRectF(view.crop_rect),
            "left_eye": QPointF(view.left_eye) if view.left_eye is not None else None,
            "right_eye": QPointF(view.right_eye) if view.right_eye is not None else None,
            "head_top": QPointF(view.head_top) if view.head_top is not None else None,
            "chin": QPointF(view.chin) if view.chin is not None else None,
            "face_rect": QRectF(view.face_rect) if view.face_rect is not None else None,
            "rotation_angle": view.rotation_angle,
            "markup_ops": copy.deepcopy(getattr(view, "_markup_ops", [])),
            "zoom": view.zoom,
            "fit_scale": view.fit_scale,
            "pan_offset": QPointF(view.pan_offset),
            "auto_fit": view._auto_fit,
            "view_metrics": view._view_metrics,
            "crop_ratio_locked": view.crop_ratio_locked,
            "margin_fit_applied": view.margin_fit_applied,
            "show_markup_points": view.show_markup_points,
            "active_tool": view.active_tool,
        }

    def _set_markup_controls_enabled(self, enabled):
        for widget_name in (
            "left_eye_button",
            "right_eye_button",
            "head_top_button",
            "chin_button",
            "align_eyes_button",
            "align_vertical_button",
            "reset_marks_button",
            "detect_button",
            "apply_margins_button",
            "lock_composition_button",
        ):
            widget = getattr(self, widget_name, None)
            if widget is not None:
                widget.setEnabled(bool(enabled))
        is_gost = self.current_markup_type == "Разметка по трём точкам (ГОСТ)"
        if hasattr(self, "top_margin_input"):
            self.top_margin_input.setEnabled(bool(enabled))
        if hasattr(self, "bottom_margin_input"):
            self.bottom_margin_input.setEnabled(bool(enabled) and not is_gost)
        if hasattr(self, "head_size_input"):
            self.head_size_input.setEnabled(bool(enabled) and not is_gost)
        if hasattr(self, "face_size_input"):
            self.face_size_input.setEnabled(bool(enabled) and is_gost)

    def _capture_processing_session(self, *, detach_feather=False):
        """Сохранить состояние полнокадровой обработки, истории и редактора фона."""
        if self.processing_document is None:
            return None
        controller = getattr(self, "processing_controller", None)
        ctrl_session = None
        if controller is not None and controller.document() is self.processing_document:
            ctrl_session = controller.capture_session()
        elif self._processing_session is not None:
            ctrl_session = self._processing_session.get("controller")

        feather = self.background_mask_feather
        if detach_feather and feather is not None:
            # Изолируем кэш размытия от последующего сброса на слоте композиции.
            self.background_mask_feather = MaskFeather(feather.max_width_fraction)
        raw_bg = getattr(self, "background_color", None)
        bg_color = QColor(raw_bg) if raw_bg is not None else None
        raw_repl = getattr(self, "background_replacement_color", None)
        repl_color = QColor(raw_repl) if raw_repl is not None else QColor("#FFFFFF")
        border_value = (
            int(self.background_border_slider.value())
            if hasattr(self, "background_border_slider")
            else 0
        )
        session = {
            "document": self.processing_document,
            "controller": ctrl_session,
            "background_source_pixmap": (
                self.background_source_pixmap.copy()
                if self.background_source_pixmap is not None and not self.background_source_pixmap.isNull()
                else None
            ),
            "background_mask_edit": (
                self.background_mask_edit.copy()
                if self.background_mask_edit is not None
                else None
            ),
            "background_feathered_mask": (
                self.background_feathered_mask.copy()
                if self.background_feathered_mask is not None
                else None
            ),
            "background_mask_feather": feather,
            "background_color": bg_color,
            "background_replacement_color": repl_color,
            "background_border_value": border_value,
            "background_mask_layer_written": bool(self._background_mask_layer_written),
        }
        self._processing_session = session
        return session

    def _restore_processing_session(self, *, emit_preview=False):
        """Восстановить полнокадровую обработку, единую историю и редактор фона."""
        session = self._processing_session
        if session is None or session.get("document") is None:
            return False
        self._invalidate_pending_brush_work()
        proc_doc = session["document"]
        self.processing_document = proc_doc
        self.photo_document = proc_doc
        self.background_protected_mask = None
        self.background_source_pixmap = (
            session["background_source_pixmap"].copy()
            if session["background_source_pixmap"] is not None
            else None
        )
        self.background_mask_edit = (
            session["background_mask_edit"].copy()
            if session["background_mask_edit"] is not None
            else None
        )
        self.background_mask = self.background_mask_edit
        self.background_feathered_mask = (
            session["background_feathered_mask"].copy()
            if session["background_feathered_mask"] is not None
            else None
        )
        self.background_mask_feather = session.get("background_mask_feather") or MaskFeather()
        self.background_color = (
            QColor(session["background_color"])
            if session["background_color"] is not None
            else None
        )
        self.background_replacement_color = (
            QColor(session["background_replacement_color"])
            if session["background_replacement_color"] is not None
            else QColor("#FFFFFF")
        )
        self._background_mask_layer_written = bool(session.get("background_mask_layer_written", False))
        self._background_composite_cache = None
        if hasattr(self, "background_border_preview_timer"):
            self.background_border_preview_timer.stop()
        if hasattr(self, "background_border_slider"):
            border_value = int(session.get("background_border_value", 0))
            self.background_border_slider.blockSignals(True)
            self.background_border_slider.setValue(border_value)
            self.background_border_slider.blockSignals(False)
            self.background_border_label.setText(f"Граница: {border_value}%")
            self._background_border_history_value = border_value
        self._update_background_replacement_color_controls()
        if self.background_feathered_mask is not None:
            self.photo_view.set_editor_background_mask(self.background_feathered_mask.copy())
        else:
            self.photo_view.background_mask = None

        controller = getattr(self, "processing_controller", None)
        if controller is not None:
            ctrl_session = session.get("controller")
            if ctrl_session is not None and ctrl_session.get("document") is proc_doc:
                controller.restore_session(ctrl_session, emit_preview=emit_preview)
            else:
                controller.set_document(proc_doc)
        if getattr(self, "processing_section", None) is not None and controller is not None:
            before_after = bool((session.get("controller") or {}).get("before_after", False))
            self.processing_section.before_after_button.blockSignals(True)
            self.processing_section.before_after_button.setChecked(before_after)
            self.processing_section.before_after_button.blockSignals(False)
        self._processing_preview_active = False
        rendered = QPixmap.fromImage(self.composite_renderer.render(proc_doc))
        self.working_pixmap = rendered.copy()
        self.current_pixmap = rendered.copy()
        self._update_brush_history_controls()
        return True

    def _flush_processing_for_markup(self, *, disable_brush=True):
        """Применить отложенный предпросмотр/границу без сброса масок и истории."""
        if (
            hasattr(self, "background_border_preview_timer")
            and self.background_border_preview_timer.isActive()
        ):
            self.background_border_preview_timer.stop()
            try:
                self._refresh_background_border_preview()
            except Exception:
                self.background_border_preview_timer.start()
        controller = getattr(self, "processing_controller", None)
        if controller is not None and controller.document() is self.processing_document:
            if controller.has_pending():
                controller.accept_pending_as_history()
            if disable_brush:
                controller.set_active_tool(None)
        if disable_brush and getattr(self.photo_view, "background_brush_enabled", False):
            self.set_background_brush_type(self.photo_view.background_brush_type, False)

    @staticmethod
    def _markup_ops_cache_key(ops):
        if not ops:
            return ""
        return json.dumps(ops, sort_keys=True, separators=(",", ":"))

    def _markup_render_cache_key(self, document, ops):
        return (
            document.document_id,
            document.revision,
            self._background_document_fingerprint(document),
            self._markup_ops_cache_key(ops),
        )

    def _cached_markup_pixmap(self, *, ops=None):
        if self.processing_document is None:
            return None
        active_ops = self.photo_view._markup_ops if ops is None else ops
        key = self._markup_render_cache_key(self.processing_document, active_ops)
        cached = getattr(self, "_markup_render_cache", None)
        if cached is not None and cached["key"] == key:
            return QPixmap(cached["pixmap"])
        return None

    def _render_markup_pixmap(self, *, ops=None):
        """Свести полнокадровый документ обработки и повторить повороты разметки."""
        if self.processing_document is None:
            return self.photo_view.pixmap.copy()
        doc = self.processing_document
        active_ops = self.photo_view._markup_ops if ops is None else ops
        key = self._markup_render_cache_key(doc, active_ops)
        cached = getattr(self, "_markup_render_cache", None)
        if cached is not None and cached["key"] == key:
            return QPixmap(cached["pixmap"])
        base = QPixmap.fromImage(self.composite_renderer.render(doc))
        result = self.photo_view.apply_markup_ops(base, active_ops)
        self._markup_render_cache = {"key": key, "pixmap": result}
        return QPixmap(result)

    def _prepare_canvas_for_markup(self):
        """Показать подготовленное изображение в режиме разметки без потери обработки."""
        was_processing = self._canvas_view_kind == "processing"
        if was_processing and not self.photo_view.pixmap.isNull():
            self._processing_view_state = self._capture_view_transform()
        self._flush_processing_for_markup(disable_brush=True)
        self._capture_processing_session(detach_feather=False)
        cached = self._cached_markup_pixmap()
        if (
            cached is not None
            and self._canvas_view_kind == "markup"
            and not self.photo_view.pixmap.isNull()
            and self.photo_view.pixmap.cacheKey() == cached.cacheKey()
        ):
            # Холст уже показывает актуальный рендер разметки для этого документа.
            return
        prepared = cached if cached is not None else self._render_markup_pixmap()
        self.photo_view.update_photo_pixels(prepared)
        self._canvas_view_kind = "markup"
        if was_processing and self._markup_view_state is not None:
            self._restore_view_transform(self._markup_view_state)
        self.current_pixmap = QPixmap(prepared)
        self.update_file_preview(prepared)

    def _prepare_canvas_for_processing(self):
        """Вернуть полнокадровый холст обработки после разметки, сохранив геометрию разметки."""
        if not self.photo_view.pixmap.isNull():
            self._markup_view_state = self._capture_view_transform()
        controller = getattr(self, "processing_controller", None)
        has_pending = (
            controller is not None
            and controller.document() is self.processing_document
            and controller.has_pending()
        )
        if controller is not None and controller.document() is self.processing_document:
            rendered = QPixmap.fromImage(controller.current_render())
        else:
            rendered = QPixmap.fromImage(self.composite_renderer.render(self.processing_document))
        self.photo_view.update_photo_pixels(rendered)
        self._canvas_view_kind = "processing"
        if self._processing_view_state is not None:
            self._restore_view_transform(self._processing_view_state)
        self.current_pixmap = QPixmap(rendered)
        if has_pending:
            self.working_pixmap = QPixmap.fromImage(
                self.composite_renderer.render(self.processing_document)
            )
        else:
            self.working_pixmap = QPixmap(rendered)
        self.update_file_preview(rendered)

    def _has_post_lock_edits(self):
        """True, если кадрированная композиция изменялась напрямую после фиксации."""
        if self._restored_legacy_composition:
            return True
        comp = self.composition_document
        if comp is None:
            return False
        if (
            self._composition_initial_revision is not None
            and comp.revision != self._composition_initial_revision
        ):
            return True
        if (
            self._composition_initial_fingerprint is not None
            and self._background_document_fingerprint(comp) != self._composition_initial_fingerprint
        ):
            return True
        controller = getattr(self, "processing_controller", None)
        if controller is not None and controller.document() is comp and controller.has_pending():
            return True
        if self.photo_document is comp and (
            self.background_mask_edit is not None
            or self.background_source_pixmap is not None
            or self._brush_work_pending()
        ):
            return True
        return False

    def _build_composition_document(
        self,
        prepared_pixmap,
        crop_rect,
        format_info,
        corner_settings,
        *,
        update_protected_mask=True,
    ):
        working_pixmap = self.create_working_copy(
            include_corner=False,
            source_pixmap=prepared_pixmap,
            crop=crop_rect,
        )
        if working_pixmap is None or working_pixmap.isNull():
            return None
        layers = self._make_protected_working_layers(
            working_pixmap,
            crop_rect,
            source_size=prepared_pixmap.size(),
            corner_settings=corner_settings,
            update_protected_mask=update_protected_mask,
        )
        return PhotoDocument(
            original_image=self.original_pixmap.toImage(),
            canvas_size=working_pixmap.size(),
            layers=layers,
            composition_rect=QRectF(crop_rect),
            source_path=self.current_photo_path,
            metadata={"export_format": copy.deepcopy(format_info)},
        )

    def _rebuild_locked_composition_if_stale(self):
        """Пересобрать composition_document только если processing_document изменился."""
        comp = self.composition_document
        proc = self.processing_document
        snap = self._locked_markup_snapshot
        if proc is None or snap is None:
            return comp
        current_state = (proc.document_id, proc.revision)
        if comp is not None and self._composition_source_state == current_state:
            return comp
        prepared = self._render_markup_pixmap(ops=snap.get("markup_ops", []))
        rebuilt = self._build_composition_document(
            prepared,
            snap["crop_rect"],
            snap.get("export_format"),
            snap.get("corner"),
            update_protected_mask=False,
        )
        if rebuilt is None:
            return comp
        self.composition_document = rebuilt
        self._composition_initial_revision = rebuilt.revision
        self._composition_initial_fingerprint = self._background_document_fingerprint(rebuilt)
        self._composition_source_state = current_state
        self._export_cache = None
        self._forget_print_photo()
        return rebuilt

    def _enter_processing_from_locked(self):
        """Вернуться из зафиксированной композиции к полнокадровому документу обработки."""
        if not self._restore_processing_session(emit_preview=False):
            return
        controller = getattr(self, "processing_controller", None)
        rendered = (
            QPixmap.fromImage(controller.current_render())
            if controller is not None and controller.document() is self.processing_document
            else QPixmap.fromImage(self.composite_renderer.render(self.processing_document))
        )
        self.photo_view.update_photo_pixels(rendered)
        if self._processing_view_state is not None:
            self._restore_view_transform(self._processing_view_state)
        else:
            self.photo_view.fit_photo()
        self._canvas_view_kind = "processing"
        self._editing_processing_while_locked = True
        self.current_pixmap = rendered.copy()
        self.update_file_preview(rendered)
        self._refresh_history_panel()

    def _sync_output_composition_for_print(self):
        """Синхронизировать зафиксированный документ перед открытием печатного листа."""
        if not self.photo_view.pixmap.isNull() and self._canvas_view_kind == "processing":
            self._processing_view_state = self._capture_view_transform()
        if (
            hasattr(self, "background_border_preview_timer")
            and self.background_border_preview_timer.isActive()
        ):
            self.background_border_preview_timer.stop()
            try:
                self._refresh_background_border_preview()
            except Exception:
                self.background_border_preview_timer.start()
        controller = getattr(self, "processing_controller", None)
        if (
            controller is not None
            and controller.document() is self.processing_document
            and controller.has_pending()
        ):
            controller.accept_pending_as_history()
        self._capture_processing_session(detach_feather=True)
        comp = self._rebuild_locked_composition_if_stale()
        self.background_source_pixmap = None
        self._set_background_mask_edit(None)
        self.photo_view.background_mask = None
        self.photo_document = comp
        self._editing_processing_while_locked = False
        if comp is not None and controller is not None:
            controller.set_document(comp)
            self._processing_preview_active = False

    def lock_composition(self):
        self.finish_background_brush()
        if self._defer_until_brush_finished("lock-composition", self.lock_composition):
            return

        view = self.photo_view
        if self.processing_document is not None:
            if self._canvas_view_kind == "processing" and not view.pixmap.isNull():
                self._processing_view_state = self._capture_view_transform()
            self._flush_processing_for_markup(disable_brush=True)
            self._capture_processing_session(detach_feather=True)
            cached = self._cached_markup_pixmap()
            if (
                cached is not None
                and self._canvas_view_kind == "markup"
                and not view.pixmap.isNull()
                and view.pixmap.cacheKey() == cached.cacheKey()
            ):
                prepared_pixmap = cached
            else:
                prepared_pixmap = cached if cached is not None else self._render_markup_pixmap()
                view.update_photo_pixels(prepared_pixmap)
            if self._canvas_view_kind == "processing" and self._markup_view_state is not None:
                self._restore_view_transform(self._markup_view_state)
            self._canvas_view_kind = "markup"
        else:
            prepared_pixmap = view.pixmap.copy()

        # Создаём кадрированную композицию по подготовленному изображению и рамке.
        format_info = self.format_combo.currentData()
        corner_settings = self._capture_corner_settings()
        comp_doc = self._build_composition_document(
            prepared_pixmap,
            view.crop_rect,
            format_info,
            corner_settings,
            update_protected_mask=True,
        )
        if comp_doc is None:
            QMessageBox.warning(
                self,
                "Создание рабочей копии",
                "Не удалось создать рабочую копию фотографии."
            )
            return

        self.markup_state_before_lock = self._snapshot_markup_view_state(prepared_pixmap)
        self._markup_view_state = self._capture_view_transform()
        self._locked_markup_snapshot = {
            "crop_rect": QRectF(view.crop_rect),
            "markup_ops": copy.deepcopy(getattr(view, "_markup_ops", [])),
            "export_format": copy.deepcopy(format_info),
            "corner": copy.deepcopy(corner_settings),
        }

        self.composition_document = comp_doc
        self._composition_initial_revision = comp_doc.revision
        self._composition_initial_fingerprint = self._background_document_fingerprint(comp_doc)
        self._composition_source_state = (
            (self.processing_document.document_id, self.processing_document.revision)
            if self.processing_document is not None
            else None
        )
        self._combo_format_when_locked = copy.deepcopy(format_info)
        self._editing_processing_while_locked = False
        self._restored_legacy_composition = False
        self.photo_document = comp_doc
        # Подключаем контроллер к зафиксированному документу для совместимости
        # с инструментами, вызываемыми напрямую после фиксации.
        self.processing_controller.set_document(comp_doc)
        self._processing_preview_active = False
        self._export_size = None
        self._export_cache = None
        working_pixmap = QPixmap.fromImage(
            self.composite_renderer.render(comp_doc)
        )

        self.markup_saved_zoom = view.zoom
        self.markup_saved_pan_x = view.pan_offset.x()
        self.markup_saved_pan_y = view.pan_offset.y()

        # Готовая композиция становится предпросмотром зафиксированного результата.
        self.working_pixmap = working_pixmap.copy()
        self.current_pixmap = working_pixmap.copy()
        self.update_file_preview(self.working_pixmap)

        view.update_photo_pixels(working_pixmap.copy())
        view.fit_photo()
        self._canvas_view_kind = "locked"
        self.background_source_pixmap = None
        self._set_background_mask_edit(None)
        view.background_mask = None
        view.composition_locked = True
        view.set_markup_enabled(False)
        view.set_processing_active(False)
        view.update()

        self._set_markup_controls_enabled(False)
        self.unlock_composition_button.setEnabled(True)

        # Остаёмся на этапе разметки с предпросмотром зафиксированной композиции,
        # чтобы пользователь мог сразу перейти к печати, экспорту или вернуться к правкам.
        if hasattr(self, "processing_dock"):
            self.processing_dock.hide()
        self.markup_dock.show()
        self.markup_dock.raise_()
        if self.mode_combo.currentText() != "Разметка":
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentText("Разметка")
            self.mode_combo.blockSignals(False)
        self._sync_mode_actions("markup")
        self._update_processing_brush_cursor()
        self.statusBar().showMessage(
            "Композиция зафиксирована. Можно перейти к печати, экспорту или вернуться к разметке/обработке."
        )

    # ------------------------------------------------------------------
    # Э5: интеграция разделов обработки и управления слоями с представлением.
    # ------------------------------------------------------------------
    def _on_processing_tab_changed(self, index):
        self.finish_background_brush()
        # Работа не должна теряться при смене раздела: незавершённые
        # настройки предпросмотра становятся пунктом единой истории, а не
        # тихо исчезают (для проявки сессия жила только до переключения).
        controller = getattr(self, "processing_controller", None)
        if controller is not None:
            # Смена вкладки во время рисования фиксирует мазок отдельной
            # записью; без жеста поведение прежнее (только pending).
            controller.finish_warp_gesture_if_open()
            if controller.has_pending():
                controller.accept_pending_as_history()
        sections = self.processing_section.registry.sections()
        if 0 <= index < len(sections):
            section_id = sections[index][0]
            if section_id != "background" and self.photo_view.background_brush_enabled:
                self.set_background_brush_type(
                    self.photo_view.background_brush_type, False
                )
        self.photo_view.update()

    def _on_canvas_layer_picked(self, layer_id):
        if self.photo_document is None:
            return
        try:
            layer = self.photo_document.get_layer(layer_id)
            self.statusBar().showMessage(f"Выбран слой: {layer.name}")
        except KeyError:
            pass

    def _sync_controller_after_background_change(self, result_pixmap):
        controller = getattr(self, "processing_controller", None)
        if controller is not None and controller.document() is self.photo_document:
            has_pending = controller.has_pending()
            controller.sync_from_document(emit_preview=False)
            if has_pending:
                result_pixmap = QPixmap.fromImage(controller.current_render())
        return result_pixmap

    def _show_warp_error(self, message):
        """Сообщить об отказе единственного backend пластики и оставить лог."""
        message = str(message)
        if message in self._shown_warp_errors:
            return
        self._shown_warp_errors.add(message)
        self.diagnostics.event("warp.user_error", message=message)
        QMessageBox.warning(
            self, "Ошибка пластики GEGL",
            f"Не удалось обработать мазок. Результат не переключён на другой движок.\n\n{message}\n\n"
            "Подробности сохранены в diagnostics.log.",
        )

    def _show_processing_preview(self, image):
        """Показывает предпросмотр обработки или актуальное состояние слоёв в центре."""
        pixmap = QPixmap.fromImage(image)
        has_pending = (
            getattr(self, "processing_controller", None) is not None
            and self.processing_controller.has_pending()
        )
        self._processing_preview_active = bool(has_pending)
        if not has_pending and self.photo_document is not None:
            self.current_pixmap = pixmap
            self.working_pixmap = pixmap.copy()
            self._background_composite_cache = None
            self._last_pixmap_layer_fingerprint = BrushSession.fingerprint(self.photo_document)
            if not getattr(self, "_eraser_gesture_active", False):
                self.update_file_preview(pixmap)
        if (
            getattr(self.photo_view, "markup_enabled", False)
            and not getattr(self.photo_view, "composition_locked", False)
        ):
            pixmap = self.photo_view.apply_markup_ops(
                pixmap, getattr(self.photo_view, "_markup_ops", [])
            )
        self.photo_view.update_photo_pixels(pixmap)

    def _show_interactive_processing_preview(self, image):
        """Показывает быстрый уменьшенный предпросмотр во время движения ползунка."""
        if image is None or image.isNull():
            return
        pixmap = QPixmap.fromImage(image)
        if (
            getattr(self.photo_view, "markup_enabled", False)
            and not getattr(self.photo_view, "composition_locked", False)
        ):
            pixmap = self.photo_view.apply_markup_ops(
                pixmap, getattr(self.photo_view, "_markup_ops", [])
            )
        self.photo_view.set_interactive_preview(pixmap)

    def _refresh_processing_view(self):
        """Перерисовывает центр с учётом и документа, и активного предпросмотра."""
        if self.photo_document is None:
            return
        controller = getattr(self, "processing_controller", None)
        if controller is not None and controller.document() is self.photo_document:
            image = controller.current_render()
            self._show_processing_preview(image)
            return
        self._processing_preview_active = False
        pixmap = QPixmap.fromImage(self.composite_renderer.render(self.photo_document))
        self.current_pixmap = pixmap
        self.working_pixmap = pixmap.copy()
        self.photo_view.update_photo_pixels(pixmap)

    def _on_clothing_changed(self):
        self._export_cache = None
        self._background_composite_cache = None
        self._forget_print_photo()
        self._refresh_processing_view()

    def _on_processing_committed(self):
        """Состояние слоёв/рецептов принято в документ: сбрасываем кэш экспорта/печати."""
        self._export_cache = None
        self._background_composite_cache = None
        self._forget_print_photo()

    @staticmethod
    def _document_has_processing_edits(document):
        if document is None:
            return False
        for layer in document.layers:
            if layer.metadata.get("role") == "clothing":
                return True
            if not is_neutral_recipe(layer.metadata.get(RECIPE_KEY)):
                return True
        return False

    def _has_unsaved_processing(self, *, post_lock_only=False):
        controller = getattr(self, "processing_controller", None)
        if post_lock_only:
            comp = self.composition_document
            if comp is None:
                return False
            if controller is not None and controller.document() is comp and controller.has_pending():
                return True
            if getattr(self, "_last_exported_doc_state", None) == (
                comp.document_id,
                comp.revision,
            ):
                return False
            return self._document_has_processing_edits(comp)

        if self.photo_document is None and self.processing_document is None:
            return False
        if controller is not None and controller.has_pending():
            return True

        comp = self.composition_document
        if comp is not None and self._has_post_lock_edits():
            if getattr(self, "_last_exported_doc_state", None) != (
                comp.document_id,
                comp.revision,
            ) and self._document_has_processing_edits(comp):
                return True

        proc = self.processing_document
        if proc is not None:
            if getattr(self, "_last_exported_processing_state", None) != (
                proc.document_id,
                proc.revision,
            ) and self._document_has_processing_edits(proc):
                return True
            return False

        doc = self.photo_document
        if doc is None:
            return False
        if getattr(self, "_last_exported_doc_state", None) == (
            doc.document_id,
            doc.revision,
        ):
            return False
        return self._document_has_processing_edits(doc)

    def _confirm_discard_processing(self, title, text, *, post_lock_only=False):
        """Защита от потери несохранённой обработки.

        Возвращает True, если можно продолжить (нет обработки, результат
        сохранён или пользователь явно отказался), False — если отменить.
        """
        if not self._has_unsaved_processing(post_lock_only=post_lock_only):
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(title)
        box.setText(text)
        save_label = (
            "Сохранить результат"
            if self.photo_view.composition_locked
            else "Сохранить проект"
        )
        save_btn = box.addButton(save_label, QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Отменить", QMessageBox.ButtonRole.RejectRole)
        discard_btn = box.addButton(
            "Продолжить без сохранения", QMessageBox.ButtonRole.DestructiveRole
        )
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_btn:
            if self.photo_view.composition_locked:
                self._last_export_succeeded = False
                self.export_composition()
                return bool(getattr(self, "_last_export_succeeded", False))
            self._last_project_save_succeeded = False
            self.save_project()
            return bool(getattr(self, "_last_project_save_succeeded", False))
        if clicked is discard_btn:
            return True
        return False

    def _processing_stroke_event(self, active, event, phase):
        """Роутер от манипулятора холста: штрих активной кисти обработки."""
        if not self._processing_stroke_active():
            if phase == "end":
                controller = getattr(self, "processing_controller", None)
                if getattr(self, "_warp_gesture_active", False):
                    self._warp_gesture_active = False
                    if controller is not None:
                        # Запись мазка в истории выполняется здесь же:
                        # запись и закрытие жеста без промежуточного рендера.
                        controller.end_warp_gesture()
                if getattr(self, "_eraser_gesture_active", False):
                    self._eraser_gesture_active = False
                    self._eraser_stamped_point = None
                    if controller is not None:
                        controller.end_gesture()
            return False
        try:
            return self._handle_processing_stroke(event, phase)
        finally:
            if phase == "end":
                controller = getattr(self, "processing_controller", None)
                was_eraser_gesture = getattr(self, "_eraser_gesture_active", False)
                was_warp_gesture = getattr(self, "_warp_gesture_active", False)
                self._eraser_gesture_active = False
                self._warp_gesture_active = False
                self._eraser_stamped_point = None
                if controller is not None and was_warp_gesture:
                    # После отпускания мыши: запись мазка в истории и один
                    # точный полноразмерный рендер (end_warp_gesture снимает
                    # прокси-кадры и фиксирует мазок отдельной записью).
                    controller.end_warp_gesture()
                if controller is not None and (
                    was_eraser_gesture or controller.active_section() == "eraser"
                ):
                    committed = controller.end_gesture()
                    if getattr(self.photo_view, "alpha_overlay", None) is not None:
                        self.photo_view.alpha_overlay = None
                        self.photo_view.update()
                    if committed is not None:
                        self._on_processing_committed()
                        self._sync_background_mask_after_eraser(
                            controller.active_layer()
                        )
                        if not self.current_pixmap.isNull():
                            self.update_file_preview(self.current_pixmap)

    def _update_processing_brush_cursor(self):
        """Показать контур кисти Пластики/Ретуши/Резинки под курсором.

        Радиус берётся из поля раздела и переводится в пиксели изображения
        так, чтобы диаметр на экране совпадал с реальной зоной действия
        кисти. Поэтому контур масштабируется вместе с зумом и одинаково
        выглядит на 700×900 и на 5472×3648.
        """
        view = getattr(self, "photo_view", None)
        controller = getattr(self, "processing_controller", None)
        section = getattr(self, "processing_section", None)
        if view is None or controller is None or section is None:
            return
        active = False
        radius = None
        softness = 0.0
        if controller.document() is not None and view.is_processing_active():
            tool = controller.active_tool()
            sec = controller.active_section()
            if tool == "warp_brush" and sec == "warp":
                radius, softness, active = section.warp_radius.value(), 0.0, True
            elif tool == "smooth_brush" and sec == "retouch":
                radius = section.retouch_radius.value()
                softness = section.retouch_strength.value() / 100.0
                active = True
            elif tool == "eraser_brush" and sec == "eraser":
                radius = section.eraser_radius.value()
                softness = section.eraser_softness.value() / 100.0
                active = True
        if active and not getattr(view, "service_elements_visible", True):
            active = False
        if not active or not radius:
            if view.processing_brush_cursor is not None:
                view.processing_brush_cursor = None
                # Возвращаем обычную стрелку: системный курсор был скрыт,
                # пока рисовался собственный контур.
                view.setCursor(
                    Qt.CursorShape.ArrowCursor
                    if not view.background_brush_enabled
                    else Qt.CursorShape.CrossCursor
                )
                view.update()
            return
        previous = view.processing_brush_cursor
        current = (float(radius), float(softness))
        if previous != current:
            view.processing_brush_cursor = current
        view._apply_processing_cursor_shape()
        view.update()

    def _processing_stroke_active(self):
        controller = getattr(self, "processing_controller", None)
        section = getattr(self, "processing_section", None)
        if controller is None or section is None or controller.document() is None:
            return False
        if not self.photo_view.is_processing_active():
            return False
        sec_id = controller.active_section()
        tool_id = controller.active_tool()
        if not (
            (sec_id == "warp" and tool_id == "warp_brush")
            or (sec_id == "retouch" and tool_id == "smooth_brush")
            or (sec_id == "eraser" and tool_id == "eraser_brush")
        ):
            return False
        layer_id = controller.active_layer()
        if layer_id is None:
            return False
        try:
            layer = controller.document().get_layer(layer_id)
        except (KeyError, ValueError):
            return False
        if sec_id == "eraser":
            # Резинка применима к любому пользовательскому слою (включая фон).
            return controller.can_erase(layer_id)
        return not is_protected(layer) and layer_role(layer) != BACKGROUND_ROLE

    def _refresh_alpha_overlay(self):
        """Сбросить временный альфа-оверлей холста.

        Резинка редактирует реальную маску активного слоя и сразу показывает
        нижележащие слои через композицию без принудительной оранжевой заливки.
        """
        view = getattr(self, "photo_view", None)
        if view is not None and view.alpha_overlay is not None:
            view.alpha_overlay = None
            view.update()

    def _sync_background_mask_after_eraser(self, layer_id):
        """Перенести правки резинки на ``working-image`` в ``background_mask_edit``.

        Без этого последующая смена цвета замены фона перезаписала бы
        стёртые резинкой участки исходной маской фона. Переносятся только
        фактически изменённые пиксели, не затрагивая растушёванные края.
        """
        if layer_id != "working-image":
            return
        if (
            getattr(self, "background_mask_edit", None) is None
            or getattr(self, "photo_document", None) is None
        ):
            return
        self._background_mask_layer_written = True
        self._sync_editor_after_history()

    def _processing_source_point(self, position):
        """Переводит точку вида в координаты изображения документа."""
        view = self.photo_view
        if view.image_rect.isEmpty() or view.pixmap.isNull():
            return None
        scale = view.image_rect.width() / view.pixmap.width()
        if scale <= 0:
            return None
        x = (position.x() - view.image_rect.x()) / scale
        y = (position.y() - view.image_rect.y()) / scale
        return (x, y)

    def _handle_processing_stroke(self, event, phase):
        """Штрих пластики/ретуши/резинки: start/move/end → координаты → диспетчер."""
        point = self._processing_source_point(event.position())
        if point is None:
            return True
        section = self.processing_section
        controller = self.processing_controller
        if phase == "start":
            self._processing_last_point = point
            if controller.active_section() == "warp":
                if getattr(self, "_warp_gesture_active", False):
                    # Самовосстановление: предыдущий жест не получил
                    # release (потеря фокуса окна и т.п.) — фиксируем его
                    # отдельной записью до начала нового мазка.
                    self._warp_gesture_active = False
                    controller.end_warp_gesture()
                # Каждый мазок пластики = один открытый жест = одна запись
                # истории (сегменты штампуются до отпускания кнопки).
                controller.begin_warp_gesture()
                self._warp_gesture_active = True
                controller.begin_interactive_preview(kind="warp")
                if not section.warp_protect.isChecked():
                    initial_strength = section.warp_strength.value()
                    if event.modifiers() & Qt.KeyboardModifier.AltModifier:
                        initial_strength = -initial_strength
                    controller.begin_warp_stroke(
                        point[0], point[1], section.warp_radius.value(), initial_strength
                    )
            if controller.active_section() == "eraser":
                # Один жест резинки = один пункт истории; начальная точка
                # применяется сразу при нажатии (включая одиночный клик).
                self._eraser_gesture_active = True
                base_mode = controller.eraser_mode()
                # Зажатая Alt инвертирует режим резинки: стирание ↔ восстановление.
                alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
                effective_mode = ("restore" if base_mode == "erase" else "erase") if alt else base_mode
                label = (
                    "Резинка (восстановление)"
                    if effective_mode == "restore"
                    else "Резинка"
                )
                controller.begin_gesture(label)
                radius = section.eraser_radius.value()
                softness = section.eraser_softness.value()
                controller.erase_stroke(
                    point[0], point[1], point[0], point[1], radius, softness / 100.0,
                    mode=effective_mode,
                )
                self._eraser_stamped_point = point
                alpha = controller.layer_alpha_at(
                    None, int(round(point[0])), int(round(point[1]))
                )
                if alpha is not None and hasattr(section, "eraser_alpha_label"):
                    section.eraser_alpha_label.setText(f"Альфа в точке: {alpha}")
                return True
        last = getattr(self, "_processing_last_point", point)
        if controller.active_section() == "eraser":
            # Один жест мыши = один пункт истории: дельты всех сегментов
            # мазка объединяются в одну запись через открытый жест.
            # На release в той же точке повторно не штампуем, чтобы не
            # удваивать мягкий край кисти и не делать лишний рендер.
            stamped = getattr(self, "_eraser_stamped_point", None)
            if phase != "end" or stamped != point:
                radius = section.eraser_radius.value()
                softness = section.eraser_softness.value()
                base_mode = controller.eraser_mode()
                # Зажатая Alt инвертирует режим резинки: стирание ↔ восстановление.
                alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
                effective_mode = ("restore" if base_mode == "erase" else "erase") if alt else base_mode
                controller.erase_stroke(
                    last[0], last[1], point[0], point[1], radius, softness / 100.0,
                    mode=effective_mode,
                )
                self._eraser_stamped_point = point
            alpha = controller.layer_alpha_at(
                None, int(round(point[0])), int(round(point[1]))
            )
            if alpha is not None and hasattr(section, "eraser_alpha_label"):
                section.eraser_alpha_label.setText(f"Альфа в точке: {alpha}")
            self._processing_last_point = point
            return True
        if controller.active_section() == "warp":
            if not controller.is_warp_gesture_open():
                # Жест уже завершён посреди нажатия (Ctrl+Z, потеря фокуса
                # окна и т.п.): остаток нажатия не штампуется: без новой
                # записи истории и без изменения изображения — до нового
                # нажатия, которое начинает новый жест.
                return True
            radius = section.warp_radius.value()
            strength = section.warp_strength.value()
            protect = section.warp_protect.isChecked()
            # Для пластики Alt меняет направление деформации на обратное.
            if (not protect
                    and event.modifiers() & Qt.KeyboardModifier.AltModifier):
                strength = -strength
            # На release в той же точке нулевой сегмент не штампуется
            # (зеркало резинки): идентичность пикселей сохраняется, а после
            # Ctrl+Z во время рисования не создаётся мусорная запись.
            if phase != "end" or last != point:
                if protect:
                    # Защитная кисть остаётся набором отдельных круговых зон.
                    section.dispatcher.brush_stroke(
                        "warp", last[0], last[1], point[0], point[1],
                        radius, strength, protect=True)
                else:
                    controller.add_warp_point(point[0], point[1])
        else:
            radius = section.retouch_radius.value()
            strength = section.retouch_strength.value()
            section.dispatcher.brush_stroke(
                "retouch", last[0], last[1], point[0], point[1],
                radius, strength)
        self._processing_last_point = point
        return True

    def unlock_composition(self):
        self.finish_background_brush()
        if self._defer_until_brush_finished("unlock-composition", self.unlock_composition):
            return False
        # Снятие фиксации сохраняет всю полнокадровую обработку (слои, рецепты,
        # маски, историю). Подтверждение требуется только при правках, сделанных
        # напрямую поверх кадрированной копии после фиксации (или в legacy-проекте).
        if self._has_post_lock_edits():
            if not self._confirm_discard_processing(
                "Вернуться к разметке",
                "Изменения, выполненные поверх зафиксированной кадрированной копии, "
                "будут потеряны. Сохранить результат перед возвратом?",
                post_lock_only=True,
            ):
                return False

        prev_output = self.composition_document or self.photo_document
        baseline_format = (
            self._combo_format_when_locked
            if self._combo_format_when_locked is not None
            else (prev_output.metadata.get("export_format") if prev_output is not None else None)
        )
        format_changed = (
            prev_output is not None
            and baseline_format != self.format_combo.currentData()
        )
        state = self.markup_state_before_lock
        view = self.photo_view

        # Если пользователь уже редактировал полнокадровый документ в режиме
        # «Обработка» при активной фиксации, фиксируем свежие правки в сессии.
        if self._editing_processing_while_locked and self.processing_document is not None:
            if self._canvas_view_kind == "processing" and not view.pixmap.isNull():
                self._processing_view_state = self._capture_view_transform()
            self._flush_processing_for_markup(disable_brush=True)
            self._capture_processing_session(detach_feather=False)
        elif self.processing_document is not None and self._processing_session is not None:
            self._restore_processing_session(emit_preview=False)
        elif hasattr(self, "original_pixmap") and not self.original_pixmap.isNull():
            # Разблокировка legacy-проекта, сохранённого без полнокадрового документа.
            self.processing_document = self._create_processing_document(
                self.original_pixmap, self.current_photo_path
            )
            self.photo_document = self.processing_document
            self.background_source_pixmap = None
            self._set_background_mask_edit(None)
            self.background_protected_mask = None
            view.background_mask = None
            if getattr(self, "processing_controller", None) is not None:
                self.processing_controller.set_document(self.processing_document)
            self._capture_processing_session(detach_feather=False)
        else:
            self.photo_document = None
            self.working_pixmap = None
            self.background_source_pixmap = None
            self._set_background_mask_edit(None)
            self.background_protected_mask = None
            view.background_mask = None
            if getattr(self, "processing_controller", None) is not None:
                self.processing_controller.set_document(None)

        self.markup_state_before_lock = None
        self._locked_markup_snapshot = None
        self.composition_document = None
        self._composition_initial_revision = None
        self._composition_initial_fingerprint = None
        self._composition_source_state = None
        self._combo_format_when_locked = None
        self._editing_processing_while_locked = False
        self._restored_legacy_composition = False
        self._export_size = None
        self._export_cache = None
        self._forget_print_photo()
        self._processing_preview_active = False

        if view.background_brush_enabled:
            self.set_background_brush_type(view.background_brush_type, False)
        controller = getattr(self, "processing_controller", None)
        if controller is not None:
            controller.set_active_tool(None)

        if state is not None:
            markup_ops = copy.deepcopy(state.get("markup_ops", []))
            view._markup_ops = markup_ops
            if self.processing_document is not None:
                restored_pixmap = self._render_markup_pixmap(ops=markup_ops)
            else:
                restored_pixmap = state["pixmap"].copy()
            view.update_photo_pixels(restored_pixmap)
            self.current_pixmap = restored_pixmap.copy()
            view.crop_rect = QRectF(state["crop_rect"])
            view.left_eye = QPointF(state["left_eye"]) if state["left_eye"] is not None else None
            view.right_eye = QPointF(state["right_eye"]) if state["right_eye"] is not None else None
            view.head_top = QPointF(state["head_top"]) if state["head_top"] is not None else None
            view.chin = QPointF(state["chin"]) if state["chin"] is not None else None
            view.face_rect = QRectF(state["face_rect"]) if state["face_rect"] is not None else None
            view.rotation_angle = state["rotation_angle"]
            view.zoom = state["zoom"]
            view.fit_scale = state["fit_scale"]
            view.pan_offset = QPointF(state["pan_offset"])
            view._auto_fit = state["auto_fit"]
            view._view_metrics = state["view_metrics"]
            view._update_image_geometry()
            view.crop_ratio_locked = state["crop_ratio_locked"]
            view.margin_fit_applied = state["margin_fit_applied"]
            view.show_markup_points = state["show_markup_points"]
            view.set_tool(state["active_tool"])
            self._markup_view_state = self._capture_view_transform()
            self._canvas_view_kind = "markup"
            self.update_file_preview(restored_pixmap)

        view.composition_locked = False
        if format_changed:
            # Новый выбор не менял зафиксированный документ. Применяем его
            # к рамке только после возвращения в разметку.
            self.on_format_selected(self.format_combo.currentIndex())
        view.update()

        self._set_markup_controls_enabled(True)
        self.unlock_composition_button.setEnabled(False)

        self.change_mode("markup")
        self._refresh_history_panel()
        self.statusBar().showMessage(
            "Разметка снова доступна. Выполненная обработка сохранена."
        )
        return True
    def reset_markup(self):
        self.photo_view.reset_marks()

        # После сброса разметки разрешаем свободное изменение рамки.
        self.photo_view.crop_ratio_locked = False
        self.photo_view.margin_fit_applied = False

        self.photo_view.create_initial_crop()
        self.photo_view.update()
        self.set_markup_tool("move")
        self.statusBar().showMessage(
            "Разметка сброшена. Рамка возвращена в исходное положение."
        )

    def open_photo(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Выбрать фотографию",
            "",
            "Изображения (*.jpg *.jpeg *.png *.bmp *.webp *.tif *.tiff)"
        )
        if path:
            self.load_photo(path)



    def copy_dropped_photos(self, paths):
        # Проверяем, выбрана ли текущая папка.
        if not self.current_folder or not os.path.isdir(self.current_folder):
            QMessageBox.warning(
                self,
                "Нет выбранной папки",
                "Сначала выберите папку для фотографий."
            )
            return

        copied_count = 0
        skipped_count = 0

        # Обрабатываем каждый перетащенный файл или папку.
        for source_path in paths:

            # Если перетащена папка — копируем её целиком.
            if os.path.isdir(source_path):
                folder_name = os.path.basename(
                    os.path.normpath(source_path)
                )

                destination_path = os.path.join(
                    self.current_folder,
                    folder_name
                )

                # Не копируем папку саму в себя.
                source_absolute = os.path.abspath(source_path)
                destination_absolute = os.path.abspath(destination_path)

                if (
                    source_absolute == destination_absolute
                    or destination_absolute.startswith(
                        source_absolute + os.sep
                    )
                ):
                    skipped_count += 1
                    continue

                # Если папка с таким названием уже существует,
                # предлагаем пользователю выбрать другое имя.
                if os.path.exists(destination_path):
                    new_name, accepted = QInputDialog.getText(
                        self,
                        "Папка уже существует",
                        f"Папка «{folder_name}» уже существует.\n"
                        "Введите новое название:"
                    )

                    if not accepted or not new_name.strip():
                        skipped_count += 1
                        continue

                    new_name = new_name.strip()

                    # Проверяем, что введено именно название папки.
                    if (
                        new_name in (".", "..")
                        or os.path.basename(new_name) != new_name
                        or any(char in new_name for char in '<>:"/\\|?*')
                    ):
                        QMessageBox.warning(
                            self,
                            "Неверное название",
                            "Введите корректное название папки."
                        )
                        skipped_count += 1
                        continue

                    destination_path = os.path.join(
                        self.current_folder,
                        new_name
                    )

                    # Не перезаписываем существующие файлы и папки.
                    if os.path.exists(destination_path):
                        QMessageBox.warning(
                            self,
                            "Папка уже существует",
                            "Папка с таким названием тоже уже существует."
                        )
                        skipped_count += 1
                        continue

                try:
                    # Копируем папку полностью, включая вложенные папки.
                    shutil.copytree(source_path, destination_path)
                    copied_count += 1
                except OSError as error:
                    QMessageBox.warning(
                        self,
                        "Ошибка копирования",
                        f"Не удалось скопировать папку:\n{error}"
                    )
                    skipped_count += 1

            # Если перетащен отдельный файл.
            elif os.path.isfile(source_path):

                # Принимаем только поддерживаемые изображения.
                if not source_path.lower().endswith(IMAGE_EXTENSIONS):
                    skipped_count += 1
                    continue

                destination_path = os.path.join(
                    self.current_folder,
                    os.path.basename(source_path)
                )

                # Не копируем файл сам в себя и не перезаписываем существующий.
                if (
                    os.path.abspath(source_path)
                    == os.path.abspath(destination_path)
                    or os.path.exists(destination_path)
                ):
                    skipped_count += 1
                    continue

                try:
                    shutil.copy2(source_path, destination_path)
                    copied_count += 1
                except OSError:
                    skipped_count += 1

        # Обновляем сетку фотографий.
        self.load_folder_images(self.current_folder)

        self.statusBar().showMessage(
            f"Скопировано: {copied_count}, пропущено: {skipped_count}"
        )



    # -----------------------------------------------------
    # ПЕРЕМЕЩЕНИЕ ФОТОГРАФИЙ В ДРУГУЮ ПАПКУ
    # -----------------------------------------------------

    def move_photos_to_folder(self, source_paths, destination_folder):
        moved_count = 0

        for source_path in source_paths:
            if not os.path.isfile(source_path):
                continue

            destination_path = os.path.join(
                destination_folder,
                os.path.basename(source_path)
            )

            # Не перемещаем файл в ту же папку.
            if os.path.abspath(source_path) == os.path.abspath(destination_path):
                continue

            # Не перезаписываем существующие файлы.
            if os.path.exists(destination_path):
                continue

            try:
                shutil.move(source_path, destination_path)
                moved_count += 1

                # Если переместили открытую фотографию,
                # обновляем путь к ней.
                if (
                    self.current_photo_path
                    and os.path.abspath(self.current_photo_path)
                    == os.path.abspath(source_path)
                ):
                    self.current_photo_path = destination_path

            except OSError:
                continue

        # Обновляем список фотографий текущей папки.
        if self.current_folder and os.path.isdir(self.current_folder):
            self.load_folder_images(self.current_folder)

        self.statusBar().showMessage(
            f"Перемещено фотографий: {moved_count}"
        )

    # -----------------------------------------------------
    # ЗАГРУЗКА МИНИАТЮР ТОЛЬКО ДЛЯ ВИДИМОЙ ЧАСТИ СЕТКИ
    # -----------------------------------------------------

    def _visible_thumbnail_range(self):
        """Find all rows intersecting the viewport, even for a wide icon grid.

        PhotoGrid is a static, wrapping, uniformly sized, left-to-right grid;
        item tops and bottoms are therefore monotonic in model order. Binary
        searches avoid probing every item in folders containing many photos.
        """
        count = self.files_list.count()
        viewport = self.files_list.viewport()
        if not count or not self.files_list.isVisible() or viewport.height() <= 0:
            return None

        def rect(index):
            return self.files_list.visualItemRect(self.files_list.item(index))

        if rect(0).isEmpty() or rect(count - 1).isEmpty():
            return None  # Qt has not laid out the list yet; a resize/show retries.
        low, high = 0, count
        while low < high:
            middle = (low + high) // 2
            if rect(middle).bottom() < 0:
                low = middle + 1
            else:
                high = middle
        first = low
        low, high = first, count
        while low < high:
            middle = (low + high) // 2
            if rect(middle).top() < viewport.height():
                low = middle + 1
            else:
                high = middle
        last = low - 1
        if first >= count or last < first:
            return None
        columns = max(1, viewport.width() // ITEM_WIDTH + 1)
        return max(0, first - columns), min(count - 1, last + 2 * columns)

    def load_visible_thumbnails(self):
        visible_range = self._visible_thumbnail_range()
        if visible_range is None:
            return
        self.last_visible_range = visible_range
        first_index, last_index = visible_range
        for index in range(first_index, last_index + 1):
            path = self.photo_files[index]
            item = self.items_by_path.get(path)
            if item is None:
                continue
            stamp = _thumbnail_file_stamp(path)
            if not item.icon().isNull() and self._thumbnail_item_stamps.get(path) == stamp:
                continue
            if not item.icon().isNull():
                item.setIcon(QIcon())
                self._thumbnail_item_stamps.pop(path, None)

            cached = self._thumbnail_cache.get(path)
            if cached is not None and cached[0] == stamp and stamp is not None:
                self._thumbnail_cache.move_to_end(path)
                item.setIcon(cached[1])
                item.setText(os.path.basename(path))
                self._thumbnail_item_stamps[path] = stamp
                continue
            if cached is not None:
                self._thumbnail_cache.pop(path, None)
            if path in self._thumbnail_failures and self._thumbnail_failures[path] == stamp:
                continue
            if stamp is None:
                self._thumbnail_failures[path] = stamp
                item.setText(os.path.basename(path) + "\nОшибка")
                continue
            token = (self._thumbnail_generation, stamp)
            if self.loading_paths.get(path) == token:
                continue
            self.loading_paths[path] = token
            self.thread_pool.start(ThumbnailTask(path, self.thumbnail_signals, *token, self.diagnostics))

    def schedule_thumbnail_loading(self, *_args):
        # A single timer, not one timer per scroll event.
        self.thumbnail_timer.start()

    def on_thumbnail_loaded(self, path, image, generation, stamp):
        token = (generation, stamp)
        if self.loading_paths.get(path) != token:
            return  # an older task must not clear a newer request
        del self.loading_paths[path]
        if generation != self._thumbnail_generation or self._brush_closed:
            return
        item = self.items_by_path.get(path)
        if item is None:
            return
        if _thumbnail_file_stamp(path) != stamp:
            # The file was replaced while the worker was decoding it.
            self.schedule_thumbnail_loading()
            return
        if image is None or image.isNull():
            self._thumbnail_failures[path] = stamp
            item.setText(os.path.basename(path) + "\nОшибка")
            return
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            self._thumbnail_failures[path] = stamp
            item.setText(os.path.basename(path) + "\nОшибка")
            return
        icon = QIcon(pixmap)
        item.setIcon(icon)  # QListWidget emits dataChanged for this item only.
        item.setText(os.path.basename(path))
        self._thumbnail_failures.pop(path, None)
        self._thumbnail_item_stamps[path] = stamp
        self._thumbnail_cache[path] = (stamp, icon)
        self._thumbnail_cache.move_to_end(path)
        while len(self._thumbnail_cache) > THUMBNAIL_CACHE_LIMIT:
            self._thumbnail_cache.popitem(last=False)

    def on_folder_selected(self, index):
        folder = self.folder_model.filePath(index)
        if not os.path.isdir(folder):
            return
        self.current_folder = folder
        self.settings.setValue("last_folder", folder)        
        self.load_folder_images(folder)

    # -----------------------------------------------------
    # ЗАГРУЗКА СПИСКА ФОТОГРАФИЙ В ВЫБРАННОЙ ПАПКЕ
    # -----------------------------------------------------

    def load_folder_images(self, folder):

        # Queued jobs belong to the previous model. Running jobs may finish,
        # but their generation can no longer update or clear new items.
        self.thumbnail_timer.stop()
        self._thumbnail_generation += 1
        self.thread_pool.clear()
        self.loading_paths.clear()
        self._thumbnail_item_stamps.clear()
        self._thumbnail_failures.clear()

        # Очищаем старый список фотографий.
        self.files_list.clear()

        self.photo_files.clear()
        self.items_by_path.clear()

        # Сбрасываем запомненный видимый диапазон.
        self.last_visible_range = (-1, -1)

        try:
            filenames = sorted(
                os.listdir(folder),
                key=str.lower
            )

        except OSError as error:
            QMessageBox.warning(
                self,
                "Ошибка",
                f"Не удалось прочитать папку:\n{error}"
            )
            return

        # Создаём элементы сетки без загрузки миниатюр.
        for filename in filenames:

            if not filename.lower().endswith(IMAGE_EXTENSIONS):
                continue

            path = os.path.join(folder, filename)

            if not os.path.isfile(path):
                continue

            self.photo_files.append(path)

            # Создаём пустой элемент сетки.
            item = QListWidgetItem(filename)

            # Сохраняем полный путь к фотографии.
            item.setData(
                Qt.ItemDataRole.UserRole,
                path
            )

            # Задаём размер ячейки.
            item.setSizeHint(
                QSize(ITEM_WIDTH, ITEM_HEIGHT)
            )

            self.files_list.addItem(item)

            # Запоминаем связь пути с элементом сетки.
            self.items_by_path[path] = item

        # Если фотографии найдены.
        if self.photo_files:

            # Выделяем первую фотографию.
            self.files_list.setCurrentRow(0)

            # Сохраняем прежнее поведение:
            # при выборе папки первая фотография открывается автоматически.
            self.load_photo(self.photo_files[0])

            self.statusBar().showMessage(
                f"Найдено фотографий: {len(self.photo_files)}"
            )

            # Let the grid finish its layout before querying visible cells.
            self.schedule_thumbnail_loading()

        else:
            self.file_preview.setText("Предпросмотр")

            self.statusBar().showMessage(
                "В выбранной папке нет фотографий"
            )

            
    def open_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Выбрать папку с фотографиями"
        )
        if not folder:
            return
        self.current_folder = folder
        self.load_folder_images(folder)

    # -----------------------------------------------------
    # ВЫБОР ФОТОГРАФИИ В СЕТКЕ БЕЗ ЕЁ ОТКРЫТИЯ
    # -----------------------------------------------------

    # -----------------------------------------------------
    # ВЫБОР ФОТОГРАФИИ И ОБНОВЛЕНИЕ ПРЕДПРОСМОТРА
    # -----------------------------------------------------

    def on_current_item_changed(self, current, previous):

        if current is None:
            return

        path = current.data(Qt.ItemDataRole.UserRole)

        if not path:
            return

        # This preview also decodes synchronously, before a double click opens
        # the editor. Record it separately so the last started stage is visible.
        with self.diagnostics.trace(
            "grid.selection_preview", path,
            thumbnails_active=self.thread_pool.activeThreadCount(),
            thumbnails_pending=len(self.loading_paths),
        ) as trace:
            with trace.stage("file_stat"):
                exists = os.path.isfile(path)
            if not exists:
                trace.set_result(outcome="missing")
                return
            with trace.stage("decode"):
                preview_pixmap = QPixmap(path)
            if not preview_pixmap.isNull():
                with trace.stage("scale_preview"):
                    self.update_file_preview(preview_pixmap)
                trace.set_result(width=preview_pixmap.width(), height=preview_pixmap.height())
            else:
                trace.set_result(outcome="unreadable")

        # Обновляем строку состояния.
        self.statusBar().showMessage(
            f"Выбрано: {os.path.basename(path)}"
        )

    # -----------------------------------------------------
    # ОТКРЫТИЕ ФОТОГРАФИИ ДВОЙНЫМ ЩЕЛЧКОМ
    # -----------------------------------------------------

    def open_selected_photo(self, item=None):

        # Если элемент передан двойным щелчком — используем его.
        # Иначе берём текущую выделенную фотографию.
        if item is None:
            item = self.files_list.currentItem()

        if item is None:
            return

        path = item.data(Qt.ItemDataRole.UserRole)

        if path:
            with self.diagnostics.trace(
                "grid.open_selected", path,
                thumbnails_active=self.thread_pool.activeThreadCount(),
                thumbnails_pending=len(self.loading_paths),
            ) as trace:
                with trace.stage("file_stat"):
                    exists = os.path.isfile(path)
                if exists:
                    with trace.stage("open_photo"):
                        self.load_photo(path)
                else:
                    trace.set_result(outcome="missing")

    def photo_grid_has_focus(self):
        """Проверяет, находится ли фокус на сетке фотографий или дереве папок."""
        focused_widget = QApplication.focusWidget()

        if focused_widget is None:
            return False

        return (
            focused_widget is self.files_list
            or self.files_list.isAncestorOf(focused_widget)
            or focused_widget is self.folder_tree
            or self.folder_tree.isAncestorOf(focused_widget)
        )

    # -----------------------------------------------------
    # КОНТЕКСТНОЕ МЕНЮ ФОТОГРАФИЙ
    # -----------------------------------------------------

    def show_photo_context_menu(self, position):

        # Проверяем, щёлкнули по фотографии или по пустому месту.
        item = self.files_list.itemAt(position)

        # Если фотография не была выделена, выделяем только её.
        if item is not None and not item.isSelected():
            self.files_list.clearSelection()
            self.files_list.setCurrentItem(item)
            item.setSelected(True)

        # Получаем список выделенных фотографий.
        selected_items = self.files_list.selectedItems()

        # Создаём контекстное меню.
        menu = QMenu(self)

        # Если щёлкнули по фотографии, показываем команды для неё.
        if item is not None and selected_items:

            menu.addAction(
                f"Выбрано фотографий: {len(selected_items)}"
            ).setEnabled(False)

            menu.addSeparator()

            # Открытие фотографии.
            open_action = menu.addAction("Открыть фотографию")
            open_action.triggered.connect(
                self.open_selected_photo
            )

            # Копирование.
            copy_action = menu.addAction("Копировать")
            copy_action.triggered.connect(
                self.copy_selected_photos
            )

            # Вырезание.
            cut_action = menu.addAction("Вырезать")
            cut_action.triggered.connect(
                self.cut_selected_photos
            )

            menu.addSeparator()

            # Удаление.
            delete_action = menu.addAction("Удалить")
            delete_action.triggered.connect(
                self.delete_selected_photos
            )

            # Переименование доступно только для одной фотографии.
            rename_action = menu.addAction("Переименовать")
            rename_action.setEnabled(
                len(selected_items) == 1
            )
            rename_action.triggered.connect(
                self.rename_selected_photo
            )

            menu.addSeparator()

        # Вставка доступна и при щелчке по пустому месту.
        paste_action = menu.addAction("Вставить")
        paste_action.setEnabled(
            bool(getattr(self, "copied_photo_paths", []))
        )
        paste_action.triggered.connect(
            self.paste_photos
        )

        menu.addSeparator()

        # Создание папки доступно в любом месте сетки.
        new_folder_action = menu.addAction("Создать папку")
        new_folder_action.triggered.connect(
            self.create_new_folder
        )

        # Показываем меню в месте щелчка.
        menu.exec(
            self.files_list.viewport().mapToGlobal(position)
        )

    # -----------------------------------------------------
    # ПОДГОТОВКА ФОТОГРАФИЙ К КОПИРОВАНИЮ
    # -----------------------------------------------------

    def copy_selected_photos(self):

        selected_items = self.files_list.selectedItems()

        if not selected_items:
            return

        self.copied_photo_paths = []

        # Запоминаем, что выбран режим копирования.
        self.cut_mode = False

        for item in selected_items:
            path = item.data(Qt.ItemDataRole.UserRole)

            if path and os.path.isfile(path):
                self.copied_photo_paths.append(path)

        self.statusBar().showMessage(
            f"Подготовлено к копированию: "
            f"{len(self.copied_photo_paths)} фотографий"
        )

    # -----------------------------------------------------
    # ПОДГОТОВКА ФОТОГРАФИЙ К ПЕРЕМЕЩЕНИЮ (ВЫРЕЗАНИЕ)
    # -----------------------------------------------------

    def cut_selected_photos(self):

        selected_items = self.files_list.selectedItems()

        if not selected_items:
            return

        self.copied_photo_paths = []

        # Запоминаем, что выбран режим перемещения.
        self.cut_mode = True

        for item in selected_items:
            path = item.data(Qt.ItemDataRole.UserRole)

            if path and os.path.isfile(path):
                self.copied_photo_paths.append(path)

        self.statusBar().showMessage(
            f"Подготовлено к перемещению: "
            f"{len(self.copied_photo_paths)} фотографий"
        )

    # -----------------------------------------------------
    # УДАЛЕНИЕ ВЫБРАННЫХ ФОТОГРАФИЙ
    # -----------------------------------------------------

    def delete_selected_photos(self):

        selected_items = self.files_list.selectedItems()

        if not selected_items:
            return

        # Получаем пути выбранных фотографий.
        paths = []

        for item in selected_items:
            path = item.data(Qt.ItemDataRole.UserRole)

            if path and os.path.isfile(path):
                paths.append(path)

        if not paths:
            return

        # Обязательно спрашиваем подтверждение.
        answer = QMessageBox.question(
            self,
            "Удаление фотографий",
            f"Переместить выбранные фотографии в Корзину ({len(paths)} шт.)?",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        # Структура для вызова системной функции Windows.
        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR),
                ("fFlags", wintypes.WORD),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", wintypes.LPVOID),
                ("lpszProgressTitle", wintypes.LPCWSTR),
            ]

        deleted_count = 0
        failed_paths = []

        for path in paths:
            try:
                # Подготавливаем путь для Windows.
                source_buffer = ctypes.create_unicode_buffer(
                    path + "\0\0"
                )

                operation = SHFILEOPSTRUCTW()
                operation.hwnd = None

                # FO_DELETE — операция удаления.
                operation.wFunc = 3

                operation.pFrom = ctypes.cast(
                    source_buffer,
                    wintypes.LPCWSTR
                )

                operation.pTo = None

                # Разрешаем перемещение в Корзину.
                # Отключаем лишние системные запросы.
                operation.fFlags = (
                    0x0040 |  # FOF_ALLOWUNDO
                    0x0010 |  # FOF_NOCONFIRMATION
                    0x0004 |  # FOF_SILENT
                    0x0400    # FOF_NOERRORUI
                )

                operation.fAnyOperationsAborted = False
                operation.hNameMappings = None
                operation.lpszProgressTitle = None

                # Вызываем системную функцию Windows.
                result = ctypes.windll.shell32.SHFileOperationW(
                    ctypes.byref(operation)
                )

                if result == 0 and not operation.fAnyOperationsAborted:
                    deleted_count += 1

                    # Если удалили открытую фотографию, очищаем редактор.
                    if (
                        self.current_photo_path
                        and os.path.abspath(self.current_photo_path)
                        == os.path.abspath(path)
                    ):
                        self.current_photo_path = None
                        self.current_pixmap = QPixmap()
                        self.photo_view.set_photo(QPixmap())
                        self.file_preview.setText("Предпросмотр")

                else:
                    failed_paths.append(
                        f"{os.path.basename(path)} (код {result})"
                    )

            except Exception as error:
                failed_paths.append(
                    f"{os.path.basename(path)} ({error})"
                )

        # Обновляем список фотографий.
        if self.current_folder:
            self.load_folder_images(self.current_folder)

        self.statusBar().showMessage(
            f"Перемещено в Корзину: {deleted_count}"
        )

        # Показываем файлы, которые не удалось переместить.
        if failed_paths:
            QMessageBox.warning(
                self,
                "Не удалось переместить в Корзину",
                "Не удалось обработать следующие файлы:\n\n"
                + "\n".join(failed_paths)
            )

    # -----------------------------------------------------
    # ПЕРЕИМЕНОВАНИЕ ВЫБРАННОЙ ФОТОГРАФИИ
    # -----------------------------------------------------

    def rename_selected_photo(self):

        selected_items = self.files_list.selectedItems()

        # Переименовывать можно только одну фотографию.
        if len(selected_items) != 1:
            return

        selected_item = selected_items[0]

        old_path = selected_item.data(
            Qt.ItemDataRole.UserRole
        )

        if not old_path or not os.path.isfile(old_path):
            return

        old_name = os.path.basename(old_path)

        new_name, accepted = QInputDialog.getText(
            self,
            "Переименование фотографии",
            "Новое имя файла:",
            text=old_name
        )

        if not accepted or not new_name.strip():
            return

        new_name = new_name.strip()

        # Проверяем запрещённые Windows символы.
        invalid_chars = '<>:"/\\|?*'

        if any(char in new_name for char in invalid_chars):
            QMessageBox.warning(
                self,
                "Недопустимое название",
                "Название содержит запрещённые символы."
            )
            return

        new_path = os.path.join(
            os.path.dirname(old_path),
            new_name
        )

        if os.path.exists(new_path):
            QMessageBox.warning(
                self,
                "Файл существует",
                "Файл с таким названием уже существует."
            )
            return

        try:
            os.rename(old_path, new_path)

            # Если переименовали открытую фотографию,
            # обновляем путь к ней.
            if (
                self.current_photo_path
                and os.path.abspath(self.current_photo_path)
                == os.path.abspath(old_path)
            ):
                self.current_photo_path = new_path

            # Обновляем список фотографий.
            self.load_folder_images(self.current_folder)

            self.statusBar().showMessage(
                f"Переименовано: {new_name}"
            )

        except OSError as error:
            QMessageBox.warning(
                self,
                "Ошибка переименования",
                str(error)
            )

    def create_new_folder(self):
        from PySide6.QtWidgets import QInputDialog

        # Запрашиваем название новой папки.
        folder_name, accepted = QInputDialog.getText(
            self,
            "Новая папка",
            "Введите название папки:"
        )

        if not accepted or not folder_name.strip():
            return

        folder_name = folder_name.strip()

        # Запрещаем недопустимые символы Windows.
        invalid_chars = '<>:"/\\|?*'

        if any(char in folder_name for char in invalid_chars):
            QMessageBox.warning(
                self,
                "Недопустимое название",
                "Название содержит запрещённые символы."
            )
            return

        # Формируем полный путь новой папки.
        new_path = os.path.join(
            self.current_folder,
            folder_name
        )

        # Проверяем, нет ли папки с таким названием.
        if os.path.exists(new_path):
            QMessageBox.warning(
                self,
                "Папка существует",
                "Папка с таким названием уже существует."
            )
            return

        try:
            # Создаём папку.
            os.makedirs(new_path)

            # Обновляем список фотографий.
            self.load_folder_images(self.current_folder)

            self.statusBar().showMessage(
                f"Создана папка: {folder_name}"
            )

        except OSError as error:
            QMessageBox.warning(
                self,
                "Ошибка",
                f"Не удалось создать папку:\n{error}"
            )

    def paste_photos(self):
        # Получаем список фотографий из буфера обмена.
        paths = getattr(self, "copied_photo_paths", [])

        if not paths:
            return

        copied_count = 0
        cut_mode = getattr(self, "cut_mode", False)

        for source_path in paths:
            if not os.path.isfile(source_path):
                continue

            destination_path = os.path.join(
                self.current_folder,
                os.path.basename(source_path)
            )

            # Не копируем файл сам в себя.
            if os.path.abspath(source_path) == os.path.abspath(destination_path):
                continue

            # Проверяем, существует ли файл с таким именем.
            if os.path.exists(destination_path):

                answer = QMessageBox.question(
                    self,
                    "Файл уже существует",
                    f"Файл с именем «{os.path.basename(source_path)}» "
                    "уже существует в этой папке.\n\nЗаменить его?",
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No
                    | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.No
                )

                # Отмена — прекращаем вставку.
                if answer == QMessageBox.StandardButton.Cancel:
                    break

                # Нет — пропускаем этот файл.
                if answer == QMessageBox.StandardButton.No:
                    continue

                # Да — заменяем существующий файл.
                try:
                    shutil.copy2(source_path, destination_path)

                    # При вырезании удаляем исходник только после успешного копирования.
                    if cut_mode:
                        os.remove(source_path)

                    copied_count += 1

                except OSError as error:
                    QMessageBox.warning(
                        self,
                        "Ошибка вставки",
                        f"Не удалось заменить файл:\n{error}"
                    )

                continue

            # Если файла нет, выполняем обычную вставку.
            try:
                if cut_mode:
                    shutil.move(source_path, destination_path)
                else:
                    shutil.copy2(source_path, destination_path)

                copied_count += 1

            except OSError as error:
                QMessageBox.warning(
                    self,
                    "Ошибка вставки",
                    f"Не удалось вставить файл:\n{error}"
                )

        # После вырезания оставляем в буфере только ещё не перемещённые файлы.
        if cut_mode:
            self.copied_photo_paths = [
                path for path in paths
                if os.path.isfile(path)
            ]

            if not self.copied_photo_paths:
                self.cut_mode = False

        self.statusBar().showMessage(
            f"Обработано фотографий: {copied_count}"
        )

        # Обновляем список фотографий после вставки.
        self.load_folder_images(self.current_folder)

    def load_photo(self, path):
        # Защита несохранённой обработки при открытии другого фото (как до, так и после фиксации).
        if self.photo_document is not None or self.processing_document is not None:
            if not self._confirm_discard_processing(
                "Открыть другую фотографию",
                "Текущая обработка фотографии будет закрыта. "
                "Сохранить результат перед открытием другой фотографии?",
            ):
                return
        with self.diagnostics.trace(
            "photo.open", path, thumbnails_active=self.thread_pool.activeThreadCount(),
            thumbnails_pending=len(self.loading_paths),
        ) as trace:
            with trace.stage("file_stat"):
                stamp = _thumbnail_file_stamp(path)
            trace.add_fields(file_bytes=stamp[0] if stamp else None)
            self._load_photo_traced(path, trace)

    def _load_photo_traced(self, path, trace):
        with trace.stage("decode"):
            pixmap = QPixmap(path)
        if pixmap.isNull():
            trace.set_result(outcome="unreadable")
            QMessageBox.warning(
                self,
                "Ошибка",
                "Не удалось открыть выбранную фотографию."
            )
            return
        with trace.stage("reset_state"):
            prev_output = self.composition_document or self.photo_document
            format_changed = (
                self.photo_view.composition_locked
                and prev_output is not None
                and prev_output.metadata.get("export_format")
                != self.format_combo.currentData()
            )
            self.photo_document = None
            self.processing_document = None
            self.composition_document = None
            self._processing_session = None
            self._locked_markup_snapshot = None
            self._composition_initial_revision = None
            self._composition_initial_fingerprint = None
            self._composition_source_state = None
            self._combo_format_when_locked = None
            self._editing_processing_while_locked = False
            self._restored_legacy_composition = False
            self._processing_view_state = None
            self._markup_view_state = None
            self._canvas_view_kind = "processing"
            self._last_exported_doc_state = None
            self._last_exported_processing_state = None
            self._background_mask_layer_written = False
            self._markup_render_cache = None
            self._last_pixmap_layer_fingerprint = None
            self._export_size = None
            self._export_cache = None
            self._forget_print_photo()
            self._processing_preview_active = False
            if getattr(self, "processing_controller", None) is not None:
                self.processing_controller.set_document(None)
            if getattr(self, "processing_section", None) is not None:
                self.processing_section.before_after_button.setChecked(False)
            self.current_photo_path = path
            self.current_pixmap = pixmap
            self.working_pixmap = pixmap.copy()
            self.markup_state_before_lock = None

            # Сбрасываем сохранённое положение предыдущей фотографии.
            self.markup_saved_zoom = 1.0
            self.markup_saved_pan_x = 0.0
            self.markup_saved_pan_y = 0.0

            # Сохраняем нетронутую копию исходной фотографии.
            # Она понадобится для отмены обработки и восстановления оригинала.
            self.original_pixmap = pixmap.copy()

            # Чистая копия подготовленной фотографии для повторной обработки фона.
            self.background_source_pixmap = None

            # Сбрасываем маску удаления фона и кисть предыдущей фотографии.
            self._set_background_mask_edit(None)
            self.background_protected_mask = None
            self.photo_view.background_mask = None
            self.photo_view.background_brush_enabled = False
            self.photo_view.background_brush_dragging = False
            self.photo_view.background_brush_last_pos = None

            # При открытии новой фотографии сбрасываем выбранный цвет фона.
            self.background_color = None

            # Цвет, которым будет заменяться удалённый фон.
            self.background_replacement_color = QColor("#FFFFFF")
            self._update_background_replacement_color_controls()

        with trace.stage("workspace_init"):
            self.photo_view.trace_next_photo_paint(trace)
            self.photo_view.set_photo(pixmap)
            if format_changed:
                self.on_format_selected(self.format_combo.currentIndex())
            # Сразу создаём полнокадровый рабочий документ: обработка доступна
            # без предварительной разметки глаз, макушки или подбородка.
            self.processing_document = self._create_processing_document(pixmap, path)
            self.photo_document = self.processing_document
            if getattr(self, "processing_controller", None) is not None:
                self.processing_controller.set_document(self.processing_document)
            self._capture_processing_session(detach_feather=False)

        with trace.stage("reset_controls"):
            # Снимаем блокировки кнопок разметки, оставшиеся от предыдущей фотографии.
            self._set_markup_controls_enabled(True)
            self.margin_fit_status.setText("Поля ещё не применены")
            self.set_markup_tool("move")

            # Точки разметки остаются пустыми; пользователь перейдёт к ним позже
            # (или сразу пропустит обработку для качественной фотографии).
            self.photo_view.composition_locked = False
            self.photo_view.show_markup_points = True
            self.unlock_composition_button.setEnabled(False)

        # Сразу переводим интерфейс в режим обработки фотографии.
        with trace.stage("switch_mode"):
            self.change_mode("processing")

        with trace.stage("scale_preview"):
            self.update_file_preview(self.current_pixmap)
        trace.set_result(width=pixmap.width(), height=pixmap.height())
        self.statusBar().showMessage(
            f"Открыто: {os.path.basename(path)} "
            f"({pixmap.width()} × {pixmap.height()} пикселей). "
            "Можно приступать к обработке или сразу перейти к разметке."
        )

    def update_file_preview(self, pixmap):
        preview = pixmap.scaled(
            self.file_preview.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        self.file_preview.setPixmap(preview)

    def resizeEvent(self, event):
        if not self.current_pixmap.isNull():
            self.update_file_preview(self.current_pixmap)
        super().resizeEvent(event)

    def refresh_format_list(self):
        if not hasattr(self, "format_combo"):
            return

        search_text = (
            self.format_search.text().strip().lower()
            if hasattr(self, "format_search")
            else ""
        )

        previous_item = self.format_combo.currentData()
        previous_identity = self.get_format_identity(previous_item)

        self.format_combo.blockSignals(True)
        self.format_combo.clear()

        visible_formats = [
            item for item in self.formats
            if search_text == ""
            or search_text in str(item.get("name", "")).lower()
        ]

        formats_by_id = {
            self.get_format_identity(item): item
            for item in visible_formats
            if self.get_format_identity(item)
        }

        def add_section(title, items):
            if not items:
                return

            self.format_combo.addItem(title)
            header_index = self.format_combo.count() - 1
            header_item = self.format_combo.model().item(header_index)

            if header_item is not None:
                header_item.setEnabled(False)

            for item in items:
                name = str(item.get("name", "Без названия"))
                self.format_combo.addItem(name, item)

        added_ids = set()

        favorites = []
        for identity in self.favorite_format_ids:
            item = formats_by_id.get(identity)
            if item is not None and identity not in added_ids:
                favorites.append(item)
                added_ids.add(identity)

        recent = []
        for identity in self.recent_format_ids[:8]:
            item = formats_by_id.get(identity)
            if item is not None and identity not in added_ids:
                recent.append(item)
                added_ids.add(identity)

        all_other = [
            item for item in visible_formats
            if self.get_format_identity(item) not in added_ids
        ]

        add_section("★ ИЗБРАННОЕ", favorites)
        add_section("↻ ПОСЛЕДНИЕ 8", recent)
        add_section("ВСЕ ФОРМАТЫ", all_other)

        selected_index = -1

        if previous_identity:
            for i in range(self.format_combo.count()):
                item = self.format_combo.itemData(i)
                if self.get_format_identity(item) == previous_identity:
                    selected_index = i
                    break

        if selected_index < 0:
            for i in range(self.format_combo.count()):
                if isinstance(self.format_combo.itemData(i), dict):
                    selected_index = i
                    break

        self.format_combo.setCurrentIndex(selected_index)

        # Заполняем постоянно видимый список четырьмя форматами
        self.format_recent_list.clear()

        visible_items = []

        for i in range(self.format_combo.count()):
            item = self.format_combo.itemData(i)

            if isinstance(item, dict):
                visible_items.append(item)

            if len(visible_items) == 4:
                break

        for item in visible_items:
            identity = self.get_format_identity(item)
            is_favorite = identity in self.favorite_format_ids

            prefix = "★ " if is_favorite else ""

            list_item = QListWidgetItem(
                prefix + str(item.get("name", "Без названия"))
            )
            list_item.setData(
                Qt.ItemDataRole.UserRole,
                item
            )
            self.format_recent_list.addItem(list_item)

        self.format_combo.blockSignals(False)

        self.on_format_selected(selected_index)
        self.update_favorite_button()

    def recalculate_markup_bottom_margin(self, _value=None):
        if getattr(self, "_loading_markup_format", False):
            return
        if getattr(self, "current_markup_type", "") != "Разметка по двум точкам":
            return

        view = self.photo_view

        if view is None or view.composition_locked:
            return

        height = view.format_height_mm
        top = self.top_margin_input.value()
        head = self.head_size_input.value()

        new_bottom = max(0, height - top - head)

        self.bottom_margin_input.blockSignals(True)
        self.bottom_margin_input.setValue(new_bottom)
        self.bottom_margin_input.blockSignals(False)

    def recalculate_markup_head_size(self, _value=None):
        if getattr(self, "_loading_markup_format", False):
            return
        if getattr(self, "current_markup_type", "") != "Разметка по двум точкам":
            return

        view = self.photo_view

        if view is None or view.composition_locked:
            return

        height = view.format_height_mm
        top = self.top_margin_input.value()
        bottom = self.bottom_margin_input.value()

        new_head = max(0, height - top - bottom)

        self.head_size_input.blockSignals(True)
        self.head_size_input.setValue(new_head)
        self.head_size_input.blockSignals(False)
        
    def on_format_selected(self, index):
        if index < 0 or index >= self.format_combo.count():
            self.format_info.setText("Формат не выбран")
            return

        data = self.format_combo.itemData(index)
        if not isinstance(data, dict):
            self.format_info.setText("Нет данных о формате")
            return

        identity = self.get_format_identity(data)

        if identity:
            self.update_favorite_button()

            if (
                not self.recent_format_ids
                or self.recent_format_ids[0] != identity
            ):
                if identity in self.recent_format_ids:
                    self.recent_format_ids.remove(identity)

                self.recent_format_ids.insert(0, identity)
                self.recent_format_ids = self.recent_format_ids[:8]

                self.save_format_preferences()
                self.refresh_format_list()
                return

        # Синхронизируем выделение верхнего списка
        self.format_recent_list.clearSelection()

        for row in range(self.format_recent_list.count()):
            list_item = self.format_recent_list.item(row)
            list_data = list_item.data(Qt.ItemDataRole.UserRole)

            if self.get_format_identity(list_data) == identity:
                self.format_recent_list.setCurrentRow(row)
                break


        view = self.photo_view

        # Получаем параметры уголка из обычных полей или исходных XML-данных.
        xml_data = data.get("xml_data", {})

        if not isinstance(xml_data, dict):
            xml_data = {}

        corner_width = data.get("corner_width")
        if corner_width is None:
            corner_width = xml_data.get("CornerW", 0)

        corner_height = data.get("corner_height")
        if corner_height is None:
            corner_height = xml_data.get("CornerH", 0)

        corner_type = data.get("corner_type")
        if corner_type is None:
            corner_type = xml_data.get("CornerType", 0)

        try:
            corner_width = float(corner_width or 0)
            corner_height = float(corner_height or 0)
            corner_type = int(corner_type or 0)
        except (ValueError, TypeError):
            corner_width = 0
            corner_height = 0
            corner_type = 0

        # Если отдельный признак включения отсутствует,
        # определяем его по размерам и типу уголка.
        corner_enabled = data.get("corner_enabled")

        if corner_enabled is None:
            corner_enabled = (
                corner_width > 0
                and corner_height > 0
                and corner_type in (4, 5)
            )

        # Передаём настройки уголка в рабочую область.
        view.set_corner(
            enabled=corner_enabled,
            width_mm=corner_width,
            height_mm=corner_height,
            corner_type=corner_type,
            corner_shape=data.get(
                "corner_shape",
                "Закруглённый срез"
            )
        )

        width = data.get("width", 0)
        height = data.get("height", 0)
        note = data.get("note", "")

        units = data.get("units", "mm")
        unit_labels = {
            "mm": "мм",
            "in": "″",
            "px": "px"
        }
        unit_label = unit_labels.get(units, "ед.")

        self.current_format_units = units
        self.top_margin_label.setText(f"Верхнее поле, {unit_label}:")
        self.bottom_margin_label.setText(f"Нижнее поле, {unit_label}:")

        try:
            top_margin = float(data.get("top_margin", 3.0))
        except (TypeError, ValueError):
            top_margin = 3.0

        try:
            bottom_margin = float(data.get("bottom_margin", 3.0))
        except (TypeError, ValueError):
            bottom_margin = 3.0

        self._loading_markup_format = True
        self.top_margin_input.setValue(top_margin)
        self.bottom_margin_input.setValue(bottom_margin)

        self.current_markup_type = data.get(
            "markup_type",
            "Разметка по двум точкам"
        )

        try:
            self.current_face_size = float(
                data.get("face_size", data.get("front_size", 0)) or 0
            )
        except (TypeError, ValueError):
            self.current_face_size = 0

        is_gost = (
            self.current_markup_type == "Разметка по трём точкам (ГОСТ)"
        )

        head_value = data.get("head_size")

        if head_value is None or head_value == "":
            head_value = height - top_margin - bottom_margin

        try:
            head_size = float(head_value)
        except (TypeError, ValueError):
            head_size = 0

        self.head_size_input.setValue(max(0, head_size))
        self.face_size_input.setValue(self.current_face_size)

        self.bottom_margin_input.setEnabled(
            not is_gost and not view.composition_locked
        )
        self.head_size_input.setEnabled(
            not is_gost and not view.composition_locked
        )
        self.face_size_input.setEnabled(
            is_gost and not view.composition_locked
        )        

        if width and height:
            info = f"Размер: {width} × {height} {unit_label}"
            if not view.composition_locked:
                view.set_aspect_ratio(float(width), float(height))
        else:
            info = "Размер не указан"
            if not view.composition_locked:
                view.set_aspect_ratio(35, 45)

        if note:
            info += f"\nПримечание: {note}"

        self.format_info.setText(info)

        # При выборе формата не перемещаем рамку по меткам лица.
        # Поля по лицу пользователь применяет отдельной кнопкой.
        self._loading_markup_format = False            

    def get_format_identity(self, item):
        if not isinstance(item, dict):
            return None

        if item.get("_is_base") and item.get("source_id"):
            return "base:" + str(item["source_id"])

        favorite_id = item.get("_favorite_id")
        if favorite_id:
            return "custom:" + str(favorite_id)

        return None

    def save_format_preferences(self):
        self.settings.setValue(
            "recent_format_ids",
            self.recent_format_ids[:8]
        )
        self.settings.setValue(
            "favorite_format_ids",
            self.favorite_format_ids
        )
        self.settings.sync()

    def toggle_favorite_format(self):
        index = self.format_combo.currentIndex()
        if index < 0:
            return

        item = self.format_combo.itemData(index)
        identity = self.get_format_identity(item)
        if not identity:
            return

        if identity in self.favorite_format_ids:
            self.favorite_format_ids.remove(identity)
        else:
            self.favorite_format_ids.append(identity)

        self.save_format_preferences()
        self.refresh_format_list()

    def update_favorite_button(self):
        index = self.format_combo.currentIndex()
        item = self.format_combo.itemData(index) if index >= 0 else None
        identity = self.get_format_identity(item)

        is_favorite = (
            identity is not None
            and identity in self.favorite_format_ids
        )

        self.favorite_format_button.setText(
            "★" if is_favorite else "☆"
        )
        self.favorite_format_button.setToolTip(
            "Убрать из избранного"
            if is_favorite
            else "Добавить в избранное"
        )

    def on_format_preview_clicked(self, list_item):
        item = list_item.data(Qt.ItemDataRole.UserRole)

        if not isinstance(item, dict):
            return

        identity = self.get_format_identity(item)

        if not identity:
            return

        for i in range(self.format_combo.count()):
            combo_item = self.format_combo.itemData(i)

            if self.get_format_identity(combo_item) == identity:
                self.format_combo.setCurrentIndex(i)
                return
            
    def selected_format_index(self):
        name = self.format_combo.currentText()
        for index, item in enumerate(self.formats):
            if item.get("name") == name:
                return index
        return -1

    def add_format(self):
        dialog = FormatDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.get_data()
        if not data["name"]:
            QMessageBox.warning(
                self,
                "Нет названия",
                "Введи название формата."
            )
            return
        if any(
            item.get("name", "").lower() == data["name"].lower()
            for item in self.formats
        ):
            QMessageBox.warning(
                self,
                "Такой формат уже есть",
                "Используй другое название."
            )
            return
        data["_favorite_id"] = str(uuid.uuid4())
        self.formats.append(data)
        self.save_formats()
        self.format_search.clear()
        self.refresh_format_list()
        index = self.format_combo.findText(data["name"])
        if index >= 0:
            self.format_combo.setCurrentIndex(index)


    def edit_format(self):
        index = self.selected_format_index()
        if index < 0:
            QMessageBox.information(
                self,
                "Формат не выбран",
                "Сначала выбери формат."
            )
            return

        old_item = self.formats[index]

        dialog = FormatDialog(self, old_item)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        data = dialog.get_data()

        if not data["name"]:
            QMessageBox.warning(
                self,
                "Нет названия",
                "Введи название формата."
            )
            return

        is_base = old_item.get("_is_base", False)

        if is_base:
            if not data["name"].endswith("(копия)"):
                data["name"] = data["name"] + " (копия)"

            source_id = old_item.get("source_id")

            data.pop("_is_base", None)
            data.pop("source_id", None)
            data.pop("_original_base", None)

            data["source_base_id"] = source_id
            data["source_base_name"] = old_item.get("name", "")

            data["_favorite_id"] = str(uuid.uuid4())

        else:
            data["_favorite_id"] = old_item.get(
                "_favorite_id",
                str(uuid.uuid4())
            )

        for other_index, item in enumerate(self.formats):
            if (
                other_index != index
                and item.get("name", "").lower() == data["name"].lower()
            ):
                QMessageBox.warning(
                    self,
                    "Такой формат уже есть",
                    "Используй другое название."
                )
                return

        if is_base:
            self.formats.append(data)
        else:
            self.formats[index] = data

        self.save_formats()
        self.refresh_format_list()

        selected = self.format_combo.findText(data["name"])
        if selected >= 0:
            self.format_combo.setCurrentIndex(selected)

    def delete_format(self):
        index = self.selected_format_index()
        if index < 0:
            return

        item = self.formats[index]
        name = item.get("name", "Без названия")
        identity = self.get_format_identity(item)

        answer = QMessageBox.question(
            self,
            "Удалить формат?",
            f"Удалить формат «{name}»?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        if item.get("_is_base"):
            source_id = item.get("source_id")
            if source_id and source_id not in self._deleted_base_ids:
                self._deleted_base_ids.append(source_id)

        self.formats.pop(index)

        if identity:
            if identity in self.favorite_format_ids:
                self.favorite_format_ids.remove(identity)

            if identity in self.recent_format_ids:
                self.recent_format_ids.remove(identity)

        self.save_format_preferences()
        self.save_formats()
        self.refresh_format_list()

_smoke_started = time.monotonic()


def _smoke_stage(log_path, message):
    line = f"[{time.monotonic() - _smoke_started:.3f}s] {message}"
    if log_path:
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as log:
            log.write(line + "\n")
            log.flush()
    if sys.stdout is not None:
        print(line, flush=True)


def _run_startup_smoke_test(app, window, log_path=None):
    """Проверка старта frozen/локального приложения без входа в интерактивный цикл."""
    lines = []
    exit_code = 0
    try:
        _smoke_stage(log_path, "window show: start")
        window.show()
        app.processEvents()
        _smoke_stage(log_path, "window show: done; formats: start")
        if not window.formats:
            raise RuntimeError("Не загружены форматы (formats_ru.json)")
        _smoke_stage(log_path, "formats: done; SVG: start")
        svg_px = QPixmap(":/photostudio/spinbox/dark/up.svg")
        if svg_px.isNull():
            raise RuntimeError("Не удалось отрендерить SVG-ресурс спинбокса")
        model_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "face_landmarker.task"
        )
        if not os.path.isfile(model_path):
            raise FileNotFoundError(f"Не найден файл модели: {model_path}")
        _smoke_stage(log_path, "model lookup: done; FaceLandmarker initialization: start")
        lm = face_landmarker_lite.FaceLandmarker(model_path)
        _smoke_stage(log_path, "FaceLandmarker initialization: done; detect: start")
        _ = lm.detect(np.zeros((128, 128, 3), dtype=np.uint8))
        _smoke_stage(log_path, "detect: done; components: start")
        if (
            getattr(window, "photo_view", None) is None
            or getattr(window, "processing_controller", None) is None
            or getattr(window, "composite_renderer", None) is None
        ):
            raise RuntimeError("Основные компоненты главного окна не инициализированы")
        _smoke_stage(log_path, "components: done")
        lines.append(
            f"formats={len(window.formats)} qt={qVersion()} cv2={cv2.__version__} numpy={np.__version__}"
        )
        lines.append("PHOTOSTUDIO_SMOKE_OK")
        window.close()
        app.processEvents()
    except Exception as error:
        exit_code = 1
        lines.append(f"PHOTOSTUDIO_SMOKE_FAILED: {type(error).__name__}: {error}")
    output = "\n".join(lines) + "\n"
    if log_path:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        with Path(log_path).open("a", encoding="utf-8") as log:
            log.write(output)
    stream = sys.stdout if exit_code == 0 else sys.stderr
    if stream is not None:
        stream.write(output)
        stream.flush()
    return exit_code


if __name__ == "__main__":
    smoke_mode = (
        "--smoke-test" in sys.argv
        or os.environ.get("PHOTOSTUDIO_SMOKE_TEST") == "1"
    )
    smoke_log = os.environ.get("PHOTOSTUDIO_SMOKE_LOG")
    qt_argv = []
    skip_next = False
    for idx, arg in enumerate(sys.argv):
        if skip_next:
            skip_next = False
            continue
        if arg == "--smoke-test":
            continue
        if arg == "--smoke-log":
            if idx + 1 < len(sys.argv):
                smoke_log = sys.argv[idx + 1]
                skip_next = True
            continue
        qt_argv.append(arg)
    if not qt_argv:
        qt_argv = [sys.argv[0]]

    if smoke_mode:
        if smoke_log:
            Path(smoke_log).write_text("", encoding="utf-8")
        _smoke_stage(smoke_log, "QApplication: start")
    app = QApplication(qt_argv)
    if smoke_mode:
        _smoke_stage(smoke_log, "QApplication: done; PhotoStudio initialization: start")
    window = PhotoStudio()
    if smoke_mode:
        _smoke_stage(smoke_log, "PhotoStudio initialization: done")
    if smoke_mode:
        sys.exit(_run_startup_smoke_test(app, window, log_path=smoke_log))
    window.show()
    # Этап 7: после появления окна предложить продолжить несохранённую сессию.
    QTimer.singleShot(0, window._maybe_offer_recovery)
    sys.exit(app.exec())
