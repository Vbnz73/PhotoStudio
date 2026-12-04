"""Контроллер обработки: сессии проявки, пластики, ретуши, геометрии (Э3/Э4).

ProcessingController хранит ВРЕМЕННЫЕ значения предпросмотра, активный
раздел/инструмент/целевой слой и состояние интерфейса. Подтверждённые рецепты
принадлежат документу: после «Принять» рецепт записывается в metadata слоя
через PhotoDocument.update_layer_metadata. Контроллер не является единственным
хранилищем данных восстановления — всё необходимое для рендеринга и будущего
.psphto находится в документе (база + рецепт).

Предпросмотр неразрушающий: работает над копией документа (preview), живой
документ не мутирует до «Принять». «Отменить» отбрасывает незавершённые
правки. Повторное изменение пересчитывается от базового изображения слоя.

Совместимость: проявка/пластика/ретушь доступны для фотографии и одежды;
защищённые служебные слои недоступны; фон — только для фон-инструментов.
Авто-переключение цели и молчаливая смена инструмента не выполняются.

Модуль cv2-free (PySide6 + numpy через движки), тестируется headless.
"""

from copy import deepcopy
from typing import Dict, List, Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from photo_document import CompositeRenderer, PhotoDocument
from layer_recipe import RECIPE_KEY, default_recipe, neutral_geometry
from develop_engine import neutral_develop
from warp_engine import empty_warp

SECTIONS = ("develop", "background", "retouch", "warp", "clothing")
PROTECTED_ROLES = {"outside-original-white-canvas", "protected-stamp-corner"}
BACKGROUND_ROLE = "replaceable-background"
CLOTHING_ROLE = "clothing"


def layer_role(layer) -> Optional[str]:
    return layer.metadata.get("role")


def is_protected(layer) -> bool:
    return layer_role(layer) in PROTECTED_ROLES


