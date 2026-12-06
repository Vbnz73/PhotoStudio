"""Regression tests for Stage 5 (P2): JPEG default filter, locked overlay, markup layout."""

import os
import sys
import tempfile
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
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication, QFileDialog
    import photo_export


def _has_cyan_overlay(image: QImage) -> bool:
    """Detect presence of the dashed cyan layer selection box (0, 190, 255)."""
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    import numpy as np

    h, w = rgba.height(), rgba.width()
    arr = np.frombuffer(
        rgba.constBits(), dtype=np.uint8, count=rgba.sizeInBytes()
    ).reshape(h, rgba.bytesPerLine())[:, : w * 4].reshape(h, w, 4)
    cyan = (arr[:, :, 0] < 40) & (arr[:, :, 1] > 150) & (arr[:, :, 2] > 210)
    return bool(np.any(cyan))


@unittest.skipIf(fixtures.DEPENDENCY_ERROR is not None, fixtures.DEPENDENCY_ERROR)
class Stage5UiFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.fixture = fixtures.ExportUiTests("runTest")
        self.fixture.app = self.app
        self.fixture.setUp()
        self.window = self.fixture.window
        self.window.resize(1280, 760)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()

    def test_5_1_export_composition_lists_jpeg_first_and_default_keeps_png(self):
        self.fixture.lock_synthetic_photo(large=False)
        studio = fixtures.studio
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out_default"
            with patch.object(
                studio, "ExportOptionsDialog"
            ) as dlg_cls, patch.object(
                QFileDialog, "getSaveFileName", return_value=("", "")
            ) as save_mock:
                dlg = dlg_cls.return_value
                dlg.exec.return_value = studio.QDialog.DialogCode.Accepted
                dlg.selected_size.return_value = photo_export.ExportSize(
                    width_px=413, height_px=531, dpi=300, dots_per_meter=11811
                )
                self.window.export_composition()
            save_mock.assert_called_once()
            filter_str = save_mock.call_args.args[3]
            initial_filter = save_mock.call_args.args[4]
            filters = filter_str.split(";;")
            self.assertEqual(filters[0], studio.EXPORT_JPEG_FILTER)
            self.assertIn(studio.EXPORT_PNG_FILTER, filters)
            self.assertEqual(initial_filter, studio.EXPORT_JPEG_FILTER)

            # Saving without explicit extension and empty selected filter defaults to JPEG
            with patch.object(
                studio, "ExportOptionsDialog"
            ) as dlg_cls, patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(out), "")
            ):
                dlg = dlg_cls.return_value
                dlg.exec.return_value = studio.QDialog.DialogCode.Accepted
                dlg.selected_size.return_value = photo_export.ExportSize(
                    width_px=413, height_px=531, dpi=300, dots_per_meter=11811
                )
                self.window.export_composition()
            self.assertTrue(out.with_suffix(".jpg").exists())

    def test_5_1_save_print_sheet_lists_jpeg_first_and_default_keeps_png(self):
        self.fixture.lock_synthetic_photo(large=False)
        studio = fixtures.studio
        doc = self.window.photo_document
        fmt = doc.metadata.get("export_format") or self.window.format_combo.currentData()
        size = photo_export.ExportSize(
            width_px=413, height_px=531, dpi=300, dots_per_meter=11811
        )
        sig = self.window._print_source_signature(doc, size.dpi)
        self.window._set_print_photo(doc, size, sig, fmt, replace_pending=True)
        self.app.processEvents()

        with patch.object(
            QFileDialog, "getSaveFileName", return_value=("", "")
        ) as save_mock:
            self.window.save_print_sheet()
        save_mock.assert_called_once()
        filter_str = save_mock.call_args.args[3]
        initial_filter = save_mock.call_args.args[4]
        filters = filter_str.split(";;")
        self.assertEqual(filters[0], studio.EXPORT_JPEG_FILTER)
        self.assertIn(studio.EXPORT_PNG_FILTER, filters)
        self.assertEqual(initial_filter, studio.EXPORT_JPEG_FILTER)

    def test_5_2_cyan_layer_overlay_hidden_on_locked_markup_shown_in_processing_hidden_during_brush(self):
        self.fixture.lock_synthetic_photo(large=False)
        view = self.window.photo_view
        view.resize(420, 420)
        self.app.processEvents()

        def _render_overlay() -> QImage:
            canvas = QImage(view.size(), QImage.Format.Format_ARGB32_Premultiplied)
            canvas.fill(QColor(0, 0, 0, 0))
            painter = QPainter(canvas)
            try:
                if view.layer_overlay_provider is not None:
                    view.layer_overlay_provider(painter)
            finally:
                painter.end()
            return canvas

        # 1) Locked composition in Разметка mode -> cyan frame HIDDEN
        self.assertTrue(view.composition_locked)
        self.assertEqual(self.window.mode_combo.currentText(), "Разметка")
        self.assertFalse(view.layer_overlay_visible)
        self.assertFalse(_has_cyan_overlay(_render_overlay()))

        # 2) Switch to Обработка mode -> cyan frame SHOWN
        self.window.change_mode("processing")
        self.app.processEvents()
        self.assertTrue(view.layer_overlay_visible)
        self.assertTrue(_has_cyan_overlay(_render_overlay()))

        # 3) Active brush in Обработка mode -> cyan frame intentionally HIDDEN
        view.background_brush_enabled = True
        self.assertFalse(_has_cyan_overlay(_render_overlay()))
        view.background_brush_enabled = False

    def test_5_3_markup_margin_labels_and_apply_button_not_clipped_in_narrow_dock(self):
        w = self.window
        w.markup_dock.show()
        w.markup_group.resize(360, 320)
        w.markup_group.layout().activate()
        self.app.processEvents()

        group_rect = w.markup_group.contentsRect()
        btn_geo = w.apply_margins_button.geometry()
        # Apply button is fully inside markup_group and at least as wide as its sizeHint
        self.assertGreaterEqual(
            btn_geo.width(), w.apply_margins_button.sizeHint().width()
        )
        self.assertLessEqual(btn_geo.right(), group_rect.right() + 1)

        # Full labels shown unclipped
        for lbl in (
            w.top_margin_label,
            w.bottom_margin_label,
            w.head_size_label,
            w.face_size_label,
        ):
            self.assertGreaterEqual(lbl.width(), lbl.sizeHint().width())

        # Spinboxes stay compact while preserving full 0..999999.9 range
        for spin in (
            w.top_margin_input,
            w.bottom_margin_input,
            w.head_size_input,
            w.face_size_input,
        ):
            self.assertEqual(spin.minimum(), 0.0)
            self.assertEqual(spin.maximum(), 999999.9)
            self.assertLessEqual(spin.width(), 90)


if __name__ == "__main__":
    unittest.main()
