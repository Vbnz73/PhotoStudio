"""Canvas zoom, pan, resize and the visible brush outline."""
import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    import cv2
    import numpy as np
    from PySide6.QtCore import QEventLoop, QPoint, QPointF, QTimer, Qt
    from PySide6.QtGui import QColor, QPixmap, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from background_brush import brush_footprint
    from brush_geometry import brush_raster_outline
    import markup_view
    from markup_view import MarkupView, _path_from_segments
except ImportError as error:
    DEPENDENCY_ERROR = str(error)
else:
    DEPENDENCY_ERROR = None


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR)
class MarkupNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.view = MarkupView()
        self.view.resize(800, 600)
        self.view.show()
        pixmap = QPixmap(1200, 800)
        pixmap.fill(QColor("#5080a0"))
        self.view.set_photo(pixmap)
        self.view.setFocus()
        self.app.processEvents()

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()

    def wheel(self, position, angle=120, pixels=0):
        event = QWheelEvent(
            QPointF(position), QPointF(self.view.mapToGlobal(position)),
            QPoint(0, pixels), QPoint(0, angle), Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier, Qt.ScrollPhase.NoScrollPhase, False,
        )
        QApplication.sendEvent(self.view, event)
        self.assertTrue(event.isAccepted())

    @staticmethod
    def source_point(view, position):
        return ((position.x() - view.image_rect.x()) / view.image_rect.width() * view.pixmap.width(),
                (position.y() - view.image_rect.y()) / view.image_rect.height() * view.pixmap.height())

    def test_open_is_fitted_and_zoom_is_anchored_to_cursor(self):
        view = self.view
        self.assertAlmostEqual(view.image_rect.width(), 800)
        self.assertAlmostEqual(view.image_rect.center().x(), 400)
        self.assertAlmostEqual(view.image_rect.center().y(), 300)
        point = QPoint(237, 215)
        before = self.source_point(view, point)
        self.wheel(point, angle=60)
        after = self.source_point(view, point)
        self.assertAlmostEqual(before[0], after[0], places=8)
        self.assertAlmostEqual(before[1], after[1], places=8)
        self.assertAlmostEqual(view.zoom, 1.15 ** 0.5)
        self.wheel(point, angle=60)
        self.assertAlmostEqual(view.zoom, 1.15)
        self.wheel(point, angle=0, pixels=-10)
        final = self.source_point(view, point)
        self.assertAlmostEqual(before[0], final[0], places=8)
        self.assertAlmostEqual(before[1], final[1], places=8)

    def test_wheel_after_resize_does_not_jump_when_relative_zoom_exceeds_limit(self):
        view = self.view
        self.wheel(QPoint(300, 250), angle=120 * 100)
        self.assertEqual(view.zoom, 8.0)
        view.resize(400, 300)
        self.app.processEvents()
        self.assertGreater(view.zoom, 8.0)
        before = view.image_rect.width()
        self.wheel(QPoint(200, 150), angle=-120)
        self.assertAlmostEqual(view.image_rect.width(), before / 1.15, places=6)

    def test_space_left_pan_takes_priority_over_brush_and_preserves_crop(self):
        view = self.view
        view.background_brush_enabled = True
        received = []
        view.background_brush_callback = lambda *args: received.append(args)
        crop = view.crop_rect
        start, end = QPoint(400, 300), QPoint(470, 340)
        old = QPointF(view.image_rect.topLeft())
        QTest.keyPress(view, Qt.Key.Key_Space)
        QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(view, end)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
        QTest.keyRelease(view, Qt.Key.Key_Space)
        self.assertEqual(received, [])
        self.assertFalse(view._space_down)
        self.assertFalse(view.pan_dragging)
        self.assertAlmostEqual(view.image_rect.left() - old.x(), 70)
        self.assertAlmostEqual(view.image_rect.top() - old.y(), 40)
        self.assertEqual(view.crop_rect, crop)

    def test_resize_preserves_user_scale_and_photo_position_but_autofit_remains_fitted(self):
        view = self.view
        view.resize(900, 650)
        self.app.processEvents()
        self.assertAlmostEqual(view.image_rect.center().x(), 450)
        self.assertAlmostEqual(view.image_rect.center().y(), 325)
        self.assertAlmostEqual(view.image_rect.width(), 900)
        self.wheel(QPoint(230, 210))
        QTest.keyPress(view, Qt.Key.Key_Space)
        QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(400, 300))
        # Even if the platform sends no move event, the release endpoint counts.
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(430, 320))
        QTest.keyRelease(view, Qt.Key.Key_Space)
        before = view.image_rect
        view.resize(1100, 740)
        self.app.processEvents()
        self.assertAlmostEqual(view.image_rect.x(), before.x(), places=7)
        self.assertAlmostEqual(view.image_rect.y(), before.y(), places=7)
        self.assertAlmostEqual(view.image_rect.width(), before.width(), places=7)
        self.assertAlmostEqual(view.image_rect.height(), before.height(), places=7)
        new_photo = QPixmap(600, 1000)
        new_photo.fill(QColor("red"))
        view.set_photo(new_photo)
        self.app.processEvents()
        self.assertAlmostEqual(view.image_rect.center().x(), view.width() / 2)
        self.assertAlmostEqual(view.image_rect.center().y(), view.height() / 2)
        self.assertAlmostEqual(view.image_rect.height(), view.height())

    def test_reflected_border_outline_is_exact_and_calculated_off_gui_thread(self):
        view = self.view
        pixmap = QPixmap(782, 1106)
        pixmap.fill(QColor("gray"))
        view.set_photo(pixmap)
        view.background_brush_enabled = True
        view.background_brush_size = 200
        view.background_brush_softness = 100
        diameter, _ = view.background_brush_geometry()
        scale = view.image_rect.width() / view.pixmap.width()
        point = QPointF(view.image_rect.x() + 16 * scale,
                        view.image_rect.y() + 553 * scale)
        real = markup_view.brush_footprint
        ticks = []

        def slow(*args, **kwargs):
            time.sleep(0.10)
            return real(*args, **kwargs)

        with patch.object(markup_view, "brush_footprint", side_effect=slow):
            # A size-correct outline is returned immediately; the actual
            # reflected-border footprint is then refined asynchronously.
            started = time.monotonic()
            view._outline_path_for_position(point, diameter)
            request = view._edge_outline_requested
            self.assertIsNotNone(request)
            loop = QEventLoop()
            probe = QTimer()
            probe.timeout.connect(lambda: loop.quit() if request in view._edge_outline_cache else None)
            probe.start(5)
            QTimer.singleShot(20, lambda: ticks.append(time.monotonic() - started))
            QTimer.singleShot(5000, loop.quit)
            loop.exec()
            probe.stop()
            self.assertIn(request, view._edge_outline_cache)
        self.assertTrue(ticks and ticks[0] < 0.1, ticks)
        exact = view._edge_outline_cache[request]
        x, y, stamp = brush_footprint((1106, 782), None, (16, 553), diameter, 100)
        expected = _path_from_segments(brush_raster_outline((stamp != 0).astype(np.uint8),
                                                             (16 - x, 553 - y)))
        self.assertEqual(exact, expected)

    def test_outline_bounds_and_cursor_position_match_actual_stamp_at_zoom(self):
        view = self.view
        for width, height in ((782, 1106), (3648, 2432), (5472, 3648)):
            pixmap = QPixmap(width, height)
            pixmap.fill(QColor("gray"))
            view.set_photo(pixmap)
            view.background_brush_enabled = True
            view.background_brush_size = 100
            view.background_brush_softness = 50
            view.background_brush_callback = lambda *args: received.append(args)
            for zoom_step in (0, 2):
                if zoom_step:
                    self.wheel(view.rect().center(), angle=120 * zoom_step)
                received = []
                point = view.image_rect.center().toPoint()
                outline = view.background_brush_outline(QPointF(point))
                QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
                QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
                self.assertEqual(len(received), 1)
                start, end, _, diameter, softness = received[0]
                end = (int(round(end.x())), int(round(end.y())))
                x, y, stamp = brush_footprint((height, width), None, end, diameter, softness)
                bx, by, bw, bh = cv2.boundingRect(stamp)
                scale = view.image_rect.width() / width
                with self.subTest(width=width, height=height, zoom=zoom_step):
                    self.assertAlmostEqual(outline.x(), view.image_rect.x() + (x + bx) * scale, places=6)
                    self.assertAlmostEqual(outline.y(), view.image_rect.y() + (y + by) * scale, places=6)
                    self.assertAlmostEqual(outline.width(), bw * scale, places=6)
                    self.assertAlmostEqual(outline.height(), bh * scale, places=6)
