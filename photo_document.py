"""Photo document, layer and non-destructive composite renderer."""

from copy import deepcopy
from typing import Any, Dict, Iterable, Optional
import uuid

import numpy as np
from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QImage, QPainter

from layer_recipe import RECIPE_KEY, apply_recipe, recipe_fingerprint


class PhotoLayer:
    """A same-canvas image layer with independent pixels and grayscale mask."""

    def __init__(self, image: QImage, name: str = "Слой",
                 layer_id: Optional[str] = None, mask: Optional[QImage] = None,
                 visible: bool = True, opacity: float = 1.0,
                 metadata: Optional[Dict[str, Any]] = None):
        if not isinstance(image, QImage) or image.isNull():
            raise ValueError("image must be a non-empty QImage")
        self._image = image.copy()
        self._id = str(layer_id or uuid.uuid4())
        self._name = str(name)
        self._visible = bool(visible)
        self._opacity = self._clamp_opacity(opacity)
        self._metadata = deepcopy(metadata or {})
        self._mask = self._make_mask(mask)

    @staticmethod
    def _clamp_opacity(value: float) -> float:
        return max(0.0, min(1.0, float(value)))

    def _make_mask(self, mask: Optional[QImage]) -> QImage:
        if mask is None:
            result = QImage(self._image.size(), QImage.Format.Format_Grayscale8)
            result.fill(255)
            return result
        if not isinstance(mask, QImage) or mask.isNull():
            raise ValueError("mask must be None or a non-empty QImage")
        if mask.size() != self._image.size():
            raise ValueError("Layer image and mask must have the same size")
        return mask.convertToFormat(QImage.Format.Format_Grayscale8).copy()

    @property
    def layer_id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._name

    @name.setter
    def name(self, value: str) -> None:
        self._name = str(value)

    @property
    def image(self) -> QImage:
        # Возвращаем внутренний QImage без глубокого копирования.
        # Qt использует Copy-on-Write: реальная копия пикселей создаётся только
        # при первой записи (detach), поэтому чтение не выделяет лишнюю память.
        return QImage(self._image)

    @property
    def mask(self) -> QImage:
        return QImage(self._mask)

    @property
    def visible(self) -> bool:
        return self._visible

    @visible.setter
    def visible(self, value: bool) -> None:
        self._visible = bool(value)

    @property
    def opacity(self) -> float:
        return self._opacity

    @opacity.setter
    def opacity(self, value: float) -> None:
        self._opacity = self._clamp_opacity(value)

    @property
    def metadata(self) -> Dict[str, Any]:
        return deepcopy(self._metadata)

    def set_image(self, image: QImage) -> None:
        if not isinstance(image, QImage) or image.isNull():
            raise ValueError("image must be a non-empty QImage")
        if image.size() != self._mask.size():
            raise ValueError("Replacement image must match the mask size")
        self._image = image.copy()

    def set_mask(self, mask: QImage) -> None:
        self._mask = self._make_mask(mask)

    def set_mask_region(self, rect: QRect, pixels: np.ndarray) -> None:
        """Replace a grayscale patch without copying the full-resolution mask."""
        rect = QRect(rect)
        bounds = QRect(0, 0, self._mask.width(), self._mask.height())
        values = np.asarray(pixels)
        if (rect.isEmpty() or not bounds.contains(rect) or values.dtype != np.uint8
                or values.shape != (rect.height(), rect.width())):
            raise ValueError("Mask patch must be uint8 and fully inside the layer")
        rows = np.frombuffer(self._mask.bits(), dtype=np.uint8,
                             count=self._mask.sizeInBytes()).reshape(
                                 self._mask.height(), self._mask.bytesPerLine())
        rows[rect.y():rect.y() + rect.height(), rect.x():rect.x() + rect.width()] = values

    def copy(self, layer_id: Optional[str] = None) -> "PhotoLayer":
        return PhotoLayer(
            image=self._image.copy(), name=self._name,
            layer_id=layer_id or self._id, mask=self._mask.copy(),
            visible=self._visible, opacity=self._opacity,
            metadata=self._metadata,
        )

    def _snapshot_copy(self) -> "PhotoLayer":
        """Снимок для истории: QImage разделяет буфер по механизму CoW.

В отличие от публичного copy(), этот внутренний вариант нужен только
для обратимых снимков стека слоёв. Любая последующая запись в QImage
отсоединяет буфер, а metadata остаётся независимой копией."""
        snapshot = object.__new__(PhotoLayer)
        snapshot._image = QImage(self._image)
        snapshot._id = self._id
        snapshot._name = self._name
        snapshot._visible = self._visible
        snapshot._opacity = self._opacity
        snapshot._metadata = deepcopy(self._metadata)
        snapshot._mask = QImage(self._mask)
        return snapshot


