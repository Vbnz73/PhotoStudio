"""Единая история документа: отмена/повтор и переход к любому состоянию.

Одна история на документ (как в Photoshop), а не отдельные стеки разделов.
Требования, определяющие устройство модуля:

* **Один жест — один пункт.** Ползунок проявки, перетаскивание слоя или
  мазок кистью создают одну запись, а не сотни: запись открывается при
  первом изменении и закрывается явным ``commit``/``begin`` жеста.
* **Без полных копий многомегапиксельного изображения.** Записи хранят
  дельты: для пикселей — прямоугольные области «было/стало», для рецептов
  (проявка/пластика/ретушь/геометрия) — прежние и новые значения одного
  ключа.
* **Переход к любому пункту.** Все переходы выражены как обратимые шаги,
  поэтому «прыжок» на 5 шагов назад и вперёд применяет ровно те же дельты.
* **Контрольные состояния.** Полное состояние документа (``snapshot``)
  снимается только на операциях со структурой слоёв (добавление, удаление,
  порядок), где дельта несопоставимо сложнее самого состояния. Полные
  копии базовых изображений при этом не создаются: ``PhotoDocument.copy()``
  копирует слои через copy-on-write ``QImage``.
* **Лимит памяти и уплотнение.** Старые записи уплотняются: их дельты
  сливаются в контрольное состояние, доступная история не теряется.
* **Новая ветка после отмены отбрасывает повтор.**

Модуль не зависит от Qt: отменяемые команды получают лишь «хост» с
документом и колбэками, поэтому проверяется headless.
"""

from copy import deepcopy
import weakref
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

# Метки по умолчанию для человекочитаемых названий пунктов истории.
LABELS = {
    "develop": "Проявка",
    "background": "Фон",
    "retouch": "Ретушь",
    "warp": "Пластика",
    "clothing": "Одежда",
    "eraser": "Резинка",
    "geometry": "Перемещение",
    "mask": "Маска",
    "layers": "Слои",
}

# Предельное число записей (защита от сверхдлинных сессий).
DEFAULT_ENTRY_LIMIT = 200
# Предельный объём хранимых дельт в байтах.
DEFAULT_MEMORY_LIMIT = 96 * 1024 * 1024


@dataclass
class HistoryEntry:
    """Один пункт истории: набор обратимых шагов и подпись."""

    label: str
    steps: List[Any] = field(default_factory=list)
    coalesce_key: Optional[str] = None

    def bytes_used(self) -> int:
        total = 0
        for step in self.steps:
            data = getattr(step, "bytes_used", None)
            total += data() if callable(data) else 0
        return total


# ---------------------------------------------------------------- шаги

class RecipePatchStep:
    """Изменение одного ключа рецепта (проявка/пластика/ретушь/геометрия).

    Хранит только прежнее и новое значение ключа. Для ``geometry`` —
    единственный словарь из четырёх чисел, для ``develop`` — одно число.
    """

    def __init__(self, layer_id: str, name: str, before, after):
        self.layer_id = layer_id
        self.name = name
        self.before = before
        self.after = after

    def _write(self, host, recipe: Dict, value) -> None:
        recipe[self.name] = dict(value) if isinstance(value, dict) else value
        host.write_recipe(self.layer_id, recipe)

    def undo(self, host) -> None:
        self._write(host, host.read_recipe(self.layer_id), self.before)

    def redo(self, host) -> None:
        self._write(host, host.read_recipe(self.layer_id), self.after)

    def bytes_used(self) -> int:
        return 128


class MaskRegionStep:
    """Замена прямоугольной области маски слоя (мазок кисти)."""

    def __init__(self, layer_id: str, rect, before: np.ndarray, after: np.ndarray):
        self.layer_id = layer_id
        self.rect = tuple(int(v) for v in rect)
        self.before = np.ascontiguousarray(before, dtype=np.uint8)
        self.after = np.ascontiguousarray(after, dtype=np.uint8)

    def undo(self, host) -> None:
        host.write_mask_region(self.layer_id, self.rect, self.before)

    def redo(self, host) -> None:
        host.write_mask_region(self.layer_id, self.rect, self.after)

    def bytes_used(self) -> int:
        return int(self.before.nbytes + self.after.nbytes)


