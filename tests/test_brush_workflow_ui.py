"""Ordered mouse gestures, keyboard history and worker/UI consistency."""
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
    from PySide6.QtCore import QEvent, QEventLoop, QPoint, QPointF, QTimer, Qt
    from PySide6.QtGui import QColor, QImage, QKeyEvent, QPixmap
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from test_background_brush import original_footprint


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class BrushWorkflowUiTests(unittest.TestCase):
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
        w = self.window
        w.background_source_pixmap = QPixmap.fromImage(w.photo_document.get_layer("working-image").image)
        mask = np.zeros((400, 400), dtype=np.uint8)
        mask[:, 200:] = 255
        self.initial = np.maximum(mask, w.background_protected_mask)
        w._set_background_mask_edit(self.initial)
        w.background_replacement_color = QColor("blue")
        w._refresh_background_border_preview()
        w.background_paint_button.click()
        self.app.processEvents()
        w.photo_view.setFocus()
        self.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()

    def wait_until(self, predicate, timeout=10000):
        if predicate():
            return
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if predicate() else None)
        timer.start(5)
        QTimer.singleShot(timeout, loop.quit)
        loop.exec()
        timer.stop()
        self.assertTrue(predicate(), "timed out waiting for background work")

    def queue_gesture(self, segments):
        w = self.window
        for start, end, mode, size, softness in segments:
            w.queue_background_brush(QPointF(*start) if start is not None else None,
                                     QPointF(*end), mode, size, softness)
        w.finish_background_brush()

    def reference(self, initial, segments):
        result = initial.copy()
        protected = self.window.background_protected_mask
        for start, end, mode, size, softness in segments:
            brush = original_footprint(result.shape, start, end, size, softness)
            brush[protected > 0] = 0
            result = (np.maximum(result, brush) if mode == "paint"
                      else np.minimum(result, 255 - brush))
            result = np.maximum(result, protected)
        return result

    def assert_document_consistent(self):
        w = self.window
        actual = w.current_pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        expected = w.composite_renderer.render(w.photo_document).convertToFormat(QImage.Format.Format_RGBA8888)
        self.assertEqual(actual, expected)
        np.testing.assert_array_equal(w.photo_view.background_mask, w.background_feathered_mask)

    def test_actual_mouse_gesture_is_one_history_entry_and_matches_full_reference(self):
        w, view = self.window, self.window.photo_view
        view._get_background_overlay()  # exercise incremental cached-overlay patches
        received = []
        queue = w.queue_background_brush

        def record(start, end, mode, size, softness):
            received.append((None if start is None else (round(start.x()), round(start.y())),
                             (round(end.x()), round(end.y())), mode, size, softness))
            queue(start, end, mode, size, softness)

        view.background_brush_callback = record
        center = view.image_rect.center().toPoint()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
        QTest.mouseMove(view, center + QPoint(8, 4))
        # The final endpoint must be included even without a final move event.
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           center + QPoint(13, 7))
        self.wait_until(lambda: not w._brush_work_pending())
        self.assertEqual(len(received), 3)
        self.assertEqual(len(w._brush_undo_stack), 1)
        np.testing.assert_array_equal(w.background_mask_edit, self.reference(self.initial, received))
        self.assert_document_consistent()
        mask = w.photo_view.background_mask
        expected_mask = QImage(mask.data, mask.shape[1], mask.shape[0], mask.strides[0],
                               QImage.Format.Format_Grayscale8).copy()
        expected_mask.invertPixels()
        expected_overlay = QImage(mask.shape[1], mask.shape[0], QImage.Format.Format_ARGB32)
        expected_overlay.fill(QColor(255, 50, 50, 110))
        expected_overlay.setAlphaChannel(expected_mask)
        self.assertEqual(view._get_background_overlay(), expected_overlay)
        QTest.keyClick(view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.wait_until(lambda: not w._brush_work_pending())
        np.testing.assert_array_equal(w.background_mask_edit, self.initial)
        self.assert_document_consistent()

    def test_alt_temporarily_inverts_background_brush_mode(self):
        view = self.window.photo_view
        received = []
        view.background_brush_callback = (
            lambda start, end, mode, size, softness: received.append(mode)
        )
        view.background_brush_type = "paint"
        view._send_brush_segment(
            QPointF(20, 20), Qt.KeyboardModifier.AltModifier
        )
        view._send_brush_segment(
            QPointF(21, 21), Qt.KeyboardModifier.NoModifier
        )
        view.background_brush_type = "erase"
        view._send_brush_segment(
            QPointF(22, 22), Qt.KeyboardModifier.AltModifier
        )
        self.assertEqual(received, ["erase", "paint", "paint"])
        # Проверяем также реальный путь событий мыши с удерживаемой Alt.
        view.background_brush_type = "paint"
        view.background_brush_last_pos = None
        view.background_brush_end_callback = None
        center = view.image_rect.center().toPoint()
        QTest.mousePress(
            view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier, center
        )
        QTest.mouseRelease(
            view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier,
            center + QPoint(5, 3)
        )
        self.assertEqual(received[-2:], ["erase", "erase"])
        # Alt действует только на текущий мазок и не меняет выбранный режим.
        self.assertEqual(view.background_brush_type, "paint")

    def test_fast_mixed_gestures_undo_redo_are_ordered_and_never_dropped(self):
        w, view = self.window, self.window.photo_view
        first = [(None, (175, 170), "paint", 40, 50),
                 ((175, 170), (215, 180), "paint", 40, 50)]
        second = [(None, (215, 180), "erase", 65, 75),
                  ((215, 180), (190, 200), "erase", 65, 75)]
        third = [(None, (190, 200), "paint", 28, 25),
                 ((190, 200), (225, 220), "paint", 28, 25)]
        expected_first = self.reference(self.initial, first)
        expected_final = self.reference(expected_first, third)
        real = fixtures.studio.brush_footprint
        calls = []

        def slow(*args, **kwargs):
            calls.append((args[1], args[2]))
            time.sleep(0.03)
            return real(*args, **kwargs)

        with patch.object(fixtures.studio, "brush_footprint", side_effect=slow):
            self.queue_gesture(first)
            self.queue_gesture(second)
            QTest.keyClick(view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(view, Qt.Key.Key_Z,
                           Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            QTest.keyClick(view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.queue_gesture(third)
            # A new gesture after undo invalidates redo, even if all are queued.
            QTest.keyClick(view, Qt.Key.Key_Z,
                           Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            self.wait_until(lambda: not w._brush_work_pending())
        self.assertEqual(calls, [(start, end) for start, end, *_ in first + second + third])
        np.testing.assert_array_equal(w.background_mask_edit, expected_final)
        # Единая история: два мазка (второй отменён до применения), повтор пуст.
        history = w.processing_controller.history()
        self.assertEqual(history.labels(), ["Кисть фона", "Кисть фона"])
        self.assertEqual(history.index(), 2)
        self.assertFalse(history.can_redo())
        self.assert_document_consistent()

        for expected in (expected_first, self.initial):
            QTest.keyClick(view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.wait_until(lambda: not w._brush_work_pending())
            np.testing.assert_array_equal(w.background_mask_edit, expected)
            self.assert_document_consistent()
        for expected in (expected_first, expected_final):
            QTest.keyClick(view, Qt.Key.Key_Z,
                           Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            self.wait_until(lambda: not w._brush_work_pending())
            np.testing.assert_array_equal(w.background_mask_edit, expected)
            self.assert_document_consistent()

    def test_burst_of_mixed_gestures_with_queued_history_matches_reference(self):
        w = self.window
        rng = np.random.default_rng(685742)
        gestures = []
        for index in range(40):
            x, y = (int(v) for v in rng.integers(45, 355, size=2))
            dx, dy = (int(v) for v in rng.integers(-18, 19, size=2))
            mode = "paint" if index % 2 == 0 else "erase"
            size = int(rng.integers(12, 65))
            softness = (0, 25, 50, 100)[index % 4]
            gestures.append([(None, (x, y), mode, size, softness),
                             ((x, y), (x + dx, y + dy), mode, size, softness)])
        expected = self.initial.copy()
        changed_gestures = 0
        for gesture in gestures:
            changed = self.reference(expected, gesture)
            changed_gestures += not np.array_equal(expected, changed)
            expected = changed
        calls = []
        real = fixtures.studio.brush_footprint

        def record(*args, **kwargs):
            calls.append((args[1], args[2]))
            return real(*args, **kwargs)

        with patch.object(fixtures.studio, "brush_footprint", side_effect=record):
            for gesture in gestures:
                self.queue_gesture(gesture)
            for _ in range(7):
                w.undo_background_brush()
            for _ in range(7):
                w.undo_background_brush(redo=True)
            self.wait_until(lambda: not w._brush_work_pending(), timeout=20000)
        flattened = [segment for gesture in gestures for segment in gesture]
        self.assertEqual(calls, [(start, end) for start, end, *_ in flattened])
        # Единая история: 40 мазков применены, затем 7 отмен и 7 повторов.
        history = w.processing_controller.history()
        self.assertEqual(len(history.entries()), changed_gestures)
        self.assertEqual(history.index(), changed_gestures)
        self.assertFalse(history.can_redo())
        self.assertEqual(len(w._brush_undo_stack), changed_gestures)
        self.assertEqual(len(w._brush_redo_stack), 0)
        np.testing.assert_array_equal(w.background_mask_edit, expected)
        self.assert_document_consistent()

    def test_keyboard_positions_russian_english_and_text_controls_do_not_conflict(self):
        w, view = self.window, self.window.photo_view
        slider = w.background_brush_size_slider
        for button in (w.background_paint_button, w.background_erase_button):
            if not button.isChecked():
                button.click()
            view.setFocus()
            slider.setValue(30)
            old = view.background_brush_outline(view.image_rect.center()).width()
            QTest.keyClick(view, Qt.Key.Key_BracketRight)
            self.assertEqual(slider.value(), 35)
            self.assertGreater(view.background_brush_outline(view.image_rect.center()).width(), old)
            QTest.keyClick(view, Qt.Key.Key_BracketLeft)
            self.assertEqual(slider.value(), 30)
            for char, expected in (("х", 25), ("ъ", 30)):
                event = QKeyEvent(QEvent.Type.KeyPress, ord(char.upper()),
                                  Qt.KeyboardModifier.NoModifier, char)
                QApplication.sendEvent(view, event)
                self.assertTrue(event.isAccepted())
                self.assertEqual(slider.value(), expected)
            slider.setValue(1)
            QTest.keyClick(view, Qt.Key.Key_BracketLeft)
            self.assertEqual(slider.value(), 1)
            slider.setValue(200)
            QTest.keyClick(view, Qt.Key.Key_BracketRight)
            self.assertEqual(slider.value(), 200)

        # Simulate Windows scan codes with an unrelated logical character: the
        # physical positions work even if Qt reports a layout-specific key.
        for scan, direction in ((0x1a, -1), (0x1b, 1)):
            event = QKeyEvent(QEvent.Type.KeyPress, ord("A"), Qt.KeyboardModifier.NoModifier,
                              scan, 0, 0, "a", False, 1)
            with patch.object(fixtures.studio.sys, "platform", "win32"):
                self.assertEqual(w._brush_key_direction(event), direction)
        russian_undo = QKeyEvent(QEvent.Type.KeyPress, ord("Я"), Qt.KeyboardModifier.ControlModifier, "я")
        self.assertTrue(w._is_history_key(russian_undo))

        line = w.format_search
        line.setFocus()
        self.app.processEvents()
        slider.setValue(30)
        QTest.keyClicks(line, "abc")
        QTest.keyClick(line, Qt.Key.Key_BracketLeft)
        self.assertIn("[", line.text())
        self.assertEqual(slider.value(), 30)
        QTest.keyClick(line, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(line.text(), "")  # native text undo, not brush history
        self.assertEqual(slider.value(), 30)
        w.files_list.setFocus()
        self.app.processEvents()
        QTest.keyClick(w.files_list, Qt.Key.Key_BracketRight)
        self.assertEqual(slider.value(), 30)

    def test_brush_size_shortcuts_work_for_all_processing_brushes(self):
        w, view = self.window, self.window.photo_view
        section = w.processing_section
        cases = (
            (2, section.retouch_brush_button, section.retouch_radius),
            (3, section.warp_brush_button, section.warp_radius),
            (5, section.eraser_brush_button, section.eraser_radius),
        )
        for tab_index, button, slider in cases:
            with self.subTest(tab=tab_index):
                section.tabs.setCurrentIndex(tab_index)
                button.setChecked(True)
                self.app.processEvents()
                view.setFocus()
                slider.setValue(30)
                QTest.keyClick(view, Qt.Key.Key_BracketRight)
                self.assertEqual(slider.value(), 35)
                QTest.keyClick(view, Qt.Key.Key_BracketLeft)
                self.assertEqual(slider.value(), 30)
                button.setChecked(False)

    def test_simulated_native_physical_keys_dispatch_size_and_history(self):
        w, view = self.window, self.window.photo_view
        gesture = [(None, (165, 180), "paint", 50, 50)]
        self.queue_gesture(gesture)
        self.wait_until(lambda: not w._brush_work_pending())
        after = w.background_mask_edit.copy()
        self.assertFalse(np.array_equal(after, self.initial))

        def send_native(platform, scan, virtual, modifiers=Qt.KeyboardModifier.NoModifier):
            # A deliberately unrelated logical character verifies that the
            # physical key position, not the active keyboard layout, is used.
            event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, modifiers,
                              scan, virtual, 0, "a", False, 1)
            with patch.object(fixtures.studio.sys, "platform", platform):
                QApplication.sendEvent(view, event)
            self.assertTrue(event.isAccepted())

        # Native codes are simulated in Qt's offscreen backend, not proof of a
        # particular OS keyboard driver's actual event mapping.
        for platform, left, right, history in (
                ("win32", (0x1a, 0), (0x1b, 0), (0x2c, 0)),
                ("linux", (34, 0), (35, 0), (52, 0)),
                ("darwin", (0, 33), (0, 30), (0, 6))):
            with self.subTest(platform=platform):
                slider = w.background_brush_size_slider
                slider.setValue(30)
                send_native(platform, *left)
                self.assertEqual(slider.value(), 25)
                send_native(platform, *right)
                self.assertEqual(slider.value(), 30)
                send_native(platform, *history, Qt.KeyboardModifier.ControlModifier)
                self.wait_until(lambda: not w._brush_work_pending())
                np.testing.assert_array_equal(w.background_mask_edit, self.initial)
                send_native(platform, *history,
                            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
                self.wait_until(lambda: not w._brush_work_pending())
                np.testing.assert_array_equal(w.background_mask_edit, after)
                self.assert_document_consistent()

    def test_apply_and_lock_fit_whole_photo_and_unlock_restores_markup_transform(self):
        w, view = self.window, self.window.photo_view
        w.unlock_composition()
        self.app.processEvents()
        view.head_top, view.chin = QPointF(200, 85), QPointF(200, 240)
        w.top_margin_input.setValue(3)
        w.bottom_margin_input.setValue(5)
        original = view.pixmap.toImage()
        view._auto_fit = False
        view.zoom = 2.0
        view.pan_offset = QPointF(43, -27)
        view._update_image_geometry()
        w.apply_face_margins()
        self.app.processEvents()
        self.assertEqual(view.zoom, 1.0)
        self.assertEqual(view.pan_offset, QPointF(0, 0))
        self.assertAlmostEqual(view.image_rect.center().x(), view.width() / 2)
        self.assertAlmostEqual(view.image_rect.center().y(), view.height() / 2)
        self.assertLessEqual(view.image_rect.width(), view.width())
        self.assertLessEqual(view.image_rect.height(), view.height())
        self.assertEqual(view.pixmap.toImage(), original)
        self.assertEqual(view.head_top, QPointF(200, 85))
        self.assertEqual(view.chin, QPointF(200, 240))
        crop = view.crop_rect

        view._auto_fit = False
        view.zoom = 1.8
        view.pan_offset = QPointF(31, -19)
        view._update_image_geometry()
        before = view.image_rect
        w.lock_composition()
        self.app.processEvents()
        self.assertTrue(view.composition_locked)
        self.assertAlmostEqual(view.image_rect.center().x(), view.width() / 2)
        self.assertAlmostEqual(view.image_rect.center().y(), view.height() / 2)
        self.assertLessEqual(view.image_rect.width(), view.width() + 1e-6)
        self.assertLessEqual(view.image_rect.height(), view.height() + 1e-6)
        w.unlock_composition()
        self.app.processEvents()
        self.assertEqual(view.crop_rect, crop)
        self.assertEqual(view.pixmap.toImage(), original)
        self.assertAlmostEqual(view.image_rect.x(), before.x(), places=6)
        self.assertAlmostEqual(view.image_rect.y(), before.y(), places=6)
        self.assertAlmostEqual(view.image_rect.width(), before.width(), places=6)
        self.assertAlmostEqual(view.image_rect.height(), before.height(), places=6)

    def test_layer_changes_and_deferred_color_border_keep_exact_composite_and_history(self):
        w = self.window
        gesture = [(None, (190, 200), "paint", 45, 50),
                   ((190, 200), (220, 210), "paint", 45, 50)]
        real = fixtures.studio.brush_footprint

        def slow(*args, **kwargs):
            time.sleep(0.06)
            return real(*args, **kwargs)

        with patch.object(fixtures.studio, "brush_footprint", side_effect=slow):
            self.queue_gesture(gesture)
            w.set_background_replacement_color(QColor("green"))
            w.background_border_slider.setValue(70)
            w._refresh_background_border_preview()
            self.wait_until(lambda: not w._brush_work_pending()
                            and not w._brush_deferred_actions)
        self.assertEqual(w.background_replacement_color, QColor("green"))
        self.assertEqual(len(w._brush_undo_stack), 1)
        np.testing.assert_array_equal(w.background_mask_edit, self.reference(self.initial, gesture))
        self.assert_document_consistent()
        # Граница теперь тоже часть общей истории, поэтому сначала отменяется
        # настройка границы, затем сам мазок фона.
        w.undo_background_brush()
        self.wait_until(lambda: not w._brush_work_pending())
        self.assertEqual(w.background_border_slider.value(), 0)
        np.testing.assert_array_equal(
            w.background_mask_edit, self.reference(self.initial, gesture)
        )
        self.assert_document_consistent()
        w.undo_background_brush()
        self.wait_until(lambda: not w._brush_work_pending())
        np.testing.assert_array_equal(w.background_mask_edit, self.initial)
        self.assert_document_consistent()

        # If another tool changes a layer, the next worker refreshes the entire
        # composite snapshot rather than painting stale pixels outside the ROI.
        w.photo_document.get_layer("protected-stamp-corner").visible = False
        self.queue_gesture(gesture)
        self.wait_until(lambda: not w._brush_work_pending())
        self.assert_document_consistent()
