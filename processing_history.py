"""Неразрушающее состояние обработки и история операций (без Qt).

Состояние — это снапшот: параметры коррекции, списки мазков ретуши и
пластики, состояние фона (маска + цвет + пороги). История хранит снапшоты,
поэтому отмена/повтор не зависят от порядка применения операций и всегда
восстанавливают точное состояние. Оригинал фотографии здесь не хранится —
его держит ProcessingSession; история работает только с параметрами.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np

from processing_engine import (
    ColorCorrectionParams,
    LiquifyStroke,
    RetouchStroke,
)

MAX_HISTORY_ENTRIES = 100


@dataclass
class BackgroundState:
    """Состояние замены фона, синхронизированное с окном PhotoStudio."""

    mask: Optional[np.ndarray] = None  # uint8 (H, W), 255 — объект (с растушёвкой)
    # Исходная маска редактирования без растушёвки — нужна, чтобы после
    # отмены/повтора кисть продолжала работать с тем же состоянием.
    edit_mask: Optional[np.ndarray] = None
    color_rgb: tuple = (255, 255, 255)
    threshold: int = 30
    hue_threshold: int = 100
    border: int = 0

    def copy(self) -> "BackgroundState":
        return BackgroundState(
            mask=None if self.mask is None else self.mask.copy(),
            edit_mask=None if self.edit_mask is None else self.edit_mask.copy(),
            color_rgb=tuple(self.color_rgb),
            threshold=int(self.threshold),
            hue_threshold=int(self.hue_threshold),
            border=int(self.border),
        )


@dataclass
class ProcessingState:
    """Полный снапшот обработки (без оригинала и без QImage)."""

    color: ColorCorrectionParams = field(default_factory=ColorCorrectionParams)
    retouch: List[RetouchStroke] = field(default_factory=list)
    liquify: List[LiquifyStroke] = field(default_factory=list)
    background: BackgroundState = field(default_factory=BackgroundState)
    auto_skin: bool = False

    def copy(self) -> "ProcessingState":
        return ProcessingState(
            color=self.color.copy(),
            retouch=list(self.retouch),
            liquify=list(self.liquify),
            background=self.background.copy(),
            auto_skin=bool(self.auto_skin),
        )

    def snapshot(self) -> "ProcessingState":
        """Снапшот для истории с общими неизменяемыми массивами масок.

        Маски в состоянии никогда не изменяются на месте: любая операция
        создаёт новый массив. Поэтому история может безопасно разделять
        их между записями — это критично для больших фотографий, где
        полное копирование маски на каждый шаг быстро исчерпало бы память.
        """
        return ProcessingState(
            color=self.color.copy(),
            retouch=list(self.retouch),
            liquify=list(self.liquify),
            background=BackgroundState(
                mask=self.background.mask,
                edit_mask=self.background.edit_mask,
                color_rgb=tuple(self.background.color_rgb),
                threshold=int(self.background.threshold),
                hue_threshold=int(self.background.hue_threshold),
                border=int(self.background.border),
            ),
            auto_skin=bool(self.auto_skin),
        )

    def reset_param(self, name: str) -> None:
        self.color.reset(name)

    def reset_all(self) -> None:
        self.color.reset()
        self.retouch.clear()
        self.liquify.clear()
        self.background = BackgroundState()
        self.auto_skin = False

    def is_default(self) -> bool:
        return (
            self.color.is_neutral()
            and not self.retouch
            and not self.liquify
            and self.background.mask is None
            and self.background.edit_mask is None
            and not self.auto_skin
        )


@dataclass
class HistoryEntry:
    label: str
    snapshot: ProcessingState
    timestamp: float = field(default_factory=time.time)


class EditHistory:
    """Линейная история с указателем для отмены/повтора."""

    def __init__(self, initial: Optional[ProcessingState] = None) -> None:
        self._entries: List[HistoryEntry] = [
            HistoryEntry(
                "Открытие фотографии",
                (initial or ProcessingState()).snapshot(),
            )
        ]
        self._index = 0

    @property
    def entries(self) -> List[HistoryEntry]:
        return list(self._entries)

    @property
    def index(self) -> int:
        return self._index

    @property
    def current(self) -> HistoryEntry:
        return self._entries[self._index]

    def can_undo(self) -> bool:
        return self._index > 0

    def can_redo(self) -> bool:
        return self._index < len(self._entries) - 1

    def push(self, label: str, state: ProcessingState) -> None:
        """Добавляет запись; ветка повтора после отмены отбрасывается."""
        del self._entries[self._index + 1:]
        self._entries.append(HistoryEntry(str(label), state.snapshot()))
        self._index = len(self._entries) - 1
        # Ограничение длины: отбрасываем самые старые записи.
        while len(self._entries) > MAX_HISTORY_ENTRIES:
            self._entries.pop(0)
            self._index -= 1

    def undo(self) -> Optional[ProcessingState]:
        if not self.can_undo():
            return None
        self._index -= 1
        return self.current.snapshot.copy()

    def redo(self) -> Optional[ProcessingState]:
        if not self.can_redo():
            return None
        self._index += 1
        return self.current.snapshot.copy()

    def jump_to(self, index: int) -> Optional[ProcessingState]:
        if not (0 <= index < len(self._entries)):
            return None
        self._index = index
        return self.current.snapshot.copy()

    def clear(self, initial: Optional[ProcessingState] = None) -> None:
        self._entries = [
            HistoryEntry(
                "Открытие фотографии",
                (initial or ProcessingState()).snapshot(),
            )
        ]
        self._index = 0

    def labels(self) -> List[str]:
        return [entry.label for entry in self._entries]
