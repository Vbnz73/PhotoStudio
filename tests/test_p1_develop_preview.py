"""Regression tests for Stage 4 (P1): develop preview coalescing & exact math."""

import os
import sys
import time
import threading
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

_ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)
_TEST_DIR = str(Path(__file__).resolve().parent)
if _TEST_DIR not in sys.path:
    sys.path.insert(0, _TEST_DIR)

import numpy as np
from PySide6.QtCore import QEventLoop, QRectF, QSize, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import develop_engine
from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer
from processing_controller import ProcessingController
from processing_section import ProcessingSection


from warp_test_support import install_identity_gegl_if_unavailable
_WARP_TEST_CLEANUP = None


def setUpModule():
    global _WARP_TEST_CLEANUP
    _WARP_TEST_CLEANUP = install_identity_gegl_if_unavailable()


def tearDownModule():
    if _WARP_TEST_CLEANUP is not None:
        _WARP_TEST_CLEANUP()


def _reference_apply_develop(image: QImage, params) -> np.ndarray:
    """Exact pre-optimization float32 formula for bit-exact equivalence checks."""
    pixels = develop_engine.qimage_to_rgba(image)
    if develop_engine.is_neutral_develop(params):
        return pixels
    values = develop_engine._clamp_params(params)
    rgb = pixels[:, :, :3].astype(np.float32)
    wb = values["white_balance"]
    if wb != 0.0:
        t = wb / 100.0
        rgb[:, :, 0] *= np.float32(1.0 + 0.25 * t)
        rgb[:, :, 2] *= np.float32(1.0 - 0.25 * t)
    exposure = values["exposure"]
    if exposure != 0.0:
        rgb *= np.float32(2.0 ** (exposure / 50.0))
    brightness = values["brightness"]
    if brightness != 0.0:
        rgb += np.float32(brightness * 2.55)
    contrast = values["contrast"]
    if contrast != 0.0:
        factor = np.float32(1.0 + contrast / 100.0)
        rgb = (rgb - np.float32(128.0)) * factor + np.float32(128.0)
    luminance = (
        np.float32(0.299) * rgb[:, :, 0]
        + np.float32(0.587) * rgb[:, :, 1]
        + np.float32(0.114) * rgb[:, :, 2]
    )
    highlights = values["highlights"]
    if highlights != 0.0:
        weight = np.clip(
            (luminance - np.float32(128.0)) / np.float32(127.0),
            np.float32(0.0),
            np.float32(1.0),
        )
        rgb += np.float32(highlights * 2.55) * weight[:, :, None]
    shadows = values["shadows"]
    if shadows != 0.0:
        weight = np.clip(
            (np.float32(128.0) - luminance) / np.float32(128.0),
            np.float32(0.0),
            np.float32(1.0),
        )
        rgb += np.float32(shadows * 2.55) * weight[:, :, None]
    saturation = values["saturation"]
    if saturation != 0.0:
        factor = np.float32(1.0 + saturation / 100.0)
        gray = luminance[:, :, None]
        rgb = gray + (rgb - gray) * factor
    pixels[:, :, :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    return pixels


class DevelopEngineExactnessTests(unittest.TestCase):
    def test_bit_exact_against_reference_and_source_immutable(self):
        rng = np.random.default_rng(2026)
        src_arr = rng.integers(0, 256, (128, 192, 4), dtype=np.uint8)
        src_copy = src_arr.copy()
        img = develop_engine.rgba_to_qimage(src_arr)

        cases = [
            {},
            {"exposure": 25},
            {"white_balance": -43, "exposure": 37, "brightness": -19, "contrast": 62},
            {"highlights": -55, "shadows": 42},
            {"saturation": 73},
            {"highlights": 80},
            {"shadows": -90},
            {
                "white_balance": 31,
                "exposure": -22,
                "brightness": 18,
                "contrast": -35,
                "highlights": -48,
                "shadows": 64,
                "saturation": -51,
            },
            {k: 100 for k in develop_engine.DEVELOP_PARAMS},
            {k: -100 for k in develop_engine.DEVELOP_PARAMS},
        ]
        for params in cases:
            expected = _reference_apply_develop(img, params)
            actual = develop_engine.qimage_to_rgba(
                develop_engine.apply_develop(img, params)
            )
            np.testing.assert_array_equal(actual, expected, err_msg=f"params={params}")
            # Alpha strictly untouched
            np.testing.assert_array_equal(actual[:, :, 3], src_copy[:, :, 3])

        # Source QImage never mutated
        np.testing.assert_array_equal(develop_engine.qimage_to_rgba(img), src_copy)


class InteractiveDevelopPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def _make_large_doc(self, width: int = 2400, height: int = 1600) -> PhotoDocument:
        rng = np.random.default_rng(11)
        arr = rng.integers(30, 220, (height, width, 4), dtype=np.uint8)
        arr[:, :, 3] = 255
        img = develop_engine.rgba_to_qimage(arr)
        layer = PhotoLayer(img, name="Photo", layer_id="working-image")
        return PhotoDocument(
            original_image=img,
            canvas_size=QSize(width, height),
            layers=[layer],
            composition_rect=QRectF(0, 0, width, height),
        )

    def test_drag_uses_coalesced_proxy_and_release_matches_exact_full_res(self):
        doc = self._make_large_doc(2400, 1600)
        ctrl = ProcessingController()
        self.addCleanup(ctrl.shutdown_preview_worker)
        ctrl.set_document(doc)

        full_frames = []
        proxy_frames = []
        ctrl.preview_changed.connect(lambda im: full_frames.append(im))
        ctrl.interactive_preview_changed.connect(lambda im: proxy_frames.append(im))

        # Simulate rapid 25-tick slider drag
        ctrl.begin_interactive_preview()
        for val in range(2, 52, 2):
            ctrl.set_develop_param("exposure", val)
        # During drag: ZERO full-res renders and ZERO history entries
        self.assertEqual(len(full_frames), 0)
        self.assertEqual(len(ctrl.history().entries()), 0)
        self.assertEqual(ctrl.pending_recipe()["develop"]["exposure"], 50)

        # Wait for the coalesced proxy frame
        self.assertTrue(ctrl.wait_for_interactive_preview(timeout=5.0))
        self.app.processEvents()
        self.assertGreaterEqual(len(proxy_frames), 1)
        self.assertLess(len(proxy_frames), 25, "Rapid drag ticks should coalesce")
        self.assertLessEqual(
            max(proxy_frames[-1].width(), proxy_frames[-1].height()),
            ProcessingController.INTERACTIVE_PREVIEW_MAX_SIDE,
        )

        # Release: emits ONE exact full-res frame matching non-proxy reference
        ctrl.end_interactive_preview()
        self.assertEqual(len(full_frames), 1)
        self.assertEqual((full_frames[0].width(), full_frames[0].height()), (2400, 1600))

        ref_img = develop_engine.apply_develop(
            doc.get_layer("working-image").image, {"exposure": 50}
        )
        np.testing.assert_array_equal(
            develop_engine.qimage_to_rgba(full_frames[0]),
            develop_engine.qimage_to_rgba(ref_img),
        )

        # Accept creates single history entry; Undo/Redo works cleanly
        ctrl.accept()
        self.assertEqual(len(ctrl.history().entries()), 1)
        self.assertTrue(ctrl.undo())
        self.assertIsNone(doc.get_layer("working-image").metadata.get("recipe"))
        self.assertTrue(ctrl.redo())
        self.assertEqual(
            doc.get_layer("working-image").metadata["recipe"]["develop"]["exposure"], 50
        )

    def test_stale_proxy_result_rejected_after_release_or_cancel(self):
        doc = self._make_large_doc(1600, 1200)
        ctrl = ProcessingController()
        self.addCleanup(ctrl.shutdown_preview_worker)
        ctrl.set_document(doc)

        proxy_frames = []
        ctrl.interactive_preview_changed.connect(lambda im: proxy_frames.append(im))
        ctrl.begin_interactive_preview()
        ctrl.set_develop_param("saturation", 60)
        stale_gen = ctrl._interactive_gen
        ctrl.cancel()

        dummy = QImage(100, 100, QImage.Format.Format_ARGB32_Premultiplied)
        ctrl._on_interactive_render_ready(stale_gen, ctrl._interactive_request_id, dummy)
        self.assertEqual(len(proxy_frames), 0)

    def test_rapid_warp_segments_do_not_starve_latest_proxy_frame(self):
        doc = self._make_large_doc(2400, 1600)
        ctrl = ProcessingController()
        self.addCleanup(ctrl.shutdown_preview_worker)
        ctrl.set_document(doc)
        ctrl.begin_interactive_preview(kind="warp")

        frames = []
        ctrl.interactive_preview_changed.connect(lambda image: frames.append(image))
        original_render = ctrl._render_interactive_task
        render_calls = []
        first_render_started = threading.Event()

        def deliberately_slow_render(gen, proxy_size, layer_specs):
            first_render_started.set()
            time.sleep(0.06)
            render_calls.append(gen)
            return original_render(gen, proxy_size, layer_specs)

        ctrl._render_interactive_task = deliberately_slow_render
        first_x = 120.0
        ctrl.add_warp_stroke(first_x, 800.0, first_x + 5.0, 800.0, 55.0, 24.0)
        # Ensure the first request is already in flight before newer segments
        # arrive. Its result must still be displayed while the latest request
        # waits in the coalescing slot.
        self.assertTrue(first_render_started.wait(timeout=2.0))
        for value in range(1, 30):
            x = 120.0 + value * 3.0
            ctrl.add_warp_stroke(x, 800.0, x + 5.0, 800.0, 55.0, 24.0)

        latest_request = ctrl._interactive_request_id
        self.assertTrue(ctrl.wait_for_interactive_preview(timeout=8.0))
        self.app.processEvents()

        # The in-flight frame is shown even though a newer request is queued;
        # the worker then renders and delivers the latest coalesced frame too.
        self.assertEqual(len(render_calls), 2)
        self.assertGreaterEqual(len(frames), 2)
        self.assertEqual(ctrl._interactive_request_id, latest_request)

    def test_warp_release_renders_full_resolution_off_gui_thread(self):
        doc = self._make_large_doc(1600, 1200)
        ctrl = ProcessingController()
        self.addCleanup(ctrl.shutdown_preview_worker)
        ctrl.set_document(doc)
        ctrl.begin_warp_gesture()
        ctrl.begin_interactive_preview(kind="warp")
        ctrl.add_warp_stroke(300, 600, 360, 600, 55, 24)

        frames = []
        render_threads = []
        ctrl.preview_changed.connect(lambda image: frames.append(image))
        original_render = CompositeRenderer.render

        def deliberately_slow_render(renderer, source):
            render_threads.append(threading.current_thread().name)
            time.sleep(0.20)
            return original_render(renderer, source)

        CompositeRenderer.render = deliberately_slow_render
        try:
            started = time.perf_counter()
            ctrl.end_warp_gesture()
            release_call_ms = (time.perf_counter() - started) * 1000.0
            # The GUI-side release/commit must not wait for the full image render.
            self.assertLess(release_call_ms, 150.0)
            self.assertEqual(len(frames), 0)
            self.assertTrue(ctrl.wait_for_full_preview(timeout=8.0))
            self.app.processEvents()
            self.assertEqual(render_threads, ["photostudio-full-preview"])
            self.assertEqual(len(frames), 1)
            self.assertEqual((frames[0].width(), frames[0].height()), (1600, 1200))
            self.assertEqual(len(ctrl.history().entries()), 1)
        finally:
            CompositeRenderer.render = original_render

    def test_stale_full_render_is_discarded_after_document_switch(self):
        first = self._make_large_doc(1600, 1200)
        second = self._make_large_doc(800, 600)
        ctrl = ProcessingController()
        self.addCleanup(ctrl.shutdown_preview_worker)
        ctrl.set_document(first)
        ctrl.begin_warp_gesture()
        ctrl.begin_interactive_preview(kind="warp")
        ctrl.add_warp_stroke(300, 600, 360, 600, 55, 24)

        frames = []
        ctrl.preview_changed.connect(lambda image: frames.append((image.width(), image.height())))
        original_render = CompositeRenderer.render

        def slow_render(renderer, source):
            time.sleep(0.20)
            return original_render(renderer, source)

        CompositeRenderer.render = slow_render
        try:
            ctrl.end_warp_gesture()
            ctrl.set_document(second)
            self.assertTrue(ctrl.wait_for_full_preview(timeout=8.0))
            self.app.processEvents()
            self.assertIn((800, 600), frames)
            self.assertNotIn((1600, 1200), frames)
        finally:
            CompositeRenderer.render = original_render

    def test_section_non_drag_rapid_ticks_settle_to_exact_full_res(self):
        doc = self._make_large_doc(1600, 1200)
        ctrl = ProcessingController()
        self.addCleanup(ctrl.shutdown_preview_worker)
        ctrl.set_document(doc)
        section = ProcessingSection(ctrl)
        self.addCleanup(section.deleteLater)

        full_frames = []
        ctrl.preview_changed.connect(lambda im: full_frames.append(im))

        slider, _spin = section._develop_controls["brightness"]
        for val in (5, 10, 15, 20, 25):
            slider.setValue(val)
        # Immediately after rapid ticks on large image, full-res is deferred (coalesced)
        self.assertEqual(len(full_frames), 0)
        self.assertEqual(ctrl.pending_recipe()["develop"]["brightness"], 25)

        # Wait past settle timer (120 ms)
        deadline = time.monotonic() + 2.0
        while not full_frames and time.monotonic() < deadline:
            loop = QEventLoop()
            QTimer.singleShot(25, loop.quit)
            loop.exec()
        self.assertEqual(len(full_frames), 1)
        self.assertEqual((full_frames[0].width(), full_frames[0].height()), (1600, 1200))


if __name__ == "__main__":
    unittest.main()
