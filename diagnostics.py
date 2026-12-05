"""Small, persistent breadcrumbs for diagnosing photo/thumbnail stalls.

Each JSON line is closed/flushed immediately, including stage starts. A hang or
process termination therefore leaves the last entered stage readable. Photo
contents and parent directories are never logged; names and a path hash identify
individual files. Failure to write diagnostics must never prevent editing.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
import threading
import time
import uuid


class PhotoDiagnostics:
    def __init__(self, directory=None, max_bytes=2 * 1024 * 1024):
        base = (os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
                or os.path.expanduser("~"))
        self.directory = directory or os.path.join(base, "PhotoStudio")
        self.path = os.path.join(self.directory, "diagnostics.log")
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self.session = uuid.uuid4().hex[:12]
        try:
            os.makedirs(self.directory, exist_ok=True)
            self.enabled = True
        except OSError:
            self.enabled = False

    def event(self, event, **fields):
        if not self.enabled:
            return
        try:
            record = {
                "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "session": self.session,
                "pid": os.getpid(),
                "thread": threading.get_ident(),
                "event": event,
                **fields,
            }
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            with self._lock:
                if os.path.exists(self.path) and os.path.getsize(self.path) >= self.max_bytes:
                    older = self.path + ".1"
                    oldest = self.path + ".2"
                    if os.path.exists(older):
                        os.replace(older, oldest)
                    os.replace(self.path, older)
                # Closing each entry flushes it even if the next stage hangs.
                with open(self.path, "a", encoding="utf-8") as stream:
                    stream.write(line)
        except Exception:
            # Diagnostics is deliberately best-effort, including on full disks.
            pass

    def trace(self, operation, path=None, **fields):
        if path is not None:
            path = os.fspath(path)
            normalized = os.path.normcase(os.path.abspath(path))
            fields = {
                "file": os.path.basename(path),
                "path_id": hashlib.sha256(normalized.encode("utf-8", errors="replace")).hexdigest()[:16],
                **fields,
            }
        return _Trace(self, operation, fields)


class _Trace:
    def __init__(self, diagnostics, operation, fields):
        self.diagnostics = diagnostics
        self.operation = operation
        self.fields = fields
        self.operation_id = uuid.uuid4().hex[:12]
        self.started = 0.0
        self.result = {}

    def _event(self, stage, phase, **fields):
        self.diagnostics.event(
            self.operation, operation_id=self.operation_id, stage=stage,
            phase=phase, **self.fields, **fields,
        )

    def __enter__(self):
        self.started = time.perf_counter()
        self._event("operation", "begin")
        return self

    def __exit__(self, kind, error, traceback):
        fields = {"elapsed_ms": round((time.perf_counter() - self.started) * 1000, 2),
                  **self.result}
        if error is not None:
            fields.update(outcome="error", error_type=type(error).__name__)
        else:
            fields.setdefault("outcome", "ok")
        self._event("operation", "end", **fields)
        return False

    def add_fields(self, **fields):
        self.fields.update(fields)

    def set_result(self, **fields):
        self.result.update(fields)

    @contextmanager
    def stage(self, name):
        started = time.perf_counter()
        self._event(name, "begin")
        try:
            yield
        except Exception as error:
            self._event(name, "end", outcome="error", error_type=type(error).__name__,
                        elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
            raise
        else:
            self._event(name, "end", outcome="ok",
                        elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
