"""Synthetic end-to-end brush/undo benchmark; emits one JSON result.

Run from the repository root after installing requirements, for example:
    python benchmarks/brush_latency.py --width 5472 --height 3648 \
        --size 200 --softness 100 --border 50 --mode paint --history

By default Qt runs offscreen, matching automated tests. Set QT_QPA_PLATFORM to
another installed Qt platform (for example 'windows') to exercise that backend.
--raw-size is only for comparisons with old versions whose slider value was a
source-pixel diameter; the displayed cursor then intentionally uses the new UI
geometry while the job receives the specified raw source-pixel diameter.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

try:
    import resource
except ImportError:  # Windows does not expose resource.ru_maxrss.
    resource = None

import numpy as np
import test_photo_export_ui as fixture
from PySide6.QtCore import QEventLoop, QPoint, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


def timed(samples, function):
    def invoke(*args, **kwargs):
        start = time.perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            samples.append((time.perf_counter() - start) * 1000)
    return invoke


def summary(gaps):
    return {"heartbeat_max_ms": max(gaps, default=0.0),
            "heartbeat_over_100_ms": sum(gap > 100 for gap in gaps)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--height", type=int, required=True)
    parser.add_argument("--size", type=int, default=30)
    parser.add_argument("--softness", type=int, default=50)
    parser.add_argument("--border", type=int, default=0)
    parser.add_argument("--mode", choices=("paint", "erase"), default="paint")
    parser.add_argument("--moves", type=int, default=8)
    parser.add_argument("--step", type=int, default=2, help="logical pixels between mouse moves")
    parser.add_argument("--raw-size", action="store_true")
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args()
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    environment = fixture.ExportUiTests("runTest")
    environment.app = app
    environment.setUp()
    window = environment.window
    try:
        window.show()
        app.processEvents()
        image = QImage(args.width, args.height, QImage.Format.Format_RGBA8888)
        image.fill(QColor(70, 120, 180))
        pixmap = QPixmap.fromImage(image)
        del image
        window.original_pixmap = pixmap.copy()
        window.current_pixmap = pixmap
        window.current_photo_path = None
        window.photo_view.set_photo(pixmap)
        window.photo_view.crop_rect = QRectF(0, 0, args.width, args.height)
        window.lock_composition()
        app.processEvents()
        window.background_source_pixmap = QPixmap.fromImage(
            window.photo_document.get_layer("working-image").image
        )
        window.background_replacement_color = QColor("white")
        mask = np.zeros((args.height, args.width), np.uint8)
        mask[:, args.width // 2:] = 255
        np.maximum(mask, window.background_protected_mask, out=mask)
        window._set_background_mask_edit(mask)
        window.background_border_slider.blockSignals(True)
        window.background_border_slider.setValue(args.border)
        window.background_border_slider.blockSignals(False)
        window._refresh_background_border_preview()
        window.background_border_preview_timer.stop()
        window.background_brush_size_slider.setValue(args.size)
        window.background_brush_softness_slider.setValue(args.softness)
        view = window.photo_view
        button = window.background_paint_button if args.mode == "paint" else window.background_erase_button
        button.click()
        app.processEvents()  # warm the outline, as in the baseline measurement

        diameters = []
        queue = window.queue_background_brush

        def record_segment(start, end, mode, diameter, softness):
            if args.raw_size:
                diameter = args.size
            diameters.append(diameter)
            queue(start, end, mode, diameter, softness)

        view.background_brush_callback = record_segment
        footprint_times, apply_times = [], []
        old_footprint = fixture.studio.brush_footprint
        fixture.studio.brush_footprint = timed(footprint_times, old_footprint)
        apply_name = ("_apply_background_brush_patch" if hasattr(window, "_apply_background_brush_patch")
                      else "_apply_background_brush_footprint")
        setattr(window, apply_name, timed(apply_times, getattr(window, apply_name)))
        point = view.image_rect.center().toPoint()
        loop = QEventLoop()
        moves, ticks = [], []
        index, released = [0], [False]
        started = time.perf_counter()
        heartbeat = QTimer()
        heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
        heartbeat.setInterval(16)
        heartbeat.timeout.connect(lambda: ticks.append((time.perf_counter() - started) * 1000))
        heartbeat.start()

        def feed():
            number = index[0]
            begin = time.perf_counter()
            if number == 0:
                QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
            elif number <= args.moves:
                QTest.mouseMove(view, point + QPoint(number * args.step, number * args.step))
            else:
                QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                                   point + QPoint(args.moves * args.step, args.moves * args.step))
                released[0] = True
            moves.append({"n": number, "at_ms": (time.perf_counter() - started) * 1000,
                          "duration_ms": (time.perf_counter() - begin) * 1000})
            index[0] += 1
            if not released[0]:
                QTimer.singleShot(10, feed)

        timed_out = [False]

        def check_finished():
            if released[0] and not window._brush_work_pending():
                loop.quit()
            elif time.perf_counter() - started > 90:
                timed_out[0] = True
                loop.quit()

        poller = QTimer()
        poller.setInterval(5)
        poller.timeout.connect(check_finished)
        poller.start()
        QTimer.singleShot(0, feed)
        loop.exec()
        elapsed = (time.perf_counter() - started) * 1000
        poller.stop()
        heartbeat.stop()
        if timed_out[0] or not released[0] or window._brush_work_pending():
            raise RuntimeError("Brush queue did not finish within 90 seconds")
        gaps = [b - a for a, b in zip([0.0] + ticks, ticks)]
        result = {
            "image": [args.width, args.height], "view": [view.width(), view.height()],
            "image_rect": [view.image_rect.width(), view.image_rect.height()],
            "size": args.size, "softness": args.softness, "border": args.border,
            "mode": args.mode, "raw_source_size": args.raw_size,
            "source_diameters": sorted(set(diameters)), "moves_requested": args.moves,
            "step_logical_px": args.step,
            "segments_computed": len(footprint_times), "elapsed_ms": elapsed,
            "feed": moves, "brush_footprint_ms": list(footprint_times),
            "gui_apply_ms": list(apply_times), **summary(gaps),
        }

        if args.history:
            after = window.background_mask_edit.copy()
            for redo in (False, True):
                history_ticks = []
                history_start = time.perf_counter()
                previous_apply_count = len(apply_times)
                history_loop = QEventLoop()
                clock = QTimer()
                clock.setTimerType(Qt.TimerType.PreciseTimer)
                clock.setInterval(16)
                clock.timeout.connect(lambda: history_ticks.append((time.perf_counter() - history_start) * 1000))
                clock.start()
                window.undo_background_brush(redo=redo)
                check = QTimer()
                check.setInterval(5)

                def history_finished():
                    if not window._brush_work_pending() or time.perf_counter() - history_start > 90:
                        history_loop.quit()

                check.timeout.connect(history_finished)
                check.start()
                if window._brush_work_pending():
                    history_loop.exec()
                elapsed_history = (time.perf_counter() - history_start) * 1000
                check.stop()
                clock.stop()
                if window._brush_work_pending():
                    raise RuntimeError("History did not finish within 90 seconds")
                expected = after if redo else mask
                if not np.array_equal(window.background_mask_edit, expected):
                    raise AssertionError("History did not restore the exact full-resolution mask")
                history_gaps = [b - a for a, b in zip([0.0] + history_ticks, history_ticks)]
                result["redo" if redo else "undo"] = {
                    "elapsed_ms": elapsed_history,
                    "gui_apply_ms": apply_times[previous_apply_count:],
                    **summary(history_gaps),
                }
        if resource is not None:
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            result["peak_rss_mib"] = rss / (1024 * 1024 if sys.platform == "darwin" else 1024)
        print(json.dumps(result, indent=2))
    finally:
        if "old_footprint" in locals():
            fixture.studio.brush_footprint = old_footprint
        environment.tearDown()


if __name__ == "__main__":
    main()
