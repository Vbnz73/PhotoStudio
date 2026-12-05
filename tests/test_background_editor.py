"""Worker-owned brush patches preserve the established mask and compositor."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    import cv2
    import numpy as np
    from PySide6.QtCore import QPoint, QRect, QSize, Qt
    from PySide6.QtGui import QImage, QPainter
    from background_brush import brush_footprint
    from background_editor import BrushSession
    from mask_feather import MaskFeather
    from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer
    from test_background_brush import original_footprint
except ImportError as error:
    DEPENDENCY_ERROR = str(error)
else:
    DEPENDENCY_ERROR = None


def rgba(values):
    h, w, _ = values.shape
    return QImage(values.data, w, h, values.strides[0], QImage.Format.Format_RGBA8888).copy()


def gray(values):
    h, w = values.shape
    return QImage(values.data, w, h, values.strides[0], QImage.Format.Format_Grayscale8).copy()


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR)
class BackgroundEditorTests(unittest.TestCase):
    def test_incremental_mask_feather_and_composite_match_full_reference(self):
        rng = np.random.default_rng(51823)
        height, width = 311, 417
        source = rng.integers(0, 256, (height, width, 4), dtype=np.uint8)
        fill = rng.integers(0, 256, (height, width, 4), dtype=np.uint8)
        corner = rng.integers(0, 256, (height, width, 4), dtype=np.uint8)
        protected = np.zeros((height, width), dtype=np.uint8)
        cv2.fillPoly(protected, [np.array([[0, height - 1], [0, height - 85], [80, height - 1]])], 255)
        initial = np.zeros((height, width), np.uint8)
        initial[:, width // 2:] = 255
        initial = np.maximum(initial, protected)
        strokes = [(None, (180, 120), "paint", 30, 50),
                   ((180, 120), (220, 140), "erase", 80, 100),
                   ((0, 300), (100, 250), "erase", 130, 75),
                   (None, (416, 1), "paint", 300, 100)]
        for border in (0, 50, 100):
            ref_mask = initial.copy()
            ref_feather = MaskFeather()
            worker_feather = MaskFeather()
            feathered = ref_feather.apply(ref_mask, border, protected)
            worker_feather.apply(ref_mask, border, protected)
            layers = [PhotoLayer(rgba(fill), layer_id="background-fill"),
                      PhotoLayer(rgba(source), layer_id="working-image", mask=gray(feathered)),
                      PhotoLayer(rgba(corner), layer_id="protected-stamp-corner", mask=gray(protected), opacity=0.7)]
            doc = PhotoDocument(rgba(source), QSize(width, height), layers)
            renderer = CompositeRenderer()
            display = renderer.render(doc)
            session = BrushSession(initial, protected, worker_feather, border, doc)
            for i, (start, end, mode, size, softness) in enumerate(strokes):
                full = original_footprint((height, width), start, end, size, softness)
                full[protected > 0] = 0
                ref_mask = (np.maximum(ref_mask, full) if mode == "paint"
                            else np.minimum(ref_mask, 255 - full))
                ref_mask = np.maximum(ref_mask, protected)
                x, y, bw, bh = cv2.boundingRect(full)
                if bw and bh and ref_feather.ready:
                    ref_feather.update_region(ref_mask, (x, y, bw, bh), protected)
                else:
                    ref_feather.reset()
                feathered = ref_feather.apply(ref_mask, border, protected)
                patch = session.apply(brush_footprint((height, width), start, end, size, softness), mode, 1)
                if patch is not None:
                    x, y, pw, ph = patch["rect"]
                    painter = QPainter(display)
                    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                    painter.drawImage(QPoint(x, y), patch["image"])
                    painter.end()
                    doc.replace_layer_mask_region("working-image", QRect(x, y, pw, ph), patch["feathered"])
                with self.subTest(border=border, stroke=i):
                    np.testing.assert_array_equal(session.mask, ref_mask)
                    self.assertEqual(doc.get_layer("working-image").mask, gray(feathered))
                    self.assertEqual(display, renderer.render(doc))
            final_mask = session.mask.copy()
            tiles = session.finish_stroke(1)
            self.assertTrue(tiles)
            session.restore(tiles, redo=False)
            np.testing.assert_array_equal(session.mask, initial)
            session.restore(tiles, redo=True)
            np.testing.assert_array_equal(session.mask, final_mask)

    def test_streamed_undo_redo_tiles_recompose_exactly_with_feather(self):
        rng = np.random.default_rng(77231)
        height, width = 1050, 1300
        source = rng.integers(0, 256, (height, width, 4), dtype=np.uint8)
        fill = rng.integers(0, 256, (height, width, 4), dtype=np.uint8)
        protected = np.zeros((height, width), np.uint8)
        protected[-90:, :90] = 255
        initial = np.zeros((height, width), np.uint8)
        initial[:, width // 2:] = 255
        initial = np.maximum(initial, protected)
        feather = MaskFeather()
        initial_feather = feather.apply(initial, 80, protected)
        doc = PhotoDocument(rgba(source), QSize(width, height), [
            PhotoLayer(rgba(fill), layer_id="background-fill"),
            PhotoLayer(rgba(source), layer_id="working-image", mask=gray(initial_feather)),
        ])
        renderer = CompositeRenderer()
        display = renderer.render(doc)
        session = BrushSession(initial, protected, feather, 80, doc)

        def commit(patch):
            x, y, w, h = patch["rect"]
            painter = QPainter(display)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.drawImage(QPoint(x, y), patch["image"])
            painter.end()
            doc.replace_layer_mask_region("working-image", QRect(x, y, w, h), patch["feathered"])

        for point, mode in (((120, 120), "paint"), ((620, 510), "paint"),
                            ((1100, 800), "erase")):
            patch = session.apply(brush_footprint((height, width), None, point, 100, 50), mode, 7)
            if patch is not None:
                commit(patch)
        edited = session.mask.copy()
        tiles = session.finish_stroke(7)
        self.assertGreater(len(tiles), 2)
        for redo, expected in ((False, initial), (True, edited)):
            patches = []
            session.restore(tiles, redo=redo, emit=patches.append)
            self.assertGreater(len(patches), 1)
            for patch in patches:
                commit(patch)
            np.testing.assert_array_equal(session.mask, expected)
            fresh = MaskFeather().apply(expected, 80, protected)
            self.assertEqual(doc.get_layer("working-image").mask, gray(fresh))
            self.assertEqual(display, renderer.render(doc))

    def test_protected_pixels_are_normalized_even_outside_brush(self):
        shape = (50, 70)
        source = np.zeros((*shape, 4), np.uint8)
        source[:, :, 3] = 255
        protected = np.zeros(shape, np.uint8)
        protected[-8:, :8] = 255
        mask = np.zeros(shape, np.uint8)
        doc = PhotoDocument(rgba(source), QSize(shape[1], shape[0]), [
            PhotoLayer(rgba(source), layer_id="working-image", mask=gray(mask)),
        ])
        session = BrushSession(mask, protected, MaskFeather(), 0, doc)
        patch = session.apply(brush_footprint(shape, None, (60, 10), 10, 0), "paint", 4)
        self.assertIsNotNone(patch)
        self.assertTrue(np.all(session.mask[protected > 0] == 255))
        tiles = session.finish_stroke(4)
        session.restore(tiles, redo=False)
        np.testing.assert_array_equal(session.mask, mask)
