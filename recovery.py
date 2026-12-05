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
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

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


def _encode_image(image) -> bytes:
    """QImage -> PNG-байты (альфа сохраняется)."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("Не удалось закодировать изображение снимка")
    buffer.close()
    return bytes(data.data())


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
                       saved_at: Optional[float] = None) -> Dict[str, Any]:
    """Собрать снимок документа в JSON-совместимый словарь (без QImage)."""
    if document is None:
        raise ValueError("Нет документа для автoсохранения")
    layers = []
    for layer in document.layers:
        entry = {
            "layer_id": layer.layer_id,
            "name": layer.name,
            "visible": bool(layer.visible),
            "opacity": float(layer.opacity),
            "metadata": _json_safe(dict(layer.metadata)),
            "image_png": _encode_image(layer.image).hex(),
            "mask_png": None,
        }
        mask = layer.mask
        if mask is not None and not mask.isNull():
            entry["mask_png"] = _encode_image(mask).hex()
        layers.append(entry)
    return {
        "version": FORMAT_VERSION,
        "saved_at": float(saved_at if saved_at is not None else time.time()),
        "source_path": source_path,
        "canvas_size": [int(document.canvas_size.width()),
                        int(document.canvas_size.height())],
        "original_png": _encode_image(document.original_image).hex(),
        "document_id": document.document_id,
        "metadata": _json_safe(dict(document.metadata)),
        "composition_rect": [
            float(document.composition_rect.x()),
            float(document.composition_rect.y()),
            float(document.composition_rect.width()),
            float(document.composition_rect.height()),
        ],
        "active_layer": active_layer,
        "section": section,
        "layers": layers,
    }


def write_snapshot(directory: Path, payload: Dict[str, Any]) -> Path:
    """Атомарно записать снимок: временный файл, затем os.replace."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = snapshot_path(directory)
    temporary = target.with_suffix(".tmp")
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, target)
    return target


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


__all__ = [
    "AutosaveThrottle", "FORMAT_VERSION", "RecoverySnapshot",
    "decode_snapshot", "describe_snapshot", "dump_project", "open_project",
    "read_snapshot", "remove_snapshot", "save_project",
    "serialize_snapshot", "snapshot_path", "write_snapshot",
]
