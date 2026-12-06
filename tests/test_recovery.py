"""Восстановление несохранённой сессии (этап 7).

Проверяется:
* снимок содержит слои, маски, metadata, порядок и базовый кадр;
* атомарная запись и чтение; повреждённый/чужой снимок не принимается;
* троттлинг автoсохранения не теряет первое изменение и срабатывает по
  интервалу;
* снимок удаляется после сохранения результата и после восстановления;
* сквозной сценарий: обработка → снимок → новый запуск → восстановление
  с сохранением геометрии, стёртой альфы, раздела и активного слоя;
* отказ пользователя очищает снимок, а не восстанавливает его молча.
"""
import io
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

class _ThumbnailStub(types.ModuleType):
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


# На не-Windows thumbnail_provider бросает RuntimeError при импорте.
sys.modules.setdefault("thumbnail_provider", _ThumbnailStub("thumbnail_provider"))

try:
    import numpy as np
    from PySide6.QtCore import QRectF, QSettings, QSize
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
else:
    DEPENDENCY_ERROR = None
    import recovery
    import main as studio
    from photo_document import PhotoDocument, PhotoLayer


def photo(width=240, height=300):
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(30, 90, 200))
    painter = QPainter(image)
    painter.setBrush(QColor(220, 170, 140))
    painter.drawEllipse(int(width * 0.3), int(height * 0.15),
                        int(width * 0.4), int(height * 0.6))
    painter.end()
    return image


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class RecoveryFormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        image = photo()
        self.document = PhotoDocument.from_working_copy(image, image.copy())
        self.document.add_layer(PhotoLayer(
            photo(), name="Одежда", layer_id="clothing", opacity=0.8,
            metadata={"role": "clothing", "recipe": {"geometry": {"dx": 7}}}))
        self.document.update_layer_metadata("working-image", {"note": 1})

    def tearDown(self):
        self.directory.cleanup()

    def test_snapshot_roundtrip_keeps_layers_and_metadata(self):
        payload = recovery.serialize_snapshot(
            self.document, source_path="/tmp/photo.png", active_layer="clothing",
            section="eraser")
        recovery.write_snapshot(self.root, payload)
        raw = recovery.read_snapshot(self.root)
        self.assertIsNotNone(raw)
        snapshot = recovery.decode_snapshot(raw)
        self.assertEqual(snapshot.canvas_width, 240)
        self.assertEqual(snapshot.canvas_height, 300)
        self.assertEqual([entry["layer_id"] for entry in snapshot.layers],
                         [layer.layer_id for layer in self.document.layers])
        clothing = next(entry for entry in snapshot.layers
                        if entry["layer_id"] == "clothing")
        self.assertAlmostEqual(clothing["opacity"], 0.8, places=3)
        self.assertEqual(clothing["metadata"]["role"], "clothing")
        self.assertEqual(snapshot.active_layer, "clothing")
        self.assertEqual(snapshot.section, "eraser")

    def test_snapshot_keeps_layer_mask(self):
        mask = QImage(240, 300, QImage.Format.Format_Grayscale8)
        mask.fill(0)
        painter = QPainter(mask)
        painter.setBrush(QColor(255, 255, 255))
        painter.drawRect(10, 10, 20, 20)
        painter.end()
        layer = PhotoLayer(photo(), name="Маска", layer_id="masked", mask=mask)
        self.document.add_layer(layer)
        payload = recovery.serialize_snapshot(self.document)
        snapshot = recovery.decode_snapshot(payload)
        restored = next(entry for entry in snapshot.layers
                        if entry["layer_id"] == "masked")
        self.assertIsNotNone(restored["mask"])
        self.assertEqual(restored["mask"].size(), QSize(240, 300))

    def test_composition_rect_is_preserved(self):
        self.document = PhotoDocument.from_working_copy(
            photo(), photo(), composition_rect=QRectF(10, 20, 100, 120))
        snapshot = recovery.decode_snapshot(
            recovery.serialize_snapshot(self.document))
        self.assertEqual(snapshot.composition_rect, (10.0, 20.0, 100.0, 120.0))

    def test_corrupted_snapshot_is_rejected(self):
        target = recovery.snapshot_path(self.root)
        target.write_text("{это не json", encoding="utf-8")
        self.assertIsNone(recovery.read_snapshot(self.root))

    def test_foreign_version_is_rejected(self):
        payload = recovery.serialize_snapshot(self.document)
        payload["version"] = 999
        recovery.write_snapshot(self.root, payload)
        self.assertIsNone(recovery.read_snapshot(self.root))

    def test_atomic_write_leaves_no_temporary_file(self):
        recovery.write_snapshot(
            self.root, recovery.serialize_snapshot(self.document))
        leftovers = [item.name for item in self.root.iterdir()
                     if item.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_remove_snapshot_is_idempotent(self):
        recovery.write_snapshot(
            self.root, recovery.serialize_snapshot(self.document))
        self.assertTrue(recovery.remove_snapshot(self.root))
        self.assertFalse(recovery.remove_snapshot(self.root))

    def test_snapshot_age_and_description(self):
        payload = recovery.serialize_snapshot(
            self.document, source_path="/tmp/folder/photo.png")
        raw = recovery.read_snapshot(self.root) if recovery.write_snapshot(
            self.root, payload) else None
        self.assertIn("photo.png", recovery.describe_snapshot(raw))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class AutosaveThrottleTests(unittest.TestCase):
    def test_first_change_always_saves(self):
        throttle = recovery.AutosaveThrottle(20.0)
        self.assertTrue(throttle.should_save(now=100.0))

    def test_interval_is_respected(self):
        throttle = recovery.AutosaveThrottle(20.0)
        self.assertTrue(throttle.should_save(now=100.0))
        self.assertFalse(throttle.should_save(now=105.0))
        self.assertFalse(throttle.should_save(now=119.9))
        self.assertTrue(throttle.should_save(now=120.0))

    def test_force_ignores_interval(self):
        throttle = recovery.AutosaveThrottle(600.0)
        self.assertTrue(throttle.should_save(now=10.0))
        self.assertFalse(throttle.should_save(now=11.0))
        self.assertTrue(throttle.should_save(now=11.0, force=True))

    def test_reset_allows_immediate_save(self):
        throttle = recovery.AutosaveThrottle(600.0)
        throttle.should_save(now=10.0)
        throttle.reset()
        self.assertTrue(throttle.should_save(now=11.0))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class RecoveryWindowTests(unittest.TestCase):
    """Сквозной сценарий в реальном окне."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        thumb = types.ModuleType("thumbnail_provider")
        thumb.get_thumbnail = lambda *args, **kwargs: None
        self._thumb_patch = patch.dict("sys.modules",
                                       {"thumbnail_provider": thumb})
        self._thumb_patch.start()
        self._settings_patch = patch.object(
            studio, "QSettings",
            return_value=QSettings(str(self.root / "settings.ini"),
                                   QSettings.Format.IniFormat))
        self._settings_patch.start()
        self._warnings = []
        self._warning_patch = patch.object(
            QMessageBox, "warning",
            staticmethod(lambda *args, **kwargs: self._warnings.append(args)))
        self._warning_patch.start()
        with redirect_stdout(io.StringIO()):
            self.window = studio.PhotoStudio()
        self.window.recovery_dir = self.root / "session"
        self.window.show()
        self.app.processEvents()
        self.path = self.root / "photo.png"
        photo().save(str(self.path), "PNG")
        with redirect_stdout(io.StringIO()):
            self.window.load_photo(str(self.path))
        self.app.processEvents()
        self.window.photo_view.crop_rect = QRectF(0, 0, 240, 300)
        self.window.lock_composition()
        self.app.processEvents()
        self.controller = self.window.processing_controller

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self._warning_patch.stop()
        self._settings_patch.stop()
        self._thumb_patch.stop()
        self.directory.cleanup()

    def _make_edits(self):
        self.controller.begin_gesture("Перемещение")
        self.controller.set_geometry(dx=7, dy=5,
                                     layer_id=self.controller.active_layer())
        self.controller.end_gesture()
        self.controller.set_active_section("eraser")
        self.controller.begin_gesture("Резинка")
        self.controller.erase_stroke(120, 150, 130, 150, 15, 0.5)
        self.controller.end_gesture()
        self.window._refresh_history_panel()
        self.assertTrue(self.window.wait_for_recovery_snapshot())

    def test_snapshot_written_after_history_change(self):
        self.assertFalse(recovery.snapshot_path(self.window.recovery_dir).is_file())
        self._make_edits()
        self.assertTrue(recovery.snapshot_path(self.window.recovery_dir).is_file())

    def test_export_clears_snapshot(self):
        self._make_edits()
        self.assertTrue(recovery.snapshot_path(self.window.recovery_dir).is_file())
        self.window._clear_recovery_snapshot()
        self.assertFalse(recovery.snapshot_path(self.window.recovery_dir).is_file())

    def test_restore_brings_back_processing(self):
        self._make_edits()
        layer = self.controller.active_layer()
        geometry = dict(self.controller.layer_geometry())
        alpha = self.controller.layer_alpha_at(layer, 125, 150)
        self.assertEqual(alpha, 0)
        raw = recovery.read_snapshot(self.window.recovery_dir)
        self.assertIsNotNone(raw)

        with redirect_stdout(io.StringIO()):
            second = studio.PhotoStudio()
        second.recovery_dir = self.window.recovery_dir
        second.show()
        self.app.processEvents()
        with patch.object(QMessageBox, "question",
                          staticmethod(lambda *args, **kwargs:
                                       QMessageBox.StandardButton.Yes)):
            with redirect_stdout(io.StringIO()):
                second._maybe_offer_recovery()
        self.app.processEvents()
        restored = second.processing_controller
        self.assertIsNotNone(second.photo_document)
        self.assertTrue(second.photo_view.composition_locked)
        self.assertEqual(second.photo_document.canvas_size, QSize(240, 300))
        self.assertEqual(restored.layer_geometry(), geometry)
        self.assertEqual(restored.layer_alpha_at(layer, 125, 150), 0)
        self.assertEqual(restored.active_section(), "eraser")
        self.assertEqual([layer.layer_id for layer in second.photo_document.layers],
                         ["background-fill", "working-image", "white-canvas",
                          "protected-stamp-corner"])
        self.assertFalse(recovery.snapshot_path(second.recovery_dir).is_file())
        # История после восстановления пуста: прошлые отмены недоступны.
        self.assertEqual(restored.history().labels(), [])
        second.close()
        self.app.processEvents()

    def test_declining_recovery_clears_snapshot(self):
        self._make_edits()
        with patch.object(QMessageBox, "question",
                          staticmethod(lambda *args, **kwargs:
                                       QMessageBox.StandardButton.No)):
            self.window._maybe_offer_recovery()
        self.assertIsNone(self.window.photo_document.metadata.get("recovered"))
        self.assertFalse(recovery.snapshot_path(self.window.recovery_dir).is_file())

    def test_closing_window_writes_fresh_snapshot(self):
        recovery.remove_snapshot(self.window.recovery_dir)
        self.window._recovery_throttle.reset()
        self.window.close()
        self.app.processEvents()
        self.assertTrue(recovery.snapshot_path(self.window.recovery_dir).is_file())

    def test_missing_source_does_not_restore(self):
        self._make_edits()
        raw = recovery.read_snapshot(self.window.recovery_dir)
        raw["source_path"] = str(self.root / "нет-такого.png")
        recovery.write_snapshot(self.window.recovery_dir, raw)
        before = self.window.photo_document
        self.window._restore_recovery_snapshot(raw)
        self.assertIs(self.window.photo_document, before)
        self.assertTrue(self._warnings)

    def test_restore_cropped_session_keeps_canvas_and_composition_geometry(self):
        """Кадрированный снимок (canvas_size != original_image.size()) восстанавливается без ValueError."""
        self.window.unlock_composition()
        self.app.processEvents()
        self.window.photo_view.crop_rect = QRectF(40, 50, 120, 160)
        self.window.lock_composition()
        self.app.processEvents()
        self.window._recovery_throttle.reset()

        self.controller.begin_gesture("Перемещение")
        self.controller.set_geometry(dx=6, dy=-4,
                                     layer_id=self.controller.active_layer())
        self.controller.end_gesture()
        self.controller.set_active_section("eraser")
        self.controller.begin_gesture("Резинка")
        self.controller.erase_stroke(60, 80, 70, 80, 10, 0.5)
        self.controller.end_gesture()
        self.window._refresh_history_panel()
        self.assertTrue(self.window.wait_for_recovery_snapshot())

        raw = recovery.read_snapshot(self.window.recovery_dir)
        self.assertIsNotNone(raw)
        self.assertEqual(raw["canvas_size"], [120, 160])

        with redirect_stdout(io.StringIO()):
            second = studio.PhotoStudio()
        second.recovery_dir = self.window.recovery_dir
        second.show()
        self.app.processEvents()
        with patch.object(QMessageBox, "question",
                          staticmethod(lambda *args, **kwargs:
                                       QMessageBox.StandardButton.Yes)):
            with redirect_stdout(io.StringIO()):
                second._maybe_offer_recovery()
        self.app.processEvents()

        self.assertIsNotNone(second.photo_document)
        self.assertTrue(second.photo_view.composition_locked)
        self.assertEqual(second.photo_document.canvas_size, QSize(120, 160))
        self.assertEqual(second.photo_document.original_image.size(), QSize(240, 300))
        self.assertEqual(second.photo_document.composition_rect,
                         QRectF(40, 50, 120, 160))
        self.assertEqual(second.photo_view.crop_rect, QRectF(40, 50, 120, 160))
        self.assertEqual(second.working_pixmap.size(), QSize(120, 160))
        self.assertEqual(second.current_pixmap.size(), QSize(120, 160))
        self.assertEqual(second.photo_view.pixmap.size(), QSize(120, 160))
        self.assertEqual(second.original_pixmap.size(), QSize(240, 300))
        self.assertEqual(second.processing_controller.layer_geometry()["dx"], 6.0)
        self.assertEqual(second.processing_controller.layer_alpha_at(
            "working-image", 65, 80), 0)
        second.close()
        self.app.processEvents()

    def test_restore_padded_crop_extending_outside_original(self):
        """Рамка, выходящая за границы оригинала (белые поля), тоже восстанавливается."""
        self.window.unlock_composition()
        self.app.processEvents()
        self.window.photo_view.crop_rect = QRectF(-20, -10, 180, 220)
        self.window.lock_composition()
        self.app.processEvents()
        self.window._recovery_throttle.reset()
        self.controller.begin_gesture("Перемещение")
        self.controller.set_geometry(dx=3, dy=2,
                                     layer_id=self.controller.active_layer())
        self.controller.end_gesture()
        self.window._refresh_history_panel()
        self.assertTrue(self.window.wait_for_recovery_snapshot())

        raw = recovery.read_snapshot(self.window.recovery_dir)
        self.assertEqual(raw["canvas_size"], [180, 220])
        with redirect_stdout(io.StringIO()):
            second = studio.PhotoStudio()
        second.recovery_dir = self.window.recovery_dir
        second.show()
        self.app.processEvents()
        with patch.object(QMessageBox, "question",
                          staticmethod(lambda *args, **kwargs:
                                       QMessageBox.StandardButton.Yes)):
            with redirect_stdout(io.StringIO()):
                second._maybe_offer_recovery()
        self.app.processEvents()
        self.assertEqual(second.photo_document.canvas_size, QSize(180, 220))
        self.assertEqual(second.photo_document.original_image.size(), QSize(240, 300))
        self.assertEqual(second.photo_document.composition_rect,
                         QRectF(-20, -10, 180, 220))
        second.close()
        self.app.processEvents()

    def test_missing_composition_rect_falls_back_to_canvas_size(self):
        self.window.unlock_composition()
        self.app.processEvents()
        self.window.photo_view.crop_rect = QRectF(40, 50, 120, 160)
        self.window.lock_composition()
        self.app.processEvents()
        self.window._recovery_throttle.reset()
        self.controller.begin_gesture("Перемещение")
        self.controller.set_geometry(dx=2, dy=0,
                                     layer_id=self.controller.active_layer())
        self.controller.end_gesture()
        self.window._refresh_history_panel()
        self.assertTrue(self.window.wait_for_recovery_snapshot())

        raw = recovery.read_snapshot(self.window.recovery_dir)
        raw.pop("composition_rect", None)
        self.assertTrue(self.window._load_document_from_payload(raw))
        self.assertEqual(self.window.photo_document.canvas_size, QSize(120, 160))
        self.assertEqual(self.window.photo_document.composition_rect,
                         QRectF(0, 0, 120, 160))

    def test_mismatched_canvas_size_rejects_cleanly_without_losing_document(self):
        self._make_edits()
        before = self.window.photo_document
        raw = recovery.read_snapshot(self.window.recovery_dir)
        raw["canvas_size"] = [10, 10]
        self.assertFalse(self.window._load_document_from_payload(raw))
        self.assertIs(self.window.photo_document, before)
        self.assertTrue(self._warnings)


class RecoveryFormatHeadlessTests(unittest.TestCase):
    """Проверки модуля recovery без Qt/NumPy (атомарность, версии, троттлинг)."""

    def test_headless_write_read_and_throttle(self):
        import recovery as rec
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = {
                "version": rec.FORMAT_VERSION,
                "saved_at": 123.0,
                "source_path": "/tmp/demo_photo.jpg",
                "canvas_size": [120, 160],
                "layers": [{"layer_id": "working-image"}],
            }
            target = rec.write_snapshot(root, payload)
            self.assertTrue(target.is_file())
            self.assertFalse(target.with_suffix(".tmp").exists())
            loaded = rec.read_snapshot(root)
            self.assertEqual(loaded["canvas_size"], [120, 160])
            self.assertIn("demo_photo.jpg", rec.describe_snapshot(loaded))
            loaded["version"] = 999
            rec.write_snapshot(root, loaded)
            self.assertIsNone(rec.read_snapshot(root))
            throttle = rec.AutosaveThrottle(15.0)
            self.assertTrue(throttle.should_save(now=10.0))
            self.assertFalse(throttle.should_save(now=20.0))
            self.assertTrue(throttle.should_save(now=25.0))


if __name__ == "__main__":
    unittest.main()
