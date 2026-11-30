"""Shared PhotoStudio appearance, lightweight vector icons and control help."""

import math
from html import escape

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout

# Registers the arrows used by Qt's stylesheet. After changing their sources,
# regenerate with: pyside6-rcc resources/spinbox.qrc -o ui_spinbox_icons_rc.py
import ui_spinbox_icons_rc  # noqa: F401


THEMES = {
    "light": {
        "window": "#eef1f5", "surface": "#ffffff", "panel": "#f7f9fc",
        "text": "#202c3b", "muted": "#778290", "border": "#c5ced9",
        "hover": "#e3ebf7", "selected": "#d5e5fa", "accent": "#3067ad",
        "accent_text": "#ffffff", "icon": "#304d73", "canvas": "#dfe5ed",
    },
    "dark": {
        "window": "#242a33", "surface": "#303742", "panel": "#2a313b",
        "text": "#e6ebf2", "muted": "#929ca9", "border": "#505d6b",
        "hover": "#3b485a", "selected": "#405b7d", "accent": "#81b5f4",
        "accent_text": "#132236", "icon": "#d2e4f9", "canvas": "#343c47",
    },
}


def apply_theme(application, theme):
    """Apply one palette and stylesheet to the existing widgets and dialogs."""
    colors = THEMES[theme]
    palette = QPalette()
    for role, name in (
        (QPalette.ColorRole.Window, "window"),
        (QPalette.ColorRole.WindowText, "text"),
        (QPalette.ColorRole.Base, "surface"),
        (QPalette.ColorRole.AlternateBase, "panel"),
        (QPalette.ColorRole.Text, "text"),
        (QPalette.ColorRole.Button, "panel"),
        (QPalette.ColorRole.ButtonText, "text"),
        (QPalette.ColorRole.ToolTipBase, "surface"),
        (QPalette.ColorRole.ToolTipText, "text"),
        (QPalette.ColorRole.Highlight, "accent"),
        (QPalette.ColorRole.HighlightedText, "accent_text"),
        (QPalette.ColorRole.Link, "accent"),
        (QPalette.ColorRole.PlaceholderText, "muted"),
        (QPalette.ColorRole.Dark, "canvas"),
    ):
        palette.setColor(role, QColor(colors[name]))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText, QPalette.ColorRole.PlaceholderText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors["muted"]))
    application.setPalette(palette)
    application.setStyleSheet("""
        QMainWindow, QDialog, QWidget { color: %(text)s; }
        QMainWindow, QDialog { background: %(window)s; }
        QToolTip { color: %(text)s; background: %(surface)s; border: 1px solid %(border)s;
                   padding: 5px; }
        QMenuBar, QMenu, QToolBar, QStatusBar { background: %(panel)s; color: %(text)s; }
        QMenuBar::item { padding: 5px 9px; background: transparent; }
        QMenuBar::item:selected, QMenu::item:selected { background: %(hover)s; }
        QMenu { border: 1px solid %(border)s; padding: 4px; }
        QMenu::item { padding: 5px 24px 5px 24px; }
        QMenu::item:checked { background: %(selected)s; }
        QMenu::item:checked:selected { background: %(hover)s; }
        QMenu::item:disabled { color: %(muted)s; }
        QToolBar#main_toolbar { border: 0; border-bottom: 1px solid %(border)s;
                                padding: 3px 6px; spacing: 3px; }
        QToolBar#main_toolbar QToolButton { border: 1px solid transparent; border-radius: 5px;
                                           padding: 5px 8px; }
        QToolBar#main_toolbar QToolButton:hover { background: %(hover)s; }
        QToolBar#main_toolbar QToolButton:checked { background: %(selected)s;
                                                     border: 1px solid %(accent)s; }
        QToolBar#main_toolbar QToolButton:disabled { color: %(muted)s; }
        QDockWidget::title { background: %(panel)s; padding: 5px 7px; }
        QGroupBox { border: 1px solid %(border)s; border-radius: 5px;
                    margin-top: 11px; padding-top: 8px; }
        QGroupBox::title { subcontrol-origin: margin; left: 9px; padding: 0 4px; }
        QPushButton { background: %(panel)s; border: 1px solid %(border)s;
                      border-radius: 4px; padding: 5px 8px; }
        QPushButton:hover { background: %(hover)s; border-color: %(accent)s; }
        QPushButton:pressed, QPushButton:checked { background: %(selected)s; border-color: %(accent)s; }
        QPushButton:disabled { color: %(muted)s; border-color: %(border)s; background: %(window)s; }
        QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser, QComboBox,
        QListView, QTreeView, QTableView { background: %(surface)s; color: %(text)s;
                                           selection-background-color: %(accent)s;
                                           selection-color: %(accent_text)s;
                                           border: 1px solid %(border)s; }
        QLineEdit, QComboBox { border-radius: 3px; padding: 3px; }
        QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled, QTextBrowser:disabled,
        QComboBox:disabled, QListView:disabled, QTreeView:disabled, QTableView:disabled {
            color: %(muted)s; background: %(window)s;
        }
        /* Native spinbox backgrounds can ignore the palette (notably on Windows).
           Style the whole control and both arrows so foreground and background
           stay readable without relying on the operating-system theme. */
        QAbstractSpinBox { background: %(surface)s; color: %(text)s;
                           border: 1px solid %(border)s; border-radius: 3px;
                           padding: 1px 20px 1px 3px;
                           selection-background-color: %(accent)s;
                           selection-color: %(accent_text)s; }
        QAbstractSpinBox:focus { border-color: %(accent)s; }
        QAbstractSpinBox:disabled { background: %(window)s; color: %(muted)s; }
        QAbstractSpinBox QLineEdit { background: transparent; color: %(text)s;
                                     border: 0; padding: 0; }
        QAbstractSpinBox QLineEdit:disabled { background: transparent; color: %(muted)s; }
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {
            subcontrol-origin: border; width: 17px; background: %(panel)s;
            border-left: 1px solid %(border)s;
        }
        QAbstractSpinBox::up-button { subcontrol-position: top right;
                                      border-bottom: 1px solid %(border)s;
                                      border-top-right-radius: 3px; }
        QAbstractSpinBox::down-button { subcontrol-position: bottom right;
                                        border-bottom-right-radius: 3px; }
        QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover { background: %(hover)s; }
        QAbstractSpinBox::up-button:pressed, QAbstractSpinBox::down-button:pressed { background: %(selected)s; }
        QAbstractSpinBox::up-button:disabled, QAbstractSpinBox::down-button:disabled { background: %(window)s; }
        QAbstractSpinBox::up-arrow { image: url(:/photostudio/spinbox/%(theme)s/up.svg);
                                     width: 9px; height: 6px; }
        QAbstractSpinBox::down-arrow { image: url(:/photostudio/spinbox/%(theme)s/down.svg);
                                       width: 9px; height: 6px; }
        QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {
            image: url(:/photostudio/spinbox/%(theme)s/up-disabled.svg);
        }
        QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {
            image: url(:/photostudio/spinbox/%(theme)s/down-disabled.svg);
        }
        QCheckBox::indicator:unchecked { width: 12px; height: 12px;
                                        border: 1px solid %(muted)s; background: %(surface)s; }
        QCheckBox::indicator:unchecked:disabled { border-color: %(border)s; background: %(window)s; }
        QHeaderView::section { background: %(panel)s; color: %(text)s;
                               border: 1px solid %(border)s; padding: 3px; }
        QTabWidget::pane { border: 1px solid %(border)s; }
        QTabBar::tab { background: %(panel)s; padding: 5px 9px; border: 1px solid %(border)s; }
        QTabBar::tab:selected { background: %(selected)s; }
        QSlider::groove:horizontal { height: 4px; background: %(border)s; border-radius: 2px; }
        QSlider::handle:horizontal { width: 14px; margin: -5px 0; border-radius: 7px;
                                     background: %(accent)s; }
        QLabel#filePreview { background: %(canvas)s; color: %(text)s; border: 1px solid %(border)s; }
    """ % {**colors, "theme": theme})


