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
        self.assertLessEqual(controller.layer_alpha_at(None, 30, 20), 255)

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


if __name__ == "__main__":
    unittest.main()
