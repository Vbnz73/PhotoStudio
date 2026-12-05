# PhotoStudio — целевая архитектура: единая история, производительность и неразрушающая обработка

**Дата:** 2026-12-06
**Статус:** предложение на обсуждение. Код проекта не изменён, PR не создан, ветки не сливались.
**Текущая ветка сессии:** `arena/1a8d7608-photostudio` от `main` (`952e835f`).
**Предыдущий аудит:** `docs/AUDIT_2026-12-06.md` на ветке `origin/arena/d0fc4d89-photostudio` (`1973cbb`, код — `9ce58de6`).
**Режим:** исследование, проверка и архитектурное предложение. Реализация — отдельным этапом после согласования.

> **Важное замечание о ветках.** Ветка `main` (`952e835f`) содержит только начальный коммит: 7 файлов (`main.py`, `markup_view.py`, `photo_document.py`, `photo_grid.py`, `thumbnail_provider.py`, `mask_feather.py`, `requirements.txt`). В ней **нет** истории, `WarpEngine`, `CompositeRenderer._processed_layer`, `render_region`, `TilePatchDelta`, `.psphoto`, `recovery.py` и раздела «Обработка». Весь актуальный код, на который ссылается предыдущий аудит и это предложение, находится на `origin/arena/d0fc4d89-photostudio` (`1973cbb`). Все проверки ниже выполнены по этому срезу (извлечён в `/tmp/ps_prev` без переключения ветки). Перед реализацией потребуется решение о синхронизации веток (см. §12, Вопрос 1). До этого решения настоящий документ — только предложение.

---

## 0. Как читать этот документ

В задании требуется отделять факты, выводы и предположения. Ниже используется маркировка:

| Метка | Значение |
|---|---|
| **[Ф]** | Подтверждённый факт: прочитан в исходном коде с указанием файла/класса/метода или воспроизведён запуском в этой песочнице с описанной методикой. |
| **[В]** | Архитектурный вывод: обоснованное следствие из фактов и/или из изученных проектов. |
| **[Г]** | Гипотеза/предположение, не подтверждённое кодом или измерением. Требует проверки на целевом ПК. |

Все внешние ссылки на исходники содержат путь к файлу, класс/метод и commit, на котором проверено. Для PhotoStudio — `origin/arena/d0fc4d89-photostudio` (`1973cbb` / код `9ce58de6`), если не указано иное. Для внешних проектов — commit `master`/`main` на 2026-12-06 (см. §3).

---

## 1. Краткая карта текущей архитектуры PhotoStudio

### 1.1. Что реально существует

**На `main` (`952e835f`)** — минимальный редактор документов: выбор формата, кадрирование, разметка глаз/макушки/подбородка, удаление фона по цвету, печать. Нет истории, нет слоёв одежды, нет проявки/пластики/ретуши/ластика, нет `.psphoto`.

**На `origin/arena/d0fc4d89-photostudio` (`1973cbb`)** — полное приложение (~22 тыс. строк Python, 38 модулей, ~50 тестов). Ключевые компоненты:

| Компонент | Файл | Роль |
|---|---|---|
| `PhotoStudio` (`QMainWindow`) | `main.py` (~9500 строк) | окно, режимы, фон, кисть фона, одежда, печать, экспорт, восстановление |
| `MarkupView` | `markup_view.py` | холст, разметка, рамка кропа, кисть фона, оверлеи |
| `PhotoDocument`, `PhotoLayer`, `CompositeRenderer` | `photo_document.py` | документ, слои, композитинг |
| `ProcessingController` | `processing_controller.py` | активный слой, pending-сессии, история |
| `ProcessingSection` | `processing_section.py` | правая панель: Слои + 6 вкладок |
| `DocumentHistory` | `document_history.py` | единая история (команды/дельты) |
| `WarpEngine` | `warp_engine.py` | пластика (numpy, билинейная выборка) |
| `DevelopEngine` | `develop_engine.py` | проявка (7 параметров, numpy) |
| `layer_recipe.py` | `layer_recipe.py` | рецепт слоя: геометрия → пластика → ретушь → проявка |
| `EraserEngine` | `eraser_engine.py` | резинка (правка маски с потолком) |
| `ToolCompat` | `tool_compat.py` | матрица совместимости инструментов и слоёв |
| `LayerInteraction` | `layer_interaction.py` | hit-test, рамка слоя, перетаскивание, штрихи |
| `PsPhoto` / `Recovery` | `psphoto.py` / `recovery.py` | два формата проекта и автовосстановление |

### 1.2. Главный архитектурный дефект

Приложение фактически состоит из **двух слабо связанных редакторов**, разделённых кнопкой «Готово» (`PhotoStudio.lock_composition()`, `main.py:7308`):

- **До «Готово»** (режимы «Форматы», «Разметка»): состояние живёт в `MarkupView` (`photo_pixmap`, `left_eye`, `right_eye`, `head_top`, `chin`, `rotation_angle`, `crop_rect`). `PhotoDocument` не существует, истории нет.
- **После «Готово»** (режим «Обработка»): `lock_composition()` режет кроп и **с нуля создаёт** `PhotoDocument`, подключает `ProcessingController` с `DocumentHistory`. `unlock_composition()` (`main.py:7700`) восстанавливает разметку из `markup_state_before_lock` и вызывает `processing_controller.set_document(None)` (`processing_controller.py:111`), что делает `self._history.clear()` — **вся история обработки уничтожается**.

Между ними — прямые мутации в обход истории (`remove_background()` `main.py:6636`, кисть фона с отдельным `_background_undo_stack`, одежда `main.py:7308–7405`, видимость/непрозрачность) и два несовместимых формата сохранения (`.psphoto` ZIP и `.pstudio` JSON+hex).

Следствие: история, производительность и модель документа спроектированы независимо и конфликтуют. Целевая архитектура (§5) проектирует их совместно.

### 1.3. Что уже работает хорошо и должно сохраняться

**[Ф]** Проверено чтением кода на `1973cbb`:

1. Внешний вид, темы, иконки, спинбоксы, док-панели (`ui_appearance.py`, `main.py`, `resources/spinbox.qrc`).
2. Авторазметка лица и геометрия кадрирования (`face_landmarker_lite.py`, `markup_view.py`, `formats_ru.json`).
3. Защищённые уголки для печати (`main.py`, `photo_export.py`, `background_editor.py`).
4. Экспорт с честным DPI (`photo_export.py`: `pHYs`/`JFIF`, пересчёт мм→пиксели при 300/600 DPI).
5. Печатный лист и физическая печать (`print_layout.py`, `print_layout_ui.py`, `print_physical.py`, `print_template.py`).
6. Фото-относительная геометрия кисти фона (`brush_geometry.py`, `background_brush.py`).
7. Каталог одежды (`clothing_catalog.py`, `clothing_import.py`, `layer_content_bounds()`).
8. Матрица совместимости `tool_compat.py` — уже соответствует требуемой (см. §2.2, пункт 15).
9. Модель резинки с потолком восстановления (`eraser_engine.py:apply_stroke`, `default_ceiling`) — корректна по заданию §8.
10. История `DocumentHistory` с командами-дельтами (`RecipePatchStep`, `MaskRegionStep`, `ImageRegionStep`, `RecipeReplaceStep`) — направление верное, дефект только в `DocumentSnapshotStep` и лимите (см. §2).

---

## 2. Проверенные проблемы и подтверждения из исходного кода

### 2.1. Методика проверки

- Все выводы проверены чтением кода `origin/arena/d0fc4d89-photostudio` (`1973cbb`, извлечён в `/tmp/ps_prev` через `git archive` без изменения рабочей ветки).
- Два воспроизведения выполнены запуском в этой песочнице с описанной методикой:
  - баг `WarpEngine.apply()` — чистый NumPy (без Qt), скрипт `/tmp/repro_warp.py` (§2.2, пункт 1);
  - оценка стоимости полноразмерных операций и тайлов — чистый NumPy, скрипт `/tmp/bench_numpy.py` (§6.1).
- Qt-замеры предыдущего аудита (CoW, `PhotoDocument.copy()`, RSS) **не воспроизводились** в этой песочнице: системные библиотеки Qt (`libGL`, `libEGL`, `libxkbcommon`, `libdbus`) недоступны, `apt` недоступен (нет outbound на Debian), заглушки с версионированными символами (`LIBDBUS_1_3` и др.) собрать нельзя. Семантика QImage проверена по официальной документации Qt (§7.2). Все Qt-числа предыдущего аудита ниже помечены как **неверифицированные** и не используются как базовая линия. Базовая линия должна быть снята на Windows (§13).

### 2.2. Проверка 11 пунктов задания (§7)

#### 1. Перевод изображений и масок на безопасную модель Qt implicit sharing

- **Подтверждённая проблема [Ф].** `photo_document.py` (на обоих срезах): `PhotoLayer.image` (`:60`), `PhotoLayer.mask` (`:64`), `PhotoDocument.original_image` (`:195`), `PhotoDocument.copy()` (`:417–427`), `PhotoLayer.copy()` (`:109–115`) делают принудительный `.copy()` на каждое чтение. `PhotoLayer.__init__` (`:23`), `_make_mask` (`:44`), `set_image` (`:91`) также копируют. `CompositeRenderer._masked_image` (`:516–534`) и `develop_engine.rgba_to_qimage` (`:64–72`) делают `QImage(pixels.data, ...).copy()` — немедленное глубокое копирование.
- **Точные места:** `/tmp/ps_prev/photo_document.py:23,44,60,64,91,109,150,195,256,417,425`; `main` (`photo_document.py:23,44,66,75,91,150,213,256` — аналогично).
- **Риск решения:** средний. Замена `.copy()` на CoW (`QImage(self._image)`) без аудита всех путей записи даст порчу разделяемых буферов. Особые риски:
  - `PhotoLayer.set_mask_region` (`photo_document.py:95–107`) пишет через `np.frombuffer(self._mask.bits(), ...)` — неявная запись в разделяемый буфер;
  - `main.py:5152`, `processing_controller.py:79`, `markup_view.py:928` читают через `bits()` (не `constBits()`), что тоже detach'ит;
  - `QImage(pixels.data, ...)` без `cleanupFunction` + без `.copy()` — висячий указатель, если NumPy-буфер умрёт раньше QImage.
- **Тесты:** тест на разделяемость (`cacheKey()` одинаков после CoW-чтения, различен после записи в один экземпляр); тест на отсутствие порчи снапшотов истории при записи в тайл; тест на время жизни буфера.
- **Зависимости:** должен идти **до** тайловой истории (§7) и **до** асинхронного рендера (§8) — иначе фоновые задачи будут читать мутируемые буферы.
- **Порядок:** Этап 1 (см. §11).

#### 2. Исправление ROI-координат в `WarpEngine.apply()`

- **Подтверждённая проблема [Ф].** `warp_engine.py:106–173` (`WarpEngine.apply`). Матрица `xx, yy` строится локально (`0..local_w-1`), затем `xx += left; yy += top` (`:131–132`) для расчёта радиуса в координатах холста. Но `_bilinear_sample(pixels, mx, my)` (`:156–164`) выбирает из **уже вырезанного** `pixels` (`local_h × local_w`) с `np.clip(..., 0, local_w-1)` **без вычитания `left/top`**. При `left > local_w` или `top > local_h` все выборки клемпятся к одному пикселю.
- **Воспроизведение [Ф]** (эта песочница, `/tmp/repro_warp.py`, чистый NumPy, градиент 400×300, мазок (220,160), `left=190 > local_w=60`): центральный квадрат 11×11 из 66 уникальных цветов превращается в **1 цвет** (уничтожение), при корректном вычитании — 66 цветов. Совпадает с описанием предыдущего аудита.
- **Почему тест не поймал [Ф]:** `tests/test_engine_locality.py:73–82` проверяет только неизменность вне ROI и `not array_equal` внутри ROI.
- **Риск решения:** низкий (однострочное исправление `mx-left, my-top` + тест). Но исправление без изменения модели «пересчёт всех штрихов с нуля» не решает рост времени при 50 штрихах в противоположных углах (§6).
- **Тесты:** градиент/сетка в 4 углах и центре; монотонность смещения; неизменность вне радиуса; попадaние по трансформированному слою одежды.
- **Зависимости:** нет. Можно делать первым.
- **Порядок:** Этап 1.

#### 3. Переход к единой истории с момента открытия фотографии