def _draw_icon(painter, name):
    """Draw all toolbar icons on the same 24×24 logical-pixel grid."""
    def line(x1, y1, x2, y2):
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def path(points):
        shape = QPainterPath(QPointF(*points[0]))
        for point in points[1:]:
            shape.lineTo(QPointF(*point))
        painter.drawPath(shape)

    if name == "open_photo":
        painter.drawRoundedRect(QRectF(3, 4, 18, 16), 2, 2)
        painter.drawEllipse(QPointF(9, 9), 1.5, 1.5)
        path(((5, 18), (10, 13), (13, 16), (16, 12), (20, 17)))
    elif name == "folder":
        path(((3, 19), (3, 6), (9, 6), (11, 8), (21, 8), (21, 19), (3, 19)))
    elif name == "export":
        path(((5, 11), (5, 20), (19, 20), (19, 11)))
        line(12, 15, 12, 3)
        path(((8, 7), (12, 3), (16, 7)))
    elif name == "sheet":
        painter.drawRoundedRect(QRectF(5, 3, 14, 18), 1.5, 1.5)
        for y in (8, 12, 16):
            line(8, y, 16, y)
    elif name == "print":
        path(((7, 9), (7, 3), (17, 3), (17, 9)))
        painter.drawRoundedRect(QRectF(3, 9, 18, 8), 2, 2)
        path(((7, 14), (17, 14), (17, 21), (7, 21), (7, 14)))
        line(17, 11.5, 18, 11.5)
    elif name == "exit":
        path(((10, 4), (5, 4), (5, 20), (10, 20)))
        line(9, 12, 21, 12)
        path(((17, 8), (21, 12), (17, 16)))
    elif name == "photos":
        for x in (4, 13):
            for y in (4, 13):
                painter.drawRoundedRect(QRectF(x, y, 7, 7), 1, 1)
    elif name == "markup":
        path(((4, 9), (4, 4), (9, 4)))
        path(((15, 4), (20, 4), (20, 9)))
        path(((20, 15), (20, 20), (15, 20)))
        path(((9, 20), (4, 20), (4, 15)))
        painter.drawEllipse(QPointF(12, 12), 3, 3)
        line(12, 7, 12, 9)
        line(12, 15, 12, 17)
    elif name == "processing":
        for y, x in ((6, 8), (12, 16), (18, 10)):
            line(3, y, x - 2, y)
            line(x + 2, y, 21, y)
            painter.drawEllipse(QPointF(x, y), 2, 2)
    elif name == "light":
        painter.drawEllipse(QPointF(12, 12), 4, 4)
        for i in range(8):
            angle = math.pi * i / 4
            line(12 + math.cos(angle) * 7, 12 + math.sin(angle) * 7,
                 12 + math.cos(angle) * 9, 12 + math.sin(angle) * 9)
    elif name == "dark":
        shape = QPainterPath(QPointF(15.5, 3.4))
        shape.cubicTo(9, 4, 5, 8.1, 5, 13)
        shape.cubicTo(5, 18, 9.4, 21, 13.5, 20.5)
        shape.cubicTo(17, 20.1, 19.8, 17.6, 20.5, 14.5)
        shape.cubicTo(14.5, 15.6, 11, 10, 15.5, 3.4)
        painter.drawPath(shape)
    elif name == "help":
        painter.drawEllipse(QPointF(12, 12), 9, 9)
        font = QFont()
        font.setBold(True)
        font.setPixelSize(15)
        painter.setFont(font)
        painter.drawText(QRectF(4, 3, 16, 18), Qt.AlignmentFlag.AlignCenter, "?")


