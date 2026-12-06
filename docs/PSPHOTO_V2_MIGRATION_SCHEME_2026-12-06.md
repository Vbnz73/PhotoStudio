# Техническая схема перехода к единому формату `.psphoto v2`

**Статус документа:** проектно-архитектурная спецификация (без изменения текущего формата хранения проектов на текущем этапе).  
**Базовая ветка анализа:** `arena/d0fc4d89-photostudio` (`b8fa447`) + подготовительные исправления на `arena/34b683ac-photostudio`.  
**Связанный документ:** `docs/ARCHITECTURE_PROPOSAL_2026-12-06.md` (§6, §7, §8, §9, §10, §11 Этап 6).

---

## 1. Цель и согласованные принципы

Унификация сохранения проектов и аварийного восстановления вокруг **единого формата `.psphoto v2`** устраняет расхождение между двумя несовместимыми механизмами:

- `psphoto.py` (`FORMAT_VERSION = 1`, ZIP-контейнер `manifest.json` + `document.json` + PNG + SHA-256);
- `recovery.py` (`FORMAT_VERSION = 2`, плоский JSON `.pstudio` и `recovery-session.json` с PNG в hex-строках).

Ключевые согласованные требования для этапа реализации `.psphoto v2`:

1. **Единый формат записи `.psphoto v2`:** и «Сохранить проект» (`Ctrl+S`), и фоновое автосохранение `RecoveryManager` пишут только `.psphoto v2` (с атомарной записью `.tmp` + `fsync` + `os.replace`, а для recovery — двухфазной схемой `recovery_next.psphoto.tmp` → `recovery_current.psphoto`).
2. **Чтение старых форматов с миграцией внутреннего представления:** поддержка открытия `.psphoto v1`, `.pstudio` (`recovery.FORMAT_VERSION = 2`) и старых снимков `recovery-session.json` через единый миграционный адаптер в памяти (включая корректное восстановление `canvas_size` и `composition_rect` независимо от `original_image.size()`).
3. **Запрет автоматической перезаписи исходного файла:**
   - исходный файл фотографии (`source_path`, JPEG/PNG на диске) **никогда** не изменяется и не перезаписывается при сохранении проекта, автовосстановлении, экспорте или открытии проекта;
   - при открытии устаревшего файла (`.psphoto v1` или `.pstudio`) миграция происходит **только во внутреннее представление (`PhotoDocument`) в памяти**; исходный файл на диске не переписывается в `v2` автоматически (сохранение в `v2` выполняется только по явному действию пользователя — «Сохранить проект» / «Сохранить как…», при этом для legacy-пути `.pstudio` / `v1` предлагается сохранение в `.psphoto`).
4. **Отказ от сохранения истории Undo/Redo в файле проекта:**
   - в `.psphoto v2` стек команд Undo/Redo не сериализуется (аналогично Krita `.kra`, GIMP `.xcf`, PSD);
   - взамен в файле сохраняется **100% конечного неразрушающего состояния документа**: исходник, все слои с базовыми пикселями, редактируемыми масками и потолками восстановления (`source_mask`), параметрическими рецептами, геометрией, состоянием разметки/формата/кропа (`MarkupState`) и контекстом продолжения сессии (`active_layer`, `active_section`, настройки фона).
   - при открытии проекта инициализируется чистый `DocumentHistory` с настроенным лимитом памяти (по умолчанию **256 МБ**, диапазон 128–1024 МБ).

---

## 2. Целевая структура контейнера `.psphoto v2` (ZIP)

```text
project.psphoto (ZIP, schema_version = 2)
├── manifest.json             # метаданные схемы, canvas/markup-сводка, список ресурсов и SHA-256
├── markup.json               # MarkupState: формат, кроп, углы, точки разметки, уголок печати
├── document.json             # стек слоёв, параметры фона/деконтаминации, ссылки на ресурсы, extra
├── source/
│   └── original.png          # либо original.<ext> + флаг lossless/original_bytes при сохранении JPEG-оригинала
└── layers/
    └── <layer_slug>/
        ├── pixels.png        # базовый растр слоя (опускается для solid-color background-fill)
        ├── mask.png          # текущая редактируемая маска Grayscale8
        └── source_mask.png   # исходная альфа Grayscale8 (потолок восстановления резинки)
```

### 2.1. Схема `manifest.json` (`schema_version = 2`)

