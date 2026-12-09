"""Комплексные тесты выбора, перемещения и независимого состояния слоёв.

Покрывает все 10 обязательных сценариев ТЗ и сквозное взаимодействие
механизмов в реальном окне PhotoStudio на едином документе с фоном,
фотографией, маской прозрачности (удаление фона + ручная кисть),
несколькими PNG-слоями одежды с прозрачными областями и проявкой:

 1. выбор одежды по непрозрачному пикселю PNG;
 2. выбор фотографии через прозрачную область PNG;
 3. выбор фона через прозрачную область маски фотографии;
 4. игнорирование скрытого слоя;
 5. перемещение только выбранного слоя;
 6. независимость координат, масштаба и поворота разных слоёв;
 7. сохранение геометрии и выбора слоя после переключения всех 5 разделов;
 8. сохранение геометрии после скрытия и повторного показа слоя;
 9. сохранение геометрии после применения и отмены проявки;
10. неизменность базовых изображений слоёв при трансформации.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import types
import unittest
from typing import Optional
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import numpy as np
    from PySide6.QtCore import QPoint, QPointF, QRectF, QSettings, QSize, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QPoint = QPointF = QRectF = QSettings = QSize = Qt = None
    QColor = QImage = QPainter = QPixmap = QWheelEvent = QTest = QApplication = None
else:
    DEPENDENCY_ERROR = None
    if sys.platform != "win32" and "main" not in sys.modules:
        _orig_thumb = sys.modules.get("thumbnail_provider")
        _thumb_stub = types.ModuleType("thumbnail_provider")
        _thumb_stub.get_thumbnail = lambda *args, **kwargs: None
        sys.modules["thumbnail_provider"] = _thumb_stub
        try:
            import main as studio
        finally:
            if _orig_thumb is None:
                sys.modules.pop("thumbnail_provider", None)
            else:
                sys.modules["thumbnail_provider"] = _orig_thumb
    else:
        import main as studio

    from clothing_catalog import ClothingCatalog
    from layer_interaction import (
        CanvasLayerManipulator,
        document_to_view,
        hit_test_layer,
        layer_quad_in_document,
        view_to_document,
    )
    from markup_view import MarkupView
    from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer
    from processing_controller import ProcessingController, layer_role
    from processing_section import ProcessingSection


_WARP_TEST_CLEANUP = None


def setUpModule():
    global _WARP_TEST_CLEANUP
    if DEPENDENCY_ERROR is None:
        from warp_test_support import install_identity_gegl_if_unavailable
        _WARP_TEST_CLEANUP = install_identity_gegl_if_unavailable()


def tearDownModule():
    if _WARP_TEST_CLEANUP is not None:
        _WARP_TEST_CLEANUP()


ALL_SECTIONS = ("develop", "background", "retouch", "warp", "clothing")


def _ensure_app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_portrait_image(
    width: int = 240,
    height: int = 300,
    bg_color: Optional["QColor"] = None,
    body_color: Optional["QColor"] = None,
):
    """Портрет на однородном фоне: голова и плечи в центре, фон по краям."""
    if bg_color is None:
        bg_color = QColor(235, 240, 245, 255)
    if body_color is None:
        body_color = QColor(195, 130, 105, 255)
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(bg_color)
    painter = QPainter(image)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(body_color)
    painter.drawEllipse(85, 55, 70, 90)
    painter.drawRect(55, 140, 130, 160)
    painter.end()
    return image


def _make_portrait_mask(width: int = 240, height: int = 300):
    """Маска портрета: 255 на фигуре, 0 на удалённом фоне вокруг неё."""
    mask = QImage(width, height, QImage.Format.Format_Grayscale8)
    mask.fill(0)
    painter = QPainter(mask)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255))
    painter.drawEllipse(85, 55, 70, 90)
    painter.drawRect(55, 140, 130, 160)
    painter.end()
    return mask


def _save_collar_suit_png(
    path: str,
    width: int = 240,
    height: int = 300,
    suit_color: Optional["QColor"] = None,
):
    """PNG-костюм с прозрачным верхом, прозрачным V-вырезом на шее и прозрачными полями.

    Непрозрачная ткань: x=[50..190], y=[175..295], КРОМЕ прозрачного выреза
    горловины x=[100..140], y=[175..225]. Всё за пределами — alpha=0.
    """
    if suit_color is None:
        suit_color = QColor(25, 65, 160, 255)
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))
    for y in range(175, 295):
        for x in range(50, 190):
            if 100 <= x < 140 and 175 <= y < 225:
                continue
            img.setPixelColor(x, y, suit_color)
    assert img.save(path, "PNG")
    return img


def _save_badge_png(
    path: str,
    width: int = 240,
    height: int = 300,
    color: Optional["QColor"] = None,
):
    """Второй PNG-слой (значок): непрозрачный квадрат x=[145..180], y=[200..235]."""
    if color is None:
        color = QColor(210, 40, 55, 255)
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))
    for y in range(200, 235):
        for x in range(145, 180):
            img.setPixelColor(x, y, color)
    assert img.save(path, "PNG")
    return img


def _qimage_bytes(img: QImage) -> bytes:
    conv = img.convertToFormat(QImage.Format.Format_ARGB32)
    return bytes(conv.constBits())


def _view_pos(view: MarkupView, doc_x: float, doc_y: float) -> QPoint:
    pt = document_to_view(view.image_rect, view.pixmap.size(), QPointF(doc_x, doc_y))
    assert pt is not None
    return QPoint(int(round(pt.x())), int(round(pt.y())))


def _drag_on_view(view: MarkupView, start_doc: tuple[float, float], end_doc: tuple[float, float]):
    p0 = _view_pos(view, *start_doc)
    p1 = _view_pos(view, *end_doc)
    mid = QPoint((p0.x() + p1.x()) // 2, (p0.y() + p1.y()) // 2)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p0)
    QTest.mouseMove(view, mid)
    QTest.mouseMove(view, p1)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p1)
    QApplication.processEvents()


class CombinedCanvasRig:
    """Реальный Qt-холст MarkupView + ProcessingSection + единый PhotoDocument."""

    def __init__(self, *, with_mask: bool = True):
        self.app = _ensure_app()
        self.tmp = tempfile.TemporaryDirectory()
        self.suit_path = os.path.join(self.tmp.name, "suit.png")
        self.badge_path = os.path.join(self.tmp.name, "badge.png")
        _save_collar_suit_png(self.suit_path)
        _save_badge_png(self.badge_path)

        bg_img = QImage(240, 300, QImage.Format.Format_ARGB32)
        bg_img.fill(QColor(210, 235, 255, 255))
        photo_img = _make_portrait_image(240, 300)
        photo_mask = _make_portrait_mask(240, 300) if with_mask else None

        corner_img = QImage(240, 300, QImage.Format.Format_ARGB32)
        corner_img.fill(QColor(255, 255, 255, 255))
        corner_mask = QImage(240, 300, QImage.Format.Format_Grayscale8)
        corner_mask.fill(0)
        for y in range(250, 300):
            for x in range(190, 240):
                corner_mask.setPixel(x, y, 255)

        self.doc = PhotoDocument(
            original_image=photo_img,
            canvas_size=QSize(240, 300),
            layers=[
                PhotoLayer(
                    bg_img,
                    name="Фон",
                    layer_id="background-fill",
                    metadata={"role": "replaceable-background"},
                ),
                PhotoLayer(
                    photo_img,
                    name="Фотография",
                    layer_id="working-image",
                    mask=photo_mask,
                ),
                PhotoLayer(
                    corner_img,
                    name="Уголок для печати",
                    layer_id="protected-stamp-corner",
                    mask=corner_mask,
                    metadata={"role": "protected-stamp-corner"},
                ),
            ],
        )
        self.catalog = ClothingCatalog(os.path.join(self.tmp.name, "cat"))
        self.controller = ProcessingController()
        self.section = ProcessingSection(self.controller, catalog=self.catalog)
        self.controller.set_document(self.doc)

        suit_item = self.catalog.add_png(self.suit_path, name="Пиджак")
        self.clothing_id = self.section.place_clothing(suit_item["id"])

        self.view = MarkupView()
        self.view.resize(480, 600)
        self.view.set_photo(QPixmap.fromImage(self.controller.current_render()))
        self.view.composition_locked = True
        self.section.preview_ready.connect(
            lambda img: self.view.update_photo_pixels(QPixmap.fromImage(img))
        )
        self.section.clothing_changed.connect(
            lambda: self.view.update_photo_pixels(
                QPixmap.fromImage(self.controller.current_render())
            )
        )
        self.manipulator = CanvasLayerManipulator(self.view, self.controller)
        self.view.layer_overlay_provider = self.manipulator.paint_overlay
        self.view.installEventFilter(self.manipulator)
        self.view.show()
        self.section.show()
        self.app.processEvents()

    def close(self):
        self.view.close()
        self.section.close()
        self.app.processEvents()
        self.tmp.cleanup()


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class MandatoryTenScenariosTests(unittest.TestCase):
    """Проверка всех 10 обязательных кейсов на общем документе с фоном, маской и PNG."""

    def setUp(self):
        self.rig = CombinedCanvasRig(with_mask=True)

    def tearDown(self):
        self.rig.close()

    def test_01_select_clothing_on_opaque_png_pixel(self):
        """Кейс 1: клик по непрозрачной ткани PNG выбирает слой одежды во всех 5 разделах."""
        for sec in ALL_SECTIONS:
            self.rig.controller.set_active_section(sec)
            self.rig.controller.set_active_layer("background-fill")
            QTest.mouseClick(
                self.rig.view,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                _view_pos(self.rig.view, 75, 230),
            )
            self.assertEqual(self.rig.controller.active_layer(), self.rig.clothing_id, sec)
            self.assertEqual(
                self.rig.section.layer_selector.currentData(),
                self.rig.clothing_id,
                sec,
            )

    def test_02_select_photo_through_transparent_png_area(self):
        """Кейс 2: клик в прозрачный вырез воротника внутри границ PNG выбирает фотографию."""
        for sec in ALL_SECTIONS:
            self.rig.controller.set_active_section(sec)
            self.rig.controller.set_active_layer(self.rig.clothing_id)
            QTest.mouseClick(
                self.rig.view,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                _view_pos(self.rig.view, 120, 195),
            )
            self.assertEqual(self.rig.controller.active_layer(), "working-image", sec)
            self.assertEqual(
                self.rig.section.layer_selector.currentData(),
                "working-image",
                sec,
            )

    def test_03_select_background_through_transparent_photo_mask(self):
        """Кейс 3: клик в область удалённого фона фотографии выбирает слой фона."""
        # Точка (210, 275) дополнительно накрыта защищённым уголком печати:
        # защищённый слой обязан игнорироваться, и выбирается Фон.
        for point in ((25, 40), (210, 275)):
            for sec in ALL_SECTIONS:
                self.rig.controller.set_active_section(sec)
                self.rig.controller.set_active_layer(self.rig.clothing_id)
                QTest.mouseClick(
                    self.rig.view,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                    _view_pos(self.rig.view, *point),
                )
                self.assertEqual(
                    self.rig.controller.active_layer(),
                    "background-fill",
                    f"{sec} @ {point}",
                )

    def test_04_ignore_hidden_layer_on_hit_test_and_mouse_click(self):
        """Кейс 4: скрытый слой игнорируется при авто-выборе мышью."""
        self.assertEqual(hit_test_layer(self.rig.doc, 75, 230), self.rig.clothing_id)

        self.rig.controller.set_active_layer(self.rig.clothing_id)
        self.rig.section.layer_visible_checkbox.setChecked(False)
        self.assertFalse(self.rig.doc.get_layer(self.rig.clothing_id).visible)

        QTest.mouseClick(
            self.rig.view,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            _view_pos(self.rig.view, 75, 230),
        )
        self.assertEqual(self.rig.controller.active_layer(), "working-image")

        self.rig.section.layer_visible_checkbox.setChecked(False)
        self.assertFalse(self.rig.doc.get_layer("working-image").visible)
        QTest.mouseClick(
            self.rig.view,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            _view_pos(self.rig.view, 75, 230),
        )
        self.assertEqual(self.rig.controller.active_layer(), "background-fill")

    def test_05_mouse_drag_moves_only_selected_layer_in_all_five_sections(self):
        """Кейс 5: перетаскивание мышью двигает ТОЛЬКО выбранный слой во всех 5 разделах."""
        expected_dx = 0.0
        expected_dy = 0.0
        cur_x, cur_y = 75.0, 230.0
        for sec in ALL_SECTIONS:
            self.rig.controller.set_active_section(sec)
            _drag_on_view(self.rig.view, (cur_x, cur_y), (cur_x + 6.0, cur_y - 4.0))
            cur_x += 6.0
            cur_y -= 4.0
            expected_dx += 6.0
            expected_dy -= 4.0
            self.assertEqual(self.rig.controller.active_layer(), self.rig.clothing_id, sec)
            cloth_geom = self.rig.controller.layer_geometry(self.rig.clothing_id)
            photo_geom = self.rig.controller.layer_geometry("working-image")
            bg_geom = self.rig.controller.layer_geometry("background-fill")
            self.assertAlmostEqual(cloth_geom["dx"], expected_dx, places=1, msg=sec)
            self.assertAlmostEqual(cloth_geom["dy"], expected_dy, places=1, msg=sec)
            self.assertEqual(photo_geom, {"dx": 0.0, "dy": 0.0, "scale": 1.0, "rotation": 0.0})
            self.assertEqual(bg_geom, {"dx": 0.0, "dy": 0.0, "scale": 1.0, "rotation": 0.0})

        _drag_on_view(self.rig.view, (120.0, 95.0), (138.0, 105.0))
        self.assertEqual(self.rig.controller.active_layer(), "working-image")
        cloth_geom_after = self.rig.controller.layer_geometry(self.rig.clothing_id)
        photo_geom_after = self.rig.controller.layer_geometry("working-image")
        self.assertAlmostEqual(cloth_geom_after["dx"], expected_dx, places=1)
        self.assertAlmostEqual(cloth_geom_after["dy"], expected_dy, places=1)
        self.assertAlmostEqual(photo_geom_after["dx"], 18.0, places=1)
        self.assertAlmostEqual(photo_geom_after["dy"], 10.0, places=1)

    def test_06_independent_coordinates_scale_and_rotation_per_layer(self):
        """Кейс 6: координаты, масштаб и угол каждого слоя полностью независимы."""
        badge_item = self.rig.catalog.add_png(self.rig.badge_path, name="Значок")
        badge_id = self.rig.section.place_clothing(badge_item["id"])

        self.rig.controller.set_geometry(
            dx=22.0, dy=-14.0, scale=1.25, rotation=8.0, layer_id=self.rig.clothing_id
        )
        self.rig.controller.set_geometry(
            dx=-11.0, dy=9.0, scale=0.92, rotation=-4.5, layer_id="working-image"
        )
        self.rig.controller.set_geometry(
            dx=5.0, dy=17.0, scale=1.4, rotation=-15.0, layer_id=badge_id
        )
        self.rig.controller.set_geometry(
            dx=3.0, dy=-3.0, scale=1.1, rotation=0.0, layer_id="background-fill"
        )

        self.assertEqual(
            self.rig.controller.layer_geometry(self.rig.clothing_id),
            {"dx": 22.0, "dy": -14.0, "scale": 1.25, "rotation": 8.0},
        )
        self.assertEqual(
            self.rig.controller.layer_geometry("working-image"),
            {"dx": -11.0, "dy": 9.0, "scale": 0.92, "rotation": -4.5},
        )
        self.assertEqual(
            self.rig.controller.layer_geometry(badge_id),
            {"dx": 5.0, "dy": 17.0, "scale": 1.4, "rotation": -15.0},
        )
        self.assertEqual(
            self.rig.controller.layer_geometry("background-fill"),
            {"dx": 3.0, "dy": -3.0, "scale": 1.1, "rotation": 0.0},
        )

        quad = layer_quad_in_document(
            self.rig.doc.get_layer(badge_id), self.rig.doc.canvas_size
        )
        center_x = sum(p.x() for p in quad) / 4.0
        center_y = sum(p.y() for p in quad) / 4.0
        self.assertEqual(hit_test_layer(self.rig.doc, center_x, center_y), badge_id)

    def test_07_geometry_and_selection_preserved_across_all_section_switches(self):
        """Кейс 7: переключение между всеми 5 разделами не меняет активный слой и геометрию."""
        self.rig.controller.set_active_layer(self.rig.clothing_id)
        self.rig.controller.set_geometry(dx=19.5, dy=-12.5, scale=1.18, rotation=6.0)
        self.rig.controller.set_active_layer("working-image")
        self.rig.controller.set_geometry(dx=-8.0, dy=11.0, scale=1.05, rotation=-2.0)
        self.rig.controller.set_active_layer(self.rig.clothing_id)

        expected_ids = ["background-fill", "working-image", self.rig.clothing_id]
        for idx, sec in enumerate(ALL_SECTIONS):
            self.rig.section.tabs.setCurrentIndex(idx)
            self.rig.app.processEvents()
            self.assertEqual(self.rig.controller.active_section(), sec)
            combo_ids = [
                self.rig.section.layer_selector.itemData(i)
                for i in range(self.rig.section.layer_selector.count())
            ]
            self.assertEqual(combo_ids, expected_ids, sec)
            self.assertEqual(self.rig.controller.active_layer(), self.rig.clothing_id, sec)
            self.assertEqual(
                self.rig.section.layer_selector.currentData(),
                self.rig.clothing_id,
                sec,
            )
            self.assertEqual(
                self.rig.controller.layer_geometry(self.rig.clothing_id),
                {"dx": 19.5, "dy": -12.5, "scale": 1.18, "rotation": 6.0},
            )
            self.assertEqual(
                self.rig.controller.layer_geometry("working-image"),
                {"dx": -8.0, "dy": 11.0, "scale": 1.05, "rotation": -2.0},
            )

    def test_08_geometry_preserved_after_hide_and_show_layer(self):
        """Кейс 8: скрытие и повторный показ слоя сохраняют его позицию, масштаб, угол и пиксели."""
        self.rig.controller.set_active_layer(self.rig.clothing_id)
        _drag_on_view(self.rig.view, (75.0, 230.0), (105.0, 210.0))
        self.rig.controller.set_geometry(scale=1.22, rotation=-7.5)
        before_geom = dict(self.rig.controller.layer_geometry(self.rig.clothing_id))
        before_render = _qimage_bytes(self.rig.controller.current_render())

        self.rig.section.layer_visible_checkbox.setChecked(False)
        hidden_render = _qimage_bytes(self.rig.controller.current_render())
        self.assertNotEqual(before_render, hidden_render)
        self.assertEqual(
            self.rig.controller.layer_geometry(self.rig.clothing_id),
            before_geom,
        )

        self.rig.section.layer_visible_checkbox.setChecked(True)
        restored_render = _qimage_bytes(self.rig.controller.current_render())
        self.assertEqual(
            self.rig.controller.layer_geometry(self.rig.clothing_id),
            before_geom,
        )
        self.assertEqual(before_render, restored_render)

    def test_09_geometry_preserved_after_develop_accept_and_cancel(self):
        """Кейс 9: ни Применить, ни Отменить предпросмотр проявки не сбрасывают геометрию слоёв."""
        _drag_on_view(self.rig.view, (75.0, 230.0), (99.0, 214.0))
        self.rig.controller.set_geometry(scale=1.15, rotation=5.0, layer_id=self.rig.clothing_id)
        _drag_on_view(self.rig.view, (120.0, 95.0), (108.0, 103.0))

        expected_cloth_geom = dict(self.rig.controller.layer_geometry(self.rig.clothing_id))
        expected_photo_geom = dict(self.rig.controller.layer_geometry("working-image"))

        self.rig.controller.set_active_section("develop")
        self.rig.controller.set_active_layer("working-image")
        self.rig.section._develop_controls["exposure"][0].setValue(35)
        self.rig.section._develop_controls["contrast"][0].setValue(20)
        self.rig.section.accept_button.click()
        self.assertEqual(
            self.rig.controller.layer_geometry(self.rig.clothing_id),
            expected_cloth_geom,
        )
        self.assertEqual(
            self.rig.controller.layer_geometry("working-image"),
            expected_photo_geom,
        )
        self.assertEqual(
            self.rig.controller.pending_recipe("working-image")["develop"]["exposure"], 35
        )

        # Открываем новый предпросмотр проявки, параллельно двигаем одежду,
        # затем нажимаем «Отменить»: откатываются ТОЛЬКО непринятые ползунки проявки!
        self.rig.section._develop_controls["exposure"][0].setValue(-60)
        self.rig.controller.move_layer_by(10.0, -5.0, layer_id=self.rig.clothing_id)
        expected_cloth_geom["dx"] += 10.0
        expected_cloth_geom["dy"] -= 5.0

        self.rig.section.cancel_button.click()
        self.assertEqual(
            self.rig.controller.pending_recipe("working-image")["develop"]["exposure"], 35
        )
        self.assertEqual(
            self.rig.controller.layer_geometry(self.rig.clothing_id),
            expected_cloth_geom,
        )
        self.assertEqual(
            self.rig.controller.layer_geometry("working-image"),
            expected_photo_geom,
        )

    def test_10_base_layer_images_immutable_under_transforms_and_edits(self):
        """Кейс 10: базовые изображения слоёв и исходник документа неизменны."""
        orig_doc_bytes = _qimage_bytes(self.rig.doc.original_image)
        orig_bg_bytes = _qimage_bytes(self.rig.doc.get_layer("background-fill").image)
        orig_photo_bytes = _qimage_bytes(self.rig.doc.get_layer("working-image").image)
        orig_cloth_bytes = _qimage_bytes(self.rig.doc.get_layer(self.rig.clothing_id).image)

        self.rig.controller.set_geometry(
            dx=30.0, dy=-25.0, scale=1.35, rotation=17.0, layer_id=self.rig.clothing_id
        )
        self.rig.controller.set_geometry(
            dx=-15.0, dy=20.0, scale=0.88, rotation=-9.0, layer_id="working-image"
        )
        self.rig.controller.set_active_layer("working-image")
        self.rig.controller.set_develop_param("exposure", 45)
        self.rig.controller.add_warp_stroke(120.0, 100.0, 132.0, 104.0, 35.0, 0.6)
        self.rig.controller.add_retouch_stroke(115.0, 90.0, 20.0, 0.7)
        self.rig.controller.accept()
        _ = CompositeRenderer().render(self.rig.doc)

        self.assertEqual(_qimage_bytes(self.rig.doc.original_image), orig_doc_bytes)
        self.assertEqual(_qimage_bytes(self.rig.doc.get_layer("background-fill").image), orig_bg_bytes)
        self.assertEqual(_qimage_bytes(self.rig.doc.get_layer("working-image").image), orig_photo_bytes)
        self.assertEqual(_qimage_bytes(self.rig.doc.get_layer(self.rig.clothing_id).image), orig_cloth_bytes)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class UnifiedPanelHandlesAndFullWindowWorkflowTests(unittest.TestCase):
    """Проверка совместимости инструментов, зума/ручек и полного окна PhotoStudio."""

    def test_unified_layer_list_and_incompatibility_feedback_across_sections(self):
        rig = CombinedCanvasRig(with_mask=True)
        try:
            rig.controller.set_active_layer("background-fill")
            bg_layer = rig.doc.get_layer("background-fill")
            # Проявка применима к фону; ретушь/пластика — нет.
            for sec in ("develop", "retouch", "warp"):
                rig.controller.set_active_section(sec)
                self.assertEqual(rig.controller.active_layer(), "background-fill")
                applies = sec == "develop"
                self.assertEqual(
                    rig.section.registry.is_compatible(sec, bg_layer), applies)
                if applies:
                    self.assertTrue(rig.section._develop_controls["exposure"][0].isEnabled())
                    self.assertFalse(rig.section.layer_hint.isVisible())
                else:
                    self.assertIn("Фон", rig.section.layer_hint.text())
                    if sec == "retouch":
                        self.assertFalse(rig.section.retouch_brush_button.isEnabled())
                    else:
                        self.assertFalse(rig.section.warp_brush_button.isEnabled())

            # Раздел «Фон» правит маску фотографии, а не готовый слой фона.
            rig.controller.set_active_section("background")
            self.assertFalse(rig.section.registry.is_compatible("background", bg_layer))
            self.assertIn("фотографии", rig.section.layer_hint.text())
            rig.controller.set_active_layer("working-image")
            self.assertTrue(rig.section.registry.is_compatible(
                "background", rig.doc.get_layer("working-image")))
            rig.controller.set_active_layer("background-fill")

            rig.controller.set_active_section("clothing")
            rig.controller.set_active_layer("working-image")
            self.assertFalse(rig.section.delete_button.isEnabled())
            self.assertFalse(rig.section.replace_button.isEnabled())
            self.assertTrue(rig.section.add_png_button.isEnabled())
        finally:
            rig.close()

    def test_zoom_pan_and_transformed_hit_test_and_canvas_handles(self):
        rig = CombinedCanvasRig(with_mask=True)
        try:
            rig.view._auto_fit = False
            rig.view.zoom = 1.65
            rig.view.pan_offset = QPointF(28.0, -34.0)
            rig.view._update_image_geometry()

            doc_pt = QPointF(92.5, 221.25)
            v_pt = document_to_view(rig.view.image_rect, rig.view.pixmap.size(), doc_pt)
            back_pt = view_to_document(rig.view.image_rect, rig.view.pixmap.size(), v_pt)
            self.assertAlmostEqual(back_pt.x(), doc_pt.x(), places=4)
            self.assertAlmostEqual(back_pt.y(), doc_pt.y(), places=4)

            # Перемещаем одежду при zoom=1.65: смещение в координатах документа точное!
            _drag_on_view(rig.view, (75.0, 230.0), (95.0, 215.0))
            geom = rig.controller.layer_geometry(rig.clothing_id)
            self.assertAlmostEqual(geom["dx"], 20.0, delta=0.5)
            self.assertAlmostEqual(geom["dy"], -15.0, delta=0.5)

            # Обычное колесо мыши без модификаторов НЕ меняет масштаб слоя!
            center_view = document_to_view(
                rig.view.image_rect, rig.view.pixmap.size(), QPointF(120.0, 220.0)
            )
            plain_wheel = QWheelEvent(
                center_view,
                rig.view.mapToGlobal(center_view.toPoint()),
                QPoint(0, 0),
                QPoint(0, 120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(rig.view, plain_wheel)
            self.assertAlmostEqual(rig.controller.layer_geometry(rig.clothing_id)["scale"], 1.0)

            # Alt + колесо масштабирует только выбранный слой.
            alt_wheel = QWheelEvent(
                center_view,
                rig.view.mapToGlobal(center_view.toPoint()),
                QPoint(0, 0),
                QPoint(0, 120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.AltModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(rig.view, alt_wheel)
            scaled_after_wheel = rig.controller.layer_geometry(rig.clothing_id)["scale"]
            self.assertGreater(scaled_after_wheel, 1.02)
            self.assertAlmostEqual(rig.controller.layer_geometry("working-image")["scale"], 1.0)

            # Alt + Shift + колесо поворачивает только выбранный слой.
            alt_shift_wheel = QWheelEvent(
                center_view,
                rig.view.mapToGlobal(center_view.toPoint()),
                QPoint(0, 0),
                QPoint(0, 120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(rig.view, alt_shift_wheel)
            self.assertNotAlmostEqual(
                rig.controller.layer_geometry(rig.clothing_id)["rotation"], 0.0
            )
            self.assertAlmostEqual(rig.controller.layer_geometry("working-image")["rotation"], 0.0)

            # Масштабирование за угловой маркер рамки выбранного слоя на холсте.
            rig.controller.reset_geometry(rig.clothing_id)
            quad_doc = layer_quad_in_document(
                rig.doc.get_layer(rig.clothing_id), rig.doc.canvas_size
            )
            br_view = document_to_view(
                rig.view.image_rect, rig.view.pixmap.size(), quad_doc[2]
            )
            p_start = QPoint(int(round(br_view.x())), int(round(br_view.y())))
            p_end = QPoint(p_start.x() + 45, p_start.y() + 45)
            QTest.mousePress(rig.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p_start)
            QTest.mouseMove(rig.view, p_end)
            QTest.mouseRelease(rig.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p_end)
            self.assertGreater(rig.controller.layer_geometry(rig.clothing_id)["scale"], 1.1)

            # Поворот за верхний круглый маркер выбранного слоя на холсте.
            handles = rig.manipulator.active_layer_handles_in_view()
            self.assertIsNotNone(handles)
            _, _, rot_pt = handles
            r_start = QPoint(int(round(rot_pt.x())), int(round(rot_pt.y())))
            r_end = QPoint(r_start.x() + 40, r_start.y() + 10)
            QTest.mousePress(rig.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, r_start)
            QTest.mouseMove(rig.view, r_end)
            QTest.mouseRelease(rig.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, r_end)
            self.assertGreater(
                abs(rig.controller.layer_geometry(rig.clothing_id)["rotation"]), 3.0
            )

            grabbed = rig.view.grab()
            self.assertFalse(grabbed.isNull())
        finally:
            rig.close()

    def test_warp_and_retouch_brush_toggles_coexist_with_layer_dragging(self):
        """Кисти пластики и ретуши выключены по умолчанию (мышь двигает слой),
        включаются явно кнопкой и сбрасываются при смене вкладки.
        """
        app = _ensure_app()
        tmp = tempfile.TemporaryDirectory()
        window = None
        try:
            photo_path = os.path.join(tmp.name, "portrait.png")
            portrait = _make_portrait_image(240, 300)
            self.assertTrue(portrait.save(photo_path, "PNG"))

            settings = QSettings(
                os.path.join(tmp.name, "settings.ini"),
                QSettings.Format.IniFormat,
            )
            with patch.dict(
                os.environ, {"APPDATA": tmp.name, "LOCALAPPDATA": tmp.name}
            ), patch.object(studio, "QSettings", return_value=settings):
                window = studio.PhotoStudio()
            window.resize(1200, 780)
            window.show()
            app.processEvents()
            window.load_photo(photo_path)
            window.photo_view.crop_rect = QRectF(0, 0, 240, 300)
            window.lock_composition()
            app.processEvents()

            # Вкладка «Пластика»: по умолчанию кисть выключена -> мышь двигает слой!
            window.processing_section.tabs.setCurrentIndex(3)
            app.processEvents()
            self.assertFalse(window.processing_section.warp_brush_button.isChecked())
            _drag_on_view(window.photo_view, (120.0, 120.0), (130.0, 125.0))
            geom_before_brush = dict(
                window.processing_controller.layer_geometry("working-image")
            )
            self.assertAlmostEqual(geom_before_brush["dx"], 10.0, delta=0.8)

            # Включаем кисть пластики -> перетаскивание создаёт штрих пластики,
            # не меняя dx/dy, и фиксирует мазок отдельной записью истории (Этап 1).
            window.processing_section.warp_brush_button.click()
            self.assertTrue(window.processing_section.warp_brush_button.isChecked())
            _drag_on_view(window.photo_view, (120.0, 120.0), (135.0, 128.0))
            self.assertEqual(
                window.processing_controller.layer_geometry("working-image"),
                geom_before_brush,
            )
            controller = window.processing_controller
            from layer_recipe import RECIPE_KEY

            def warp_strokes():
                recipe = controller.document().get_layer(
                    "working-image").metadata.get(RECIPE_KEY)
                return [] if recipe is None else recipe["warp"]["strokes"]

            strokes = warp_strokes()
            self.assertGreaterEqual(len(strokes), 1)
            # После отпускания кнопки мазок закоммичен, pending пуст.
            self.assertFalse(controller.has_pending("working-image"))
            self.assertEqual(controller.history().labels()[-1], "Пластика")

            # Alt разворачивает направление деформации, не меняя основной режим.
            before_alt = len(warp_strokes())
            alt_start = _view_pos(window.photo_view, 145.0, 135.0)
            alt_end = _view_pos(window.photo_view, 155.0, 140.0)
            QTest.mousePress(
                window.photo_view, Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.AltModifier, alt_start
            )
            QTest.mouseRelease(
                window.photo_view, Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.AltModifier, alt_end
            )
            strokes = warp_strokes()
            self.assertTrue(
                any(stroke["strength"] < 0
                    for stroke in strokes[before_alt:])
            )
            self.assertFalse(controller.has_pending("working-image"))
            self.assertEqual(controller.history().labels()[-1], "Пластика")

            # Переключаемся на «Ретушь» -> кисть пластики выключилась, кисть ретуши тоже выключена.
            window.processing_section.tabs.setCurrentIndex(2)
            app.processEvents()
            self.assertFalse(window.processing_section.warp_brush_button.isChecked())
            self.assertFalse(window.processing_section.retouch_brush_button.isChecked())

            # Включаем кисть ретуши -> создаётся штрих ретуши без сдвига слоя.
            window.processing_section.retouch_brush_button.click()
            self.assertTrue(window.processing_section.retouch_brush_button.isChecked())
            _drag_on_view(window.photo_view, (120.0, 100.0), (128.0, 104.0))
            self.assertEqual(
                window.processing_controller.layer_geometry("working-image"),
                geom_before_brush,
            )
            pending = window.processing_controller.pending_recipe("working-image")
            self.assertGreaterEqual(len(pending["retouch"]["strokes"]), 1)
        finally:
            if window is not None:
                window.background_border_preview_timer.stop()
                window.photo_document = None
                window.processing_controller.set_document(None)
                window.close()
                window.deleteLater()
                app.processEvents()
            tmp.cleanup()

    def test_end_to_end_real_photostudio_window_multi_mechanism_scenario(self):
        """Полный сквозной сценарий в реальном главном окне PhotoStudio:
        обычное фото -> фиксация композиции -> одежда PNG -> удаление фона ->
        доработка маски кистью -> выбор/перемещение слоёв мышью во всех 5 разделах ->
        скрытие/показ -> проявка Применить и Отменить -> смена цвета фона -> экспорт PNG.
        """
        app = _ensure_app()
        tmp = tempfile.TemporaryDirectory()
        window = None
        try:
            photo_path = os.path.join(tmp.name, "portrait.png")
            suit_path = os.path.join(tmp.name, "suit.png")
            export_path = os.path.join(tmp.name, "exported_final.png")

            portrait = _make_portrait_image(
                240, 300,
                bg_color=QColor(240, 240, 240, 255),
                body_color=QColor(195, 130, 105, 255),
            )
            self.assertTrue(portrait.save(photo_path, "PNG"))
            _save_collar_suit_png(suit_path)

            settings = QSettings(
                os.path.join(tmp.name, "settings.ini"),
                QSettings.Format.IniFormat,
            )
            with patch.dict(
                os.environ, {"APPDATA": tmp.name, "LOCALAPPDATA": tmp.name}
            ), patch.object(studio, "QSettings", return_value=settings):
                window = studio.PhotoStudio()
            window.clothing_catalog = ClothingCatalog(
                os.path.join(tmp.name, "win_catalog")
            )
            window.processing_section.set_catalog(window.clothing_catalog)
            window.resize(1280, 820)
            window.show()
            app.processEvents()

            # 1. Загружаем портрет (сразу открывается «Обработка») и фиксируем композицию на весь холст 240x300.
            window.load_photo(photo_path)
            self.assertTrue(window.mode_actions["processing"].isChecked())
            window.photo_view.crop_rect = QRectF(0, 0, 240, 300)
            window.lock_composition()
            app.processEvents()
            self.assertIsNotNone(window.photo_document)
            self.assertTrue(window.photo_view.composition_locked)
            self.assertTrue(window.mode_actions["markup"].isChecked())

            # 2. Сценарий ДО удаления фона: добавляем PNG-одежду.
            suit_item = window.clothing_catalog.add_png(suit_path, name="Деловой пиджак")
            clothing_id = window.processing_section.place_clothing(suit_item["id"])
            app.processEvents()

            QTest.mouseClick(
                window.photo_view,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                _view_pos(window.photo_view, 25, 40),
            )
            self.assertEqual(window.processing_controller.active_layer(), "working-image")

            QTest.mouseClick(
                window.photo_view,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                _view_pos(window.photo_view, 75, 230),
            )
            self.assertEqual(window.processing_controller.active_layer(), clothing_id)

            # 3. Автоматическое удаление однородного фона фотографии + голубой фон.
            window.processing_section.tabs.setCurrentIndex(1)  # вкладка «Фон»
            app.processEvents()
            window.background_color = QColor(240, 240, 240)
            window.background_threshold.setValue(25)
            window.set_background_replacement_color(QColor(170, 215, 255))
            window.remove_background()
            app.processEvents()

            # Дорабатываем маску ручной кистью фона («Стереть» в точке (70, 155)).
            window.background_brush_softness_slider.setValue(0)
            window.background_brush_size_slider.setValue(24)
            window.set_background_brush_type("erase", True)
            self.assertTrue(window.photo_view.background_brush_enabled)
            p_erase = _view_pos(window.photo_view, 70, 155)
            QTest.mousePress(window.photo_view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p_erase)
            QTest.mouseRelease(window.photo_view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p_erase)
            deadline = time.monotonic() + 5.0
            while window._brush_work_pending() and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertFalse(window._brush_work_pending())
            self.assertEqual(int(window.background_mask_edit[155, 70]), 0)

            # Переключение со вкладки «Фон» на «Проявка» выключает кисть фона.
            window.processing_section.tabs.setCurrentIndex(0)
            app.processEvents()
            self.assertFalse(window.photo_view.background_brush_enabled)

            for bg_pt in ((25, 40), (70, 155)):
                QTest.mouseClick(
                    window.photo_view,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                    _view_pos(window.photo_view, *bg_pt),
                )
                self.assertEqual(window.processing_controller.active_layer(), "background-fill")

            QTest.mouseClick(
                window.photo_view,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                _view_pos(window.photo_view, 120, 195),
            )
            self.assertEqual(window.processing_controller.active_layer(), "working-image")

            QTest.mouseClick(
                window.photo_view,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                _view_pos(window.photo_view, 75, 230),
            )
            self.assertEqual(window.processing_controller.active_layer(), clothing_id)

            # 4. Двигаем одежду мышью во вкладке «Одежда» и во вкладке «Пластика».
            window.processing_section.tabs.setCurrentIndex(4)  # «Одежда»
            _drag_on_view(window.photo_view, (75.0, 230.0), (90.0, 220.0))
            window.processing_section.tabs.setCurrentIndex(3)  # «Пластика»
            self.assertFalse(window.processing_section.warp_brush_button.isChecked())
            _drag_on_view(window.photo_view, (90.0, 220.0), (102.0, 212.0))

            cloth_geom = window.processing_controller.layer_geometry(clothing_id)
            self.assertAlmostEqual(cloth_geom["dx"], 27.0, delta=0.8)
            self.assertAlmostEqual(cloth_geom["dy"], -18.0, delta=0.8)
            self.assertEqual(
                window.processing_controller.layer_geometry("working-image"),
                {"dx": 0.0, "dy": 0.0, "scale": 1.0, "rotation": 0.0},
            )

            # 5. Двигаем фотографию на +20 px: её маска сдвигается вместе с ней!
            _drag_on_view(window.photo_view, (120.0, 95.0), (140.0, 95.0))
            self.assertEqual(window.processing_controller.active_layer(), "working-image")
            photo_geom = window.processing_controller.layer_geometry("working-image")
            self.assertAlmostEqual(photo_geom["dx"], 20.0, delta=0.8)
            self.assertEqual(hit_test_layer(window.photo_document, 92, 95), "background-fill")
            self.assertEqual(hit_test_layer(window.photo_document, 165, 95), "working-image")

            # 6. Проявка фотографии: Применить, затем новый предпросмотр -> Отменить.
            window.processing_section.tabs.setCurrentIndex(0)  # «Проявка»
            window.processing_section._develop_controls["exposure"][0].setValue(30)
            window.processing_section.accept_button.click()
            window.processing_section._develop_controls["contrast"][0].setValue(-55)
            window.processing_section.cancel_button.click()
            app.processEvents()

            self.assertAlmostEqual(
                window.processing_controller.layer_geometry(clothing_id)["dx"], 27.0, delta=0.8
            )
            self.assertAlmostEqual(
                window.processing_controller.layer_geometry("working-image")["dx"], 20.0, delta=0.8
            )
            self.assertEqual(
                window.processing_controller.pending_recipe("working-image")["develop"]["exposure"], 30
            )
            self.assertEqual(
                window.processing_controller.pending_recipe("working-image")["develop"]["contrast"], 0
            )

            # 7. Смена цвета фона после всех трансформаций сохраняет одежду, сдвиг фото и проявку!
            new_bg = QColor(220, 245, 225)
            window.set_background_replacement_color(new_bg)
            app.processEvents()
            self.assertAlmostEqual(
                window.processing_controller.layer_geometry(clothing_id)["dx"], 27.0, delta=0.8
            )
            self.assertAlmostEqual(
                window.processing_controller.layer_geometry("working-image")["dx"], 20.0, delta=0.8
            )
            rendered = window.photo_view.pixmap.toImage()
            self.assertEqual(rendered.pixelColor(20, 20).rgb(), new_bg.rgb())
            suit_px = rendered.pixelColor(102, 232)
            self.assertGreater(suit_px.blue(), suit_px.red() + 80)

            # 8. Экспорт готовой композиции в PNG.
            with patch.object(
                studio.ExportOptionsDialog,
                "exec",
                return_value=studio.QDialog.DialogCode.Accepted,
            ), patch.object(
                studio.QFileDialog,
                "getSaveFileName",
                return_value=(export_path, studio.EXPORT_PNG_FILTER),
            ):
                window.export_composition()
            self.assertTrue(os.path.isfile(export_path))
            exported = QImage(export_path)
            self.assertFalse(exported.isNull())
            self.assertFalse(window._has_unsaved_processing())
        finally:
            if window is not None:
                window.background_border_preview_timer.stop()
                window.photo_document = None
                window.processing_controller.set_document(None)
                window.close()
                window.deleteLater()
                app.processEvents()
            tmp.cleanup()


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class EraserAndStrokeRoutingTests(unittest.TestCase):
    """Регрессия: eraser_brush рисует маску слоя, а не перетаскивает слой."""

    def _open_locked_window(self, tmp):
        app = _ensure_app()
        photo_path = os.path.join(tmp.name, "portrait.png")
        portrait = _make_portrait_image(240, 300)
        self.assertTrue(portrait.save(photo_path, "PNG"))
        settings = QSettings(
            os.path.join(tmp.name, "settings.ini"),
            QSettings.Format.IniFormat,
        )
        with patch.dict(
            os.environ, {"APPDATA": tmp.name, "LOCALAPPDATA": tmp.name}
        ), patch.object(studio, "QSettings", return_value=settings):
            window = studio.PhotoStudio()
        window.recovery_dir = studio.Path(tmp.name) / "recovery"
        window.resize(1200, 780)
        window.show()
        app.processEvents()
        window.load_photo(photo_path)
        window.photo_view.crop_rect = QRectF(0, 0, 240, 300)
        window.lock_composition()
        app.processEvents()
        return app, window

    def test_eraser_brush_erases_mask_without_moving_photo_layer(self):
        tmp = tempfile.TemporaryDirectory()
        window = None
        try:
            app, window = self._open_locked_window(tmp)
            ctrl = window.processing_controller
            sec = window.processing_section
            sec.tabs.setCurrentIndex(5)  # Резинка
            app.processEvents()
            self.assertEqual(ctrl.active_section(), "eraser")
            self.assertFalse(sec.eraser_brush_button.isChecked())

            # Пока резинка выключена, перетаскивание двигает слой.
            _drag_on_view(window.photo_view, (120.0, 140.0), (134.0, 148.0))
            moved = dict(ctrl.layer_geometry("working-image"))
            self.assertAlmostEqual(moved["dx"], 14.0, delta=0.8)
            self.assertEqual(ctrl.layer_alpha_at("working-image", 125, 144), 255)

            # Включаем eraser_brush: _is_stroke_tool_enabled -> True, слой не двигается.
            sec.eraser_brush_button.click()
            app.processEvents()
            self.assertTrue(sec.eraser_brush_button.isChecked())
            self.assertEqual(ctrl.active_tool(), "eraser_brush")
            self.assertTrue(window.layer_manipulator._is_stroke_tool_enabled())
            self.assertTrue(window.layer_manipulator._is_brush_active())

            _drag_on_view(window.photo_view, (110.0, 140.0), (135.0, 140.0))
            self.assertEqual(ctrl.layer_geometry("working-image"), moved)
            self.assertEqual(ctrl.layer_alpha_at("working-image", 122, 140), 0)
            self.assertEqual(ctrl.history().labels()[-1], "Резинка")

            # Отмена восстанавливает альфу слоя, не трогая геометрию.
            self.assertTrue(ctrl.undo())
            self.assertEqual(ctrl.layer_alpha_at("working-image", 122, 140), 255)
            self.assertEqual(ctrl.layer_geometry("working-image"), moved)
        finally:
            if window is not None:
                window.background_border_preview_timer.stop()
                window.photo_document = None
                window.processing_controller.set_document(None)
                window.close()
                window.deleteLater()
                _ensure_app().processEvents()
            tmp.cleanup()

    def test_eraser_brush_works_on_background_and_clothing_while_warp_retouch_respect_matrix(self):
        tmp = tempfile.TemporaryDirectory()
        window = None
        try:
            app, window = self._open_locked_window(tmp)
            ctrl = window.processing_controller
            sec = window.processing_section

            suit_path = os.path.join(tmp.name, "suit.png")
            _save_collar_suit_png(suit_path)
            suit_item = window.clothing_catalog.add_png(suit_path, name="Пиджак")
            clothing_id = sec.place_clothing(suit_item["id"])
            app.processEvents()

            # 1. На слое «Фон» резинка работает и не двигает слой; пластика/ретушь на фоне выключены.
            ctrl.set_active_layer("background-fill")
            ctrl.set_active_section("warp")
            ctrl.set_active_tool("warp_brush")
            self.assertFalse(window.layer_manipulator._is_stroke_tool_enabled())
            ctrl.set_active_section("retouch")
            ctrl.set_active_tool("smooth_brush")
            self.assertFalse(window.layer_manipulator._is_stroke_tool_enabled())

            sec.tabs.setCurrentIndex(5)  # Резинка
            app.processEvents()
            sec.eraser_brush_button.click()
            app.processEvents()
            self.assertTrue(window.layer_manipulator._is_stroke_tool_enabled())
            bg_geom_before = dict(ctrl.layer_geometry("background-fill"))
            _drag_on_view(window.photo_view, (25.0, 30.0), (45.0, 30.0))
            self.assertEqual(ctrl.layer_geometry("background-fill"), bg_geom_before)
            self.assertEqual(ctrl.layer_alpha_at("background-fill", 35, 30), 0)

            # 2. На слое «Одежда» резинка тоже стирает альфу, не сдвигая одежду.
            ctrl.set_active_layer(clothing_id)
            app.processEvents()
            self.assertTrue(window.layer_manipulator._is_stroke_tool_enabled())
            cloth_geom_before = dict(ctrl.layer_geometry(clothing_id))
            _drag_on_view(window.photo_view, (70.0, 220.0), (95.0, 220.0))
            self.assertEqual(ctrl.layer_geometry(clothing_id), cloth_geom_before)
            self.assertEqual(ctrl.layer_alpha_at(clothing_id, 82, 220), 0)

            # 3. Защищённый слой или устаревший layer_id не вызывают KeyError и не включают кисть.
            ctrl._active_layer = "protected-stamp-corner"
            self.assertFalse(window.layer_manipulator._is_stroke_tool_enabled())
            ctrl._active_layer = "missing-layer-id"
            self.assertFalse(window.layer_manipulator._is_stroke_tool_enabled())
        finally:
            if window is not None:
                window.background_border_preview_timer.stop()
                window.photo_document = None
                window.processing_controller.set_document(None)
                window.close()
                window.deleteLater()
                _ensure_app().processEvents()
            tmp.cleanup()

    def test_space_pan_keeps_priority_over_eraser_brush(self):
        tmp = tempfile.TemporaryDirectory()
        window = None
        try:
            app, window = self._open_locked_window(tmp)
            ctrl = window.processing_controller
            sec = window.processing_section
            sec.tabs.setCurrentIndex(5)
            app.processEvents()
            sec.eraser_brush_button.click()
            app.processEvents()

            window.photo_view.set_space_pan(True)
            _drag_on_view(window.photo_view, (120.0, 150.0), (140.0, 165.0))
            window.photo_view.set_space_pan(False)
            self.assertEqual(ctrl.layer_alpha_at("working-image", 130, 157), 255)
            self.assertEqual(
                ctrl.layer_geometry("working-image"),
                {"dx": 0.0, "dy": 0.0, "scale": 1.0, "rotation": 0.0},
            )
        finally:
            if window is not None:
                window.background_border_preview_timer.stop()
                window.photo_document = None
                window.processing_controller.set_document(None)
                window.close()
                window.deleteLater()
                _ensure_app().processEvents()
            tmp.cleanup()

    def test_eraser_clothing_over_red_bg_has_no_orange_overlay_and_tracks_geometry(self):
        """Регрессия оранжевого оверлея, сдвинутой маски и выхода за границы PNG."""
        from photo_export import prepare_export_image
        from layer_interaction import document_to_view
        tmp = tempfile.TemporaryDirectory()
        window = None
        try:
            app = _ensure_app()
            photo_path = os.path.join(tmp.name, "portrait.png")
            portrait = QImage(240, 300, QImage.Format.Format_RGBA8888)
            portrait.fill(QColor(170, 210, 235, 255))
            for y in range(110, 300):
                for x in range(55, 185):
                    portrait.setPixelColor(x, y, QColor(60, 180, 140, 255))
            self.assertTrue(portrait.save(photo_path, "PNG"))

            cloth_path = os.path.join(tmp.name, "turtleneck.png")
            cloth = QImage(160, 90, QImage.Format.Format_RGBA8888)
            cloth.fill(QColor(255, 255, 255, 0))  # прямая альфа с белым RGB в alpha==0
            for y in range(15, 90):
                for x in range(10, 150):
                    cloth.setPixelColor(x, y, QColor(120, 80, 40, 255))
                cloth.setPixelColor(150, y, QColor(120, 80, 40, 128))
            self.assertTrue(cloth.save(cloth_path, "PNG"))

            settings = QSettings(
                os.path.join(tmp.name, "settings.ini"),
                QSettings.Format.IniFormat,
            )
            with patch.dict(
                os.environ, {"APPDATA": tmp.name, "LOCALAPPDATA": tmp.name}
            ), patch.object(studio, "QSettings", return_value=settings):
                window = studio.PhotoStudio()
            window.recovery_dir = studio.Path(tmp.name) / "recovery"
            window.resize(1200, 780)
            window.show()
            app.processEvents()

            window.load_photo(photo_path)
            window.set_background_color(QColor(170, 210, 235))
            window.remove_background()
            window.set_background_replacement_color(QColor(255, 0, 0))
            item = window.clothing_catalog.add_png(cloth_path, name="Водолазка")
            cid = window.processing_section.place_clothing(item["id"])
            window.processing_controller.set_geometry(dy=70.0, scale=1.0, layer_id=cid)
            app.processEvents()

            view = window.photo_view
            ctrl = window.processing_controller
            sec = window.processing_section
            doc = window.photo_document
            work_mask_before = doc.get_layer("working-image").mask.copy()
            bg_mask_before = doc.get_layer("background-fill").mask.copy()
            before_pixmap = view.pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888).copy()

            sec.tabs.setCurrentIndex(5)
            app.processEvents()
            self.assertFalse(sec.reset_button.isEnabled())
            sec.eraser_brush_button.click()
            sec.eraser_radius.setValue(12)
            sec.eraser_softness.setValue(0)
            app.processEvents()
            # Изменение спинбоксов сразу обновляет контур курсора.
            self.assertEqual(view.processing_brush_cursor, (12.0, 0.0))

            # Мазок строго по прозрачному красному фону не создаёт запись истории.
            hist_before = len(ctrl.history().entries())
            _drag_on_view(view, (15.0, 20.0), (35.0, 20.0))
            self.assertEqual(len(ctrl.history().entries()), hist_before)

            # Мазок по сдвинутой одежде (y=220) с выходом на красный фон (x=225).
            view._update_image_geometry()
            end_vpt = document_to_view(view.image_rect, view.pixmap.size(), QPointF(225.0, 220.0))
            _drag_on_view(view, (95.0, 220.0), (225.0, 220.0))
            app.processEvents()

            # Курсор двигался за мышью во время штриха.
            self.assertIsNotNone(view._last_cursor_view_pos)
            self.assertLess((view._last_cursor_view_pos - end_vpt).manhattanLength(), 2.0)
            # Никакого оранжевого альфа-оверлея не появляется.
            self.assertIsNone(view.alpha_overlay)

            # На одежде проступил бирюзовый слой (60, 180, 140), на красном фоне — чистый красный.
            grab = view.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            vc = document_to_view(view.image_rect, view.pixmap.size(), QPointF(120.0, 220.0))
            vr = document_to_view(view.image_rect, view.pixmap.size(), QPointF(225.0, 220.0))
            self.assertEqual(
                view.pixmap.toImage().pixelColor(120, 220).getRgb()[:3], (60, 180, 140)
            )
            self.assertEqual(
                grab.pixelColor(int(round(vc.x())), int(round(vc.y()))).getRgb()[:3],
                (60, 180, 140),
            )
            self.assertEqual(
                grab.pixelColor(int(round(vr.x())), int(round(vr.y()))).getRgb()[:3],
                (255, 0, 0),
            )
            exp = prepare_export_image(doc, 240, 300, "px", 300, image_format="png")
            self.assertEqual(exp.pixelColor(120, 220).getRgb()[:3], (60, 180, 140))
            self.assertEqual(exp.pixelColor(225, 220).getRgb()[:3], (255, 0, 0))

            # Соседние слои не изменены.
            self.assertEqual(doc.get_layer("working-image").mask, work_mask_before)
            self.assertEqual(doc.get_layer("background-fill").mask, bg_mask_before)

            # Undo полностью восстанавливает композит без остаточного оверлея.
            window.undo_document_action()
            app.processEvents()
            self.assertIsNone(view.alpha_overlay)
            self.assertEqual(
                view.pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888),
                before_pixmap,
            )

            # Переключение вкладок синхронизирует кнопку eraser_brush_button.
            sec.tabs.setCurrentIndex(0)
            app.processEvents()
            sec.tabs.setCurrentIndex(5)
            app.processEvents()
            self.assertEqual(
                sec.eraser_brush_button.isChecked(),
                ctrl.active_tool() == "eraser_brush",
            )

            # Правка резинки на working-image сохраняется при смене цвета фона.
            ctrl.set_active_layer("working-image")
            sec.eraser_brush_button.click()
            app.processEvents()
            _drag_on_view(view, (100.0, 140.0), (140.0, 140.0))
            app.processEvents()
            window.set_background_replacement_color(QColor(0, 0, 255))
            app.processEvents()
            self.assertEqual(
                view.pixmap.toImage().pixelColor(120, 140).getRgb()[:3], (0, 0, 255)
            )
        finally:
            if window is not None:
                window.background_border_preview_timer.stop()
                window.photo_document = None
                window.processing_controller.set_document(None)
                window.close()
                window.deleteLater()
                _ensure_app().processEvents()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
