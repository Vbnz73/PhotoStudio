"""Постоянный каталог одежды пользователя (этап Э2).

Каталог хранит ИСХОДНЫЕ PNG отдельно от рабочих слоёв документов:
  <root>/originals/<id>.png   — нетронутые исходники;
  <root>/thumbnails/<id>.png  — миниатюры для интерфейса;
  <root>/index.json           — сведения о материалах (format_version).

Расположение по умолчанию: %APPDATA%/PhotoStudio/clothing (на Linux —
~/PhotoStudio/clothing), что соответствует существующему app_data_dir
проекта. Каталог изначально пуст и наполняется пользователем.

Правки документов НИКОГДА не изменяют исходники каталога: импорт создаёт
независимую копию пикселей внутри документа. Удаление материала из каталога
не затрагивает уже импортированные слои. Один материал можно использовать
многократно на разных фотографиях.

Модуль cv2-free (QImage), пригоден для headless-проверки.
"""

import hashlib
import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

INDEX_VERSION = 1
THUMBNAIL_MAX = 160


def default_catalog_root() -> str:
    base = os.environ.get("APPDATA", os.path.expanduser("~"))
    return os.path.join(base, "PhotoStudio", "clothing")


class ClothingCatalog:
    """Каталог исходных PNG одежды с миниатюрами и индексом."""

    def __init__(self, root: Optional[str] = None):
        self.root = os.path.abspath(root or default_catalog_root())
        self.originals_dir = os.path.join(self.root, "originals")
        self.thumbnails_dir = os.path.join(self.root, "thumbnails")
        self.index_path = os.path.join(self.root, "index.json")
        os.makedirs(self.originals_dir, exist_ok=True)
        os.makedirs(self.thumbnails_dir, exist_ok=True)
        self._items: List[Dict] = []
        self._load_index()

    def _load_index(self) -> None:
        if os.path.exists(self.index_path):
            try:
                with open(self.index_path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                self._items = list(data.get("items", []))
            except (ValueError, OSError):
                self._items = []
        else:
            self._items = []
            self._save_index()

    def _save_index(self) -> None:
        data = {"format_version": INDEX_VERSION, "items": self._items}
        with open(self.index_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)

    def list_items(self) -> List[Dict]:
        return [dict(item) for item in self._items]

    def item(self, item_id: str) -> Optional[Dict]:
        for item in self._items:
            if item["id"] == item_id:
                return dict(item)
        return None

    def original_path(self, item_id: str) -> str:
        return os.path.join(self.originals_dir, f"{item_id}.png")

    def thumbnail_path(self, item_id: str) -> str:
        return os.path.join(self.thumbnails_dir, f"{item_id}.png")

    def add_png(self, source_path: str, name: Optional[str] = None) -> Dict:
        """Добавить PNG в каталог: копия исходника + миниатюра + запись индекса.

        Исходный файл пользователя не изменяется. Допускается только PNG.
        """
        if not source_path or not os.path.isfile(source_path):
            raise FileNotFoundError(f"PNG не найден: {source_path}")
        if os.path.splitext(source_path)[1].lower() != ".png":
            raise ValueError("Каталог одежды принимает только PNG")
        image = QImage(source_path)
        if image.isNull():
            raise ValueError(f"Не удалось прочитать PNG: {source_path}")
        item_id = uuid.uuid4().hex[:12]
        display_name = name or os.path.splitext(os.path.basename(source_path))[0]
        dest_original = self.original_path(item_id)
        shutil.copyfile(source_path, dest_original)
        with open(dest_original, "rb") as handle:
            checksum = hashlib.sha256(handle.read()).hexdigest()
        thumbnail = image.scaled(
            THUMBNAIL_MAX, THUMBNAIL_MAX,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        thumbnail.save(self.thumbnail_path(item_id), "PNG")
        item = {
            "id": item_id,
            "name": str(display_name),
            "width": image.width(),
            "height": image.height(),
            "has_alpha": image.hasAlphaChannel(),
            "sha256": checksum,
            "added_at": datetime.now(timezone.utc).isoformat(),
        }
        self._items.append(item)
        self._save_index()
        return dict(item)

    def remove_item(self, item_id: str) -> bool:
        """Удалить материал из каталога (исходник + миниатюра + запись).

        Уже импортированные в документы слои не затрагиваются: они хранят
        собственную копию пикселей.
        """
        item = self.item(item_id)
        if item is None:
            return False
        for path in (self.original_path(item_id), self.thumbnail_path(item_id)):
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass
        self._items = [entry for entry in self._items if entry["id"] != item_id]
        self._save_index()
        return True

    def load_original(self, item_id: str) -> QImage:
        """Загрузить исходник материала как независимое RGBA-изображение."""
        path = self.original_path(item_id)
        image = QImage(path)
        if image.isNull():
            raise ValueError(f"Исходник материала недоступен: {item_id}")
        return image.convertToFormat(QImage.Format.Format_RGBA8888)
