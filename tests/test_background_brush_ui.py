"""Regression coverage for background-brush display and document updates."""
import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

import test_photo_export_ui as fixtures

if fixtures.DEPENDENCY_ERROR is None:
    import cv2
    import numpy as np
    from PySide6.QtCore import QEvent, QEventLoop, QObject, QPointF, QTimer
    from PySide6.QtGui import QColor, QImage, QPixmap
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog
    import photo_export
    from markup_view import MarkupView
    from mask_feather import MaskFeather
    from test_background_brush import original_footprint


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class BackgroundBrushUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.fixture = fixtures.ExportUiTests("runTest")
        self.fixture.app = self.app
        self.fixture.setUp()
        self.window = self.fixture.window
        self.window.show()
        self.fixture.lock_synthetic_photo(large=True)
        document = self.window.photo_document
        self.window.background_source_pixmap = QPixmap.fromImage(
            document.get_layer("working-image").image
        )
        mask = np.zeros((400, 400), dtype=np.uint8)
        mask[:, 200:] = 255
        self.initial_mask = np.maximum(mask, self.window.background_protected_mask)
        self.window._set_background_mask_edit(self.initial_mask)
        self.window.background_replacement_color = QColor("blue")
        self.window._refresh_background_border_preview()
        self.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()

    def wait_until(self, predicate, timeout=5000):
        if predicate():
            return
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if predicate() else None)
        timer.start(5)
        QTimer.singleShot(timeout, loop.quit)
        loop.exec()
        timer.stop()
        self.assertTrue(predicate(), "timed out waiting for background brush work")

    def test_background_border_slider_is_one_undoable_history_entry(self):
        window = self.window
        controller = window.processing_controller
        initial_count = len(controller.history().entries())

        # Несколько обновлений одного перетаскивания должны стать одной записью.
        for value in (25, 55, 80):
            window.background_border_slider.setValue(value)
        window._refresh_background_border_preview()

        self.assertEqual(len(controller.history().entries()), initial_count + 1)
        self.assertEqual(controller.history().labels()[-1], "\u0413\u0440\u0430\u043d\u0438\u0446\u0430 \u0444\u043e\u043d\u0430")
        self.assertEqual(window._background_border_history_value, 80)
        self.assertTrue(controller.undo())
        self.assertEqual(window.background_border_slider.value(), 0)
        self.assertEqual(window._background_border_history_value, 0)
        self.assertTrue(controller.redo())
        self.assertEqual(window.background_border_slider.value(), 80)
        self.assertEqual(window._background_border_history_value, 80)

    def test_both_brush_toggles_schedule_an_actual_paint(self):
        class PaintSpy(QObject):
            def __init__(self, view):
                super().__init__()
                self.view = view
                self.states = []

            def eventFilter(self, watched, event):
                if event.type() == QEvent.Type.Paint:
                    self.states.append(self.view.background_brush_enabled)
                return False

        view = self.window.photo_view
        spy = PaintSpy(view)
        view.installEventFilter(spy)
        for button in (self.window.background_paint_button, self.window.background_erase_button):
            for expected in (True, False):
                spy.states.clear()
                button.click()
                QTest.qWait(30)
                self.assertEqual(view.background_brush_enabled, expected)
                self.assertIn(expected, spy.states)
        view.removeEventFilter(spy)

    def test_pending_processing_preview_syncs_once_after_brush_gesture(self):
        window = self.window
        controller = window.processing_controller
        controller.add_warp_stroke(120, 120, 132, 124, 35, 8)
        original_sync = controller.sync_from_document

        with patch.object(
            controller, "sync_from_document", wraps=original_sync
        ) as sync_spy:
            window.queue_background_brush(
                None, QPointF(185, 200), "paint", 30, 50
            )
            window.queue_background_brush(
                QPointF(185, 200), QPointF(195, 210), "paint", 30, 50
            )
            window.finish_background_brush()
            self.wait_until(lambda: not window._brush_work_pending())

        self.assertEqual(sync_spy.call_count, 1)
        expected = controller.current_render().convertToFormat(
            window.photo_view.pixmap.toImage().format()
        )
        self.assertEqual(window.photo_view.pixmap.toImage(), expected)

    def test_overlay_cache_matches_original_and_invalidates_for_all_mutations(self):
        view = MarkupView()
        mask = np.arange(13 * 17, dtype=np.uint8).reshape((13, 17))
        view.background_mask = mask

        def original_overlay(values):
            h, w = values.shape
            image = QImage(values.data, w, h, values.strides[0],
                           QImage.Format.Format_Grayscale8).copy()
            image.invertPixels()
            result = QImage(w, h, QImage.Format.Format_ARGB32)
            result.fill(QColor(255, 50, 50, 110))
            result.setAlphaChannel(image)
            return result

        first = view._get_background_overlay()
        self.assertEqual(first, original_overlay(mask))
        self.assertIs(first, view._get_background_overlay())
        mask[3, 4] = 250  # public masks may also change in place
        second = view._get_background_overlay()
        self.assertIsNot(first, second)
        self.assertEqual(second, original_overlay(mask))
        replacement = np.full((17, 13), 123, dtype=np.uint8)
        view.background_mask = replacement
        self.assertIsNone(view._background_overlay)
        self.assertEqual(view._get_background_overlay(), original_overlay(replacement))
        view.background_mask = None
        self.assertIsNone(view._get_background_overlay())
        self.assertIsNone(view._background_overlay_source)

    def test_managed_overlay_remains_correct_when_the_public_mask_is_exposed(self):
        view = MarkupView()
        view.set_editor_background_mask(np.full((19, 23), 120, np.uint8))
        original = view._get_background_overlay()
        self.assertIsNone(view._background_overlay_source)  # no full copy on the private path
        patch_pixels = np.full((4, 5), 77, np.uint8)
        view.update_background_mask_region((3, 4, 5, 4), patch_pixels)
        self.assertIs(original, view._get_background_overlay())
        exposed = view.background_mask
        self.assertIsNotNone(view._background_overlay_source)
        exposed[1, 2] = 2
        refreshed = view._get_background_overlay()
        self.assertIsNot(original, refreshed)
        mask = QImage(exposed.data, exposed.shape[1], exposed.shape[0], exposed.strides[0],
                      QImage.Format.Format_Grayscale8).copy()
        mask.invertPixels()
        expected = QImage(exposed.shape[1], exposed.shape[0], QImage.Format.Format_ARGB32)
        expected.fill(QColor(255, 50, 50, 110))
        expected.setAlphaChannel(mask)
        self.assertEqual(refreshed, expected)

    def test_one_composite_and_one_feather_per_stroke_matches_document(self):
        w = self.window
        for mode in ("paint", "erase"):
            for border in (0, 50):
                w._set_background_mask_edit(self.initial_mask)
                w.background_border_slider.blockSignals(True)
                w.background_border_slider.setValue(border)
                w.background_border_slider.blockSignals(False)
                w._refresh_background_border_preview()
                original = w.background_mask_edit.copy()
                protected = w.background_protected_mask.copy()
                brush = np.zeros_like(original)
                cv2.line(brush, (185, 200), (215, 220), 255, thickness=30)
                brush = cv2.GaussianBlur(brush, (0, 0), sigmaX=7.5, sigmaY=7.5)
                brush[protected > 0] = 0
                expected = (np.maximum(original, brush) if mode == "paint"
                            else np.minimum(original, 255 - brush))
                expected = np.maximum(expected, protected)
                with patch.object(w.composite_renderer, "render", wraps=w.composite_renderer.render) as render, \
                     patch.object(w.composite_renderer, "render_region", wraps=w.composite_renderer.render_region) as region, \
                     patch.object(w.background_mask_feather, "apply", wraps=w.background_mask_feather.apply) as feather:
                    w.apply_background_brush(QPointF(185, 200), QPointF(215, 220), mode, 30, 50)
                    self.assertLessEqual(render.call_count + region.call_count, 1)
                    self.assertEqual(feather.call_count, 1)
                np.testing.assert_array_equal(w.background_mask_edit, expected)
                np.testing.assert_array_equal(w.photo_view.background_mask, w.background_feathered_mask)
                self.assertEqual(w.current_pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888),
                                 w.composite_renderer.render(w.photo_document).convertToFormat(QImage.Format.Format_RGBA8888))

    def test_sequential_strokes_match_full_reference_with_feather_and_corner(self):
        w = self.window
        strokes = [
            (None, (0, 0), "paint", 1, 0),
            ((185, 200), (215, 220), "paint", 30, 50),
            ((210, 220), (170, 250), "erase", 80, 100),
            ((1, 390), (100, 310), "erase", 200, 100),
            ((395, 1), (400, 180), "paint", 6, 25),
            (None, (399, 399), "erase", 30, 0),
        ]
        for border in (0, 50, 100):
            w._set_background_mask_edit(self.initial_mask)
            w.background_border_slider.blockSignals(True)
            w.background_border_slider.setValue(border)
            w.background_border_slider.blockSignals(False)
            w._refresh_background_border_preview()
            protected = w.background_protected_mask
            reference = self.initial_mask.copy()
            feather = MaskFeather()
            feather.apply(reference, border, protected)
            for start, end, mode, size, softness in strokes:
                with self.subTest(border=border, start=start, end=end, mode=mode,
                                  size=size, softness=softness):
                    full_brush = original_footprint(reference.shape, start, end, size, softness)
                    full_brush[protected > 0] = 0
                    if mode == "paint":
                        reference = np.maximum(reference, full_brush)
                    else:
                        reference = np.minimum(reference, 255 - full_brush)
                    reference = np.maximum(reference, protected)
                    x, y, bw, bh = cv2.boundingRect(full_brush)
                    rect = (x, y, bw, bh) if bw and bh else None
                    if rect is not None and feather.ready:
                        feather.update_region(reference, rect, protected)
                    else:
                        feather.reset()
                    expected_feather = feather.apply(reference, border, protected)
                    w.apply_background_brush(QPointF(*start) if start is not None else None,
                                             QPointF(*end), mode, size, softness)
                    np.testing.assert_array_equal(w.background_mask_edit, reference)
                    np.testing.assert_array_equal(w.background_feathered_mask, expected_feather)
                    np.testing.assert_array_equal(w.photo_view.background_mask, expected_feather)
                    current = w.current_pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                    full = w.composite_renderer.render(w.photo_document).convertToFormat(QImage.Format.Format_RGBA8888)
                    self.assertEqual(current, full)

    def test_changed_layers_or_fill_invalidate_partial_composite(self):
        w = self.window
        w.photo_document.get_layer("protected-stamp-corner").visible = False
        with patch.object(w.composite_renderer, "render", wraps=w.composite_renderer.render) as render:
            w.apply_background_brush(None, QPointF(195, 200), "paint", 30, 50)
            self.assertEqual(render.call_count, 1)
        self.assertEqual(w.current_pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888),
                         w.composite_renderer.render(w.photo_document).convertToFormat(QImage.Format.Format_RGBA8888))
        w.set_background_replacement_color(QColor("green"))
        self.assertEqual(w.current_pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888),
                         w.composite_renderer.render(w.photo_document).convertToFormat(QImage.Format.Format_RGBA8888))

    def test_worker_keeps_ui_responsive_and_applies_every_queued_stroke(self):
        w = self.window
        real = fixtures.studio.brush_footprint
        calls = []

        def slow(*args, **kwargs):
            calls.append(args[1:3])
            time.sleep(0.12)
            return real(*args, **kwargs)

        strokes = [(None, (185, 200), "paint"), ((185, 200), (205, 210), "paint"),
                   ((205, 210), (195, 215), "erase")]
        reference = self.initial_mask.copy()
        protected = w.background_protected_mask
        for start, end, mode in strokes:
            brush = original_footprint(reference.shape, start, end, 30, 50)
            brush[protected > 0] = 0
            reference = (np.maximum(reference, brush) if mode == "paint"
                         else np.minimum(reference, 255 - brush))
            reference = np.maximum(reference, protected)
        ticks = []
        with patch.object(fixtures.studio, "brush_footprint", side_effect=slow):
            t0 = time.monotonic()
            for start, end, mode in strokes:
                w.queue_background_brush(QPointF(*start) if start is not None else None,
                                         QPointF(*end), mode, 30, 50)
            self.assertLess(time.monotonic() - t0, 0.25)
            QTimer.singleShot(20, lambda: ticks.append((time.monotonic() - t0, w._brush_work_pending())))
            self.wait_until(lambda: not w._brush_work_pending())
        self.assertEqual(len(calls), len(strokes))
        self.assertEqual(len(ticks), 1)
        self.assertTrue(ticks[0][1])
        self.assertLess(ticks[0][0], 0.30)
        np.testing.assert_array_equal(w.background_mask_edit, reference)
        self.assertEqual(w.current_pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888),
                         w.composite_renderer.render(w.photo_document).convertToFormat(QImage.Format.Format_RGBA8888))

    def test_worker_failure_keeps_queue_history_and_deferred_actions(self):
        """Сбой мазка не уничтожает очередь, историю и отложенные действия.

        Контракт доработки: ошибка одного мазка откатывает только его,
        очередь продолжает обрабатываться, история мазков сохраняется,
        отложенный экспорт выполняется после слива очереди.
        """
        w = self.window
        callbacks = []
        original = w.background_mask_edit.copy()
        real = fixtures.studio.brush_footprint

        def flaky(*args, **kwargs):
            if flaky.remaining > 0:
                flaky.remaining -= 1
                raise RuntimeError("worker failed")
            return real(*args, **kwargs)

        flaky.remaining = 1
        with patch.object(fixtures.studio, "brush_footprint", side_effect=flaky) as worker, \
             patch.object(fixtures.studio.QMessageBox, "warning") as warning:
            # Мазок из двух сегментов: первый сегмент падает, второй должен
            # обработаться — очередь НЕ отменяется.
            w.queue_background_brush(None, QPointF(185, 200), "paint", 30, 50)
            w.queue_background_brush(QPointF(185, 200), QPointF(195, 210), "paint", 30, 50)
            self.assertTrue(w._defer_until_brush_finished("export-test", lambda: callbacks.append("export")))
            w.finish_background_brush()
            self.wait_until(lambda: bool(callbacks) and not w._brush_work_pending())
            self.app.processEvents()
        warning.assert_called_once()
        self.assertIn("остальные изменения сохранены", warning.call_args.args[2])
        self.assertGreaterEqual(worker.call_count, 2)
        # Очередь обработана, отложенное действие выполнено, история жива.
        self.assertEqual(len(w._brush_queue), 0)
        self.assertEqual(callbacks, ["export"])
        self.assertEqual(w._brush_deferred_actions, {})
        self.assertTrue(w._brush_undo_stack)
        self.assertTrue(w.background_undo_button.isEnabled())
        # Выживший сегмент реально изменил маску (сбой не откатил жест целиком).
        self.assertFalse(np.array_equal(w.background_mask_edit, original))

    def test_pending_brush_defers_export_and_print_and_stale_results_are_ignored(self):
        w = self.window
        real = fixtures.studio.brush_footprint

        def slow(*args, **kwargs):
            time.sleep(0.12)
            return real(*args, **kwargs)

        actions = []
        with patch.object(fixtures.studio, "brush_footprint", side_effect=slow):
            w.queue_background_brush(None, QPointF(185, 200), "paint", 30, 50)
            self.assertTrue(w._defer_until_brush_finished("export-test", lambda: actions.append("done")))
            with self.assertRaisesRegex(ValueError, "мазков"):
                w._print_source_signature(w.photo_document, 300)
            w.change_mode("print")
            self.assertIsNot(w.view_stack.currentWidget(), w.print_preview)
            self.wait_until(lambda: bool(actions) and w.view_stack.currentWidget() is w.print_preview)
            self.assertEqual(actions, ["done"])
            self.assertFalse(w._brush_work_pending())
            self.assertIsNotNone(w._print_image)
            expected = photo_export.prepare_export_image(
                w.photo_document, w._print_size.width_px, w._print_size.height_px,
                "px", w._print_size.dpi, image_format="png"
            )
            self.assertEqual(w._print_image.convertToFormat(QImage.Format.Format_RGBA8888),
                             expected.convertToFormat(QImage.Format.Format_RGBA8888))
            w.change_mode("processing")

            # Replacing the mask invalidates the active task, even if it finishes later.
            w.queue_background_brush(None, QPointF(185, 200), "paint", 30, 50)
            replacement = np.full_like(self.initial_mask, 77)
            w._set_background_mask_edit(replacement)
            self.wait_until(lambda: w._brush_active is None)
            np.testing.assert_array_equal(w.background_mask_edit, replacement)

    def test_changing_mode_cancels_a_deferred_print_request(self):
        w = self.window
        real = fixtures.studio.brush_footprint

        def slow(*args, **kwargs):
            time.sleep(0.12)
            return real(*args, **kwargs)

        with patch.object(fixtures.studio, "brush_footprint", side_effect=slow):
            w.queue_background_brush(None, QPointF(185, 200), "paint", 30, 50)
            w.change_mode("print")
            self.assertIn("print-layout", w._brush_deferred_actions)
            w.change_mode("processing")
            self.assertNotIn("print-layout", w._brush_deferred_actions)
            self.wait_until(lambda: not w._brush_work_pending())
            self.app.processEvents()
        self.assertIsNot(w.view_stack.currentWidget(), w.print_preview)

    def test_posted_deferred_print_can_still_be_cancelled_or_superseded(self):
        w = self.window
        actions = []

        def schedule_print_callback():
            w._brush_deferred_actions["print-layout"] = (
                w._brush_generation, w.photo_document, lambda: actions.append("old")
            )
            with patch.object(fixtures.studio.QTimer, "singleShot") as single_shot:
                w._start_next_brush_task()
            single_shot.assert_called_once()
            return single_shot.call_args.args[1]

        invoke = schedule_print_callback()
        self.assertIn("print-layout", w._brush_deferred_actions)
        w.change_mode("processing")  # after queue drain, before the posted callback
        invoke()
        self.assertEqual(actions, [])
        self.assertIsNot(w.view_stack.currentWidget(), w.print_preview)

        invoke = schedule_print_callback()
        self.assertFalse(w._defer_until_brush_finished("print-layout", lambda: None))
        invoke()  # a newer direct request superseded the posted callback
        self.assertEqual(actions, [])
        self.assertNotIn("print-layout", w._brush_deferred_actions)

    def test_actual_export_waits_for_queued_strokes_and_saves_exact_document(self):
        w = self.window
        real = fixtures.studio.brush_footprint
        output = self.fixture.folder / "queued-brush-export.png"

        def slow(*args, **kwargs):
            time.sleep(0.12)
            return real(*args, **kwargs)

        def accept_options(dialog):
            dialog.ppi_spin.setValue(300)
            return QDialog.DialogCode.Accepted

        with patch.object(fixtures.studio, "brush_footprint", side_effect=slow), \
             patch.object(fixtures.studio.ExportOptionsDialog, "exec", new=accept_options), \
             patch.object(fixtures.studio.QFileDialog, "getSaveFileName",
                          return_value=(str(output), fixtures.studio.EXPORT_PNG_FILTER)), \
             patch.object(fixtures.studio.QMessageBox, "warning") as warning, \
             patch.object(fixtures.studio.QMessageBox, "critical") as critical:
            w.queue_background_brush(None, QPointF(185, 200), "paint", 30, 50)
            w.export_composition()
            self.assertFalse(output.exists())
            self.wait_until(output.exists)
            self.assertFalse(warning.called, warning.call_args_list)
            self.assertFalse(critical.called, critical.call_args_list)
        expected = photo_export.prepare_export_image(
            w.photo_document, w._export_size.width_px, w._export_size.height_px,
            "px", w._export_size.dpi, image_format="png"
        )
        saved = self.fixture.read_image(output)
        self.assertEqual(saved.convertToFormat(QImage.Format.Format_RGBA8888),
                         expected.convertToFormat(QImage.Format.Format_RGBA8888))