- **Подтверждённая проблема [Ф].** `main.py:load_photo` не создаёт `PhotoDocument`; `lock_composition()` (`:7308`) создаёт его с нуля; `unlock_composition()` (`:7700`) + `set_document(None)` (`processing_controller.py:111`, `self._history.clear()`) уничтожают историю. `undo_document_action` (`main.py:5467`) возвращается без действия, если `processing_controller.document() is None` — т.е. до «Готово» `Ctrl+Z` — no-op, хотя глобальный `QShortcut` на `PhotoStudio` (`main.py:5089–5094`, `WindowShortcut`) существует. Утверждение предыдущего аудита «шорткаты только в `ProcessingSection`» **устарело** (на `1973cbb` их там нет, `grep QShortcut processing_section.py` пуст), но вывод «истории до «Готово» нет» **подтверждён**.
- **Риск решения:** высокий (затрагивает `main.py`, `markup_view.py`, `photo_document.py`, `processing_controller.py`). Митигация: `QSignalBlocker` при синхронизации UI из модели, транзакции жестов, сохранение существующих рабочих функций.
- **Тесты:** сквозной тест `load_photo → разметка → формат → кроп → «Готово» → фон → одежда → проявка → ретушь → пластика → ластик → полный `Ctrl+Z` до открытия и `Ctrl+Shift+Z` обратно с побайтовой проверкой.
- **Зависимости:** Этап 1 (CoW) должен предшествовать, иначе история унаследует глубокое копирование.
- **Порядок:** Этап 2.

#### 4. Использование `TilePatchDelta` для кистевых операций

- **Подтверждённая проблема [Ф].** `document_history.py` уже имеет `MaskRegionStep` (`:99`) и `ImageRegionStep` (`:118`) с `before/after` прямоугольниками и честным `bytes_used()` (`:114–141`). Но `DocumentSnapshotStep` (`:175–194`) хранит **два полных списка `PhotoLayer.copy()`** (глубокие копии, см. пункт 1) и `bytes_used()` возвращает `0` (`:193–194`, комментарий «copy-on-write QImage» ложен, т.к. `copy()` — глубокая). `DocumentHistory._enforce_limits` (`:460–470`) с `DEFAULT_MEMORY_LIMIT = 96 МБ` (`:50`) никогда не срабатывает по памяти из-за нулевого учёта. Тест закрепляет заглушку: `tests/test_document_history.py:362` (`assertEqual(step.bytes_used(), 0)`).
- **Риск решения:** средний. Нужно заменить `DocumentSnapshotStep` на структурные команды (добавление/удаление/порядок слоёв) + `TilePatchDelta` для растровых операций; честный `bytes_used()` с дедупликацией по `cacheKey()`.
- **Тесты:** `bytes_used() > 0` и соответствует уникальным буферам; вытеснение при превышении лимита; RSS в коридоре при 60 мазках на 5472×3648.
- **Зависимости:** Этап 1 (CoW) + Этап 2 (единая история).
- **Порядок:** Этап 2.

#### 5. Тайловый рендеринг и настоящий `render_region()`

- **Подтверждённая проблема [Ф].** `photo_document.py:536–558` (`render_region`): для каждого слоя вызывает `self._processed_layer(layer).copy(rect)` — т.е. **сначала полный** `_processed_layer` (геометрия+пластика+ретушь+проявка на весь кадр), затем вырезает регион. Локального пересчёта нет. `_processed_layer` (`:498–514`) кэширует один обработанный кадр на слой по ключу `(cacheKey, fingerprint, cacheKey)` — при изменении маски кэш инвалидируется целиком. `render` (`:560–590`) — полный кадр на каждый тик.
- **Риск решения:** высокий, если делать до модели документа и истории. Нужны согласованные границы тайлов (§8).
- **Тесты:** `render_region(128×128)` после правки маски 64×64 не пересчитывает весь кадр (проверка по счётчику вызовов движков / времени); попиксельное равенство `render_region` и вырезки из `render`.
- **Зависимости:** Этапы 1–2 (CoW, история, модель документа).
- **Порядок:** Этап 5.

#### 6. Разделение интерактивного предпросмотра и полноразмерного рендеринга

- **Подтверждённая проблема [Ф].** `processing_controller._rebuild_preview` (`:600–625`) + `_emit_preview` (`:627–636`, `self._renderer.render(source)`) рендерят полный `canvas_size` на каждый тик ползунка/мазка. `apply_recipe` (`layer_recipe.py:204–218`) всегда `convertToFormat(RGBA8888)` + геометрия + пластика + ретушь + проявка на полном кадре. `apply_develop` (`develop_engine.py:73–130`) — полноразмерные `float32` массивы (на 5472×3648 RGBA float32 = 319 МБ, см. §6.1). Разделения preview/export нет: `photo_export.py`, `print_layout.py` используют тот же `render()`.
- **Риск решения:** средний. Нужна пирамида + `render_full_resolution()` как инвариант (как в darktable, §3.4).
- **Тесты:** экспорт/печать всегда 1:1 от полноразмерных слоёв; превью на пирамиде попиксельно близко к 1:1 в пределах допуска (зафиксировать допуск после базовой линии).
- **Зависимости:** Этапы 1–2, 5.
- **Порядок:** Этап 5.

#### 7. Асинхронное выполнение тяжёлых операций

- **Подтверждённая проблема [Ф].** `processing_controller._touch` (`:638–641`) → `_rebuild_preview` + `_emit_preview` синхронно в GUI-потоке. `RecoveryManager` (`recovery.py:296`, интервал 45 с) пишет синхронно в GUI-потоке. Фоновых задач с отменой устаревших нет (есть `QThreadPool` только для миниатюр, `main.py:ThumbnailTask`).
- **Риск решения:** средний (гонки между фоновым воркером и новым действием). Митигация: воркер работает только с иммутабельным CoW-снимком, результат с `generation_id`, устаревший отбрасывается.
- **Тесты:** GUI не блокируется при доводке 1:1 и автосохранении (замер времени блокировки < 5 мс); устаревший результат не перезаписывает новый.
- **Зависимости:** Этапы 1–2 (CoW-снимки), 5.
- **Порядок:** Этап 5–6.

#### 8. Устранение повторных рендеров и лишних пересчётов

- **Подтверждённая проблема [Ф].** `processing_controller.undo` (`:133–138`) → `accept_pending_as_history()` + `_history.undo()` + `_after_history_change()` (`:151–157`, `_rebuild_preview` + `_emit_preview`). При этом `_on_history_changed` (`:127–131`, подписчик `DocumentHistory`) тоже делает `_rebuild_preview` + `_emit_preview`. Итог: **двойной полный рендер на каждый undo/redo**. Аналогично `redo` (`:140–145`). `accept_pending_as_history` (`:666–686`) тоже делает `_rebuild_preview`.
- **Риск решения:** низкий (убрать дубль, оставить один путь обновления).
- **Тесты:** счётчик вызовов `render()` на один undo = 1.
- **Зависимости:** Этап 1.
- **Порядок:** Этап 1–2.

#### 9. Исправление поведения ластика, если он перемещает слой вместо изменения прозрачности

- **Подтверждённая проблема [Ф].** `layer_interaction.py:302–314` (`_is_stroke_tool_enabled`): проверяет только `section=="warp" and tool=="warp_brush"` и `section=="retouch" and tool=="smooth_brush"`. `eraser_brush` отсутствует. `main.py:7591–7610` (`_processing_stroke_active`) **правильно** включает `eraser/eraser_brush`, но `layer_interaction` перехватывает `MousePress/Move` раньше (`:488–500`) и, видя `False`, трактует мазок как перетаскивание слоя. Движок `eraser_engine.py` корректен (маска + потолок), но из UI недостижим.
- **Риск решения:** низкий (добавить ветку eraser + тест реальными `QMouseEvent`).
- **Тесты:** `QMouseEvent Press→Move→Release` в `MarkupView` при `eraser_brush`: маска меняется, `geometry['dx/dy']` не меняется.
- **Зависимости:** нет (но лучше после Этапа 2, чтобы мазок сразу писал в единую историю).
- **Порядок:** Этап 3.

#### 10. Исправление отображения кистевого курсора и горячих клавиш размера кисти

- **Подтверждённая проблема [Ф]** (все 5 дефектов предыдущего аудита подтверждены чтением):
  - контур рисуется только если `_last_cursor_view_pos is not None` (`markup_view.py:1009–1012`, `_paint_processing_brush_cursor` `:877–887`); при включении без движения мыши — `None`;
  - `valueChanged` спинбоксов `retouch_radius`/`warp_radius`/`eraser_radius` (`processing_section.py:299,320,371`) не подключены к `_update_processing_brush_cursor` (`main.py:7545`);
  - `CanvasLayerManipulator.eventFilter` перехватывает `MouseMove` и не обновляет `_last_cursor_view_pos` во время LMB-drag;
  - `_update_hover_cursor` перезаписывает `BlankCursor` на `ArrowCursor`;
  - масштаб: кисть фона — проценты короткой стороны (`brush_geometry.py`), ретушь/пластика/ластик — сырые пиксели 3–300 (`processing_section.py:299,320,371`), координаты мазка (`main.py:_processing_source_point`) без обратного преобразования `T⁻¹(dx,dy,scale,rotation)` трансформированного слоя.
  - клавиши `[`/`]`/`Х`/`Ъ` (`main.py:3107–3110`, `_brush_key_direction`) работают только при `view.background_brush_enabled` (`:3176`); для ретуши/пластики/ластика игнорируются.
- **Риск решения:** средний (координаты через `T⁻¹`, фокус текстовых полей, раскладки).
- **Тесты:** контур появляется без движения мыши (`mapFromGlobal(QCursor.pos())`); `spinbox.setValue` обновляет контур; контур следует во время drag; `[`/`]`/`Х`/`Ъ` во всех 4 кистях + не мешают вводу в `QSpinBox`/`QLineEdit`.
- **Зависимости:** Этап 2 (единая история/контроллер).
- **Порядок:** Этап 3.

#### 11. Унификация формата проекта `.psphoto` и восстановление после сбоев

- **Подтверждённая проблема [Ф].** `psphoto.py` (`.psphoto` ZIP, `FORMAT_VERSION=1`, `manifest.json`+`document.json`+PNG, SHA-256) и `recovery.py` (`.pstudio` JSON+hex, `FORMAT_VERSION=2`, `SNAPSHOT_NAME=recovery-session.json`) — два несовместимых формата. `_load_document_from_payload` (`main.py:5339–5396`) собирает `PhotoDocument(original_image=canvas, canvas_size=canvas.size(), ...)` из снимка; если снимок хранит кадрированный кадр как `original_png`, а слои — кадрированного размера, конструктор `PhotoDocument` (`photo_document.py:256`, `ValueError("Every layer must match...")`) падает. Утверждение предыдущего аудита о «гарантированном отказе любого кадрированного `.pstudio`» **частично подтверждено**: путь существует и хрупок (размер берётся из одного поля, а не из явного `canvas_size` снимка), но без запуска на Windows нельзя утверждать «любой» — нужен тест на реальном кадрированном проекте. `_open_restored_document` (`main.py:5398–5440`) вызывает `photo_view.set_photo(pixmap)`, что сбрасывает разметку (`markup_view.set_photo` сбрасывает `left_eye/right_eye/head_top/chin/rotation_angle`), теряет точки глаз/угол и оставляет `background_mask_edit=None` — повторное редактирование фона после открытия ломается. Это **подтверждено**.
- **Риск решения:** средний. Нужен `.psphoto` v2 как единственный формат записи + адаптер чтения v1/`.pstudio`.
- **Тесты:** кадрированный проект 5472×3648 сохраняется/открывается идентично после удаления исходного JPEG; точки разметки, кроп, слои, одежда, проявка, фон редактируемы; автосохранение не блокирует GUI.
- **Зависимости:** Этапы 2, 4, 5 + решение по истории в файле (Вопрос 2).
- **Порядок:** Этап 6.

### 2.3. Что в предыдущем аудите опровергнуто или устарело

| Утверждение предыдущего аудита | Статус на `1973cbb` |
|---|---|
| Пункт 15: «искусственные ограничения матрицы совместимости (`retouch`/`warp` заблокированы для `clothing`)» | **Опровергнуто.** `tool_compat.py:22–52` уже содержит требуемую матрицу: `develop` — все, `background` — `photo/subject`, `retouch/warp` — `photo/clothing/subject`, `eraser` — все. Осталось проверить только применение матрицы в UI/контроллере, а не саму матрицу. |
| Пункт 5: «`Ctrl+Z` живёт только в `ProcessingSection`» | **Устарело.** На `1973cbb` глобальные `QShortcut` на `PhotoStudio` (`main.py:5089–5094`) существуют; `ProcessingSection` шорткатов не имеет. Но `undo_document_action` — no-op до «Готово», поэтому практический вывод (нет истории до «Готово») сохраняется. |
| Пункт 17 (частично): «`smart_guides` примагничивает по полному холсту» | **Подтверждено**, но с уточнением: `smart_guides.py:106–107` берёт `canvas_size` для холста и `transformed_bounds` (`:60–80`) считает границы как весь холст слоя (`half_w = canvas_width*scale/2`), а не по `layer_content_bounds`. Исправление — использовать реальные границы содержимого. |
| Пункт 18 (частично): «любой кадрированный `.pstudio` не открывается» | **Не подтверждено как «любой».** Путь хрупок, но требует теста на реальном проекте. См. пункт 11 выше. |
| Числа §3 (861 мс, 761 МБ, 451 мс, 3083 мс и т.д.) | **Неверифицированы.** Методика не описана, стенд — Qt offscreen с заглушками, не Windows. Не использовать как базовую линию. Требуется повторный замер на Windows (§13). |

### 2.4. Дополнительные подтверждённые проблемы (не в списке 11, но критичны)

- **Пересчёт всех штрихов с нуля [Ф].** `WarpEngine.apply` (`warp_engine.py:99–173`) и `apply_retouch` (`layer_recipe.py:147–202`) считают `union bbox` **всех** штрихов слоя и переигрывают их от базы на каждый рендер. Два штриха в противоположных углах дают bbox ~91% кадра (см. §6.1). Время сегмента растёт с числом штрихов, а не с размером штриха.
- **Полноразмерные float32 буферы [Ф].** `apply_develop` (`develop_engine.py:73–130`), `qimage_to_rgba` (`:58–61`, `.copy()`), `_masked_image` (`photo_document.py:516–534`, `.copy()` ×2) аллоцируют 80–320 МБ на каждый рендер.
- **Двойной рендер undo/redo** — см. пункт 8.
- **Отсутствие defringe [Ф].** `remove_background` (`main.py:6636–6709`) строит маску flood-fill по цвету + `MaskFeather` размывает границу, но RGB на полупрозрачной кайме остаётся смешанным с исходным фоном (`C_obs = α·C_fg + (1−α)·C_bg`). Деконтаминации цвета края нет (`grep defringe/decontamin` пуст). Розовые ореолы на волосах — ожидаемое следствие, не гипотеза.
- **Жёсткая проверка версии OpenCV [Ф].** `background_brush.py:167` (`cv2.__version__ == "5.0.0"`). При другой сборке локальный расчёт отключается и каждый мазок размывает полный кадр.

---

## 3. Сравнительное исследование: PhotoCraft, GIMP/GEGL, Krita, darktable

Для каждого проекта исследованы реальные исходники (файл, класс, метод), архитектурные документы и алгоритмы по пяти направлениям задания (§3.1–3.5). Ссылки — на commit `master`/`main` на 2026-12-06 (см. шапки подразделов). Разделение «факт / вывод / предположение» соблюдено внутри каждого подраздела.

### 3.1. PhotoCraft — [github.com/storytold/photocraft](https://github.com/storytold/photocraft) (`88ea50b3`)

PhotoCraft — clean-room переписывание Photoshop на чистом Rust (workspace ~539 тыс. строк, `unsafe_code = "forbid"`). Архитектура: `docs/architecture.md` (последнее обновление 2026-10-20) + `crates/doc/src/lib.rs`, `crates/raster/src/lib.rs`, `crates/engine/src/facade.rs`, `crates/compose/src/lib.rs`, `crates/paint/src/lib.rs`.

#### 3.1.1. Модель документа и слоёв [Ф]

- `crates/doc/src/lib.rs:986` — `pub struct Document { id, name, size, resolution_dpi, mode, depth, icc_profile, layers: LayerTree, channels, guides, selection, metadata, ... }`. Чистые данные + serde, без рендеринга и UI (`//! The PhotoCraft document model: pure data, no rendering, no UI.`).
- `crates/doc/src/lib.rs:730` — `pub struct Layer { id, name, visible, locks, blend, opacity, fill_opacity, clipped, mask: Option<LayerMask>, vector_mask, effects, content: LayerContent, ... }`.
- `crates/doc/src/lib.rs:697` — `pub enum LayerContent { Raster(Surface), Group(Group), Adjustment(Adjustment), Fill(Fill), Text(TextLayer), Shape(ShapeLayer), Smart(SmartObject) }`. Неразрушающие виды (Adjustment/Fill/Text/Shape/Smart) смоделированы с v1; деструктивные операции — «apply and bake» (`docs/architecture.md` §1.1).
- Маски: растровая (`LayerMask`) + векторная (`VectorMask`), применяются вместе; `AlphaChannel` (`:920`) — grayscale `Surface` (white = selected). Трансформации — через `SmartObject` (transform + smart filters) и `Frame` (placement), а не через пересчёт пикселей.
- Разделение: `doc` (L1, чистые данные) → `raster`/`compose`/`gpu` (L2–L3) → `engine` (L4, `Session`) → `ui-egui` (L6, тонкая оболочка). Слои зависимостей проверяются `cargo xtask layers` (`docs/architecture.md` §2). UI только выдаёт команды, редактирующей логики не содержит.

