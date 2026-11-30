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
| `PHOTOSTUDIO_SLIM=1` | выкинуть из бандла то, что код приложения не вызывает: 392 → 278 МБ (one-file 153 → 105 МБ) |
| `PHOTOSTUDIO_CONSOLE=1` | оставить консоль, чтобы видеть трассировки при старте |
| `PHOTOSTUDIO_RUNTIME_HOOKS=a.py;b.py` | дополнительные runtime-хуки PyInstaller (диагностика содержимого бандла) |

### Что убирает `PHOTOSTUDIO_SLIM=1` и чем это оплачено

Убираются только те части зависимостей, которые никто в проекте не вызывает
(проверено по всем `cv2.*`/`from PySide6...`/`import ...` в модулях проекта):

| Что уходит | Размер | Что перестаёт работать |
| --- | --- | --- |
| `opencv_videoio_ffmpeg*.dll` | 29 МБ | чтение видео через `cv2.VideoCapture` (приложение читает только фотографии) |
| QML/Quick, `Qt6OpenGL`, `Qt6Svg`, виртуальная клавиатура, `Qt6Network` + TLS-бэкенды | ~35 МБ | `PySide6.QtQml/QtQuick/QtNetwork/QtSvg/QtOpenGL`; сеть приложению не нужна |
| `opengl32sw.dll` | 20 МБ | софтверный OpenGL-rast для Qt Quick; виджетам на растре не нужен |
| matplotlib, PIL, contourpy, kiwisolver, tzdata | ~26 МБ | `mediapipe...drawing_utils` (визуализация сетей keypoints); вместо matplotlib в бандл кладётся `packaging/slim_runtime_hook.py`, и вызовы рисования поднимают `NotImplementedError` с объяснением |
| переводы Qt, кроме `qtbase_ru/qt_ru` (+en) | 7 МБ | локализация стандартных диалогов на 90 других языков |
| лишние imageformats-плагины (`qgif`, `qico`, `qsvg`, `qpdf`, `qtga`, `qwbmp`), `iconengines`, `generic` (тач-устройства), `platforminputcontexts` | ~3 МБ | открытие GIF/ICO/SVG/PDF как картинок; `QTouchDevice`/жесты Qt |
| `libcrypto`/`libssl`, модуль `ssl` | ~6 МБ | исходящие HTTPS-соединения из Python |

Сознательно **осталось**: `Qt6Pdf.dll` (печать в PDF через `QPrinter`, `print_physical.py`
проверяет `OutputFormat.PdfFormat`), `platforms/qwindows.dll`, `styles/qmodernwindowsstyle.dll`
(от него зависят флаги окон меню на Windows 11), `platforms/qoffscreen.dll` для тестов,
`imageformats/qjpeg|qtiff|qwebp` — под фильтры «Открыть изображение» и экспорт JPEG.

Режим включается явно, а не по умолчанию: если в проекте появится чтение SVG-иконок,
GIF или видео, slim-бандл молча лишит их декодера, и собирать заново придётся без флага.

### Что ещё можно сжать и чего нельзя

- `opencv-contrib-python` → `opencv-python-headless` даёт −26 МБ (замерено по колесу
  5.0.0.93: `cv2.pyd` 81.9 МБ против 107.7 МБ): в коде приложения нет ни одного
  contrib-вызова (`ximgproc`, `xfeatures2d`, `aruco`, `bgsegm`, `tracking`) и нет
  ни одного вызова у mediapipe. Потребуется правка `requirements.txt`, поэтому
  в спецификацию не внесено.
- UPX (`upx=True` в `EXE`/`COLLECT`) обычно даёт ещё −30…40 % по файлам, но сильно
  повышает риск ложных срабатываний антивирусов; в этом окружении UPX не проверялся.
- Дальше уменьшать нечего: `libmediapipe.dll` 66 МБ, `cv2.pyd` 82–108 МБ,
  `libscipy_openblas64` 20 МБ, Qt (Core/Gui/Widgets/PrintSupport) 48 МБ и Python 3.12
  ~15 МБ — это самодостаточность сборки. Чтобы получить десятки мегабайт, нужно
  менять состав зависимостей (другой бэкенд разметки лица вместо MediaPipe, отказ от
  OpenCV в пользу numpy/Qt), а не упаковку.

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