class ImageRegionStep:
    """Замена прямоугольной области пикселей слоя (недеструктивная правка)."""

    def __init__(self, layer_id: str, rect, before, after):
        self.layer_id = layer_id
        self.rect = tuple(int(v) for v in rect)
        self.before = before
        self.after = after

    def undo(self, host) -> None:
        host.write_image_region(self.layer_id, self.rect, self.before)

    def redo(self, host) -> None:
        host.write_image_region(self.layer_id, self.rect, self.after)

    def bytes_used(self) -> int:
        size = 0
        for data in (self.before, self.after):
            nbytes = getattr(data, "nbytes", None)
            size += int(nbytes) if nbytes else int(
                getattr(data, "sizeInBytes", lambda: 0)()
            )
        return size


class RecipeReplaceStep:
    """Замена рецепта слоя целиком (принятие сессии проявки/пластики/ретуши).

    Исходная модель слоя недеструктивна: эффект хранится именно рецептом,
    поэтому его прежнее и новое значение и есть точная дельта операции.
    """

    def __init__(self, layer_id: str, before: Optional[Dict], after: Dict):
        self.layer_id = layer_id
        self.before = deepcopy(before) if before is not None else None
        self.after = deepcopy(after)

    def _write(self, host, recipe) -> None:
        host.write_recipe(self.layer_id, deepcopy(recipe), replace=True)

    def undo(self, host) -> None:
        self._write(host, self.before)

    def redo(self, host) -> None:
        self._write(host, self.after)

    def bytes_used(self) -> int:
        # Рецепт — это числа и списки штрихов, не пиксели.
        def weight(value):
            if isinstance(value, dict):
                return sum(weight(v) for v in value.values()) + 32
            if isinstance(value, (list, tuple)):
                return sum(weight(v) for v in value) + 16
            return 16
        return weight(self.before) + weight(self.after)


class WarpDeltaStep:
    """Дельта поля пластики одного мазка: дозапись/усечение списков штрихов и защит.

    Хранит только длины списков «до» и добавленные элементы. Отмена усекает
    списки до прежних длин, повтор — дозаписывает сохранённые элементы после
    выравнивания по тем же длинам. Полное состояние рецепта (как в
    ``RecipeReplaceStep``) не хранится, поэтому память не растёт с размером
    накопленного поля. Для нетипичных дельт (чистая пластика не выполняется)
    вызывающий код продолжает использовать ``RecipeReplaceStep``.
    """

    def __init__(self, layer_id: str, n_strokes: int, n_protection: int,
                 strokes, protection, *, before_recipe_exists: bool = True,
                 before_had_warp: bool = True):
        self.layer_id = layer_id
        self.n_strokes = int(n_strokes)
        self.n_protection = int(n_protection)
        self.strokes = deepcopy(list(strokes))
        self.protection = deepcopy(list(protection))
        self.before_recipe_exists = bool(before_recipe_exists)
        self.before_had_warp = bool(before_had_warp)

    @staticmethod
    def _warp_of(recipe: Dict) -> Dict:
        return recipe.setdefault("warp", {"strokes": [], "protection": []})

    def redo(self, host) -> None:
        recipe = host.read_recipe(self.layer_id)
        warp = self._warp_of(recipe)
        warp["strokes"] = (
            list(warp.get("strokes") or [])[: self.n_strokes] + deepcopy(self.strokes)
        )
        warp["protection"] = (
            list(warp.get("protection") or [])[: self.n_protection]
            + deepcopy(self.protection)
        )
        host.write_recipe(self.layer_id, recipe)

    def undo(self, host) -> None:
        recipe = host.read_recipe(self.layer_id)
        if not self.before_recipe_exists:
            # Мазок создал первый рецепт слоя — возвращаем исходное отсутствие.
            host.write_recipe(self.layer_id, None)
            return
        warp = self._warp_of(recipe)
        warp["strokes"] = list(warp.get("strokes") or [])[: self.n_strokes]
        warp["protection"] = list(warp.get("protection") or [])[: self.n_protection]
        if not self.before_had_warp:
            recipe.pop("warp", None)
        host.write_recipe(self.layer_id, recipe)

    def bytes_used(self) -> int:
        # Account for Python recipe payload as well as the variable-size path.
        point_count = sum(len(s.get("points", ())) for s in self.strokes)
        return (128 + 256 * len(self.strokes) + 48 * point_count
                + 128 * len(self.protection))


