"""Проверки конфигурации Windows onedir-сборки и вспомогательных скриптов."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from build_tools import package_portable_zip, verify_onedir_build  # noqa: E402


def _make_valid_onedir_bundle(root: Path) -> Path:
    bundle = root / "PhotoStudio"
    internal = bundle / "_internal"
    internal.mkdir(parents=True)
    (bundle / "PhotoStudio.exe").write_bytes(b"MZ" + b"\x00" * 64)
    (internal / "python312.dll").write_bytes(b"MZ")
    with zipfile.ZipFile(internal / "base_library.zip", "w") as zf:
        zf.writestr("os.pyc", b"pyc")

    for dll in verify_onedir_build.REQUIRED_DLLS:
        if dll.startswith("Qt6") or dll.startswith("pyside6"):
            target = internal / "PySide6" / dll
        elif dll.startswith("shiboken6"):
            target = internal / "shiboken6" / dll
        elif dll == "pywrap_litert_common.dll":
            target = internal / "ai_edge_litert" / dll
        else:
            target = internal / dll
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"MZ")

    for plugin in verify_onedir_build.REQUIRED_QT_PLUGINS:
        target = internal / "PySide6" / "plugins" / plugin
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"MZ")

    (internal / "cv2.cp312-win_amd64.pyd").write_bytes(b"MZ")
    litert_wrapper = (
        internal / "ai_edge_litert" / "_pywrap_litert_interpreter_wrapper.cp312-win_amd64.pyd"
    )
    litert_wrapper.parent.mkdir(parents=True, exist_ok=True)
    litert_wrapper.write_bytes(b"MZ")
    np_core = internal / "numpy" / "_core" / "_multiarray_umath.cp312-win_amd64.pyd"
    np_core.parent.mkdir(parents=True, exist_ok=True)
    np_core.write_bytes(b"MZ")

    with zipfile.ZipFile(internal / "face_landmarker.task", "w") as zf:
        zf.writestr("face_detector.tflite", b"\x00" * 110_000)
    (internal / "formats_ru.json").write_text(
        json.dumps({"formats": [{"id": "passport", "name": "Паспорт РФ"}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    return bundle


def _load_spec_namespace() -> dict:
    spec_path = ROOT / "PhotoStudio_slim.spec"
    captured: dict = {"analyses": [], "exes": [], "collects": []}

    class _StubAnalysis:
        def __init__(self, scripts, **kwargs):
            self.scripts = scripts
            self.kwargs = kwargs
            self.pure = []
            self.binaries = list(kwargs.get("binaries", []))
            self.datas = list(kwargs.get("datas", []))
            captured["analyses"].append(self)

    class _StubPYZ:
        def __init__(self, pure):
            self.pure = pure

    class _StubEXE:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs
            captured["exes"].append(self)

    class _StubCOLLECT:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs
            captured["collects"].append(self)

    ns = {
        "__file__": str(spec_path),
        "SPEC": str(spec_path),
        "Analysis": _StubAnalysis,
        "PYZ": _StubPYZ,
        "EXE": _StubEXE,
        "COLLECT": _StubCOLLECT,
        "_captured": captured,
    }
    exec(compile(spec_path.read_text(encoding="utf-8"), str(spec_path), "exec"), ns)
    return ns


class SpecConfigurationTests(unittest.TestCase):
    def test_spec_is_configured_as_onedir_without_hardcoded_sys32_or_mediapipe(self):
        spec_text = (ROOT / "PhotoStudio_slim.spec").read_text(encoding="utf-8")
        self.assertNotIn(r"C:\windows\system32", spec_text)
        ns = _load_spec_namespace()
        captured = ns["_captured"]
        self.assertEqual(len(captured["analyses"]), 1)
        self.assertEqual(len(captured["exes"]), 1)
        self.assertEqual(len(captured["collects"]), 1)

        analysis = captured["analyses"][0]
        exe = captured["exes"][0]
        coll = captured["collects"][0]
        self.assertTrue(exe.kwargs.get("exclude_binaries"))
        self.assertEqual(exe.kwargs.get("name"), "PhotoStudio")
        self.assertEqual(coll.kwargs.get("name"), "PhotoStudio")

        excludes = set(analysis.kwargs["excludes"])
        hidden = set(analysis.kwargs["hiddenimports"])
        self.assertIn("mediapipe", excludes)
        self.assertNotIn("mediapipe", hidden)
        for required_mod in (
            "PySide6.QtSvg",
            "shiboken6",
            "face_landmarker_lite",
            "ai_edge_litert.interpreter",
            "cv2",
            "numpy",
            "ui_spinbox_icons_rc",
            "psphoto",
            "recovery",
        ):
            self.assertIn(required_mod, hidden)
        datas = dict(analysis.kwargs["datas"])
        self.assertEqual(datas.get("face_landmarker.task"), ".")
        self.assertEqual(datas.get("formats_ru.json"), ".")

    def test_keep_filter_preserves_required_qt_and_litert_binaries(self):
        ns = _load_spec_namespace()
        keep = ns["keep"]
        must_keep = [
            ("PySide6/Qt6Core.dll", "/venv/PySide6/Qt6Core.dll"),
            ("PySide6/Qt6Gui.dll", "/venv/PySide6/Qt6Gui.dll"),
            ("PySide6/Qt6Widgets.dll", "/venv/PySide6/Qt6Widgets.dll"),
            ("PySide6/Qt6PrintSupport.dll", "/venv/PySide6/Qt6PrintSupport.dll"),
            ("PySide6/Qt6Svg.dll", "/venv/PySide6/Qt6Svg.dll"),
            ("PySide6/plugins/platforms/qwindows.dll", ""),
            ("PySide6/plugins/styles/qmodernwindowsstyle.dll", ""),
            ("PySide6/plugins/imageformats/qsvg.dll", ""),
            ("PySide6/plugins/imageformats/qjpeg.dll", ""),
            ("PySide6/plugins/iconengines/qsvgicon.dll", ""),
            ("ai_edge_litert/pywrap_litert_common.dll", ""),
            ("vcruntime140_threads.dll", ""),
            ("msvcp140.dll", ""),
        ]
        for entry in must_keep:
            self.assertTrue(keep(entry), f"Expected keep() to keep {entry}")

        must_drop = [
            ("PySide6/Qt6Network.dll", ""),
            ("PySide6/plugins/platforms/qoffscreen.dll", ""),
            ("ai_edge_litert/libLiteRt.dll", ""),
            ("ai_edge_litert/libLiteRtWebGpuAccelerator.dll", ""),
        ]
        for entry in must_drop:
            self.assertFalse(keep(entry), f"Expected keep() to drop {entry}")


class OnedirVerifierAndPackagerTests(unittest.TestCase):
    def test_valid_bundle_passes_verification_and_packaging(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_valid_onedir_bundle(tmp_path)
            report = verify_onedir_build.verify_onedir_bundle(bundle)
            self.assertTrue(report.passed, report.format_text())

            zip_out = tmp_path / "dist" / "PhotoStudio-windows-x64-portable.zip"
            pkg = package_portable_zip.package_portable_zip(bundle, zip_out)
            self.assertTrue(pkg.zip_path.is_file())
            self.assertTrue(pkg.sha256_path.is_file())
            self.assertEqual(
                pkg.sha256,
                hashlib.sha256(pkg.zip_path.read_bytes()).hexdigest(),
            )
            self.assertIn(pkg.sha256, pkg.sha256_path.read_text(encoding="utf-8"))
            with zipfile.ZipFile(pkg.zip_path) as zf:
                names = set(zf.namelist())
                self.assertIn("PhotoStudio/PhotoStudio.exe", names)
                self.assertIn("PhotoStudio/_internal/formats_ru.json", names)
                self.assertIn("PhotoStudio/_internal/face_landmarker.task", names)

    def test_gegl_runtime_is_warning_by_default_and_required_for_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = _make_valid_onedir_bundle(Path(tmp))
            report = verify_onedir_build.verify_onedir_bundle(bundle)
            self.assertTrue(report.passed, report.format_text())
            self.assertTrue(any("GEGL runtime отсутствует" in item for item in report.warnings))
            strict = verify_onedir_build.verify_onedir_bundle(
                bundle, require_gegl_runtime=True
            )
            self.assertFalse(strict.passed)
            self.assertTrue(any("GEGL runtime отсутствует" in item for item in strict.errors))

            runtime = bundle / "_internal" / "gegl-runtime"
            (runtime / "bin").mkdir(parents=True)
            (runtime / "bin" / "photostudio_gegl_warp.dll").write_bytes(b"test")
            (runtime / "lib" / "gegl-0.4").mkdir(parents=True)
            (runtime / "lib" / "babl-0.1").mkdir(parents=True)
            (runtime / "LICENSES").mkdir()
            (runtime / "runtime-manifest.json").write_text("{}", encoding="utf-8")
            strict = verify_onedir_build.verify_onedir_bundle(
                bundle, require_gegl_runtime=True
            )
            self.assertTrue(strict.passed, strict.format_text())

    def test_verifier_detects_missing_items_and_forbidden_mediapipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = _make_valid_onedir_bundle(Path(tmp))
            (bundle / "_internal" / "PySide6" / "plugins" / "platforms" / "qwindows.dll").unlink()
            (bundle / "_internal" / "vcruntime140_threads.dll").unlink()
            (bundle / "_internal" / "mediapipe").mkdir()
            (bundle / "_internal" / "mediapipe" / "__init__.py").write_text("", encoding="utf-8")
            (bundle / "_internal" / "leak.pth").write_text("C:\\Python312\\Lib", encoding="utf-8")

            report = verify_onedir_build.verify_onedir_bundle(bundle)
            self.assertFalse(report.passed)
            joined = "\n".join(report.errors)
            self.assertIn("qwindows.dll", joined)
            self.assertIn("vcruntime140_threads.dll", joined)
            self.assertIn("MediaPipe", joined)
            self.assertIn(".pth", joined)

    def test_isolated_env_removes_python_variables_and_path_entries(self):
        old_path = os.environ.get("PATH")
        old_pyhome = os.environ.get("PYTHONHOME")
        try:
            os.environ["PYTHONHOME"] = "/opt/python"
            os.environ["PYTHONPATH"] = "/opt/project"
            os.environ["PATH"] = os.pathsep.join(
                ["/opt/venv/bin", "/usr/bin", "C:\\Python312\\Scripts", "/bin"]
            )
            env = verify_onedir_build._isolated_env(Path("/tmp/smoke.log"))
            self.assertNotIn("PYTHONHOME", env)
            self.assertNotIn("PYTHONPATH", env)
            self.assertEqual(env["PHOTOSTUDIO_SMOKE_TEST"], "1")
            parts = env["PATH"].split(os.pathsep)
            self.assertIn("/usr/bin", parts)
            self.assertIn("/bin", parts)
            self.assertFalse(any("python" in p.lower() or "venv" in p.lower() for p in parts))
        finally:
            if old_path is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = old_path
            if old_pyhome is None:
                os.environ.pop("PYTHONHOME", None)
            else:
                os.environ["PYTHONHOME"] = old_pyhome
            os.environ.pop("PYTHONPATH", None)

    def test_workflow_file_contains_required_windows_build_steps(self):
        wf = ROOT / ".github" / "workflows" / "build-windows.yml"
        self.assertTrue(wf.is_file())
        text = wf.read_text(encoding="utf-8")
        for needle in (
            "windows-2022",
            'python-version: "3.12"',
            'architecture: "x64"',
            "PySide6-Essentials==6.12.1",
            "numpy==2.5.4",
            "ai-edge-litert==2.4.1",
            "build_tools\\cv2.cp312-win_amd64.pyd",
            "PhotoStudio_slim.spec",
            "build_tools/verify_onedir_build.py",
            "build_tools/package_portable_zip.py",
            "--run-smoke",
            "actions/upload-artifact@v4",
        ):
            self.assertIn(needle, text)

    def test_run_isolated_smoke_test_handles_none_stdio(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = _make_valid_onedir_bundle(Path(tmp))

            def fake_run(cmd, **kwargs):
                self.assertEqual(kwargs.get("encoding"), "utf-8")
                self.assertEqual(kwargs.get("errors"), "replace")
                log_path = Path(cmd[cmd.index("--smoke-log") + 1])
                log_path.write_text("formats=70\nPHOTOSTUDIO_SMOKE_OK\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=None, stderr=None)

            with patch.object(verify_onedir_build.subprocess, "run", side_effect=fake_run):
                ok, details = verify_onedir_build.run_isolated_smoke_test(bundle, in_place=True)
            self.assertTrue(ok, details)
            self.assertIn("PHOTOSTUDIO_SMOKE_OK", details)


if __name__ == "__main__":
    unittest.main()
