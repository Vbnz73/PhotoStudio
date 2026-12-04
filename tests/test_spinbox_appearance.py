"""Regression tests for numeric fields in both application themes."""

import math
import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QFile, QIODevice, Qt
    from PySide6.QtGui import QColor, QImage, QPalette
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QAbstractSpinBox, QApplication, QDoubleSpinBox, QLineEdit, QProxyStyle,
        QSpinBox, QStyle, QStyleFactory, QStyleOptionSpinBox,
    )
except ImportError as error:
    DEPENDENCY_ERROR = str(error)
else:
    DEPENDENCY_ERROR = None
    # A missing application or resource module is a real failure, not a reason to skip.
    from ui_appearance import THEMES, apply_theme

    class BrightNativeSpinStyle(QProxyStyle):
        """Simulate a native theme painting a white spinbox editor on dark palettes."""

        def drawPrimitive(self, element, option, painter, widget=None):
            super().drawPrimitive(element, option, painter, widget)
            if (element == QStyle.PrimitiveElement.PE_PanelLineEdit
                    and isinstance(widget, QLineEdit)
                    and isinstance(widget.parentWidget(), QAbstractSpinBox)):
                painter.fillRect(option.rect.adjusted(1, 1, -1, -1), QColor("white"))


def contrast(first, second):
    def luminance(color):
        components = (color.redF(), color.greenF(), color.blueF())
        linear = (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4
                  for c in components)
        return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722)))

    low, high = sorted((luminance(first), luminance(second)))
    return (high + .05) / (low + .05)


