"""Интеграционные тесты: режим «Обработка» внутри главного окна."""

import os

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QMessageBox

from processing_engine import LiquifyStroke, RetouchStroke


def _make_source(path, width=400, height=300):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(180, 200, 220))
    painter = QPainter(image)
    painter.fillRect(150, 60, 100, 160, QColor(120, 80, 60))
    painter.end()
    assert image.save(str(path))
    return image


@pytest.fixture
def studio(qapp):
    from main import PhotoStudio

    window = PhotoStudio()
    yield window
    window.close()


@pytest.fixture
def locked_studio(studio, tmp_path):
    source = tmp_path / "source.png"
    _make_source(source)
    studio.load_photo(str(source))
    studio.photo_view.crop_rect = QRectF(50, 30, 300, 240)
    studio.lock_composition()
    assert studio.processing_session is not None
    return studio, source


def test_lock_creates_processing_session_and_enables_panel(locked_studio):
    window, _source = locked_studio
    assert window.photo_view.composition_locked is True
    assert window.processing_panel._sliders["brightness"].isEnabled()
    assert window.processing_panel.undo_button.isEnabled() is False
    assert window.processing_session.history.labels() == ["Открытие фотографии"]


def test_panel_slider_uses_unified_history_and_undo_redo(locked_studio):
    window, _source = locked_studio
    panel = window.processing_panel
    slider = panel._sliders["brightness"]

    slider.sliderPressed.emit()
    slider.setValue(20)
    slider.sliderReleased.emit()

    session = window.processing_session
    assert session.state.color.brightness == 20
    assert session.history.labels()[-1] == "Коррекция: Яркость"
    assert isinstance(window.current_pixmap, QPixmap)
    assert panel.undo_button.isEnabled() is True

    window.undo_processing()
    assert session.state.color.brightness == 0
    assert panel.redo_button.isEnabled() is True

    window.redo_processing()
    assert session.state.color.brightness == 20
    assert panel._sliders["brightness"].value() == 20


def test_background_removal_is_part_of_session_history(locked_studio):
    window, _source = locked_studio
    window.background_color = QColor(180, 200, 220)
    window.remove_background()
    session = window.processing_session

    assert session.state.background.mask is not None
    assert session.state.background.edit_mask is not None
    assert session.history.labels()[-1] == "Замена фона"
    assert isinstance(window.current_pixmap, QPixmap)

    window.processing_panel._reset_background()
    assert session.state.background.mask is None
    assert session.state.background.edit_mask is None
    assert window.photo_view.background_mask is None
    assert session.history.labels()[-1] == "Сброс фона"


def test_retouch_liquify_and_auto_skin_share_history(locked_studio):
    window, _source = locked_studio
    session = window.processing_session
    session.add_retouch_stroke(
        RetouchStroke(tool="heal", points=[(120, 100)], radius=10)
    )
    session.add_liquify_stroke(
        LiquifyStroke(tool="push", points=[(100, 100), (120, 100)], radius=30)
    )
    session.toggle_auto_skin(True)

    labels = session.history.labels()
    assert labels[-3:] == [
        "Ретушь: восстановление", "Пластика: сдвиг", "Авторетушь кожи: вкл"
    ]
    assert session.state.auto_skin is True
    assert len(session.state.retouch) == 1
    assert len(session.state.liquify) == 1


def test_save_result_and_protect_original(locked_studio, tmp_path, monkeypatch):
    window, source = locked_studio
    original_bytes = source.read_bytes()

    # Попытка сохранить поверх исходника должна быть заблокирована.
    monkeypatch.setattr(
        "main.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(source), ""),
    )
    warnings = []
    monkeypatch.setattr(
        "main.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args) or QMessageBox.StandardButton.Ok,
    )
    window.save_processed_image("PNG")
    assert source.read_bytes() == original_bytes
    assert warnings

    destination = tmp_path / "result.png"
    monkeypatch.setattr(
        "main.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(destination), ""),
    )
    window.save_processed_image("PNG")
    assert destination.exists()
    assert destination.stat().st_size > 0
    assert not QImage(str(destination)).isNull()
    assert source.read_bytes() == original_bytes


