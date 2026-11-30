"""Render and interaction checks for text, views, tables and dropdowns."""

import math
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QItemSelectionModel, Qt
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QApplication, QComboBox, QLineEdit, QListWidget, QMenu, QPlainTextEdit,
        QProxyStyle, QStyle, QStyleFactory, QStyleOptionComboBox, QTableWidget, QTableWidgetItem,
        QTextBrowser, QTextEdit, QTreeWidget, QTreeWidgetItem,
    )
except ImportError as error:
    DEPENDENCY_ERROR = str(error)
else:
    DEPENDENCY_ERROR = None
    from ui_appearance import THEMES, apply_theme

    class BrightNativeControls(QProxyStyle):
        """Simulate a native style that tries to paint editable controls white."""

        def drawPrimitive(self, element, option, painter, widget=None):
            super().drawPrimitive(element, option, painter, widget)
            if element == QStyle.PrimitiveElement.PE_PanelLineEdit and isinstance(widget, QLineEdit):
                painter.fillRect(option.rect.adjusted(1, 1, -1, -1), QColor("white"))

        def drawComplexControl(self, control, option, painter, widget=None):
            super().drawComplexControl(control, option, painter, widget)
            if control == QStyle.ComplexControl.CC_ComboBox and isinstance(widget, QComboBox):
                rect = self.subControlRect(control, option, QStyle.SubControl.SC_ComboBoxEditField, widget)
                painter.fillRect(rect, QColor("white"))


def contrast(first, second):
    def luminance(color):
        channels = (color.redF(), color.greenF(), color.blueF())
        linear = (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels)
        return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722)))

    low, high = sorted((luminance(first), luminance(second)))
    return (high + .05) / (low + .05)