#### 3.1.2. Рендеринг и большие изображения [Ф]

- `crates/raster/src/lib.rs:1–7` — `Surface` — бесконечная плоскость тайлов **256×256**, `Arc`-разделяемых. Клонирование поверхности — O(tiles), мутация копирует только задетые тайлы (CoW). Отсутствующие тайлы читаются как прозрачные (или fill-value).
- `docs/architecture.md` §5: `TiledSurface<F>` — разреженная карта `TileCoord → Arc<Tile<F>>`, мутация через `Arc::make_mut` (copy-on-write). `TileStore` trait: in-memory сейчас, disk-spilling («scratch disk») позже, LRU-вытеснение под глобальным бюджетом памяти.
- Композитинг: `crates/compose/src/lib.rs` — CPU-референс (per tile, rayon), `crates/gpu` — wgpu-бэкенд по тому же `DrawOp`-плану (`compose::plan(&DocSnapshot, region) -> Vec<DrawOp>`, `docs/architecture.md` §7.1). План — единственное место семантики слоёв (pass-through/isolated groups, clipping, blend-if, knockout). Рендер — по прямоугольнику (`region`), а не всегда по всему холсту.
- Кэш: `crates/paint/src/mip_cache.rs` — LRU-кэш мип-пирамид сэмплированных кончиков кистей (до 256 МБ / 64 записи, `MAX_BYTES`, `MAX_ENTRIES`); `crates/compose/src/fx_cache.rs` — кэш эффектов; `crates/raster/src/memory.rs`, `spill.rs` — бюджет памяти и выгрузка тайлов.
- Dirty regions: `docs/architecture.md` §11 — pen path: coalesced samples → tool (engine thread) → dab rasterization into COW tiles → damage published → viewport re-composites only damaged tiles. Целевой бюджет: штрих виден в следующем кадре.

#### 3.1.3. Производительность [Ф]

- `docs/architecture.md` §11: UI thread → `dispatch()` → Engine thread (владеет мутабельными документами, применяет ops, публикует снапшоты) → Job pool (rayon: фильтры, AI, экспорт, автосейв — читают снапшоты, возвращают транзакции) → Render (UI thread или dedicated, `Viewport::render_gpu(snapshot)`).
- Снапшоты: после каждого коммита engine публикует `Arc<DocSnapshot>` через `arc-swap` (`docs/architecture.md` §6). UI, фоновые задачи и автосейв читают снапшоты **без блокировок**.
- Фоновые задачи: вычисляют от снапшота N, коммитят как транзакцию; если документ изменился — rebase (перецеливание на тот же layer id или конфликт).
- Интерактивный vs финальный: CPU-композитор — референс для экспорта/тестов/CLI/wasm-fallback; GPU-композитор — для вьюпорта. Оба читают один план.

#### 3.1.4. История Undo/Redo [Ф]

- `docs/architecture.md` §6 (`photocraft-ops`): **каждая мутация — `Op`** (`SetLayerProps`, `PaintTiles{layer, tiles_before, tiles_after}`, `AddLayer`, `MoveLayer`, `ApplyFilter`). История хранит **транзакции**. Т.к. тайлы `Arc`-разделяемые, «before» стоит только задетые тайлы. Undo — обмен `Arc`, без копирования пикселей.
- Каждое состояние помнит целевые слои (active layer + selection на момент создания); undo/redo возвращают целевые слои состояния, как Photoshop. Выбор слоёв — не шаг истории.
- Фичи: панель истории, лимит памяти с вытеснением oldest-first, именованные снапшоты. History brush (чтение тайлов из прошлого состояния) — позже.
- Группировка жеста: мазок кисти — одна транзакция (дэбы → stroke buffer → пиксели, `crates/paint/src/lib.rs`, `render.rs:render_stroke`, `render_stroke_clipped`).

#### 3.1.5. Инструменты и кисти [Ф]

- `crates/paint/src/lib.rs`: штрихи — данные (`Stroke`, `StrokePoint { x, y, pressure, tilt_x/y, rotation, wheel, time }`), записываемые и переигрываемые; джиттер — хэш seed + dab index (`rng`), детерминированно. Дэбы композитируются с build-up семантикой (flow к потолку opacity, композит один раз на opacity штриха — Photoshop Opacity vs Flow).
- `crates/paint/src/dynamics.rs` (points → dabs), `render.rs` (dabs → stroke buffer → pixels), `outline.rs` (контур кисти), `mip_cache.rs` (пирамиды кончиков).
- Курсор/обратная связь: `Viewport` (camera zoom/pan/rotate, tile/mip cache, рендер в wgpu-текстуру) — вьюпорт отделён от документа; контур рисуется в оверлее, не в документе (архитектурно, `docs/architecture.md` §8).

**Выводы [В] для PhotoStudio:** CoW-тайлы 256×256 + `Op`-транзакции + снапшоты для фона + per-tile композитинг — прямо применимы. Полный Rust-порядок слоёв зависимостей и GPU-бэкенд — не нужны (см. §4).
**Предположения [Г]:** производительность PhotoCraft на 20 МП в Python-окружении PhotoStudio не переносится напрямую (Rust + rayon + wgpu vs Python + NumPy + QPainter).

### 3.2. GIMP / GEGL — [developer.gimp.org/resource/writing-a-filter/architecture-install](https://developer.gimp.org/resource/writing-a-filter/architecture-install/) (GEGL `8de190fd`, GIMP `ca34cab8`)

GEGL — графовый (DAG) движок обработки; GIMP — редактор с слоями, масками, историей. GEGL — ядро GIMP с 2.10, обеспечивает неразрушающую обработку.

#### 3.2.1. Модель документа и слоёв [Ф]

- GEGL: каждый фильтр — узел графа; исходники — source-узлы, стоки — sink-узлы, промежуточные — 1+ входов, 1 выход. Изображение «течёт» через узлы. Типы операций (`gegl/operation/gegl-operation-filter.c`, `gegl-operation.h`): `GeglOperationMeta` (подграф), `GeglOperationFilter` (вход/выход, многопоточность делением на буферы), `GeglOperationPointFilter` (выход зависит только от соответствующего входа), `GeglOperationAreaFilter` (окрестность, `prepare()` задаёт расширение), `GeglOperationComposer` (input+aux→output), `GeglOperationSource` (загрузка/генерация), `GeglOperationSink` (сохранение/показ).
- GIMP: `app/core/gimpimage.h` (`GimpImage` — документ, сигналы `mode_changed`, `size_changed_detailed`, `dirty/clean`, `saving/saved`), `app/core/gimplayer.h` (`GimpLayer`), `app/core/gimpdrawable.h` (`GimpDrawable` — слой/канал с `GeglBuffer`), `app/core/gimplayermask.h` (`GimpLayerMask`). Слои — дерево (`GimpItemTree`, `GimpItemStack`), маски — отдельные drawable'ы. Исходные изображения хранятся как `GeglBuffer` (тайловый, см. ниже), а не как плоские QPixmap.
- Разделение: модель (`GimpImage`/`GimpLayer`/`GeglBuffer`) отделена от инструментов (`app/tools`) и UI (`app/display`, `app/widgets`). GEGL-операции не знают про GIMP UI.

#### 3.2.2. Рендеринг и большие изображения [Ф]

- `gegl/buffer/gegl-buffer-config.c:148,157` — размер тайла по умолчанию **128×128** (`tile_width`, `tile_height`), `tile-cache-size` по умолчанию 512 МБ (`:166`). `gegl/buffer/gegl-tile.h` — `GeglTile` (refcount, lock/unlock, store/void/dup).
- `gegl/buffer/gegl-buffer.c`, `gegl-buffer-backend.h` — `GeglBuffer` (TileHandler + TileStorage): тайлы не перекрываются, идентифицируются `(x, y, z)` где `z` — уровень мипмапы (z=0 оригинал, z=1 50%, z=2 25%). Бэкенды: RAM, file, tiledir. Обработчики: `TileHandlerCache`, `TileHandlerZoom`, `TileHandlerEmpty`, `TileHandlerChain`. GEGL — demand-driven: граф строится, затем `GeglProcessor` с областью вычисляется; область делится на прямоугольники, обрабатываемые параллельно; сигналы сообщают, какие области вычислены.
- GIMP: `app/core/gimptilehandlerprojectable.h` — проектируемый тайловый обработчик для слоёв. Композиция слоёв — через GEGL-граф (`over`, `multiply` и т.д. как composer-операции), а не через плоский QPainter по полному кадру.
- Dirty regions: GEGL вычисляет только запрошенную область (`GeglRectangle roi` в `process()`); GIMP инвалидирует только изменённые области (`GimpImage::dirty`, `GimpDrawable::update`).

#### 3.2.3. Производительность [Ф]

- GEGL: многопоточность — деление входа на меньшие буферы (`GeglOperationFilter` инфраструктура) + параллельная обработка прямоугольников `GeglProcessor`. OpenCL-вариант для части операций (GEGL-OpenCL, Stream HPC 2016).
- GIMP: тяжёлые операции (фильтры, сохранение) — в фоновых потоках (`app/core/gimpasync.h`, `gimp-parallel.h/cc`); UI не блокируется. Интерактивный предпросмотр — через GEGL-граф на мип-уровне/ROI, финальный — полный проход в фоне (Wikipedia/GEGL: «very quick previews while editing, and once finished, GEGL will repeat the same operations in full resolution in the background»).

#### 3.2.4. История Undo/Redo [Ф]

- GIMP: стек `GimpUndo` (`app/core/gimpundo.h`, `gimpitemundo.h`). Конкретные шаги: `GimpDrawableUndo` (`app/core/gimpdrawableundo.h/.c`) хранит `GeglBuffer *buffer; gint x, y` — **прямоугольник «было»**, а не весь слой. `gimp_drawable_undo_pop` (`gimpdrawableundo.c:185`) делает `gimp_drawable_swap_pixels` (обмен прямоугольника). `gimp_drawable_undo_get_memsize` (`:178`) считает `gimp_gegl_buffer_get_memsize` — честный учёт памяти. Аналогично `GimpLayerMaskUndo`, `GimpItemPropUndo` (свойства), `GimpDrawableFilterUndo` (фильтры).
- Группировка: один штрих кисти — один `GimpUndo` (paint-операция открывает undo-группу на `stroke start`, закрывает на `stroke end`; промежуточные сегменты — внутри группы). Новое действие после undo отбрасывает redo-ветку (стандартный стек).
- Лимит памяти: `GimpUndo` учитывает memsize; при превышении старые шаги вытесняются (конфиг `undo-memory-size`).

#### 3.2.5. Инструменты и кисти [Ф]

