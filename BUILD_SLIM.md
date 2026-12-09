# Сборка Windows x64 portable-версии PhotoStudio (`onedir`)

## Состав и архитектура сборки

- `face_landmarker_lite.py` — замена MediaPipe: модели из `face_landmarker.task` запускаются через LiteRT (`ai-edge-litert`), повторяя конвейер MediaPipe FaceLandmarker (детектор → повёрнутый ROI ×1.5 → 478 точек). `mediapipe` не используется и принудительно исключён в `PhotoStudio_slim.spec`.
- `OpenCV` — минимальная сборка `build_tools/cv2.cp312-win_amd64.pyd` (флаги CMake в `build_tools/opencv_cmake_flags.txt`, требует Python 3.12 x64).
- `PhotoStudio_slim.spec` — настроен на режим **`onedir`** (`EXE(..., exclude_binaries=True)` + `COLLECT(..., name="PhotoStudio")`), без жёстко прописанного пути `C:\windows\system32` (поиск VC++ Runtime выполняется по `PySide6`, `shiboken6`, каталогу Python и `%SystemRoot%\System32`).
- `build_tools/verify_onedir_build.py` — проверка наличия `PhotoStudio.exe`, `python3xx.dll`, `base_library.zip`, VC++ Runtime DLL, Qt6 DLL (`Qt6Core`, `Qt6Gui`, `Qt6Widgets`, `Qt6PrintSupport`, `Qt6Svg`), Qt-плагинов (`qwindows.dll`, `qmodernwindowsstyle.dll`, `qjpeg.dll`, `qico.dll`, `qsvg.dll`, `qsvgicon.dll`), LiteRT (`_pywrap_litert_interpreter_wrapper*.pyd`, `pywrap_litert_common.dll`), OpenCV (`cv2*.pyd`), NumPy, ресурсов (`face_landmarker.task`, `formats_ru.json`), отсутствия `mediapipe`/`.pth`, а также опциональный изолированный дымовой запуск (`--run-smoke`).
- `build_tools/package_portable_zip.py` — упаковка `dist/PhotoStudio` в portable ZIP-архив с валидацией архива и генерацией файла `.sha256`.
- GEGL Warp — единственный движок пластики. Native runtime не включён в репозиторий; для обычного пользователя перед release-сборкой нужно предоставить готовую лицензированную папку runtime через `PHOTOSTUDIO_GEGL_ROOT` (см. `docs/GEGL_WARP.md`). Без неё `PhotoStudio_slim.spec` явно предупреждает, а artifact нельзя выпускать как готовый для пластики.
- `.github/workflows/build-windows.yml` — автоматическая сборка и проверка на `windows-2022` (Python 3.12 x64) с публикацией ZIP и `.sha256` как GitHub Actions Artifacts.

`build_tools/wine_icuuc_stub.c` нужен только при экспериментальной сборке под Wine на Linux.

---

## Локальная сборка на Windows x64 (Python 3.12)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install PySide6-Essentials==6.12.1 numpy==2.5.4 ai-edge-litert==2.4.1 "pyinstaller>=6.10,<7"
Copy-Item build_tools\cv2.cp312-win_amd64.pyd .venv\Lib\site-packages\ -Force

# 1. Прогон целевых тестов сборки и регрессий (или полного набора тестов)
.\.venv\Scripts\python.exe -m unittest tests/test_build_tools.py tests/test_thumbnail_provider_winapi.py tests/test_diagnostics.py tests/test_engine_locality.py tests/test_layer_mouse_interaction.py tests/test_recovery.py tests/test_project_file.py tests/test_psphoto.py -v
# Опционально (полный набор прототипа):
.\.venv\Scripts\python.exe run_prototype_tests.py

# 2. Для поставки пластики задайте путь к заранее проверенному private runtime,
#    собранному и задокументированному по docs/GEGL_WARP.md.
$env:PHOTOSTUDIO_GEGL_ROOT = 'C:\PhotoStudio\staging\gegl-runtime'

# 3. Сборка onedir-каталога dist\PhotoStudio
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean PhotoStudio_slim.spec

# 4. Release-проверка требует bridge, GEGL/Babl plugins, manifest и LICENSES.
.\.venv\Scripts\python.exe build_tools\verify_onedir_build.py dist\PhotoStudio --require-gegl-runtime

# 5. Дымовой запуск в изолированном окружении
.\.venv\Scripts\python.exe build_tools\verify_onedir_build.py dist\PhotoStudio --run-smoke