def pixel(image, x, y):
    scale = image.devicePixelRatio()
    return image.pixelColor(int((x + .5) * scale), int((y + .5) * scale))


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR)
class WidgetAppearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.original_palette = QPalette(self.app.palette())
        self.original_stylesheet = self.app.styleSheet()
        self.widgets = []
        self.styles = []
        # Install the application stylesheet before assigning per-widget proxy styles.
        # Qt otherwise may keep a widget-specific native style outside the QSS wrapper.
        apply_theme(self.app, "light")

    def tearDown(self):
        for widget in self.widgets:
            if isinstance(widget, QComboBox):
                widget.hidePopup()
            # Deliberately no widget.setStyle(None): unpolishing lets the style clear
            # the popup window hints it had set, which re-enters the same
            # style-replacement path show_widget() keeps the menus out of. Every
            # widget here is closed and deleted a few lines later, so a per-widget
            # style never outlives the widget it was installed on.
            widget.close()
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.styles.clear()
        self.app.setPalette(self.original_palette)
        self.app.setStyleSheet(self.original_stylesheet)

    def show_widget(self, widget, style_name):
        base = QStyleFactory.create(style_name)
        self.assertIsNotNone(base)
        style = BrightNativeControls(base)
        if isinstance(widget, QMenu):
            # The Windows 11 style applies Qt.FramelessWindowHint and
            # Qt.NoDropShadowWindowHint while it polishes a menu. Rebuilding the
            # flags of a top-level popup makes QWidgetPrivate::inheritStyle()
            # replace -- and release -- the QStyleSheetStyle wrapper that is still
            # running polish(), which faults on Windows. Asking for the same hints
            # first turns the style's calls into no-ops and leaves the popup with
            # one style object; the rendered menu is unaffected.
            widget.setWindowFlags(widget.windowFlags()
                                  | Qt.WindowType.FramelessWindowHint
                                  | Qt.WindowType.NoDropShadowWindowHint)
        widget.setStyle(style)
        widget.resize(250, 28 if isinstance(widget, (QLineEdit, QComboBox)) else 100)
        widget.show()
        self.app.processEvents()
        self.widgets.append(widget)
        self.styles.append(style)
        return widget

    def assert_visible_text_pixels(self, image, rect, background, minimum_contrast):
        scale = image.devicePixelRatio()
        left, top = max(0, rect.left()), max(0, rect.top())
        right = min(math.floor(image.width() / scale) - 1, rect.right())
        bottom = min(math.floor(image.height() / scale) - 1, rect.bottom())
        count = sum(
            contrast(image.pixelColor(x, y), background) >= minimum_contrast
            for y in range(math.floor(top * scale), math.ceil((bottom + 1) * scale))
            for x in range(math.floor(left * scale), math.ceil((right + 1) * scale))
        )
        self.assertGreaterEqual(count, 4, f"no visible text in {rect}")

    def assert_control(self, widget, theme, enabled):
        widget.setEnabled(enabled)
        self.app.processEvents()
        area = widget.viewport() if hasattr(widget, "viewport") else widget
        image = area.grab().toImage()
        background = pixel(image, area.width() - 55, area.height() // 2)
        colors = THEMES[theme]
        self.assertEqual(background.name(), colors["surface" if enabled else "window"])
        group = QPalette.ColorGroup.Active if enabled else QPalette.ColorGroup.Disabled
        text = widget.palette().color(group, QPalette.ColorRole.Text)
        self.assertEqual(text.name(), colors["text" if enabled else "muted"])
        self.assertGreaterEqual(contrast(text, background), 4.5 if enabled else 3)
        rect = area.rect().adjusted(4, 2, -70, -2)
        if hasattr(widget, "viewport"):
            rect.setBottom(min(rect.bottom(), 26))
        self.assert_visible_text_pixels(image, rect, background, 3 if enabled else 2)

    def test_text_fields_and_editors_in_both_themes_and_states(self):
        for style_name in QStyleFactory.keys():
            widgets = [QLineEdit("Readable text 420"), QTextEdit("Readable text 420"),
                       QPlainTextEdit("Readable text 420"), QTextBrowser()]
            widgets[-1].setPlainText("Readable text 420")
            for widget in widgets:
                self.show_widget(widget, style_name)
            for theme in ("dark", "light", "dark"):
                apply_theme(self.app, theme)
                for widget in widgets:
                    for enabled in (True, False):
                        with self.subTest(style=style_name, theme=theme,
                                          widget=type(widget).__name__, enabled=enabled):
                            self.assert_control(widget, theme, enabled)
                            text = widget.text() if isinstance(widget, QLineEdit) else widget.toPlainText()
                            self.assertEqual(text, "Readable text 420")

    def test_text_selection_and_content_survive_live_theme_changes(self):
        text = "Selected text 420"
        for style_name in QStyleFactory.keys():
            for widget_class in (QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser):
                widget = widget_class()
                if isinstance(widget, QLineEdit):
                    widget.setText(text)
                else:
                    widget.setPlainText(text)
                self.show_widget(widget, style_name)
                widget.activateWindow()
                widget.setFocus()
                widget.selectAll()
                self.app.processEvents()
                for theme in ("dark", "light", "dark"):
                    with self.subTest(style=style_name, widget=widget_class.__name__, theme=theme):
                        apply_theme(self.app, theme)
                        self.app.processEvents()
                        selected = (widget.selectedText() if isinstance(widget, QLineEdit)
                                    else widget.textCursor().selectedText())
                        self.assertEqual(selected, text)
                        palette = widget.palette()
                        self.assertEqual(palette.color(QPalette.ColorRole.Highlight).name(), THEMES[theme]["accent"])
                        self.assertGreaterEqual(contrast(palette.color(QPalette.ColorRole.Highlight),
                                                         palette.color(QPalette.ColorRole.HighlightedText)), 4.5)
                        area = widget.viewport() if hasattr(widget, "viewport") else widget
                        image = area.grab().toImage()
                        scale = image.devicePixelRatio()
                        selected_pixels = [
                            (x, y) for y in range(int(2 * scale), min(int(28 * scale), image.height() - 1))
                            for x in range(int(4 * scale), min(int(170 * scale), image.width() - 1))
                            if image.pixelColor(x, y).name() == THEMES[theme]["accent"]
                        ]
                        self.assertGreater(len(selected_pixels), 20)
                        left = min(x for x, _ in selected_pixels)
                        right = max(x for x, _ in selected_pixels)
                        top = min(y for _, y in selected_pixels)
                        bottom = max(y for _, y in selected_pixels)
                        foreground = QColor(THEMES[theme]["accent_text"])
                        text_pixels = sum(
                            max(abs(actual - wanted) for actual, wanted in zip(
                                image.pixelColor(x, y).getRgb()[:3], foreground.getRgb()[:3])) <= 40
                            for y in range(top, bottom + 1) for x in range(left, right + 1)
                        )
                        self.assertGreaterEqual(text_pixels, 4, "selected text is not visible")

    def make_views(self, style_name):
        listing = QListWidget()
        listing.addItems(["Normal entry", "Selected entry"])
        listing.setCurrentRow(1)
        tree = QTreeWidget()
        tree.setHeaderLabels(["Heading"])
        tree.addTopLevelItems([QTreeWidgetItem(["Normal entry"]), QTreeWidgetItem(["Selected entry"])])
        tree.setCurrentItem(tree.topLevelItem(1))
        table = QTableWidget(2, 1)
        table.setHorizontalHeaderLabels(["Heading"])
        table.setItem(0, 0, QTableWidgetItem("Normal entry"))
        table.setItem(1, 0, QTableWidgetItem("Selected entry"))
        table.horizontalHeader().setStretchLastSection(True)
        table.setCurrentCell(1, 0)
        return [self.show_widget(view, style_name) for view in (listing, tree, table)]

    def assert_view_item(self, view, row, expected_background, minimum_contrast):
        index = view.model().index(row, 0)
        rect = view.visualRect(index)
        self.assertTrue(rect.isValid())
        viewport = view.viewport()
        image = viewport.grab().toImage()
        # Some native popup styles report a row wider than their viewport.
        background = pixel(image, min(rect.right() - 8, viewport.width() - 8), rect.center().y())
        expected_colors = ((expected_background,) if isinstance(expected_background, str)
                           else expected_background)
        # Fusion may add a subtle gradient to a selected row.
        distance = min(max(abs(actual - wanted) for actual, wanted in zip(
            background.getRgb()[:3], QColor(expected).getRgb()[:3])) for expected in expected_colors)
        self.assertLessEqual(distance, 8)
        text_rect = rect.adjusted(3, 2, -10, -2)
        text_rect.setRight(min(text_rect.right(), text_rect.left() + 135))
        self.assert_visible_text_pixels(image, text_rect, background, minimum_contrast)

    def test_lists_trees_and_tables_show_normal_selected_and_disabled_items(self):
        for style_name in QStyleFactory.keys():
            views = self.make_views(style_name)
            for theme in ("dark", "light"):
                apply_theme(self.app, theme)
                colors = THEMES[theme]
                for view in views:
                    with self.subTest(style=style_name, theme=theme, view=type(view).__name__):
                        view.setEnabled(True)
                        index = view.model().index(1, 0)
                        view.setCurrentIndex(index)
                        view.selectionModel().select(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
                        self.app.processEvents()
                        self.assert_view_item(view, 0, colors["surface"], 3)
                        self.assert_view_item(view, 1, colors["accent"], 3)
                        palette = view.palette()
                        self.assertGreaterEqual(contrast(palette.color(QPalette.ColorRole.HighlightedText),
                                                         QColor(colors["accent"])), 4.5)
                        view.setEnabled(False)
                        self.app.processEvents()
                        # A disabled view keeps its selection, but both selected
                        # and unselected rows must remain legible.
                        self.assertTrue(view.selectionModel().isSelected(index))
                        self.assert_view_item(view, 0, colors["window"], 2)
                        self.assert_view_item(view, 1, colors["accent"], 3)
                        self.assertEqual(view.palette().color(QPalette.ColorGroup.Disabled,
                                                              QPalette.ColorRole.Text).name(), colors["muted"])

    def assert_combobox_arrow_visible(self, combo, minimum_contrast):
        option = QStyleOptionComboBox()
        combo.initStyleOption(option)
        rect = combo.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                            QStyle.SubControl.SC_ComboBoxArrow, combo)
        self.assertGreater(rect.width(), 6)
        self.assertGreater(rect.height(), 8)
        image = combo.grab().toImage()
        background = pixel(image, rect.center().x(), rect.top() + 3)
        interior = rect.adjusted(3, 4, -3, -4)
        self.assert_visible_text_pixels(image, interior, background, minimum_contrast)

    def test_combobox_fields_and_popup_are_readable_and_interactive(self):
        for style_name in QStyleFactory.keys():
            combos = [QComboBox(), QComboBox()]
            combos[1].setEditable(True)
            for combo in combos:
                combo.addItems(["First choice", "Second choice", "Unavailable heading"])
                combo.model().item(2).setEnabled(False)
                self.show_widget(combo, style_name)
            for iteration, theme in enumerate(("dark", "light", "dark")):
                apply_theme(self.app, theme)
                for combo in combos:
                    with self.subTest(style=style_name, theme=theme, editable=combo.isEditable()):
                        if iteration:
                            self.assertEqual(combo.currentIndex(), 1)
                        combo.setCurrentIndex(0)
                        self.assert_control(combo, theme, True)
                        self.assert_combobox_arrow_visible(combo, 3)
                        self.assert_control(combo, theme, False)
                        self.assert_combobox_arrow_visible(combo, 1.4)
                        combo.setEnabled(True)
                        combo.showPopup()
                        self.app.processEvents()
                        view = combo.view()
                        self.assertTrue(view.isVisible())
                        self.assert_view_item(view, 0, THEMES[theme]["accent"], 3)
                        self.assert_view_item(view, 1, THEMES[theme]["surface"], 3)
                        self.assert_view_item(view, 2, (THEMES[theme]["surface"],
                                                        THEMES[theme]["window"]), 2)
                        QTest.keyClick(view, Qt.Key.Key_Down)
                        self.assertEqual(view.currentIndex().row(), 1)
                        QTest.keyClick(view, Qt.Key.Key_Down)
                        self.assertEqual(view.currentIndex().row(), 1)  # skip disabled item
                        QTest.keyClick(view, Qt.Key.Key_Enter)
                        self.app.processEvents()
                        self.assertEqual(combo.currentIndex(), 1)
                        combo.hidePopup()

    def test_menu_normal_selected_and_disabled_actions_are_readable(self):
        for style_name in QStyleFactory.keys():
            menu = QMenu()
            active = menu.addAction("Selected action")
            normal = menu.addAction("Normal action")
            disabled = menu.addAction("Disabled action")
            disabled.setEnabled(False)
            self.show_widget(menu, style_name)
            for theme in ("dark", "light"):
                apply_theme(self.app, theme)
                menu.setActiveAction(active)
                self.app.processEvents()
                image = menu.grab().toImage()
                for action, color, min_contrast in ((active, "hover", 3), (normal, "panel", 3),
                                                     (disabled, "panel", 2)):
                    with self.subTest(style=style_name, theme=theme, action=action.text()):
                        rect = menu.actionGeometry(action)
                        background = pixel(image, rect.right() - 8, rect.center().y())
                        self.assertEqual(background.name(), THEMES[theme][color])
                        text_rect = rect.adjusted(20, 2, -10, -2)
                        self.assert_visible_text_pixels(image, text_rect, background, min_contrast)
