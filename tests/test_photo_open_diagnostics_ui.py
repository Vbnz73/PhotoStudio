"""Real double clicks on a full-resolution JPEG and persistent stage traces."""
import hashlib
import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

import test_photo_export_ui as fixtures

if fixtures.DEPENDENCY_ERROR is None:
    import cv2
    import numpy as np
    from PySide6.QtCore import QEventLoop, QTimer, Qt
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    studio = fixtures.studio


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class PhotoOpenDiagnosticsUiTests(unittest.TestCase):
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
        self.app.processEvents()

    def tearDown(self):
        self.window.thread_pool.clear()
        self.window.thread_pool.waitForDone()
        self.app.processEvents()
        self.fixture.tearDown()

    def wait_until(self, condition, timeout=15000):
        if condition():
            return
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if condition() else None)
        timer.start(10)
        QTimer.singleShot(timeout, loop.quit)
        loop.exec()
        timer.stop()
        self.assertTrue(condition(), "timed out opening JPEG or waiting for paint")

    def test_double_click_and_reopening_3648x2432_jpeg_log_all_stages(self):
        folder = self.fixture.folder / "jpeg-folder"
        folder.mkdir()
        first = QImage(80, 100, QImage.Format.Format_RGB32)
        first.fill(QColor("red"))
        self.assertTrue(first.save(str(folder / "000.jpg"), "JPEG"))
        path = folder / "001.jpg"
        rng = np.random.default_rng(685742)
        # Real JPEG codec and dimensions, with enough detail to exercise decoding.
        rgb = rng.integers(0, 256, (2432, 3648, 3), dtype=np.uint8)
        self.assertTrue(cv2.imwrite(str(path), rgb, [cv2.IMWRITE_JPEG_QUALITY, 85]))
        del rgb
        source_digest = hashlib.sha256(path.read_bytes()).digest()

        w = self.window
        with patch.object(studio, "get_thumbnail", return_value=None):
            w.current_folder = str(folder)
            w.load_folder_images(str(folder))
            grid = w.files_list
            target = grid.item(1)
            grid.scrollToItem(target)
            self.app.processEvents()
            point = grid.visualItemRect(target).center()
            self.assertTrue(grid.viewport().rect().contains(point))
            QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton,
                             Qt.KeyboardModifier.NoModifier, point)
            for _ in range(2):
                QTest.mouseDClick(grid.viewport(), Qt.MouseButton.LeftButton,
                                  Qt.KeyboardModifier.NoModifier, point)
                self.app.processEvents()
                self.assertEqual(w.current_photo_path, str(path))
                self.assertEqual((w.original_pixmap.width(), w.original_pixmap.height()), (3648, 2432))
                self.assertEqual((w.photo_view.pixmap.width(), w.photo_view.pixmap.height()), (3648, 2432))
            self.wait_until(lambda: not w.loading_paths)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), source_digest)

        with open(w.diagnostics.path, encoding="utf-8") as stream:
            records = [json.loads(line) for line in stream]
        opened = [r for r in records if r["event"] == "photo.open" and r.get("file") == path.name]
        operation_ids = {r["operation_id"] for r in opened if r["stage"] == "operation" and r["phase"] == "end"}
        self.assertEqual(len(operation_ids), 2)
        required = {"decode", "reset_state", "workspace_init", "reset_controls", "switch_mode", "scale_preview"}
        for operation_id in operation_ids:
            events = [r for r in opened if r["operation_id"] == operation_id]
            self.assertTrue(required.issubset({r["stage"] for r in events if r["phase"] == "end"}))
            self.assertTrue(all(r.get("outcome", "ok") == "ok" for r in events))
            self.assertTrue(any(r["stage"] == "workspace_paint" and r["phase"] == "end" for r in events))
            end = next(r for r in events if r["stage"] == "operation" and r["phase"] == "end")
            self.assertEqual((end["width"], end["height"]), (3648, 2432))
            self.assertIn("thumbnails_active", end)
        self.assertTrue(any(r["event"] == "grid.selection_preview" and r.get("file") == path.name
                            for r in records))
        self.assertGreaterEqual(sum(r["event"] == "grid.open_selected" and r["phase"] == "end"
                                    and r["stage"] == "operation" for r in records), 2)
