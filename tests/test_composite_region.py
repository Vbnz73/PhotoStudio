"""Exact unscaled partial compositing versus the established full renderer."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QRect, QSize
    from PySide6.QtGui import QImage
    from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer
except ImportError as error:
    DEPENDENCY_ERROR = str(error)
else:
    DEPENDENCY_ERROR = None


def rgba_image(values):
    h, w, _ = values.shape
    return QImage(values.data, w, h, values.strides[0], QImage.Format.Format_RGBA8888).copy()


def gray_image(values):
    h, w = values.shape
    return QImage(values.data, w, h, values.strides[0], QImage.Format.Format_Grayscale8).copy()


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR)
class CompositeRegionTests(unittest.TestCase):
    def test_region_crop_before_format_conversion_matches_full_rgb32_source(self):
        width, height = 47, 59
        source = QImage(width, height, QImage.Format.Format_RGB32)
        source.fill(0xFF3769A2)
        mask_values = np.random.default_rng(1701).integers(
            0, 256, (height, width), dtype=np.uint8
        )
        mask = gray_image(mask_values)
        layer = PhotoLayer(source, layer_id="working-image", mask=mask)
        original = rgba_image(np.zeros((height, width, 4), dtype=np.uint8))
        document = PhotoDocument(original, QSize(width, height), [layer])
        renderer = CompositeRenderer()
        reference = renderer.render(document)
        for rect in (
            QRect(0, 0, width, height),
            QRect(0, 0, 1, 1),
            QRect(width - 1, height - 1, 1, 1),
            QRect(11, 13, 17, 19),
        ):
            with self.subTest(rect=rect):
                self.assertEqual(
                    renderer.render_region(document, rect), reference.copy(rect)
                )

    def test_regions_match_full_composite_with_alpha_masks_and_opacity(self):
        rng = np.random.default_rng(685742)
        renderer = CompositeRenderer()
        for height, width in ((1, 1), (5, 7), (47, 59), (313, 401)):
            layers = []
            for number, opacity in enumerate((1.0, 0.63, 0.0, 0.31)):
                rgba = rng.integers(0, 256, (height, width, 4), dtype=np.uint8)
                mask = rng.integers(0, 256, (height, width), dtype=np.uint8)
                layers.append(PhotoLayer(rgba_image(rgba), layer_id=str(number),
                                         mask=gray_image(mask), opacity=opacity,
                                         visible=(number != 2)))
            document = PhotoDocument(rgba_image(rng.integers(0, 256, (height, width, 4), dtype=np.uint8)),
                                     QSize(width, height), layers)
            reference = renderer.render(document)
            rects = [QRect(0, 0, width, height), QRect(0, 0, 1, 1),
                     QRect(width - 1, height - 1, 1, 1),
                     QRect(width // 3, height // 3, max(1, width // 2), max(1, height // 2))]
            for rect in rects:
                with self.subTest(canvas=(width, height), rect=rect):
                    self.assertEqual(renderer.render_region(document, rect), reference.copy(rect))
