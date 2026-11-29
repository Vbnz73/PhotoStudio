"""Breadcrumbs survive a stalled operation and never stop photo editing."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from diagnostics import PhotoDiagnostics


class DiagnosticLogTests(unittest.TestCase):
    def read_records(self, path):
        return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]

    def test_stage_start_is_flushed_before_operation_completes(self):
        with tempfile.TemporaryDirectory() as folder:
            log = PhotoDiagnostics(folder)
            with log.trace("photo.open", os.path.join(folder, "личное.jpg")) as trace:
                stage = trace.stage("decode")
                stage.__enter__()
                records = self.read_records(log.path)
                self.assertEqual([(r["stage"], r["phase"]) for r in records],
                                 [("operation", "begin"), ("decode", "begin")])
                self.assertEqual(records[-1]["file"], "личное.jpg")
                self.assertNotIn(folder, json.dumps(records, ensure_ascii=False))
                stage.__exit__(None, None, None)
                trace.set_result(width=3648, height=2432)
            records = self.read_records(log.path)
            self.assertEqual(records[-1]["outcome"], "ok")
            self.assertEqual((records[-1]["width"], records[-1]["height"]), (3648, 2432))
            self.assertTrue(all(r["operation_id"] == records[0]["operation_id"] for r in records))

    def test_error_and_rotation_and_unwritable_log_do_not_interrupt_app(self):
        with tempfile.TemporaryDirectory() as folder:
            log = PhotoDiagnostics(folder, max_bytes=450)
            with self.assertRaises(ValueError):
                with log.trace("photo.open", "x.jpg") as trace:
                    with trace.stage("decode"):
                        raise ValueError(f"bad JPEG at {folder}/private.jpg")
            records = []
            for suffix in (".2", ".1", ""):
                path = Path(log.path + suffix)
                if path.exists():
                    records.extend(self.read_records(path))
            self.assertTrue(any(r.get("error_type") == "ValueError" for r in records))
            self.assertNotIn(folder, json.dumps(records, ensure_ascii=False))
            self.assertTrue(Path(log.path + ".1").exists())
            with patch("builtins.open", side_effect=PermissionError("read-only")):
                with log.trace("photo.open", "y.jpg") as trace:
                    with trace.stage("decode"):
                        pass
            with patch("diagnostics.os.makedirs", side_effect=PermissionError("read-only")):
                disabled = PhotoDiagnostics(folder)
                self.assertFalse(disabled.enabled)
                disabled.event("still_works")
