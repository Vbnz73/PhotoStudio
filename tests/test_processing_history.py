"""Тесты состояния обработки и истории отмены/повтора."""

import numpy as np

from processing_engine import ColorCorrectionParams, LiquifyStroke, RetouchStroke
from processing_history import (
    MAX_HISTORY_ENTRIES,
    BackgroundState,
    EditHistory,
    ProcessingState,
)


def test_state_copy_is_deep_for_masks_and_strokes():
    state = ProcessingState()
    state.color.brightness = 25
    state.retouch.append(RetouchStroke(tool="heal", points=[(1, 2)]))
    state.liquify.append(LiquifyStroke(tool="push", points=[(1, 2), (3, 4)]))
    state.background = BackgroundState(
        mask=np.full((4, 4), 255, dtype=np.uint8),
        edit_mask=np.zeros((4, 4), dtype=np.uint8),
        color_rgb=(1, 2, 3),
    )
    state.auto_skin = True

    clone = state.copy()
    clone.color.brightness = 0
    clone.retouch.clear()
    clone.liquify.clear()
    clone.background.mask[0, 0] = 0
    clone.background.edit_mask[0, 0] = 255
    clone.background.color_rgb = (9, 9, 9)

    assert state.color.brightness == 25
    assert len(state.retouch) == 1
    assert len(state.liquify) == 1
    assert state.background.mask[0, 0] == 255
    assert state.background.edit_mask[0, 0] == 0
    assert state.background.color_rgb == (1, 2, 3)
    assert state.auto_skin is True


def test_history_undo_redo_and_branch_truncation():
    history = EditHistory()
    assert not history.can_undo()
    assert not history.can_redo()

    first = ProcessingState()
    first.color.brightness = 10
    history.push("Яркость", first)

    second = first.copy()
    second.color.contrast = 20
    history.push("Контраст", second)

    assert history.can_undo()
    assert history.undo().color.brightness == 10
    assert history.can_redo()

    # Новая операция после отмены отбрасывает ветку повтора.
    branch = ProcessingState()
    branch.color.saturation = 30
    history.push("Насыщенность", branch)
    assert not history.can_redo()
    assert history.labels() == [
        "Открытие фотографии", "Яркость", "Насыщенность"
    ]


def test_history_jump_and_invalid_index():
    history = EditHistory()
    for index in range(3):
        state = ProcessingState()
        state.color.exposure = index + 1
        history.push(f"Шаг {index + 1}", state)
    snapshot = history.jump_to(1)
    assert snapshot.color.exposure == 1
    assert history.index == 1
    assert history.jump_to(99) is None
    assert history.index == 1


def test_history_limit_and_clear():
    history = EditHistory()
    for index in range(MAX_HISTORY_ENTRIES + 10):
        state = ProcessingState()
        state.color.brightness = index
        history.push(f"Шаг {index}", state)
    assert len(history.entries) == MAX_HISTORY_ENTRIES
    assert history.index == MAX_HISTORY_ENTRIES - 1
    history.clear()
    assert history.labels() == ["Открытие фотографии"]
    assert history.index == 0


def test_reset_param_and_all():
    state = ProcessingState()
    state.color = ColorCorrectionParams(brightness=10, contrast=20)
    state.retouch.append(RetouchStroke(tool="blur", points=[(1, 1)]))
    state.liquify.append(LiquifyStroke(tool="push", points=[(1, 1), (2, 2)]))
    state.background = BackgroundState(mask=np.zeros((2, 2), dtype=np.uint8))
    state.auto_skin = True
    assert not state.is_default()

    state.reset_param("brightness")
    assert state.color.brightness == 0
    assert state.color.contrast == 20

    state.reset_all()
    assert state.is_default()
    assert state.color.is_neutral()
    assert state.background.mask is None
    assert state.background.edit_mask is None
    assert state.auto_skin is False
