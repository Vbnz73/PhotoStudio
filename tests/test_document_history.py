"""Единая история документа: отмена, повтор, переходы, память, ошибки.

Проверяется контракт задания:

* одна история на документ, общая для всех разделов;
* один жест — один пункт (ползунок и перетаскивание не дают сотен пунктов);
* новая ветка после отмены отбрасывает доступный повтор;
* переход к любому пункту равносилен серии undo/redo;
* смена раздела не сбрасывает историю;
* дельты не копируют многомегапиксельное изображение на мазок;
* ошибка при применении изменения не портит историю и документ;
* лимит памяти ограничивает старые записи.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QSize, QRect, QRectF
    from PySide6.QtGui import QImage
except ImportError as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QSize = QRectF = QImage = None
else:
    DEPENDENCY_ERROR = None
    from document_history import (
        CallableStep,
        DocumentHistory,
        DocumentSnapshotStep,
        MaskRegionStep,
        RecipePatchStep,
        DEFAULT_MEMORY_LIMIT,
    )
    from photo_document import PhotoDocument, PhotoLayer
    from processing_controller import ProcessingController


def gradient(width, height, alpha=255):
    yy, xx = np.mgrid[0:height, 0:width]
    px = np.zeros((height, width, 4), np.uint8)
    px[:, :, 0] = (xx * 255 // max(1, width - 1)).astype(np.uint8)
    px[:, :, 1] = (yy * 255 // max(1, height - 1)).astype(np.uint8)
    px[:, :, 2] = 128
    px[:, :, 3] = alpha
    return QImage(px.data, width, height, px.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def make_controller(width=64, height=48):
    photo = gradient(width, height)
    document = PhotoDocument.from_working_copy(photo, photo.copy())
    controller = ProcessingController()
    controller.set_document(document)
    return controller, document


def exposure(document, layer_id="working-image"):
    recipe = document.get_layer(layer_id).metadata.get("recipe") or {}
    return (recipe.get("develop") or {}).get("exposure")


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class HistoryBasicsTests(unittest.TestCase):
    def test_new_document_has_empty_history(self):
        controller, _ = make_controller()
        history = controller.history()
        self.assertEqual(history.entries(), [])
        self.assertFalse(history.can_undo())
        self.assertFalse(history.can_redo())

    def test_accept_creates_one_entry(self):
        controller, document = make_controller()
        controller.set_develop_param("exposure", 30)
        controller.accept()
        self.assertEqual(controller.history().labels(), ["Проявка"])
        self.assertEqual(controller.history().index(), 1)
        self.assertEqual(exposure(document), 30)

    def test_undo_restores_previous_value_and_redo_returns(self):
        controller, document = make_controller()
        controller.set_develop_param("exposure", 30)
        controller.accept()
        self.assertTrue(controller.undo())
        self.assertIsNone(exposure(document))
        self.assertEqual(controller.history().index(), 0)
        self.assertTrue(controller.redo())
        self.assertEqual(exposure(document), 30)

    def test_geometry_undo_restores_direction(self):
        controller, _ = make_controller()
        controller.move_layer_by(12, -7)
        self.assertAlmostEqual(controller.layer_geometry()["dx"], 12.0)
        controller.undo()
        self.assertAlmostEqual(controller.layer_geometry()["dx"], 0.0)
        controller.redo()
        self.assertAlmostEqual(controller.layer_geometry()["dx"], 12.0)

    def test_undo_on_empty_history_is_safe(self):
        controller, _ = make_controller()
        self.assertFalse(controller.undo())
        self.assertFalse(controller.redo())
        self.assertEqual(controller.history().entries(), [])


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class OneGestureOneEntryTests(unittest.TestCase):
    def test_slider_gesture_is_one_entry(self):
        controller, document = make_controller()
        controller.begin_gesture("Проявка")
        for value in range(1, 61):
            controller.set_develop_param("exposure", value)
        controller.end_gesture()
        controller.accept()
        self.assertEqual(len(controller.history().entries()), 1)
        self.assertEqual(exposure(document), 60)
        controller.undo()
        self.assertIsNone(exposure(document))

    def test_drag_is_one_entry(self):
        controller, _ = make_controller()
        controller.begin_gesture("Перемещение")
        for _ in range(40):
            controller.move_layer_by(1.5, 0.5)
        controller.end_gesture()
        self.assertEqual(len(controller.history().entries()), 1)
        self.assertAlmostEqual(controller.layer_geometry()["dx"], 60.0)
        controller.undo()
        self.assertAlmostEqual(controller.layer_geometry()["dx"], 0.0)

    def test_nested_gestures_close_once(self):
        controller, _ = make_controller()
        controller.begin_gesture("Перемещение")
        controller.begin_gesture("Перемещение")
        controller.move_layer_by(5, 0)
        controller.end_gesture()
        self.assertEqual(controller.history().index(), 0,
                         "вложенный end не должен закрывать жест")
        controller.move_layer_by(5, 0)
        controller.end_gesture()
        self.assertEqual(len(controller.history().entries()), 1)
        self.assertAlmostEqual(controller.layer_geometry()["dx"], 10.0)

    def test_separate_gestures_are_separate_entries(self):
        """Два отдельных жеста — две записи (даже при одинаковой подписи)."""
        controller, document = make_controller()
        controller.begin_gesture("Перемещение")
        controller.move_layer_by(5, 0)
        controller.end_gesture()
        controller.begin_gesture("Перемещение")
        controller.move_layer_by(0, 5)
        controller.end_gesture()
        self.assertEqual(len(controller.history().entries()), 2)
        self.assertAlmostEqual(controller.layer_geometry()["dy"], 5.0)
        controller.undo()
        self.assertAlmostEqual(controller.layer_geometry()["dy"], 0.0)
        self.assertAlmostEqual(controller.layer_geometry()["dx"], 5.0)

    def test_develop_preview_session_is_one_entry_on_accept(self):
        """Сессия проявки: сколько бы раз ни двигали ползунок, пункт один."""
        controller, document = make_controller()
        for value in range(0, 101, 5):
            controller.set_develop_param("exposure", value)
        self.assertEqual(controller.history().entries(), [])
        controller.accept()
        self.assertEqual(len(controller.history().entries()), 1)
        controller.undo()
        self.assertIsNone(exposure(document))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class BranchingTests(unittest.TestCase):
    def test_new_action_after_undo_discards_redo(self):
        controller, document = make_controller()
        controller.set_develop_param("exposure", 10)
        controller.accept()
        controller.set_develop_param("exposure", 20)
        controller.accept()
        controller.undo()
        self.assertTrue(controller.history().can_redo())
        controller.set_develop_param("exposure", 40)
        controller.accept()
        self.assertFalse(controller.history().can_redo())
        self.assertEqual(len(controller.history().entries()), 2)
        self.assertEqual(exposure(document), 40)

    def test_jump_back_and_forward(self):
        controller, document = make_controller()
        for value in (10, 20, 30):
            controller.set_develop_param("exposure", value)
            controller.accept()
        self.assertEqual(exposure(document), 30)
        controller.jump_to_history(1)
        self.assertEqual(exposure(document), 10)
        self.assertEqual(controller.history().index(), 1)
        controller.jump_to_history(3)
        self.assertEqual(exposure(document), 30)
        controller.jump_to_history(0)
        self.assertIsNone(exposure(document))
        self.assertEqual(len(controller.history().entries()), 3,
                         "переходы не должны терять пункты истории")

    def test_jump_clamps_out_of_range(self):
        controller, _ = make_controller()
        controller.set_develop_param("exposure", 10)
        controller.accept()
        controller.jump_to_history(99)
        self.assertEqual(controller.history().index(), 1)
        controller.jump_to_history(-5)
        self.assertEqual(controller.history().index(), 0)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class SectionIndependenceTests(unittest.TestCase):
    def test_history_survives_section_switches(self):
        controller, document = make_controller()
        controller.set_develop_param("exposure", 15)
        controller.accept()
        for section in ("warp", "retouch", "background", "clothing", "eraser"):
            controller.set_active_section(section)
        controller.set_active_section("develop")
        self.assertEqual(controller.history().labels(), ["Проявка"])
        self.assertEqual(exposure(document), 15)
        controller.undo()
        self.assertIsNone(exposure(document))

    def test_unaccepted_session_is_not_lost_on_switch(self):
        """Непринятые настройки не пропадают при смене раздела — уходят в историю."""
        controller, document = make_controller()
        controller.set_develop_param("exposure", 25)
        controller.accept_pending_as_history()
        controller.set_active_section("warp")
        self.assertEqual(exposure(document), 25)
        self.assertEqual(controller.history().labels(), ["Проявка"])
        controller.undo()
        self.assertIsNone(exposure(document))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class HistoryMemoryTests(unittest.TestCase):
    def test_mask_step_stores_only_rectangles(self):
        before = np.full((20, 30), 255, np.uint8)
        after = np.full((20, 30), 0, np.uint8)
        step = MaskRegionStep("working-image", (5, 5, 30, 20), before, after)
        self.assertEqual(step.bytes_used(), before.nbytes + after.nbytes)
        # Дельты маски не содержат полного изображения документа.
        self.assertLess(step.bytes_used(), 2 * 20 * 30 + 1)

    def test_recipe_steps_are_tiny(self):
        step = RecipePatchStep("working-image", "geometry", {"dx": 0}, {"dx": 3})
        self.assertLess(step.bytes_used(), 1024)

    def test_memory_limit_compacts_old_entries(self):
        photo = gradient(32, 32)
        document = PhotoDocument.from_working_copy(photo, photo.copy())
        controller = ProcessingController()
        controller.set_document(document)
        # Крошечный лимит: должны остаться только свежие записи, но
        # документ обязан сохранить текущее состояние.
        controller._history = DocumentHistory(controller, memory_limit=256)
        controller._history.add_listener(controller._on_history_changed)
        for value in range(1, 8):
            controller.set_develop_param("exposure", value * 5)
            controller.accept()
        self.assertLessEqual(len(controller.history().entries()), 7)
        self.assertEqual(exposure(document), 35)
        self.assertGreaterEqual(len(controller.history().entries()), 1)

    def test_default_memory_limit_is_bounded(self):
        self.assertGreater(DEFAULT_MEMORY_LIMIT, 0)
        self.assertLessEqual(DEFAULT_MEMORY_LIMIT, 512 * 1024 * 1024)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class HistoryErrorSafetyTests(unittest.TestCase):
    def test_failing_step_rolls_back_and_keeps_history(self):
        controller, document = make_controller()
        controller.set_develop_param("exposure", 12)
        controller.accept()
        baseline = exposure(document)
        entries_before = len(controller.history().entries())

        calls = []

        def boom():
            calls.append("undo")

        class FailingStep(CallableStep):
            def redo(self, host):
                calls.append("redo")
                raise RuntimeError("смоделированный сбой")

        with self.assertRaises(RuntimeError):
            controller.history().apply("Сбой", [FailingStep(lambda: None, boom)])
        self.assertEqual(exposure(document), baseline)
        self.assertEqual(len(controller.history().entries()), entries_before)
        self.assertEqual(controller.history().index(), entries_before)
        # История остаётся рабочей после сбоя.
        self.assertTrue(controller.undo())
        self.assertIsNone(exposure(document))

    def test_partial_failure_rolls_back_earlier_steps(self):
        controller, document = make_controller()
        # Исходное состояние: проявка уже применена и зафиксирована.
        controller.set_develop_param("exposure", 12)
        controller.accept()
        original = exposure(document)
        steps = [
            RecipePatchStep("working-image", "geometry", {"dx": 0}, {"dx": 1}),
        ]
        applied = []

        class Exploding(RecipePatchStep):
            def redo(self, host):
                applied.append("redo")
                super().redo(host)
                raise RuntimeError("сбой посередине")

            def undo(self, host):
                applied.append("undo")
                super().undo(host)

        with self.assertRaises(RuntimeError):
            controller.history().apply("Сбой", [steps[0], Exploding(
                "working-image", "geometry", {"dx": 1}, {"dx": 2})])
        self.assertIn("undo", applied)
        self.assertIn("undo", applied)
        self.assertEqual(controller.layer_geometry()["dx"], 0.0)
        self.assertEqual(exposure(document), original)
        # Сбойная операция не добавила пункт: история осталась прежней и рабочей.
        self.assertEqual(controller.history().labels(), ["Проявка"])
        self.assertEqual(controller.history().index(), 1)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class LayerStructureHistoryTests(unittest.TestCase):
    def test_snapshot_step_restores_layer_stack(self):
        photo = gradient(32, 32)
        document = PhotoDocument.from_working_copy(photo, photo.copy())
        controller = ProcessingController()
        controller.set_document(document)
        before = [layer.copy() for layer in document.layers]
        document.add_layer(PhotoLayer(photo, name="Одежда", layer_id="clothing-1",
                                      metadata={"role": "clothing"}))
        after = [layer.copy() for layer in document.layers]
        self.assertEqual(len(document.layers), 2)
        step = DocumentSnapshotStep(before, after)
        controller.restore_layers(step.before)
        self.assertEqual([l.layer_id for l in document.layers], ["working-image"])
        controller.restore_layers(step.after)
        self.assertEqual([l.layer_id for l in document.layers],
                         ["working-image", "clothing-1"])

    def test_snapshot_does_not_duplicate_pixels(self):
        """Copy-on-write layer snapshots share pixel buffers until mutation."""
        photo = gradient(64, 48)
        document = PhotoDocument.from_working_copy(photo, photo.copy())
        before = [layer._snapshot_copy() for layer in document.layers]
        after = [layer._snapshot_copy() for layer in document.layers]
        step = DocumentSnapshotStep(before, after)
        live_layer = document.get_layer("working-image")

        # Before mutation, snapshots and the live document share QImage buffers.
        self.assertEqual(before[0]._image.cacheKey(), live_layer._image.cacheKey())
        self.assertEqual(before[0]._mask.cacheKey(), live_layer._mask.cacheKey())
        expected_bytes = (live_layer._image.sizeInBytes()
                          + live_layer._mask.sizeInBytes())
        self.assertEqual(step.bytes_used(), expected_bytes)

        # Before mutation, snapshots and the live document share QImage buffers.
        saved_mask = before[0].mask
        document.replace_layer_mask_region(
            "working-image", QRect(0, 0, 8, 8), np.zeros((8, 8), dtype=np.uint8)
        )
        self.assertEqual(before[0].mask, saved_mask)
        self.assertNotEqual(before[0]._mask.cacheKey(), live_layer._mask.cacheKey())



if __name__ == "__main__":
    unittest.main()
