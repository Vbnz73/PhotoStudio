# -*- mode: python ; coding: utf-8 -*-
# Облегчённая сборка PhotoStudio: Qt Essentials, минимальная OpenCV
# (core/imgproc/imgcodecs), LiteRT вместо MediaPipe.
import os
import re

SYS32 = r"C:\windows\system32"

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[
        (os.path.join(SYS32, "vcruntime140_threads.dll"), "."),
        (os.path.join(SYS32, "vcruntime140_1.dll"), "."),
        (os.path.join(SYS32, "msvcp140.dll"), "."),
    ],
    datas=[("face_landmarker.task", "."), ("formats_ru.json", ".")],
    hiddenimports=[],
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
    r"plugins[\\/](tls|networkinformation|platforminputcontexts|generic|qmltooling)[\\/]",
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
    a.binaries,
    a.datas,
    [],
    name="PhotoStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
)
