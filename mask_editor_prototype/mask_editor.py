
import sys
from pathlib import Path

import cv2
import numpy as np

from PySide6.QtCore import Qt, QPointF, QEvent
from PySide6.QtGui import (
    QImage, QPixmap, QPainter, QPen, QColor, QShortcut, QKeySequence
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QPushButton,
    QSlider, QComboBox, QFileDialog, QVBoxLayout,
    QHBoxLayout, QLabel, QMessageBox, QGroupBox
)


# ============================================================
# ПУТИ И НАСТРОЙКИ
# ============================================================

ROOT = Path(__file__).resolve().parent.parent

SOURCE = ROOT / "portrait_source_generated.png"
INITIAL_MASK = ROOT / "matting_levin_result" / "04_matting_levin_alpha.png"

BACKGROUNDS = {
    "Белый": (255, 255, 255),
    "Чёрный": (0, 0, 0),
    "Красный": (155, 25, 45),
}


def read_image_unicode(path, flags):
    """Загрузка изображений с поддержкой кириллических путей."""
    path = Path(path)
    data = np.frombuffer(path.read_bytes(), dtype=np.uint8)
    image = cv2.imdecode(data, flags)

    if image is None:
        raise RuntimeError(f"Не удалось прочитать изображение:\n{path}")

    return image


def write_image_unicode(path, image):
    """Сохранение изображений с поддержкой кириллических путей."""
    path = Path(path)
    extension = path.suffix or ".png"

    success, encoded = cv2.imencode(extension, image)

    if not success:
        raise RuntimeError("Не удалось подготовить изображение.")

    path.write_bytes(encoded.tobytes())


# ============================================================
# ХОЛСТ
# ============================================================

