"""Regressions for cached previews, compositing and incremental warping."""
import os
import unittest
from copy import deepcopy
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication
from develop_engine import rgba_to_qimage, qimage_to_rgba
from photo_document import PhotoDocument, PhotoLayer, CompositeRenderer
from processing_controller import ProcessingController
from markup_view import MarkupView
from warp_engine import WarpEngine
import gegl_warp_backend as gegl_backend


def image():
    y, x = np.mgrid[:64, :64]
    a = np.empty((64, 64, 4), dtype=np.uint8)
    a[:, :, 0] = x * 4
    a[:, :, 1] = y * 4
    a[:, :, 2] = 25
    a[:, :, 3] = 255
    return rgba_to_qimage(a)


class OptimizationsRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_markup_import_and_schedule(self):
        view = MarkupView()
        view._schedule_repaint()
        view.close()

    def test_preview_document_and_layer_changes(self):
        img = image()
        doc = PhotoDocument.from_working_copy(img, img)
        c = ProcessingController()
        seen = []
        c.preview_changed.connect(lambda frame: seen.append(frame.copy()))
        with patch.object(c.renderer(), 'render', wraps=c.renderer().render) as render:
            c.set_document(doc)
            self.assertEqual(render.call_count, 1)
            c._emit_preview()
            self.assertEqual(render.call_count, 1)
            old = seen[-1].pixelColor(10, 10)
            doc.set_layer_opacity('working-image', 0.5)
            c._emit_preview()
            self.assertNotEqual(old.alpha(), seen[-1].pixelColor(10, 10).alpha())
            count = render.call_count
            c._emit_preview()
            self.assertEqual(render.call_count, count)
            c.set_develop_param('brightness', 35)
            self.assertNotEqual(seen[-1].pixelColor(20, 20), old)
            doc.add_layer(PhotoLayer(img, layer_id='other'))
            c.set_active_layer('other')
            self.assertEqual(c.active_layer(), 'other')
            c._emit_preview()
            count = render.call_count
            c._emit_preview()
            self.assertEqual(count, render.call_count)
        c.shutdown_preview_worker()

    def test_sequential_gegl_warp_is_deterministic_and_protected(self):
        available, detail = gegl_backend.availability()
        if not available:
            self.skipTest("GEGL ABI v2 runtime unavailable: " + detail)
        src = image()
        a = {"points": [[10, 25], [24, 25]], "radius": 9, "strength": 8}
        b = {"points": [[20, 25], [36, 25]], "radius": 9, "strength": 7}
        protection = [dict(x=25, y=25, radius=4)]
        first = {'strokes': [a], 'protection': protection}
        one = WarpEngine.apply(src, first)
        both = {'strokes': [a, b], 'protection': protection}
        two = WarpEngine.apply(src, both)
        self.assertFalse(np.array_equal(qimage_to_rgba(one), qimage_to_rgba(two)))
        self.assertTrue(np.array_equal(qimage_to_rgba(two)[25,25], qimage_to_rgba(src)[25,25]))
        variants = [both, {'strokes': [b, a], 'protection': protection},
                    {'strokes': [dict(a, strength=3), b], 'protection': protection},
                    first, {'strokes': [a, b], 'protection': []}, both]
        for recipe in variants:
            first_render = qimage_to_rgba(WarpEngine.apply(src, recipe))
            repeated_render = qimage_to_rgba(WarpEngine.apply(src, deepcopy(recipe)))
            np.testing.assert_array_equal(first_render, repeated_render)

    def test_getter_and_composite_color(self):
        img = image()
        doc = PhotoDocument.from_working_copy(img, img)
        external = doc.get_layer('working-image').image
        external.fill(QColor('red'))
        self.assertNotEqual(external.pixelColor(1, 1), doc.get_layer('working-image').image.pixelColor(1, 1))
        self.assertEqual(CompositeRenderer().render(doc).pixelColor(10, 15), img.pixelColor(10, 15))
