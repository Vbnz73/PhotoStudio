"""Самодостаточный проект `.psphoto` (этап 10, аудит §16.3).

Проверяется:
* структура архива: manifest.json, document.json и ресурсы отдельными
  файлами (а не hex-строками внутри JSON);
* самодостаточность: проект открывается, даже если исходное фото удалено;
* целостность: контрольные суммы ловят повреждение любого ресурса;
* совместимость версий: чужой формат/версия отвергаются;
* содержимое: слои, маски, рецепты обработки, рамка, формат экспорта;
* атомарная запись: нет .tmp после сохранения;
* сквозной сценарий в окне: сохранить и открыть через меню с просьбой
  подтверждения, если открыта другая обработка.
"""
import io
import os
import sys
import tempfile
import types
import unittest
import zipfile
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
    import psphoto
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


def make_document():
    image = photo()
    document = PhotoDocument.from_working_copy(
        image, image.copy(), composition_rect=QRectF(0, 0, 240, 300))
    mask = QImage(240, 300, QImage.Format.Format_Grayscale8)
    mask.fill(255)
    document.add_layer(PhotoLayer(
        photo(), name="Одежда", layer_id="clothing", mask=mask, opacity=0.7,
        metadata={"role": "clothing",
                  "recipe": {"geometry": {"dx": 8.0, "dy": 3.0,
                                          "scale": 1.0, "rotation": 0.0}}}))
    return document


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PsphotoFormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.document = make_document()
        self.path = self.root / "проект.psphoto"

    def tearDown(self):
        self.directory.cleanup()

    def test_archive_structure(self):
        psphoto.save_psphoto(self.path, self.document)
        with zipfile.ZipFile(self.path) as archive:
            names = archive.namelist()
        self.assertIn(psphoto.MANIFEST, names)
        self.assertIn(psphoto.DOCUMENT, names)
        self.assertIn("resources/original.png", names)
        self.assertTrue(any(name.endswith("-image.png") for name in names))
        self.assertTrue(any(name.endswith("-mask.png") for name in names))

    def test_resources_are_binary_not_hex(self):
        psphoto.save_psphoto(self.path, self.document)
        with zipfile.ZipFile(self.path) as archive:
            payload = archive.read("resources/original.png")
            document = archive.read(psphoto.DOCUMENT).decode("utf-8")
        self.assertTrue(payload.startswith(b"\x89PNG"))
        # В document.json нет гигантских hex-строк с изображениями.
        self.assertNotIn("image_png", document)

    def test_roundtrip_preserves_layers_recipes_and_rect(self):
        psphoto.save_psphoto(self.path, self.document,
                             active_layer="clothing", section="eraser")
        payload = psphoto.read_psphoto(self.path)
        restored = psphoto.build_document(payload)
        self.assertEqual(restored.canvas_size, QSize(240, 300))
        self.assertEqual([layer.layer_id for layer in restored.layers],
                         ["working-image", "clothing"])
        clothing = restored.get_layer("clothing")
        self.assertAlmostEqual(clothing.opacity, 0.7, places=3)
        self.assertEqual(clothing.metadata["recipe"]["geometry"]["dx"], 8.0)
        self.assertEqual(restored.composition_rect, QRectF(0, 0, 240, 300))
        self.assertEqual(payload["manifest"]["active_layer"], "clothing")
        self.assertEqual(payload["manifest"]["section"], "eraser")

    def test_self_contained_without_source_photo(self):
        """Архив не зависит от исходного файла: он внутри проекта."""
        source = self.root / "photo.png"
        photo().save(str(source), "PNG")
        psphoto.save_psphoto(self.path, self.document, source_path=str(source))
        source.unlink()
        payload = psphoto.read_psphoto(self.path)
        restored = psphoto.build_document(payload)
        self.assertFalse(restored.original_image.isNull())
        self.assertEqual(restored.original_image.size(), QSize(240, 300))

    def test_corrupted_resource_is_rejected(self):
        psphoto.save_psphoto(self.path, self.document)
        broken = self.root / "broken.psphoto"
        with zipfile.ZipFile(self.path) as source, \
                zipfile.ZipFile(broken, "w") as target:
            for item in source.infolist():
                data = source.read(item.filename)
                if item.filename.endswith("-mask.png"):
                    data = data[:-1] + bytes([data[-1] ^ 0xFF])
                target.writestr(item, data)
        with self.assertRaises(ValueError) as context:
            psphoto.read_psphoto(broken)
        self.assertIn("checksum", str(context.exception))

    def test_foreign_format_is_rejected(self):
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr(psphoto.MANIFEST,
                             '{"format": "Other", "format_version": 1}')
            archive.writestr(psphoto.DOCUMENT, "{}")
        with self.assertRaises(ValueError):
            psphoto.read_psphoto(self.path)

    def test_future_version_is_rejected(self):
        psphoto.save_psphoto(self.path, self.document)
        with zipfile.ZipFile(self.path) as source:
            manifest = source.read(psphoto.MANIFEST).decode("utf-8")
        manifest = manifest.replace('"format_version":1',
                                    '"format_version":99')
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr(psphoto.MANIFEST, manifest)
            archive.writestr(psphoto.DOCUMENT, "{}")
        with self.assertRaises(ValueError) as context:
            psphoto.read_psphoto(self.path)
        self.assertIn("99", str(context.exception))

    def test_non_zip_file_is_rejected(self):
        self.path.write_bytes(b"not a zip at all")
        with self.assertRaises(zipfile.BadZipFile):
            psphoto.read_psphoto(self.path)

    def test_atomic_save_leaves_no_temporary_file(self):
        psphoto.save_psphoto(self.path, self.document)
        leftovers = [entry.name for entry in self.root.iterdir()
                     if entry.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PsphotoWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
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

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        for item in reversed(self._patches):
            item.stop()
        self.directory.cleanup()

    def _edit(self):
        self.controller.begin_gesture("Перемещение")
        self.controller.set_geometry(dx=8, dy=3,
                                     layer_id=self.controller.active_layer())
        self.controller.end_gesture()
        self.controller.set_active_section("eraser")
        self.controller.begin_gesture("Резинка")
        self.controller.erase_stroke(120, 150, 130, 150, 15, 0.5)
        self.controller.end_gesture()

    def test_save_and_open_psphoto_in_window(self):
        self._edit()
        layer = self.controller.active_layer()
        geometry = dict(self.controller.layer_geometry())
        project = self.root / "work.psphoto"
        with patch.object(studio.QFileDialog, "getSaveFileName",
                          return_value=(str(project), "")):
            with redirect_stdout(io.StringIO()):
                self.window.save_project()
        self.assertTrue(project.is_file())
        second = studio.PhotoStudio()
        second.recovery_dir = self.root / "session2"
        second.show()
        self.app.processEvents()
        with patch.object(studio.QFileDialog, "getOpenFileName",
                          return_value=(str(project), "")):
            with redirect_stdout(io.StringIO()):
                second.open_project()
        self.app.processEvents()
        restored = second.processing_controller
        self.assertIsNotNone(second.photo_document)
        self.assertEqual(restored.layer_geometry(), geometry)
        self.assertEqual(restored.layer_alpha_at(layer, 125, 150), 0)
        self.assertEqual(restored.active_section(), "eraser")
        second.close()
        self.app.processEvents()

    def test_default_extension_is_psphoto(self):
        target = self.root / "без_расширения"
        with patch.object(studio.QFileDialog, "getSaveFileName",
                          return_value=(str(target), "")):
            with redirect_stdout(io.StringIO()):
                self.window.save_project()
        self.assertTrue(Path(str(target) + ".psphoto").is_file())

    def test_psphoto_opens_without_source_file(self):
        self._edit()
        geometry = dict(self.controller.layer_geometry())
        project = self.root / "portable.psphoto"
        with patch.object(studio.QFileDialog, "getSaveFileName",
                          return_value=(str(project), "")):
            with redirect_stdout(io.StringIO()):
                self.window.save_project()
        self.source.unlink()
        second = studio.PhotoStudio()
        second.recovery_dir = self.root / "session3"
        second.show()
        self.app.processEvents()
        with patch.object(studio.QFileDialog, "getOpenFileName",
                          return_value=(str(project), "")):
            with redirect_stdout(io.StringIO()):
                second.open_project()
        self.app.processEvents()
        self.assertIsNotNone(second.photo_document)
        self.assertEqual(second.processing_controller.layer_geometry(), geometry)
        second.close()
        self.app.processEvents()

    def test_broken_psphoto_keeps_current_document(self):
        self._edit()
        broken = self.root / "broken.psphoto"
        broken.write_bytes(b"not a project")
        before = self.window.photo_document
        with patch.object(studio.QFileDialog, "getOpenFileName",
                          return_value=(str(broken), "")):
            with redirect_stdout(io.StringIO()):
                self.window.open_project()
        self.assertIs(self.window.photo_document, before)

    def test_save_and_open_cropped_psphoto_preserves_canvas_and_unlock(self):
        """Кадрированный .psphoto открывает рабочее полотно в размере кропа, а не исходника."""
        self.window.unlock_composition()
        self.app.processEvents()
        self.window.photo_view.crop_rect = QRectF(30, 40, 140, 180)
        self.window.lock_composition()
        self.app.processEvents()

        self.controller.begin_gesture("Перемещение")
        self.controller.set_geometry(dx=5, dy=-3,
                                     layer_id=self.controller.active_layer())
        self.controller.end_gesture()
        self.controller.set_active_section("eraser")
        self.controller.begin_gesture("Резинка")
        self.controller.erase_stroke(70, 90, 80, 90, 10, 0.5)
        self.controller.end_gesture()

        geometry = dict(self.controller.layer_geometry())
        project = self.root / "cropped.psphoto"
        with patch.object(studio.QFileDialog, "getSaveFileName",
                          return_value=(str(project), "")):
            with redirect_stdout(io.StringIO()):
                self.window.save_project()
        self.source.unlink()

        second = studio.PhotoStudio()
        second.recovery_dir = self.root / "session_cropped_psphoto"
        second.show()
        self.app.processEvents()
        with patch.object(studio.QFileDialog, "getOpenFileName",
                          return_value=(str(project), "")):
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

        with patch.object(second, "_confirm_discard_processing", return_value=True):
            second.unlock_composition()
        self.app.processEvents()
        self.assertFalse(second.photo_view.composition_locked)
        self.assertEqual(second.photo_view.pixmap.size(), QSize(240, 300))
        self.assertEqual(second.photo_view.crop_rect, QRectF(30, 40, 140, 180))
        second.close()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