```json
{
  "format": "PhotoStudio project",
  "schema_version": 2,
  "format_version": 2,
  "app_version": "...",
  "saved_at": 1796515200.0,
  "kind": "project | recovery",
  "document_id": "uuid",
  "revision": 42,
  "canvas": [1200, 1500],
  "source_path": "C:/Photos/IMG_0001.jpg",
  "source_origin": {
    "resource": "source/original.png",
    "width": 5472,
    "height": 3648,
    "sha256": "..."
  },
  "session": {
    "active_layer": "working-image",
    "active_section": "eraser",
    "active_tool": null,
    "eraser_mode": "erase"
  },
  "capabilities": {
    "tile_size": 256,
    "history_persisted": false
  },
  "resources": [
    {"path": "markup.json", "sha256": "...", "bytes": 412},
    {"path": "document.json", "sha256": "...", "bytes": 1840},
    {"path": "source/original.png", "sha256": "...", "bytes": 19402111}
  ],
  "extensions": {}
}
```

### 2.2. Схема `markup.json` (разделение разметки, формата и обработки)

Позволяет сохранять всю сделанную обработку при смене кропа/формата (архитектурное направление §9 `ARCHITECTURE_PROPOSAL_2026-12-06.md`):

- `source_size`: `[width, height]` исходного кадра;
- `format_spec`: `{id, label, width_mm, height_mm, units, dpi, head_size_mm, face_size_mm, top_margin_mm, bottom_margin_mm}`;
- `crop_rect`: `[x, y, w, h]` в координатах выровненного исходного кадра;
- `eye_alignment`: `float` (выравнивание глаз из этапа разметки);
- `free_rotation`: `float` (свободный наклон из этапа обработки — независим от `eye_alignment`);
- `points`: `{left_eye, right_eye, head_top, chin, face_rect, auto_detected}`;
- `corner`: `{enabled, corner_type, corner_shape, width_mm, height_mm, position}`;
- `composition_locked`: `bool`;
- `extensions`: `{}` (резерв под новые параметры разметки без ломки схемы).

### 2.3. Схема `document.json` (слои, маски, параметры, расширяемость)

Для каждого слоя в `layers[]`:

- идентификация и порядок: `layer_id`, `name`, `role` (`replaceable-background`, `working-image`, `subject`, `clothing`, `outside-original-white-canvas`, `protected-stamp-corner`), `order`;
- видимость и композитинг: `visible`, `opacity`, `blend_mode` (по умолчанию `"normal"`), `bounds` / `content_rect` (компактный bbox в координатах холста или выровненного источника — для `clothing` исключает хранение пустого 20-МП холста);
- ресурсы (относительные пути в ZIP):
  - `pixels`: путь к PNG (или `null`, если `fill_color` задан для однотонного `replaceable-background`);
  - `fill_color`: `"#RRGGBB"` / `[r, g, b, a]` для сплошного цветного фона;
  - `mask`: путь к `mask.png` (`Grayscale8`);
  - `source_mask`: путь к `source_mask.png` (`Grayscale8`, для потолка восстановления в `eraser_engine.default_ceiling`);
- неразрушающий рецепт и параметры обработки:
  - `recipe.version` + `recipe.geometry` (`dx, dy, scale, rotation`, в перспективе `Transform2D`);
  - `recipe.develop`: открытый словарь технических параметров (сейчас 7 ключей: `exposure`, `brightness`, `contrast`, `highlights`, `shadows`, `white_balance`, `saturation`; новые параметры типа `whites`, `blacks`, `temperature`, `tint`, `clarity`, `vibrance`, `curves`, `defringe` добавляются как опциональные ключи со значениями по умолчанию при чтении);
  - `recipe.warp` (`strokes`, `protection`) и `recipe.retouch` (`strokes`) — а при запекании в базовые тайлы (Этап 5) данные слоя сохраняются без потери неразрушаемости исходника `source/original.*`;
  - `background`: настройки удаления/доводки фона (если применимы к слою — `bg_color`, `threshold`, `hue_threshold`, `border_feather_pct`, `defringe_strength`, `protected_mask_ref`);
  - `extensions`: `{}` (неизвестные ключи сохраняются pass-through или безопасно игнорируются в рамках совместимой `schema_version`).

### 2.4. Согласование с тайлами 256×256 и лимитом истории 256 МБ

- **Тайлы 256×256 исходного размера:** растровые ресурсы внутри `.psphoto v2` на первом шаге сохраняются как обычные PNG-файлы слоёв/масок (простая и переносимая структура без усложнения дедупликации на диске). При загрузке в `PhotoDocument` v2 `CompositeRenderer` / слойное хранилище (`TileGrid` с `TILE_SIZE = 256` и выравниванием к координатам выровненного исходного кадра) нарезает или индексирует буфер на тайлы `256×256` в оперативной памяти без привязки к структуре архива. При пересчёте после смены кропа/формата координаты тайлов и слоёв привязаны к общей системе координат исходного кадра, поэтому обработка на области пересечения не теряется.
- **Лимит памяти истории (256 МБ по умолчанию):** поскольку стек Undo/Redo в `.psphoto v2` не пишется, `DocumentHistory` создаётся заново при открытии проекта и получает настраиваемый `memory_limit` (`DEFAULT_MEMORY_LIMIT = 256 * 1024 * 1024`, диапазон настроек `128–1024 МБ` в `QSettings`). Поле `capabilities.history_persisted: false` явно фиксирует контракт формата.
- **Расширяемость технических параметров:** `schema_version` проверяется по мажорной версии (`<= CURRENT_SCHEMA_VERSION`), а внутри `develop`, `background`, `markup`, `layer.metadata` используется схема «известное ядро + опциональные ключи с нейтральными значениями по умолчанию + контейнер `extensions`», чтобы добавление новых ползунков/инструментов не ломало ранее сохранённые проекты `v2`.