def test_unlock_restores_markup_and_clears_session(locked_studio):
    window, _source = locked_studio
    crop = QRectF(window.photo_view.crop_rect)
    original = window.original_pixmap.copy()
    window.processing_session.begin_adjustment()
    window.processing_session.set_color_param("contrast", 15, live=False)
    window.processing_session.end_adjustment()

    window.unlock_composition()
    assert window.processing_session is None
    assert window.photo_document is None
    assert window.photo_view.composition_locked is False
    assert window.photo_view.crop_rect == crop
    assert window.original_pixmap.toImage() == original.toImage()


def test_undo_redo_restores_background_ui_and_compare(locked_studio):
    window, _source = locked_studio
    window.background_color = QColor(180, 200, 220)
    window.set_background_replacement_color(QColor(10, 20, 30))
    window.remove_background()
    session = window.processing_session
    mask = session.state.background.mask.copy()
    edit = session.state.background.edit_mask.copy()

    window.undo_processing()
    assert window.photo_view.background_mask is None
    assert window.background_mask_edit is None

    window.redo_processing()
    assert np.array_equal(session.state.background.mask, mask)
    assert np.array_equal(session.state.background.edit_mask, edit)
    assert np.array_equal(window.photo_view.background_mask, mask)
    assert window.background_replacement_color.getRgb()[:3] == (10, 20, 30)

    # Сравнение показывает базу обработки, не меняя состояние сессии.
    processed = window.processing_session.render_array()
    window.set_compare_original(True)
    shown = window.photo_view.pixmap.toImage()
    assert shown != window.current_pixmap.toImage()
    assert np.array_equal(window.processing_session.render_array(), processed)
    window.set_compare_original(False)


def test_reset_all_restores_background_controls(locked_studio):
    window, _source = locked_studio
    window.background_color = QColor(180, 200, 220)
    window.set_background_replacement_color(QColor(10, 20, 30))
    window.remove_background()
    window.background_threshold.setValue(77)
    window.background_hue_threshold.setValue(44)

    window.processing_panel._reset_all()
    session = window.processing_session
    assert session.state.is_default()
    assert window.photo_view.background_mask is None
    assert window.background_mask_edit is None
    assert window.background_replacement_color.getRgb()[:3] == (255, 255, 255)
    assert window.background_threshold.value() == 30
    assert window.background_hue_threshold.value() == 100


def test_large_photo_preview_does_not_replace_full_document_layer(studio, tmp_path):
    source = tmp_path / "large.png"
    _make_source(source, width=1600, height=1200)
    studio.load_photo(str(source))
    studio.photo_view.crop_rect = QRectF(50, 30, 1400, 1000)
    studio.lock_composition()
    session = studio.processing_session
    panel = studio.processing_panel
    slider = panel._sliders["brightness"]

    slider.sliderPressed.emit()
    slider.setValue(25)
    # Принудительно вызываем предпросмотр, не дожидаясь таймера.
    panel._render_preview()

    assert session.render_array(max_side=1024).shape == (731, 1024, 4)
    # Полноразмерный результат и документ не подменены уменьшенным кадром.
    assert studio.current_pixmap.width() == 1400
    assert "processed-result" not in {
        layer.layer_id for layer in studio.photo_document.layers
    }

    slider.sliderReleased.emit()
    assert studio.current_pixmap.width() == 1400
    layer = studio.photo_document.get_layer("processed-result")
    assert layer.image.width() == 1400


def test_brush_sliders_update_active_processing_brush(locked_studio):
    window, _source = locked_studio
    panel = window.processing_panel
    panel._tool_buttons["retouch_heal"].click()
    assert window.photo_view.processing_brush_enabled is True
    assert window.photo_view.processing_brush_type == "retouch_heal"

    panel.retouch_size_slider.setValue(77)
    panel.retouch_strength_slider.setValue(80)
    assert window.photo_view.processing_brush_size == 77
    assert abs(window.photo_view.processing_brush_strength - 0.8) < 1e-6

    panel._tool_buttons["liquify_push"].click()
    assert panel._tool_buttons["retouch_heal"].isChecked() is False
    panel.liquify_size_slider.setValue(120)
    panel.liquify_strength_slider.setValue(40)
    assert window.photo_view.processing_brush_type == "liquify_push"
    assert window.photo_view.processing_brush_size == 120
    assert abs(window.photo_view.processing_brush_strength - 0.4) < 1e-6
