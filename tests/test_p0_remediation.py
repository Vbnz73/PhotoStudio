"""Dedicated P0 regression tests for Stages 1, 2, and 3.

Covers:
- Stage 1: async immutable recovery snapshot writer (coalescing, flush,
  no mutation leakage, v2 compatibility), markup render caching without
  redundant renders, and local background-brush Undo/Redo without full-frame
  feathering.
- Stage 2: background mask/border/color restore across recovery snapshots,
  .psphoto files (with and without border), legacy files without
  background_editor metadata, unmasked photos (no fake mask), and direct
  background-fill recoloring.
- Stage 3: continuous monotone MaskFeather (no 0<->1 / 127<->128 / 254<->255
  cliff, strict monotonicity on erase/paint, untouched flat interiors,
  protected corner exclusion), hard & soft brush x with/without border,
  border changes before & after Undo/Redo, external layer-mask edits not
  polluting raw mask, and full-res 4000x3000 contour check (25% softness +
  100% border).
"""

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

_TESTS_DIR = str(Path(__file__).resolve().parent)
_ROOT_DIR = str(Path(__file__).resolve().parent.parent)
for _p in (_TESTS_DIR, _ROOT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import test_photo_export_ui as fixtures

if fixtures.DEPENDENCY_ERROR is None:
    import cv2
    import numpy as np
    from PySide6.QtCore import QEventLoop, QPointF, QRect, QRectF, QSize, QTimer
    from PySide6.QtGui import QColor, QImage, QPixmap
    from PySide6.QtWidgets import QApplication

    import background_brush
    import psphoto
    import recovery
    from mask_feather import MaskFeather
    from photo_document import PhotoDocument, PhotoLayer


def _make_solid_image(width: int, height: int, color: QColor) -> QImage:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(color)
    return image


def _make_mask_image(array: np.ndarray) -> QImage:
    h, w = array.shape
    contig = np.ascontiguousarray(array, dtype=np.uint8)
    image = QImage(contig.data, w, h, w, QImage.Format.Format_Grayscale8)
    return image.copy()


def _apply_brush_stroke(
    mask: np.ndarray,
    start,
    end,
    brush_size: int,
    softness: int,
    *,
    erase: bool,
) -> tuple[int, int, int, int]:
    bx, by, fp = background_brush.brush_footprint(
        mask.shape, start, end, brush_size, softness
    )
    bh, bw = fp.shape
    roi = mask[by : by + bh, bx : bx + bw]
    if erase:
        mask[by : by + bh, bx : bx + bw] = np.minimum(roi, 255 - fp)
    else:
        mask[by : by + bh, bx : bx + bw] = np.maximum(roi, fp)
    return (bx, by, bw, bh)


def _qimage_to_gray(image: QImage) -> np.ndarray:
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    h, w = gray.height(), gray.width()
    bpl = gray.bytesPerLine()
    raw = memoryview(gray.constBits())[: h * bpl]
    arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, bpl))
    return arr[:, :w].copy()


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class MaskFeatherMathTests(unittest.TestCase):
    """Pure mathematical guarantees of MaskFeather (Stage 3.2)."""

    def test_continuity_across_0_1_127_128_254_255(self):
        """A ±1 perturbation at any raw gray level never jumps output by >1."""
        feather = MaskFeather(max_width_fraction=0.05)  # max_radius = 10 on 200x200
        base = np.zeros((200, 200), dtype=np.uint8)
        base[:, 100:] = 255
        feather.prepare(base)

        for border in (15, 50, 100):
            ref = feather.apply(base, border)
            # Single-pixel and 5x5 boundary flips at 255->254 and 0->1
            for y, x, new_val in (
                (100, 100, 254),
                (100, 101, 254),
                (100, 99, 1),
                (100, 98, 1),
            ):
                perturbed = base.copy()
                perturbed[y - 2 : y + 3, x - 2 : x + 3] = np.where(
                    perturbed[y - 2 : y + 3, x - 2 : x + 3] == base[y, x],
                    new_val,
                    perturbed[y - 2 : y + 3, x - 2 : x + 3],
                )
                out = feather.apply(perturbed, border)
                max_diff = int(np.max(np.abs(out.astype(int) - ref.astype(int))))
                self.assertLessEqual(
                    max_diff,
                    1,
                    f"Abrupt jump ({max_diff}) at border={border}, new_val={new_val}",
                )

            # Mid-tone step 127 <-> 128 across an entire half-plane
            mid_a = np.full((200, 200), 127, dtype=np.uint8)
            mid_a[:, :80] = 0
            mid_b = mid_a.copy()
            mid_b[:, 80:] = 128
            diff_mid = int(
                np.max(
                    np.abs(
                        feather.apply(mid_b, border).astype(int)
                        - feather.apply(mid_a, border).astype(int)
                    )
                )
            )
            self.assertLessEqual(diff_mid, 1)

    def test_strict_monotonicity_soft_erase_never_increases_opacity(self):
        """Erasing a feathered edge with 25% softness never creates a white halo."""
        feather = MaskFeather(max_width_fraction=0.05)  # radius = 12 on 240x240
        raw = np.zeros((240, 240), dtype=np.uint8)
        raw[:, 120:] = 255
        before = feather.apply(raw, 100)

        # Apply a 25% soft erase footprint directly across the hard edge
        erased = raw.copy()
        _apply_brush_stroke(erased, (120, 110), (120, 130), 36, 25, erase=True)
        self.assertTrue(np.all(erased <= raw))
        # Ensure semi-transparent 1..254 pixels were actually produced
        self.assertTrue(np.any((erased > 0) & (erased < 255)))

        after_erase = feather.apply(erased, 100)
        self.assertTrue(
            np.all(after_erase <= before),
            f"Erase increased alpha by up to {int(np.max(after_erase.astype(int) - before.astype(int)))}",
        )

        # Painting back monotonically increases or preserves alpha everywhere
        painted = erased.copy()
        _apply_brush_stroke(painted, (116, 110), (116, 130), 36, 25, erase=False)
        self.assertTrue(np.all(painted >= erased))
        after_paint = feather.apply(painted, 100)
        self.assertTrue(np.all(after_paint >= after_erase))

    def test_flat_interiors_untouched_and_protected_corner_preserved(self):
        feather = MaskFeather(max_width_fraction=0.02)
        mask = np.zeros((300, 300), dtype=np.uint8)
        mask[:, 150:] = 255
        protected = np.zeros((300, 300), dtype=np.uint8)
        cv2.fillPoly(protected, [np.array([[0, 250], [0, 299], [50, 299]])], 255)
        mask = np.maximum(mask, protected)

        feather.prepare(mask, protected)
        full = feather.apply(mask, 100, protected)

        # Solid interior away from edge remains exact 0 / 255
        self.assertTrue(np.all(full[:200, :120] == 0))
        self.assertTrue(np.all(full[:, 180:] == 255))
        # Protected corner remains exact 255 with zero leakage into background
        self.assertTrue(np.all(full[protected > 0] == 255))
        self.assertEqual(int(full[249, 0]), 0)

        # Region equivalence on corner & edge ROIs
        for rect in ((0, 230, 80, 70), (130, 50, 45, 120), (145, 145, 12, 12)):
            x, y, w, h = rect
            roi = feather.apply_region(mask, 100, rect, protected)
            np.testing.assert_array_equal(roi, full[y : y + h, x : x + w])

    def test_full_res_4000x3000_soft_25_border_100_contour(self):
        """Full-res 12 MP hair/shoulder contour with 25% softness + 100% border."""
        h, w = 3000, 4000
        raw = np.zeros((h, w), dtype=np.uint8)
        # Head + shoulders silhouette
        cv2.ellipse(raw, (2000, 1150), (420, 540), 0, 0, 360, 255, -1)
        cv2.ellipse(raw, (2000, 2550), (920, 880), 0, 0, 360, 255, -1)

        feather = MaskFeather()  # default 0.005 -> max_radius = 15 px
        feather.prepare(raw)
        before_roi = feather.apply_region(raw, 100, (1480, 1020, 240, 240))

        # Stroke with 25% softness along left cheek/hair edge
        edited = raw.copy()
        changed_rect = _apply_brush_stroke(
            edited, (1585, 1090), (1585, 1210), 90, 25, erase=True
        )
        affected = feather.update_region(edited, changed_rect)
        ax, ay, aw, ah = affected
        roi_after = feather.apply_region(edited, 100, affected)
        full_after = feather.apply(edited, 100)

        # Bit-exact equivalence between incremental update and full apply
        np.testing.assert_array_equal(roi_after, full_after[ay : ay + ah, ax : ax + aw])
        # Smooth horizontal gradient (no abrupt step along row 1150)
        profile = full_after[1150, 1480:1720].astype(int)
        max_step = int(np.max(np.abs(np.diff(profile))))
        self.assertLessEqual(max_step, 20, f"Jagged contour step={max_step}")
        # Erasing monotonically decreased/preserved opacity everywhere in ROI
        np.testing.assert_array_less(
            full_after[1020:1260, 1480:1720].astype(int),
            before_roi.astype(int) + 1,
        )


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class AsyncRecoveryWriterTests(unittest.TestCase):
    """Stage 1.1: immutable snapshot capture, coalescing, flush on shutdown."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_capture_snapshot_input_is_isolated_from_later_mutations(self):
        img = _make_solid_image(120, 120, QColor(40, 80, 120))
        mask_arr = np.full((120, 120), 255, dtype=np.uint8)
        layer = PhotoLayer(
            img,
            name="Photo",
            layer_id="working-image",
            mask=_make_mask_image(mask_arr),
        )
        doc = PhotoDocument(
            original_image=img,
            canvas_size=QSize(120, 120),
            layers=[layer],
            composition_rect=QRectF(0, 0, 120, 120),
        )
        snap_in = recovery.capture_snapshot_input(doc, active_layer="working-image")

        # Mutate live layer mask & metadata after capture
        doc.replace_layer_mask_region(
            "working-image", QRect(0, 0, 60, 60), np.zeros((60, 60), dtype=np.uint8)
        )
        doc.metadata["mutated"] = True

        with tempfile.TemporaryDirectory() as tmp:
            payload = recovery.serialize_snapshot_input(snap_in)
            recovery.write_snapshot(Path(tmp), payload)
            raw_payload = recovery.read_snapshot(Path(tmp))
            loaded = recovery.decode_snapshot(raw_payload)

        self.assertIsNotNone(loaded)
        self.assertNotIn("mutated", loaded.metadata)
        restored_mask = _qimage_to_gray(loaded.layers[0]["mask"])
        self.assertTrue(np.all(restored_mask == 255))

    def test_background_writer_coalesces_and_flushes_latest(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            writer = recovery.BackgroundSnapshotWriter()
            written_tags = []
            lock = threading.Lock()

            def _on_written(tag):
                with lock:
                    written_tags.append(tag)

            for i in range(12):
                img = _make_solid_image(64, 64, QColor(i * 15, 50, 100))
                doc = PhotoDocument(
                    original_image=img,
                    canvas_size=QSize(64, 64),
                    layers=[PhotoLayer(img, name="Photo", layer_id="working-image")],
                    composition_rect=QRectF(0, 0, 64, 64),
                    metadata={"seq": i},
                )
                snap = recovery.capture_snapshot_input(doc, active_layer="working-image")
                writer.submit(
                    target,
                    snap,
                    on_done=lambda _g, s=i: _on_written(s),
                )

            self.assertTrue(writer.flush(timeout=15.0))
            writer.shutdown(timeout=15.0)
            raw_payload = recovery.read_snapshot(target)
            loaded = recovery.decode_snapshot(raw_payload)

        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.metadata.get("seq"), 11)
        self.assertEqual(raw_payload.get("version"), recovery.FORMAT_VERSION)


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class WorkflowP0RegressionTests(unittest.TestCase):
    """End-to-end UI tests for Stage 1.2/1.3, Stage 2, and Stage 3.1/3.3."""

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

    def tearDown(self):
        self.fixture.tearDown()

    def _wait_for_brush_idle(self, timeout_ms: int = 5000):
        deadline = time.monotonic() + timeout_ms / 1000.0
        while time.monotonic() < deadline:
            self.app.processEvents()
            if not self.window._brush_work_pending():
                return
            loop = QEventLoop()
            QTimer.singleShot(10, loop.quit)
            loop.exec()
        self.fail("Timed out waiting for background brush worker to finish")

    def _setup_masked_photo(self, border: int = 0, color: QColor = QColor(20, 120, 220)):
        self.fixture.lock_synthetic_photo(large=True)
        doc = self.window.photo_document
        self.window.background_source_pixmap = QPixmap.fromImage(
            doc.get_layer("working-image").image
        )
        mask = np.zeros((400, 400), dtype=np.uint8)
        mask[:, 200:] = 255
        if self.window.background_protected_mask is not None:
            mask = np.maximum(mask, self.window.background_protected_mask)
        self.window._set_background_mask_edit(mask)
        self.window.background_border_slider.setValue(border)
        self.window.set_background_replacement_color(color)
        self.app.processEvents()
        return mask

    def _apply_stroke(self, mode: str, softness: int, points):
        brush_type = "paint" if mode == "paint" else "erase"
        prev = None
        for pt in points:
            self.window.queue_background_brush(prev, pt, brush_type, 30, softness)
            prev = pt
        self.window.finish_background_brush()
        self._wait_for_brush_idle()

    def test_stage1_2_unlock_and_lock_avoid_redundant_markup_renders(self):
        self.fixture.lock_synthetic_photo(large=False)
        calls = 0
        orig = self.window._render_markup_pixmap

        def _counting(*args, **kwargs):
            nonlocal calls
            calls += 1
            return orig(*args, **kwargs)

        with patch.object(self.window, "_render_markup_pixmap", side_effect=_counting):
            self.window.unlock_composition()
            self.assertLessEqual(
                calls,
                1,
                f"unlock_composition rendered markup {calls} times (expected <= 1)",
            )
            calls_after_unlock = calls
            self.window.lock_composition()
            self.assertEqual(
                calls,
                calls_after_unlock,
                "lock_composition unnecessarily re-rendered unchanged markup",
            )

    def test_stage1_3_local_brush_undo_redo_skips_full_feather_apply(self):
        initial = self._setup_masked_photo(border=80)
        self._apply_stroke("erase", 25, [QPointF(205, 180), QPointF(205, 220)])
        after_stroke_raw = self.window.background_mask_edit.copy()
        self.assertFalse(np.array_equal(after_stroke_raw, initial))

        with patch.object(
            self.window.background_mask_feather,
            "apply",
            wraps=self.window.background_mask_feather.apply,
        ) as apply_spy:
            self.window.undo_background_brush()
            self._wait_for_brush_idle()
            np.testing.assert_array_equal(self.window.background_mask_edit, initial)

            self.window.undo_background_brush(redo=True)
            self._wait_for_brush_idle()
            np.testing.assert_array_equal(
                self.window.background_mask_edit, after_stroke_raw
            )
            self.assertEqual(
                apply_spy.call_count,
                0,
                "Local brush Undo/Redo should not call full-frame MaskFeather.apply",
            )

        # Layer mask still matches full MaskFeather.apply bit-for-bit
        expected_feathered = MaskFeather().apply(
            after_stroke_raw, 80, self.window.background_protected_mask
        )
        layer_mask = _qimage_to_gray(
            self.window.photo_document.get_layer("working-image").mask
        )
        np.testing.assert_array_equal(layer_mask, expected_feathered)

    def test_stage2_recovery_restore_preserves_raw_mask_and_recolors_without_rembg(self):
        raw = self._setup_masked_photo(border=60, color=QColor(10, 100, 200))
        self._apply_stroke("erase", 25, [QPointF(210, 150), QPointF(210, 190)])
        expected_raw = self.window.background_mask_edit.copy()

        self.window._write_recovery_snapshot(sync=False)
        self.assertTrue(self.window.wait_for_recovery_snapshot(timeout=15.0))
        payload = recovery.read_snapshot(Path(self.window.recovery_dir))
        self.assertIsNotNone(payload)

        # Restore into the window and verify rembg is never invoked
        with patch.object(
            self.window, "remove_background", side_effect=AssertionError("must not call remove_background")
        ):
            self.window._restore_recovery_snapshot(payload)
            self.assertIsNotNone(self.window.background_source_pixmap)
            self.assertIsNotNone(self.window.background_mask_edit)
            self.assertEqual(self.window.background_border_slider.value(), 60)
            np.testing.assert_array_equal(self.window.background_mask_edit, expected_raw)

            # Changing border back to 0 recovers exact raw mask (no double-feather)
            self.window.background_border_slider.setValue(0)
            self.window._refresh_background_border_preview()
            layer_mask_zero = _qimage_to_gray(
                self.window.photo_document.get_layer("working-image").mask
            )
            np.testing.assert_array_equal(layer_mask_zero, expected_raw)

            # Changing background color updates background-fill immediately
            new_color = QColor(240, 30, 90)
            self.window.set_background_replacement_color(new_color)
            fill_layer = self.window.photo_document.get_layer("background-fill")
            self.assertIsNotNone(fill_layer)
            px = fill_layer.image.pixelColor(5, 5)
            self.assertEqual((px.red(), px.green(), px.blue()), (240, 30, 90))

    def test_stage2_psphoto_border_zero_no_raw_mask_duplication_and_legacy_and_unmasked(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Masked photo with border == 0: no raw_mask_png duplication
            raw = self._setup_masked_photo(border=0, color=QColor(255, 255, 255))
            p_zero = Path(tmp) / "zero.psphoto"
            snap_doc, active_layer, section = self.window._project_snapshot_target(
                commit_pending=True, encode_raw_mask=True
            )
            psphoto.save_psphoto(
                p_zero,
                snap_doc,
                active_layer=active_layer,
                section=section,
            )
            payload_zero = psphoto.read_psphoto(p_zero)
            doc_zero = psphoto.build_document(payload_zero)
            opts_zero = {
                "active_layer": payload_zero.get("active_layer"),
                "section": payload_zero.get("section"),
                "source_path": payload_zero.get("source_path"),
            }
            bg_meta = doc_zero.metadata.get("background_editor", {})
            self.assertTrue(bg_meta.get("has_mask"))
            self.assertNotIn("raw_mask_png", bg_meta)
            self.assertTrue(self.window._open_restored_document(doc_zero, opts_zero))
            np.testing.assert_array_equal(self.window.background_mask_edit, raw)

            # 1b) Masked photo with border == 60: saves raw_mask_png and restores exact raw mask
            raw60 = self._setup_masked_photo(border=60, color=QColor(180, 210, 240))
            self._apply_stroke("erase", 25, [QPointF(205, 140), QPointF(205, 175)])
            expected_raw60 = self.window.background_mask_edit.copy()
            p_sixty = Path(tmp) / "sixty.psphoto"
            snap60, a60, s60 = self.window._project_snapshot_target(
                commit_pending=True, encode_raw_mask=True
            )
            psphoto.save_psphoto(p_sixty, snap60, active_layer=a60, section=s60)
            payload60 = psphoto.read_psphoto(p_sixty)
            doc60 = psphoto.build_document(payload60)
            self.assertIn("raw_mask_png", doc60.metadata.get("background_editor", {}))
            self.assertTrue(
                self.window._open_restored_document(
                    doc60, {"active_layer": a60, "section": s60}
                )
            )
            self.assertEqual(self.window.background_border_slider.value(), 60)
            np.testing.assert_array_equal(self.window.background_mask_edit, expected_raw60)

            # 1c) Processing-first (v2) photo saved to .pstudio while in Разметка mode
            p_src = Path(tmp) / "src_v2.png"
            _make_solid_image(200, 200, QColor(120, 150, 180)).save(str(p_src))
            self.window.load_photo(str(p_src))
            self.app.processEvents()
            v2_mask = np.zeros((200, 200), dtype=np.uint8)
            v2_mask[:, 100:] = 255
            self.window.background_source_pixmap = QPixmap.fromImage(
                self.window.photo_document.get_layer("working-image").image
            )
            self.window._set_background_mask_edit(v2_mask)
            self.window.background_border_slider.setValue(60)
            self.window.set_background_replacement_color(QColor(180, 210, 240))
            self.app.processEvents()
            self.window.change_mode("markup")
            self.app.processEvents()
            snap_m, am, sm = self.window._project_snapshot_target(
                commit_pending=True, encode_raw_mask=True
            )
            bg_meta_m = snap_m.metadata.get("background_editor", {})
            self.assertEqual(bg_meta_m.get("border"), 60)
            self.assertIn("raw_mask_png", bg_meta_m)
            p_markup = Path(tmp) / "markup60.pstudio"
            recovery.save_project(p_markup, snap_m, active_layer=am, section=sm)
            import json
            raw_ps = json.loads(p_markup.read_text(encoding="utf-8"))
            self.window._restore_recovery_snapshot(raw_ps)
            self.assertEqual(self.window.background_border_slider.value(), 60)
            np.testing.assert_array_equal(self.window.background_mask_edit, v2_mask)

            # 2) Legacy project without background_editor metadata: border resets to 0
            doc_legacy = psphoto.build_document(payload_zero)
            doc_legacy.metadata.pop("background_editor", None)
            self.window.background_border_slider.setValue(75)
            self.assertTrue(self.window._open_restored_document(doc_legacy, opts_zero))
            self.assertEqual(self.window.background_border_slider.value(), 0)
            self.window.set_background_replacement_color(QColor(15, 190, 45))
            px = self.window.photo_document.get_layer("background-fill").image.pixelColor(5, 5)
            self.assertEqual((px.red(), px.green(), px.blue()), (15, 190, 45))

            # 3) Direct background-fill recolor even without background_mask_edit
            self.window.background_mask_edit = None
            self.window.background_source_pixmap = None
            self.window.set_background_replacement_color(QColor(99, 88, 77))
            px2 = self.window.photo_document.get_layer("background-fill").image.pixelColor(5, 5)
            self.assertEqual((px2.red(), px2.green(), px2.blue()), (99, 88, 77))

            # 4) Unmasked photo: creates NO fake mask on restore
            self.fixture.lock_synthetic_photo(large=False)
            self.window.background_mask_edit = None
            self.window.background_source_pixmap = None
            p_plain = Path(tmp) / "plain.psphoto"
            plain_doc, a_l, sec = self.window._project_snapshot_target(
                commit_pending=True, encode_raw_mask=True
            )
            psphoto.save_psphoto(p_plain, plain_doc, active_layer=a_l, section=sec)
            payload_plain = psphoto.read_psphoto(p_plain)
            doc_plain = psphoto.build_document(payload_plain)
            with patch.object(
                self.window, "remove_background", side_effect=AssertionError("must not call remove_background")
            ):
                self.assertTrue(
                    self.window._open_restored_document(
                        doc_plain, {"active_layer": a_l, "section": sec}
                    )
                )
            self.assertIsNone(self.window.background_mask_edit)

    def test_stage3_hard_soft_brushes_border_changes_and_multistep_undo_redo(self):
        raw0 = self._setup_masked_photo(border=0)

        # Hard erase at border=0
        self._apply_stroke("erase", 0, [QPointF(220, 100), QPointF(220, 130)])
        raw1 = self.window.background_mask_edit.copy()

        # Change border -> 50 -> 100: raw mask must NOT be modified
        self.window.background_border_slider.setValue(50)
        self.window._refresh_background_border_preview()
        np.testing.assert_array_equal(self.window.background_mask_edit, raw1)
        self.window.background_border_slider.setValue(100)
        self.window._refresh_background_border_preview()
        np.testing.assert_array_equal(self.window.background_mask_edit, raw1)

        # Soft erase (25%) at border=100
        self._apply_stroke("erase", 25, [QPointF(200, 200), QPointF(200, 240)])
        raw2 = self.window.background_mask_edit.copy()

        # Soft paint (80%) at border=100
        self._apply_stroke("paint", 80, [QPointF(190, 280), QPointF(190, 310)])
        raw3 = self.window.background_mask_edit.copy()

        # Undo 2 steps at border=100 -> raw1
        self.window.undo_background_brush()
        self._wait_for_brush_idle()
        np.testing.assert_array_equal(self.window.background_mask_edit, raw2)
        self.window.undo_background_brush()
        self._wait_for_brush_idle()
        np.testing.assert_array_equal(self.window.background_mask_edit, raw1)

        # Redo both brush actions first. A later border change is itself a new
        # history item and must not silently preserve a discarded redo branch.
        self.window.undo_background_brush(redo=True)
        self._wait_for_brush_idle()
        np.testing.assert_array_equal(self.window.background_mask_edit, raw2)
        self.window.undo_background_brush(redo=True)
        self._wait_for_brush_idle()
        np.testing.assert_array_equal(self.window.background_mask_edit, raw3)

        # Change border to 40% -> one undoable history action.
        self.window.background_border_slider.setValue(40)
        self.window._refresh_background_border_preview()
        expected_40 = MaskFeather().apply(raw3, 40, self.window.background_protected_mask)
        actual_40 = _qimage_to_gray(
            self.window.photo_document.get_layer("working-image").mask
        )
        np.testing.assert_array_equal(actual_40, expected_40)

        # Drop border to 0% -> exact raw3. Undo must first reverse both border
        # settings, then the two brush strokes, then the initial hard erase.
        self.window.background_border_slider.setValue(0)
        self.window._refresh_background_border_preview()
        np.testing.assert_array_equal(
            _qimage_to_gray(self.window.photo_document.get_layer("working-image").mask),
            raw3,
        )
        for _ in range(2):
            self.window.undo_background_brush()
            self._wait_for_brush_idle()
            np.testing.assert_array_equal(self.window.background_mask_edit, raw3)
        for expected in (raw2, raw1):
            self.window.undo_background_brush()
            self._wait_for_brush_idle()
            np.testing.assert_array_equal(self.window.background_mask_edit, expected)
        for _ in range(2):
            self.window.undo_background_brush()
            self._wait_for_brush_idle()
            np.testing.assert_array_equal(self.window.background_mask_edit, raw1)
        self.window.undo_background_brush()
        self._wait_for_brush_idle()
        np.testing.assert_array_equal(self.window.background_mask_edit, raw0)

    def test_stage3_external_layer_mask_edit_does_not_pollute_untouched_raw_edges(self):
        self._setup_masked_photo(border=100)
        # Perform one brush stroke far away so the layer mask is active/tracked
        self._apply_stroke("erase", 0, [QPointF(350, 350), QPointF(360, 350)])
        raw = self.window.background_mask_edit.copy()
        # Ensure feathered edge genuinely differs from hard raw edge at x=199/200
        self.assertFalse(np.array_equal(self.window.background_feathered_mask, raw))

        # Simulate external eraser mutating only a 10x10 patch at (300, 100)
        self.window.photo_document.replace_layer_mask_region(
            "working-image",
            QRect(300, 100, 10, 10),
            np.zeros((10, 10), dtype=np.uint8),
        )
        self.window._sync_editor_after_history()

        # The erased patch updated in raw mask
        self.assertTrue(np.all(self.window.background_mask_edit[100:110, 300:310] == 0))
        # Untouched boundary around x=200 remained crisp hard raw 0/255 (NOT feathered!)
        np.testing.assert_array_equal(
            self.window.background_mask_edit[:200, 195:205],
            raw[:200, 195:205],
        )


if __name__ == "__main__":
    unittest.main()