- События мыши → `GimpPaintBrush`/`GimpStroke` (`app/core/gimpstroke.h`, `app/paint/`): штрих — последовательность точек, интерполяция между ними, дэбы по spacing. Курсор — `GimpBrush` outline в `GimpDisplay` (оверлей, не в документе). Обновление — только изменённый прямоугольник (`GimpDrawable::update(rect)`), а не весь холст. Коалесцинг — через `GDK` event compression + `GimpStroke` накопление.

**Выводы [В] для PhotoStudio:** прямоугольные дельты undo (`GimpDrawableUndo`) + тайловый `GeglBuffer` 128×128 + demand-driven ROI + фоновая доводка — прямо применимы в упрощённом виде (без полного DAG). Полный GEGL-граф и OpenCL — не нужны (см. §4).
**Предположения [Г]:** поведение GIMP при 20 МП слоях с масками и фильтрами в точности не изучалось (требует отдельного теста).

### 3.3. Krita — [invent.kde.org/graphics/krita](https://invent.kde.org/graphics/krita) (`4422e28d`)

Krita — редактор на Qt (C++), ближайший аналог PhotoStudio по стеку (Qt, слои, кисти, undo). Ключевые: `libs/image/kis_image.h` (`KisImage`), `libs/image/tiles3/kis_tiled_data_manager.h` (`KisTiledDataManager`), `libs/image/tiles3/kis_memento.h` (`KisMemento`), `libs/ui/KisDocument.h` (`KisDocument`).

#### 3.3.1. Модель документа и слоёв [Ф]

- `libs/image/kis_image.h` — `KisImage : QObject, KisStrokesFacade, KisStrokeUndoFacade, KisUpdatesFacade, KisNodeFacade` — центральный оркестратор: дерево слоёв (`KisNode`), метаданные, рендер-пайплайн, undo через `KisUndoStore`, анимация, ICC. `KisImage::clone(exactCopy)` — shallow-копии слоёв где возможно.
- Слои: `KisPaintDevice` (прямоугольник пикселей, autoextending от 64×64) + `KisNode` (дерево, blend, opacity, маски). Типы: `KisPaintLayer`, `KisGroupLayer`, `KisCloneLayer`, `KisFilterLayer` (неразрушающий фильтр как слой), `KisTransparencyMask`/`KisSelectionMask`. Трансформации — `KisTransformMask` (неразрушающая матрица, не пересчёт пикселей). Исходные изображения — в paint devices (тайловые), не в плоских буферах.
- Разделение: `libs/image` (модель, без UI) → `libs/ui` (`KisDocument`, `KisCanvas2`, инструменты) → `plugins/`. `KisDocument` (`libs/ui/KisDocument.h:544`, `KisDocument.cpp:296`) владеет `KisImageSP` + `KUndo2Stack`, управляет жизненным циклом, фоном сохранения, автосейвом (300 с, `KisDocument.cpp:613`).

#### 3.3.2. Рендеринг и большие изображения [Ф]

- `libs/image/tiles3/kis_tile_data_interface.h:27–28` — `#define __TILE_DATA_WIDTH 64`, `__TILE_DATA_HEIGHT 64`. `KisTiledDataManager` (`kis_tiled_data_manager.h`) — хранение в тайлах 64×64, хэш-таблица (`kis_tile_hash_table.h`), итераторы (`KisTiledIterator`, `KisTiledRandomAccessor`), swap на диск при нехватке памяти (`kis_tile_data_store.h`, `swap/`), пулы пред-аллоцированных тайлов (`kis_tile_data_pooler.h`), компрессия (LZF, legacy).
- `KisTiledDataManager::getTilesPair` — возвращает пару (новый, старый) тайлов для итераторов (важно для undo). `KisTileData::acquire/release/clone` (`kis_tile_data.h`) — refcount + клонирование при записи.
- Проекция: `KisImage::requestProjectionUpdate(node, rects, flags)` — инвалидация только изменённых прямоугольников; композитинг — по видимой области, а не по всему холсту. Mipmap/LOD: `KisLodPreferences`, `KisImageResolutionProxy` — уменьшенные копии для предпросмотра.

#### 3.3.3. Производительность [Ф]

- Потоки: `KisImage::setWorkingThreadsLimit/workingThreadsLimit`, `KisFakeRunnableStrokeJobsExecutor`, `KisRunnableStrokeJobsInterface` — штрихи выполняются в воркерах, UI не блокируется. `KisImageBarrierLock` — барьер для критических секций (undo/redo, сохранение).
- Синхронно/асинхронно: интерактивный штрих — в реальном времени по тайлам; тяжёлые фильтры/сохранение — в фоне с прогрессом. `KisDocument` — фоновое сохранение + автосейв без блокировки UI.
- Интерактивный vs финальный: предпросмотр — по LOD/проекции в разрешении вьюпорта; экспорт — полный проход от paint devices (не от превью).

#### 3.3.4. История Undo/Redo [Ф]

- `KisDocument` — кастомный `UndoStack : KUndo2Stack` (`KisDocument.cpp:167–292`): postponed jobs (undo не во время чувствительных обновлений), `tryBarrierLock()` (нет параллельных модификаций), отмена активных штрихов перед undo.
- На уровне тайлов: `KisMementoManager` (`tiles3/kis_memento_manager.h`) сохраняет предыдущие состояния тайлов; `KisMemento` (`kis_memento.h`) хранит extent + old/new default pixel. `KisTransactionData : KUndo2Command` указывает на `KisTiledDataManager` + `KisMemento` — undo восстанавливает старые тайлы, redo — новые (Krita Artists forum, подтверждён кодом `KisTiledDataManager::getTilesPair` + `m_mementoManager->getCommittedTile`).
- Группировка: `KisPainter::beginTransaction/endTransaction` — несколько операций в одну undo-единицу; штрих кисти — одна транзакция (paint device → temp device → composite, на `stroke end` старые тайлы в undo).
- Лимит памяти: swap тайлов на диск + `KisTileDataSwapper` (LRU-вытеснение) — история не ограничена жёстким лимитом байт, а выгружается.

#### 3.3.5. Инструменты и кисти [Ф]

- `KisPaintOp` (`libs/image/` + `plugins/paintops/`): штрих — `KisPaintOp::paintLine/paintBezier` с интерполяцией, spacing, pressure. События — через `KisStrokesQueue` (очередь штрихов, coalescing). Курсор — `KisCanvas` оверлей (outline кисти), не в документе. Обновление — `setDirty(rect)` только по изменённому прямоугольнику. Защита от лишних вычислений: `KisInterstrokeData` (данные между штрихами), `KisRunnableStrokeJobData` (фоновая обработка штриха).

**Выводы [В] для PhotoStudio:** тайловая история через memento (старые тайлы) + транзакции штрихов + dirty-rect проекция + барьеры для undo — прямо применимы. Тайлы 64×64 в Python — слишком мелкие (см. §4, выбор 256×256). Swap на диск и LOD — не нужны на старте.
**Предположения [Г]:** детали `KisPaintOp` spacing/pressure не изучались глубоко (не критично для PhotoStudio).

### 3.4. darktable — [github.com/darktable-org/darktable](https://github.com/darktable-org/darktable) (`71da58ba`)

darktable — RAW-редактор (C, GTK), неразрушающая обработка через историю параметров + pixelpipe. Ключевые: `src/develop/pixelpipe_hb.h/.c`, `src/develop/tiling.h/.c`, `src/develop/develop.h` (`dt_develop_t`), `src/develop/imageop.h` (`dt_iop_module_t`), `src/iop/*` (модули).

#### 3.4.1. Модель документа и слоёв [Ф]

- darktable **не имеет слоёв** в смысле Photoshop/GIMP/Krita. Модель — **один RAW + упорядоченный список модулей** (`iop_order`). `dt_develop_t` (`develop.h:200–228`) хранит `history` (список `dt_dev_history_item_t`), `history_end`, `snapshot_id`, `forms` (маски), `iop_order`. Каждый модуль — `dt_iop_module_t` (`imageop.h`) с `params`, `process()` (CPU) + `process_cl()` (OpenCL), `commit_params()`, `modify_roi_out()`.
- Исходное изображение — RAW (неразрушаемо, читается из файла/кэша); обработанное — результат replay истории через pixelpipe. Маски — `dt_masks_*` (raster/vector, `forms`). Трансформации (crop, rotate, liquify, retouch) — модули в пайплайне, не отдельные слои.
- Разделение: модель (`dt_develop_t`, `dt_image_t`) → pixelpipe (обработка) → GUI (`src/iop/*` виджеты, `src/develop/imageop_gui.c`). Модули не знают про GUI (кроме `gui_data`, которое `NULL` в экспорте).

#### 3.4.2. Рендеринг и большие изображения [Ф]

- `src/develop/pixelpipe.h:41–60` — типы пайпов: `DT_DEV_PIXELPIPE_EXPORT` (полный размер, максимальное качество), `FULL` (основной вид), `PREVIEW` (уменьшенный, быстрый), `THUMBNAIL` (миниатюры), `PREVIEW2` (второе окно). `SCREEN = PREVIEW|FULL|PREVIEW2`.
- `src/develop/pixelpipe_hb.h` — `dt_dev_pixelpipe_t` (пайп), `dt_dev_pixelpipe_iop_t` (узел: `module`, `data`, `enabled`, `iscale`, `iwidth/iheight`, `hash`, `buf_in/buf_out`, `processed_roi_in/out`, `process_cl_ready`, `process_tiling_ready`, кэши масок). Кэширование промежуточных результатов по хэшу параметров+входа (`pixelpipe_cache.c`): изменение модуля в середине пайпа — пересчёт только последующих модулей.
- ROI: `dt_iop_roi_t` (`imageop.h`) — только видимая область экрана для FULL (`src/develop/imageop.c:86–100`); EXPORT — весь кадр. Cut-down пайп для retouch/crop/liquify исключает долгие модули (diffuse/sharpen) для отзывчивости.
- Tiling: `src/develop/tiling.h` — `dt_develop_tiling_t { factor, factor_cl, maxbuf, maxbuf_cl, overhead, overlap, align }`. `dt_dev_pixelpipe_process_tiling()` делит изображение на тайлы с перекрытием (overlap) для модулей с окрестностью; выбор размера — по памяти (resource levels: small/large). Mipmap: preview/thumbnail пайпы — уменьшенные копии; high-quality mode — полный проход + downscale в конце.

#### 3.4.3. Производительность [Ф]

- Синхронно/асинхронно: pixelpipe может выполняться в фоне без блокировки UI (`src/common/opencl.h:202–205`, `pixelpipe_hb.c:66–77` — dual CPU OpenMP / GPU OpenCL). GUI-поток только заказывает пересчёт и показывает результат.
- Потоки: OpenMP для CPU-модулей, OpenCL для GPU; tiling для больших изображений (не влезающих в память).
- Интерактивный vs финальный: FULL/PREVIEW — ROI + уменьшенное разрешение для скорости; EXPORT — полный размер, максимальное качество (медленнее). High-quality mode — компромисс (полный проход, downscale в конце).

#### 3.4.4. История Undo/Redo [Ф]

- `dt_develop_t.history` (`develop.h:223–228`) — список `dt_dev_history_item_t` (`:34–49`: `forms`, `num` — номер в БД). История хранится в **SQLite** (`src/common/history` / `database.c`), а не в RAM. Каждый пункт — параметры модуля (не пиксели). Undo/redo — перемещение `history_end` + replay пайпа от RAW.
- Группировка: `focus_hash` (`:200`) определяет, начинать ли новый пункт или сливать; `history_sealed` (`:201`, `dt_dev_history_seal()`) — следующий change начинает новый пункт. Один жест ползунка — один пункт (слияние по `focus_hash`).
- Лимит памяти: история на диске (SQLite) + XMP sidecar для экспорта; RAM-лимита на историю нет (параметры — килобайты). Снапшоты (`snapshot_id`, `:221`) — именованные состояния.

#### 3.4.5. Инструменты и кисти [Ф]

- Retouch/liquify — модули (`src/iop/retouch.c`, `liquify.c`) с cut-down пайпом (см. выше). События мыши → `dt_masks_*` / `dt_iop_*` обработчики; курсор — оверлей в darkroom view. Обновление — только ROI (видимая область). Защита от лишних вычислений: кэш по хэшу + `process_tiling_ready`/`process_cl_ready` флаги + исключение долгих модулей из интерактивного пайпа.

**Выводы [В] для PhotoStudio:** dual-pipe (preview ROI + export full) + хэш-кэш промежуточных результатов + параметрическая история (не пиксельная) для проявки — прямо применимы. Отсутствие слоёв и SQLite-история — не применимы (PhotoStudio — слои + растровые штрихи, не RAW-пайплайн).
**Предположения [Г]:** детали `dt_masks_*` и `iop_order` версий не изучались (не критично).

---

## 4. Сравнительная таблица решений и применимость к PhotoStudio