---

## 3. Схема миграции чтения старых форматов (без автоперезаписи)

Единая точка входа открытия проектов/восстановления (`ProjectLoader.load(...)`):

```text
Входной файл / recovery-артефакт
   │
   ├─► [ZIP + manifest.json]
   │      ├─ schema_version == 2   ──► reader_v2 (прямое чтение .psphoto v2)
   │      ├─ format_version == 1   ──► migrate_psphoto_v1_to_v2_model()
   │      │                              • проверка SHA-256 всех ресурсов
   │      │                              • восстановление MarkupState из manifest + corner metadata
   │      │                              • формирование source_mask из исходной альфы/маски слоя
   │      │                              • сборка PhotoDocument (история пустая, original не тронут)
   │      └─ версия > 2 / чужой    ──► ValueError (понятное сообщение, открытый документ не тронут)
   │
   └─► [JSON (.pstudio v2 / recovery-session.json v2)]
          ├─ version == 2          ──► migrate_pstudio_v2_to_v2_model()
          │                              • canvas_size берётся строго из payload["canvas_size"] (не original_image.size())
          │                              • hex PNG → QImage RGBA8888 / Grayscale8
          │                              • composition_rect fallback → [0, 0, canvas_w, canvas_h]
          │                              • извлечение protected-stamp-corner → background_protected_mask
          │                              • извлечение export_format/metadata → MarkupState
          │                              • для .pstudio: отсутствие source_path на диске НЕ блокирует, если original_png валиден
          │                              • для recovery-session: сохраняется проверка целостности снимка
          └─ не JSON / чужая v     ──► ошибка чтения без повреждения текущей сессии
```

Инварианты миграции:
- **Никакой автоперезаписи на диске:** открытие `.psphoto v1` или `.pstudio` оставляет старый файл на месте нетронутым; обновление до `.psphoto v2` выполняется только при явном сохранении пользователем.
- **Защита исходной фотографии:** поле `source_path` хранится как справочное (имя для экспорта/описания); сохранение проекта (`Ctrl+S`) по умолчанию предлагает имя вида `<stem>.psphoto` (не исходный JPEG/PNG) и отказывается перезаписывать не-`.psphoto` оригинал.

---

## 4. Фоновое сохранение и двухфазное аварийное восстановление

```text
GUI-поток (< 2 мс)                          QThreadPool (фоновый воркер)
──────────────────                          ────────────────────────────
1. Снять иммутабельный CoW-снимок           3. Кодировать PNG (zlib=1 для recovery,
   (указатели на QImage слоёв/масок,           zlib=3 для Save Project) + SHA-256
   копии dict рецептов/MarkupState)         4. Записать во временный архив
   + зафиксировать generation_id               (recovery_next.psphoto.tmp + fsync)
2. Передать снимок в воркер                 5. Атомарно os.replace(..., recovery_current.psphoto)
   (UI/рисование не блокируется)            6. По сигналу в GUI: обновить статус/диагностику;
                                               устаревший generation_id отбрасывается
```

При штатном выходе из приложения или явном сохранении `.psphoto v2` файл `recovery_current.psphoto` очищается. При аварийном завершении предыдущий валидный `recovery_current.psphoto` остаётся неповреждённым до полного завершения записи `recovery_next.psphoto.tmp`.

---

## 5. Перечень затрагиваемых модулей на следующем этапе

