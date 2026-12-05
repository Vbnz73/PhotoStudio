"""Самодостаточный проект `.psphoto` (этап 10, аудит §16.3).

Отличие от `.pstudio` (JSON с PNG внутри в hex): `.psphoto` — ZIP-контейнер,
в котором ресурсы лежат отдельными бинарными файлами. Это даёт:

* **самодостаточность**: исходная фотография, базы слоёв и маски упакованы
  внутрь, поэтому проект открывается после переноса на другой компьютер,
  даже если исходный файл фото или каталог одежды недоступны;
* **целостность**: `manifest.json` содержит контрольные суммы (SHA-256)
  каждого ресурса; повреждённый архив не открывается молча, а сообщает,
  какой ресурс испорчен;
* **совместимость версий**: неизвестная `format_version` отвергается;
* **эффективность**: ресурсы не дублируются (одна база слоя — одна запись
  в архиве), изображения хранятся как PNG (сжатие без потерь).

Структура архива::

    manifest.json            # версия, размеры холста, composition_rect,
                             # формат экспорта, список ресурсов с sha256
    document.json            # слои: id, name, role, visible, opacity,
                             # metadata (рецепты обработки), ресурсы/маски
    resources/original.png   # исходная фотография
    resources/layers/<id>-image.png
    resources/layers/<id>-mask.png

Модуль не зависит от GUI: интерфейс передаёт документ и путь.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize
from PySide6.QtGui import QImage

FORMAT_VERSION = 1
FORMAT_NAME = "PhotoStudio project"
EXTENSION = ".psphoto"
MANIFEST = "manifest.json"
DOCUMENT = "document.json"


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


def _encode_png(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("Не удалось закодировать изображение проекта")
    buffer.close()
    return bytes(data.data())


def _decode_png(payload: bytes) -> QImage:
    image = QImage.fromData(payload, "PNG")
    if image.isNull():
        raise ValueError("Повреждённое изображение в проекте")
    return image.convertToFormat(QImage.Format.Format_RGBA8888)


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _layer_role(layer) -> str:
    metadata = layer.metadata or {}
    return str(metadata.get("role") or "layer")


def save_psphoto(path, document, *, source_path: Optional[str] = None,
                 active_layer: Optional[str] = None,
                 section: Optional[str] = None) -> str:
    """Упаковать документ в самодостаточный `.psphoto`; вернуть путь."""
    if document is None:
        raise ValueError("Нет документа для сохранения")

    resources: Dict[str, bytes] = {}
    entries: List[Dict[str, Any]] = []
    original_png = _encode_png(document.original_image)
    resources["resources/original.png"] = original_png
    for index, layer in enumerate(document.layers):
        slug = "".join(
            char if char.isalnum() or char in "-_" else "_"
            for char in str(layer.layer_id)
        ) or f"layer{index}"
        image_name = f"resources/layers/{slug}-image.png"
        image_payload = _encode_png(layer.image)
        resources[image_name] = image_payload
        mask_name = None
        mask = layer.mask
        if mask is not None and not mask.isNull():
            mask_name = f"resources/layers/{slug}-mask.png"
            resources[mask_name] = _encode_png(mask)
        entries.append({
            "layer_id": layer.layer_id,
            "name": layer.name,
            "role": _layer_role(layer),
            "visible": bool(layer.visible),
            "opacity": float(layer.opacity),
            "metadata": _json_safe(dict(layer.metadata)),
            "image": image_name,
            "mask": mask_name,
            "order": index,
        })

    composition = document.composition_rect
    manifest = {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "canvas": [int(document.canvas_size.width()),
                   int(document.canvas_size.height())],
        "composition_rect": [float(composition.x()), float(composition.y()),
                             float(composition.width()),
                             float(composition.height())],
        "export_format": _json_safe(document.metadata.get("export_format")),
        "source_path": source_path or document.source_path,
        "active_layer": active_layer,
        "section": section,
        "document_id": document.document_id,
        "revision": int(document.revision),
        "resources": [
            {"path": name, "sha256": _sha256(payload),
             "bytes": len(payload)}
            for name, payload in sorted(resources.items())
        ],
    }
    document_payload = {
        "layers": entries,
        "metadata": _json_safe(dict(document.metadata)),
        "source_path": source_path or document.source_path,
    }

    # Запись во временный файл и атомарное переименование: прерванное
    # сохранение не оставит недописанный архив вместо хорошего проекта.
    import os
    from pathlib import Path

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False,
                                              separators=(",", ":")))
        archive.writestr(DOCUMENT, json.dumps(document_payload,
                                              ensure_ascii=False,
                                              separators=(",", ":")))
        for name, payload in sorted(resources.items()):
            archive.writestr(name, payload)
    os.replace(temporary, target)
    return str(target)


def read_psphoto(path) -> Dict[str, Any]:
    """Прочитать и проверить `.psphoto`; вернуть payload для открытия.

    Проверяются версия формата, наличие обязательных файлов и контрольные
    суммы всех ресурсов. При любой проблеме — ``ValueError`` с понятным
    объяснением, что именно не так.
    """
    import zipfile as _zipfile

    with _zipfile.ZipFile(path, "r") as archive:
        try:
            manifest = json.loads(archive.read(MANIFEST).decode("utf-8"))
            document_payload = json.loads(archive.read(DOCUMENT).decode("utf-8"))
        except KeyError as error:
            raise ValueError(f"В проекте нет обязательного файла {error}") from error
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Повреждён служебный файл проекта") from error
        if manifest.get("format") != FORMAT_NAME:
            raise ValueError("Это не проект PhotoStudio")
        if manifest.get("format_version") != FORMAT_VERSION:
            raise ValueError(
                "Проект сохранён несовместимой версией "
                f"(формат {manifest.get('format_version')}).")
        for resource in manifest.get("resources") or []:
            name = resource["path"]
            try:
                payload = archive.read(name)
            except KeyError as error:
                raise ValueError(f"В проекте нет ресурса {name}") from error
            if _sha256(payload) != resource.get("sha256"):
                raise ValueError(f"Ресурс {name} повреждён (не сходится checksum)")
    return {
        "manifest": manifest,
        "document": document_payload,
        "archive": str(path),
    }


def build_document(payload: Dict[str, Any]):
    """Собрать ``PhotoDocument`` из проверенного payload `.psphoto`."""
    from photo_document import PhotoDocument, PhotoLayer

    manifest = payload["manifest"]
    document_payload = payload["document"]
    archive_path = payload["archive"]
    width, height = manifest["canvas"]
    with zipfile.ZipFile(archive_path, "r") as archive:
        original = _decode_png(archive.read("resources/original.png"))
        layers = []
        for entry in document_payload["layers"]:
            image = _decode_png(archive.read(entry["image"]))
            mask = (_decode_png(archive.read(entry["mask"]))
                    if entry.get("mask") else None)
            layers.append(PhotoLayer(
                image,
                name=entry.get("name") or entry["layer_id"],
                layer_id=entry["layer_id"],
                mask=mask,
                visible=bool(entry.get("visible", True)),
                opacity=float(entry.get("opacity", 1.0)),
                metadata=dict(entry.get("metadata") or {}),
            ))
    rect = manifest.get("composition_rect") or [0, 0, width, height]
    metadata = dict(document_payload.get("metadata") or {})
    if manifest.get("export_format"):
        metadata["export_format"] = manifest["export_format"]
    document = PhotoDocument(
        original_image=original,
        canvas_size=QSize(int(width), int(height)),
        layers=layers,
        composition_rect=QRectF(*rect),
        source_path=manifest.get("source_path"),
        metadata=metadata,
    )
    return document


def describe(path) -> str:
    """Короткое описание проекта для интерфейса."""
    from pathlib import Path

    try:
        with zipfile.ZipFile(path, "r") as archive:
            manifest = json.loads(archive.read(MANIFEST).decode("utf-8"))
    except (OSError, KeyError, ValueError):
        return Path(str(path)).name
    width, height = manifest.get("canvas", [0, 0])
    source = manifest.get("source_path")
    name = Path(str(source)).name if source else "фото без исходника"
    return f"{name} — {width}×{height}"


__all__ = [
    "EXTENSION", "FORMAT_NAME", "FORMAT_VERSION", "build_document",
    "describe", "read_psphoto", "save_psphoto",
]
