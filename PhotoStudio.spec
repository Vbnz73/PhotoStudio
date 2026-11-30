# -*- coding: utf-8 -*-
"""Сборка PhotoStudio в исполняемый файл Windows (PyInstaller 6).

Запуск из корня репозитория на Windows, где установлены версии из
`requirements.txt`:

    python -m PyInstaller --noconfirm PhotoStudio.spec

Результат: `dist/PhotoStudio/PhotoStudio.exe` рядом с каталогом `_internal`.

Переменные окружения — только для диагностических сборок; релизионная сборка
их не задаёт:

    PHOTOSTUDIO_ONEFILE=1          один файл вместо каталога
    PHOTOSTUDIO_CONSOLE=1          оставить консоль (трассировки при старте)
    PHOTOSTUDIO_SLIM=1             выкинуть неизвлекаемое: Qt-модули QML/Quick/
                                   SVG/сеть, софтверный OpenGL, matplotlib и PIL,
                                   кодек видео для cv2, лишние переводы Qt
    PHOTOSTUDIO_RUNTIME_HOOKS=a.py;b.py
                                   дополнительные runtime-хуки PyInstaller
"""

import os
import sys
from pathlib import Path

APP_NAME = "PhotoStudio"
ENTRY_SCRIPT = "main.py"
ROOT = Path(SPECPATH).resolve()

ONEFILE = os.environ.get("PHOTOSTUDIO_ONEFILE") == "1"
CONSOLE = os.environ.get("PHOTOSTUDIO_CONSOLE") == "1"
SLIM = os.environ.get("PHOTOSTUDIO_SLIM") == "1"
EXTRA_HOOKS = [item for item in os.environ.get("PHOTOSTUDIO_RUNTIME_HOOKS", "").replace(",", ";").split(";") if item]
SLIM_HOOK = str(ROOT / "packaging" / "slim_runtime_hook.py")

# --- slim-режим: что выкидываем и почему это безопасно ---------------------
# Приложение использует QtCore/QtGui/QtWidgets/QtPrintSupport, cv2 (только
# imgproc/core), numpy и mediapipe.tasks.vision. Всё перечисленное ниже
# приезжает в бандл хуками PyInstaller и зависимостями mediapipe, но кодом
# приложения не вызывается. Проверка — в docs/WINDOWS_BUILD.md.

# Пакеты-иждивенцы: matplotlib нужен лишь для того, чтобы импорт
# mediapipe.tasks.python.vision не падал (drawing_utils делает
# `import matplotlib.pyplot` на уровне модуля) — его подменяет SLIM_HOOK.
# certifi не исключаем: mediapipe импортирует его при загрузке пакета.
SLIM_EXCLUDES = (
    "matplotlib", "contourpy", "kiwisolver", "cycler", "pyparsing",
    "fontTools", "tzdata", "PIL", "ssl", "unittest", "pydoc_data",
)

# Отдельные файлы: софтверный OpenGL, QML/Quick, SVG, виртуальная клавиатура,
# сеть/TLS (приложение не работает с сетью), кодек видео для cv2 (видео ни
# где не читается), QtTest.
SLIM_DROP_NAMES = (
    "opengl32sw.dll",
    "qt6quick.dll", "qt6qml.dll", "qt6qmlmodels.dll", "qt6qmlmeta.dll",
    "qt6qmlworkerscript.dll", "qt6qmldebug.dll", "qt6network.dll", "qt6svg.dll",
    "qt6opengl.dll", "qt6openglwidgets.dll", "qt6virtualkeyboard.dll",
    "libcrypto-3.dll", "libssl-3.dll", "libssl-3-x64.dll",
    "qtnetwork.pyd", "qtsvg.pyd", "qtquick.pyd", "qtquickwidgets.pyd",
    "qtopengl.pyd", "qtopenglwidgets.pyd", "qtqml.pyd", "qtvirtualkeyboard.pyd",
    "qttest.pyd", "qtxml.pyd", "qtconcurrentrun.pyd",
)
# Qt6Pdf намеренно остаётся: печать в PDF идёт через QPrinter, и терять её
# ради 4 МБ нельзя.
SLIM_DROP_NAME_PREFIXES = ("opencv_videoio_ffmpeg", "qt6quick3d", "qt6rhi")

