"""Восстановление несохранённой сессии (этап 7).

Если приложение закрылось аварийно (или пользователь закрыл его с
несохранённой обработкой), при следующем запуске обработка не должна
пропасть безвозвратно.

Как устроено:

* автoсохранение пишет снимок слоёв (изображение, маска, метаданные,
  видимость, прозрачность, порядок) в отдельный каталог данных приложения;
* снимок создаётся не на каждое действие, а после значащего изменения и не
  чаще заданного интервала — это защищает от записи гигабайтов на каждый
  штрих кисти;
* файл пишется атомарно через временный файл и ``os.replace``: прерванная
  запись не оставляет «полусостояние»;
* снимок удаляется после явного сохранения результата или закрытия без
  несохранённых изменений;
* восстановление никогда не перезаписывает открытый документ молча и не
  применяется автоматически без согласия пользователя.

Модуль не зависит от GUI-логики: интерфейс вызывает ``save_snapshot`` и
``load_snapshot``, а формат проверяется тестами headless.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

FORMAT_VERSION = 2
SNAPSHOT_NAME = "recovery-session.json"


@dataclass
class RecoverySnapshot:
    """Снимок сессии, достаточно полный для продолжения работы."""

    source_path: Optional[str]
    original_png: bytes
    canvas_width: int
    canvas_height: int
    layers: list            # список словарей: id, name, png, mask_png, meta, ...
    active_layer: Optional[str]
    section: Optional[str]
    saved_at: float
    document_id: Optional[str] = None
    composition_rect: Optional[tuple] = None
    metadata: Optional[dict] = None

    @property
    def age_seconds(self) -> float:
        return max(0.0, time.time() - self.saved_at)


def snapshot_path(directory: Path) -> Path:
    return Path(directory) / SNAPSHOT_NAME


@dataclass(frozen=True)
class SnapshotLayerInput:
    """Неизменяемый снимок одного слоя для безопасной фоновой сериализации.

    ``image`` и ``mask`` — самостоятельные экземпляры ``QImage``, созданные
    через copy-on-write (``QImage(src)``): последующие изменения в GUI-потоке
    автоматически вызывают ``detach()`` в Qt и не затрагивают буфер фонового
    потока.
    """

    layer_id: str
    name: str
    visible: bool
    opacity: float
    metadata: Dict[str, Any]
    image: Any
    mask: Any = None


@dataclass(frozen=True)
class SnapshotInput:
    """Согласованный неизменяемый снимок документа, снятый в GUI-потоке."""

    saved_at: float
    source_path: Optional[str]
    canvas_size: Tuple[int, int]
    original_image: Any
    document_id: Optional[str]
    metadata: Dict[str, Any]
    composition_rect: Tuple[float, float, float, float]
    active_layer: Optional[str]
    section: Optional[str]
    layers: Tuple[SnapshotLayerInput, ...]
    deferred_bg_raw_mask: Any = None


def _shallow_qimage_handle(image):
    """Быстрый независимый handle QImage (copy-on-write, O(1) по памяти)."""
    if image is None or image.isNull():
        return None
    from PySide6.QtGui import QImage

    if isinstance(image, QImage):
        return QImage(image)
    return image


def capture_snapshot_input(
    document,
    *,
    source_path: Optional[str] = None,
    active_layer: Optional[str] = None,
    section: Optional[str] = None,
    saved_at: Optional[float] = None,
) -> SnapshotInput:
    """Быстро (без копирования пикселей) снять согласованный снимок документа.

    Вызывается исключительно в GUI-потоке. Полученный ``SnapshotInput`` можно
    безопасно сериализовать и записывать в фоновом потоке, пока пользователь
    продолжает редактировать документ.
    """
    if document is None:
        raise ValueError("Нет документа для автoсохранения")

    raw_original = getattr(document, "_original_image", None)
    original_handle = _shallow_qimage_handle(
        raw_original if raw_original is not None else document.original_image
    )
    if original_handle is None:
        raise ValueError("Нет исходного изображения для снимка")

    captured_layers = []
    for layer in document.layers:
        raw_image = getattr(layer, "_image", None)
        img_handle = _shallow_qimage_handle(
            raw_image if raw_image is not None else layer.image
        )
        raw_mask = getattr(layer, "_mask", None)
        mask_src = raw_mask if raw_mask is not None else layer.mask
        mask_handle = _shallow_qimage_handle(mask_src) if mask_src is not None else None
        raw_meta = getattr(layer, "_metadata", None)
        meta_copy = _json_safe(dict(raw_meta if raw_meta is not None else layer.metadata))
        captured_layers.append(
            SnapshotLayerInput(
                layer_id=str(layer.layer_id),
                name=str(layer.name),
                visible=bool(layer.visible),
                opacity=float(layer.opacity),
                metadata=meta_copy,
                image=img_handle,
                mask=mask_handle,
            )
        )

    raw_doc_meta = document.metadata
    deferred_raw_mask = _shallow_qimage_handle(
        getattr(document, "_deferred_bg_raw_mask", None)
    )
    rect = document.composition_rect
    return SnapshotInput(
        saved_at=float(saved_at if saved_at is not None else time.time()),
        source_path=source_path,
        canvas_size=(int(document.canvas_size.width()),
                     int(document.canvas_size.height())),
        original_image=original_handle,
        document_id=document.document_id,
        metadata=_json_safe(dict(raw_doc_meta or {})),
        composition_rect=(
            float(rect.x()),
            float(rect.y()),
            float(rect.width()),
            float(rect.height()),
        ),
        active_layer=active_layer,
        section=section,
        layers=tuple(captured_layers),
        deferred_bg_raw_mask=deferred_raw_mask,
    )


def _encode_image(image, *, fast: bool = False) -> bytes:
    """QImage -> PNG-байты (альфа сохраняется, без потерь)."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if fast:
        from PySide6.QtGui import QImageWriter

        writer = QImageWriter(buffer, b"PNG")
        # В Qt6 PNG-плагин принимает 0..100 и переводит в уровень zlib 0..9:
        # 15 соответствует быстрому zlib-сжатию (~2.5x быстрее default при близком размере).
        writer.setCompression(15)
        ok = writer.write(image)
    else:
        ok = image.save(buffer, "PNG")
    buffer.close()
    if not ok:
        raise ValueError("Не удалось закодировать изображение снимка")
    return bytes(data.data())