# 6. Упаковка portable ZIP и расчёт SHA-256
.\.venv\Scripts\python.exe build_tools\package_portable_zip.py dist\PhotoStudio dist\PhotoStudio-windows-x64-portable.zip
```

Результат упаковки:
- `dist/PhotoStudio-windows-x64-portable.zip` (содержит папку `PhotoStudio/PhotoStudio.exe` и `PhotoStudio/_internal/...`);
- `dist/PhotoStudio-windows-x64-portable.zip.sha256`.

---

## Автоматическая сборка через GitHub Actions

1. Откройте вкладку **Actions** репозитория `Vbnz73/PhotoStudio` на GitHub.
2. Выберите workflow **`Build Windows x64 Portable`** (`.github/workflows/build-windows.yml`).
3. Нажмите **Run workflow** (или отправьте новый коммит в ветку `main` / `arena/*`). При ручном запуске доступны флаги `run_unit_tests` (по умолчанию `true` — целевые тесты сборки и регрессии) и `run_full_prototype_tests` (по умолчанию `false` — полный прогон `run_prototype_tests.py`).
4. Перед checkout в workflow отключается `core.autocrlf`, чтобы SVG-иконки спинбоксов сохраняли LF-окончания, совпадающие с `ui_spinbox_icons_rc.py`.
5. После завершения workflow скачайте артефакт **`PhotoStudio-windows-x64-portable`**, содержащий `PhotoStudio-windows-x64-portable.zip` и `PhotoStudio-windows-x64-portable.zip.sha256`.

---

## Автоматические проверки в workflow и скриптах

1. **Зависимости окружения:** отсутствие `mediapipe` в `pip list`, проверка импорта `cv2`, `numpy`, `PySide6.QtWidgets`, `PySide6.QtPrintSupport`, `PySide6.QtSvg`, `ai_edge_litert.interpreter`.
2. **Тесты перед сборкой:** 89 тестов (`test_build_tools.py`, `test_thumbnail_provider_winapi.py`, `test_diagnostics.py`, `test_engine_locality.py`, `test_layer_mouse_interaction.py`, `test_recovery.py`, `test_project_file.py`, `test_psphoto.py`) выполняются на `windows-2022` с Python 3.12 x64 как блокирующий шаг перед PyInstaller.
3. **Комплектность `onedir`-каталога (`verify_onedir_build.py`):**
   - `PhotoStudio.exe`, `python3xx.dll`, `base_library.zip`, отсутствие `.pth` и файлов `mediapipe`;
   - DLL: `Qt6Core.dll`, `Qt6Gui.dll`, `Qt6Widgets.dll`, `Qt6PrintSupport.dll`, `Qt6Svg.dll`, `pyside6.abi3.dll`, `shiboken6.abi3.dll`, `pywrap_litert_common.dll`, `vcruntime140.dll`, `vcruntime140_1.dll`, `vcruntime140_threads.dll`, `msvcp140.dll`;
   - Qt-плагины: `platforms/qwindows.dll`, `styles/qmodernwindowsstyle.dll`, `imageformats/qjpeg.dll`, `imageformats/qico.dll`, `imageformats/qsvg.dll`, `iconengines/qsvgicon.dll`;
   - бинарные расширения: `cv2*.pyd`, `_pywrap_litert_interpreter_wrapper*.pyd`, `_multiarray_umath*.pyd`;
   - ресурсы: `face_landmarker.task` (валидный ZIP), `formats_ru.json` (валидный JSON со списком форматов).
4. **Изолированный запуск из распакованного ZIP:**
   - распаковка ZIP во временный каталог вне репозитория;
   - очистка `PYTHONHOME`, `PYTHONPATH`, `VIRTUAL_ENV` и удаление путей Python/venv из `PATH`;
   - запуск `PhotoStudio.exe --smoke-test` (проверка показа главного окна, загрузки `formats_ru.json`, рендеринга SVG-ресурса спинбокса, загрузки `face_landmarker.task` через `ai_edge_litert` + `cv2` + `numpy`, код выхода `0` и `PHOTOSTUDIO_SMOKE_OK`);
   - запуск штатного `PhotoStudio.exe` без `--smoke-test`, проверка отсутствия досрочного падения и создания окна (`MainWindowHandle`).

---

## Ограничения и открытые вопросы

- **Среда выполнения сборки:** локальная Linux-песочница работает под Debian GNU/Linux без Windows/Wine/Python 3.12, поэтому сама Windows-сборка и упаковка ZIP выполняются на GitHub Actions runner `windows-2022` (результат публикуется как GitHub Actions Artifact, а не хранится в Git).
- **Полный набор `run_prototype_tests.py` под `QT_QPA_PLATFORM=offscreen` на `windows-2022`:** на Windows-раннере в offscreen-режиме выявились предсуществующие особенности тестов интерфейса (`test_widget_appearance.py` для стиля `windowsvista`, `test_thumbnails_ui.py::test_folder_model_waits_for_async_scans_and_updates_after_changes`, а также чувствительность `test_spinbox_appearance.py` к `core.autocrlf`), не относящиеся к сборке `PhotoStudio_slim.spec`; поэтому полный прогон вынесен в опциональный флаг `run_full_prototype_tests`.
- **Ручная проверка сценариев 1–10:** автоматический smoke-тест и проверка запуска окна подтверждают старт `PhotoStudio.exe`, загрузку форматов, SVG и LiteRT-модели на `windows-2022`, но интерактивные графические сценарии (работа кистей, печать через реальный принтер Windows, файловые диалоги, ручной прогон 1–10 на чистом пользовательском ПК без установленного Python) требуют ручной проверки готового артефакта пользователем.
- **Установщик:** на данном этапе подготавливается только portable `onedir` ZIP; отдельный установщик (Inno Setup / NSIS) не добавлялся.