# Каталоги плагинов целиком и конкретные плагины форматов. Платформу qwindows,
# стиль qmodernwindowsstyle (от него зависят флаги окон меню), qoffscreen (нужен
# для тестов) и imageformats qjpeg/qtiff/qwebp оставляем: приложение открывает
# «*.jpg *.jpeg *.png *.bmp *.webp *.tif *.tiff», PNG и BMP встроены в Qt6Gui.
SLIM_DROP_DEST_PREFIXES = (
    "pyside6/plugins/tls", "pyside6/plugins/networkinformation",
    "pyside6/plugins/iconengines", "pyside6/plugins/platforminputcontexts",
    "pyside6/plugins/generic", "pyside6/qml", "pyside6/qt/qml",
)
SLIM_DROP_PLUGIN_NAMES = (
    "qdirect2d.dll", "qminimal.dll", "qsvg.dll", "qpdf.dll", "qgif.dll",
    "qicns.dll", "qico.dll", "qtga.dll", "qwbmp.dll", "qsvgicon.dll",
)

# Переводы Qt нужны только два: русский для стандартных кнопок диалогов и
# английский как запасной.
SLIM_KEPT_TRANSLATIONS = ("qtbase_ru.qm", "qt_ru.qm", "qtbase_en.qm", "qt_en.qm")


def slim_reject(entry):
    """True, если файл в slim-сборке не нужен.

    Записи ``a.binaries``/``a.datas`` у PyInstaller — кортежи
    ``(пункт_назначения_в_бандле, исходный_файл, тип)``, поэтому сравниваем с
    началом пути, а не с именем исходника.
    """
    try:
        destination = str(entry[0])
    except (TypeError, IndexError, KeyError):
        return False
    lowered = destination.lower().replace("\\", "/")
    name = lowered.rsplit("/", 1)[-1]
    parent = lowered[: len(lowered) - len(name) - 1] if "/" in lowered else ""
    if name in SLIM_DROP_NAMES or name in SLIM_DROP_PLUGIN_NAMES:
        return True
    if name.startswith(SLIM_DROP_NAME_PREFIXES):
        return True
    if parent.startswith(SLIM_DROP_DEST_PREFIXES):
        return True
    if parent.endswith("translations") and name not in SLIM_KEPT_TRANSLATIONS:
        return True
    return False

# Пакеты, которые нужно унести в бандл целиком (данные, нативные библиотеки и
# все подмодули). collect_all() для них не подходит: он импортирует пакет, а
# импорт mediapipe тянет sounddevice -> PortAudio; вместо импорта пакет
# разбирается по файловой системе — результат тот же, но без выполнения кода.
COLLECTED_PACKAGES = ("mediapipe",)

# Метаданные дистрибутивов, которые читаются через importlib.metadata.
COPIED_METADATA = ("mediapipe",)

# Файлы приложения, которые код ищет рядом с main.py
# (os.path.dirname(os.path.abspath(__file__))). У замороженного приложения это
# sys._MEIPASS, поэтому пункт назначения — корень бандла.
APP_DATA_FILES = ("face_landmarker.task", "formats_ru.json")

# Библиотеки рантайма MSVC. Обычно их находит сам PyInstaller рядом с
# python.exe; поиск добавлен, чтобы сборка не потеряла библиотеки, лежащие
# только в System32.
VC_RUNTIME_DLLS = (
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "concrt140.dll",
)


def package_directory(package):
    """Каталог пакета без импорта самого пакета."""
    from PyInstaller.utils.hooks import get_package_paths

    return Path(get_package_paths(package)[1])


def collect_package(package):
    base = package_directory(package)
    collected_datas, collected_binaries, collected_imports = [], [], []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(base.parent)
        if "__pycache__" in relative.parts:
            continue
        if any(part in ("test", "tests") for part in relative.parts[:-1]):
            continue
        destination = str(relative.parent).replace(os.sep, "/")
        if path.suffix == ".py":
            module_parts = list(relative.parts)
            if module_parts[-1] == "__init__.py":
                module_parts.pop()
            else:
                module_parts[-1] = path.stem
            collected_imports.append(".".join(module_parts))
        elif path.suffix in (".dll", ".pyd", ".so", ".dylib"):
            collected_binaries.append((str(path), destination))
        else:
            collected_datas.append((str(path), destination))
    return collected_datas, collected_binaries, collected_imports


datas, binaries, hiddenimports = [], [], []