def _image_dedup_key(image):
    cache_key = getattr(image, "cacheKey", None)
    if not callable(cache_key):
        return None
    fmt = image.format()
    fmt_val = getattr(fmt, "value", fmt)
    return (int(cache_key()), int(image.width()), int(image.height()), fmt_val)


class _SnapshotCancelled(Exception):
    """Внутреннее прерывание устаревшего фонового снимка."""


def serialize_snapshot_input(
    snapshot: SnapshotInput,
    *,
    fast: bool = False,
    should_continue: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """Сериализовать неизменяемый ``SnapshotInput`` в JSON-словарь формата v2."""
    # Все QImage внутри snapshot живы на протяжении вызова, поэтому cacheKey
    # уникален и не может быть переиспользован сборщиком мусора.
    encoded_cache: Dict[Any, str] = {}

    def encode_hex(image) -> str:
        if should_continue is not None and not should_continue():
            raise _SnapshotCancelled()
        key = _image_dedup_key(image)
        if key is not None and key in encoded_cache:
            return encoded_cache[key]
        result = _encode_image(image, fast=fast).hex()
        if key is not None:
            encoded_cache[key] = result
        return result

    original_hex = encode_hex(snapshot.original_image)
    layers = []
    for layer in snapshot.layers:
        entry = {
            "layer_id": layer.layer_id,
            "name": layer.name,
            "visible": layer.visible,
            "opacity": layer.opacity,
            "metadata": layer.metadata,
            "image_png": encode_hex(layer.image),
            "mask_png": encode_hex(layer.mask) if layer.mask is not None else None,
        }
        layers.append(entry)
    metadata = dict(snapshot.metadata)
    if snapshot.deferred_bg_raw_mask is not None:
        bg_meta = dict(metadata.get("background_editor") or {})
        bg_meta["raw_mask_png"] = encode_hex(snapshot.deferred_bg_raw_mask)
        metadata["background_editor"] = bg_meta
    if should_continue is not None and not should_continue():
        raise _SnapshotCancelled()
    return {
        "version": FORMAT_VERSION,
        "saved_at": snapshot.saved_at,
        "source_path": snapshot.source_path,
        "canvas_size": [snapshot.canvas_size[0], snapshot.canvas_size[1]],
        "original_png": original_hex,
        "document_id": snapshot.document_id,
        "metadata": metadata,
        "composition_rect": list(snapshot.composition_rect),
        "active_layer": snapshot.active_layer,
        "section": snapshot.section,
        "layers": layers,
    }


def _decode_image(payload: bytes):
    from PySide6.QtGui import QImage

    image = QImage.fromData(payload, "PNG")
    if image.isNull():
        raise ValueError("Повреждённые данные изображения в снимке")
    return image.convertToFormat(QImage.Format.Format_RGBA8888)


def _json_safe(value):
    """Метаданные слоя могут содержать numpy/Qt — сохраняем только JSON."""
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


def serialize_snapshot(document, *, source_path: Optional[str] = None,
                       active_layer: Optional[str] = None,
                       section: Optional[str] = None,
                       saved_at: Optional[float] = None,
                       fast: bool = False) -> Dict[str, Any]:
    """Собрать снимок документа в JSON-совместимый словарь (без QImage)."""
    snap = capture_snapshot_input(
        document,
        source_path=source_path,
        active_layer=active_layer,
        section=section,
        saved_at=saved_at,
    )
    return serialize_snapshot_input(snap, fast=fast)


def write_snapshot(
    directory: Path,
    payload: Dict[str, Any],
    *,
    temp_suffix: str = ".tmp",
    commit_lock: Optional[threading.Lock] = None,
    should_commit: Optional[Callable[[], bool]] = None,
) -> Optional[Path]:
    """Атомарно записать снимок: временный файл (потоковый JSON), затем os.replace."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = snapshot_path(directory)
    temporary = target.with_suffix(temp_suffix)
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        if commit_lock is not None:
            with commit_lock:
                if should_commit is not None and not should_commit():
                    _unlink_quiet(temporary)
                    return None
                os.replace(temporary, target)
        else:
            if should_commit is not None and not should_commit():
                _unlink_quiet(temporary)
                return None
            os.replace(temporary, target)
    except BaseException:
        _unlink_quiet(temporary)
        raise
    return target


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def read_snapshot(directory: Path) -> Optional[Dict[str, Any]]:
    """Прочитать сырой снимок; None, если его нет или он неполный."""
    path = snapshot_path(directory)
    if not path.is_file():
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("version") != FORMAT_VERSION:
        return None
    if not payload.get("layers"):
        return None
    return payload


def describe_snapshot(payload: Dict[str, Any]) -> str:
    """Короткое человекочитаемое описание для диалога восстановления."""
    name = Path(str(payload.get("source_path") or "фото")).name
    count = len(payload.get("layers") or [])
    return f"{name} — {count} сл. обработки"


def dump_project(document, *, source_path: Optional[str] = None,
                 active_layer: Optional[str] = None,
                 section: Optional[str] = None,
                 saved_at: Optional[float] = None) -> Dict[str, Any]:
    """Проект — это тот же формат, что и снимок сессии.

    Один формат исключает расхождение кода сохранения и восстановления:
    проект можно открыть и как обычный файл, и как сессию восстановления.
    """
    return serialize_snapshot(document, source_path=source_path,
                              active_layer=active_layer, section=section,
                              saved_at=saved_at)


def save_project(path, document, *, source_path: Optional[str] = None,
                 active_layer: Optional[str] = None,
                 section: Optional[str] = None) -> Path:
    """Сохранить проект в ``path`` (.pstudio — JSON с PNG внутри)."""
    path = Path(path)
    payload = dump_project(document, source_path=source_path,
                           active_layer=active_layer, section=section)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    return path


def open_project(path) -> Optional[Dict[str, Any]]:
    """Прочитать проект; None, если файл не является проектом PhotoStudio."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("version") != FORMAT_VERSION:
        return None
    if not payload.get("layers"):
        return None
    payload["source_path"] = payload.get("source_path")
    return payload


def decode_snapshot(payload: Dict[str, Any]) -> RecoverySnapshot:
    """Проверить снимок и декодировать изображения."""
    width, height = payload["canvas_size"]
    layers = []
    for entry in payload["layers"]:
        mask = entry.get("mask_png")
        layers.append({
            "layer_id": entry["layer_id"],
            "name": entry.get("name") or entry["layer_id"],
            "visible": bool(entry.get("visible", True)),
            "opacity": float(entry.get("opacity", 1.0)),
            "metadata": dict(entry.get("metadata") or {}),
            "image": _decode_image(bytes.fromhex(entry["image_png"])),
            "mask": _decode_image(bytes.fromhex(mask)) if mask else None,
        })
    return RecoverySnapshot(
        source_path=payload.get("source_path"),
        original_png=bytes.fromhex(payload["original_png"]),
        canvas_width=int(width),
        canvas_height=int(height),
        layers=layers,
        active_layer=payload.get("active_layer"),
        section=payload.get("section"),
        saved_at=float(payload.get("saved_at") or 0.0),
        document_id=payload.get("document_id"),
        composition_rect=tuple(payload["composition_rect"])
        if payload.get("composition_rect") else None,
        metadata=dict(payload.get("metadata") or {}),
    )


def remove_snapshot(directory: Path) -> bool:
    """Удалить снимок (после сохранения или успешного восстановления)."""
    path = snapshot_path(directory)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True


class AutosaveThrottle:
    """Не чаще одного снимка за интервал, но не теряет «важные» изменения."""

    def __init__(self, interval_seconds: float = 20.0):
        self.interval_seconds = float(interval_seconds)
        self._last: Optional[float] = None

    def should_save(self, now: Optional[float] = None,
                    force: bool = False) -> bool:
        now = time.monotonic() if now is None else now
        if force or self._last is None:
            self._last = now
            return True
        if now - self._last >= self.interval_seconds:
            self._last = now
            return True
        return False

    def reset(self) -> None:
        self._last = None


class BackgroundSnapshotWriter:
    """Последовательная фоновая запись recovery-снимков с объединением запросов.

    * В любой момент работает не более одного фонового потока записи.
    * Повторные запросы, пришедшие во время активной записи, не образуют очередь:
      хранится только самый свежий ``SnapshotInput``.
    * Устаревший снимок прерывается между кодированием слоёв и не может
      перезаписать более свежий файл или очищенное состояние (``clear``).
    * ``flush()`` / ``shutdown()`` позволяют корректно завершить запись при
      закрытии окна.
    """

    def __init__(self, *, fast_png: bool = True):
        self._fast_png = bool(fast_png)
        self._cond = threading.Condition()
        self._commit_lock = threading.Lock()
        self._generation = 0
        self._pending = None
        self._writing = False
        self._stopped = False
        self._thread: Optional[threading.Thread] = None

    def _ensure_thread_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopped = False
        self._thread = threading.Thread(
            target=self._run,
            name="PhotoStudio-RecoveryWriter",
            daemon=True,
        )
        self._thread.start()

    def _is_current(self, generation: int) -> bool:
        with self._cond:
            return generation == self._generation

    def submit(
        self,
        directory: Path,
        snapshot: SnapshotInput,
        *,
        on_done: Optional[Callable[[int], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> int:
        """Поставить снимок на запись, заменив ещё не начатый предыдущий."""
        with self._cond:
            self._generation += 1
            gen = self._generation
            self._pending = (gen, Path(directory), snapshot, on_done, on_error)
            self._ensure_thread_locked()
            self._cond.notify()
            return gen

    def write_sync(
        self,
        directory: Path,
        snapshot: SnapshotInput,
        *,
        on_done: Optional[Callable[[int], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        timeout: Optional[float] = 60.0,
    ) -> bool:
        """Поставить актуальный снимок и дождаться завершения его записи."""
        self.submit(directory, snapshot, on_done=on_done, on_error=on_error)
        return self.flush(timeout=timeout)

    def clear(self, directory: Path) -> bool:
        """Отменить ожидающие/текущие записи и сразу удалить файл снимка."""
        with self._commit_lock:
            with self._cond:
                self._generation += 1
                self._pending = None
            return remove_snapshot(directory)

    def is_busy(self) -> bool:
        with self._cond:
            return self._writing or self._pending is not None

    def flush(self, timeout: Optional[float] = 60.0) -> bool:
        """Дождаться завершения текущей и отложенной записи."""
        deadline = None if timeout is None else time.monotonic() + float(timeout)
        with self._cond:
            while self._writing or self._pending is not None:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
            return True

    def shutdown(self, timeout: Optional[float] = 60.0) -> bool:
        """Дождаться записи и остановить фоновый поток."""
        flushed = self.flush(timeout=timeout)
        with self._cond:
            self._stopped = True
            thread = self._thread
            self._cond.notify_all()
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        with self._cond:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None
        return flushed

    def _run(self) -> None:
        while True:
            with self._cond:
                while self._pending is None and not self._stopped:
                    self._cond.wait()
                if self._pending is None and self._stopped:
                    return
                task = self._pending
                self._pending = None
                self._writing = True
            gen, directory, snapshot, on_done, on_error = task
            try:
                is_current = lambda g=gen: self._is_current(g)
                payload = serialize_snapshot_input(
                    snapshot,
                    fast=self._fast_png,
                    should_continue=is_current,
                )
                written = write_snapshot(
                    directory,
                    payload,
                    temp_suffix=".tmp",
                    commit_lock=self._commit_lock,
                    should_commit=is_current,
                )
                if written is not None and on_done is not None:
                    try:
                        on_done(len(payload["layers"]))
                    except Exception:
                        pass
            except _SnapshotCancelled:
                pass
            except (OSError, ValueError, RuntimeError) as error:
                if on_error is not None:
                    try:
                        on_error(error)
                    except Exception:
                        pass
            finally:
                with self._cond:
                    self._writing = False
                    self._cond.notify_all()


__all__ = [
    "AutosaveThrottle", "BackgroundSnapshotWriter", "FORMAT_VERSION",
    "RecoverySnapshot", "SnapshotInput", "SnapshotLayerInput",
    "capture_snapshot_input", "decode_snapshot", "describe_snapshot",
    "dump_project", "open_project", "read_snapshot", "remove_snapshot",
    "save_project", "serialize_snapshot", "serialize_snapshot_input",
    "snapshot_path", "write_snapshot",
]
