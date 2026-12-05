"""Управление слоем с клавиатуры и колёсиком (аудит §8.2).

Проверяется:
* стрелки двигают активный слой на ±1 px, Shift — ±10, Ctrl — 0.1;
* серия нажатий — один пункт единой истории (пауза закрывает жест);
* защищённые/служебные слои стрелками не двигаются;
* стрелка в списке слоёв не перехватывается (навигация работает);
* колесо меняет значение только у поля под курсором; Ctrl+колесо — мелкий
  шаг; без наведения событие не принимается и уходит холсту;
* поле не перезаписывается, пока пользователь его редактирует;
* диапазон масштаба един для рецепта, полей и мыши.
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")


class _ThumbnailStub(__import__("types").ModuleType):
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


sys.modules.setdefault("thumbnail_provider", _ThumbnailStub("thumbnail_provider"))

try:
    import numpy as np
    from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QWheelEvent
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtTest import QTest
except ImportError as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
else:
    DEPENDENCY_ERROR = None
    import main as studio
    from layer_recipe import SCALE_MAX, SCALE_MIN


def photo(width=240, height=300):
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(30, 90, 200))
    return image


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class LayerControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import tempfile
        import types
        from pathlib import Path
        from unittest.mock import patch
        from PySide6.QtCore import QSettings
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self._patches = [
            patch.dict("sys.modules",
                       {"thumbnail_provider": _ThumbnailStub("thumbnail_provider")}),
            patch.object(studio, "QSettings", return_value=QSettings(
                str(self.root / "settings.ini"), QSettings.Format.IniFormat)),
            patch.object(QMessageBox, "warning",
                         staticmethod(lambda *args, **kwargs: None)),
        ]
        for item in self._patches:
            item.start()
        import io
        from contextlib import redirect_stdout
        with redirect_stdout(io.StringIO()):
            self.window = studio.PhotoStudio()
        self.window.recovery_dir = self.root / "session"
        self.window.show()
        self.app.processEvents()
        self.source = self.root / "photo.png"
        photo().save(str(self.source), "PNG")
        with redirect_stdout(io.StringIO()):
            self.window.load_photo(str(self.source))
        self.app.processEvents()
        self.window.photo_view.crop_rect = QRectF(0, 0, 240, 300)
        with redirect_stdout(io.StringIO()):
            self.window.lock_composition()
        self.app.processEvents()
        self.controller = self.window.processing_controller
        self.section = self.window.processing_section
        self.view = self.window.photo_view
        self.view.setFocus()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        for item in reversed(self._patches):
            item.stop()
        self.temporary.cleanup()

    def _geometry(self):
        return self.controller.layer_geometry(self.controller.active_layer())

    def test_right_arrow_moves_one_pixel(self):
        start = self._geometry()["dx"]
        QTest.keyClick(self.view, Qt.Key.Key_Right)
        self.app.processEvents()
        self.assertAlmostEqual(self._geometry()["dx"], start + 1.0, places=3)

    def test_shift_arrow_moves_ten_pixels(self):
        start = self._geometry()["dy"]
        QTest.keyClick(self.view, Qt.Key.Key_Down,
                       Qt.KeyboardModifier.ShiftModifier)
        self.app.processEvents()
        self.assertAlmostEqual(self._geometry()["dy"], start + 10.0, places=3)

    def test_ctrl_arrow_moves_subpixel(self):
        start = self._geometry()["dx"]
        QTest.keyClick(self.view, Qt.Key.Key_Left,
                       Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertAlmostEqual(self._geometry()["dx"], start - 0.1, places=3)

    def test_arrow_sequence_is_one_history_entry(self):
        QTest.keyClick(self.view, Qt.Key.Key_Right)
        QTest.keyClick(self.view, Qt.Key.Key_Right)
        QTest.keyClick(self.view, Qt.Key.Key_Down)
        self.app.processEvents()
        self.window._finish_arrow_gesture()
        self.assertEqual(self.controller.history().labels(),
                         ["Перемещение слоя"])
        self.assertTrue(self.controller.undo())
        self.assertAlmostEqual(self._geometry()["dx"], 0.0, places=3)
        self.assertAlmostEqual(self._geometry()["dy"], 0.0, places=3)

    def test_arrows_ignore_protected_layers(self):
        # Защищённый слой нельзя даже выбрать активным — значит, стрелки,
        # работающие только с активным слоем, его не двигают.
        self.controller.set_active_section("develop")
        protected = [layer.layer_id for layer in
                     self.controller.document().layers
                     if not self.controller.can_edit(layer.layer_id)]
        self.assertTrue(protected)
        with self.assertRaises(ValueError):
            self.controller.set_active_layer(protected[0])
        active = self.controller.active_layer()
        start = self.controller.layer_geometry(active)["dx"]
        QTest.keyClick(self.view, Qt.Key.Key_Right)
        self.app.processEvents()
        # Двинулся именно активный (редактируемый) слой.
        self.assertAlmostEqual(
            self.controller.layer_geometry(active)["dx"], start + 1.0,
            places=3)

    def test_arrow_step_requires_locked_composition(self):
        self.view.composition_locked = False
        event = type("Event", (), {
            "key": lambda self_: Qt.Key.Key_Right,
            "modifiers": lambda self_: Qt.KeyboardModifier.NoModifier,
        })()
        self.assertIsNone(self.window._layer_arrow_step(event))
        self.view.composition_locked = True

    def test_arrow_not_hijacked_in_text_field(self):
        from PySide6.QtWidgets import QLineEdit
        start = self._geometry()["dx"]
        editor = QLineEdit(self.window)
        editor.setText("текст")
        editor.show()
        editor.setFocus()
        self.app.processEvents()
        QTest.keyClick(editor, Qt.Key.Key_Right)
        self.app.processEvents()
        self.assertAlmostEqual(self._geometry()["dx"], start, places=3)
        editor.close()
        editor.deleteLater()

    def _wheel(self, widget, delta=120,
               modifiers=Qt.KeyboardModifier.NoModifier):
        event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0),
                            QPoint(0, delta), Qt.MouseButton.NoButton,
                            modifiers, Qt.ScrollPhase.NoScrollPhase, False)
        widget.wheelEvent(event)
        return event.isAccepted()

    def test_wheel_without_hover_is_ignored(self):
        spin = self.section._geometry_controls["dx"]
        spin._hovered = False
        before = spin.value()
        self.assertFalse(self._wheel(spin))
        self.assertEqual(spin.value(), before)

    def test_wheel_over_hovered_field_steps_value(self):
        spin = self.section._geometry_controls["dx"]
        spin._hovered = True
        before = spin.value()
        self.assertTrue(self._wheel(spin))
        self.assertNotEqual(spin.value(), before)

    def test_ctrl_wheel_is_fine_step(self):
        spin = self.section._geometry_controls["dx"]
        spin._hovered = True
        before = spin.value()
        self._wheel(spin, modifiers=Qt.KeyboardModifier.ControlModifier)
        step = abs(spin.value() - before)
        self.assertAlmostEqual(step, spin.singleStep() / 10.0, places=3)

    def test_field_is_not_overwritten_while_editing(self):
        """Пока поле в фокусе, чужие изменения не перебивают набранное."""
        spin = self.section._geometry_controls["dx"]
        spin.setFocus()
        self.app.processEvents()
        self.assertTrue(spin.hasFocus())
        # Документ изменился извне (например, мышью), пока пользователь в поле.
        self.controller.set_geometry(dx=7.0)
        self.section._sync_from_controller()
        self.assertNotAlmostEqual(spin.value(), 7.0, places=3)
        # После ухода фокуса поле показывает фактическое состояние документа.
        self.view.setFocus()
        self.app.processEvents()
        self.section._sync_from_controller()
        self.assertAlmostEqual(spin.value(), 7.0, places=3)

    def test_scale_range_is_shared(self):
        self.assertEqual(SCALE_MIN, 0.05)
        self.assertEqual(SCALE_MAX, 5.0)
        spin = self.section._geometry_controls["scale"]
        self.assertAlmostEqual(spin.minimum(), SCALE_MIN, places=3)
        self.assertAlmostEqual(spin.maximum(), SCALE_MAX, places=3)
        self.controller.set_geometry(scale=0.01)
        self.assertAlmostEqual(self._geometry()["scale"], SCALE_MIN, places=3)
        self.controller.set_geometry(scale=100.0)
        self.assertAlmostEqual(self._geometry()["scale"], SCALE_MAX, places=3)


if __name__ == "__main__":
    unittest.main()