def rendered_pixel(image, x, y):
    scale = image.devicePixelRatio()
    return image.pixelColor(int((x + .5) * scale), int((y + .5) * scale))


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR)
class SpinBoxAppearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.original_palette = QPalette(self.app.palette())
        self.original_stylesheet = self.app.styleSheet()
        self.widgets = []
        self.styles = []

    def tearDown(self):
        for widget in self.widgets:
            widget.setStyle(None)
            widget.close()
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.styles.clear()
        self.app.setPalette(self.original_palette)
        self.app.setStyleSheet(self.original_stylesheet)

    def make_spin(self, spin_class, style_name, enabled=True):
        native_style = QStyleFactory.create(style_name)
        self.assertIsNotNone(native_style)
        style = BrightNativeSpinStyle(native_style)
        spin = spin_class()
        spin.setStyle(style)
        spin.setRange(0, 100)
        spin.setValue(5)
        spin.setEnabled(enabled)
        spin.resize(180, 28)
        spin.show()
        self.app.processEvents()
        self.styles.append(style)
        self.widgets.append(spin)
        return spin

    def button_rect(self, spin, subcontrol):
        option = QStyleOptionSpinBox()
        spin.initStyleOption(option)
        return spin.style().subControlRect(
            QStyle.ComplexControl.CC_SpinBox, option, subcontrol, spin,
        )

    def assert_arrow_visible(self, spin, subcontrol, minimum_contrast):
        self.app.processEvents()
        image = spin.grab().toImage()
        rect = self.button_rect(spin, subcontrol)
        self.assertGreater(rect.width(), 0)
        self.assertGreater(rect.height(), 0)
        background = rendered_pixel(image, rect.left() + 2, rect.center().y())
        interior = rect.adjusted(3, 2, -3, -2)
        scale = image.devicePixelRatio()
        visible_pixels = sum(
            contrast(image.pixelColor(x, y), background) >= minimum_contrast
            for y in range(math.floor(interior.top() * scale), math.ceil((interior.bottom() + 1) * scale))
            for x in range(math.floor(interior.left() * scale), math.ceil((interior.right() + 1) * scale))
        )
        self.assertGreaterEqual(visible_pixels, 3, f"arrow not visible: {subcontrol}")
        return rect

    def test_compiled_arrow_resources_match_the_theme_and_sources(self):
        root = Path(__file__).resolve().parents[1] / "resources" / "spinbox"
        for theme, colors in THEMES.items():
            for direction in ("up", "down"):
                for disabled in (False, True):
                    name = f"{direction}{'-disabled' if disabled else ''}.svg"
                    resource_path = f":/photostudio/spinbox/{theme}/{name}"
                    with self.subTest(theme=theme, image=name):
                        resource = QFile(resource_path)
                        self.assertTrue(resource.open(QIODevice.OpenModeFlag.ReadOnly))
                        data = bytes(resource.readAll())
                        resource.close()
                        self.assertEqual(data, (root / theme / name).read_bytes())
                        self.assertIn(colors["muted" if disabled else "text"].encode(), data)
                        self.assertFalse(QImage(resource_path).isNull())

    def test_numeric_fields_stay_readable_with_a_light_native_renderer(self):
        for theme in ("dark", "light"):
            apply_theme(self.app, theme)
            for style_name in QStyleFactory.keys():
                for spin_class in (QSpinBox, QDoubleSpinBox):
                    for enabled in (True, False):
                        with self.subTest(theme=theme, style=style_name,
                                          spin=spin_class.__name__, enabled=enabled):
                            spin = self.make_spin(spin_class, style_name, enabled)
                            rendered = spin.grab().toImage()
                            background = rendered_pixel(rendered, spin.width() // 2, spin.height() // 2)
                            expected = QColor(THEMES[theme]["surface" if enabled else "window"])
                            self.assertEqual(background.name(), expected.name())
                            group = (QPalette.ColorGroup.Active if enabled
                                     else QPalette.ColorGroup.Disabled)
                            text = spin.lineEdit().palette().color(group, QPalette.ColorRole.Text)
                            self.assertGreaterEqual(contrast(text, background), 4.5 if enabled else 3.0)

    def test_both_arrows_are_visible_and_work_in_both_themes(self):
        for theme in ("dark", "light"):
            apply_theme(self.app, theme)
            for style_name in QStyleFactory.keys():
                for spin_class in (QSpinBox, QDoubleSpinBox):
                    with self.subTest(theme=theme, style=style_name, spin=spin_class.__name__):
                        spin = self.make_spin(spin_class, style_name)
                        if isinstance(spin, QDoubleSpinBox):
                            spin.setSingleStep(.5)
                        step = spin.singleStep()
                        up = self.assert_arrow_visible(spin, QStyle.SubControl.SC_SpinBoxUp, 3)
                        down = self.assert_arrow_visible(spin, QStyle.SubControl.SC_SpinBoxDown, 3)
                        QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=up.center())
                        self.assertAlmostEqual(spin.value(), 5 + step)
                        QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=down.center())
                        self.assertAlmostEqual(spin.value(), 5)
                        QTest.keyClick(spin, Qt.Key.Key_Up)
                        self.assertAlmostEqual(spin.value(), 5 + step)
                        spin.setValue(spin.maximum())
                        self.assert_arrow_visible(spin, QStyle.SubControl.SC_SpinBoxUp, 2)
                        QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=up.center())
                        self.assertEqual(spin.value(), spin.maximum())
                        spin.setValue(spin.minimum())
                        self.assert_arrow_visible(spin, QStyle.SubControl.SC_SpinBoxDown, 2)
                        QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=down.center())
                        self.assertEqual(spin.value(), spin.minimum())
                        spin.setValue(5)
                        spin.setEnabled(False)
                        self.assert_arrow_visible(spin, QStyle.SubControl.SC_SpinBoxUp, 2)
                        self.assert_arrow_visible(spin, QStyle.SubControl.SC_SpinBoxDown, 2)
                        QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=down.center())
                        self.assertAlmostEqual(spin.value(), 5)

    def test_switching_theme_preserves_value_and_selection(self):
        apply_theme(self.app, "light")
        spin = self.make_spin(QSpinBox, QStyleFactory.keys()[0])
        spin.setValue(42)
        spin.activateWindow()
        spin.setFocus()
        spin.lineEdit().selectAll()
        self.app.processEvents()
        for theme in ("dark", "light"):
            apply_theme(self.app, theme)
            self.app.processEvents()
            self.assertEqual(spin.value(), 42)
            self.assertEqual(spin.lineEdit().selectedText(), "42")
            palette = spin.lineEdit().palette()
            self.assertGreaterEqual(contrast(palette.color(QPalette.ColorRole.HighlightedText),
                                             palette.color(QPalette.ColorRole.Highlight)), 4.5)