| Решение | PhotoCraft | GIMP/GEGL | Krita | darktable | Применимость к PhotoStudio |
|---|---|---|---|---|---|
| **Модель документа** | Чистые данные (`Document`, `Layer`, `LayerContent` enum), без UI | `GimpImage`/`GimpLayer` + `GeglBuffer` | `KisImage` + `KisNode` + `KisPaintDevice` | `dt_develop_t` + `iop_order` (без слоёв) | **Да, частично:** единый `PhotoDocument` с `MarkupState` + `LayerContent` (Background/Photo/Clothing) + рецепт. Без полного enum PhotoCraft и без SQLite darktable. |
| **Хранение пикселей** | CoW-тайлы 256×256, `Arc`-shared, sparse | `GeglBuffer` тайлы 128×128, RAM/file/tiledir | Тайлы 64×64, swap, пулы, LZF | Полные буферы + tiling при нехватке памяти | **Да, упрощённо:** CoW `QImage` + тайлы 256×256 для истории/кэша. Без swap/disk-spill на старте. |
| **Неразрушающие трансформации** | `SmartObject` (transform + filters), `Frame` | GEGL-граф (over/transform узлы) | `KisTransformMask` (матрица) | Модули crop/rotate/liquify в пайпе | **Да:** матрица `Transform2D(dx,dy,scale,rotation)` в рецепте слоя, `QPainter` композитинг. Без GEGL-графа. |
| **Композитинг** | `plan(region) → DrawOp`, per-tile CPU + wgpu | GEGL-граф, demand-driven ROI | Проекция по dirty rect | Pixelpipe по ROI, кэш по хэшу | **Да:** `render_viewport()` по dirty rect + `render_full_resolution()` 1:1. Без wgpu/OpenCL на старте. |
| **Тайлы / ROI / dirty** | 256×256, damage → re-composite damaged | 128×128, `GeglRectangle roi`, параллельные прямоугольники | 64×64, `setDirty(rect)`, LOD | ROI видимой области, tiling с overlap | **Да:** тайлы 256×256 + dirty rect + честный `render_region`. 64/128 — слишком мелкие для Python (см. ниже). |
| **Mipmap / пирамида** | `mip_cache` для кончиков кистей; viewport tile/mip cache | `z=1,2` (50%, 25%) в `GeglBuffer` | `KisLodPreferences`, `ResolutionProxy` | PREVIEW/THUMBNAIL пайпы, high-quality mode | **Да:** пирамида 1:2/1:4 для проявки + превью. Без полного LOD. |
| **Кэш промежуточных** | `fx_cache`, `mip_cache` (LRU 256 МБ) | `TileHandlerCache` (512 МБ) | Tile pooler + swapper | `pixelpipe_cache` по хэшу | **Да:** кэш обработанных слоёв по `(cacheKey, fingerprint)` (уже есть) + тайловый кэш. |
| **Асинхронность** | Engine thread + rayon job pool + `Arc<DocSnapshot>` | `gimpasync`, `gimp-parallel`, фоновая доводка | `RunnableStrokeJobs`, фоновое сохранение | Фоновая pixelpipe, OpenMP/OpenCL | **Да:** `QThreadPool` + `generation_id` + CoW-снимки. Без rayon/OpenCL. |
| **История** | `Op`-транзакции, `PaintTiles{before,after}`, `Arc`-обмен | `GimpDrawableUndo` (прямоугольник `GeglBuffer`) | `KisMemento` (старые тайлы) + `KUndo2Stack` | Параметры в SQLite, replay | **Да:** команды + `TilePatchDelta` 256×256 + честный `bytes_used`. Без SQLite и без полного `Op`-реестра PhotoCraft. |
| **Группировка жеста** | Одна транзакция на штрих | Одна undo-группа на штрих | `begin/endTransaction` на штрих | `focus_hash` + `history_seal` | **Да:** `begin_gesture/commit_gesture`, 1 жест = 1 шаг. |
| **Лимит памяти истории** | Memory cap + oldest-first eviction | Memsize + вытеснение | Swap на диск (без жёсткого лимита) | На диске (SQLite), без RAM-лимита | **Да:** 256 МБ + 200 записей, вытеснение старых растровых дельт. |
| **Кисти** | Штрихи как данные, детерминированный джиттер, build-up | `GimpStroke`, spacing, outline в display | `KisPaintOp`, `StrokesQueue`, `InterstrokeData` | Модули retouch/liquify + cut-down pipe | **Да:** единый `BrushController`, штрихи как данные, outline в оверлее, `T⁻¹` для трансформированных слоёв. |
| **Формат проекта** | `.pcraft` (manifest + content-addressed tiles, incremental) | XCF (слои+маски+undo?) | `.kra` (ZIP: `maindoc.xml` + `layers/*.icc`) | XMP sidecar + SQLite | **Да:** `.psphoto` v2 ZIP (`manifest.json` + `document.json` + PNG), SHA-256, атомарная запись. Без content-addressed tiles на старте. |
| **GPU** | wgpu (M5) | OpenCL (частично) | Нет (CPU) | OpenCL (частично) | **Нет на старте.** GTX 1050 2 ГБ + PCIe + Python — не оправдано без доказательств. CPU + CoW + тайлы + пирамида. |

**Почему тайлы 256×256, а не 64/128/512 [В].** Замерено в этой песочнице (§6.1): на 5472×3648 тайлов 64×64 — 4902, 128×128 — 1247, 256×256 — 330, 512×512 — 88. В Python каждый тайл — запись в словаре + `QImage`/NumPy-объект; 4902 записи на слой — заметный overhead и фрагментация. 256×256 (RGBA 256 КБ, маска 64 КБ) — баланс: мазок кисти 40–100 px задевает 1–4 тайла (0,25–1 МБ на шаг истории вместо 761 МБ снапшота), dirty rect гранулярности достаточно для вьюпорта. 512×512 (RGBA 1 МБ) — в 2–4 раза дороже на мелкий мазок без выигрыша в overhead (88 vs 330 записей — оба приемлемы). Выбор 256 совпадает с PhotoCraft и даёт в 2–4 раза дешевле историю, чем 512. Окончательный размер фиксируется после базовой линии на Windows (§13).

**Что не копируем целиком [В].** Полный DAG GEGL, SQLite-историю darktable, Rust-порядок слоёв PhotoCraft, swap-диск Krita, GPU-бэкенды — не нужны для масштаба PhotoStudio (3 слоя, 20 МП, Python, CPU). Берём только решения, решающие конкретные проблемы из §2.

---

## 5. Целевая архитектура PhotoStudio

### 5.1. Принципы

1. **Один документ с момента открытия.** `PhotoDocument` создаётся в `load_photo()`, а не в `lock_composition()`. Разметка, формат, кроп, обработка, слои — поля одного документа.
2. **История, производительность и модель — совместно.** Границы тайлов, команды истории и кэш рендера проектируются от одной модели (§6–§8), а не по отдельности.
3. **Неразрушаемость по построению.** Исходник (`source_image`) — read-only CoW. Слои хранят базовые пиксели + маску + рецепт (геометрия/проявка/пластика/ретушь). Трансформации — матрица, не пересчёт пикселей. Ластик правит маску, не пиксели.
4. **Поэтапность без «большого взрыва».** После каждого этапа приложение рабочее и проходит тесты. Без GPU-переписывания и без полной переписки.
5. **Дизайн интерфейса сохраняется.** Две пары кнопок Undo/Redo (после «Печать» + в окне «История») управляют одной историей. Без редизайна.

### 5.2. Схема взаимодействия

```text
┌─────────────────────────────────────────────────────────────────────────┐
│  UI (дизайн сохранён)                                                   │
│  main_toolbar: [...][Печать] | [↶ Отмена][↷ Повтор]                    │
│  Окно «История»: [↶][↷] + список (те же QAction)                        │
│  Глобальные QAction: Ctrl+Z / Ctrl+Shift+Z (WindowShortcut)            │
│  BrushController: [ ] / Х Ъ, контур кисти, T⁻¹ координаты               │
│  MarkupView: оверлей разметки + контур кисти (не в экспорте)            │
└───────────────┬─────────────────────────────────────────────────────────┘
                │ события (коалесцинг 16 мс, транзакции жестов)
                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  DocumentController + BrushController                                   │
│  • действия ВСЕХ этапов (открытие → разметка → обработка → печать)      │
│  • T⁻¹(geometry) для мазков на трансформированных слоях                 │
│  • 1 завершённый жест = 1 шаг истории                                   │
└───────────────┬─────────────────────────────────────────────────────────┘
                │ execute / undo / redo
                ▼
┌───────────────────────────────────┐   ┌─────────────────────────────────┐
│  PhotoDocument (CoW модель)       │   │  CompositeRenderer v2           │
│  • source_image (CoW QImage)      │   │  • тайловый кэш 256×256         │
│  • markup: MarkupState            │   │  • пирамида 1:4/1:2 для проявки │
│    (глаза, кроп, угол, формат)    │   │  • QPainter + матрица при сдвиге│
│  • layers[]:                      │   │  • dirty_rect для мазков      │
│    - background (цвет/растр+mask) │   │  • QThreadPool: доводка 1:1   │
│    - working-image (RGBA+mask+    │   │  • render_full_resolution 1:1 │
│      recipe+defringe+transform)   │   │    для экспорта/печати        │
│    - clothing (компактный RGBA)   │   └─────────────────────────────────┘
└───────────────┬───────────────────┘
                ▼
┌───────────────────────────────────┐   ┌─────────────────────────────────┐
│  DocumentHistory (≤256 МБ)        │   │  psphoto v2 + Async Recovery    │
│  • параметрические шаги (<2 КБ)    │   │  • единый ZIP, атомарная запись│
│  • TilePatchDelta 256×256         │   │  • CoW-снимок <2 мс + фон      │
│    (0,25–1 МБ на мазок)            │   │  • разметка+слои+маски+настройки│
│  • честный bytes_used по cacheKey │   └─────────────────────────────────┘
└───────────────────────────────────┘
```

### 5.3. Этапы пользовательского процесса (§4 задания)

- **Этап 1. Подготовка фотографии** (Проявка, Фон, Ретушь, Пластика, Одежда, Резинка + свободный поворот/наклон). Формат не требуется. Операции в любом порядке, возврат к любому инструменту. Свободная коррекция общего наклона — поле `MarkupState.free_rotation` (обработка), не сбрасывает разметку.
- **Этап 2. Формат и разметка** (формат → разметка: глаза, горизонталь глаз, макушка, подбородок, кадр, геометрия формата). Возврат к формату/разметке в любой момент. Точное выравнивание глаз — поле `MarkupState.eye_alignment` (разметка), не дублирует `free_rotation` и не сбрасывает его.
- **Этап 3. Печать и экспорт** (компоновка, печать, экспорт). Переходы между этапами не уничтожают обработку. Фотография не склеивается в один слой при переходе к разметке.

`composition_locked` — состояние вида (какой этап активен), а не пересоздание документа. `lock_composition`/`unlock_composition` становятся командами истории (`LockCompositionCommand`/`UpdateMarkupCommand`), а не уничтожением документа.

---

## 6. Модель документа и слоёв

### 6.1. `PhotoDocument` v2

```python
@dataclass(frozen=True)
class MarkupState:
    source_size: QSize
    format_spec: FormatSpec          # выбранный формат документа
    crop_rect: QRectF                # рамка кадра
    free_rotation: float             # свободный наклон (обработка)
    eye_alignment: float             # выравнивание глаз (разметка)
    left_eye: QPointF | None
    right_eye: QPointF | None
    head_top: QPointF | None
    chin: QPointF | None
    auto_detected: bool
    composition_locked: bool         # вид: разметка vs обработка
    corner_type: int | None
    corner_side: str | None
```

- `source_image: QImage` — полный исходник (5472×3648), read-only CoW, без копирования.
- `markup: MarkupState` — все поля разметки/формата/кропа/углов.
- `layers: list[PhotoLayer]` — упорядоченный стек.
- `active_layer_id`, `active_section`, `active_tool` — состояние вида, не часть истории (выбор слоя — не шаг, как в PhotoCraft §6).

### 6.2. `PhotoLayer` v2

| Поле | Тип | Назначение |
|---|---|---|
| `id`, `name`, `role` | `str` | `background` / `working-image` / `clothing` (+ служебные protected) |
| `pixels` | CoW `QImage` RGBA8888 | базовые пиксели слоя (для одежды — компактный bbox, не пустой холст 5472×3648) |
| `mask` | CoW `QImage` Grayscale8 | редактируемая маска прозрачности (255 = непрозрачно) |
| `source_mask` | CoW `QImage` Grayscale8 | исходная альфа для потолка восстановления резинки (уже есть в `eraser_engine.default_ceiling`) |
| `visible`, `opacity` | `bool`, `float` | видимость и непрозрачность |
| `transform` | `Transform2D(dx, dy, scale, rotation)` | неразрушающая матрица (не пересчёт пикселей) |
| `develop` | `DevelopParams` (7 чисел) | проявка (параметрическая, <2 КБ) |
| `warp_strokes`, `retouch_strokes` | `list[Stroke]` | штрихи как данные (для истории — через тайловые дельты, см. §7) |
| `defringe_strength` | `float` | сила деконтаминации края (0–100%) |

Инварианты:

- `pixels` и `mask` одного слоя имеют одинаковый размер (холст документа для `working-image`/`background`, компактный bbox для `clothing` с `transform` в координаты холста).
- Исходная фотография и исходная сегментационная маска всегда редактируемы (не перезаписываются при `remove_background`).
- Ластик правит только `mask` (стирание до 0, восстановление до `source_mask`, не выше). Пиксели не уничтожаются. Восстановление не возвращает пиксели, которых не было в альфе.
- Пластика/ретушь работают **независимо на выбранном слое**: деформация лица не деформирует одежду и наоборот (рецепт принадлежит слою; координаты мазка — через `T⁻¹` слоя).

### 6.3. Совместимость инструментов (§8 задания)

Матрица уже корректна в `tool_compat.py` — сохранить без изменений:

| Инструмент | Background | Photo | Clothing |
|---|:---:|:---:|:---:|
| Проявка | Да | Да | Да |
| Фон | Нет | Да | Нет |
| Ретушь | Нет | Да | Да |
| Пластика | Нет | Да | Да |
| Одежда | Нет | Нет | Да |
| Резинка | Да | Да | Да |

Проверить только применение матрицы в `ProcessingController`/`ProcessingSection` (заблокированные вкладки объясняют причину через `incompatibility_reason`).

### 6.4. Удаление фона без ореолов

