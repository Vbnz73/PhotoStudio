"""Smart Guides: привязка активного слоя к холсту и другим слоям.

Модуль считает только геометрию и не зависит от Qt: это позволяет проверять
привязку headless, не поднимая окно.

Правила задания:

* привязка к центру и краям холста, а также к центрам и краям других
  **видимых** слоёв (с учётом их перемещения, масштаба и поворота — границы
  берутся как повёрнутый прямоугольник);
* порог задаётся в экранных пикселях и пересчитывается в координаты
  документа, поэтому поведение не зависит от разрешения фото и зума;
* без дрожания: кандидат выбирается только если он ближе порога и строго
  ближе уже найденного; при равенстве приоритет у меньшего смещения, затем
  у детерминированного порядка (края, центры, слои в порядке стека);
* понятность цели: результат содержит имя привязанного ориентира, чтобы
  интерфейс мог показать подсказку и нарисовать направляющую;
* обход привязки: удерживаемая клавиша отключает привязку целиком.
"""

from dataclasses import dataclass
from math import cos, radians, sin
from typing import Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class Guide:
    """Найденная привязка по одной оси."""

    axis: str          # "x" или "y"
    offset: float      # смещение в координатах документа (добавить к позиции)
    position: float    # координата направляющей в документе
    target: str        # человекочитаемая цель («Холст: центр», «Одежда: левый край»)
    layer_id: Optional[str] = None


@dataclass(frozen=True)
class GuideResult:
    x: Optional[Guide]
    y: Optional[Guide]

    def offset(self) -> Tuple[float, float]:
        return (self.x.offset if self.x else 0.0,
                self.y.offset if self.y else 0.0)

    def guides(self) -> List[Guide]:
        return [guide for guide in (self.x, self.y) if guide is not None]

    def labels(self) -> List[str]:
        return [guide.target for guide in self.guides()]

    def __bool__(self) -> bool:
        return bool(self.guides())


def transformed_bounds(layer, canvas_width: float, canvas_height: float):
    """Границы слоя с учётом перемещения, масштаба и поворота.

    Слой масштабируется вокруг центра холста, затем поворачивается и
    сдвигается — так же, как в композиторе. Возвращает четыре угла, по
    которым берутся минимальные и максимальные координаты.
    """
    # Геометрия хранится в рецепте слоя (metadata), а не отдельным атрибутом.
    recipe = layer.metadata.get("recipe") or {}
    geometry = recipe.get("geometry") or {}
    cx = canvas_width / 2.0 + geometry.get("dx", 0.0)
    cy = canvas_height / 2.0 + geometry.get("dy", 0.0)
    scale = float(geometry.get("scale", 1.0) or 1.0)
    angle = radians(float(geometry.get("rotation", 0.0) or 0.0))
    half_w = canvas_width * scale / 2.0
    half_h = canvas_height * scale / 2.0
    ca, sa = cos(angle), sin(angle)
    points = []
    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        x, y = sx * half_w, sy * half_h
        points.append((cx + x * ca - y * sa, cy + x * sa + y * ca))
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _anchors(prefix: str, left: float, top: float, right: float, bottom: float,
             layer_id: Optional[str]) -> List[Tuple[str, float, float, str, Optional[str]]]:
    """Ориентиры прямоугольника: (ось, координата, вес, подпись, слой)."""
    center_x = (left + right) / 2.0
    center_y = (top + bottom) / 2.0
    return [
        ("x", left, 0, f"{prefix}: левый край", layer_id),
        ("x", right, 1, f"{prefix}: правый край", layer_id),
        ("x", center_x, 2, f"{prefix}: центр", layer_id),
        ("y", top, 0, f"{prefix}: верхний край", layer_id),
        ("y", bottom, 1, f"{prefix}: нижний край", layer_id),
        ("y", center_y, 2, f"{prefix}: центр", layer_id),
    ]


def _layer_name(layer) -> str:
    name = getattr(layer, "name", None) or getattr(layer, "layer_id", "")
    return str(name)


def build_targets(document, active_layer_id: Optional[str]):
    """Все ориентиры, к которым можно привязать активный слой."""
    if document is None:
        return []
    width = float(document.canvas_size.width())
    height = float(document.canvas_size.height())
    targets = list(_anchors("Холст", 0.0, 0.0, width, height, None))
    for layer in document.layers:
        if layer.layer_id == active_layer_id:
            continue
        if not getattr(layer, "visible", True):
            continue
        if float(getattr(layer, "opacity", 1.0) or 0.0) <= 0.0:
            continue
        left, top, right, bottom = transformed_bounds(layer, width, height)
        targets.extend(_anchors(_layer_name(layer), left, top, right, bottom,
                                layer.layer_id))
    return targets


def layer_signature(layer) -> tuple:
    """Ключ кэша ориентиров: меняется только вместе с положением слоя.

    Аудит §12.2.8: пересчитывать bbox всех слоёв на каждом mouseMove нельзя.
    Подпись включает геометрию (из рецепта), видимость и прозрачность —
    то, что влияет на ориентиры. Пиксели слоя в пределах жеста не меняются,
    поэтому их cacheKey не нужен (и он дороже, чем сам пересчёт).
    """
    recipe = (layer.metadata or {}).get("recipe") or {}
    geometry = recipe.get("geometry") or {}
    return (
        layer.layer_id,
        bool(getattr(layer, "visible", True)),
        round(float(getattr(layer, "opacity", 1.0) or 0.0), 4),
        round(float(geometry.get("dx", 0.0) or 0.0), 4),
        round(float(geometry.get("dy", 0.0) or 0.0), 4),
        round(float(geometry.get("scale", 1.0) or 1.0), 5),
        round(float(geometry.get("rotation", 0.0) or 0.0), 4),
    )


def snap(layer_bounds, targets, threshold: float) -> GuideResult:
    """Подобрать ближайшие привязки по осям в пределах порога.

    ``layer_bounds`` — (left, top, right, bottom) активного слоя,
    ``threshold`` — порог в координатах документа (экранные пиксели
    пересчитываются вызывающей стороной).
    """
    if threshold <= 0 or not targets:
        return GuideResult(None, None)
    left, top, right, bottom = layer_bounds
    movable = {
        "x": (left, (left + right) / 2.0, right),
        "y": (top, (top + bottom) / 2.0, bottom),
    }
    best = {"x": None, "y": None}
    for axis, target, weight, label, layer_id in targets:
        for value in movable[axis]:
            offset = target - value
            distance = abs(offset)
            if distance > threshold:
                continue
            candidate = (distance, weight, offset, target, label, layer_id)
            current = best[axis]
            if current is None or candidate[:2] < current[:2]:
                best[axis] = candidate
    result = {}
    for axis in ("x", "y"):
        candidate = best[axis]
        if candidate is None:
            result[axis] = None
        else:
            _, _, offset, target, label, layer_id = candidate
            result[axis] = Guide(axis=axis, offset=offset, position=target,
                                 target=label, layer_id=layer_id)
    return GuideResult(result["x"], result["y"])


__all__ = ["Guide", "GuideResult", "build_targets", "layer_signature",
           "snap", "transformed_bounds"]
