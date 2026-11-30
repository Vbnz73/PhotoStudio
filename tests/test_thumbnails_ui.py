"""Grid/model and thumbnail-worker regressions, with a real Qt event loop."""
import json
import os
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

import test_photo_export_ui as fixtures

if fixtures.DEPENDENCY_ERROR is None:
    from PySide6.QtCore import QDir, QEventLoop, QSize, QTimer, Qt
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication, QTreeView
    studio = fixtures.studio


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class ThumbnailUiTests(unittest.TestCase):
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
        self.folders = []

    def tearDown(self):
        self.window.thread_pool.clear()
        self.window.thread_pool.waitForDone()
        self.app.processEvents()
        self.fixture.tearDown()

    def wait_until(self, condition, timeout=8000):
        if condition():
            return
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if condition() else None)
        timer.start(5)
        QTimer.singleShot(timeout, loop.quit)
        loop.exec()
        timer.stop()
        self.assertTrue(condition(), "timeout waiting for thumbnail/model")

    def folder(self, name, colors):
        folder = self.fixture.folder / name
        folder.mkdir()
        self.folders.append(folder)
        for number, color in enumerate(colors):
            image = QImage(80, 100, QImage.Format.Format_RGB32)
            image.fill(QColor(color))
            self.assertTrue(image.save(str(folder / f"{number:04}.png")))
        return folder

    @staticmethod
    def center_color(icon):
        image = icon.pixmap(QSize(60, 60)).toImage()
        return image.pixelColor(image.width() // 2, image.height() // 2)

    def load(self, folder):
        self.window.current_folder = str(folder)
        self.window.load_folder_images(str(folder))

    def first_ready(self):
        return self.window.files_list.count() and not self.window.files_list.item(0).icon().isNull()

    def test_shell_exception_and_invisible_shell_bitmap_fall_back_to_source(self):
        folder = self.folder("fallback", ["red", "blue"])
        transparent = QImage(30, 30, QImage.Format.Format_ARGB32)
        transparent.fill(QColor(0, 200, 0, 0))

        def broken_shell(path, *_args):
            if path.endswith("0000.png"):
                raise OSError("simulated Shell failure")
            return transparent.copy()

        with patch.object(studio, "get_thumbnail", side_effect=broken_shell):
            self.load(folder)
            self.wait_until(lambda: all(not self.window.files_list.item(i).icon().isNull()
                                        for i in range(2)))
        first = self.center_color(self.window.files_list.item(0).icon())
        second = self.center_color(self.window.files_list.item(1).icon())
        self.assertGreater(first.red(), 240)
        self.assertGreater(second.blue(), 240)
        self.assertFalse(self.window.loading_paths)
        self.assertNotIn("Ошибка", self.window.files_list.item(0).text())

    def test_old_generation_neither_overwrites_nor_clears_new_request(self):
        a = self.folder("A", ["red"])
        b = self.folder("B", ["blue"])
        path = str(a / "0000.png")
        first_started, second_started = threading.Event(), threading.Event()
        release_first, release_second = threading.Event(), threading.Event()
        lock = threading.Lock()
        calls = []

        def delayed_shell(name, *_args):
            if name != path:
                return None
            with lock:
                calls.append(name)
                number = len(calls)
            if number == 1:
                first_started.set()
                release_first.wait(5)
                color = "red"
            else:
                second_started.set()
                release_second.wait(5)
                color = "green"
            image = QImage(30, 30, QImage.Format.Format_RGB32)
            image.fill(QColor(color))
            return image

        try:
            with patch.object(studio, "get_thumbnail", side_effect=delayed_shell):
                self.load(a)
                self.wait_until(first_started.is_set)
                old_token = self.window.loading_paths[path]
                self.load(b)
                self.load(a)
                self.wait_until(second_started.is_set)
                new_token = self.window.loading_paths[path]
                stale = QImage(30, 30, QImage.Format.Format_RGB32)
                stale.fill(QColor("red"))
                self.window.on_thumbnail_loaded(path, stale, *old_token)
                self.assertEqual(self.window.loading_paths.get(path), new_token)
                self.assertTrue(self.window.files_list.item(0).icon().isNull())
                release_first.set()
                self.wait_until(lambda: self.window.thread_pool.activeThreadCount() <= 1)
                self.assertEqual(self.window.loading_paths.get(path), new_token)
                self.assertTrue(self.window.files_list.item(0).icon().isNull())
                release_second.set()
                self.wait_until(self.first_ready)
                color = self.center_color(self.window.files_list.item(0).icon())
                self.assertGreater(color.green(), color.red())
        finally:
            release_first.set()
            release_second.set()
            self.window.thread_pool.waitForDone()

    def test_reopening_folder_reuses_cache_and_changed_file_invalidates_it(self):
        a = self.folder("cache-a", ["red"])
        b = self.folder("cache-b", ["blue"])
        calls = []

        def no_shell(path, *_args):
            calls.append(path)
            return None

        with patch.object(studio, "get_thumbnail", side_effect=no_shell):
            self.load(a)
            self.wait_until(self.first_ready)
            self.load(b)
            self.wait_until(self.first_ready)
            self.load(a)
            self.wait_until(self.first_ready)
            path = str(a / "0000.png")
            self.assertEqual(calls.count(path), 1)
            replacement = QImage(80, 100, QImage.Format.Format_RGB32)
            replacement.fill(QColor("yellow"))
            self.assertTrue(replacement.save(path))
            self.load(b)
            self.wait_until(self.first_ready)
            self.load(a)
            self.wait_until(self.first_ready)
            color = self.center_color(self.window.files_list.item(0).icon())
            self.assertGreater(color.red(), 240)
            self.assertGreater(color.green(), 240)
            self.assertLess(color.blue(), 20)
            self.assertEqual(calls.count(path), 2)

    def test_file_replaced_during_decode_requeues_the_new_stamp(self):
        folder = self.folder("replace-during-decode", ["red"])
        path = str(folder / "0000.png")
        started, release = threading.Event(), threading.Event()
        calls = []

        def delayed_shell(name, *_args):
            calls.append(name)
            if len(calls) == 1:
                started.set()
                release.wait(5)
            return None

        try:
            with patch.object(studio, "get_thumbnail", side_effect=delayed_shell):
                self.load(folder)
                self.wait_until(started.is_set)
                replacement = QImage(81, 101, QImage.Format.Format_RGB32)
                replacement.fill(QColor("blue"))
                self.assertTrue(replacement.save(path))
                release.set()
                self.wait_until(self.first_ready)
                self.assertGreaterEqual(calls.count(path), 2)
                color = self.center_color(self.window.files_list.item(0).icon())
                self.assertGreater(color.blue(), 240)
                self.assertLess(color.red(), 20)
        finally:
            release.set()
            self.window.thread_pool.waitForDone()

    def test_cache_is_bounded(self):
        folder = self.folder("bounded", ["red"] * 12)
        with patch.object(studio, "THUMBNAIL_CACHE_LIMIT", 3), \
             patch.object(studio, "get_thumbnail", return_value=None):
            self.load(folder)
            self.wait_until(self.first_ready)
            self.wait_until(lambda: not self.window.loading_paths)
            self.assertLessEqual(len(self.window._thumbnail_cache), 3)

    def test_many_images_scroll_resize_and_no_whole_window_update(self):
        folder = self.folder("many", ["red", "green", "blue", "yellow"] * 150)
        grid = self.window.files_list
        # A very wide grid exposed the old one-point/+20 visibility calculation.
        grid.setParent(None)
        grid.resize(2600, 240)
        grid.show()
        self.app.processEvents()
        try:
            with patch.object(studio, "get_thumbnail", return_value=None), \
                 patch.object(self.window, "update", wraps=self.window.update) as whole_update:
                self.load(folder)

                def visible_indices():
                    bounds = grid.viewport().rect()
                    return [i for i in range(grid.count())
                            if grid.visualItemRect(grid.item(i)).intersects(bounds)]

                def visible_ready():
                    visible = visible_indices()
                    return bool(visible) and all(not grid.item(i).icon().isNull() for i in visible)

                self.wait_until(visible_ready)
                self.assertGreater(len(visible_indices()), 20)
                self.assertLess(sum(not grid.item(i).icon().isNull() for i in range(grid.count())), 300)
                scroll = grid.verticalScrollBar()
                for position in (scroll.maximum() // 2, scroll.maximum(), 0):
                    scroll.setValue(position)
                    self.wait_until(visible_ready)
                grid.resize(900, 400)
                self.app.processEvents()
                scroll.setValue(scroll.maximum() // 3)
                self.wait_until(visible_ready)
                grid.resize(2600, 300)
                self.app.processEvents()
                self.wait_until(visible_ready)
                self.assertFalse(whole_update.called)
        finally:
            grid.hide()

    def test_bad_file_finishes_and_does_not_retry_forever(self):
        folder = self.fixture.folder / "bad"
        folder.mkdir()
        (folder / "bad.jpg").write_bytes(b"not a JPEG")
        with patch.object(studio, "get_thumbnail", return_value=None) as shell, \
             patch.object(studio.QMessageBox, "warning"):
            self.load(folder)
            self.wait_until(lambda: "Ошибка" in self.window.files_list.item(0).text())
            self.assertFalse(self.window.loading_paths)
            for _ in range(3):
                self.window.load_visible_thumbnails()
            self.assertEqual(shell.call_count, 1)
        with open(self.window.diagnostics.path, encoding="utf-8") as stream:
            records = [json.loads(line) for line in stream]
        failures = [record for record in records
                    if record["event"] == "thumbnail.load"
                    and record["stage"] == "operation" and record["phase"] == "end"]
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["outcome"], "unreadable")
        self.assertTrue(failures[0]["decoder_error"])
        self.assertNotIn(str(folder), json.dumps(records, ensure_ascii=False))

    def test_folder_model_waits_for_async_scans_and_updates_after_changes(self):
        root = self.fixture.folder / "tree"
        parent = root / "parent"
        empty = root / "empty"
        (parent / "child").mkdir(parents=True)
        empty.mkdir()
        model = studio.FolderOnlyFileSystemModel()
        model.setFilter(QDir.Filter.AllDirs | QDir.Filter.NoDotAndDotDot | QDir.Filter.Drives)
        model.setRootPath(str(root))
        key = model._directory_key
        self.wait_until(lambda: key(str(root)) in model._loaded_directories)
        parent_index, empty_index = model.index(str(parent)), model.index(str(empty))
        self.assertTrue(parent_index.isValid())
        self.assertTrue(empty_index.isValid())
        # Until directoryLoaded, returning False would hide the expander forever.
        self.assertTrue(model.hasChildren(parent_index))
        self.assertTrue(model.hasChildren(empty_index))
        self.wait_until(lambda: key(str(parent)) in model._loaded_directories
                        and key(str(empty)) in model._loaded_directories)
        self.assertTrue(model.hasChildren(parent_index))
        self.assertFalse(model.hasChildren(empty_index))
        tree = QTreeView()
        tree.setModel(model)
        tree.setRootIndex(model.index(str(root)))
        tree.resize(400, 250)
        tree.show()
        tree.expand(parent_index)
        self.wait_until(lambda: tree.isExpanded(parent_index)
                        and tree.visualRect(model.index(str(parent / "child"))).isValid())
        (empty / "new-child").mkdir()
        self.wait_until(lambda: model.hasChildren(empty_index))
        (empty / "new-child").rmdir()
        self.wait_until(lambda: not model.hasChildren(empty_index))
        tree.close()
        tree.deleteLater()
        model.deleteLater()