**[Ф]** Текущий `remove_background` оставляет RGB каймы смешанным с исходным фоном. Целевое решение [В]:

1. `original_image` не трогается; первичная маска сегментации сохраняется как `mask` слоя `working-image` (редактируема кистью фона, ползунком границы, ластиком).
2. **Деконтаминация цвета края (defringe)** для полосы `0.02 < α < 0.98`, где `C_bg` оценён по соседним пикселям `α=0` с размытием Гаусса:
   `Ĉ_fg = clip((C_obs − (1−α_est)·C_bg) / max(α_est, ε), 0, 255)`,
   параметр `defringe_strength` (по умолчанию включён, зона 2–5 px). Не размывает текстуру волос, не портит исходник.

---

## 7. Архитектура единой истории

### 7.1. Требования (§5 задания)

- История с момента открытия фотографии, весь жизненный цикл (открытие, обработка, точки глаз/макушки/подбородка, кадр/формат, выравнивание, переходы этапов, слои, фон, одежда, ретушь/пластика/ластик, прозрачность/видимость/положение).
- `Ctrl+Z` / `Ctrl+Shift+Z` глобально во всех разделах; 1 жест = 1 операция; новое действие после undo усекает redo; переходы между разделами не очищают историю; undo восстанавливает согласованное состояние (изображения, слои, маски, геометрия, разметка, настройки).
- Две синхронизированные пары кнопок: после «Печать» на верхней панели + в окне «История», обе управляют одной историей. Дизайн не меняется.

### 7.2. QImage CoW: реальная семантика Qt [Ф]

По официальной документации Qt (Qt 6.12):

