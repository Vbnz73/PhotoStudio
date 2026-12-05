"""Реестр инструментов редактора и правила совместимости (этап Э5).

Описывает пять разделов, параметры проявки (для построения ползунков),
кистевые инструменты пластики/ретуши и совместимость с целевыми слоями.
Реестр расширяем: новые инструменты добавляются записями без изменения
контракта контроллера и интерфейса.
"""

from typing import Dict, List

from processing_controller import (
    BACKGROUND_ROLE,
    CLOTHING_ROLE,
    PROTECTED_ROLES,
    layer_role,
)

SECTIONS = (
    ("develop", "Проявка"),
    ("background", "Фон"),
    ("retouch", "Ретушь"),
    ("warp", "Пластика"),
    ("clothing", "Одежда"),
)

# Параметры проявки первого прототипа: ключ, подпись, минимум, максимум, neutral.
DEVELOP_PARAMS = (
    ("exposure", "Экспозиция", -100, 100, 0),
    ("brightness", "Яркость", -100, 100, 0),
    ("contrast", "Контраст", -100, 100, 0),
    ("highlights", "Света", -100, 100, 0),
    ("shadows", "Тени", -100, 100, 0),
    ("white_balance", "Баланс белого", -100, 100, 0),
    ("saturation", "Насыщенность", -100, 100, 0),
)

# Кистевые инструменты: раздел -> описание.
BRUSH_TOOLS = {
    "warp": {"id": "warp_brush", "label": "Кисть пластики",
             "radius": (5, 200, 50), "strength": (1, 60, 20)},
    "retouch": {"id": "smooth_brush", "label": "Сглаживание кожи",
                "radius": (3, 120, 20), "strength": (0, 100, 50)},
}


class ToolRegistry:
    """Метаданные разделов/инструментов и совместимость целевых слоёв."""

    def sections(self) -> List:
        return list(SECTIONS)

    def develop_params(self) -> List:
        return list(DEVELOP_PARAMS)

    def brush_tool(self, section: str) -> Dict:
        return dict(BRUSH_TOOLS.get(section, {}))

    def is_compatible(self, section: str, layer) -> bool:
        if layer is None:
            return False
        role = layer_role(layer)
        if role in PROTECTED_ROLES:
            return False
        if section in ("develop", "warp", "retouch"):
            return role != BACKGROUND_ROLE
        if section == "clothing":
            return role == CLOTHING_ROLE
        if section == "background":
            return role == BACKGROUND_ROLE or layer.layer_id == "working-image"
        return False

    def incompatibility_reason(self, section: str, layer) -> str:
        if layer is None:
            return "Слой не выбран"
        role = layer_role(layer)
        if role in PROTECTED_ROLES:
            return "Защищённый служебный слой нельзя редактировать"
        if section == "develop" and role == BACKGROUND_ROLE:
            return "Проявка не применяется к слою «Фон». Выберите «Фотография» или «Одежда»."
        if section == "retouch" and role == BACKGROUND_ROLE:
            return "Ретушь не применяется к слою «Фон». Выберите «Фотография» или «Одежда»."
        if section == "warp" and role == BACKGROUND_ROLE:
            return "Пластика не применяется к слою «Фон». Выберите «Фотография» или «Одежда»."
        if section == "clothing" and role != CLOTHING_ROLE:
            return "Управление текущим PNG одежды недоступно: выбран не слой одежды (добавление нового PNG из каталога доступно)."
        if section == "background" and role != BACKGROUND_ROLE and layer.layer_id != "working-image":
            return "Инструменты раздела «Фон» работают с маской фотографии и слоем «Фон»."
        return ""