class ProcessingController(QObject):
    """Управляет сессиями обработки и неразрушающим предпросмотром."""

    preview_changed = Signal(QImage)
    state_changed = Signal()
    committed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._document: Optional[PhotoDocument] = None
        self._renderer = CompositeRenderer()
        self._preview: Optional[PhotoDocument] = None
        self._pending: Dict[str, Dict] = {}
        self._active_layer: Optional[str] = None
        self._active_section: str = "develop"
        self._active_tool: Optional[str] = None
        self._before_after: bool = False

    # ---- документ и состояние -------------------------------------------
    def set_document(self, document: Optional[PhotoDocument]) -> None:
        self._document = document
        self._pending = {}
        self._before_after = False
        self._active_layer = self._default_layer()
        self._rebuild_preview()
        self.state_changed.emit()
        self._emit_preview()

    def document(self) -> Optional[PhotoDocument]:
        return self._document

    def refresh(self) -> None:
        """Пересобрать предпросмотр после внешних изменений документа."""
        if self._document is None:
            return
        if self._active_layer is not None:
            ids = [layer.layer_id for layer in self._document.layers]
            if self._active_layer not in ids:
                self._active_layer = self._default_layer()
        self._rebuild_preview()
        self.state_changed.emit()
        self._emit_preview()

    def _default_layer(self) -> Optional[str]:
        if self._document is None:
            return None
        for layer in self._document.layers:
            if layer.layer_id == "working-image":
                return layer.layer_id
        for layer in self._document.layers:
            if not is_protected(layer) and layer_role(layer) != BACKGROUND_ROLE:
                return layer.layer_id
        return None

    def active_layer(self) -> Optional[str]:
        return self._active_layer

    def set_active_layer(self, layer_id: str) -> None:
        if self._document is None:
            return
        layer = self._document.get_layer(layer_id)
        if is_protected(layer):
            raise ValueError("Защищённый слой нельзя редактировать")
        self._active_layer = layer_id
        self.state_changed.emit()
        self._emit_preview()

    def active_section(self) -> str:
        return self._active_section

    def set_active_section(self, section: str) -> None:
        if section not in SECTIONS:
            raise ValueError(f"Неизвестный раздел: {section}")
        self._active_section = section
        self.state_changed.emit()

    def active_tool(self) -> Optional[str]:
        return self._active_tool

    def set_active_tool(self, tool: Optional[str]) -> None:
        self._active_tool = tool
        self.state_changed.emit()

    def compatible_layers(self, section: Optional[str] = None) -> List:
        section = section or self._active_section
        if self._document is None:
            return []
        result = []
        for layer in self._document.layers:
            if is_protected(layer):
                continue
            role = layer_role(layer)
            if section in ("develop", "warp", "retouch"):
                if role != BACKGROUND_ROLE:
                    result.append(layer)
            elif section == "clothing":
                if role == CLOTHING_ROLE:
                    result.append(layer)
            elif section == "background":
                if role == BACKGROUND_ROLE:
                    result.append(layer)
        return result

    # ---- рецепты ---------------------------------------------------------
    def _ensure_pending(self, layer_id: str) -> Dict:
        if layer_id not in self._pending:
            current = self._document.get_layer(layer_id).metadata.get(RECIPE_KEY)
            self._pending[layer_id] = deepcopy(current) if current else default_recipe()
        return self._pending[layer_id]

    def pending_recipe(self, layer_id: Optional[str] = None) -> Optional[Dict]:
        layer_id = layer_id or self._active_layer
        if layer_id is None:
            return None
        if layer_id in self._pending:
            return deepcopy(self._pending[layer_id])
        current = self._document.get_layer(layer_id).metadata.get(RECIPE_KEY)
        return deepcopy(current) if current else default_recipe()

    def has_pending(self, layer_id: Optional[str] = None) -> bool:
        if layer_id is not None:
            return layer_id in self._pending
        return bool(self._pending)

    def _rebuild_preview(self) -> None:
        if self._document is None:
            self._preview = None
            return
        self._preview = self._document.copy()
        for layer_id, recipe in self._pending.items():
            self._preview.update_layer_metadata(layer_id, {RECIPE_KEY: recipe})

    def _emit_preview(self) -> None:
        if self._document is None:
            return
        source = self._document if self._before_after else self._preview
        if source is None:
            return
        self.preview_changed.emit(self._renderer.render(source))

    def _touch(self) -> None:
        self._rebuild_preview()
        self._emit_preview()
        self.state_changed.emit()

    # ---- проявка (Э3) ----------------------------------------------------
    def set_develop_param(self, name: str, value: int) -> None:
        if self._active_layer is None:
            return
        recipe = self._ensure_pending(self._active_layer)
        develop = recipe.setdefault("develop", neutral_develop())
        develop[name] = int(value)
        self._touch()

    def reset_develop(self) -> None:
        if self._active_layer is None:
            return
        recipe = self._ensure_pending(self._active_layer)
        recipe["develop"] = neutral_develop()
        self._touch()

    # ---- пластика (Э4) ---------------------------------------------------
    def add_warp_stroke(self, x0, y0, x1, y1, radius, strength) -> None:
        if self._active_layer is None:
            return
        recipe = self._ensure_pending(self._active_layer)
        warp = recipe.setdefault("warp", empty_warp())
        warp.setdefault("strokes", []).append({
            "x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1),
            "radius": float(radius), "strength": float(strength),
        })
        self._touch()

    def add_warp_protection(self, x, y, radius) -> None:
        if self._active_layer is None:
            return
        recipe = self._ensure_pending(self._active_layer)
        warp = recipe.setdefault("warp", empty_warp())
        warp.setdefault("protection", []).append(
            {"x": float(x), "y": float(y), "radius": float(radius)})
        self._touch()

    def reset_warp(self) -> None:
        if self._active_layer is None:
            return
        recipe = self._ensure_pending(self._active_layer)
        recipe["warp"] = empty_warp()
        self._touch()

    # ---- геометрия одежды ------------------------------------------------
    def set_geometry(self, dx=None, dy=None, scale=None, rotation=None) -> None:
        if self._active_layer is None:
            return
        recipe = self._ensure_pending(self._active_layer)
        geometry = recipe.setdefault("geometry", neutral_geometry())
        if dx is not None:
            geometry["dx"] = float(dx)
        if dy is not None:
            geometry["dy"] = float(dy)
        if scale is not None:
            geometry["scale"] = float(scale)
        if rotation is not None:
            geometry["rotation"] = float(rotation)
        self._touch()

    def reset_geometry(self) -> None:
        if self._active_layer is None:
            return
        recipe = self._ensure_pending(self._active_layer)
        recipe["geometry"] = neutral_geometry()
        self._touch()

    # ---- ретушь ----------------------------------------------------------
    def add_retouch_stroke(self, x, y, radius, strength) -> None:
        if self._active_layer is None:
            return
        recipe = self._ensure_pending(self._active_layer)
        retouch = recipe.setdefault("retouch", {"strokes": []})
        retouch.setdefault("strokes", []).append(
            {"x": float(x), "y": float(y), "radius": float(radius),
             "strength": float(strength)})
        self._touch()

    def reset_retouch(self) -> None:
        if self._active_layer is None:
            return
        recipe = self._ensure_pending(self._active_layer)
        recipe["retouch"] = {"strokes": []}
        self._touch()

    # ---- сессия ----------------------------------------------------------
    def accept(self) -> None:
        """Зафиксировать все незавершённые рецепты в документе (база цела)."""
        if self._document is None:
            return
        for layer_id, recipe in list(self._pending.items()):
            self._document.update_layer_metadata(layer_id, {RECIPE_KEY: recipe})
        self._pending = {}
        self._rebuild_preview()
        self._emit_preview()
        self.committed.emit()
        self.state_changed.emit()

    def cancel(self) -> None:
        """Отбросить незавершённые правки; подтверждённое состояние не меняется."""
        self._pending = {}
        self._rebuild_preview()
        self._emit_preview()
        self.state_changed.emit()

    def set_before_after(self, enabled: bool) -> None:
        self._before_after = bool(enabled)
        self._emit_preview()

    def reset_photo_processing(self) -> None:
        """Вернуть фотографию к подготовленному состоянию (сброс всего рецепта).

        Сбрасывает проявку/пластику/геометрию/ретушь working-image, но НЕ
        трогает базовое изображение (кадрирование/выравнивание глаз сохраняются).
        Это отдельное явное действие, не подменяющее обычную отмену предпросмотра.
        """
        if self._document is None:
            return
        if "working-image" not in [l.layer_id for l in self._document.layers]:
            return
        self._pending.pop("working-image", None)
        self._document.update_layer_metadata("working-image", {RECIPE_KEY: default_recipe()})
        self._rebuild_preview()
        self._emit_preview()
        self.committed.emit()
        self.state_changed.emit()
