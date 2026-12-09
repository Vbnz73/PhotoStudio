"""Проверка комплектности и автономности Windows onedir-сборки PhotoStudio.

Использование:
    python build_tools/verify_onedir_build.py dist/PhotoStudio
    python build_tools/verify_onedir_build.py C:/tmp/extracted/PhotoStudio --run-smoke
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Optional, Sequence


REQUIRED_EXE = "PhotoStudio.exe"

REQUIRED_DLLS = (
    "Qt6Core.dll",
    "Qt6Gui.dll",
    "Qt6Widgets.dll",
    "Qt6PrintSupport.dll",
    "Qt6Svg.dll",
    "pyside6.abi3.dll",
    "shiboken6.abi3.dll",
    "pywrap_litert_common.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "vcruntime140_threads.dll",
    "msvcp140.dll",
)

REQUIRED_QT_PLUGINS = (
    "platforms/qwindows.dll",
    "styles/qmodernwindowsstyle.dll",
    "imageformats/qjpeg.dll",
    "imageformats/qico.dll",
    "imageformats/qsvg.dll",
    "iconengines/qsvgicon.dll",
)

REQUIRED_EXTENSION_PATTERNS = {
    "python_dll": re.compile(r"^python3\d+\.dll$", re.IGNORECASE),
    "cv2_pyd": re.compile(r"^cv2.*\.(pyd|so)$", re.IGNORECASE),
    "litert_wrapper": re.compile(
        r"^_pywrap_litert_interpreter_wrapper.*\.(pyd|so)$", re.IGNORECASE
    ),
    "numpy_core": re.compile(r"^_multiarray_umath.*\.(pyd|so)$", re.IGNORECASE),
}

FORBIDDEN_NAME_PATTERNS = (
    re.compile(r"(^|[\\/])mediapipe([\\/._-]|$)", re.IGNORECASE),
)


@dataclass
class VerificationReport:
    bundle_dir: Path
    runtime_dir: Path
    passed: bool
    checks: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def format_text(self) -> str:
        lines = [
            f"Bundle: {self.bundle_dir}",
            f"Runtime dir: {self.runtime_dir}",
            f"Status: {'OK' if self.passed else 'FAILED'}",
        ]
        if self.checks:
            lines.append("Checks:")
            lines.extend(f"  [OK] {item}" for item in self.checks)
        if self.warnings:
            lines.append("Warnings:")
            lines.extend(f"  [WARN] {item}" for item in self.warnings)
        if self.errors:
            lines.append("Errors:")
            lines.extend(f"  [ERR] {item}" for item in self.errors)
        return "\n".join(lines)


def _index_bundle_files(root: Path) -> List[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def _find_by_name(files: Sequence[Path], filename: str) -> List[Path]:
    target = filename.lower()
    return [p for p in files if p.name.lower() == target]


def _find_by_rel_suffix(
    files: Sequence[Path], root: Path, suffix: str
) -> List[Path]:
    norm_suffix = suffix.replace("\\", "/").lower()
    matches = []
    for path in files:
        rel = path.relative_to(root).as_posix().lower()
        if rel == norm_suffix or rel.endswith("/" + norm_suffix):
            matches.append(path)
    return matches


def _isolated_env(smoke_log: Path) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONSTARTUP"):
        env.pop(key, None)
    raw_path = env.get("PATH", "")
    filtered_path = []
    for entry in raw_path.split(os.pathsep):
        low = entry.lower()
        if any(tok in low for tok in ("python", ".venv", "venv", "conda", "pyenv", "poetry")):
            continue
        if entry:
            filtered_path.append(entry)
    env["PATH"] = os.pathsep.join(filtered_path)
    env["PHOTOSTUDIO_SMOKE_TEST"] = "1"
    env["PHOTOSTUDIO_SMOKE_LOG"] = str(smoke_log)
    return env


def verify_onedir_bundle(
    bundle_dir: str | Path,
    *,
    require_python_dll: Optional[re.Pattern[str]] = None,
    require_gegl_runtime: bool = False,
) -> VerificationReport:
    root = Path(bundle_dir).resolve()
    internal_dir = root / "_internal"
    runtime_dir = internal_dir if internal_dir.is_dir() else root
    report = VerificationReport(bundle_dir=root, runtime_dir=runtime_dir, passed=False)

    if not root.is_dir():
        report.errors.append(f"Каталог сборки не найден: {root}")
        return report

    exe_path = root / REQUIRED_EXE
    if not exe_path.is_file() or exe_path.stat().st_size == 0:
        report.errors.append(f"Отсутствует исполняемый файл {REQUIRED_EXE}: {exe_path}")
    else:
        report.checks.append(f"{REQUIRED_EXE} ({exe_path.stat().st_size} B)")

    files = _index_bundle_files(root)

    # 1. Изоляция от системного Python
    py_pattern = require_python_dll or REQUIRED_EXTENSION_PATTERNS["python_dll"]
    py_dlls = [p for p in files if py_pattern.match(p.name)]
    if not py_dlls:
        report.errors.append("Не найдена встроенная python3xx.dll внутри сборки")
    else:
        report.checks.append("Python DLL: " + ", ".join(p.name for p in py_dlls))

    base_libs = _find_by_name(files, "base_library.zip")
    if not base_libs:
        report.errors.append("Отсутствует base_library.zip (зависимость от внешнего Python)")
    else:
        report.checks.append(f"base_library.zip: {base_libs[0].relative_to(root)}")

    pth_files = [p for p in files if p.suffix.lower() == ".pth"]
    if pth_files:
        report.errors.append(
            "Обнаружены .pth файлы, способные ссылаться на внешнее окружение: "
            + ", ".join(str(p.relative_to(root)) for p in pth_files)
        )

    # 2. Запрет MediaPipe
    forbidden = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        if any(pat.search(rel) for pat in FORBIDDEN_NAME_PATTERNS):
            forbidden.append(rel)
    if forbidden:
        report.errors.append("Обнаружены запрещённые компоненты MediaPipe: " + ", ".join(forbidden))
    else:
        report.checks.append("MediaPipe отсутствует")

    # 3. Обязательные DLL (Qt6, LiteRT, VC++ Runtime)
    for dll_name in REQUIRED_DLLS:
        matches = _find_by_name(files, dll_name)
        if not matches:
            report.errors.append(f"Отсутствует обязательная DLL: {dll_name}")
        else:
            report.checks.append(f"DLL {dll_name}: {matches[0].relative_to(root)}")

    # 4. Qt-плагины
    for plugin_rel in REQUIRED_QT_PLUGINS:
        matches = _find_by_rel_suffix(files, root, plugin_rel)
        if not matches:
            report.errors.append(f"Отсутствует обязательный Qt-плагин: {plugin_rel}")
        else:
            report.checks.append(f"Qt plugin {plugin_rel}: {matches[0].relative_to(root)}")

    # 5. Расширения Python (.pyd)
    for label, pat in REQUIRED_EXTENSION_PATTERNS.items():
        if label == "python_dll":
            continue
        matches = [p for p in files if pat.match(p.name)]
        if not matches:
            report.errors.append(f"Отсутствует бинарное расширение ({label})")
        else:
            report.checks.append(f"Extension {label}: {matches[0].relative_to(root)}")

    # 6. Ресурсы приложения
    model_matches = _find_by_name(files, "face_landmarker.task")
    if not model_matches:
        report.errors.append("Отсутствует модель face_landmarker.task")
    else:
        model_path = model_matches[0]
        if model_path.stat().st_size < 100_000 or not zipfile.is_zipfile(model_path):
            report.errors.append(f"Повреждён файл модели face_landmarker.task: {model_path}")
        else:
            report.checks.append(
                f"face_landmarker.task ({model_path.stat().st_size} B, valid ZIP)"
            )

    formats_matches = _find_by_name(files, "formats_ru.json")
    if not formats_matches:
        report.errors.append("Отсутствует справочник форматов formats_ru.json")
    else:
        formats_path = formats_matches[0]
        try:
            data = json.loads(formats_path.read_text(encoding="utf-8"))
            formats_list = data.get("formats") if isinstance(data, dict) else None
            if not isinstance(formats_list, list) or not formats_list:
                report.errors.append("formats_ru.json не содержит непустого списка 'formats'")
            else:
                report.checks.append(f"formats_ru.json ({len(formats_list)} форматов)")
        except Exception as error:
            report.errors.append(f"Некорректный JSON в formats_ru.json: {error}")

    gegl_candidates = [root / "gegl-runtime", runtime_dir / "gegl-runtime"]
    gegl_root = next((candidate for candidate in gegl_candidates if candidate.is_dir()), None)
    if gegl_root is None:
        message = "GEGL runtime отсутствует: plasticity will not work in this bundle"
        if require_gegl_runtime:
            report.errors.append(message)
        else:
            report.warnings.append(message)
    else:
        required_runtime_paths = (
            gegl_root / "bin" / "photostudio_gegl_warp.dll",
            gegl_root / "lib" / "gegl-0.4",
            gegl_root / "lib" / "babl-0.1",
        )
        missing_runtime = [str(path.relative_to(root)) for path in required_runtime_paths
                           if not path.exists()]
        if missing_runtime:
            report.errors.append("Неполный GEGL runtime: " + ", ".join(missing_runtime))
        else:
            report.checks.append(f"GEGL runtime staged at {gegl_root.relative_to(root)}")
        manifest = gegl_root / "runtime-manifest.json"
        licenses = gegl_root / "LICENSES"
        if not manifest.is_file() or not licenses.is_dir():
            message = "GEGL runtime должен иметь runtime-manifest.json и LICENSES/"
            if require_gegl_runtime:
                report.errors.append(message)
            else:
                report.warnings.append(message)

    report.passed = not report.errors
    return report


def run_isolated_smoke_test(
    bundle_dir: str | Path,
    *,
    timeout: int = 90,
    in_place: bool = False,
) -> tuple[bool, str]:
    src = Path(bundle_dir).resolve()
    with tempfile.TemporaryDirectory(prefix="photostudio_smoke_") as tmp:
        tmp_path = Path(tmp)
        if in_place:
            run_dir = src
        else:
            run_dir = tmp_path / "PhotoStudio"
            shutil.copytree(src, run_dir)
        exe_path = run_dir / REQUIRED_EXE
        smoke_log = tmp_path / "smoke.log"
        env = _isolated_env(smoke_log)
        try:
            proc = subprocess.run(
                [str(exe_path), "--smoke-test", "--smoke-log", str(smoke_log)],
                cwd=str(tmp_path),
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            log_text = smoke_log.read_text(encoding="utf-8", errors="replace") if smoke_log.is_file() else ""
            return False, f"timeout={timeout}s\n{log_text.strip()}"
        log_text = smoke_log.read_text(encoding="utf-8", errors="replace") if smoke_log.is_file() else ""
        stdout_text = (proc.stdout or "").strip()
        stderr_text = (proc.stderr or "").strip()
        combined = "\n".join(
            part for part in (log_text.strip(), stdout_text, stderr_text) if part
        )
        ok = proc.returncode == 0 and "PHOTOSTUDIO_SMOKE_OK" in log_text
        return ok, f"returncode={proc.returncode}\n{combined}".strip()


def _configure_stdio_utf8() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(
        description="Проверка комплектности и автономности portable-сборки PhotoStudio."
    )
    parser.add_argument("bundle_dir", help="Путь к каталогу сборки (например, dist/PhotoStudio)")
    parser.add_argument(
        "--require-gegl-runtime",
        action="store_true",
        help="Блокировать проверку release bundle без complete GEGL runtime, manifest и LICENSES",
    )
    parser.add_argument(
        "--run-smoke",
        action="store_true",
        help="Запустить PhotoStudio.exe --smoke-test в изолированном окружении (Windows)",
    )
    parser.add_argument(
        "--in-place",
        action="store_true",
        help="При --run-smoke запускать из указанного каталога без копирования во временный",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=90,
        help="Таймаут ожидания дымового запуска (сек)",
    )
    args = parser.parse_args(argv)

    report = verify_onedir_bundle(
        args.bundle_dir, require_gegl_runtime=args.require_gegl_runtime
    )
    print(report.format_text())
    if not report.passed:
        return 1

    if args.run_smoke:
        if sys.platform != "win32":
            print(
                "Smoke launch skipped/unavailable: Windows executable requires win32 environment.",
                file=sys.stderr,
            )
            return 2
        ok, details = run_isolated_smoke_test(
            args.bundle_dir, timeout=args.timeout, in_place=args.in_place
        )
        print("Smoke run:")
        print(details)
        if not ok:
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
