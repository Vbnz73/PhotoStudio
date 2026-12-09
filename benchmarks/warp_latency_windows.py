"""Windows-only, low-overhead end-to-end liquify benchmark.

The parent process runs each (image size, gesture, repeat, diagnostics mode)
case in a fresh child process. A fresh process makes Windows peak Working Set
and peak Private Bytes meaningful per run. Only diagnostic mode installs the
in-memory timing hooks and 50 ms memory sampler; the paired control executes
exactly the same mouse schedule without those hooks.

Run from the repository root:
    python benchmarks/warp_latency_windows.py \\
        --large-image C:/photos/large.jpg \\
        --small-image C:/photos/small.jpg \\
        --output warp-stage2a.json

No application source is patched or changed at runtime except by temporary
Python monkeypatches that live only for the child process.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
import time


SHORT_MOVES = 30
LONG_MOVES = 180
MOVE_INTERVAL_MS = 16
MEMORY_INTERVAL_MS = 50


def _percentile(values, pct):
    values = sorted(float(v) for v in values)
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * float(pct) / 100.0
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower
    return values[lower] * (1.0 - fraction) + values[upper] * fraction


def _summary(values):
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return {"count": 0, "median_ms": None, "p95_ms": None, "max_ms": None}
    return {
        "count": len(clean),
        "median_ms": statistics.median(clean),
        "p95_ms": _percentile(clean, 95),
        "max_ms": max(clean),
    }


def _format_ms(value):
    return "—" if value is None else f"{value:.2f} ms"


def _format_mib(value):
    return "—" if value is None else f"{value / (1024 * 1024):.1f} MiB"


def _write_markdown_report(report, path):
    lines = [
        "# PhotoStudio Stage 2A — Windows-производительность пластики",
        "",
        f"Сформировано: `{report['created_utc']}`",
        "",
        "## Конфигурация",
        "",
        f"- Большое изображение: `{report['configuration']['large_image']}`",
        f"- Малое изображение: `{report['configuration']['small_image']}`",
        f"- Повторов на сценарий/режим: {report['configuration']['repeats']}",
        f"- Движения мыши: короткое {report['configuration']['short_moves']}, "
        f"длинное {report['configuration']['long_moves']}; "
        f"шаг таймера {report['configuration']['move_interval_ms']} мс",
        "",
        "## Итоги",
        "",
    ]
    metric_titles = {
        "pointer_handler_ms": "Callback обработки движения указателя",
        "pointer_dispatch_ms": "Полная диспетчеризация Qt-события кисти",
        "stroke_handler_body_ms": "Тело обработки кистевого сегмента",
        "preview_submit_ms": "Подготовка/передача задания",
        "worker_queue_wait_ms": "Ожидание рабочего потока",
        "proxy_build_ms": "Построение интерактивного кадра",
        "worker_done_to_gui_slot_ms": "Рабочий поток → слот GUI",
        "gui_slot_to_view_ms": "Слот GUI → установка в виджет",
        "preview_ready_to_paint_ms": "Готовность кадра → paintEvent",
        "view_paint_event_ms": "Длительность paintEvent",
        "final_full_render_ms": "Финальный полноразмерный рендер",
        "preview_paint_interval_ms": "Интервал между новыми preview-кадрами",
    }
    for row in report["summaries"]:
        mode = "с диагностикой" if row["instrumented"] else "контроль"
        lines.extend([
            f"### {row['size_name']} / {row['scenario']} / {mode}",
            "",
            f"- Полное действие: median {_format_ms(row['gesture_wall_ms']['median_ms'])}, "
            f"p95 {_format_ms(row['gesture_wall_ms']['p95_ms'])}, "
            f"max {_format_ms(row['gesture_wall_ms']['max_ms'])}",
            f"- Отпускание → полноразмерный кадр: "
            f"median {_format_ms(row['release_to_full_paint_ms']['median_ms'])}, "
            f"p95 {_format_ms(row['release_to_full_paint_ms']['p95_ms'])}, "
            f"max {_format_ms(row['release_to_full_paint_ms']['max_ms'])}",
            f"- Нарисованные preview-кадры за запуск: "
            + (
                f"median {row['preview_frames_painted']['median_ms']:.1f}, "
                f"p95 {row['preview_frames_painted']['p95_ms']:.1f}, "
                f"max {row['preview_frames_painted']['max_ms']:.1f}"
                if row["preview_frames_painted"]["count"] else "не измерялись в контрольном запуске"
            ),
            f"- Отброшено устаревших кадров: "
            + (
                f"median {row['preview_render_discarded']['median_ms']:.1f} из "
                f"{row['preview_render_attempts']['median_ms']:.1f} попыток"
                if row["preview_render_discarded"]["count"] else "не измерялось в контрольном запуске"
            ),
            f"- Peak Working Set: median {_format_mib(row['memory_peak_working_set_bytes']['median_ms'])}, "
            f"p95 {_format_mib(row['memory_peak_working_set_bytes']['p95_ms'])}, "
            f"max {_format_mib(row['memory_peak_working_set_bytes']['max_ms'])}",
            f"- Peak Private Bytes: median {_format_mib(row['memory_peak_private_bytes']['median_ms'])}, "
            f"p95 {_format_mib(row['memory_peak_private_bytes']['p95_ms'])}, "
            f"max {_format_mib(row['memory_peak_private_bytes']['max_ms'])}",
            "",
            "| Этап | Median | p95 | Max | Samples |",
            "|---|---:|---:|---:|---:|",
        ])
        for name, summary in row["metrics"].items():
            title = metric_titles.get(name, name)
            lines.append(
                f"| {title} | {_format_ms(summary['median_ms'])} | "
                f"{_format_ms(summary['p95_ms'])} | {_format_ms(summary['max_ms'])} | "
                f"{summary['count']} |"
            )
        lines.append("")
    lines.extend(["## Накладные расходы диагностики", ""])
    if report["diagnostic_overhead_percent_by_pair"]:
        lines.extend([
            "| Сценарий | Median | p95 | Max | Парных повторов |",
            "|---|---:|---:|---:|---:|",
        ])
        for key, value in report["diagnostic_overhead_percent_by_pair"].items():
            lines.append(
                f"| {key} | {value['median_ms']:.2f}% | {value['p95_ms']:.2f}% | "
                f"{value['max_ms']:.2f}% | {value['count']} |"
            )
    else:
        lines.append("Нет парных результатов.")
    lines.extend(["", "## Примечания", ""])
    lines.extend(f"- {note}" for note in report["notes"])
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


class _MemoryReader:
    """Read current and process-lifetime peak memory from Windows PSAPI."""

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("The memory reader requires Windows PSAPI")
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._psapi = ctypes.WinDLL("psapi", use_last_error=True)
        self._kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        self._psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(self.Counters),
            wintypes.DWORD,
        ]
        self._psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        self._handle = self._kernel32.GetCurrentProcess()

    def read(self):
        counters = self.Counters()
        counters.cb = ctypes.sizeof(counters)
        if not self._psapi.GetProcessMemoryInfo(
            self._handle, ctypes.byref(counters), counters.cb
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return {
            "working_set_bytes": int(counters.WorkingSetSize),
            "peak_working_set_bytes": int(counters.PeakWorkingSetSize),
            # PagefileUsage/PeakPagefileUsage are the Windows process commit
            # counters used here as current/peak Private Bytes.
            "private_bytes": int(counters.PrivateUsage),
            "peak_private_bytes": int(counters.PeakPagefileUsage),
        }


class _Trace:
    def __init__(self):
        self.lock = threading.Lock()
        self.phase = "setup"
        self.submit_ns = {}
        self.build_end_ns = {}
        self.image_key_to_gen = {}
        self.queue_wait_ms = []
        self.preview_build_ms = []
        self.submit_ms = []
        self.pointer_move_ms = []
        self.pointer_dispatch_ms = []
        self.stroke_handler_ms = []
        self.render_to_slot_ms = []
        self.slot_to_view_ms = []
        self.preview_to_paint_ms = []
        self.paint_event_ms = []
        self.preview_paint_intervals_ms = []
        self.preview_frames = 0
        self.last_preview_paint_ns = None
        self.last_painted_pixmap_key = None
        self.current_delivery_gen = None
        self.pending_view_ns = None
        self.active_view_gen = None
        self.final_full_render_ms = []
        self.final_paint_ns = None
        self.release_ns = None
        self.memory_reader = None
        self.memory_timer = None
        self.memory_samples = []
        self.memory_baseline = None
        self.dimensions = None
        self.proxy_dimensions = None
        self.mouse_event_count = 0
        # Явно считаем кадры, отброшенные из-за смены поколения во время рендера.
        self.preview_render_attempts = 0
        self.preview_render_discarded = 0
        self.preview_render_errors = []
        self.interactive_ready_callbacks = 0

    def append(self, target, value):
        with self.lock:
            target.append(float(value))

    def sample_memory(self):
        if self.memory_reader is None:
            return
        try:
            sample = {"at_ns": time.perf_counter_ns(), **self.memory_reader.read()}
        except Exception as error:  # keep timing run valid; report read failure
            sample = {"at_ns": time.perf_counter_ns(), "error": str(error)}
        with self.lock:
            self.memory_samples.append(sample)


_ACTIVE_TRACE = None


def _install_instrumentation(studio, controller_module, view_module, layer_module, trace):
    """Install temporary wrappers before constructing the main window."""
    from unittest.mock import patch

    patches = []

    def patch_method(owner, name, replacement):
        patches.append(patch.object(owner, name, replacement))
        patches[-1].start()

    original_submit = controller_module.ProcessingController._submit_interactive_preview

    def measured_submit(self):
        start = time.perf_counter_ns()
        expected_gen = self._interactive_request_id + 1
        trace.submit_ns[expected_gen] = start
        try:
            return original_submit(self)
        finally:
            trace.append(trace.submit_ms, (time.perf_counter_ns() - start) / 1e6)

    patch_method(controller_module.ProcessingController,
                 "_submit_interactive_preview", measured_submit)

    original_render_task = controller_module.ProcessingController._render_interactive_task

    def measured_render_task(self, gen, proxy_size, layer_specs):
        # Сигнатура рендерера: (generation, proxy_size, layer_specs).
        # Привязываем время завершения к самому QImage, а не request_id:
        # worker может показать уже готовый кадр, пока следующий запрос ждёт.
        started = time.perf_counter_ns()
        try:
            result = original_render_task(self, gen, proxy_size, layer_specs)
        except Exception as error:
            trace.preview_render_attempts += 1
            trace.preview_render_errors.append(repr(error))
            print("Interactive preview render failed:", repr(error), flush=True)
            raise
        trace.preview_render_attempts += 1
        if result is None:
            trace.preview_render_discarded += 1
        ended = time.perf_counter_ns()
        trace.append(trace.preview_build_ms, (ended - started) / 1e6)
        if result is not None and not result.isNull():
            trace.build_end_ns[int(result.cacheKey())] = ended
            trace.proxy_dimensions = [int(result.width()), int(result.height())]
        return result

    patch_method(controller_module.ProcessingController,
                 "_render_interactive_task", measured_render_task)

    original_ready = controller_module.ProcessingController._on_interactive_render_ready

    def measured_ready(self, gen, request_id, image):
        trace.interactive_ready_callbacks += 1
        now = time.perf_counter_ns()
        built = trace.build_end_ns.get(int(image.cacheKey()))
        if built is not None:
            trace.append(trace.render_to_slot_ms, (now - built) / 1e6)
        previous_gen = trace.current_delivery_gen
        trace.current_delivery_gen = request_id
        try:
            return original_ready(self, gen, request_id, image)
        finally:
            trace.current_delivery_gen = previous_gen

    patch_method(controller_module.ProcessingController,
                 "_on_interactive_render_ready", measured_ready)

    original_interactive_slot = studio.PhotoStudio._show_interactive_processing_preview

    def measured_interactive_slot(self, image):
        start = time.perf_counter_ns()
        gen = trace.current_delivery_gen
        previous_gen = trace.active_view_gen
        trace.active_view_gen = gen
        try:
            result = original_interactive_slot(self, image)
            trace.pending_view_ns = time.perf_counter_ns()
            return result
        finally:
            trace.append(trace.slot_to_view_ms, (time.perf_counter_ns() - start) / 1e6)
            # Keep active_view_gen until paintEvent has consumed the pixmap.
            if trace.pending_view_ns is None:
                trace.active_view_gen = previous_gen

    patch_method(studio.PhotoStudio,
                 "_show_interactive_processing_preview", measured_interactive_slot)

    original_final_emit = controller_module.ProcessingController._emit_preview

    def measured_final_emit(self):
        start = time.perf_counter_ns()
        result = original_final_emit(self)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        if trace.phase == "final":
            trace.append(trace.final_full_render_ms, elapsed)
        return result

    patch_method(controller_module.ProcessingController, "_emit_preview", measured_final_emit)

    original_filter = layer_module.CanvasLayerManipulator.eventFilter

    def measured_filter(self, obj, event):
        is_stroke_move = (
            obj is self.view
            and event.type() == layer_module.QEvent.Type.MouseMove
            and self._stroke_active
        )
        start = time.perf_counter_ns() if is_stroke_move else None
        try:
            return original_filter(self, obj, event)
        finally:
            if start is not None:
                trace.append(trace.pointer_dispatch_ms,
                             (time.perf_counter_ns() - start) / 1e6)

    patch_method(layer_module.CanvasLayerManipulator, "eventFilter", measured_filter)

    original_event = studio.PhotoStudio._processing_stroke_event

    def measured_event(self, active, event, phase):
        start = time.perf_counter_ns()
        try:
            return original_event(self, active, event, phase)
        finally:
            if phase == "move":
                trace.append(trace.pointer_move_ms, (time.perf_counter_ns() - start) / 1e6)
                trace.mouse_event_count += 1

    patch_method(studio.PhotoStudio, "_processing_stroke_event", measured_event)

    original_stroke = studio.PhotoStudio._handle_processing_stroke

    def measured_stroke(self, event, phase):
        start = time.perf_counter_ns()
        try:
            return original_stroke(self, event, phase)
        finally:
            if phase == "move":
                trace.append(trace.stroke_handler_ms,
                             (time.perf_counter_ns() - start) / 1e6)

    patch_method(studio.PhotoStudio, "_handle_processing_stroke", measured_stroke)

    original_paint = view_module.MarkupView.paintEvent

    def measured_paint(self, event):
        start = time.perf_counter_ns()
        result = original_paint(self, event)
        end = time.perf_counter_ns()
        trace.append(trace.paint_event_ms, (end - start) / 1e6)
        proxy = self._interactive_preview_pixmap
        if proxy is not None and not proxy.isNull():
            key = int(proxy.cacheKey())
            if key != trace.last_painted_pixmap_key:
                trace.last_painted_pixmap_key = key
                trace.preview_frames += 1
                if trace.pending_view_ns is not None:
                    trace.append(trace.preview_to_paint_ms,
                                 (end - trace.pending_view_ns) / 1e6)
                if trace.last_preview_paint_ns is not None:
                    trace.preview_paint_intervals_ms.append(
                        (end - trace.last_preview_paint_ns) / 1e6
                    )
                trace.last_preview_paint_ns = end
                trace.pending_view_ns = None
                trace.active_view_gen = None
        elif trace.phase == "final" and trace.final_paint_ns is None:
            trace.final_paint_ns = end
        return result

    patch_method(view_module.MarkupView, "paintEvent", measured_paint)
    return patches


def _memory_timer_tick():
    if _ACTIVE_TRACE is not None:
        _ACTIVE_TRACE.sample_memory()


def _run_worker(args):
    global _ACTIVE_TRACE
    if sys.platform != "win32":
        raise RuntimeError("This benchmark must run in a native Windows Python environment")
    if os.environ.get("QT_QPA_PLATFORM", "windows").lower() in {"offscreen", "minimal", "vnc"}:
        raise RuntimeError("Use the native Windows Qt platform, not an offscreen platform")
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")
    os.environ.setdefault("MPLBACKEND", "Agg")

    from PySide6.QtCore import QEventLoop, QPoint, QPointF, QRectF, QTimer, Qt
    from PySide6.QtGui import QImage, QPixmap
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    project_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project_root))
    sys.path.insert(0, str(project_root / "tests"))
    import test_photo_export_ui as fixture
    from layer_interaction import document_to_view
    import processing_controller as controller_module
    import markup_view as view_module
    import layer_interaction as layer_module
    studio = fixture.studio

    trace = _Trace()
    _ACTIVE_TRACE = trace
    patches = _install_instrumentation(studio, controller_module, view_module, layer_module, trace) \
        if args.instrumented else []

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    environment = fixture.ExportUiTests("runTest")
    environment.app = app
    environment.setUp()
    window = environment.window
    memory = _MemoryReader()
    trace.memory_reader = memory

    try:
        image = QImage(args.image)
        if image.isNull():
            raise ValueError(f"Cannot open image: {args.image}")
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        actual = (int(image.width()), int(image.height()))
        if actual[0] < 640 or actual[1] < 480:
            raise ValueError(f"image is too small for a meaningful UI benchmark: {actual}")
        trace.dimensions = [actual[0], actual[1]]
        pixmap = QPixmap.fromImage(image)
        window.original_pixmap = pixmap.copy()
        window.current_pixmap = pixmap
        window.current_photo_path = args.image
        window.photo_view.set_photo(pixmap)
        window.photo_view.crop_rect = QRectF(0, 0, actual[0], actual[1])
        window.lock_composition()
        app.processEvents()
        window.show()
        app.processEvents()

        controller = window.processing_controller
        proxy_size = controller._compute_proxy_size(controller.document().canvas_size)
        trace.proxy_dimensions = [int(proxy_size.width()), int(proxy_size.height())]
        controller.set_active_layer("working-image")
        sections = window.processing_section.registry.sections()
        warp_tab = next(index for index, item in enumerate(sections) if item[0] == "warp")
        window.processing_section.tabs.setCurrentIndex(warp_tab)
        button = window.processing_section.warp_brush_button
        if not button.isChecked():
            button.click()
        window.processing_section.warp_radius.setValue(60)
        window.processing_section.warp_strength.setValue(24)
        window.activateWindow()
        window.photo_view.setFocus()
        app.processEvents()
        if controller.active_section() != "warp" or controller.active_tool() != "warp_brush":
            raise RuntimeError("Could not activate the liquify brush")
        view = window.photo_view
        # This fixture enters through the processing tab directly rather than
        # the application's top-level mode switch; enable the same canvas gate
        # that the real processing mode sets before routing brush events.
        if not view.is_processing_active():
            view.set_processing_active(True)

        baseline_memory = memory.read()
        trace.memory_baseline = baseline_memory
        if args.instrumented:
            trace.memory_timer = QTimer(window)
            trace.memory_timer.setInterval(MEMORY_INTERVAL_MS)
            trace.memory_timer.timeout.connect(_memory_timer_tick)
            trace.memory_timer.start()

        moves = SHORT_MOVES if args.scenario == "short" else LONG_MOVES
        start_doc = QPointF(actual[0] * 0.15, actual[1] * 0.52)
        fraction = 0.08 if args.scenario == "short" else 0.70
        end_doc = QPointF(actual[0] * (0.15 + fraction), actual[1] * 0.52)
        p0f = document_to_view(view.image_rect, pixmap.size(), start_doc)
        p1f = document_to_view(view.image_rect, pixmap.size(), end_doc)
        p0 = QPoint(round(p0f.x()), round(p0f.y()))
        p1 = QPoint(round(p1f.x()), round(p1f.y()))

        loop = QEventLoop()
        timer = QTimer(window)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.setInterval(MOVE_INTERVAL_MS)
        cursor = [0]
        feed_started = time.perf_counter_ns()
        gesture_result = {"finished": False}

        def feed_next():
            if cursor[0] >= moves:
                timer.stop()
                trace.phase = "final"
                trace.release_ns = time.perf_counter_ns()
                QTest.mouseRelease(view, Qt.MouseButton.LeftButton,
                                   Qt.KeyboardModifier.NoModifier, p1)
                gesture_result["finished"] = True
                QTimer.singleShot(0, check_done)
                return
            cursor[0] += 1
            ratio = cursor[0] / float(moves)
            position = QPoint(
                round(p0.x() + (p1.x() - p0.x()) * ratio),
                round(p0.y() + (p1.y() - p0.y()) * ratio),
            )
            QTest.mouseMove(view, position, 0)

        def check_done():
            app.processEvents()
            worker_idle = (
                controller._interactive_pending_task is None
                and not controller._interactive_busy
            )
            if not args.instrumented and trace.final_paint_ns is None \
                    and view._interactive_preview_pixmap is None and worker_idle:
                # The control run intentionally has no paint wrapper; this
                # callback runs after processEvents() has delivered the queued
                # final paint, giving it the same completion boundary.
                trace.final_paint_ns = time.perf_counter_ns()
            if trace.final_paint_ns is not None and worker_idle:
                loop.quit()
            elif time.perf_counter_ns() - trace.release_ns > 30_000_000_000:
                loop.quit()
            else:
                QTimer.singleShot(10, check_done)

        QTest.mousePress(view, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, p0)
        timer.timeout.connect(feed_next)
        timer.start()
        QTimer.singleShot(MOVE_INTERVAL_MS, feed_next)
        loop.exec()
        if trace.memory_timer is not None:
            trace.memory_timer.stop()
        if trace.final_paint_ns is None:
            raise RuntimeError("Timed out waiting for the full-resolution preview paint")
        if not gesture_result["finished"]:
            raise RuntimeError("Gesture did not release")
        if controller.history().index() < 1:
            raise RuntimeError("The scripted drag did not create a warp history action")
        if args.instrumented and trace.mouse_event_count != moves:
            raise RuntimeError(
                f"Expected {moves} mouse-move callbacks, got {trace.mouse_event_count}"
            )
        if args.instrumented and trace.preview_render_errors:
            raise RuntimeError(
                "The interactive preview worker raised an exception: "
                + "; ".join(trace.preview_render_errors)
            )
        if args.instrumented and trace.preview_render_attempts == 0:
            raise RuntimeError(
                "The UI fixture did not submit any interactive preview renders; "
                "this run cannot be used to measure preview latency."
            )

        final_memory = memory.read()
        samples = trace.memory_samples
        sampled_peak_ws = max(
            [baseline_memory["working_set_bytes"], final_memory["working_set_bytes"]]
            + [s.get("working_set_bytes", 0) for s in samples]
        )
        sampled_peak_private = max(
            [baseline_memory["private_bytes"], final_memory["private_bytes"]]
            + [s.get("private_bytes", 0) for s in samples]
        )
        worker = {
            "instrumented": bool(args.instrumented),
            "size_name": args.size_name,
            "image": trace.dimensions,
            "scenario": args.scenario,
            "moves_requested": moves,
            "moves_injected": cursor[0],
            "moves_handled": trace.mouse_event_count if args.instrumented else None,
            "move_interval_ms": MOVE_INTERVAL_MS,
            "path_document_px": [
                [round(start_doc.x(), 2), round(start_doc.y(), 2)],
                [round(end_doc.x(), 2), round(end_doc.y(), 2)],
            ],
            "proxy_image": trace.proxy_dimensions,
            "gesture_wall_ms": (trace.final_paint_ns - feed_started) / 1e6,
            "release_to_full_paint_ms": (
                (trace.final_paint_ns - trace.release_ns) / 1e6
                if trace.release_ns is not None else None
            ),
            "metrics": {
                "pointer_handler_ms": _summary(trace.pointer_move_ms),
                "pointer_dispatch_ms": _summary(trace.pointer_dispatch_ms),
                "stroke_handler_body_ms": _summary(trace.stroke_handler_ms),
                "preview_submit_ms": _summary(trace.submit_ms),
                "worker_queue_wait_ms": _summary(trace.queue_wait_ms),
                "proxy_build_ms": _summary(trace.preview_build_ms),
                "worker_done_to_gui_slot_ms": _summary(trace.render_to_slot_ms),
                "gui_slot_to_view_ms": _summary(trace.slot_to_view_ms),
                "preview_ready_to_paint_ms": _summary(trace.preview_to_paint_ms),
                "view_paint_event_ms": _summary(trace.paint_event_ms),
                "final_full_render_ms": _summary(trace.final_full_render_ms),
                "preview_paint_interval_ms": _summary(trace.preview_paint_intervals_ms),
            },
            "metric_samples_ms": {
                "pointer_handler_ms": list(trace.pointer_move_ms),
                "pointer_dispatch_ms": list(trace.pointer_dispatch_ms),
                "stroke_handler_body_ms": list(trace.stroke_handler_ms),
                "preview_submit_ms": list(trace.submit_ms),
                "worker_queue_wait_ms": list(trace.queue_wait_ms),
                "proxy_build_ms": list(trace.preview_build_ms),
                "worker_done_to_gui_slot_ms": list(trace.render_to_slot_ms),
                "gui_slot_to_view_ms": list(trace.slot_to_view_ms),
                "preview_ready_to_paint_ms": list(trace.preview_to_paint_ms),
                "view_paint_event_ms": list(trace.paint_event_ms),
                "final_full_render_ms": list(trace.final_full_render_ms),
                "preview_paint_interval_ms": list(trace.preview_paint_intervals_ms),
            },
            "preview_frames_painted": trace.preview_frames if args.instrumented else None,
            "preview_render_attempts": trace.preview_render_attempts if args.instrumented else None,
            "preview_render_discarded": trace.preview_render_discarded if args.instrumented else None,
            "interactive_ready_callbacks": trace.interactive_ready_callbacks if args.instrumented else None,
            "preview_fps_from_paint_intervals": (
                1000.0 / statistics.median(trace.preview_paint_intervals_ms)
                if trace.preview_paint_intervals_ms else 0.0
            ),
            "memory": {
                "baseline": baseline_memory,
                "process_peak_working_set_bytes": final_memory["peak_working_set_bytes"],
                "process_peak_private_bytes": final_memory["peak_private_bytes"],
                "sampled_peak_working_set_bytes": sampled_peak_ws,
                "sampled_peak_private_bytes": sampled_peak_private,
                "sample_count": len(samples),
                "sampling_errors": [s["error"] for s in samples if "error" in s],
                "sampling_interval_ms": MEMORY_INTERVAL_MS if args.instrumented else None,
            },
            "environment": {
                "platform": platform.platform(),
                "python": sys.version,
                "qt": QApplication.platformName(),
                "qt_version": __import__("PySide6").__version__,
                "cpu_count": os.cpu_count(),
                "screen_refresh_hz": (
                    float(app.primaryScreen().refreshRate())
                    if app.primaryScreen() is not None else None
                ),
            },
        }
        Path(args.result).write_text(json.dumps(worker, indent=2), encoding="utf-8")
    finally:
        if trace.memory_timer is not None:
            trace.memory_timer.stop()
        environment.tearDown()
        for active_patch in reversed(patches):
            active_patch.stop()
        _ACTIVE_TRACE = None


def _run_suite(args):
    if sys.platform != "win32":
        raise RuntimeError("Run this suite in a native Windows Python environment")
    large_path = Path(args.large_image).resolve()
    small_path = Path(args.small_image).resolve()
    if not large_path.is_file() or not small_path.is_file():
        raise FileNotFoundError("Both --large-image and --small-image must exist")
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with tempfile.TemporaryDirectory(prefix="photostudio-warp-bench-") as temp:
        root = Path(temp)
        for size_name, image_path in (("large", large_path), ("small", small_path)):
            for scenario in ("short", "long"):
                for repeat in range(1, args.repeats + 1):
                    # Alternate run order to reduce systematic warm-up/order bias.
                    modes = (False, True) if repeat % 2 else (True, False)
                    paired = {}
                    for instrumented in modes:
                        result_path = root / f"{size_name}-{scenario}-{repeat}-{int(instrumented)}.json"
                        command = [
                            sys.executable, str(Path(__file__).resolve()),
                            "--worker", "--image", str(image_path),
                            "--size-name", size_name, "--scenario", scenario,
                            "--repeat", str(repeat), "--instrumented", str(int(instrumented)),
                            "--result", str(result_path),
                        ]
                        env = os.environ.copy()
                        env["QT_QPA_PLATFORM"] = "windows"
                        env.setdefault("MPLBACKEND", "Agg")
                        completed = subprocess.run(
                            command, env=env, capture_output=True, text=True,
                            timeout=args.timeout_seconds,
                        )
                        if completed.returncode != 0:
                            raise RuntimeError(
                                "Windows benchmark worker failed:\n"
                                + completed.stdout[-4000:] + "\n"
                                + completed.stderr[-4000:]
                            )
                        row = json.loads(result_path.read_text(encoding="utf-8"))
                        row["repeat"] = repeat
                        paired["instrumented" if instrumented else "control"] = row
                        rows.append(row)
                    paired_delta = (
                        100.0 * (
                            paired["instrumented"]["gesture_wall_ms"]
                            / max(0.001, paired["control"]["gesture_wall_ms"]) - 1.0
                        )
                    )
                    rows[-1]["paired_diagnostic_overhead_percent"] = paired_delta

    groups = {}
    for row in rows:
        key = (row["size_name"], row["scenario"], row["instrumented"])
        groups.setdefault(key, []).append(row)
    summaries = []
    for (size_name, scenario, instrumented), group in sorted(groups.items()):
        metrics = {}
        for name in group[0]["metrics"]:
            values = [
                sample
                for row in group
                for sample in row.get("metric_samples_ms", {}).get(name, [])
            ]
            metrics[name] = _summary(values)
        summaries.append({
            "size_name": size_name,
            "scenario": scenario,
            "instrumented": instrumented,
            "repeats": len(group),
            "gesture_wall_ms": _summary([r["gesture_wall_ms"] for r in group]),
            "release_to_full_paint_ms": _summary([
                r["release_to_full_paint_ms"] for r in group
            ]),
            "preview_frames_painted": _summary([
                r.get("preview_frames_painted") for r in group
            ]),
            "preview_render_attempts": _summary([
                r.get("preview_render_attempts") for r in group
            ]),
            "preview_render_discarded": _summary([
                r.get("preview_render_discarded") for r in group
            ]),
            "memory_peak_working_set_bytes": _summary([
                r["memory"]["process_peak_working_set_bytes"] for r in group
            ]),
            "memory_peak_private_bytes": _summary([
                r["memory"]["process_peak_private_bytes"] for r in group
            ]),
            "metrics": metrics,
        })
    overhead = {}
    overhead_rows = [r for r in rows if "paired_diagnostic_overhead_percent" in r]
    for row in overhead_rows:
        key = f"{row['size_name']}/{row['scenario']}"
        overhead.setdefault(key, []).append(row["paired_diagnostic_overhead_percent"])
    report = {
        "title": "PhotoStudio Stage 2A — Windows warp latency",
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "configuration": {
            "large_image": str(large_path),
            "small_image": str(small_path),
            "repeats": args.repeats,
            "short_moves": SHORT_MOVES,
            "long_moves": LONG_MOVES,
            "move_interval_ms": MOVE_INTERVAL_MS,
            "diagnostic_memory_sample_interval_ms": MEMORY_INTERVAL_MS,
            "timeout_seconds_per_worker": args.timeout_seconds,
        },
        "diagnostic_overhead_percent_by_pair": {
            key: _summary(values) for key, values in overhead.items()
        },
        "summaries": summaries,
        "runs": rows,
        "notes": [
            "Peak counters are process-lifetime peaks; each scenario/repeat is isolated in a fresh worker process.",
            "Sampled current memory is sampled every 50 ms only in instrumented runs.",
            "Paint-event completion measures application painting, not physical monitor scan-out.",
            "Instrumented runs count preview renders that return None because their generation became stale before completion.",
            "Control runs execute the same event schedule without diagnostic wrappers or memory sampling.",
        ],
    }
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    markdown_path = output.with_suffix(".md")
    _write_markdown_report(report, markdown_path)
    print(f"Wrote {output}")
    print(f"Wrote {markdown_path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--large-image")
    parser.add_argument("--small-image")
    parser.add_argument("--output", default="warp-stage2a-windows.json")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--image", help=argparse.SUPPRESS)
    parser.add_argument("--size-name", choices=("large", "small"), help=argparse.SUPPRESS)
    parser.add_argument("--scenario", choices=("short", "long"), help=argparse.SUPPRESS)
    parser.add_argument("--repeat", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--instrumented", type=int, choices=(0, 1), help=argparse.SUPPRESS)
    parser.add_argument("--result", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    if args.worker:
        if not all((args.image, args.size_name, args.scenario, args.result)):
            parser.error("worker arguments are incomplete")
        _run_worker(args)
    else:
        if not args.large_image or not args.small_image:
            parser.error("--large-image and --small-image are required")
        _run_suite(args)


if __name__ == "__main__":
    main()