class DocumentSnapshotStep:
    """Контрольное состояние стека слоёв для структурных операций.

    ``before``/``after`` — списки ``PhotoLayer._snapshot_copy()``. Базовые изображения
    в Qt копируются copy-on-write, поэтому снимок стека не удваивает память
    многомегапиксельного документа до первой записи.
    """

    def __init__(self, before, after):
        self.before = before
        self.after = after
        # Приблизительный расчёт объёма памяти: сумма размеров пиксельных
        # буферов всех слоёв (изображение + маска). QImage.sizeInBytes()
        # возвращает размер буфера пикселей, не считая метаданных Qt.
        self._byte_estimate = self._estimate_bytes(before, after)

    @staticmethod
    def _estimate_bytes(*layer_groups) -> int:
        """Считать уникальные CoW-буферы, а не каждую ссылку на них."""
        total = 0
        seen = set()
        for layers in layer_groups:
            for layer in layers:
                for kind, image in (("image", getattr(layer, "_image", None)),
                                    ("mask", getattr(layer, "_mask", None))):
                    if image is None:
                        continue
                    key = (kind, int(image.cacheKey()))
                    if key not in seen:
                        seen.add(key)
                        total += int(image.sizeInBytes())
        return total

    def undo(self, host) -> None:
        host.restore_layers(self.before)

    def redo(self, host) -> None:
        host.restore_layers(self.after)

    def bytes_used(self) -> int:
        return self._byte_estimate


class CallableStep:
    """Произвольная пара обратимых вызовов (для внешних составных операций)."""

    def __init__(self, undo, redo, cost: int = 256):
        self._undo = undo
        self._redo = redo
        self._cost = int(cost)

    def undo(self, host) -> None:
        self._undo()

    def redo(self, host) -> None:
        self._redo()

    def bytes_used(self) -> int:
        return self._cost


# ---------------------------------------------------------------- история