| Модуль | Текущая роль | Планируемые изменения при переходе на `.psphoto v2` |
|---|---|---|
| `psphoto.py` | Чтение/запись `.psphoto v1` (`FORMAT_VERSION = 1`) | Реализация `FORMAT_VERSION = 2` (`schema_version: 2`, `markup.json`, `document.json`, компактная запись однотонного фона и одежды, `source_mask`, `zlib` уровень сжатия, `fsync` + атомарный `os.replace`); сохранение миграционного ридера для `v1`; отклонение неизвестных версий |
| `recovery.py` | JSON+hex формат `.pstudio` (`FORMAT_VERSION = 2`) и `recovery-session.json` | Перевод `RecoveryManager` на запись `.psphoto v2` в фоне (`recovery_current.psphoto` через двухфазный `os.replace`); перевод `open_project` / `read_snapshot` в миграционный адаптер чтения старых `.pstudio` / `recovery-session.json`; перевод режима сохранения только на `.psphoto v2` |
| `main.py` | `save_project`, `open_project`, `_load_document_from_payload`, `_open_restored_document`, `_write_recovery_snapshot` | Замена `.pstudio` на `.psphoto` в `PROJECT_FILTER` и `suggested` пути (`save_project`); запрет перезаписи исходного фото; передача CoW-снимка в фоновый поток для `save_project` и автосохранения; отказ от `photo_view.set_photo()` с затиранием разметки — полное восстановление `MarkupState`, `background_mask_edit`, `background_source_pixmap`, `background_protected_mask`; вызов единого миграционного загрузчика |
| `photo_document.py` | `PhotoDocument` и `PhotoLayer` (`original_image`, `canvas_size`, `composition_rect`, `layers`) | Введение `MarkupState` (отдельные `eye_alignment`, `free_rotation`, `format_spec`, `crop_rect`, точки лица, `composition_locked`); поддержка `source_mask` и компактного `bounds`/`content_rect` для слоёв одежды; иммутабельный CoW-снимок для фонового сохранения/автосейва |
| `markup_view.py` | Хранение состояния разметки и `crop_rect` в виджете | Сериализация/восстановление полного `MarkupState` без сброса точек глаз/макушки/подбородка и угла при открытии `.psphoto v2`; разделение `eye_alignment` и `free_rotation` |
| `processing_controller.py` | Управление слоями, инструментами, историей, `load_recovered_document` | Применение настраиваемого лимита памяти истории (`256 МБ` по умолчанию); сохранение/восстановление состояния инструментов (`eraser_mode`, `active_layer`, `active_section`, настройки фона) без переноса стека Undo/Redo в файл |
| `document_history.py` | `DocumentHistory`, `DEFAULT_MEMORY_LIMIT = 96 МБ` | Повышение `DEFAULT_MEMORY_LIMIT` до `256 * 1024 * 1024` (с настройкой 128–1024 МБ), учёт уникальных `cacheKey()`, отказ от сериализации стека в проект |
| `layer_recipe.py` и `develop_engine.py` | Рецепт слоя (7 ключей проявки, геометрия, пластика, ретушь) | Безопасное чтение/слияние расширяемых параметров обработки (неизвестные ключи не ломают открытие, отсутствующие новые ключи получают нейтральный default), перенос `defringe_strength` в параметры слоя |
| `eraser_engine.py` | Потолок восстановления `default_ceiling` | Использование явной `source_mask` слоя (сохранённой в `.psphoto v2`) вместо эвристического потолка, чтобы восстановление после открытия `.psphoto v2` соблюдало исходную альфу слоя |
| `background_editor.py` | Сессия кисти фона, `MaskFeather` | Восстановление редактируемости маски фона (`background_mask_edit`, `background_source_pixmap`, параметры цвета/порога/пера) сразу после открытия `.psphoto v2` |
| `photo_export.py` и `print_layout.py` | Экспорт и раскладка печати по `PhotoDocument` | Гарантия чтения полноразмерного состояния из восстановленного `PhotoDocument` 1:1 и разделения путей экспорта vs `.psphoto v2` |
| `diagnostics.py` | Логирование событий (`recovery.*`, ошибки) | События миграции (`project.migrated_v1`, `project.migrated_pstudio`), фонового автосохранения (`recovery.async_saved`, `recovery.stale_dropped`) и отказа несовместимых версий |
| `tests/test_psphoto.py`, `tests/test_recovery.py`, `tests/test_project_file.py` | Раздельные тесты `.psphoto v1`, `recovery.json` и `.pstudio` | Расширение матрицы тестов: round-trip `.psphoto v2` (кадрированный проект 1:1 и с удалённым исходником), миграция legacy `v1`/`.pstudio` без перезаписи исходного файла, пустой стек Undo/Redo после открытия, восстановление `MarkupState` и редактируемости фона |

---

## 6. Чеклист готовности перед началом реализации `.psphoto v2`

- [x] `warp_engine.py` переведён на локальные координаты патча (устранён clamp при `left > 0` / `top > 0`).
- [x] `layer_interaction.py` корректно маршрутизирует `eraser_brush` во все пользовательские слои, не вызывая перетаскивания слоя.
- [x] `main.py` (`_load_document_from_payload` и `_open_restored_document`) корректно восстанавливает `canvas_size`, `composition_rect`, `working_pixmap`, `current_pixmap`, `background_protected_mask` и `markup_state_before_lock` для кадрированных снимков и `.psphoto`/`.pstudio`.
- [ ] Согласование команды на перевод `DEFAULT_MEMORY_LIMIT` на 256 МБ (Этап 2) и переключение `save_project`/`RecoveryManager` на единственный формат записи `.psphoto v2` (Этап 6).
