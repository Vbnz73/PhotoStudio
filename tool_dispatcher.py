"""Диспетчер инструментов редактора (этап Э5).

Единая маршрутизация действий интерфейса к ProcessingController. Кистевые
инструменты (пластика/ретушь) получают координаты холста от представления;
параметрические (проявка/геометрия) — значения ползунков. Диспетчер не
хранит состояние обработки и не мутирует документ напрямую.
"""

from typing import Optional

from processing_controller import ProcessingController


class ToolDispatcher:
    """Маршрутизирует действия активного инструмента к контроллеру."""

    def __init__(self, controller: ProcessingController):
        self._controller = controller

    def develop_param(
        self,
        name: str,
        value: int,
        *,
        interactive: Optional[bool] = None,
        coalesce_large: bool = False,
    ) -> None:
        self._controller.set_develop_param(
            name,
            value,
            interactive=interactive,
            coalesce_large=coalesce_large,
        )

    def geometry(self, dx=None, dy=None, scale=None, rotation=None) -> None:
        self._controller.set_geometry(dx=dx, dy=dy, scale=scale, rotation=rotation)

    def brush_stroke(self, section: str, x0, y0, x1, y1,
                     radius, strength, protect: bool = False) -> None:
        if section == "warp":
            if protect:
                self._controller.add_warp_protection(x1, y1, radius)
            else:
                self._controller.add_warp_stroke(x0, y0, x1, y1, radius, strength)
        elif section == "retouch":
            self._controller.add_retouch_stroke(x1, y1, radius, strength)

    def accept(self) -> None:
        self._controller.accept()

    def cancel(self) -> None:
        self._controller.cancel()

    def reset_section(self, section: str) -> None:
        if section == "develop":
            self._controller.reset_develop()
        elif section == "warp":
            self._controller.reset_warp()
        elif section == "retouch":
            self._controller.reset_retouch()
        elif section == "clothing":
            self._controller.reset_geometry()

    def reset_photo(self) -> None:
        self._controller.reset_photo_processing()