for name in APP_DATA_FILES:
    source = ROOT / name
    if not source.is_file():
        raise SystemExit(f"PhotoStudio.spec: не найден обязательный файл {source}")
    datas.append((str(source), "."))
# format_preview.png (картинка предпросмотра формата) в репозитории нет;
# приложение реагирует штатно — пустой предпросмотр без ошибки.

for package in COLLECTED_PACKAGES:
    try:
        package_datas, package_binaries, package_imports = collect_package(package)
    except Exception as error:
        print(f"PhotoStudio.spec: {package} разобран не был ({error}); работают только стандартные хуки")
        continue
    if not package_binaries:
        print(f"PhotoStudio.spec: в {package} нет нативных библиотек — проверьте установку пакета")
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports
    print(
        f"PhotoStudio.spec: {package} — модулей {len(package_imports)}, "
        f"библиотек {len(package_binaries)}, данных {len(package_datas)}"
    )

try:
    from PyInstaller.utils.hooks import copy_metadata

    for package in COPIED_METADATA:
        datas += copy_metadata(package)
except Exception as error:
    print(f"PhotoStudio.spec: метаданные не добавлены ({error})")

search_dirs = [Path(sys.prefix), Path(sys.executable).parent]
system_root = os.environ.get("SYSTEMROOT")
if system_root:
    search_dirs.append(Path(system_root) / "System32")
for name in VC_RUNTIME_DLLS:
    for directory in search_dirs:
        candidate = directory / name
        try:
            # Файл-заглушка Wine (несколько килобайт) в бандл класть нельзя.
            suitable = candidate.is_file() and candidate.stat().st_size > 65536
        except OSError:
            suitable = False
        if suitable:
            binaries.append((str(candidate), "."))
            break

a = Analysis(
    [str(ROOT / ENTRY_SCRIPT)],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=([SLIM_HOOK] if SLIM else []) + list(EXTRA_HOOKS),
    excludes=sorted({"tkinter"} | set(SLIM_EXCLUDES if SLIM else ())),
)

def _is_system_crt(entry):
    """True для UCRT и API-set, приехавших из System32.

    В диагностической сборке под Wine эти файлы лежат в System32 только потому,
    что их добавил туда сам Wine-профиль. На Windows 10/11 UCRT — компонент
    системы, и в бандле он не нужен; на обычной машине для сборки фильтр не
    убирает ничего (PyInstaller системные DLL и так не берёт).
    """
    try:
        name, source = entry[0], entry[1]
    except (TypeError, IndexError, KeyError):
        return False
    lowered = str(name).lower()
    in_system = "windows/system32" in str(source).lower().replace("\\", "/")
    return in_system and (lowered == "ucrtbase.dll" or lowered.startswith("api-ms-win-"))


def _foreign_platform_binary(entry):
    """True для ELF-библиотек: в wheels иногда лежат macOS/Linux-файлы рядом с
    Windows-двоичными (например libportaudio.dylib у sounddevice). Под Windows
    они не загружаются, а в бандл попадают хуком пакета."""
    try:
        destination = str(entry[0]).lower()
    except (TypeError, IndexError, KeyError):
        return False
    return destination.endswith((".so", ".dylib", ".dll.so"))


a.binaries = [entry for entry in a.binaries if not _is_system_crt(entry)]
a.datas = [entry for entry in a.datas if not _is_system_crt(entry)]
for attribute in ("binaries", "datas"):
    kept = [entry for entry in getattr(a, attribute) if not _foreign_platform_binary(entry)]
    removed = len(getattr(a, attribute)) - len(kept)
    if removed:
        print(f"PhotoStudio.spec: убраны не-Windows библиотеки ({attribute}): {removed}")
    setattr(a, attribute, kept)

if SLIM:
    dropped = 0
    for attribute in ("binaries", "datas"):
        collected = getattr(a, attribute)
        kept = [entry for entry in collected if not slim_reject(entry)]
        dropped += len(collected) - len(kept)
        setattr(a, attribute, kept)
    print(f"PhotoStudio.spec: PHOTOSTUDIO_SLIM — убрано файлов: {dropped}")

pyz = PYZ(a.pure)


if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        name=APP_NAME,
        debug=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=CONSOLE,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=APP_NAME,
        debug=False,
        strip=False,
        upx=False,
        console=CONSOLE,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name=APP_NAME,
    )
