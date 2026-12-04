"""Тесты сессии: совместная работа инструментов, история, сохранение."""

import os

import numpy as np
from PySide6.QtGui import QColor, QImage

from processing_engine import LiquifyStroke, RetouchStroke
from processing_session import (
    ProcessingSession,
    qimage_to_rgba,
    rgba_to_qimage,
)


def _image(width=320, height=240, rgb=(120, 90, 70)):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(*rgb))
    return image


def test_qimage_rgba_roundtrip_odd_size():
    image = _image(65, 47)
    array = qimage_to_rgba(image)
    assert array.shape == (47, 65, 4)
    restored = rgba_to_qimage(array)
    assert restored.size() == image.size()
    assert np.array_equal(qimage_to_rgba(restored), array)


def test_combined_pipeline_does_not_modify_base():
    base = _image()
    session = ProcessingSession(base)
    before = session.base_array

    session.begin_adjustment()
    session.set_color_param("brightness", 15, live=False)
    session.set_color_param("temperature", 20, live=False)
    session.end_adjustment()
    session.add_retouch_stroke(
        RetouchStroke(tool="heal", points=[(60, 50)], radius=10)
    )
    session.add_liquify_stroke(
        LiquifyStroke(
            tool="push", points=[(50, 50), (70, 60)], radius=30, strength=0.5
        )
    )
    mask = np.full((240, 320), 255, dtype=np.uint8)
    mask[:, :100] = 0
    edit = mask.copy()
    session.sync_background(
        mask, (255, 255, 255), label="Замена фона", edit_mask=edit
    )

    result = session.render_array()
    assert result.shape == (240, 320, 4)
    assert not np.array_equal(result, before)
    # База и исходный QImage не изменились.
    assert np.array_equal(session.base_array, before)
    assert np.array_equal(qimage_to_rgba(session.base_image), before)


def test_history_undo_redo_restores_exact_render():
    session = ProcessingSession(_image())
    initial = session.render_array()

    session.begin_adjustment()
    session.set_color_param("brightness", 30, live=False)
    assert session.end_adjustment() is True
    changed = session.render_array()
    assert not np.array_equal(changed, initial)

    assert session.undo() is True
    assert np.array_equal(session.render_array(), initial)
    assert session.redo() is True
    assert np.array_equal(session.render_array(), changed)


def test_keyboard_like_change_starts_transaction_automatically():
    session = ProcessingSession(_image())
    session.set_color_param("contrast", 25, live=False)
    assert session.end_adjustment() is True
    assert session.history.labels()[-1].startswith("Коррекция")


def test_reset_single_param_and_all():
    session = ProcessingSession(_image())
    initial = session.render_array()
    session.begin_adjustment()
    session.set_color_param("gamma", 40, live=False)
    session.end_adjustment()
    session.reset_param("gamma")
    assert session.state.color.gamma == 0
    assert np.array_equal(session.render_array(), initial)

    session.add_retouch_stroke(
        RetouchStroke(tool="blur", points=[(40, 40)], radius=10)
    )
    session.add_liquify_stroke(
        LiquifyStroke(tool="pinch", points=[(40, 40)], radius=10)
    )
    session.sync_background(
        np.full((240, 320), 255, dtype=np.uint8),
        (200, 200, 200),
        label="Фон",
    )
    session.reset_all()
    assert session.state.is_default()
    assert np.array_equal(session.render_array(), initial)


def test_background_sync_restores_edit_mask_after_undo_redo():
    session = ProcessingSession(_image())
    render_mask = np.full((240, 320), 255, dtype=np.uint8)
    render_mask[10:20, 10:20] = 0
    edit_mask = np.full((240, 320), 200, dtype=np.uint8)
    session.sync_background(
        render_mask, (10, 20, 30), label="Фон", edit_mask=edit_mask
    )
    assert np.array_equal(session.state.background.mask, render_mask)
    assert np.array_equal(session.state.background.edit_mask, edit_mask)

    assert session.undo() is True
    assert session.state.background.mask is None
    assert session.redo() is True
    assert np.array_equal(session.state.background.mask, render_mask)
    assert np.array_equal(session.state.background.edit_mask, edit_mask)


def test_preview_is_scaled_and_full_render_stays_full_size():
    session = ProcessingSession(_image(800, 400))
    preview = session.render_array(max_side=100)
    assert preview.shape == (50, 100, 4)
    assert session.render_array().shape == (400, 800, 4)


def test_overlays_are_applied_including_odd_width_masks():
    base = _image(65, 50, rgb=(10, 20, 30))
    white = QImage(65, 50, QImage.Format.Format_RGBA8888)
    white.fill(QColor(255, 255, 255, 255))
    mask = QImage(65, 50, QImage.Format.Format_Grayscale8)
    mask.fill(255)
    session = ProcessingSession(
        base, get_overlays=lambda: [(white, mask, 1.0)]
    )
    result = session.render_array()
    assert np.all(result[:, :, :3] == 255)


def test_save_png_and_jpg(tmp_path):
    session = ProcessingSession(_image(120, 90))
    session.begin_adjustment()
    session.set_color_param("brightness", 10, live=False)
    session.end_adjustment()

    png_path = tmp_path / "result.png"
    jpg_path = tmp_path / "result.jpg"
    assert session.save(str(png_path), "PNG") is True
    assert session.save(str(jpg_path), "JPG", quality=90) is True
    assert png_path.stat().st_size > 0
    assert jpg_path.stat().st_size > 0
    assert not QImage(str(png_path)).isNull()
    assert not QImage(str(jpg_path)).isNull()


def test_invalid_color_param_is_rejected():
    import pytest

    session = ProcessingSession(_image())
    with pytest.raises(KeyError):
        session.set_color_param("unknown", 1)
    with pytest.raises(ValueError):
        session.set_color_param("brightness", float("nan"))