def themed_icon(name, theme):
    colors = THEMES[theme]
    icon = QIcon()
    for mode, color in ((QIcon.Mode.Normal, colors["icon"]),
                        (QIcon.Mode.Disabled, colors["muted"])):
        pixmap = QPixmap(24, 24)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        _draw_icon(painter, name)
        painter.end()
        icon.addPixmap(pixmap, mode)
    return icon


# Only commands implemented by PhotoStudio and the new menu actions are listed.
SHORTCUT_GROUPS = (
    ("Общие команды", (
        ("Ctrl+O", "Открыть фотографию."),
        ("Ctrl+Shift+S", "Экспортировать зафиксированную композицию."),
        ("F1", "Открыть эту справку."),
        ("Tab / Shift+Tab", "Перейти к следующему / предыдущему элементу интерфейса."),
        ("Esc", "Закрыть диалог или отменить выбор цвета пипеткой."),
    )),
    ("Фотографии и папки", (
        ("Щелчок / Ctrl+щелчок / Shift+щелчок", "Выбрать фото, несколько фото или диапазон в сетке."),
        ("Двойной щелчок по фото", "Открыть выбранную фотографию."),
        ("Правая кнопка в сетке", "Открыть контекстное меню фотографий."),
        ("Ctrl+C / Ctrl+X / Ctrl+V", "Копировать, вырезать или вставить фото при фокусе в сетке или дереве папок."),
        ("Delete", "Удалить выбранные фото при фокусе в сетке или дереве папок."),
        ("F2", "Переименовать выбранную фотографию при фокусе в сетке."),
        ("Перетащить фото на папку", "Переместить выбранные фото в эту папку."),
        ("Перетащить файлы или папки в сетку", "Скопировать фотографии или папки в текущую папку."),
    )),
    ("Просмотр и разметка", (
        ("Ctrl+колесо", "Масштабировать фотографию вокруг курсора."),
        ("Space + перетаскивание ЛКМ / перетаскивание ПКМ", "Перемещать фотографию, не рисуя кистью."),
        ("Двойной щелчок ЛКМ по рабочей области", "Найти лицо и глаза, пока композиция не зафиксирована."),
        ("Двойной щелчок другой кнопкой", "Вписать фотографию в рабочую область."),
        ("ЛКМ внутри рамки / за сторону или угол", "Переместить рамку / изменить её размер."),
        ("Shift + перетаскивание рамки", "Ограничить перемещение одной осью."),
        ("Alt+Shift + перетаскивание края рамки", "Изменять размер пропорционально относительно центра."),
        ("ЛКМ по фото после выбора маркера", "Поставить отметку глаза внутри рамки либо макушки или подбородка на фото; отметки можно перетаскивать."),
        ("Колесо над отметкой глаза", "Изменить увеличение лупы; саму лупу можно перетаскивать."),
    )),
    ("Кисти и история фона", (
        ("ЛКМ / перетаскивание ЛКМ", "Нарисовать жест выбранной кистью окраски или отмены."),
        ("Х / [ / { и Ъ / ] / }", "Уменьшить и увеличить активную кисть физическими клавишами справа от P."),
        ("Ctrl+Z (Ctrl+Я) / Ctrl+Shift+Z (Ctrl+Shift+Я)", "Отменить / повторить жест кисти в рабочей области; в текстовых полях работает их собственная история."),
        ("Ползунок мягкости", "Изменить мягкость кисти; отдельной горячей клавиши нет."),
    )),
    ("Печатный лист и пипетка", (
        ("ЛКМ / Ctrl+ЛКМ по фото на листе", "Выбрать фото / добавить или снять выделение."),
        ("Перетаскивание ЛКМ на листе", "Переместить фотографию."),
        ("Delete / Backspace на листе", "Убрать выделенные фото из раскладки."),
        ("Двойной ЛКМ по пустой ячейке", "Вернуть фотографию в свободную ячейку."),
        ("ЛКМ / ПКМ / Esc в пипетке", "Выбрать цвет / отменить выбор."),
    )),
)


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Горячие клавиши и управление")
        self.resize(720, 620)
        layout = QVBoxLayout(self)
        self.content = QTextBrowser(self)
        self.content.setOpenExternalLinks(False)
        parts = ["<h2>Горячие клавиши и управление</h2>",
                 "<p>Команды зависят от активной области и выбранного инструмента.</p>"]
        for title, entries in SHORTCUT_GROUPS:
            parts.append(f"<h3>{escape(title)}</h3><ul>")
            parts.extend(f"<li><b>{escape(key)}</b> — {escape(description)}</li>"
                         for key, description in entries)
            parts.append("</ul>")
        parts.append("<p>Режимы переключаются кнопками панели или меню «Режим».</p>")
        self.content.setHtml("".join(parts))
        layout.addWidget(self.content)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Закрыть")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
