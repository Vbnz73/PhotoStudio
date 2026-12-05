"""Реестр инструментов редактора и правила совместимости (этап Э5).

Описывает пять разделов, параметры проявки (для построения ползунков),
кистевые инструменты пластики/ретуши и совместимость с целевыми слоями.
Реестр расширяем: новые инструменты добавляются записями без изменения
контракта контроллера и интерфейса.
"""

from typing import Dict, List

from tool_compat import (
    BACKGROUND_ROLE,
    CLOTHING_ROLE,
    PROTECTED_ROLES,
    SECTION_LABELS,
    SECTIONS as SECTION_IDS,
    incompatibility_reason as _reason,
    layer_role,
    is_tool_compatible,
)

SECTIONS = tuple((section, SECTION_LABELS[section]) for section in SECTION_IDS)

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
        """Единое правило совместимости (см. ``tool_compat``)."""
        return is_tool_compatible(section, layer)

    def incompatibility_reason(self, section: str, layer) -> str:
        """Понятное объяснение недоступности инструмента."""
        return _reason(section, layer)
