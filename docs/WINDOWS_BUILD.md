# Сборка исполняемого файла для Windows

Готовая сборка описана в `PhotoStudio.spec` в корне проекта. Файл собирает всё,
что приложение читает из каталога рядом с `main.py`, и заодно обходит отсутствие
официального хука `mediapipe` в `pyinstaller-hooks-contrib`.

## Подготовка

Windows 10/11 x64 и Python 3.12 x64 (32-битная сборка не поддерживается):

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install pyinstaller==6.22.3
```

Иконку можно добавить параметром `icon=` в `EXE(...)` в `PhotoStudio.spec` —
в репозитории файла `.ico` нет.

## Команда сборки

Из корня репозитория:

```bat
python -m PyInstaller --noconfirm PhotoStudio.spec
```

Результат — `dist\PhotoStudio\PhotoStudio.exe` и каталог `dist\PhotoStudio\_internal`.
Распространяется всегда весь каталог `PhotoStudio`: отдельно `exe` не работает.

## Варианты

По умолчанию собирается каталог без консоли — это релизный вариант. Переменные
окружения нужны только для отладки; на Windows их задают через `set` перед
командой сборки.

| Переменная | Назначение |
| --- | --- |
| `PHOTOSTUDIO_ONEFILE=1` | один файл `PhotoStudio.exe` (~155 МБ): при запуске распаковывается во временный каталог. Удобно переносить, стартует на несколько секунд медленнее |
| `PHOTOSTUDIO_CONSOLE=1` | оставить консоль, чтобы видеть трассировки при старте |
| `PHOTOSTUDIO_RUNTIME_HOOKS=a.py;b.py` | дополнительные runtime-хуки PyInstaller (диагностика содержимого бандла) |

Пример отладочной сборки в один файл с консолью:

```bat
set PHOTOSTUDIO_ONEFILE=1
set PHOTOSTUDIO_CONSOLE=1
python -m PyInstaller --noconfirm PhotoStudio.spec
```

## Что попадает в бандл и почему

- `face_landmarker.task` и `formats_ru.json` кладутся в корень бандла. Код ищет
  их через `os.path.dirname(os.path.abspath(__file__))`, а у замороженного
  приложения это `sys._MEIPASS` — то есть каталог `_internal` (или временный
  каталог one-file). Правки в `main.py` под сборку не потребовались.
- `format_preview.png` (образец для предпросмотра формата) в репозитории нет;
  приложение в этом случае просто показывает пустой предпросмотр.
- `mediapipe` разбирается по файловой системе (`collect_package`), а не
  `collect_all()`: `collect_all` импортирует пакет, а импорт `mediapipe` тянет
  `sounddevice` и PortAudio. В бандл идут 101 модуль, `libmediapipe.dll` и
  5 файлов данных (в том числе `.pyd`-обёртки и данные моделей).
- Метаданные дистрибутива `mediapipe` копируются (`copy_metadata`), иначе
  `importlib.metadata.version("mediapipe")` падает внутри бандла.
- `vcruntime140*.dll` и `msvcp140*.dll` добавляются явным поиском рядом с
  `python.exe` и в `System32`, чтобы сборка работала на машине без
  Visual C++ Redistributable.
- Иконки spinbox уже скомпилированы в `ui_spinbox_icons_rc.py`, поэтому
  `resources/*.qrc` в сборку не добавляются.
- `tkinter` исключён: он тянется зависимостями и занимает ~10 МБ.
- Из `a.binaries` вычищаются `ucrtbase.dll` и `api-ms-win-*`, если они приехали
  из `System32` (актуально только для сборки под Wine; на Windows фильтр не
  убирает ничего).

## Быстрая проверка результата

1. `PhotoStudio.exe` открывает окно «Фотографии на документы».
2. `%LOCALAPPDATA%\PhotoStudio\diagnostics.log` содержит событие `app.start` с
   версиями `qt`, `opencv`, `numpy` — значит бандл нашёл `_MEIPASS` и конфиг.
3. Определение лица работает (файл модели лежит в `_internal\`).
4. Свои форматы пишутся в `%APPDATA%\PhotoStudio\formats_custom.json` — этот
   каталог доступен на запись и в one-file варианте, в отличие от каталога рядом
   с `exe` (для Program Files без прав администратора запись туда не нужна).

## Замечания

- Файл не подписан: SmartScreen и антивирусы могут предупреждать о неизвестном
  издателе. Каталог-сборка (`onedir`) вызывает меньше ложных срабатываний, чем
  one-file, который распаковывает архив во временный каталог.
- Отладочные сообщения в `main.py` (`ФАЙЛ ФОРМАТОВ:`, `Порог Otsu:`) в
  windowed-сборке молчат (`sys.stdout` отсутствует), но в консольной сборке на
  западной Windows падают с `UnicodeEncodeError` из-за кириллицы в кодировке
  консоли. Для консольной сборки запускайте так:
  `cmd /c "chcp 65001 && set PYTHONIOENCODING=utf-8 && PhotoStudio.exe"`.
- `head_top_debug.png` (снимок отладки поиска макушки) записывается в каталог
  `_MEIPASS`, то есть во временный каталог при one-file сборке; в каталоге
  ProgramFiles запись молча не получается (`try/except`).