- `QImage` — **implicitly shared** класс ([Qt docs: QImage](https://doc.qt.io/qt-6/qimage.html), [Implicit Sharing](https://doc.qt.io/qt-6/implicit-sharing.html)): копирование (`QImage(const QImage&)`, присваивание) — shallow (указатель + refcount), данные копируются только при записи (copy-on-write, detach).
- `QImage::copy(const QRect&)` — **глубокая копия** (новый буфер, копирование пикселей). Не является CoW-операцией.
- `QImage::bits()` (неконстантный) — detach'ит перед возвратом указателя; `constBits()` — без detach. Запись через сырой указатель (`bits()` + `np.frombuffer` без `.copy()`) мутирует буфер **после** detach, но если другой `QImage` разделяет тот же буфер и уже держит NumPy-view, поведение зависит от порядка detach — хрупко.
- `QImage(const uchar* data, ...)` без `cleanupFunction` — **не владеет** буфером; буфер должен жить дольше QImage. Паттерн `QImage(pixels.data, ...).copy()` в текущем коде безопасен только из-за немедленного `.copy()`; удаление `.copy()` без владения буфером — висячий указатель.
- `QImage::cacheKey()` — уникально идентифицирует содержимое (для дедупликации в `bytes_used()`).

**Вывод [В]:** безопасная модель — геттеры возвращают `QImage(self._image)` (shallow, 0 МБ), все записи идут через замену буфера/тайла (новый `QImage` или `detach()` + запись в новый буфер), чтение для NumPy/OpenCV — только через `constBits()` в read-only view + запись результата в новый буфер. Прямая запись в `bits()` разделяемого изображения запрещена. `QImage(pixels.data, ...)` без `.copy()` запрещён (только с `cleanupFunction` или с владением буфером).

### 7.3. Команды и дельты

| Тип шага | Что хранит | Размер на 5472×3648 |
|---|---|---|
| Параметрический (разметка, кроп, формат, матрица слоя, видимость, непрозрачность, проявка, цвет фона) | `before`/`after` чисел | < 2 КБ |
| Растровый (`TilePatchDelta`) | тайлы 256×256, реально изменённые мазком (`before_tiles`, `after_tiles`) | 0,25–1 МБ на мазок (маска: 64–256 КБ) |
| Структурный (добавление/удаление/порядок слоёв) | ссылки CoW на буферы + метаданные | ~0 МБ (без копирования пикселей) |
| Полнослойный (первичная сегментация фона) | CoW-ссылка на предыдущий буфер маски | ~20 МБ (Grayscale8) |

- `DocumentSnapshotStep` (два полных клона) **упраздняется**. Заменяется структурными командами.
- `bytes_used()` считает **реальные уникальные байты** по `cacheKey()` (общие CoW-буферы не учитываются дважды). Лимит по умолчанию **256 МБ** (настраиваемый 128–1024 МБ) + `max_entries = 200`. При превышении вытесняются самые старые растровые дельты снизу стека с сохранением целостности текущего документа.
- Транзакции: `begin_gesture(label, coalesce_key)` → `update_gesture` (без засорения стека) → `commit_gesture`/`abort_gesture` (ровно 1 шаг). Каждый завершённый мазок ретуши/пластики/ластика/фона — отдельный шаг (не 16 мазков разом). Ползунок в пределах жеста сливается в 1 шаг.
- Новое действие после undo усекает redo-ветку. Переключение вкладок/режимов не сбрасывает историю. `jump_to(index)` (окно «История») — через те же дельты.

### 7.4. UI истории

- В `PhotoStudio` — два `QAction` (`undo_action`, `redo_action`) с иконками `themed_icon("undo"/"redo")`, подсказками «Отменить: <шаг> (Ctrl+Z)», `setEnabled(can_undo/can_redo)` от сигналов истории.
- Первая пара — в `main_toolbar` сразу после `mode_actions["print"]` (через `addSeparator()` перед `spacer`).
- Вторая пара — в `HistoryPanel` (уже есть `undo_button`/`redo_button`, `history_panel.py:57–64`), привязана к тем же `QAction`/контроллеру.
- `Ctrl+Z`/`Ctrl+Shift+Z` — на уровне `PhotoStudio` (`WindowShortcut`), работают с момента открытия; в текстовых полях (`QLineEdit`, редактируемый `QSpinBox`) не перехватываются (уже есть `_editing_text_widget`, `main.py:5105`).
- Синхронизация UI из модели — строго через `QSignalBlocker` (защита от циклов `valueChanged`).

---

## 8. Архитектура рендеринга и обработки больших изображений

### 8.1. Измерения в этой песочнице (воспроизводимые)

**Методика.** Чистый NumPy (без Qt), Python 3.11, NumPy 2.4.6, машина песочницы (не целевой ПК). Скрипты: `/tmp/repro_warp.py`, `/tmp/bench_numpy.py`. Не являются базовой линией для Windows, но дают порядок величин и доказывают локальность.

| Измерение | Результат |
|---|---|
| 5472×3648 RGBA uint8 буфер | 79,8 МБ |
| 5472×3648 RGBA float32 буфер | 319,4 МБ |
| Полноразмерная «проявка» (astype+mul+add+clip) | **465 мс** |
| Та же операция на ROI 512×512 | **3,8 мс** (в ~120 раз быстрее) |
| Union bbox двух штрихов в противоположных углах (r=40) | **91% кадра** (vs 0,03% для одного штриха) |
| Тайлы 64×64 / 128×128 / 256×256 / 512×512 | 4902 / 1247 / 330 / 88 тайлов; RGBA-тайл 16 КБ / 64 КБ / 256 КБ / 1 МБ |

**Выводы [В]:** полноразмерные float32 операции на 20 МП — сотни миллисекунд даже для простейшей арифметики; ROI 512×512 — единицы миллисекунд. Пересчёт `union bbox` всех штрихов уничтожает локальность (91% кадра). Пирамида 1:4 (1/16 пикселей) должна дать ~30 мс для той же операции — порядок величины для целевых показателей (§13), не обещание.

**Что не измерено [Г].** Qt-операции (`QImage.copy()`, `PhotoDocument.copy()`, `render()`, `move_layer`, ползунки, мазки в UI) на Windows. Числа предыдущего аудита (§3) — неверифицированы, не использовать как базу. Базовая линия — на Windows (§13).

### 8.2. Трёхуровневый кэш `CompositeRenderer` v2

1. **Уровень 1 (хранилище слоя):** локальный растр (CoW `QImage` / тайловая сетка 256×256) + маска Grayscale8 + `DevelopParams` + `Transform2D`. Одежда — компактный bbox, не пустой холст.
2. **Уровень 2 (кэш проявленного слоя + пирамида 1:2/1:4):** пока не меняются пиксели/`DevelopParams`, проявленный растр кэшируется. Ползунки «Проявки» — пересчёт мип-уровня 1:4 (или 1:2 при зуме) за ~12–30 мс; через 120 мс после остановки — фоновая доводка 1:1 в `QThreadPool` с `generation_id`.
3. **Уровень 3 (композитинг вьюпорта + dirty rect):**
   - Перемещение/масштаб/поворот слоя — **без запуска пиксельных движков**: `render_viewport()` рисует закэшированные текстуры через `QPainter` с матрицей прямо в размер окна (~1000×1200 px) за 3–8 мс.
   - Ведение кисти — обновление только задетых тайлов 256×256 + перерисовка `dirty_rect` за 5–20 мс.
   - Коалесцинг мыши 16 мс (60 Гц): `CanvasLayerManipulator` собирает точки, перерисовка по таймеру кадра.
   - **Финальный экспорт/печать (`render_full_resolution()`)** — строго 1:1 от полноразмерных слоёв (инвариант, как `DT_DEV_PIXELPIPE_EXPORT` в darktable). Превью-масштаб никогда не влияет на экспорт.

### 8.3. Движки

- **Геометрия:** матрица, не пересчёт пикселей. `apply_geometry` на полном кадре при каждом `MouseMove` — упраздняется; вьюпорт рисует через `QPainter.setTransform`.
- **Пластика:** исправление `mx-left, my-top` + отказ от «пересчёта всех штрихов с нуля». Целевое: штрих запекается в тайл при `stroke end` (как Krita paint device), история хранит тайловую дельту. Хранение `DisplacementField` (float32 карта смещений) или послойное применение к тайлам 256×256 — выбрать после базовой линии (оба дают одинаковую скорость 1-го и 50-го мазка).
- **Ретушь:** аналогично пластике (тайловая запекание, не `union bbox` + box-blur на весь bbox).
- **Проявка:** параметрическая, на пирамиде для интерактива, 1:1 в фоне. Порядок `геометрия → пластика → ретушь → проявка` сохраняется (`layer_recipe.py:204`).
- **Ластик/фон:** правка маски по тайлам (`MaskRegionStep` уже есть), `render_region` честно локальный (инвалидация только задетых тайлов).

### 8.4. Асинхронность

- Тяжёлая доводка 1:1 (после отпускания ползунка/границы фона), сегментация, сохранение `.psphoto`, автосейв — в `QThreadPool` с `generation_id` (устаревшая задача прерывается/отбрасывается). Воркер работает только с иммутабельным CoW-снимком.
- Коалесцинг мыши и троттлинг перерисовки до 60 Гц — обязательны (защита GUI от очереди отстающих кадров).

---

## 9. Принцип разделения обработки, формата/разметки и печати

- **Обработка** (Этап 1) и **разметка** (Этап 2) — разные поля одного `MarkupState` (`free_rotation` vs `eye_alignment`), не дублируют и не сбрасывают друг друга. Свободный наклон в обработке не трогает точки глаз; выравнивание глаз в разметке не трогает `free_rotation`.
- **Формат** — `format_spec` в `MarkupState`. Смена формата/разметки — обычная команда истории (`UpdateMarkupCommand`), не пересоздание документа. Маска фона, ретушь и слои хранятся с привязкой к системе координат выровненного фото/кадра, поэтому смена кропа/формата сохраняет сделанную обработку в области пересечения (комбинация 4А + мягкое автоцентрирование с откатом по `Ctrl+Z` — см. Вопрос 4).
- **Печать/экспорт** — читают `render_full_resolution()` от текущего документа, не меняют документ. Переход к печати не склеивает фотографию в один слой.
- **Переходы между этапами** — смена `composition_locked` (вид), не уничтожение документа. `unlock_composition` больше не вызывает `set_document(None)`.

---

## 10. Предложение по формату проекта

### 10.1. Единый `.psphoto` v2

- **Запись:** только `.psphoto` v2 (и для «Сохранить проект», и для `RecoveryManager`). Атомарная запись: `.tmp` + `fsync` + `os.replace()`. Двухфазно для recovery: `recovery_next.psphoto.tmp` → `os.replace("recovery_current.psphoto")`, предыдущий валидный снимок сохраняется до завершения нового.
- **Структура (ZIP):**
  - `manifest.json` (`schema_version: 2`, размеры холста, DPI, уголок, активный слой/вкладка, SHA-256 каждого ресурса);
  - `markup.json` (глаза/макушка/подбородок, `free_rotation`, `eye_alignment`, `crop_rect`, `format_spec`, `composition_locked`);
  - `source/original.png` (или исходный JPEG без перекодирования + хэш);
  - по каждому слою: `layers/<id>/pixels.png` (для сплошного цветного фона — только цвет в JSON, без 20-МП PNG; для одежды — компактный растр), `layers/<id>/mask.png`, `layers/<id>/source_mask.png`, плюс в `manifest.json` — `geometry`, `opacity`, `visible`, `develop_params`, `warp/retouch_strokes`, `defringe`, `bg_color`, `threshold`, `border`.
- **Чтение:** старые `.psphoto` v1 и `.pstudio` — через миграционный адаптер (с исправлением бага `canvas_size` — размер берётся из явного поля снимка, а не из `original_image.size()`). Неизвестная `schema_version` отвергается с понятной ошибкой.
- **Быстрое сохранение:** в GUI-потоке за < 2 мс снимается CoW-снимок указателей; кодирование PNG (`zlib=1` для recovery, `zlib=3` для файла) — в фоне. Пользователь продолжает рисовать без лага.
- **Восстановление:** при штатном выходе recovery-файл помечается чистым и удаляется; при падении — предложение восстановить при следующем запуске (разметка, слои, маски, одежда, настройки — полностью).

### 10.2. История внутри проекта — рекомендация

**Рекомендация [В]: Вариант А — не хранить стек Undo/Redo в `.psphoto` по умолчанию** (как PSD/GIMP XCF/Krita `.kra`). Сохраняется 100% неразрушающего состояния (исходник, слои, маски, проявка, разметка, трансформации), но не стек шагов.

| Критерий | А: не хранить историю | Б: хранить историю |
|---|---|---|
| Размер на 5472×3648 | Компактный (исходник + слои + маски + параметры) | +30…+250 МБ за 30–50 тайловых дельт |
| Скорость сохранения | Быстрая (фон, быстрое сжатие) | В 2–4 раза медленнее (сериализация дельт) |
| Надёжность при смене версий | Высокая (декларативное состояние) | Хрупкая (формат команд/движков) |
| После открытия | Все настройки редактируемы, `Ctrl+Z` к мазкам прошлой сессии нет | `Ctrl+Z` к мазкам прошлой сессии есть |

Альтернатива — опциональная галочка «Сохранять последние N шагов» (по умолчанию выкл.). **Решение требует согласования** (Вопрос 2).

---

## 11. План внедрения по этапам с зависимостями

План учитывает зависимости: модель документа, история и границы рендеринга проектируются согласованно. Не начинаем с тайлового рендеринга, а потом выясняем историю. Без полной переписки и без GPU.

### Этап 0. Подготовка (зависит от: согласование §12)

- Синхронизация веток (Вопрос 1): fast-forward текущей ветки до `origin/arena/d0fc4d89-photostudio` (`1973cbb`) или новая ветка от него. `main` не трогается, прежние ветки не удаляются.
- Снятие **воспроизводимой базовой линии** на Windows (§13): время операций, RSS, отзывчивость на 5472×3648. Без неё целевые показатели не фиксируются.
- Фиксация регрессионных тестов экспорта/DPI/печати.

*Критерий готовности:* ветка содержит актуальный код; базовая линия записана; тесты экспорта/печати проходят на 100%.

### Этап 1. Критические баги данных, CoW и ROI (P0; зависит от: Этап 0)

- `warp_engine.py`: вычитание `left/top` при выборке + честный тест пикселей.
- `photo_document.py`: геттеры на CoW (`QImage(self._image)`), защита мутаций (запрет прямой записи в `bits()` разделяемого изображения, владение буферами для `QImage(pixels.data, ...)`).
- `document_history.py`: честный `bytes_used()` с дедупликацией по `cacheKey()`, рабочий лимит, устранение двойного рендера в `undo()`/`redo()`.

*Критерии:* мазок пластики в любой точке даёт гладкую деформацию; `PhotoDocument.copy()` — миллисекунды и ~0 МБ RSS (замерить на Windows, не обещать число до замера); `bytes_used()` > 0 и соответствует уникальным буферам; undo/redo — ровно 1 перерисовка.

### Этап 2. Единый документ с открытия, транзакционная история, кнопки Undo/Redo (P0; зависит от: Этап 1)

- `photo_document.py`: `MarkupState`, создание `PhotoDocument` в `load_photo()`.
- `document_history.py`: команды разметки/кропа/формата/выравнивания/блокировки, команды слоёв/фона/одежды, `TilePatchDelta` 256×256, транзакции жестов (1 жест = 1 шаг), поштучный откат мазков.
- `main.py`: пара кнопок после «Печать», глобальные `undo_action`/`redo_action`, перевод `remove_background`/кисти фона/одежды/видимости/разметки на единую историю, удаление `_background_undo_stack`.
- `history_panel.py`, `processing_section.py`, `processing_controller.py`: подключение кнопок окна «История» к тем же `QAction`.

*Критерии:* две пары кнопок + `Ctrl+Z`/`Ctrl+Shift+Z` работают во всех разделах с открытия; откат проходит сквозь «Готово»/«Изменить кадрирование»; 50 мазков укладываются в бюджет памяти без неконтролируемого RSS.

### Этап 3. Единая подсистема кистей, контур, `[`/`]`/`Х`/`Ъ` (P0; зависит от: Этап 2)

- Новый `brush_controller.py` + `brush_geometry.py`: единые единицы/масштаб, `T⁻¹` для координат и радиуса.
- `layer_interaction.py`: `eraser_brush` в `_is_stroke_tool_enabled()`, обновление контура во время drag, приоритет курсора кисти, `T⁻¹`.
- `markup_view.py`: мгновенная инициализация контура (`mapFromGlobal(QCursor.pos())`), очистка на `leaveEvent`, двойное кольцо + пунктир мягкости, `BlankCursor` только при рисуемом контуре.
- `processing_section.py`, `main.py`: `valueChanged` всех спинбоксов → контур, синхронизация `eraser_brush_button`, единый обработчик `[`/`]`/`Х`/`Ъ` (EN/RU, защита фокуса текстовых полей).

*Критерии:* ластик стирает (не двигает слой); контур всех 4 кистей мгновенный, масштабируется с зумом, реагирует на спинбоксы, следует во время drag, не попадает в экспорт/печать; `[`/`]`/`Х`/`Ъ` во всех 4 кистях, не мешают вводу цифр.

### Этап 4. Свободная матрица слоёв, одежда, ластик, defringe (P1; зависит от: Этапы 1–3)

- `tool_compat.py` (уже корректна — проверить применение), `processing_controller.py`, `processing_section.py`: Проявка для фона/фото/одежды, Ретушь/Пластика для фото/одежды, Ластик для всех.
- `background_editor.py`, `mask_feather.py`, `main.py`: сохранение первичной маски + `original_image`, defringe против ореолов, отвязка `background_brush.py` от `"5.0.0"`.
- `clothing_import.py`, `smart_guides.py`: компактное хранение одежды + направляющие по `layer_content_bounds`.

*Критерии:* любой инструмент на целевых слоях в произвольном порядке; на портрете с цветным фоном розовый ореол подавлен без обрезки прядей.

### Этап 5. Производительность на 5472×3648 (P0/P1; зависит от: Этапы 1–4)

- `photo_document.py`: `CompositeRenderer` v2 (тайловый кэш 256×256, честный `render_region()`, `render_viewport()` через `QPainter`+матрица, `render_full_resolution()` для экспорта/печати).
- `develop_engine.py`: пирамида 1:2/1:4 + фоновая доводка 1:1 в `QThreadPool` с `generation_id`.
- `retouch_engine`/`warp_engine`/`eraser_engine`: работа по тайлу/полю смещений без `union bbox` с нуля.
- `layer_interaction.py`: коалесцинг `MouseMove`, троттлинг до 60 Гц.

*Критерии (зафиксировать после базовой линии, не до неё):* сдвиг слоя — единицы миллисекунд (матрица, без пиксельных движков); ползунки проявки — десятки миллисекунд на пирамиде + тихая доводка 1:1; сегмент кисти в любом углу (1-й и 50-й мазок) — десятки миллисекунд; экспорт/печать строго 1:1.

### Этап 6. Единый `.psphoto` v2 и фоновое восстановление (P1; зависит от: Этапы 2, 4, 5 + Вопрос 2)

- `psphoto.py`: схема v2 (`MarkupState`, компактные слои, настройки фона/проявки/одежды, быстрое сжатие, атомарная запись).
- `recovery.py`, `main.py`: фоновая запись `.psphoto` v2 по CoW-снимку без блокировки GUI; адаптер чтения v1/`.pstudio` (починка `canvas_size`); полное восстановление разметки и редактируемости фона; `QStandardPaths.AppDataLocation`.

*Критерии:* кадрированный проект 5472×3648 сохраняется/открывается идентично после удаления исходного JPEG; автосохранение блокирует GUI < 5 мс (замерить).

### Этап 7. Сквозная регрессионная приёмка (P0; зависит от: Этапы 1–6)

- Весь `tests/` + `benchmarks/` + ручной чеклист на 5472×3648 (§13).

*Критерий:* 100% автоматических тестов + ручной чеклист на Windows.

---

## 12. Риски, спорные вопросы и решения, требующие согласования

### 12.1. Риски

| Риск | Митигация |
|---|---|
| Мутация разделяемого `QImage` через `bits()`/NumPy без `detach()` | Все движки читают через `constBits()` (read-only), пишут в новый буфер/тайл; запрет прямой записи в разделяемый буфер; тесты на разделяемость |
| Гонки фонового воркера 1:1 и нового действия в GUI | Воркер только с иммутабельным CoW-снимком, результат с `generation_id`, устаревший отбрасывается |
| Циклические сигналы виджетов при восстановлении из undo | Строго `QSignalBlocker` при синхронизации UI из модели |
| Чрезмерно агрессивный defringe обесцвечивает светлые волосы | Зона только `0.02 < α < 0.96`, ограничение сдвига хроматичности, параметр силы 0–100% |
| Повреждение файла при выключении во время записи | Двухфазная запись `.tmp` → `fsync` → `os.replace()`, предыдущий валидный снимок сохраняется |
| Различия кодов `Х`/`Ъ` Windows vs Linux в тестах | Проверка по `nativeVirtualKey` (0xDB/0xDD) + `Qt.Key_BracketLeft/Right` + символам |
| Падение скорости на Xeon E5-2630 v2 (AVX1/DDR3) в 1,6–2,2 раза vs стенд | Базовая линия на целевом ПК; тайлы 256×256 хорошо параллелятся на 6 ядрах; не обещать FPS до замера |
| Тихий откат кисти фона на полный кадр при другой сборке OpenCV | Отвязка от `"5.0.0"`, валидация через `_validated_fixedpoint_kernel` canary |

### 12.2. Вопросы, требующие согласования (без ответа — не начинать реализацию)

**Вопрос 1. Синхронизация веток.** Текущая ветка `arena/1a8d7608-photostudio` — от `main` (`952e835f`, без кода обработки). Весь актуальный код — на `origin/arena/d0fc4d89-photostudio` (`1973cbb`). Подтверждаете fast-forward текущей ветки до `1973cbb` (без касания `main` и без удаления прежних веток) перед Этапом 0?

**Вопрос 2. История внутри `.psphoto`.** Рекомендация — Вариант А (не хранить стек Undo, сохранять 100% неразрушающего состояния, как Krita/Photoshop), либо опциональная галочка «Сохранять последние N шагов» (по умолчанию выкл.). Какой вариант выбираем?

**Вопрос 3. Единый формат.** Подтверждаете `.psphoto` v2 как единственный формат записи (и для проекта, и для автосохранения) с чтением старых v1/`.pstudio` через адаптер?

**Вопрос 4. Смена кропа/формата после обработки.** Подтверждаете комбинацию 4А (неразрушающе в координатах выровненного фото, обработка сохраняется в области пересечения, обычный шаг истории `Ctrl+Z`) + мягкое автоцентрирование/сохранение слоёв?

**Вопрос 5. Размер тайла.** Предлагается 256×256 (обоснование §4). Подтверждаете, или предпочитаете 512×512 (предложение предыдущего аудита)? Окончательный размер фиксируется после базовой линии.

**Вопрос 6. Лимит памяти истории.** Предлагается 256 МБ + 200 записей (настраиваемый 128–1024 МБ). Подтверждаете? Предыдущий аудит предлагал 512 МБ.

---

## 13. Перечень тестов и измерений для каждого этапа

### 13.1. Базовая линия (Этап 0, на Windows, 5472×3648)

Зафиксировать **до** любых правок (методика: `QT_QPA_PLATFORM` не использовать, реальный GUI, реальная фотография 5472×3648, Xeon E5-2630 v2 / 16 ГБ RAM / GTX 1050):

- `QImage(img)` (CoW) vs `img.copy()` (глубокая): время + RSS;
- `layer.image` (чтение геттера), `PhotoDocument.copy()` (4 слоя): время + RSS;
- 1 шаг `DocumentSnapshotStep`: время + RSS + `bytes_used()`;
- сдвиг слоя (`move_layer`): мс/событие, FPS, с открытой «Проявкой» и без;
- ползунок «Проявка»: 1-й тик и следующие тики;
- мазок «Ретушь»/«Пластика»/«Ластик»: 1-й сегмент, локальные сегменты, сегмент в противоположном углу, 50-й мазок;
- `render_region(128×128)` после правки маски 64×64;
- автосохранение: время блокировки GUI + размер файла;
- длительная работа (2–3 мин, 2 цикла автосейва): RSS в Диспетчере задач, отсутствие подвисаний.

**Не выдавать желаемые показатели за измеренные.** Целевые показатели фиксируются **после** базовой линии.

### 13.2. Автоматические тесты (по этапам)

**Этап 1:**
1. `test_history_memory_rss.py`: `bytes_used() > 0`, соответствие уникальным `cacheKey()`, вытеснение при превышении лимита, RSS в коридоре при 60 мазках.
2. `test_warp_engine_accuracy.py`: градиент/сетка в 4 углах и центре (`left > local_w`), отсутствие клемпинга, монотонность, неизменность вне радиуса, попадание по трансформированному слою одежды.
3. `test_qimage_cow.py`: разделяемость после CoW-чтения, различение после записи, отсутствие порчи снапшотов, время жизни буфера.

**Этап 2:**
4. `test_unified_history_workflow.py`: `load_photo → точки → align → формат → кроп → «Готово» → фон → одежда → сдвиг → проявка → ретушь → пластика → ластик → полный Ctrl+Z до открытия → Ctrl+Shift+Z обратно` с побайтовой проверкой + синхронность обеих пар кнопок.

**Этап 3:**
5. `test_brushes_and_hotkeys_ui.py`: реальные `QMouseEvent` для всех 4 кистей (ластик меняет маску, не `geometry`); контур без движения мыши; `spinbox.setValue` обновляет контур; контур следует во время drag; `QKeyEvent` `[`/`]`/`Х`/`Ъ` во всех 4 кистях + игнорирование в `QSpinBox`/`QLineEdit`.

**Этап 4:**
6. `test_background_defringe_and_layers.py`: синтетический портрет с полупрозрачными прядями на красном/синем фоне → белый → замер ореола (`max(R−G)`) до/после defringe.

**Этап 5:**
7. `benchmarks/perf_5472x3648.py`: латентность сдвига слоя, ползунка проявки, сегментов всех кистей, блокировки GUI при автосохранении. Обязательный прогон `test_photo_export_*`, `test_print_layout*`, `test_print_physical*`, `test_markup_navigation*`, `test_interface_appearance*`.

**Этап 6:**
8. `test_project_and_recovery_cropped.py`: сохранение кадрированного проекта → удаление исходного JPEG → открытие `.psphoto` и снимка восстановления → проверка кропа, точек, слоёв, одежды, редактируемости фона.

### 13.3. Ручной чеклист на целевом ПК (Windows 10, Xeon E5-2630 v2, 16 ГБ RAM)

1. Открыть кадр 5472×3648: после «Печать» — пара «Отмена»/«Повтор», дизайн не нарушен (светлая/тёмная темы).
2. Подвигать точки глаз/макушки/подбородка, выровнять по глазам, сменить формат (Паспорт РФ → Шенген), `Ctrl+Z`/`Ctrl+Shift+Z` и кнопки — каждый шаг мгновенно отменяется/повторяется.
3. «Готово», окно «История» — история разметки сохранена, кнопки синхронны с верхней панелью.
4. Удалить цветной фон на сложных волосах, 200–300% — нет розовой каймы, доработка кистью фона.
5. Добавить костюм, подвигать/помасштабировать при открытой/закрытой «Проявке» — плавность, направляющие по краям одежды.
6. Ползунки Проявки на фоне/фото/одежде; ретушь и пластика ворота; ластик; EN↔RU, `[`/`]`/`Х`/`Ъ`, ввод числа в поле размера кисти без движения мыши.
7. 2–3 минуты работы (2 цикла автосейва 45 с) — нет подвисаний, ОЗУ < 1,5–2,2 ГБ.
8. Сохранить `.psphoto`, завершить процесс через Диспетчер задач после правок, перезапустить — корректное восстановление.
9. Экспорт PNG/JPEG (физический размер, 300/600 DPI, уголок, резкость 20 МП, нет контура кисти) + пробный печатный лист.

---

## 14. Резюме

### Что подтверждено [Ф]

- Баг `WarpEngine.apply()` (ROI-координаты) — воспроизведён в этой песочнице (чистый NumPy).
- `DocumentSnapshotStep.bytes_used() == 0` при глубоких копиях — прочитан в коде; лимит 96 МБ не работает.
- Принудительный `.copy()` в геттерах убивает CoW — прочитан в коде; семантика подтверждена документацией Qt.
- Истории до «Готово» нет; `unlock_composition` уничтожает историю — прочитан в коде.
- Двойной рендер undo/redo; `render_region` не локальный; `apply_recipe`/`apply_develop` полноразмерные; `union bbox` всех штрихов — прочитан в коде + NumPy-замеры (465 мс vs 3,8 мс, 91% кадра).
- Ластик из UI двигает слой (пропущен в `layer_interaction`); `[`/`]` только для фона; 5 дефектов курсора; нет defringe; жёсткая проверка `"5.0.0"`; `smart_guides` по холсту; два формата проекта; потеря разметки при открытии `.psphoto` — прочитан в коде.
- Матрица совместимости уже корректна (опровержение пункта 15 предыдущего аудита).
- Сравнительное исследование 4 проектов по исходникам с commit-ссылками (§3).

### Что опровергнуто / устарело

- Пункт 15 предыдущего аудита (ограничения матрицы) — опровергнут.
- Пункт 5 (шорткаты только в `ProcessingSection`) — устарел (глобальные `QShortcut` есть, но no-op до «Готово»).
- Числа §3 предыдущего аудита — неверифицированы, не использовать как базу.
- «Любой кадрированный `.pstudio` не открывается» — не подтверждено как «любой», требует теста.

### Что предлагается [В]

- Единый `PhotoDocument` с `MarkupState` с момента открытия; `composition_locked` — вид, не пересоздание документа.
- Команды + `TilePatchDelta` 256×256 + честный `bytes_used()` + лимит 256 МБ/200 записей.
- CoW `QImage` (без `.copy()` в геттерах, запрет записи в разделяемый буфер).
- Трёхуровневый кэш рендера (тайлы 256×256 + пирамида 1:4/1:2 + `QPainter`-матрица + dirty rect + `render_full_resolution` 1:1).
- Асинхронность (`QThreadPool` + `generation_id` + CoW-снимки) + коалесцинг мыши 16 мс.
- Единый `BrushController` (`T⁻¹`, контур, `[`/`]`/`Х`/`Ъ` для всех кистей).
- Defringe, компактная одежда, направляющие по содержимому.
- Единый `.psphoto` v2 (ZIP, SHA-256, атомарная запись, чтение v1/`.pstudio`) + фоновое восстановление.
- Поэтапный план из 8 этапов (0–7) с зависимостями, без GPU и без полной переписки.

### Что требует согласования

- Вопрос 1: синхронизация веток (fast-forward до `1973cbb`).
- Вопрос 2: хранить ли историю в `.psphoto` (рекомендация — нет, либо опционально).
- Вопрос 3: `.psphoto` v2 как единственный формат записи.
- Вопрос 4: смена кропа/формата после обработки (4А + автоцентрирование).
- Вопрос 5: размер тайла 256×256 vs 512×512.
- Вопрос 6: лимит истории 256 МБ vs 512 МБ.

**После подготовки этого предложения — остановиться и дождаться обсуждения. Никакой реализации без отдельного согласования.**

---

## Приложение A. Точные ссылки на исходники

### PhotoStudio (`origin/arena/d0fc4d89-photostudio`, `1973cbb`)

- `photo_document.py:23,44,60,64,91,109,150,195,256,417,425` — `.copy()` в геттерах/конструкторах; `:95–107` — `set_mask_region` через `bits()`; `:498–514` — `_processed_layer`; `:536–558` — `render_region`; `:560–590` — `render`.
- `warp_engine.py:99–173` — `WarpEngine.apply`, `_affected_region`, `_bilinear_sample`; `:131–132` — `xx += left`.
- `document_history.py:50` — `DEFAULT_MEMORY_LIMIT = 96 МБ`; `:99–141` — `MaskRegionStep`/`ImageRegionStep`; `:175–194` — `DocumentSnapshotStep` (`bytes_used() == 0`); `:460–470` — `_enforce_limits`.
- `processing_controller.py:111` — `set_document` (`_history.clear()`); `:127–157` — `_on_history_changed`/`undo`/`redo`/`_after_history_change` (двойной рендер); `:600–641` — `_rebuild_preview`/`_emit_preview`/`_touch`; `:666–686` — `accept_pending_as_history`.
- `layer_interaction.py:302–314` — `_is_stroke_tool_enabled` (без eraser); `:488–500` — перехват `MousePress/Move`.
- `main.py:5089–5094` — глобальные `QShortcut` undo/redo; `:5467` — `undo_document_action` (no-op до документа); `:6636–6709` — `remove_background`; `:7308` — `lock_composition`; `:7700` — `unlock_composition`; `:5339–5440` — `_load_document_from_payload`/`_open_restored_document`; `:3107–3110,3176` — `[`/`]` только для фона; `:4206–4222` — `main_toolbar` (без undo/redo).
- `tool_compat.py:22–52` — матрица совместимости (корректна).
- `eraser_engine.py` — `apply_stroke`, `default_ceiling` (корректны).
- `layer_recipe.py:147–218` — `apply_retouch` (union bbox), `apply_recipe` (полный кадр).
- `develop_engine.py:73–130` — `apply_develop` (полноразмерные float32).
- `background_brush.py:167` — `cv2.__version__ == "5.0.0"`.
- `smart_guides.py:60–80,106–107` — границы по холсту, не по содержимому.
- `psphoto.py` (`FORMAT_VERSION=1`), `recovery.py` (`FORMAT_VERSION=2`, `:296` — интервал 45 с).
- `markup_view.py:877–887,1009–1012` — контур кисти; `processing_section.py:299,320,371` — спинбоксы радиусов.
- `tests/test_document_history.py:362` — `assertEqual(step.bytes_used(), 0)`; `tests/test_engine_locality.py:73–82` — слабый тест пластики.

### PhotoCraft (`88ea50b3`)

- `docs/architecture.md` §1.1, §5, §6, §7.1, §11 — CoW-тайлы 256×256, `Op`-транзакции, `plan(region)`, снапшоты, damage.
- `crates/doc/src/lib.rs:697,730,986` — `LayerContent`, `Layer`, `Document`.
- `crates/raster/src/lib.rs:1–7` — `Surface` (256×256, `Arc`-shared).
- `crates/engine/src/facade.rs` — `Session` (единый реестр команд).
- `crates/compose/src/lib.rs` — CPU-референс (per tile, rayon).
- `crates/paint/src/lib.rs`, `mip_cache.rs`, `render.rs`, `dynamics.rs`, `outline.rs` — штрихи как данные, LRU-пирамиды, outline.

### GIMP/GEGL (GEGL `8de190fd`, GIMP `ca34cab8`)

- `developer.gimp.org/resource/writing-a-filter/architecture-install/` — типы операций, `GeglOperationFilter`/`PointFilter`/`AreaFilter`/`Composer`/`Source`/`Sink`.
- `gegl/buffer/gegl-buffer-config.c:148,157,166` — тайлы 128×128, кэш 512 МБ.
- `gegl/buffer/gegl-tile.h`, `gegl-buffer.c`, `gegl-buffer-backend.h` — `GeglTile`, `GeglBuffer`, бэкенды RAM/file/tiledir.
- `gegl/operation/gegl-operation-filter.c` — `GeglOperationFilter::process`, `prepare`, `get_required_for_output`.
- `app/core/gimpimage.h` (`GimpImage`), `gimplayer.h` (`GimpLayer`), `gimpdrawable.h` (`GimpDrawable`), `gimplayermask.h` (`GimpLayerMask`).
- `app/core/gimpdrawableundo.h/.c` (`GimpDrawableUndo`: `GeglBuffer *buffer; gint x, y`, `gimp_drawable_undo_pop`, `gimp_drawable_swap_pixels`).

### Krita (`4422e28d`)

- `libs/image/kis_image.h` — `KisImage` (оркестратор, `KisStrokesFacade`, `KisUndoStore`, `clone`).
- `libs/image/tiles3/kis_tiled_data_manager.h` — `KisTiledDataManager` (`getTilesPair`, `getTile`).
- `libs/image/tiles3/kis_tile_data_interface.h:27–28` — тайлы 64×64.
- `libs/image/tiles3/kis_memento.h`, `kis_memento_manager.h` — `KisMemento` (extent, old/new pixel).
- `libs/ui/KisDocument.h:544`, `KisDocument.cpp:296,613` — `KisImageSP` + `KUndo2Stack`, автосейв 300 с.
- `KisDocument.cpp:167–292` — кастомный `UndoStack` (postponed jobs, `tryBarrierLock`).

### darktable (`71da58ba`)

- `src/develop/pixelpipe.h:41–60` — `DT_DEV_PIXELPIPE_EXPORT/FULL/PREVIEW/THUMBNAIL/PREVIEW2`.
- `src/develop/pixelpipe_hb.h` — `dt_dev_pixelpipe_t`, `dt_dev_pixelpipe_iop_t` (`hash`, `buf_in/out`, `processed_roi_in/out`, `process_cl_ready`, `process_tiling_ready`).
- `src/develop/tiling.h` — `dt_develop_tiling_t` (`factor`, `overlap`, `align`), `process_tiling`.
- `src/develop/develop.h:34–49,200–228` — `dt_dev_history_item_t`, `dt_develop_t` (`history`, `history_end`, `focus_hash`, `history_sealed`, `snapshot_id`).
- `src/develop/imageop.h` — `dt_iop_module_t`, `dt_iop_roi_t`.
- `docs.darktable.org/usermanual/.../the-pixelpipe-and-module-order/` — FULL (ROI) vs EXPORT (full), cut-down pipe для retouch/crop/liquify, high-quality mode.

### Qt (документация, Qt 6.12)

- [QImage](https://doc.qt.io/qt-6/qimage.html) — implicit sharing, `copy()` (глубокая), `bits()`/`constBits()`, `cacheKey()`, `QImage(const uchar*, ...)` без владения.
- [Implicit Sharing](https://doc.qt.io/qt-6/implicit-sharing.html) — shallow vs deep, detach при записи.

---

## Приложение B. Воспроизводимые скрипты измерений (эта песочница)

- `/tmp/repro_warp.py` — баг `WarpEngine.apply()` (чистый NumPy, градиент 400×300, мазок (220,160)): buggy 1 цвет vs correct 66 цветов в 11×11.
- `/tmp/bench_numpy.py` — полноразмерные операции (465 мс vs 3,8 мс), union bbox 91%, счёт тайлов 4902/1247/330/88.

Скрипты находятся вне репозитория (как и в предыдущем аудите) и в отчёт не коммитились. Qt-замеры на Windows — см. §13.1.

---

*Конец предложения. Ожидается обсуждение и согласование (§12) перед любой реализацией.*