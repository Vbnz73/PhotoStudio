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
EXTRA_HOOKS = [item for item in os.environ.get("PHOTOSTUDIO_RUNTIME_HOOKS", "").replace(",", ";").split(";") if item]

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
    runtime_hooks=list(EXTRA_HOOKS),
    excludes=["tkinter"],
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


a.binaries = [entry for entry in a.binaries if not _is_system_crt(entry)]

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
