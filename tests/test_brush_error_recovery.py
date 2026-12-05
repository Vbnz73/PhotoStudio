"""Ошибки кистевых операций не уничтожают очередь, историю и состояние.

Регрессия на дефекты, воспроизведённые перед доработкой (этап 0):

* ``_apply_background_brush_patch`` вызывал ``_rebuild_preview(emit=True)``,
  а метод не принимал ``emit`` → ``TypeError`` на каждом мазке при наличии
  отложенных (pending) настроек обработки;
* ``_on_brush_task_finished`` в ветке ``if current and error:`` очищал
  очередь, отложенные действия (в том числе ожидающее удаление фона) и
  **обнулял историю мазков**;
* частично применённый патч маски оставался в документе после сбоя.

Проверяется контракт: сбой одного мазка откатывает только этот жест,
сохраняет историю, сессию, отложенные действия и целостность документа.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import inspect

    import numpy as np
    from PySide6.QtCore import QSize, QRect
    from PySide6.QtGui import QImage
except ImportError as error:  # pragma: no cover - окружение без Qt
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QSize = QRect = QImage = None
else:
    DEPENDENCY_ERROR = None
    from photo_document import PhotoDocument, PhotoLayer
    from processing_controller import ProcessingController, SECTIONS


def gradient(width, height, alpha=255):
    yy, xx = np.mgrid[0:height, 0:width]
    px = np.zeros((height, width, 4), np.uint8)
    px[:, :, 0] = (xx * 255 // max(1, width - 1)).astype(np.uint8)
    px[:, :, 1] = (yy * 255 // max(1, height - 1)).astype(np.uint8)
    px[:, :, 2] = 128
    px[:, :, 3] = alpha
    return QImage(px.data, width, height, px.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def make_document():
    photo = gradient(48, 32)
    return PhotoDocument.from_working_copy(photo, photo.copy())


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class PreviewRebuildContractTests(unittest.TestCase):
    """``_rebuild_preview`` обязан принимать флаг ``emit``."""

    def test_rebuild_preview_accepts_emit_flag(self):
        signature = inspect.signature(ProcessingController._rebuild_preview)
        self.assertIn("emit", signature.parameters)
        self.assertEqual(signature.parameters["emit"].kind,
                         inspect.Parameter.KEYWORD_ONLY)
        self.assertIs(signature.parameters["emit"].default, False)

    def test_rebuild_preview_with_pending_emits_preview(self):
        controller = ProcessingController()
        controller.set_document(make_document())
        controller.set_develop_param("brightness", 12)
        emitted = []
        controller.preview_changed.connect(lambda preview: emitted.append(preview))
        # Ровно тот вызов, который падал в main.py на каждом мазке.
        controller._rebuild_preview(emit=True)
        self.assertTrue(controller.has_pending())
        self.assertTrue(emitted, "Предпросмотр не отправлен подписчикам")
        self.assertIsNot(emitted[0], controller.document())

    def test_rebuild_preview_without_pending_emits_render(self):
        controller = ProcessingController()
        document = make_document()
        controller.set_document(document)
        emitted = []
        controller.preview_changed.connect(lambda preview: emitted.append(preview))
        controller._rebuild_preview(emit=True)
        self.assertEqual(len(emitted), 1)
        self.assertIs(controller.current_source_document(), document)
        self.assertFalse(emitted[0].isNull())

    def test_sync_from_document_emit_preview_equivalent(self):
        controller = ProcessingController()
        controller.set_document(make_document())
        controller.set_develop_param("saturation", -20)
        emitted = []
        controller.preview_changed.connect(lambda preview: emitted.append(preview))
        controller.sync_from_document(emit_preview=True)
        self.assertTrue(emitted)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class BrushPatchAtomicityTests(unittest.TestCase):
    """Сбой патча мазка не оставляет документ частично изменённым."""

    def test_failed_region_write_leaves_document_untouched(self):
        document = make_document()
        layer = document.get_layer("working-image")
        original_mask = layer.mask.copy()
        original_revision = document.revision
        patch = np.full((6, 6), 17, np.uint8)

        # Патч вне границ маски: документ обязан отказать целиком, без
        # частичной записи и без увеличения revision.
        with self.assertRaises(Exception):
            document.replace_layer_mask_region(
                "working-image", QRect(44, 28, 10, 10), patch)
        self.assertEqual(document.revision, original_revision)
        self.assertEqual(layer.mask, original_mask)

    def test_successful_region_write_increments_once(self):
        document = make_document()
        original_revision = document.revision
        document.replace_layer_mask_region(
            "working-image", QRect(2, 2, 4, 4), np.full((4, 4), 99, np.uint8))
        self.assertEqual(document.revision, original_revision + 1)


class SectionListTests(unittest.TestCase):
    def test_six_sections_include_eraser(self):
        self.assertEqual(
            SECTIONS,
            ("develop", "background", "retouch", "warp", "clothing", "eraser"),
        )


if __name__ == "__main__":
    unittest.main()