class PhotoDocument:
    """One photo's immutable source, canvas geometry and ordered layer stack.

    Идентичность и ревизия (шаг 2.2):
      * document_id уникален для каждого экземпляра и неизменяем;
      * revision начинается с 0 и монотонно растёт на 1 при каждом успешном
        изменении содержимого через методы документа (add_layer, remove_layer,
        replace_layer_image, replace_layer_mask, replace_layer_mask_region,
        set_layer_visible, set_layer_opacity, set_layer_name, move_layer);
      * чтения, рендеринг, copy() и flatten() ревизию не увеличивают;
      * copy() создаёт новый экземпляр с собственным document_id и revision = 0
        и фиксирует происхождение по значениям на момент копирования:
        source_document_id/source_revision — непосредственный родитель,
        origin_document_id — первоначальный корень цепочки.

    Ограничение этапа: все изменения содержимого должны выполняться через
    методы PhotoDocument. Прямая мутация слоя, полученного через get_layer(),
    не допускается, поскольку обходит механизм ревизий и не отслеживается.

    Атомарность copy() опирается на однопоточную дисциплину (все мутации и
    копирование — в GUI-потоке, фоновые задачи не меняют живой документ).
    Проверка ревизии до/после копирования — лишь дополнительный контроль
    реентерабельности, а не универсальная защита от конкурентных изменений.
    """

    def __init__(self, original_image: QImage, canvas_size: Optional[QSize] = None,
                 layers: Optional[Iterable[PhotoLayer]] = None,
                 composition_rect: Optional[QRectF] = None,
                 source_path: Optional[str] = None,
                 metadata: Optional[Dict[str, Any]] = None):
        if not isinstance(original_image, QImage) or original_image.isNull():
            raise ValueError("original_image must be a non-empty QImage")
        self._original_image = original_image.copy()
        input_layers = list(layers or [])
        if canvas_size is None:
            if not input_layers:
                raise ValueError("canvas_size is required for an empty document")
            canvas_size = input_layers[0].image.size()
        if not isinstance(canvas_size, QSize) or canvas_size.width() <= 0 or canvas_size.height() <= 0:
            raise ValueError("canvas_size must have positive dimensions")
        self._canvas_size = QSize(canvas_size)
        self._composition_rect = QRectF(composition_rect or QRectF())
        self._source_path = str(source_path) if source_path is not None else None
        self._metadata = deepcopy(metadata or {})
        self._document_id = str(uuid.uuid4())
        self._source_document_id = None
        self._source_revision = None
        self._origin_document_id = None
        self._revision = 0
        self._layers = []
        self._layer_by_id = {}
        for layer in input_layers:
            self.add_layer(layer)
        # Конструирование — создание документа, а не редактирование:
        # начальные слои не считаются изменениями содержимого.
        self._revision = 0

    @classmethod
    def from_working_copy(cls, original_image: QImage, working_image: QImage,
                          composition_rect: Optional[QRectF] = None,
                          source_path: Optional[str] = None) -> "PhotoDocument":
        """Create a one-layer document without changing working-image size."""
        if not isinstance(working_image, QImage) or working_image.isNull():
            raise ValueError("working_image must be a non-empty QImage")
        base_layer = PhotoLayer(
            working_image, name="Рабочее изображение", layer_id="working-image"
        )
        return cls(
            original_image=original_image,
            canvas_size=working_image.size(),
            layers=[base_layer],
            composition_rect=composition_rect,
            source_path=source_path,
        )

    @property
    def original_image(self) -> QImage:
        return QImage(self._original_image)

    @property
    def canvas_size(self) -> QSize:
        return QSize(self._canvas_size)

    @property
    def composition_rect(self) -> QRectF:
        return QRectF(self._composition_rect)

    @property
    def source_path(self) -> Optional[str]:
        return self._source_path

    @property
    def metadata(self) -> Dict[str, Any]:
        return deepcopy(self._metadata)

    @property
    def document_id(self) -> str:
        return self._document_id

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def source_document_id(self) -> Optional[str]:
        return self._source_document_id

    @property
    def source_revision(self) -> Optional[int]:
        return self._source_revision

    @property
    def origin_document_id(self) -> Optional[str]:
        return self._origin_document_id

    @property
    def layers(self):
        return tuple(self._layers)

    def get_layer(self, layer_id: str) -> PhotoLayer:
        """Return the stored layer for reading.

        Прямая мутация возвращённого слоя обходит ревизию документа и на
        шаге 2.2 не допускается; изменения содержимого выполняются только
        через методы PhotoDocument.
        """
        try:
            return self._layer_by_id[str(layer_id)]
        except KeyError as error:
            raise KeyError(f"Unknown layer id: {layer_id}") from error

    def add_layer(self, layer: PhotoLayer) -> PhotoLayer:
        if not isinstance(layer, PhotoLayer):
            raise TypeError("layer must be a PhotoLayer")
        if layer.layer_id in self._layer_by_id:
            raise ValueError(f"Duplicate layer id: {layer.layer_id}")
        if layer.image.size() != self._canvas_size:
            raise ValueError("Every layer must match the document canvas size")
        stored = layer.copy()
        self._layers.append(stored)
        self._layer_by_id[stored.layer_id] = stored
        self._revision += 1
        return stored

    def remove_layer(self, layer_id: str) -> PhotoLayer:
        layer = self.get_layer(layer_id)
        self._layers.remove(layer)
        del self._layer_by_id[layer.layer_id]
        self._revision += 1
        return layer

    def replace_layer_image(self, layer_id: str, image: QImage) -> None:
        layer = self.get_layer(layer_id)
        previous = layer._image
        layer.set_image(image)
        # Content-guard: ревизия растёт только при реальной смене содержимого.
        if layer._image != previous:
            self._revision += 1

    def replace_layer_mask(self, layer_id: str, mask: QImage) -> None:
        layer = self.get_layer(layer_id)
        previous = layer._mask
        layer.set_mask(mask)
        # Сравнение после делегирования учитывает конвертацию в Grayscale8.
        if layer._mask != previous:
            self._revision += 1

    def replace_layer_mask_region(self, layer_id: str, rect: QRect, pixels: np.ndarray) -> None:
        layer = self.get_layer(layer_id)
        # Патч пишется на месте, поэтому до записи снимается малая копия
        # области (O(патча)); при отказе валидации инкремент не выполняется.
        previous = layer._mask.copy(rect)
        layer.set_mask_region(rect, pixels)
        if layer._mask.copy(rect) != previous:
            self._revision += 1

    def set_layer_visible(self, layer_id: str, visible: bool) -> None:
        """Отслеживаемое переключение видимости слоя (шаг 2.3).

        Делегирует существующему сеттеру PhotoLayer.visible; ревизия растёт
        только при фактическом изменении значения.
        """
        layer = self.get_layer(layer_id)
        previous = layer.visible
        layer.visible = visible
        if layer.visible != previous:
            self._revision += 1

    def set_layer_opacity(self, layer_id: str, opacity: float) -> None:
        """Отслеживаемая установка непрозрачности слоя (шаг 2.3).

        Делегирует существующему сеттеру PhotoLayer.opacity (клэмпинг [0,1]);
        ревизия растёт только при фактическом изменении клэмпнутого значения.
        """
        layer = self.get_layer(layer_id)
        previous = layer.opacity
        layer.opacity = opacity
        if layer.opacity != previous:
            self._revision += 1

    def set_layer_name(self, layer_id: str, name: str) -> None:
        """Отслеживаемое переименование слоя (шаг 2.4).

        Делегирует существующему сеттеру PhotoLayer.name (str(value));
        ревизия растёт только при фактическом изменении имени. Имя не
        влияет на результат CompositeRenderer, но входит в состояние
        документа, сохраняемое copy().
        """
        layer = self.get_layer(layer_id)
        previous = layer.name
        layer.name = name
        if layer.name != previous:
            self._revision += 1

    def move_layer(self, layer_id: str, new_index: int) -> None:
        """Отслеживаемое изменение позиции слоя в стеке (шаг 2.4).

        new_index — абсолютная целевая позиция в итоговом стеке.
        Валидация выполняется до мутации: неизвестный layer_id даёт
        KeyError, нецелый индекс — TypeError, индекс вне диапазона —
        IndexError; при ошибке порядок и ревизия не меняются.
        Перемещение на текущую позицию ревизию не увеличивает.
        """
        layer = self.get_layer(layer_id)
        if not isinstance(new_index, int):
            raise TypeError("new_index must be an integer")
        if not 0 <= new_index < len(self._layers):
            raise IndexError(f"Layer index out of range: {new_index}")
        old_index = next(
            position for position, item in enumerate(self._layers)
            if item.layer_id == layer.layer_id
        )
        if new_index == old_index:
            return
        self._layers.pop(old_index)
        self._layers.insert(new_index, layer)
        self._revision += 1

    def update_layer_metadata(self, layer_id: str, patch: Dict[str, Any]) -> None:
        """Отслеживаемое обновление metadata слоя (рецепты обработки, этап Э1).

        patch сливается с существующей metadata на верхнем уровне: ключи
        заменяются целиком, вложенные структуры копируются (deepcopy).
        Ревизия растёт только при фактическом изменении содержимого
        (content-guard сравнением до/после). Базовое изображение и маска
        слоя не затрагиваются. metadata сохраняется при copy() и входит в
        состояние документа, пригодное для будущей сериализации .psphoto.

        Это единственный контролируемый путь изменения metadata; прямая
        мутация слоя через get_layer() по-прежнему не допускается.
        """
        layer = self.get_layer(layer_id)
        if not isinstance(patch, dict):
            raise TypeError("patch must be a dict")
        previous = layer._metadata
        merged = deepcopy(previous)
        merged.update(deepcopy(patch))
        if merged != previous:
            layer._metadata = merged
            self._revision += 1

    def reset_layer_recipe(self, layer_id: str) -> None:
        """Убрать переопределение обработки слоя (вернуть базовое состояние).

        Недеструктивность: эффект проявки/пластики/ретуши хранится только в
        metadata-рецепте, поэтому сброс рецепта возвращает исходные пиксели
        слоя без их восстановления. Базовое изображение и маска не
        затрагиваются, ревизия растёт только при фактическом изменении.
        """
        layer = self.get_layer(layer_id)
        if RECIPE_KEY not in layer._metadata:
            return
        merged = deepcopy(layer._metadata)
        del merged[RECIPE_KEY]
        layer._metadata = merged
        self._revision += 1

    def restore_layers(self, layers) -> None:
        """Восстановить стек слоёв из контрольного состояния истории.

        ``layers`` — список ``PhotoLayer`` (снимки ``layer._snapshot_copy()``).
        Слои заменяются целиком, поэтому восстанавливаются и порядок, и
        видимость, и metadata, и маски. Пиксели базовых изображений в Qt
        копируются copy-on-write, отдельной копии памяти не создаётся.
        """
        restored = []
        for layer in layers:
            if not isinstance(layer, PhotoLayer):
                raise TypeError("layers must contain PhotoLayer instances")
            if layer.image.size() != self._canvas_size:
                raise ValueError("Every layer must match the document canvas size")
            restored.append(layer._snapshot_copy())
        ids = [layer.layer_id for layer in restored]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate layer id in snapshot")
        self._layers = restored
        self._layer_by_id = {layer.layer_id: layer for layer in restored}
        self._revision += 1

    def copy(self) -> "PhotoDocument":
        # Атомарность обеспечивается однопоточной дисциплиной: все мутации
        # и copy() выполняются в GUI-потоке. Проверка ниже — дополнительный
        # контроль реентерабельности (например, пользовательский __deepcopy__
        # в метаданных), а не защита от конкурентных изменений и не блокировка.
        # Прямую мутацию слоя через get_layer() она не обнаруживает.
        revision = self._revision
        clone = PhotoDocument(
            original_image=self._original_image.copy(),
            canvas_size=self._canvas_size,
            layers=[layer.copy() for layer in self._layers],
            composition_rect=self._composition_rect,
            source_path=self._source_path,
            metadata=self._metadata,
        )
        if self._revision != revision:
            raise RuntimeError("Документ изменён во время копирования")
        clone._source_document_id = self._document_id
        clone._source_revision = revision
        clone._origin_document_id = (
            self._origin_document_id if self._origin_document_id is not None
            else self._document_id
        )
        return clone

    def flatten(self) -> "PhotoDocument":
        """Неизменяющее сведение слоёв в производный документ (шаг 2.5).

        Возвращает новый независимый однослойный документ, содержащий
        сведённое изображение исходной композиции. Исходный документ не
        изменяется, его слои и ревизия сохраняются; исходную композицию
        можно продолжать редактировать штатными методами.

        Происхождение фиксируется как в copy(): source_document_id/
        source_revision — непосредственный родитель и его ревизия на
        момент начала сведения, origin_document_id — корень цепочки.

        Контроль реентерабельности — как в copy(): снимок ревизии до
        операции и проверка перед возвратом. Это не универсальная
        потокобезопасность; однопоточная дисциплина проекта сохраняется.
        """
        revision = self._revision
        if not self._layers:
            raise ValueError("Cannot flatten a document without layers")
        composite = CompositeRenderer().render(self)
        clone = PhotoDocument(
            original_image=composite,
            canvas_size=self._canvas_size,
            layers=[PhotoLayer(composite, name="Сведённое изображение")],
            composition_rect=self._composition_rect,
            source_path=self._source_path,
            metadata=self._metadata,
        )
        if self._revision != revision:
            raise RuntimeError("Документ изменён во время сведения")
        clone._source_document_id = self._document_id
        clone._source_revision = revision
        clone._origin_document_id = (
            self._origin_document_id if self._origin_document_id is not None
            else self._document_id
        )
        return clone


