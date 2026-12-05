"""Единый реестр инструментов и правил совместимости со слоями.

Это **единственный** источник правды о том, какой инструмент применим к какому
слою. Контроллер (``ProcessingController``), реестр вкладок (``ToolRegistry``)
и интерфейс (``ProcessingSection``) обязаны спрашивать правила здесь, а не
определять доступность самостоятельно.

Матрица (требование доработки, раздел 4.1):

    Инструмент | Фон | Фото/человек | Одежда
    Проявка    | Да  | Да           | Да
    Фон        | Нет | Да           | Нет
    Ретушь     | Нет | Да           | Да
    Пластика   | Нет | Да           | Да
    Одежда     | Нет | Нет          | Да
    Резинка    | Да  | Да           | Да

Модуль не зависит от Qt и пригоден для headless-проверки.
"""

from typing import Dict, Optional

# ---- разделы редактора ---------------------------------------------------

SECTION_DEVELOP = "develop"
SECTION_BACKGROUND = "background"
SECTION_RETOUCH = "retouch"
SECTION_WARP = "warp"
SECTION_CLOTHING = "clothing"
SECTION_ERASER = "eraser"

SECTIONS = (
    SECTION_DEVELOP,
    SECTION_BACKGROUND,
    SECTION_RETOUCH,
    SECTION_WARP,
    SECTION_CLOTHING,
    SECTION_ERASER,
)

SECTION_LABELS = {
    SECTION_DEVELOP: "Проявка",
    SECTION_BACKGROUND: "Фон",
    SECTION_RETOUCH: "Ретушь",
    SECTION_WARP: "Пластика",
    SECTION_CLOTHING: "Одежда",
    SECTION_ERASER: "Резинка",
}

# ---- роли служебных слоёв ------------------------------------------------

PROTECTED_ROLES = frozenset({
    "outside-original-white-canvas",
    "protected-stamp-corner",
})

BACKGROUND_ROLE = "replaceable-background"
CLOTHING_ROLE = "clothing"
SUBJECT_ROLE = "subject"
# Основной подготовленный кадр: фотография либо человек, вырезанный из неё.
PHOTO_ROLE = None

# Все допустимые роли пользовательских слоёв.
USER_ROLES = (PHOTO_ROLE, BACKGROUND_ROLE, CLOTHING_ROLE, SUBJECT_ROLE)


def layer_role(layer) -> Optional[str]:
    """Роль слоя из его metadata (``None`` — обычная фотография)."""
    if layer is None:
        return None
    return layer.metadata.get("role")


def is_protected(layer) -> bool:
    return layer_role(layer) in PROTECTED_ROLES


def layer_kind(layer, document=None) -> str:
    """Вид слоя для правил совместимости.

    Возвращает одну из строк ``"background"``, ``"photo"``, ``"clothing"``,
    ``"subject"`` или ``"protected"``. Фотография и вырезанный человек
    различаются: к слою человека применимы те же инструменты, что и к
    фотографии, но он остаётся отдельной сущностью для будущих уточнений
    выделения.
    """
    role = layer_role(layer)
    if role in PROTECTED_ROLES:
        return "protected"
    if role == BACKGROUND_ROLE:
        return "background"
    if role == CLOTHING_ROLE:
        return "clothing"
    if role == SUBJECT_ROLE:
        return "subject"
    return "photo"


# ---- матрица совместимости ----------------------------------------------

# Инструмент -> виды слоёв, к которым он применим.
COMPATIBILITY: Dict[str, frozenset] = {
    SECTION_DEVELOP: frozenset({"background", "photo", "clothing", "subject"}),
    SECTION_BACKGROUND: frozenset({"photo", "subject"}),
    SECTION_RETOUCH: frozenset({"photo", "clothing", "subject"}),
    SECTION_WARP: frozenset({"photo", "clothing", "subject"}),
    SECTION_CLOTHING: frozenset({"clothing"}),
    SECTION_ERASER: frozenset({"background", "photo", "clothing", "subject"}),
}

# Инструменты, изменяющие прозрачность (маску/альфу) слоя.
ALPHA_TOOLS = frozenset({SECTION_ERASER})

# Инструменты с кистями (для курсора и жестов).
BRUSH_TOOLS = frozenset({SECTION_RETOUCH, SECTION_WARP, SECTION_ERASER})


def is_tool_compatible(section: str, layer) -> bool:
    """Применим ли инструмент раздела к слою (главное правило)."""
    if layer is None:
        return False
    if is_protected(layer):
        return False
    kinds = COMPATIBILITY.get(section)
    if not kinds:
        return False
    return layer_kind(layer) in kinds


def sections_for_layer(layer) -> tuple:
    """Все разделы, в которых слой можно редактировать этим слоем."""
    return tuple(section for section in SECTIONS if is_tool_compatible(section, layer))


def incompatibility_reason(section: str, layer) -> str:
    """Понятное пользователю объяснение, почему инструмент недоступен."""
    if layer is None:
        return "Слой не выбран"
    if is_protected(layer):
        return "Служебный слой нельзя редактировать: он защищает исходный кадр."
    kind = layer_kind(layer)
    names = {
        "background": "Фон",
        "photo": "Фотография",
        "clothing": "Одежда",
        "subject": "Вырезанный человек",
        "protected": "Служебный слой",
    }
    layer_name = names.get(kind, "Слой")
    if section == SECTION_DEVELOP:
        return ""
    if section == SECTION_BACKGROUND:
        return ("Удаление и замена фона применяются к слою фотографии. "
                "Сейчас выбран слой «Фон» или «Одежда».")
    if section == SECTION_RETOUCH:
        return ("Ретушь не применяется к слою «Фон». "
                "Выберите фотографию, человека или одежду.")
    if section == SECTION_WARP:
        return ("Пластика не применяется к слою «Фон». "
                "Выберите фотографию, человека или одежду.")
    if section == SECTION_CLOTHING:
        return (f"Раздел «Одежда» работает только со слоем одежды. "
                f"Сейчас выбран слой «{layer_name}».")
    if section == SECTION_ERASER:
        return "Резинка недоступна для этого слоя."
    return ""


def default_layer_id(document) -> Optional[str]:
    """Слой по умолчанию: фотография/человек, затем одежда, затем фон."""
    if document is None:
        return None
    layers = list(document.layers)
    for wanted in ("working-image",):
        for layer in layers:
            if layer.layer_id == wanted and not is_protected(layer):
                return layer.layer_id
    for layer in layers:
        if not is_protected(layer) and layer_kind(layer) in ("photo", "subject", "clothing"):
            return layer.layer_id
    for layer in layers:
        if not is_protected(layer):
            return layer.layer_id
    return None


__all__ = [
    "SECTIONS", "SECTION_LABELS", "SECTION_DEVELOP", "SECTION_BACKGROUND",
    "SECTION_RETOUCH", "SECTION_WARP", "SECTION_CLOTHING", "SECTION_ERASER",
    "PROTECTED_ROLES", "BACKGROUND_ROLE", "CLOTHING_ROLE", "SUBJECT_ROLE",
    "PHOTO_ROLE", "USER_ROLES", "COMPATIBILITY", "ALPHA_TOOLS", "BRUSH_TOOLS",
    "layer_role", "layer_kind", "is_protected", "is_tool_compatible",
    "sections_for_layer", "incompatibility_reason", "default_layer_id",
]
