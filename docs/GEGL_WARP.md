# GEGL Warp — единственный движок пластики

## Архитектура и поведение

`warp_engine.py` — узкий Python-фасад над `gegl_warp_backend.py`; любая
ненейтральная деформация выполняется только нативным GEGL Warp ABI v2.
Legacy CPU-пути, выбор движка и автоматическое переключение при ошибке
удалены. Если DLL, ABI, плагины или обработка недоступны, PhotoStudio
показывает предупреждение, пишет причину в `diagnostics.log` и не подменяет
результат другим алгоритмом.

Один пользовательский жест `press → move* → release` сериализуется одним
упорядоченным `points`-путём и одной записью истории. Пустой клик не создаёт
запись; каждый завершённый мазок отменяется/повторяется отдельно. Alt меняет
знак силы. UI-параметры кисти сохранены: сила переводится из исторического
диапазона 0–60 в signed GEGL percent (`[-100, 100]`), радиус задаётся в
пикселях изображения. Старых проектов с прежним форматом мазков в текущем
наборе пользовательских данных нет; неожиданная запись без `points` считается
ошибкой рецепта, а не запускает Legacy.

C ABI описан в `build_tools/gegl_warp_bridge_v2.h`. GEGL возвращает итоговое
RGBA-изображение и фактическое float2-поле `gegl:warp`, используемое
`gegl:map-relative`. Координаты масок, слоёв и инструментов берут то же поле
через `displacement_for_recipe`; для дробных координат применяется билинейная
выборка. Source position равен output position плюс field. Отдельной CPU
формулы деформации нет.

## Диагностика и ошибки

После успешного вызова ABI v2 журнал фиксирует `warp.gegl_processed`, размеры,
число мазков и elapsed milliseconds. Ошибка загрузки/probe/обработки фиксирует
`warp.gegl_failed` с этапом, типом и подробностью; контроллер показывает
понятное предупреждение и сохраняет предыдущий отображённый кадр, где это
возможно. Лог PhotoStudio находится в `%LOCALAPPDATA%\PhotoStudio\diagnostics.log`
(при отсутствии переменных Windows — в домашнем каталоге пользователя,
`PhotoStudio/diagnostics.log`). Загрузка проверяется не только по наличию DLL:
`availability()` вызывает небольшой нативный ABI v2 probe, проверяющий реальную
warp/map-relative деформацию.

## Разработка: сборка bridge в Windows/MSYS2 UCRT64

Установить в UCRT64 окружении как минимум `mingw-w64-ucrt-x86_64-toolchain`,
`mingw-w64-ucrt-x86_64-cmake`, `mingw-w64-ucrt-x86_64-ninja`,
`mingw-w64-ucrt-x86_64-pkgconf`, GEGL 0.4 и Babl development packages той же
архитектуры. В shell UCRT64 проверить `g++`, `cmake`, `ninja`, `pkg-config` и
`pkg-config --modversion gegl-0.4`.

```bash
cmake -S build_tools -B build-gegl -G Ninja \
  -DCMAKE_PREFIX_PATH=/ucrt64
cmake --build build-gegl --config Release
ctest --test-dir build-gegl --output-on-failure
```

Для ручного запуска source checkout задайте приватный runtime root (корень,
содержащий `bin/`, `lib/gegl-0.4/`, `lib/babl-0.1/`):

```powershell
$env:PHOTOSTUDIO_GEGL_ROOT = 'C:\PhotoStudio\gegl-runtime'
# Необязательно: путь к bridge, если он не в <root>\bin.
$env:PHOTOSTUDIO_GEGL_BRIDGE = 'C:\PhotoStudio\gegl-runtime\bin\photostudio_gegl_warp.dll'
python main.py
```

Переключателя движка нет. В packaged onedir приложении без явного override
автоматически используется каталог `gegl-runtime` рядом
с `PhotoStudio.exe` либо в PyInstaller `_internal/gegl-runtime`. Loader на Windows регистрирует частные
DLL search directories через `os.add_dll_directory`, загружает GLib, GObject,
Babl и GEGL до handshake, а для инициализации задаёт GEGL_PATH и BABL_PATH.
Системный `PATH` не меняется.

## Windows-поставка runtime

Наличие GEGL в установленном MSYS2 UCRT64 не делает PhotoStudio переносимым и
не является приемлемой runtime-зависимостью обычного пользователя. Для
релизного onedir/ZIP нужна отдельная заранее собранная и проверенная частная
папка `gegl-runtime`, рядом с `PhotoStudio.exe`, со структурой:

```text
PhotoStudio/
  PhotoStudio.exe
  gegl-runtime/
    bin/photostudio_gegl_warp.dll
    bin/<GEGL, Babl, GLib и transitively required DLLs>
    lib/gegl-0.4/<required GEGL operation plugins>
    lib/babl-0.1/<required Babl extensions>
    LICENSES/...
    runtime-manifest.json
```

`PhotoStudio_slim.spec` умеет включить runtime, если сборочная машина передаёт
`PHOTOSTUDIO_GEGL_ROOT` или держит staged `gegl-runtime/` в корне исходников.
Папка должна быть подготовлена из одной зафиксированной x64 UCRT64-сборки,
содержать bridge и все транзитивные DLL/operation plugins, а также
`runtime-manifest.json` с точными версиями GEGL/Babl/GLib, source packages и
hashes, target UCRT64/compiler runtime, bridge build commit, hashes DLL/plugin
файлов и лицензиями/notices с источниками и соответствующими source/offer
обязательствами. Release verifier требует manifest и `LICENSES/`; это не
лицензирующее заключение. Не следует копировать весь MSYS2 `bin` или плагины
без разбора. До публикации обычного
portable ZIP обязательны ABI probe и warp-тесты уже из распакованного ZIP на
чистой Windows-машине без MSYS2, Python и внешнего GEGL.

В checkout нет такого runtime bundle и manifest. Поэтому текущая поддержка
упаковки только задаёт структуру и путь; существующий Windows artifact без
staged runtime **не является готовой поставкой пластики**. Сам исходный Python
проект, C++ bridge и тесты остаются частью репозитория.

## Тесты

- `tests/test_gegl_warp_backend_contract.py`: ctypes layouts, диапазоны,
  валидация и явная недоступность DLL.
- `tests/test_warp_polyline.py`: native ABI load/probe, один и несколько
  мазков, signed direction, защита, alpha, нейтральность, соответствие поля
  обработанным координатам, ошибка без fallback. Интеграционные тесты
  пропускаются, если native GEGL runtime не установлен.
- `tests/test_warp_stroke_history.py`: отдельная запись, отмена/повтор
  каждого мазка, пустой клик и сериализация; для истории используется тестовый
  identity ABI stub, поэтому эти проверки не являются нативным GEGL тестом.
- `tests/test_gegl_warp_bridge_resources.cpp`: native lifecycle smoke test
  для ABI v2; запускается через CTest после сборки.

Нативный DLL build, запуск CTest и ручные Windows-сценарии считаются
подтверждёнными только по фактическому результату соответствующего окружения.
