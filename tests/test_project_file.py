"""Проект PhotoStudio: сохранение и переоткрытие обработки (этап 8).

Проверяется:
* проект — это тот же формат, что и снимок восстановления (один код
  сериализации), поэтому сохранение и открытие не расходятся;
* в проекте остаются слои, маски, рецепты обработки, порядок, видимость,
  прозрачность, рамка композиции, формат экспорта, активный слой и раздел;
* после открытия проекта обработка продолжается: рецепты применяются,
  история начинается заново;
* повреждённый/чужой файл не открывается и не портит текущие данные;
* сохранение проекта очищает снимок аварийного восстановления.
"""
import io
import json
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


sys.modules.setdefault("thumbnail_provider", _ThumbnailStub("thumbnail_provider"))

try:
    import numpy as np
    from PySide6.QtCore import QRectF, QSettings, QSize
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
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
    painter.drawEllipse(70, 40, 100, 180)
    painter.end()
    return image


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class ProjectFormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        image = photo()
        self.document = PhotoDocument.from_working_copy(
            image, image.copy(), composition_rect=QRectF(0, 0, 240, 300))
        self.document.add_layer(PhotoLayer(
            photo(), name="Одежда", layer_id="clothing", opacity=0.75,
            metadata={"role": "clothing",
                      "recipe": {"geometry": {"dx": 9.0, "dy": 4.0,
                                              "scale": 1.0, "rotation": 0.0}}}))
        self.path = self.root / "проект.pstudio"

    def tearDown(self):
        self.directory.cleanup()

    def test_project_is_same_format_as_recovery_snapshot(self):
        recovery.save_project(self.path, self.document,
                              active_layer="clothing", section="retouch")
        payload = recovery.open_project(self.path)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["version"], recovery.FORMAT_VERSION)
        # Формат читается и как снимок восстановления.
        snapshot = recovery.decode_snapshot(payload)
        self.assertEqual(snapshot.active_layer, "clothing")
        self.assertEqual(snapshot.section, "retouch")

    def test_project_keeps_recipes_and_layer_state(self):
        recovery.save_project(self.path, self.document)
        snapshot = recovery.decode_snapshot(recovery.open_project(self.path))
        clothing = next(entry for entry in snapshot.layers
                        if entry["layer_id"] == "clothing")
        self.assertEqual(clothing["metadata"]["recipe"]["geometry"]["dx"], 9.0)
        self.assertAlmostEqual(clothing["opacity"], 0.75, places=3)
        self.assertEqual(snapshot.composition_rect, (0.0, 0.0, 240.0, 300.0))
        self.assertEqual(snapshot.layers[1]["image"].size(), QSize(240, 300))

    def test_project_keeps_export_format_metadata(self):
        # metadata документа возвращается копией — задаём её конструктором.
        image = photo()
        self.document = PhotoDocument(
            original_image=image, canvas_size=image.size(),
            layers=[PhotoLayer(image, layer_id="working-image")],
            metadata={"export_format": {"width_mm": 35}})
        recovery.save_project(self.path, self.document)
        snapshot = recovery.decode_snapshot(recovery.open_project(self.path))
        self.assertEqual(snapshot.metadata["export_format"], {"width_mm": 35})

    def test_invalid_project_is_rejected(self):
        self.path.write_text("совсем не проект", encoding="utf-8")
        self.assertIsNone(recovery.open_project(self.path))

    def test_foreign_version_is_rejected(self):
        recovery.save_project(self.path, self.document)
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        payload["version"] = 999
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        self.assertIsNone(recovery.open_project(self.path))

    def test_missing_file_returns_none(self):
        self.assertIsNone(recovery.open_project(self.root / "нет.pstudio"))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class ProjectWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self._thumb_patch = patch.dict(
            "sys.modules", {"thumbnail_provider": _ThumbnailStub("thumbnail_provider")})
        self._thumb_patch.start()
        self._settings_patch = patch.object(
            studio, "QSettings",
            return_value=QSettings(str(self.root / "settings.ini"),
                                   QSettings.Format.IniFormat))
        self._settings_patch.start()
        with redirect_stdout(io.StringIO()):
            self.window = studio.PhotoStudio()
        self.window.recovery_dir = self.root / "session"
        self.window.show()
        self.app.processEvents()
        self.source = self.root / "photo.png"
        photo().save(str(self.source), "PNG")
        QMessageBox.warning = staticmethod(lambda *args, **kwargs: None)
        with redirect_stdout(io.StringIO()):
            self.window.load_photo(str(self.source))
        self.app.processEvents()
        self.window.photo_view.crop_rect = QRectF(0, 0, 240, 300)
        with redirect_stdout(io.StringIO()):
            self.window.lock_composition()
        self.app.processEvents()
        self.controller = self.window.processing_controller
        self.project = self.root / "работа.pstudio"

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self._settings_patch.stop()
        self._thumb_patch.stop()
        self.directory.cleanup()

    def _edit(self):
        self.controller.begin_gesture("Перемещение")
        self.controller.set_geometry(dx=9, dy=4,
                                     layer_id=self.controller.active_layer())
        self.controller.end_gesture()
        self.controller.set_active_section("eraser")
        self.controller.begin_gesture("Резинка")
        self.controller.erase_stroke(120, 150, 130, 150, 15, 0.5)
        self.controller.end_gesture()
        self.window._refresh_history_panel()
        self.assertTrue(self.window.wait_for_recovery_snapshot())

    def test_save_and_reopen_keeps_processing(self):
        self._edit()
        layer = self.controller.active_layer()
        geometry = dict(self.controller.layer_geometry())
        with patch.object(studio.QFileDialog, "getSaveFileName",
                          return_value=(str(self.project), "")):
            with redirect_stdout(io.StringIO()):
                self.window.save_project()
        self.assertTrue(self.project.is_file())
        with redirect_stdout(io.StringIO()):
            second = studio.PhotoStudio()
        second.recovery_dir = self.root / "session2"
        second.show()
        self.app.processEvents()
        with patch.object(studio.QFileDialog, "getOpenFileName",
                          return_value=(str(self.project), "")):
            with redirect_stdout(io.StringIO()):
                second.open_project()
        self.app.processEvents()
        controller = second.processing_controller
        self.assertIsNotNone(second.photo_document)
        self.assertTrue(second.photo_view.composition_locked)
        self.assertEqual(second.photo_document.canvas_size, QSize(240, 300))
        self.assertEqual(controller.layer_geometry(), geometry)
        self.assertEqual(controller.layer_alpha_at(layer, 125, 150), 0)
        self.assertEqual(controller.active_section(), "eraser")
        self.assertEqual(controller.history().labels(), [])
        second.close()
        self.app.processEvents()

    def test_project_extension_is_added(self):
        # Без расширения проект сохраняется в новом самодостаточном формате.
        target = self.root / "без расширения"
        with patch.object(studio.QFileDialog, "getSaveFileName",
                          return_value=(str(target), "")):
            with redirect_stdout(io.StringIO()):
                self.window.save_project()
        self.assertTrue(Path(str(target) + ".psphoto").is_file())

    def test_saving_project_clears_recovery_snapshot(self):
        self._edit()
        self.assertTrue(recovery.snapshot_path(self.window.recovery_dir).is_file())
        with patch.object(studio.QFileDialog, "getSaveFileName",
                          return_value=(str(self.project), "")):
            with redirect_stdout(io.StringIO()):
                self.window.save_project()
        self.assertFalse(recovery.snapshot_path(self.window.recovery_dir).is_file())

    def test_invalid_project_keeps_current_document(self):
        self._edit()
        broken = self.root / "broken.pstudio"
        broken.write_text("{nope", encoding="utf-8")
        before = self.window.photo_document
        with patch.object(studio.QFileDialog, "getOpenFileName",
                          return_value=(str(broken), "")):
            with redirect_stdout(io.StringIO()):
                self.window.open_project()
        self.assertIs(self.window.photo_document, before)

    def test_cancelled_save_does_nothing(self):
        with patch.object(studio.QFileDialog, "getSaveFileName",
                          return_value=("", "")):
            with redirect_stdout(io.StringIO()):
                self.window.save_project()
        self.assertEqual(list(self.root.glob("*.pstudio")), [])

    def test_menu_entries_and_shortcuts(self):
        file_menu = self.window.file_menu  # стабильная ссылка на окне
        texts = [action.text() for action in file_menu.actions()]
        self.assertIn("Открыть проект…", texts)
        self.assertIn("Сохранить проект…", texts)
        self.assertEqual(self.window.save_project_action.shortcut().toString(),
                         "Ctrl+S")

    def test_save_and_reopen_cropped_pstudio_project(self):
        """Кадрированный проект .pstudio открывается без ValueError с исходной геометрией."""
        self.window.unlock_composition()
        self.app.processEvents()
        self.window.photo_view.crop_rect = QRectF(30, 40, 140, 180)
        self.window.lock_composition()
        self.app.processEvents()

        self.controller.begin_gesture("Перемещение")
        self.controller.set_geometry(dx=9, dy=4,
                                     layer_id=self.controller.active_layer())
        self.controller.end_gesture()
        self.controller.set_active_section("eraser")
        self.controller.begin_gesture("Резинка")
        self.controller.erase_stroke(70, 90, 80, 90, 12, 0.5)
        self.controller.end_gesture()

        geometry = dict(self.controller.layer_geometry())
        with patch.object(studio.QFileDialog, "getSaveFileName",
                          return_value=(str(self.project), "")):
            with redirect_stdout(io.StringIO()):
                self.window.save_project()

        with redirect_stdout(io.StringIO()):
            second = studio.PhotoStudio()
        second.recovery_dir = self.root / "session_cropped"
        second.show()
        self.app.processEvents()
        with patch.object(studio.QFileDialog, "getOpenFileName",
                          return_value=(str(self.project), "")):
            with redirect_stdout(io.StringIO()):
                second.open_project()
        self.app.processEvents()

        restored = second.processing_controller
        self.assertIsNotNone(second.photo_document)
        self.assertEqual(second.photo_document.canvas_size, QSize(140, 180))
        self.assertEqual(second.photo_document.original_image.size(), QSize(240, 300))
        self.assertEqual(second.photo_document.composition_rect,
                         QRectF(30, 40, 140, 180))
        self.assertEqual(second.photo_view.crop_rect, QRectF(30, 40, 140, 180))
        self.assertEqual(second.working_pixmap.size(), QSize(140, 180))
        self.assertEqual(second.current_pixmap.size(), QSize(140, 180))
        self.assertEqual(second.photo_view.pixmap.size(), QSize(140, 180))
        self.assertEqual(second.original_pixmap.size(), QSize(240, 300))
        self.assertEqual(restored.layer_geometry(), geometry)
        self.assertEqual(restored.layer_alpha_at("working-image", 75, 90), 0)
        self.assertEqual(restored.active_section(), "eraser")
        second.close()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
