"""Панель «История»: единые отмена/повтор и переход к любому состоянию.

Панель отражает **одну** историю документа (``DocumentHistory``) и не имеет
собственных стеков. Она только показывает пункты и просит контроллер
перейти к выбранному состоянию. Поэтому:

* смена раздела обработки не сбрасывает список;
* кнопки «Отменить»/«Повторить» всегда синхронизированы с историей;
* щелчок по пункту — это ``jump_to`` (те же дельты, что и у undo/redo);
* «Исходное состояние» — нулевой пункт, доступный всегда.

Модуль зависит только от QtWidgets; проверяется headless (offscreen).
"""

import weakref

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

ORIGIN_LABEL = "Исходное состояние"


class HistoryPanel(QWidget):
    """Список пунктов истории с переходом к любому из них."""

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self._updating = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        self.list_widget = QListWidget(self)
        self.list_widget.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.list_widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.list_widget.setToolTip(
            "Щёлкните пункт, чтобы вернуться к этому состоянию документа."
        )
        self.list_widget.currentRowChanged.connect(self._on_row_selected)
        layout.addWidget(self.list_widget, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        self.undo_button = QPushButton("↶ Отменить", self)
        self.undo_button.setToolTip("Отменить последнее действие (Ctrl+Z)")
        self.undo_button.clicked.connect(self._undo)
        self.redo_button = QPushButton("↷ Повторить", self)
        self.redo_button.setToolTip("Повторить отменённое действие (Ctrl+Shift+Z)")
        self.redo_button.clicked.connect(self._redo)
        buttons.addWidget(self.undo_button)
        buttons.addWidget(self.redo_button)
        layout.addLayout(buttons)

        self.summary = QLabel("", self)
        self.summary.setWordWrap(True)
        # Цвет подписи берём из палитры Qt, чтобы он читался в обеих темах.
        layout.addWidget(self.summary)

        history = self.controller.history()
        # Слабая ссылка: панель не удерживается историей документа и не
        # обращается к удалённым C++ объектам после закрытия окна.
        self._listener_ref = weakref.WeakMethod(self._history_listener)
        history.add_listener(self._listener_ref)
        self.controller.state_changed.connect(self.refresh)
        self.refresh()

    # ---- синхронизация ---------------------------------------------------
    def _alive(self) -> bool:
        """Панель ещё существует как C++ объект?

        Слушатель истории — обычный Python-callback, поэтому Qt не снимает
        его автоматически при удалении виджета. Без этой проверки смена
        состояния документа после удаления панели обращается к мёртвому
        QListWidget и роняет процесс.
        """
        try:
            shiboken_module = __import__("shiboken6")
        except ImportError:  # pragma: no cover - окружение без shiboken
            return True
        try:
            return bool(shiboken_module.isValid(self))
        except Exception:  # pragma: no cover
            return False

    def _history_listener(self, _history=None):
        if not self._alive():
            self._detach()
            return
        self.refresh()

    def _detach(self) -> None:
        """Снять подписку на историю.

        Подписка — слабая ссылка, поэтому даже забытая панель не мешает
        сборке мусора и не удерживает историю документа живой.
        """
        try:
            self.controller.history().remove_listener(self._listener_ref)
        except Exception:
            pass

    def detach(self) -> None:
        """Публичный отвод подписки (вызывается при закрытии панели)."""
        self._detach()

    def closeEvent(self, event):
        self._detach()
        super().closeEvent(event)

    def refresh(self):
        """Перестроить список по текущему состоянию истории."""
        if self._updating or not self._alive():
            return
        self._updating = True
        try:
            history = self.controller.history()
            entries = history.entries()
            index = history.index()
            self.list_widget.blockSignals(True)
            self.list_widget.clear()
            palette = self.list_widget.palette()
            muted_text = palette.color(
                QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text
            )
            origin = QListWidgetItem(ORIGIN_LABEL)
            origin.setData(Qt.ItemDataRole.UserRole, 0)
            self.list_widget.addItem(origin)
            for position, entry in enumerate(entries, start=1):
                item = QListWidgetItem(entry.label or f"Шаг {position}")
                item.setData(Qt.ItemDataRole.UserRole, position)
                if position > index:
                    # Цвет отменённых пунктов берём из палитры текущей темы.
                    item.setForeground(muted_text)
                # Для применённых пунктов цвет не переопределяем: Qt сам
                # использует актуальный цвет текста списка в выбранной теме.
                self.list_widget.addItem(item)
            self.list_widget.setCurrentRow(index)
            current_item = self.list_widget.item(index)
            if current_item is not None:
                self.list_widget.scrollToItem(
                    current_item, QAbstractItemView.ScrollHint.EnsureVisible
                )
            self.list_widget.blockSignals(False)

            self.undo_button.setEnabled(history.can_undo())
            self.redo_button.setEnabled(history.can_redo())
            undo_label = history.undo_label()
            redo_label = history.redo_label()
            self.undo_button.setToolTip(
                f"Отменить: {undo_label} (Ctrl+Z)" if undo_label
                else "Нет действий для отмены"
            )
            self.redo_button.setToolTip(
                f"Повторить: {redo_label} (Ctrl+Shift+Z)" if redo_label
                else "Нет действий для повтора"
            )
            used_mb = history.bytes_used() / (1024 * 1024)
            self.summary.setText(
                f"Пунктов: {len(entries)} · применено: {index} · "
                f"память дельт: {used_mb:.1f} МБ"
            )
        finally:
            self._updating = False

    # ---- действия --------------------------------------------------------
    def _on_row_selected(self, row):
        if self._updating or row < 0:
            return
        item = self.list_widget.item(row)
        if item is None:
            return
        target = item.data(Qt.ItemDataRole.UserRole)
        if target is None:
            return
        if target == self.controller.history().index():
            return
        self.controller.jump_to_history(int(target))
        self.refresh()

    def _undo(self):
        self.controller.undo()
        self.refresh()

    def _redo(self):
        self.controller.redo()
        self.refresh()


__all__ = ["HistoryPanel", "ORIGIN_LABEL"]