class MaskCanvas(QWidget):

    def __init__(self, photo, mask, parent=None):
        super().__init__(parent)

        self.photo = photo
        self.mask = mask.copy()
        self.original_mask = mask.copy()

        self.brush_mode = 0
        self.brush_size = 40
        self.softness = 50

        # Индивидуальные настройки трёх кистей.
        self.brush_settings = {
            0: {"size": 40, "softness": 50},
            1: {"size": 40, "softness": 50},
            2: {"size": 40, "softness": 50},
        }

        self.background = BACKGROUNDS["Красный"]

        # История хранит только изменённые прямоугольные области.
        self.undo_stack = []
        self.redo_stack = []

        self.points = []
        self.drawing = False
        self.cursor_pos = None

        # Масштаб и перемещение.
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.panning = False
        self.pan_start = None

        # Сравнение «Было / Стало».
        self.show_original = False

        # Предпросмотр уточнения края.
        self.edge_base = None
        self.edge_preview = None
        self.edge_active = False

        self.setMinimumSize(500, 500)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # --------------------------------------------------------
    # ГЕОМЕТРИЯ ИЗОБРАЖЕНИЯ
    # --------------------------------------------------------

    def fitted_rect(self):
        h, w = self.mask.shape

        base_scale = min(
            self.width() / w,
            self.height() / h
        )

        scale = base_scale * self.zoom

        dw = w * scale
        dh = h * scale

        x = (self.width() - dw) / 2 + self.pan_x
        y = (self.height() - dh) / 2 + self.pan_y

        return x, y, dw, dh

    def image_point(self, pos):
        x0, y0, dw, dh = self.fitted_rect()
        h, w = self.mask.shape

        x = (pos.x() - x0) * w / dw
        y = (pos.y() - y0) * h / dh

        return int(x), int(y)

    def widget_point(self, point):
        x0, y0, dw, dh = self.fitted_rect()
        h, w = self.mask.shape

        return (
            x0 + point[0] * dw / w,
            y0 + point[1] * dh / h
        )

    def fit_image(self):
        self.zoom = 1.0
        self.pan_x = 0
        self.pan_y = 0
        self.update()

    def actual_size(self):
        h, w = self.mask.shape
        base_scale = min(
            self.width() / w,
            self.height() / h
        )

        self.zoom = 1.0 / max(base_scale, 0.001)
        self.pan_x = 0
        self.pan_y = 0
        self.update()

    def zoom_at(self, pos, factor):
        old_x, old_y, old_w, old_h = self.fitted_rect()

        # Координата изображения под курсором до масштабирования.
        ix = (pos.x() - old_x) / old_w
        iy = (pos.y() - old_y) / old_h

        self.zoom = max(0.1, min(12.0, self.zoom * factor))

        new_x, new_y, new_w, new_h = self.fitted_rect()

        # Сохраняем ту же точку изображения под курсором.
        self.pan_x += pos.x() - (new_x + ix * new_w)
        self.pan_y += pos.y() - (new_y + iy * new_h)

        self.update()

    # --------------------------------------------------------
    # ПРЕДПРОСМОТР
    # --------------------------------------------------------

    def make_preview(self):
        h, w = self.mask.shape

        if self.show_original:
            alpha = np.ones((h, w, 1), dtype=np.float32)
        else:
            current_mask = self.edge_preview if self.edge_active else self.mask
            alpha = current_mask.astype(np.float32)[:, :, None] / 255.0

        bg = np.empty((h, w, 3), dtype=np.uint8)
        bg[:] = self.background

        result = (
            self.photo.astype(np.float32) * alpha
            + bg.astype(np.float32) * (1.0 - alpha)
        )

        return result.clip(0, 255).astype(np.uint8)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        painter.fillRect(self.rect(), QColor(35, 25, 28))

        preview = self.make_preview()
        h, w = preview.shape[:2]

        qimage = QImage(
            preview.data,
            w,
            h,
            3 * w,
            QImage.Format.Format_RGB888
        ).copy()

        x, y, dw, dh = self.fitted_rect()

        painter.drawPixmap(
            int(x), int(y), int(dw), int(dh),
            QPixmap.fromImage(qimage)
        )

        if self.drawing and len(self.points) > 1:
            painter.setPen(QPen(QColor(255, 220, 100), 2))

            for a, b in zip(self.points[:-1], self.points[1:]):
                x1, y1 = self.widget_point(a)
                x2, y2 = self.widget_point(b)

                painter.drawLine(
                    QPointF(x1, y1),
                    QPointF(x2, y2)
                )

        if self.cursor_pos is not None and not self.show_original:
            self.paint_brush_cursor(painter)

        painter.end()

    def paint_brush_cursor(self, painter):
        x0, y0, dw, dh = self.fitted_rect()
        h, w = self.mask.shape

        px = self.cursor_pos.x()
        py = self.cursor_pos.y()

        if not (x0 <= px <= x0 + dw and y0 <= py <= y0 + dh):
            return

        rx = (self.brush_size / 2) * dw / w
        ry = (self.brush_size / 2) * dh / h

        painter.setBrush(Qt.BrushStyle.NoBrush)

        painter.setPen(QPen(QColor(20, 20, 20), 3))
        painter.drawEllipse(QPointF(px, py), rx, ry)

        painter.setPen(QPen(QColor(255, 255, 255), 1))
        painter.drawEllipse(QPointF(px, py), rx, ry)

        softness = self.softness / 100.0

        inner_rx = rx * (1.0 - softness)
        inner_ry = ry * (1.0 - softness)

        if softness > 0:
            painter.setPen(QPen(QColor(255, 220, 100), 1))
            painter.drawEllipse(
                QPointF(px, py), inner_rx, inner_ry
            )

        painter.setPen(QPen(QColor(255, 255, 255), 1))
        painter.drawPoint(QPointF(px, py))

    # --------------------------------------------------------
    # КИСТИ
    # --------------------------------------------------------

    def set_brush_mode(self, mode):
        self.brush_mode = mode

        settings = self.brush_settings[mode]

        self.brush_size = settings["size"]
        self.softness = settings["softness"]

        self.update()

    def set_brush_size(self, value):
        self.brush_size = value
        self.brush_settings[self.brush_mode]["size"] = value
        self.update()

    def set_softness(self, value):
        self.softness = value
        self.brush_settings[self.brush_mode]["softness"] = value
        self.update()

    def set_background(self, color):
        self.background = color
        self.update()

    # --------------------------------------------------------
    # МЫШЬ
    # --------------------------------------------------------

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self.panning:
            self.cursor_pos = None

        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self.setFocus()

        if event.button() == Qt.MouseButton.RightButton:
            self.panning = True
            self.pan_start = event.position()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            x0, y0, dw, dh = self.fitted_rect()
            pos = event.position()

            if not (x0 <= pos.x() <= x0 + dw and
                    y0 <= pos.y() <= y0 + dh):
                return

            self.cursor_pos = pos
            self.points = [self.image_point(pos)]
            self.drawing = True
            self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        self.cursor_pos = pos

        if self.panning:
            delta = pos - self.pan_start
            self.pan_x += delta.x()
            self.pan_y += delta.y()
            self.pan_start = pos
            self.update()
            return

        if self.drawing:
            x0, y0, dw, dh = self.fitted_rect()

            if x0 <= pos.x() <= x0 + dw and y0 <= pos.y() <= y0 + dh:
                point = self.image_point(pos)

                if point != self.points[-1]:
                    self.points.append(point)

        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.panning = False
            self.pan_start = None
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        if not self.drawing:
            return

        self.drawing = False

        points = [
            (
                max(0, min(self.mask.shape[1] - 1, x)),
                max(0, min(self.mask.shape[0] - 1, y))
            )
            for x, y in self.points
        ]

        if points:
            self.apply_stroke(points)

        self.points = []
        self.update()

    def wheelEvent(self, event):
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.zoom_at(event.position(), factor)

    # --------------------------------------------------------
    # ИСТОРИЯ ИЗМЕНЕНИЙ
    # --------------------------------------------------------

    def push_history(self, x, y, before, after):
        self.undo_stack.append((x, y, before, after))
        self.redo_stack.clear()

    def record_full_change(self, before):
        after = self.mask.copy()

        changed = np.where(before != after)

        if len(changed[0]) == 0:
            return

        y0, y1 = changed[0].min(), changed[0].max() + 1
        x0, x1 = changed[1].min(), changed[1].max() + 1

        old = before[y0:y1, x0:x1].copy()
        new = after[y0:y1, x0:x1].copy()

        self.push_history(x0, y0, old, new)

    def undo(self):
        if not self.undo_stack:
            return

        item = self.undo_stack.pop()
        x, y, before, after = item

        h, w = before.shape
        self.mask[y:y+h, x:x+w] = before

        self.redo_stack.append(item)
        self.update()

    def redo(self):
        if not self.redo_stack:
            return

        item = self.redo_stack.pop()
        x, y, before, after = item

        h, w = after.shape
        self.mask[y:y+h, x:x+w] = after

        self.undo_stack.append(item)
        self.update()

    # --------------------------------------------------------
    # РИСОВАНИЕ МАЗКА
    # --------------------------------------------------------

    def apply_stroke(self, points):
        radius = max(1, self.brush_size // 2)
        h, w = self.mask.shape

        x0 = max(0, min(p[0] for p in points) - radius - 2)
        y0 = max(0, min(p[1] for p in points) - radius - 2)
        x1 = min(w, max(p[0] for p in points) + radius + 3)
        y1 = min(h, max(p[1] for p in points) + radius + 3)

        before = self.mask[y0:y1, x0:x1].copy()

        target = [255, 0, 128][self.brush_mode]

        local_h = y1 - y0
        local_w = x1 - x0

        stroke = np.zeros((local_h, local_w), dtype=np.uint8)

        local_points = [
            (x - x0, y - y0)
            for x, y in points
        ]

        for a, b in zip(local_points[:-1], local_points[1:]):
            cv2.line(
                stroke, a, b, 255,
                radius * 2,
                cv2.LINE_AA
            )

        if len(local_points) == 1:
            cv2.circle(
                stroke, local_points[0],
                radius, 255, -1,
                cv2.LINE_AA
            )

        distance = cv2.distanceTransform(
            stroke, cv2.DIST_L2, 3
        )

        softness = self.softness / 100.0
        inner_radius = radius * (1.0 - softness)

        if softness <= 0.001:
            strength = (stroke > 0).astype(np.float32)
        else:
            strength = np.clip(
                (distance - inner_radius)
                / max(radius - inner_radius, 1),
                0, 1
            )

        region = self.mask[y0:y1, x0:x1].astype(np.float32)

        result = (
            region * (1.0 - strength)
            + target * strength
        )

        self.mask[y0:y1, x0:x1] = result.clip(0, 255).astype(np.uint8)

        after = self.mask[y0:y1, x0:x1].copy()

        self.push_history(x0, y0, before, after)

    # --------------------------------------------------------
    # УТОЧНЕНИЕ КРАЯ
    # --------------------------------------------------------

    def begin_edge_preview(self):
        self.edge_base = self.mask.copy()
        self.edge_preview = self.mask.copy()
        self.edge_active = True

    def update_edge_preview(self, contrast, soften, shift):
        if self.edge_base is None:
            return

        result = self.edge_base.astype(np.float32) / 255.0

        # Смещение границы внутрь или наружу.
        if shift != 0:
            binary = (result >= 0.5).astype(np.uint8)

            distance_inside = cv2.distanceTransform(
                binary, cv2.DIST_L2, 3
            )

            distance_outside = cv2.distanceTransform(
                1 - binary, cv2.DIST_L2, 3
            )

            signed = distance_inside - distance_outside

            # Положительное значение расширяет маску.
            result = np.clip(
                0.5 + (signed + shift) / 2.0,
                0, 1
            )

        # Контраст края.
        if contrast != 0:
            factor = 1.0 + contrast / 25.0
            result = np.clip(
                (result - 0.5) * factor + 0.5,
                0, 1
            )

        # Смягчение перехода.
        if soften > 0:
            sigma = soften / 3.0
            result = cv2.GaussianBlur(
                result.astype(np.float32),
                (0, 0),
                sigmaX=sigma,
                sigmaY=sigma
            )

        self.edge_preview = (
            np.clip(result * 255, 0, 255).astype(np.uint8)
        )

        self.update()

    def commit_edge_preview(self):
        if self.edge_base is None:
            return

        before = self.edge_base
        self.mask = self.edge_preview.copy()

        self.edge_base = None
        self.edge_preview = None
        self.edge_active = False

        self.record_full_change(before)
        self.update()

    def cancel_edge_preview(self):
        self.edge_base = None
        self.edge_preview = None
        self.edge_active = False
        self.update()

    # --------------------------------------------------------
    # УДАЛЕНИЕ ЦВЕТНОГО ОРЕОЛА
    # --------------------------------------------------------

    def decontaminate_edges(self, strength=70):
        """
        Осторожная коррекция цвета на полупрозрачном краю.
        Не меняет альфа-маску, корректирует только цвет фотографии.
        """
        alpha = self.mask.astype(np.float32) / 255.0

        edge = (alpha > 0.03) & (alpha < 0.97)

        if not np.any(edge):
            return False

        before_photo = self.photo.copy()

        # Находим внутреннюю часть объекта.
        foreground = (alpha >= 0.95).astype(np.uint8)

        if not np.any(foreground):
            return False

        distance, labels = cv2.distanceTransformWithLabels(
            1 - foreground,
            cv2.DIST_L2,
            3,
            labelType=cv2.DIST_LABEL_PIXEL
        )

        # Используем локальное сглаживание цвета объекта
        # как осторожную оценку цвета у границы.
        smooth = cv2.GaussianBlur(
            self.photo,
            (0, 0),
            sigmaX=5,
            sigmaY=5
        )

        amount = strength / 100.0
        weight = (1.0 - alpha) * amount

        weight = np.clip(weight, 0, 0.75)
        weight[~edge] = 0

        corrected = (
            self.photo.astype(np.float32) * (1 - weight[:, :, None])
            + smooth.astype(np.float32) * weight[:, :, None]
        )

        self.photo = corrected.clip(0, 255).astype(np.uint8)

        # Цветовая коррекция не меняет маску.
        self.update()
        return True

    # --------------------------------------------------------
    # СРАВНЕНИЕ
    # --------------------------------------------------------

    def show_before(self):
        self.show_original = True
        self.update()

    def show_after(self):
        self.show_original = False
        self.update()


# ============================================================
# ГЛАВНОЕ ОКНО РЕДАКТОРА
# ============================================================

class MaskEditor(QMainWindow):

    def __init__(self):
        super().__init__()

        self.setWindowTitle("PhotoStudio — редактор маски")
        self.resize(1250, 900)

        photo = read_image_unicode(SOURCE, cv2.IMREAD_COLOR)
        mask = read_image_unicode(INITIAL_MASK, cv2.IMREAD_GRAYSCALE)

        photo = cv2.cvtColor(photo, cv2.COLOR_BGR2RGB)

        if photo.shape[:2] != mask.shape[:2]:
            raise RuntimeError(
                f"Размеры не совпадают: фото "
                f"{photo.shape[1]}x{photo.shape[0]}, "
                f"маска {mask.shape[1]}x{mask.shape[0]}"
            )

        self.canvas = MaskCanvas(photo, mask)

        central = QWidget()
        self.setCentralWidget(central)

        root = QHBoxLayout(central)
        root.addWidget(self.canvas, 1)

        panel = QVBoxLayout()
        panel.setSpacing(7)
        root.addLayout(panel)

        title = QLabel("РЕДАКТОР МАСКИ")
        title.setStyleSheet("font-size: 19px; font-weight: bold;")
        panel.addWidget(title)

        # ----------------------------------------------------
        # ФОН
        # ----------------------------------------------------

        panel.addWidget(QLabel("Фон предпросмотра"))

        bg_row = QHBoxLayout()

        for name, color in BACKGROUNDS.items():
            button = QPushButton(name)
            button.clicked.connect(
                lambda checked=False, c=color: self.canvas.set_background(c)
            )
            bg_row.addWidget(button)

        panel.addLayout(bg_row)

        # ----------------------------------------------------
        # МАСШТАБ
        # ----------------------------------------------------

        panel.addWidget(QLabel("Масштаб изображения"))

        zoom_row = QHBoxLayout()

        fit = QPushButton("Вписать")
        fit.clicked.connect(self.canvas.fit_image)
        zoom_row.addWidget(fit)

        actual = QPushButton("100%")
        actual.clicked.connect(self.canvas.actual_size)
        zoom_row.addWidget(actual)

        panel.addLayout(zoom_row)

        panel.addWidget(QLabel("Колесо — масштаб | Средняя кнопка — перемещение"))

        # ----------------------------------------------------
        # КИСТИ
        # ----------------------------------------------------

        brush_group = QGroupBox("Кисти")
        brush_layout = QVBoxLayout(brush_group)

        self.mode = QComboBox()
        self.mode.addItems([
            "Объект",
            "Фон",
            "Неопределённая область"
        ])
        self.mode.currentIndexChanged.connect(self.change_mode)
        brush_layout.addWidget(self.mode)

        brush_layout.addWidget(QLabel("Размер кисти"))

        self.size = QSlider(Qt.Orientation.Horizontal)
        self.size.setRange(2, 300)
        self.size.setValue(40)
        self.size.valueChanged.connect(self.change_size)
        brush_layout.addWidget(self.size)

        self.size_label = QLabel("40 px")
        brush_layout.addWidget(self.size_label)

        brush_layout.addWidget(QLabel("Мягкость кисти"))

        self.softness = QSlider(Qt.Orientation.Horizontal)
        self.softness.setRange(0, 100)
        self.softness.setValue(50)
        self.softness.valueChanged.connect(self.change_softness)
        brush_layout.addWidget(self.softness)

        self.softness_label = QLabel("50%")
        brush_layout.addWidget(self.softness_label)

        panel.addWidget(brush_group)

        # ----------------------------------------------------
        # УТОЧНЕНИЕ КРАЯ
        # ----------------------------------------------------

        edge_group = QGroupBox("Уточнение края маски")
        edge_layout = QVBoxLayout(edge_group)

        edge_layout.addWidget(QLabel("Контраст края"))

        self.contrast = QSlider(Qt.Orientation.Horizontal)
        self.contrast.setRange(-50, 100)
        self.contrast.setValue(0)
        edge_layout.addWidget(self.contrast)

        self.contrast_label = QLabel("0")
        edge_layout.addWidget(self.contrast_label)

        edge_layout.addWidget(QLabel("Смягчение"))

        self.feather = QSlider(Qt.Orientation.Horizontal)
        self.feather.setRange(0, 30)
        self.feather.setValue(0)
        edge_layout.addWidget(self.feather)

        self.feather_label = QLabel("0")
        edge_layout.addWidget(self.feather_label)

        edge_layout.addWidget(QLabel("Смещение границы"))

        self.shift = QSlider(Qt.Orientation.Horizontal)
        self.shift.setRange(-20, 20)
        self.shift.setValue(0)
        edge_layout.addWidget(self.shift)

        self.shift_label = QLabel("0")
        edge_layout.addWidget(self.shift_label)

        self.edge_apply = QPushButton("Применить уточнение края")
        edge_layout.addWidget(self.edge_apply)

        self.edge_cancel = QPushButton("Отменить предпросмотр")
        edge_layout.addWidget(self.edge_cancel)

        panel.addWidget(edge_group)

        self.edge_sliders = [
            self.contrast,
            self.feather,
            self.shift
        ]

        for slider in self.edge_sliders:
            slider.sliderPressed.connect(self.begin_edge_preview)
            slider.valueChanged.connect(self.update_edge_preview)
            slider.sliderReleased.connect(self.finish_edge_preview)

        self.edge_apply.clicked.connect(self.apply_edge)
        self.edge_cancel.clicked.connect(self.cancel_edge)

        # ----------------------------------------------------
        # ОРЕОЛ
        # ----------------------------------------------------

        halo_group = QGroupBox("Удаление цветного ореола")
        halo_layout = QVBoxLayout(halo_group)

        halo_layout.addWidget(QLabel("Сила коррекции"))

        self.halo_strength = QSlider(Qt.Orientation.Horizontal)
        self.halo_strength.setRange(0, 100)
        self.halo_strength.setValue(70)
        halo_layout.addWidget(self.halo_strength)

        halo_button = QPushButton("Убрать цветной ореол")
        halo_button.clicked.connect(self.remove_halo)
        halo_layout.addWidget(halo_button)

        panel.addWidget(halo_group)

        # ----------------------------------------------------
        # ИСТОРИЯ И СРАВНЕНИЕ
        # ----------------------------------------------------

        undo = QPushButton("↶ Отменить")
        undo.clicked.connect(self.canvas.undo)
        panel.addWidget(undo)

        redo = QPushButton("↷ Повторить")
        redo.clicked.connect(self.canvas.redo)
        panel.addWidget(redo)

        self.compare = QPushButton("Удерживать — Было / Отпустить — Стало")
        self.compare.pressed.connect(self.canvas.show_before)
        self.compare.released.connect(self.canvas.show_after)
        panel.addWidget(self.compare)

        save = QPushButton("Сохранить маску PNG")
        save.clicked.connect(self.save_mask)
        panel.addWidget(save)

        panel.addStretch()

        self.status = QLabel("Готово")
        self.status.setWordWrap(True)
        panel.addWidget(self.status)

        self.update_brush_controls()

        # Горячие клавиши.
        self.install_shortcuts()

    # --------------------------------------------------------
    # КЛАВИАТУРА
    # --------------------------------------------------------

    def install_shortcuts(self):
        # Undo / Redo.
        undo = QShortcut(QKeySequence("Ctrl+Z"), self)
        undo.activated.connect(self.canvas.undo)

        redo = QShortcut(QKeySequence("Ctrl+Shift+Z"), self)
        redo.activated.connect(self.canvas.redo)

        # Размер кисти: физические клавиши [ и ].
        # Windows VK_OEM_4 = [, VK_OEM_6 = ].
        app = QApplication.instance()
        app.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            key = event.nativeVirtualKey()

            if key == 0xDB:
                self.size.setValue(max(2, self.size.value() - 5))
                return True

            if key == 0xDD:
                self.size.setValue(min(300, self.size.value() + 5))
                return True

        return super().eventFilter(watched, event)

    # --------------------------------------------------------
    # КИСТИ
    # --------------------------------------------------------

    def change_mode(self, mode):
        self.canvas.set_brush_mode(mode)
        self.update_brush_controls()

    def change_size(self, value):
        self.canvas.set_brush_size(value)
        self.size_label.setText(f"{value} px")

    def change_softness(self, value):
        self.canvas.set_softness(value)
        self.softness_label.setText(f"{value}%")

    def update_brush_controls(self):
        settings = self.canvas.brush_settings[self.mode.currentIndex()]

        self.size.blockSignals(True)
        self.softness.blockSignals(True)

        self.size.setValue(settings["size"])
        self.softness.setValue(settings["softness"])

        self.size.blockSignals(False)
        self.softness.blockSignals(False)

        self.size_label.setText(f'{settings["size"]} px')
        self.softness_label.setText(f'{settings["softness"]}%')

    # --------------------------------------------------------
    # УТОЧНЕНИЕ КРАЯ
    # --------------------------------------------------------

    def begin_edge_preview(self):
        if self.canvas.edge_base is None:
            self.canvas.begin_edge_preview()

    def update_edge_preview(self):
        contrast = self.contrast.value()
        soften = self.feather.value()
        shift = self.shift.value()

        self.contrast_label.setText(str(contrast))
        self.feather_label.setText(str(soften))
        self.shift_label.setText(str(shift))

        if self.canvas.edge_base is not None:
            self.canvas.update_edge_preview(
                contrast, soften, shift
            )

    def finish_edge_preview(self):
        # Предпросмотр остаётся на экране до применения
        # или отмены. История пока не меняется.
        self.update_edge_preview()

    def apply_edge(self):
        if self.canvas.edge_base is None:
            return

        self.canvas.commit_edge_preview()
        self.reset_edge_sliders()
        self.status.setText("Уточнение края применено.")

    def cancel_edge(self):
        self.canvas.cancel_edge_preview()
        self.reset_edge_sliders()
        self.status.setText("Предпросмотр отменён.")

    def reset_edge_sliders(self):
        for slider in self.edge_sliders:
            slider.blockSignals(True)

        self.contrast.setValue(0)
        self.feather.setValue(0)
        self.shift.setValue(0)

        for slider in self.edge_sliders:
            slider.blockSignals(False)

        self.contrast_label.setText("0")
        self.feather_label.setText("0")
        self.shift_label.setText("0")

    # --------------------------------------------------------
    # УДАЛЕНИЕ ОРЕОЛА
    # --------------------------------------------------------

    def remove_halo(self):
        strength = self.halo_strength.value()

        if strength <= 0:
            return

        success = self.canvas.decontaminate_edges(strength)

        if success:
            self.status.setText(
                "Цветовая коррекция края выполнена. "
                "Проверь результат на трёх фонах."
            )
        else:
            self.status.setText(
                "Не удалось определить область для коррекции."
            )

    # --------------------------------------------------------
    # СОХРАНЕНИЕ
    # --------------------------------------------------------

    def save_mask(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить маску",
            str(ROOT / "edited_mask.png"),
            "PNG (*.png)"
        )

        if not path:
            return

        try:
            write_image_unicode(path, self.canvas.mask)

            self.status.setText(
                f"Маска сохранена:\n{Path(path).name}"
            )

        except Exception as error:
            QMessageBox.warning(
                self,
                "Ошибка сохранения",
                str(error)
            )

    def closeEvent(self, event):
        app = QApplication.instance()
        app.removeEventFilter(self)
        super().closeEvent(event)


# ============================================================
# ЗАПУСК
# ============================================================

def main():
    app = QApplication(sys.argv)

    try:
        window = MaskEditor()
        window.show()
        sys.exit(app.exec())

    except Exception as error:
        QMessageBox.critical(
            None,
            "Ошибка редактора",
            str(error)
        )
        raise


if __name__ == "__main__":
    main()
