"""Резинка: стирание/восстановление альфы через маску и общую историю.

Контракт задания:

* стирание уменьшает альфу, восстановление возвращает её — но не выше
  исходной непрозрачности слоя (пикселей, которых в слое нет, не рисуем);
* исходные пиксели слоя не уничтожаются физически: меняется только маска;
* один мазок = один пункт общей истории, без отдельных стеков;
* одинаково работает на фото, фоне и одежде; служебные слои недоступны;
* мягкость и размер действительно влияют на форму мазка.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage
except ImportError as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QRectF = QImage = None
else:
    DEPENDENCY_ERROR = None
    from eraser_engine import EraserStroke, apply_stroke
    from photo_document import PhotoDocument, PhotoLayer
    from processing_controller import ProcessingController
    from tool_compat import SECTIONS, is_tool_compatible
    import gegl_warp_backend as gegl_backend


def require_gegl(test):
    def wrapped(self, *args, **kwargs):
        available, detail = gegl_backend.availability()
        if not available:
            self.skipTest("GEGL ABI v2 runtime unavailable: " + detail)
        return test(self, *args, **kwargs)
    return wrapped


def solid(width=64, height=48, alpha=255):
    px = np.zeros((height, width, 4), np.uint8)
    px[:, :, 0] = 200
    px[:, :, 1] = 120
    px[:, :, 2] = 60
    px[:, :, 3] = alpha
    return QImage(px.data, width, height, px.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def make_controller(width=64, height=48):
    photo = solid(width, height)
    document = PhotoDocument.from_working_copy(photo, photo.copy())
    controller = ProcessingController()
    controller.set_document(document)
    return controller, document


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class EraserEngineTests(unittest.TestCase):
    def test_erase_lowers_alpha_inside_footprint_only(self):
        mask = np.full((40, 60), 255, np.uint8)
        stroke = EraserStroke("L", 20, 20, 20, 20, 8, 0.0, "erase")
        result = apply_stroke(mask, stroke)
        self.assertIsNotNone(result)
        x, y, w, h = result.rect
        # Дельта хранится в координатах прямоугольника, поэтому центр — в них.
        self.assertEqual(int(result.after[h // 2, w // 2]), 0)
        # За пределами мазка маска не меняется.
        self.assertEqual(int(result.before[0, 0]), 255)
        self.assertEqual(int(result.after[0, 0]), 255)

    def test_hard_and_soft_brushes_differ(self):
        mask = np.full((40, 60), 255, np.uint8)
        hard = apply_stroke(mask, EraserStroke("L", 30, 20, 30, 20, 10, 0.0, "erase"))
        soft = apply_stroke(mask, EraserStroke("L", 30, 20, 30, 20, 10, 1.0, "erase"))
        self.assertEqual(int(hard.after.min()), 0)
        # Обе кисти стирают центр, но жёсткая даёт почти бинарный край,
        # а мягкая — плавный переход (много промежуточных значений).
        self.assertLess(int(np.unique(hard.after).size), 8,
                        "жёсткая кисть должна давать резкий край")
        self.assertGreater(int(np.unique(soft.after).size), 16,
                           "мягкая кисть должна давать плавный край")
        # Площадь сильного стирания у жёсткой кисти больше.
        self.assertGreater(int((hard.after < 128).sum()),
                           int((soft.after < 128).sum()))

    def test_restore_does_not_exceed_ceiling(self):
        mask = np.zeros((40, 60), np.uint8)
        ceiling = np.full((40, 60), 180, np.uint8)
        stroke = EraserStroke("L", 30, 20, 30, 20, 10, 0.0, "restore")
        result = apply_stroke(mask, stroke, ceiling)
        self.assertIsNotNone(result)
        self.assertEqual(int(result.after.max()), 180)

    def test_noop_stroke_returns_none(self):
        mask = np.zeros((40, 60), np.uint8)
        stroke = EraserStroke("L", 5, 5, 5, 5, 4, 0.0, "erase")
        self.assertIsNone(apply_stroke(mask, stroke))

    def test_delta_stores_only_rectangles(self):
        mask = np.full((200, 300), 255, np.uint8)
        result = apply_stroke(mask, EraserStroke("L", 50, 50, 60, 60, 12, 0.4, "erase"))
        self.assertLess(result.bytes_used(), 2 * 200 * 300,
                        "дельта не должна содержать полную маску")

    def test_content_alpha_skips_transparent_pixels_and_preserves_edges(self):
        mask = np.full((40, 60), 255, np.uint8)
        content_alpha = np.zeros((40, 60), np.uint8)
        content_alpha[10:30, 10:30] = 255
        content_alpha[10:30, 30] = 128  # полупрозрачный сглаженный край
        # Мазок целиком в прозрачной области -> None (без изменений).
        outside = apply_stroke(
            mask, EraserStroke("L", 48, 20, 55, 20, 5, 0.0, "erase"),
            content_alpha=content_alpha,
        )
        self.assertIsNone(outside)
        # Мазок через границу меняет маску только там, где content_alpha > 0.
        cross = apply_stroke(
            mask, EraserStroke("L", 22, 20, 42, 20, 5, 0.0, "erase"),
            content_alpha=content_alpha,
        )
        self.assertIsNotNone(cross)
        x, y, w, h = cross.rect
        sub_alpha = content_alpha[y:y + h, x:x + w]
        self.assertTrue(np.all(cross.after[sub_alpha == 0] == 255))
        self.assertEqual(int(cross.after[20 - y, 25 - x]), 0)
        self.assertEqual(int(cross.after[20 - y, 30 - x]), 0)

    def test_stroke_completely_outside_layer_returns_none(self):
        mask = np.full((40, 60), 255, np.uint8)
        self.assertIsNone(
            apply_stroke(mask, EraserStroke("L", -50, -50, -30, -30, 5, 0.0, "erase"))
        )
        self.assertIsNone(
            apply_stroke(mask, EraserStroke("L", 100, 100, 120, 120, 5, 0.0, "erase"))
        )


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class EraserControllerTests(unittest.TestCase):
    def test_erase_and_restore_round_trip(self):
        controller, _ = make_controller()
        self.assertEqual(controller.layer_alpha_at(None, 30, 24), 255)
        self.assertTrue(controller.erase_stroke(20, 24, 40, 24, 8, 0.5))
        self.assertEqual(controller.layer_alpha_at(None, 30, 24), 0)
        controller.set_eraser_mode("restore")
        self.assertTrue(controller.erase_stroke(20, 24, 40, 24, 8, 0.5))
        self.assertEqual(controller.layer_alpha_at(None, 30, 24), 255)

    def test_source_pixels_are_not_destroyed(self):
        controller, document = make_controller()
        base = document.get_layer("working-image").image
        controller.erase_stroke(20, 24, 40, 24, 8, 0.5)
        self.assertEqual(document.get_layer("working-image").image, base,
                         "стирание не должно менять пиксели слоя")

    def test_one_stroke_one_history_entry(self):
        controller, _ = make_controller()
        controller.begin_gesture("Резинка")
        for x in range(20, 45, 4):
            controller.erase_stroke(x, 24, x + 3, 24, 7, 0.4)
        controller.end_gesture()
        self.assertEqual(len(controller.history().entries()), 1)
        self.assertEqual(controller.history().labels(), ["Резинка"])
        controller.undo()
        self.assertEqual(controller.layer_alpha_at(None, 30, 24), 255)

    def test_restore_respects_original_alpha(self):
        """Слой с исходной альфой 180 не восстанавливается до 255."""
        photo = solid(64, 48)
        document = PhotoDocument.from_working_copy(photo, photo.copy())
        layer = document.get_layer("working-image")
        original_mask = layer.mask
        controller = ProcessingController()
        controller.set_document(document)
        # Исходная альфа слоя 180 в исходной маске слоя.
        document.replace_layer_mask(
            "working-image",
            layer.mask.__class__(64, 48, QImage.Format.Format_Grayscale8),
        )
        gray = QImage(64, 48, QImage.Format.Format_Grayscale8)
        gray.fill(180)
        document.replace_layer_mask("working-image", gray)
        self.assertTrue(controller.erase_stroke(10, 10, 50, 30, 6, 0.5))
        controller.set_eraser_mode("restore")
        controller.erase_stroke(10, 10, 50, 30, 6, 0.5)
        self.assertEqual(controller.layer_alpha_at(None, 30, 20), 180)

    def test_rounded_restore_is_clamped_to_current_alpha_ceiling(self):
        controller, _ = make_controller()
        controller.set_eraser_mode("restore")
        # Слой полностью непрозрачен: восстановление не может добавить альфу.
        self.assertFalse(controller.erase_stroke(10, 10, 50, 30, 6, 0.5))

    def test_eraser_available_for_all_user_layers(self):
        controller, document = make_controller()
        document.add_layer(PhotoLayer(solid(), name="Одежда", layer_id="clothing-1",
                                      metadata={"role": "clothing"}))
        document.add_layer(PhotoLayer(solid(), name="Фон", layer_id="background-fill",
                                      metadata={"role": "replaceable-background"}))
        controller.sync_from_document(emit_preview=False)
        for layer_id in ("working-image", "clothing-1", "background-fill"):
            self.assertTrue(controller.can_erase(layer_id),
                            f"резинка должна работать на слое {layer_id}")

    def test_protected_layers_reject_eraser(self):
        controller, document = make_controller()
        document.add_layer(PhotoLayer(
            solid(), layer_id="corner",
            metadata={"role": "protected-stamp-corner"}))
        controller.sync_from_document(emit_preview=False)
        self.assertFalse(controller.can_erase("corner"))
        self.assertFalse(is_tool_compatible("eraser", document.get_layer("corner")))

    def test_eraser_is_a_section(self):
        self.assertIn("eraser", SECTIONS)
        self.assertEqual(SECTIONS[-1], "eraser")

    def test_erase_stroke_returns_true_inside_gesture_and_not_bg_brush(self):
        controller, _ = make_controller()
        controller.begin_gesture("Резинка")
        self.assertTrue(controller.erase_stroke(20, 24, 30, 24, 6, 0.0))
        controller.end_gesture()
        self.assertTrue(controller.erase_stroke(40, 24, 48, 24, 6, 0.0))
        for entry in controller.history().entries():
            self.assertFalse(getattr(entry, "is_brush", False))

    def test_erase_transformed_clothing_respects_geometry_and_content_bounds(self):
        """Стирание сдвинутого/масштабированного/повёрнутого PNG попадает точно под курсор."""
        photo = solid(120, 120, alpha=255)
        document = PhotoDocument.from_working_copy(photo, photo.copy())
        px = np.zeros((120, 120, 4), np.uint8)
        px[30:70, 30:70] = [30, 50, 210, 255]
        px[30:70, 70] = [30, 50, 210, 128]  # сглаженный край
        cloth_img = QImage(px.data, 120, 120, px.strides[0],
                           QImage.Format.Format_RGBA8888).copy()
        document.add_layer(PhotoLayer(
            cloth_img, name="Водолазка", layer_id="clothing-1",
            metadata={"role": "clothing"},
        ))
        controller = ProcessingController()
        controller.set_document(document)
        controller.set_active_layer("clothing-1")
        controller.set_geometry(dx=0.0, dy=30.0, scale=1.2, rotation=15.0, layer_id="clothing-1")

        # Прозрачная область вне одежды: эффективная альфа 0, мазок — no-op.
        self.assertEqual(controller.layer_alpha_at("clothing-1", 10, 10), 0)
        hist_before = len(controller.history().entries())
        self.assertFalse(controller.erase_stroke(5, 5, 15, 5, 4, 0.0, layer_id="clothing-1"))
        self.assertEqual(len(controller.history().entries()), hist_before)

        # Штрих по видимой сдвинутой одежде (y=80) стирает именно под курсором.
        self.assertEqual(controller.layer_alpha_at("clothing-1", 55, 80), 255)
        self.assertTrue(controller.erase_stroke(48, 80, 105, 80, 6, 0.0, layer_id="clothing-1"))
        self.assertEqual(controller.layer_alpha_at("clothing-1", 55, 80), 0)
        rendered = controller.current_render()
        # Под курсором проступил нижний слой working-image (200, 120, 60).
        self.assertEqual(rendered.pixelColor(55, 80).getRgb()[:3], (200, 120, 60))
        # Ни один исходно прозрачный пиксель в локальной маске одежды не тронут.
        mask = document.get_layer("clothing-1").mask.convertToFormat(
            QImage.Format.Format_Grayscale8
        )
        m_arr = np.frombuffer(mask.constBits(), np.uint8, count=mask.sizeInBytes()).reshape(
            120, mask.bytesPerLine()
        )[:, :120]
        self.assertTrue(np.all(m_arr[px[:, :, 3] == 0] == 255))
        # Undo возвращает исходный композит и не портит полупрозрачный край.
        self.assertTrue(controller.undo())
        self.assertEqual(controller.layer_alpha_at("clothing-1", 55, 80), 255)
        self.assertEqual(int(document.get_layer("clothing-1").mask.pixelColor(70, 50).red()), 255)

    def test_restore_does_not_resurrect_removed_background_and_ceiling_invalidates(self):
        controller, document = make_controller(60, 40)
        bg_mask = QImage(60, 40, QImage.Format.Format_Grayscale8)
        bg_mask.fill(0)
        for y in range(10, 30):
            for x in range(20, 45):
                bg_mask.setPixelColor(x, y, bg_mask.pixelColor(x, y).__class__(255, 255, 255))
        document.replace_layer_mask("working-image", bg_mask)

        # Стираем часть объекта, затем ведём «Восстановить» с удалённого фона на объект.
        self.assertTrue(controller.erase_stroke(28, 20, 36, 20, 5, 0.0))
        self.assertEqual(controller.layer_alpha_at("working-image", 32, 20), 0)
        controller.set_eraser_mode("restore")
        self.assertTrue(controller.erase_stroke(5, 20, 36, 20, 5, 0.0))
        self.assertEqual(controller.layer_alpha_at("working-image", 32, 20), 255)
        self.assertEqual(controller.layer_alpha_at("working-image", 5, 20), 0,
                         "удалённый фон не должен возвращаться резинкой")

        # После сброса потолка (например, кистью фона) новая маска становится потолком.
        full_mask = QImage(60, 40, QImage.Format.Format_Grayscale8)
        full_mask.fill(255)
        document.replace_layer_mask("working-image", full_mask)
        controller.invalidate_eraser_ceiling("working-image")
        controller.set_eraser_mode("erase")
        self.assertTrue(controller.erase_stroke(5, 20, 5, 20, 4, 0.0))
        controller.set_eraser_mode("restore")
        self.assertTrue(controller.erase_stroke(5, 20, 5, 20, 4, 0.0))
        self.assertEqual(controller.layer_alpha_at("working-image", 5, 20), 255)

    @require_gegl
    def test_erase_and_restore_after_committed_warp_with_geometry_and_protection(self):
        """Резинка на слое после пластики + геометрии стирает строго под курсором."""
        photo = solid(160, 160, alpha=255)
        document = PhotoDocument.from_working_copy(photo, photo.copy())
        px = np.zeros((160, 160, 4), np.uint8)
        px[55:115, 40:120] = [30, 60, 210, 255]
        cloth_img = QImage(px.data, 160, 160, px.strides[0],
                           QImage.Format.Format_RGBA8888).copy()
        document.add_layer(PhotoLayer(
            cloth_img, name="Водолазка", layer_id="clothing-1",
            metadata={"role": "clothing"},
        ))
        controller = ProcessingController()
        controller.set_document(document)
        controller.set_active_layer("clothing-1")
        controller.set_geometry(dx=0.0, dy=15.0, scale=1.05, rotation=6.0, layer_id="clothing-1")
        # Вытягиваем верхний край вверх и правый край вправо; левый край защищаем.
        controller.add_warp_stroke(80, 90, 80, 55, radius=42, strength=20)
        controller.add_warp_stroke(110, 100, 140, 100, radius=42, strength=20)
        controller.add_warp_protection(55, 100, radius=18)
        controller.accept()

        warped_render = controller.current_render().copy()
        # Находим вытянутый пиксель сверху (x=80) и справа (y=100), где до пластики было пусто.
        top_ys = [
            y for y in range(20, 110)
            if warped_render.pixelColor(80, y).getRgb()[:3] != (200, 120, 60)
        ]
        right_xs = [
            x for x in range(80, 158)
            if warped_render.pixelColor(x, 100).getRgb()[:3] != (200, 120, 60)
        ]
        self.assertTrue(top_ys and right_xs)
        stretched_top = (80, min(top_ys) + 4)
        stretched_right = (max(right_xs) - 4, 100)
        self.assertEqual(controller.layer_alpha_at("clothing-1", *stretched_top), 255)
        self.assertEqual(controller.layer_alpha_at("clothing-1", *stretched_right), 255)

        # Стираем вытянутый верхний край, вытянутый правый край и защищённую зону.
        for pt in (stretched_top, stretched_right, (55, 100)):
            self.assertTrue(
                controller.erase_stroke(pt[0], pt[1], pt[0], pt[1], 8, 0.0, layer_id="clothing-1")
            )
            self.assertEqual(controller.layer_alpha_at("clothing-1", *pt), 0)
            self.assertEqual(
                controller.current_render().pixelColor(*pt).getRgb()[:3],
                (200, 120, 60),
                f"пиксель {pt} после пластики должен стереться ровно под курсором",
            )

        # Исходно прозрачные пиксели базовой маски не затронуты.
        mask = document.get_layer("clothing-1").mask.convertToFormat(
            QImage.Format.Format_Grayscale8
        )
        m_arr = np.frombuffer(mask.constBits(), np.uint8, count=mask.sizeInBytes()).reshape(
            160, mask.bytesPerLine()
        )[:, :160]
        self.assertTrue(np.all(m_arr[px[:, :, 3] == 0] == 255))

        # Восстанавливаем вытянутый правый край обратно.
        controller.set_eraser_mode("restore")
        self.assertTrue(
            controller.erase_stroke(
                stretched_right[0], stretched_right[1],
                stretched_right[0], stretched_right[1],
                9, 0.0, layer_id="clothing-1",
            )
        )
        self.assertEqual(controller.layer_alpha_at("clothing-1", *stretched_right), 255)
        self.assertEqual(
            controller.current_render().pixelColor(*stretched_right).getRgb()[:3],
            (30, 60, 210),
        )

        # Undo всех 4 шагов возвращает точный рендер после пластики.
        for _ in range(4):
            self.assertTrue(controller.undo())
        self.assertEqual(controller.current_render(), warped_render)

    @require_gegl
    def test_erase_after_pending_uncommitted_warp(self):
        """Резинка учитывает и ещё не подтверждённую пластику в _pending."""
        photo = solid(140, 140, alpha=255)
        document = PhotoDocument.from_working_copy(photo, photo.copy())
        px = np.zeros((140, 140, 4), np.uint8)
        px[60:115, 45:95] = [40, 90, 220, 255]
        cloth_img = QImage(px.data, 140, 140, px.strides[0],
                           QImage.Format.Format_RGBA8888).copy()
        document.add_layer(PhotoLayer(
            cloth_img, name="Одежда", layer_id="cloth",
            metadata={"role": "clothing"},
        ))
        controller = ProcessingController()
        controller.set_document(document)
        controller.set_active_layer("cloth")
        controller.add_warp_stroke(70, 75, 70, 40, radius=45, strength=22)
        self.assertTrue(controller.has_pending("cloth"))
        self.assertEqual(controller.current_render().pixelColor(70, 48).getRgb()[:3], (40, 90, 220))
        self.assertEqual(controller.layer_alpha_at("cloth", 70, 48), 255)
        self.assertTrue(controller.erase_stroke(70, 48, 70, 48, 8, 0.0, layer_id="cloth"))
        self.assertEqual(controller.layer_alpha_at("cloth", 70, 48), 0)
        self.assertEqual(controller.current_render().pixelColor(70, 48).getRgb()[:3], (200, 120, 60))
        self.assertEqual(
            controller.history().labels(),
            ["\u041f\u043b\u0430\u0441\u0442\u0438\u043a\u0430", "\u0420\u0435\u0437\u0438\u043d\u043a\u0430"],
        )
        # Сначала отменяется более поздняя резинка, затем более ранняя пластика.
        self.assertTrue(controller.undo())
        self.assertEqual(controller.layer_alpha_at("cloth", 70, 48), 255)
        self.assertTrue(controller.undo())
        self.assertIsNone(document.get_layer("cloth").metadata.get("recipe"))


if __name__ == "__main__":
    unittest.main()