class DocumentHistory:
    """Единая линеаризуемая история состояний документа.

    ``entries`` — список применённых операций; ``_index`` — сколько из них
    сейчас применено. Всё, что правее индекса, — доступный повтор.
    """

    def __init__(self, host, *, memory_limit: int = DEFAULT_MEMORY_LIMIT,
                 entry_limit: int = DEFAULT_ENTRY_LIMIT):
        self._host = host
        self._entries: List[HistoryEntry] = []
        self._index = 0
        self._open: Optional[HistoryEntry] = None
        self._memory_limit = int(memory_limit)
        self._entry_limit = int(entry_limit)
        self._suspended = 0
        self._listeners = []

    # ---- подписка -------------------------------------------------------
    def add_listener(self, callback) -> None:
        """Подписаться на изменения истории.

        Принимается и обычная функция, и ``weakref.WeakMethod`` — слабые
        ссылки предпочтительны для виджетов: удалённый виджет не должен
        оставаться в списке подписчиков.
        """
        if callback not in self._listeners:
            self._listeners.append(callback)

    def remove_listener(self, callback) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)
        # Снять и по «живой» функции, если подписка хранилась слабо.
        for stored in list(self._listeners):
            target = stored() if isinstance(stored, weakref.WeakMethod) else stored
            if target is not None and target == callback:
                self._listeners.remove(stored)

    def _notify(self) -> None:
        alive = []
        for stored in list(self._listeners):
            if isinstance(stored, weakref.WeakMethod):
                callback = stored()
                if callback is None:
                    continue
                alive.append(stored)
            else:
                callback = stored
                alive.append(stored)
            try:
                callback(self)
            except RuntimeError:
                # Виджет уже удалён в C++: подписку пора снять.
                try:
                    alive.remove(stored)
                except ValueError:
                    pass
        self._listeners = alive

    # ---- состояние ------------------------------------------------------
    def entries(self) -> List[HistoryEntry]:
        return list(self._entries)

    def index(self) -> int:
        return self._index

    def can_undo(self) -> bool:
        return self._index > 0

    def can_redo(self) -> bool:
        return self._index < len(self._entries)

    def labels(self) -> List[str]:
        """Названия пунктов в порядке применения."""
        return [entry.label for entry in self._entries]

    def undo_label(self) -> str:
        return self._entries[self._index - 1].label if self.can_undo() else ""

    def redo_label(self) -> str:
        return self._entries[self._index].label if self.can_redo() else ""

    def bytes_used(self) -> int:
        return sum(entry.bytes_used() for entry in self._entries)

    def clear(self) -> None:
        self._entries.clear()
        self._open = None
        self._index = 0
        self._notify()

    def export_state(self) -> tuple[list[HistoryEntry], int]:
        """Снять снимок записей и позиции истории без изменения слушателей."""
        self.commit()
        return list(self._entries), int(self._index)

    def restore_state(
        self,
        entries: list[HistoryEntry],
        index: int,
        *,
        notify: bool = True,
    ) -> None:
        """Восстановить записи и позицию истории с сохранением слушателей."""
        self._open = None
        self._entries = list(entries)
        self._index = max(0, min(int(index), len(self._entries)))
        if notify:
            self._notify()

    # ---- запись ---------------------------------------------------------
    def begin(self, label: str, coalesce_key: Optional[str] = None) -> HistoryEntry:
        """Открыть запись жеста; последующие ``record`` попадут в неё."""
        self.commit()
        entry = HistoryEntry(label=label, coalesce_key=coalesce_key)
        self._open = entry
        return entry

    def record(self, step, *, label: Optional[str] = None) -> None:
        """Добавить шаг к открытой записи (или к новой записи из одного шага).

        Соседние изменения одного и того же значения (перетаскивание
        ползунка, движение слоя) сливаются в один шаг: важен только первый
        ``before`` и последний ``after``. Так жест не порождает сотни шагов.
        """
        if self._suspended:
            return
        if self._open is None:
            self.begin(label or getattr(step, "label", "Изменение"))
        if (isinstance(step, RecipePatchStep) and self._open.steps
                and isinstance(self._open.steps[-1], RecipePatchStep)):
            previous = self._open.steps[-1]
            if (previous.layer_id, previous.name) == (step.layer_id, step.name):
                previous.after = step.after
                if label:
                    self._open.label = label
                return
        self._open.steps.append(step)
        if label:
            self._open.label = label

    def commit(self) -> Optional[HistoryEntry]:
        """Закрыть открытую запись и превратить её в пункт истории."""
        entry = self._open
        self._open = None
        if entry is None or not entry.steps:
            return None
        # Новая ветка после отмены: доступный повтор отбрасывается.
        del self._entries[self._index:]
        self._entries.append(entry)
        self._index = len(self._entries)
        self._enforce_limits()
        self._notify()
        return entry

    def apply(self, label: str, steps, *, coalesce_key: Optional[str] = None):
        """Применить шаги и записать их одной записью истории.

        Атомарно: если применение шага N падает, шаги 0..N-1 откатываются,
        документ возвращается к исходному состоянию, история не портится
        (открытая запись отбрасывается). Пустой список — нет пункта истории.
        """
        steps = list(steps or [])
        if not steps:
            return None
        # Внутрь открытого жеста изменения вливаются в его единственный пункт;
        # отдельная запись открывается только вне жеста.
        inside_gesture = self._open is not None
        if not inside_gesture:
            self.begin(label, coalesce_key=coalesce_key)
        applied = []
        try:
            for step in steps:
                step.redo(self._host)
                applied.append(step)
        except Exception:
            # Неудавшийся шаг тоже пытаемся откатить: он мог записать
            # данные до того, как выбросил исключение.
            for step in reversed(applied + ([steps[len(applied)]] if len(applied) < len(steps) else [])):
                try:
                    step.undo(self._host)
                except Exception:
                    pass
            if not inside_gesture:
                self._open = None
            self._notify()
            raise
        for step in applied:
            self.record(step)
        if inside_gesture:
            if label and self._open is not None:
                self._open.label = label if not self._open.label else self._open.label
            return None
        return self.commit()

    def run(self, label: str, producer, *, coalesce_key: Optional[str] = None):
        """Применить изменение, построенное ``producer(host) -> steps``.

        ``producer`` обязан быть атомарным по построению: сначала вычислить
        новые значения, затем ничего не менять напрямую — изменения
        применяет сама история через ``apply``.
        """
        return self.apply(label, producer(self._host), coalesce_key=coalesce_key)

    # ---- отмена/повтор ---------------------------------------------------
    def undo(self) -> bool:
        self.commit()
        if not self.can_undo():
            return False
        entry = self._entries[self._index - 1]
        self._suspended += 1
        try:
            for step in reversed(entry.steps):
                step.undo(self._host)
        finally:
            self._suspended -= 1
        self._index -= 1
        self._notify()
        return True

    def redo(self) -> bool:
        self.commit()
        if not self.can_redo():
            return False
        entry = self._entries[self._index]
        self._suspended += 1
        try:
            for step in entry.steps:
                step.redo(self._host)
        finally:
            self._suspended -= 1
        self._index += 1
        self._notify()
        return True

    def jump_to(self, index: int) -> bool:
        """Перейти к состоянию после ``index`` применённых операций."""
        self.commit()
        index = max(0, min(int(index), len(self._entries)))
        if index == self._index:
            return False
        self._suspended += 1
        try:
            while self._index > index:
                entry = self._entries[self._index - 1]
                for step in reversed(entry.steps):
                    step.undo(self._host)
                self._index -= 1
            while self._index < index:
                entry = self._entries[self._index]
                for step in entry.steps:
                    step.redo(self._host)
                self._index += 1
        finally:
            self._suspended -= 1
        self._notify()
        return True

    # ---- память ----------------------------------------------------------
    def _enforce_limits(self) -> None:
        while len(self._entries) > self._entry_limit and self._index > 1:
            removed = self._entries.pop(0)
            self._index -= 1
            self._compact_head(removed)
        total = self.bytes_used()
        while total > self._memory_limit and len(self._entries) > 1:
            total -= self._entries[0].bytes_used()
            removed = self._entries.pop(0)
            self._index = max(0, self._index - 1)
            self._compact_head(removed)

    def _compact_head(self, entry: HistoryEntry) -> None:
        """Уплотнить выброшенную запись в хост (например, в базовую линию).

        Хост может реализовать ``absorb_history_entry``; по умолчанию
        уплотнение — no-op, и доступные состояния просто ограничиваются.
        """
        absorb = getattr(self._host, "absorb_history_entry", None)
        if callable(absorb):
            try:
                absorb(entry)
            except Exception:
                pass


__all__ = [
    "DocumentHistory", "HistoryEntry", "RecipePatchStep", "RecipeReplaceStep",
    "WarpDeltaStep",
    "MaskRegionStep",
    "ImageRegionStep", "DocumentSnapshotStep", "CallableStep",
    "DEFAULT_MEMORY_LIMIT", "DEFAULT_ENTRY_LIMIT", "LABELS",
]
