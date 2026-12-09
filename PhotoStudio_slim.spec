# -*- mode: python ; coding: utf-8 -*-
# Облегчённая portable-сборка PhotoStudio (Windows x64, onedir):
# Qt6 Essentials, минимальная OpenCV (core/imgproc/imgcodecs),
# LiteRT (ai-edge-litert) вместо MediaPipe.

import importlib.util
import os
import re
import sys


def _package_dir(module_name: str) -> str:
    spec = importlib.util.find_spec(module_name)
    if spec is None:
        return ""
    if spec.submodule_search_locations:
        return os.path.abspath(next(iter(spec.submodule_search_locations)))
    if spec.origin:
        return os.path.dirname(os.path.abspath(spec.origin))
    return ""


def _vcruntime_search_dirs() -> list[str]:
    candidates = [
        _package_dir("PySide6"),
        _package_dir("shiboken6"),
        os.path.dirname(os.path.abspath(sys.executable)),
        os.path.abspath(sys.base_prefix),
        os.path.abspath(sys.prefix),
    ]
    if sys.platform == "win32":
        sys_root = (
            os.environ.get("SystemRoot")
            or os.environ.get("WINDIR")
            or r"C:\Windows"
        )
        candidates.append(os.path.join(sys_root, "System32"))
    seen = set()
    dirs = []
    for path in candidates:
        if not path:
            continue
        norm = os.path.normcase(os.path.abspath(path))
        if norm not in seen and os.path.isdir(path):
            seen.add(norm)
            dirs.append(path)
    return dirs


def _collect_vcruntime_dlls() -> list[tuple[str, str]]:
    wanted = (
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "vcruntime140_threads.dll",
        "msvcp140.dll",
        "msvcp140_1.dll",
        "msvcp140_2.dll",
        "msvcp140_codecvt_ids.dll",
        "concrt140.dll",
    )
    search_dirs = _vcruntime_search_dirs()
    collected = []
    for name in wanted:
        for directory in search_dirs:
            candidate = os.path.join(directory, name)
            if os.path.isfile(candidate):
                collected.append((candidate, "."))
                break
    return collected


_SPEC_DIR = os.path.dirname(os.path.abspath(SPEC))
_EXTRA_DLLS = _collect_vcruntime_dlls()
_GEGL_RUNTIME_ROOT = os.environ.get(
    "PHOTOSTUDIO_GEGL_ROOT", os.path.join(_SPEC_DIR, "gegl-runtime")
)
_GEGL_RUNTIME_DATAS = []
if os.path.isdir(_GEGL_RUNTIME_ROOT):
    from PyInstaller.building.datastruct import Tree

    _bridge = os.path.join(_GEGL_RUNTIME_ROOT, "bin", "photostudio_gegl_warp.dll")
    if not os.path.isfile(_bridge):
        raise RuntimeError(
            "PHOTOSTUDIO_GEGL_ROOT must contain bin/photostudio_gegl_warp.dll"
        )
    _GEGL_RUNTIME_DATAS = Tree(_GEGL_RUNTIME_ROOT, prefix="gegl-runtime")
else:
    print(
        "WARNING: no staged GEGL runtime; this artifact will not provide "
        "working plasticity until gegl-runtime is supplied"
    )

a = Analysis(
    ["main.py"],
    pathex=[_SPEC_DIR],
    binaries=_EXTRA_DLLS,
    datas=[("face_landmarker.task", "."), ("formats_ru.json", ".")]
    + _GEGL_RUNTIME_DATAS,
    hiddenimports=[
        "ai_edge_litert",
        "ai_edge_litert._pywrap_litert_interpreter_wrapper",
        "ai_edge_litert.interpreter",
        "ai_edge_litert.metrics_interface",
        "ai_edge_litert.metrics_portable",
        "PySide6.QtSvg",
        "background_brush",
        "background_editor",
        "brush_geometry",
        "clothing_catalog",
        "clothing_import",
        "cv2",
        "develop_engine",
        "diagnostics",
        "document_history",
        "eraser_engine",
        "face_landmarker_lite",
        "gegl_warp_backend",
        "history_panel",
        "layer_interaction",
        "layer_recipe",
        "markup_view",
        "mask_feather",
        "numpy",
        "photo_document",
        "photo_export",
        "photo_grid",
        "print_layout",
        "print_layout_ui",
        "print_physical",
        "print_template",
        "processing_controller",
        "processing_section",
        "psphoto",
        "recovery",
        "shiboken6",
        "smart_guides",
        "thumbnail_provider",
        "tool_compat",
        "tool_dispatcher",
        "tool_registry",
        "ui_appearance",
        "ui_spinbox_icons_rc",
        "warp_engine",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=["rth_utf8.py"],
    excludes=[
        "tkinter", "matplotlib", "PIL", "mediapipe", "pytest", "IPython",
        "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets", "PySide6.QtDBus", "PySide6.QtSql", "PySide6.QtXml",
        "PySide6.QtConcurrent", "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtUiTools",
        "ai_edge_litert.aot", "ai_edge_litert.tools", "ai_edge_litert.litert_model",
        "ai_edge_litert.compiled_model", "ai_edge_litert.environment",
        "ai_edge_litert.tensor_buffer", "ai_edge_litert.hardware_accelerator",
        "tqdm", "google.protobuf", "ml_dtypes", "pydoc", "xmlrpc", "lib2to3",
        "sqlite3", "multiprocessing.dummy", "doctest", "_hashlib", "_ssl", "ssl",
    ],
    noarchive=False,
    optimize=0,
)

DROP = [
    r"opengl32sw\.dll$", r"Qt6Pdf\.dll$", r"Qt6Network\.dll$", r"Qt6Qml", r"Qt6Quick",
    r"Qt6OpenGL", r"Qt6VirtualKeyboard",
    r"plugins[\\/]imageformats[\\/]q(pdf|icns|tga|wbmp)\.dll$",
    r"plugins[\\/]platforms[\\/]q(minimal|offscreen|direct2d)\.dll$",
    r"plugins[\\/](tls|networkinformation|platforminputcontexts|generic|qmltooling|designer|sqldrivers|vectorimageformats)[\\/]",
    r"PySide6[\\/]translations[\\/]",
    r"libLiteRtWebGpuAccelerator\.dll$", r"ai_edge_litert[\\/]tools[\\/]",
    r"apply_plugin_main\.exe$", r"libLiteRt\.dll$", r"libcrypto-3\.dll$", r"libssl-3\.dll$",
]
_drop = [re.compile(p, re.I) for p in DROP]


def keep(entry):
    dest = entry[0]
    src = entry[1] or ""
    return not any(p.search(dest) or p.search(src) for p in _drop)


a.binaries = [e for e in a.binaries if keep(e)]
a.datas = [e for e in a.datas if keep(e)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PhotoStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PhotoStudio",
)