class CompositeRenderer:
    """Alpha-composite visible layers and masks into a new QImage.

    Этап Э1: единое применение рецептов обработки (геометрия, пластика,
    ретушь, проявка) к слоям при рендеринге. Рецепт принадлежит документу
    (metadata слоя) и применяется одинаково для предпросмотра, экспорта,
    печати и flatten. Слой без рецепта рендерится точно как раньше.

    Кэш хранит по одному обработанному (recipe + маска) изображению на слой;
    изменение рецепта одного слоя не пересчитывает остальные слои.
    """

    def __init__(self):
        # layer_id -> (key, masked_rgba_image); ключ выявляет изменения базы,
        # рецепта и маски. Одна запись на слой ограничивает память.
        self._layer_cache = {}
        self._pre_develop_cache = {}
        # (document_id, revision, size_key) -> composited QImage
        self._composite_cache = {}
        self._max_cached_composites = 4

    def _pre_develop_layer(self, layer: PhotoLayer, recipe: Optional[Dict]) -> QImage:
        """Кэшированная стадия до проявки: маска + геометрия + пластика + ретушь."""
        pre_recipe = None
        if recipe:
            pre_recipe = {
                key: value for key, value in recipe.items() if key != "develop"
            }
        pre_key = (
            layer._image.cacheKey(),
            recipe_fingerprint(pre_recipe),
            layer._mask.cacheKey(),
        )
        entry = self._pre_develop_cache.get(layer.layer_id)
        if entry is not None and entry[0] == pre_key:
            return entry[1]
        masked = self._masked_image(layer._image, layer._mask)
        pre_image = apply_recipe(masked, pre_recipe) if pre_recipe else masked
        self._pre_develop_cache[layer.layer_id] = (pre_key, pre_image)
        return pre_image

    def _has_spatial_recipe(self, recipe: Optional[Dict]) -> bool:
        """Проверяет, есть ли рецепт, изменяющий пространственную раскладку пикселей."""
        if not recipe:
            return False
        from layer_recipe import is_neutral_geometry, is_neutral_warp, is_neutral_retouch
        geom = recipe.get("geometry")
        warp = recipe.get("warp")
        retouch = recipe.get("retouch")
        return not (
            is_neutral_geometry(geom)
            and is_neutral_warp(warp)
            and is_neutral_retouch(retouch)
        )

    def _processed_layer(self, layer: PhotoLayer) -> QImage:
        recipe = layer._metadata.get(RECIPE_KEY)
        key = (
            layer._image.cacheKey(),
            recipe_fingerprint(recipe),
            layer._mask.cacheKey(),
        )
        entry = self._layer_cache.get(layer.layer_id)
        if entry is not None and entry[0] == key:
            return entry[1]
        # Сначала объединяем базовое изображение и маску прозрачности слоя,
        # чтобы геометрические преобразования (перемещение, масштаб, поворот)
        # и пластика переносили маску вместе с пикселями слоя.
        if recipe and recipe.get("develop"):
            from develop_engine import apply_develop
            pre_image = self._pre_develop_layer(layer, recipe)
            processed = apply_develop(pre_image, recipe.get("develop"))
        else:
            masked = self._masked_image(layer._image, layer._mask)
            processed = apply_recipe(masked, recipe) if recipe else masked
        self._layer_cache[layer.layer_id] = (key, processed)
        return processed

    def _processed_layer_region(self, layer: PhotoLayer, rect: QRect) -> QImage:
        """Обработать только прямоугольник ``rect`` слоя (без полного кадра).

        Для слоёв без пространственных рецептов работает строго по региону.
        Для слоёв с геометрией/пластикой/ретушью делает полную обработку и
        возвращает нужный регион (fallback).
        """
        recipe = layer._metadata.get(RECIPE_KEY)
        if recipe and self._has_spatial_recipe(recipe):
            return self._processed_layer(layer).copy(rect)
        if recipe and recipe.get("develop"):
            from develop_engine import apply_develop
            from layer_recipe import is_neutral_develop
            masked = self._masked_image_region(layer, rect)
            dev = recipe.get("develop")
            processed = apply_develop(masked, dev) if dev and not is_neutral_develop(dev) else masked
        else:
            masked = self._masked_image_region(layer, rect)
            processed = apply_recipe(masked, recipe) if recipe else masked
        return processed

    def _masked_image_region(self, layer: PhotoLayer, rect: QRect) -> QImage:
        """Применить маску только к прямоугольнику ``rect`` слоя."""
        # Сначала вырезаем небольшой участок, и только потом приводим его
        # к нужному формату. Конвертация целого 20-Мп кадра для каждого
        # маленького тайла отменяла смысл локальной перерисовки кисти.
        rgba_rect = layer._image.copy(rect).convertToFormat(
            QImage.Format.Format_RGBA8888
        )
        gray_rect = layer._mask.copy(rect).convertToFormat(
            QImage.Format.Format_Grayscale8
        )
        width, height = rgba_rect.width(), rgba_rect.height()
        rows = np.frombuffer(
            rgba_rect.constBits(), dtype=np.uint8, count=rgba_rect.sizeInBytes()
        ).reshape(height, rgba_rect.bytesPerLine())
        pixels = rows[:, :width * 4].reshape(height, width, 4).copy()
        mask_rows = np.frombuffer(
            gray_rect.constBits(), dtype=np.uint8, count=gray_rect.sizeInBytes()
        ).reshape(height, gray_rect.bytesPerLine())
        alpha = pixels[:, :, 3].astype(np.uint16)
        mask_values = mask_rows[:, :width].astype(np.uint16)
        pixels[:, :, 3] = ((alpha * mask_values + 127) // 255).astype(np.uint8)
        return QImage(
            pixels.data, width, height, pixels.strides[0],
            QImage.Format.Format_RGBA8888,
        ).copy()

    @staticmethod
    def _masked_image(image: QImage, mask: QImage) -> QImage:
        rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
        gray = mask.convertToFormat(QImage.Format.Format_Grayscale8)
        width, height = rgba.width(), rgba.height()
        rows = np.frombuffer(
            rgba.constBits(), dtype=np.uint8, count=rgba.sizeInBytes()
        ).reshape(height, rgba.bytesPerLine())
        pixels = rows[:, :width * 4].reshape(height, width, 4).copy()
        mask_rows = np.frombuffer(
            gray.constBits(), dtype=np.uint8, count=gray.sizeInBytes()
        ).reshape(height, gray.bytesPerLine())
        alpha = pixels[:, :, 3].astype(np.uint16)
        mask_values = mask_rows[:, :width].astype(np.uint16)
        pixels[:, :, 3] = ((alpha * mask_values + 127) // 255).astype(np.uint8)
        return QImage(
            pixels.data, width, height, pixels.strides[0],
            QImage.Format.Format_RGBA8888,
        ).copy()

    def render_region(self, document: PhotoDocument, rect: QRect) -> QImage:
        """Render an unscaled canvas rectangle using exactly the normal layer path."""
        if not isinstance(document, PhotoDocument):
            raise TypeError("document must be a PhotoDocument")
        bounds = QRect(0, 0, document.canvas_size.width(), document.canvas_size.height())
        rect = QRect(rect).intersected(bounds)
        if rect.isEmpty():
            return QImage()
        result = QImage(rect.size(), QImage.Format.Format_ARGB32_Premultiplied)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        try:
            for layer in document.layers:
                if not layer.visible or layer.opacity <= 0:
                    continue
                image = self._processed_layer_region(layer, rect)
                image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
                if image.size() != rect.size():
                    image = image.scaled(
                        rect.size(),
                        Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                painter.setOpacity(layer.opacity)
                painter.drawImage(0, 0, image)
        finally:
            painter.end()
        return result.copy()

    @staticmethod
    def _qimage_to_rgba_float(image: QImage) -> tuple[np.ndarray, int, int]:
        """QImage RGBA8888 -> (float32 HxWx4 array, width, height)."""
        rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
        w, h = rgba.width(), rgba.height()
        rows = np.frombuffer(
            rgba.constBits(), dtype=np.uint8, count=rgba.sizeInBytes()
        ).reshape(h, rgba.bytesPerLine())
        pixels = rows[:, : w * 4].reshape(h, w, 4).astype(np.float32)
        return pixels, w, h

    @staticmethod
    def _composite_layers_numpy(
        layers: list[tuple[QImage, float]], out_w: int, out_h: int
    ) -> QImage:
        """Свести список (изображение, непрозрачность) в одно QImage за один NumPy-проход.

        Используется premultiplied-alpha source-over compositing:
            out_premul_rgb = src_premul_rgb + dst_premul_rgb * (1 - src_alpha)
            out_alpha      = src_alpha + dst_alpha      * (1 - src_alpha)

        Это заменяет N вызовов QPainter.drawImage() одним векторным проходом.
        """
        acc_premul = np.zeros((out_h, out_w, 3), dtype=np.float32)
        acc_alpha = np.zeros((out_h, out_w), dtype=np.float32)

        any_layer = False
        for image, opacity in layers:
            if image is None or image.isNull():
                continue
            any_layer = True
            pixels, w, h = CompositeRenderer._qimage_to_rgba_float(image)

            # Масштабируем если размер не совпадает с выходным.
            if (w, h) != (out_w, out_h):
                qimg = QImage(
                    np.ascontiguousarray(pixels, dtype=np.uint8).data,
                    w, h, pixels.strides[0], QImage.Format.Format_RGBA8888,
                ).copy()
                scaled = qimg.scaled(
                    QSize(out_w, out_h),
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                srows = np.frombuffer(
                    scaled.constBits(), dtype=np.uint8, count=scaled.sizeInBytes()
                ).reshape(out_h, scaled.bytesPerLine())[:, : out_w * 4]
                pixels = srows.reshape(out_h, out_w, 4).astype(np.float32)
                w, h = out_w, out_h

            # Straight alpha -> premultiplied RGB, apply layer opacity.
            layer_alpha = pixels[:, :, 3] / 255.0 * opacity  # 0..1
            layer_premul_rgb = pixels[:, :, :3] * layer_alpha[:, :, None]

            inv_src_alpha = 1.0 - layer_alpha
            acc_premul = layer_premul_rgb + acc_premul * inv_src_alpha[:, :, None]
            acc_alpha = layer_alpha + acc_alpha * inv_src_alpha

        if not any_layer:
            result = QImage(out_w, out_h, QImage.Format.Format_ARGB32_Premultiplied)
            result.fill(Qt.GlobalColor.transparent)
            return result

        out = np.zeros((out_h, out_w, 4), dtype=np.uint8)
        out[:, :, :3] = np.clip(acc_premul, 0.0, 255.0).astype(np.uint8)
        out[:, :, 3] = np.clip(acc_alpha * 255.0, 0.0, 255.0).astype(np.uint8)
        return QImage(
            out.data, out_w, out_h, out.strides[0],
            QImage.Format.Format_ARGB32_Premultiplied,
        ).copy()

    def _cache_key(self, document: PhotoDocument, size: QSize) -> tuple:
        return (
            document.document_id,
            document.revision,
            size.width(),
            size.height(),
            tuple((layer.layer_id, layer._image.cacheKey(), layer._mask.cacheKey(),
                   layer.visible, layer.opacity, recipe_fingerprint(layer._metadata.get(RECIPE_KEY)))
                  for layer in document.layers),
        )

    def _get_cached_composite(self, document: PhotoDocument, size: QSize) -> Optional[QImage]:
        key = self._cache_key(document, size)
        return self._composite_cache.get(key)

    def _store_cached_composite(self, document: PhotoDocument, size: QSize, image: QImage) -> None:
        key = self._cache_key(document, size)
        if len(self._composite_cache) >= self._max_cached_composites:
            self._composite_cache.pop(next(iter(self._composite_cache)))
        self._composite_cache[key] = image

    def render(self, document: PhotoDocument,
               output_size: Optional[QSize] = None) -> QImage:
        if not isinstance(document, PhotoDocument):
            raise TypeError("document must be a PhotoDocument")
        size = QSize(output_size or document.canvas_size)
        if size.width() <= 0 or size.height() <= 0:
            raise ValueError("output_size must have positive dimensions")
        # Проверяем кэш конечной композиции.
        cached = self._get_cached_composite(document, size)
        if cached is not None and cached.size() == size:
            return cached.copy()

        # QPainter сохраняет точную семантику Qt (порядок каналов, округление
        # и premultiplied alpha); NumPy-реализация не эквивалентна ей.
        final = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
        final.fill(Qt.GlobalColor.transparent)
        painter = QPainter(final)
        try:
            for layer in document.layers:
                if not layer.visible or layer.opacity <= 0:
                    continue
                image = self._processed_layer(layer).convertToFormat(
                    QImage.Format.Format_ARGB32_Premultiplied)
                if image.size() != size:
                    image = image.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation)
                painter.setOpacity(layer.opacity)
                painter.drawImage(0, 0, image)
        finally:
            painter.end()
        self._store_cached_composite(document, size, final)
        return final.copy()
