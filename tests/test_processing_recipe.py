"""Движки обработки и единый рендеринг рецептов (этап Э1).

Покрывает критерии приёмки: точная identity проявки/пластики/геометрии,
рендер слоя без рецепта как раньше, неизменность базового изображения,
независимость проявки и пластики фотографии и одежды, сохранение PNG-альфы,
локальность и защита пластики, пересчёт последовательных операций от базы,
применение рецептов в render/render_region/flatten, кэширование слоёв.
Используется реальное фото head_top_debug.png и градиентные изображения.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QRect, QSize
    from PySide6.QtGui import QColor, QImage
except ImportError as error:
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QRect = QSize = QColor = QImage = None
    gegl_backend = None
else:
    DEPENDENCY_ERROR = None
    from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer
    from layer_recipe import (
        apply_geometry,
        apply_recipe,
        apply_retouch,
        default_recipe,
        neutral_geometry,
    )
    from develop_engine import apply_develop, neutral_develop, qimage_to_rgba
    from warp_engine import WarpEngine, empty_warp
    import gegl_warp_backend as gegl_backend


def gradient_image(width, height, alpha=255):
    yy, xx = np.mgrid[0:height, 0:width]
    pixels = np.zeros((height, width, 4), dtype=np.uint8)
    pixels[:, :, 0] = (xx * 255 // max(1, width - 1)).astype(np.uint8)
    pixels[:, :, 1] = (yy * 255 // max(1, height - 1)).astype(np.uint8)
    pixels[:, :, 2] = ((xx + yy) * 255 // max(1, width + height - 2)).astype(np.uint8)
    pixels[:, :, 3] = alpha
    return QImage(pixels.data, width, height, pixels.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def clothing_image(width, height):
    """RGBA-одежда: непрозрачный центр, прозрачные края (как PNG)."""
    image = gradient_image(width, height, alpha=0)
    pixels = qimage_to_rgba(image)
    cx, cy = width // 2, height // 2
    yy, xx = np.mgrid[0:height, 0:width]
    inside = (xx - cx) ** 2 + (yy - cy) ** 2 <= (min(width, height) // 3) ** 2
    pixels[inside, 3] = 255
    return QImage(pixels.data, width, height, pixels.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def two_layer_document():
    photo = gradient_image(48, 32)
    doc = PhotoDocument.from_working_copy(photo, photo.copy())
    clothing = PhotoLayer(clothing_image(48, 32), name="Одежда",
                          layer_id="clothing-1", metadata={"role": "clothing"})
    doc.add_layer(clothing)
    return doc


def real_photo():
    image = QImage("head_top_debug.png")
    if image.isNull():
        return None
    return image.convertToFormat(QImage.Format.Format_RGBA8888)


def require_gegl(test):
    if gegl_backend is None:
        if isinstance(test, type):
            return unittest.skip("Requires Qt, NumPy, and GEGL ABI v2")(test)
        def skipped(self, *args, **kwargs):
            self.skipTest("Requires Qt, NumPy, and GEGL ABI v2")
        return skipped
    if isinstance(test, type):
        available, detail = gegl_backend.availability()
        return unittest.skipUnless(
            available, "GEGL ABI v2 runtime unavailable: " + detail
        )(test)

    def wrapped(self, *args, **kwargs):
        available, detail = gegl_backend.availability()
        if not available:
            self.skipTest("GEGL ABI v2 runtime unavailable: " + detail)
        return test(self, *args, **kwargs)
    return wrapped


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class IdentityTests(unittest.TestCase):
    def test_develop_neutral_returns_same(self):
        image = gradient_image(16, 16)
        self.assertIs(apply_develop(image, neutral_develop()), image)
        self.assertIs(apply_develop(image, None), image)

    def test_warp_neutral_returns_same(self):
        image = gradient_image(16, 16)
        self.assertIs(WarpEngine.apply(image, empty_warp()), image)
        self.assertIs(WarpEngine.apply(image, None), image)

    def test_geometry_neutral_returns_same(self):
        image = gradient_image(16, 16)
        self.assertIs(apply_geometry(image, neutral_geometry()), image)

    def test_recipe_neutral_returns_same(self):
        image = gradient_image(16, 16)
        self.assertIs(apply_recipe(image, default_recipe()), image)
        self.assertIs(apply_recipe(image, None), image)

    def test_no_recipe_render_matches_legacy(self):
        photo = real_photo()
        if photo is None:
            self.skipTest("head_top_debug.png недоступен")
        doc = PhotoDocument.from_working_copy(photo, photo.copy())
        rendered = CompositeRenderer().render(doc)
        # Слой без рецепта: результат должен совпадать с прямым маскированием.
        legacy = CompositeRenderer._masked_image(
            doc.get_layer("working-image").image,
            doc.get_layer("working-image").mask,
        ).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        self.assertEqual(rendered, legacy)

    def test_neutral_recipe_render_identical_to_no_recipe(self):
        doc = two_layer_document()
        before = CompositeRenderer().render(doc)
        doc.update_layer_metadata("working-image", {"recipe": default_recipe()})
        doc.update_layer_metadata("clothing-1", {"recipe": default_recipe()})
        after = CompositeRenderer().render(doc)
        self.assertEqual(before, after)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class BaseImmutabilityTests(unittest.TestCase):
    def test_develop_does_not_change_base(self):
        doc = two_layer_document()
        base = doc.get_layer("working-image").image
        recipe = default_recipe()
        recipe["develop"]["exposure"] = 50
        doc.update_layer_metadata("working-image", {"recipe": recipe})
        CompositeRenderer().render(doc)
        self.assertEqual(doc.get_layer("working-image").image, base)

    @require_gegl
    def test_warp_does_not_change_base(self):
        doc = two_layer_document()
        base = doc.get_layer("clothing-1").image
        recipe = default_recipe()
        recipe["warp"]["strokes"].append(
            {"points": [[24, 16], [30, 16]], "radius": 8, "strength": 6})
        doc.update_layer_metadata("clothing-1", {"recipe": recipe})
        CompositeRenderer().render(doc)
        self.assertEqual(doc.get_layer("clothing-1").image, base)

    def test_reedit_recomputes_from_base(self):
        doc = two_layer_document()
        base = doc.get_layer("working-image").image
        renderer = CompositeRenderer()
        first = default_recipe()
        first["develop"]["exposure"] = 60
        doc.update_layer_metadata("working-image", {"recipe": first})
        out_first = renderer.render(doc)
        # Возврат к нейтральной проявке должен дать точно исходный рендер.
        doc.update_layer_metadata("working-image", {"recipe": default_recipe()})
        out_reset = renderer.render(doc)
        neutral = CompositeRenderer().render(
            PhotoDocument.from_working_copy(base, base.copy()))
        self.assertEqual(out_reset, neutral)
        self.assertNotEqual(out_first, out_reset)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class IndependenceTests(unittest.TestCase):
    def test_develop_photo_independent_of_clothing(self):
        doc = two_layer_document()
        clothing_base = doc.get_layer("clothing-1").image
        clothing_meta = doc.get_layer("clothing-1").metadata
        recipe = default_recipe()
        recipe["develop"]["saturation"] = 80
        doc.update_layer_metadata("working-image", {"recipe": recipe})
        self.assertEqual(doc.get_layer("clothing-1").image, clothing_base)
        self.assertEqual(doc.get_layer("clothing-1").metadata, clothing_meta)

    def test_develop_clothing_independent_of_photo(self):
        doc = two_layer_document()
        photo_base = doc.get_layer("working-image").image
        recipe = default_recipe()
        recipe["develop"]["brightness"] = 40
        doc.update_layer_metadata("clothing-1", {"recipe": recipe})
        self.assertEqual(doc.get_layer("working-image").image, photo_base)
        self.assertIsNone(doc.get_layer("working-image").metadata.get("recipe"))

    @require_gegl
    def test_warp_photo_does_not_deform_clothing(self):
        doc = two_layer_document()
        clothing_base = doc.get_layer("clothing-1").image
        recipe = default_recipe()
        recipe["warp"]["strokes"].append(
            {"points": [[10, 10], [20, 12]], "radius": 10, "strength": 8})
        doc.update_layer_metadata("working-image", {"recipe": recipe})
        CompositeRenderer().render(doc)
        self.assertEqual(doc.get_layer("clothing-1").image, clothing_base)

    @require_gegl
    def test_warp_clothing_does_not_deform_photo(self):
        doc = two_layer_document()
        photo_base = doc.get_layer("working-image").image
        recipe = default_recipe()
        recipe["warp"]["strokes"].append(
            {"points": [[24, 16], [30, 18]], "radius": 8, "strength": 6})
        doc.update_layer_metadata("clothing-1", {"recipe": recipe})
        CompositeRenderer().render(doc)
        self.assertEqual(doc.get_layer("working-image").image, photo_base)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class AlphaTests(unittest.TestCase):
    def test_develop_preserves_alpha(self):
        image = clothing_image(24, 24)
        before = qimage_to_rgba(image)[:, :, 3]
        after = qimage_to_rgba(apply_develop(image, {"saturation": 70, "exposure": 30}))[:, :, 3]
        self.assertTrue(np.array_equal(before, after))

    @require_gegl
    def test_warp_preserves_transparency(self):
        image = clothing_image(32, 32)
        recipe = empty_warp()
        recipe["strokes"].append(
            {"points": [[16, 16], [20, 16]], "radius": 6, "strength": 4})
        result = WarpEngine.apply(image, recipe)
        corners = qimage_to_rgba(result)[0:3, 0:3, 3]
        self.assertTrue(np.all(corners == 0))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
@require_gegl
class WarpTests(unittest.TestCase):
    def test_locality_outside_radius(self):
        image = gradient_image(64, 64)
        recipe = empty_warp()
        recipe["strokes"].append(
            {"points": [[32, 32], [40, 32]], "radius": 10, "strength": 8})
        result = WarpEngine.apply(image, recipe)
        a0 = qimage_to_rgba(image)
        a1 = qimage_to_rgba(result)
        yy, xx = np.mgrid[0:64, 0:64].astype(np.float64)
        # Расстояние до отрезка штриха: вне радиуса смещение нулевое.
        vx, vy = 8.0, 0.0
        t = np.clip(((xx - 32) * vx + (yy - 32) * vy) / (vx * vx + vy * vy), 0, 1)
        dist = np.sqrt((xx - (32 + t * vx)) ** 2 + (yy - (32 + t * vy)) ** 2)
        outside = dist >= 10.0
        self.assertTrue(np.array_equal(a0[outside], a1[outside]))
        self.assertFalse(np.array_equal(a0, a1))

    def test_protection_keeps_region(self):
        image = gradient_image(64, 64)
        recipe = empty_warp()
        recipe["strokes"].append(
            {"points": [[32, 32], [40, 32]], "radius": 14, "strength": 10})
        recipe["protection"].append({"x": 36, "y": 32, "radius": 8})
        result = WarpEngine.apply(image, recipe)
        a0 = qimage_to_rgba(image)
        a1 = qimage_to_rgba(result)
        yy, xx = np.mgrid[0:64, 0:64]
        protected = (xx - 36) ** 2 + (yy - 32) ** 2 <= 64
        self.assertTrue(np.array_equal(a0[protected], a1[protected]))

    def test_sequential_strokes_recompute_from_base(self):
        image = gradient_image(64, 64)
        one = empty_warp()
        one["strokes"].append(
            {"points": [[20, 32], [28, 32]], "radius": 10, "strength": 6})
        two = empty_warp()
        two["strokes"] = one["strokes"] + [
            {"points": [[44, 32], [52, 32]], "radius": 10, "strength": 6}]
        out_one = WarpEngine.apply(image, one)
        out_two = WarpEngine.apply(image, two)
        # Удаление второго штриха возвращает точно результат первого.
        back = WarpEngine.apply(image, one)
        self.assertEqual(out_one, back)
        self.assertNotEqual(out_one, out_two)
        # Повторный пересчёт от базы детерминирован.
        self.assertEqual(out_two, WarpEngine.apply(image, two))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class RendererIntegrationTests(unittest.TestCase):
    def test_render_region_applies_recipe(self):
        doc = two_layer_document()
        recipe = default_recipe()
        recipe["develop"]["exposure"] = 40
        doc.update_layer_metadata("working-image", {"recipe": recipe})
        renderer = CompositeRenderer()
        full = renderer.render(doc)
        rect = QRect(4, 4, 20, 12)
        region = renderer.render_region(doc, rect)
        self.assertEqual(region, full.copy(rect))

    def test_flatten_bakes_recipe(self):
        doc = two_layer_document()
        recipe = default_recipe()
        recipe["develop"]["contrast"] = 50
        doc.update_layer_metadata("working-image", {"recipe": recipe})
        rendered = CompositeRenderer().render(doc)
        flat = doc.flatten()
        self.assertEqual(flat.get_layer(flat.layers[0].layer_id).image, rendered)

    def test_cache_consistency_after_sequential_changes(self):
        doc = two_layer_document()
        renderer = CompositeRenderer()
        base_render = renderer.render(doc)
        photo_recipe = default_recipe()
        photo_recipe["develop"]["brightness"] = 30
        doc.update_layer_metadata("working-image", {"recipe": photo_recipe})
        after_photo = renderer.render(doc)
        clothing_recipe = default_recipe()
        clothing_recipe["develop"]["saturation"] = 50
        doc.update_layer_metadata("clothing-1", {"recipe": clothing_recipe})
        after_both = renderer.render(doc)
        self.assertNotEqual(base_render, after_photo)
        self.assertNotEqual(after_photo, after_both)
        # Сброс проявки фото возвращает рендер к состоянию только-одежды.
        doc.update_layer_metadata("working-image", {"recipe": default_recipe()})
        only_clothing = renderer.render(doc)
        fresh = CompositeRenderer().render(doc)
        self.assertEqual(only_clothing, fresh)

    def test_geometry_moves_clothing(self):
        doc = two_layer_document()
        recipe = default_recipe()
        recipe["geometry"]["dx"] = 6.0
        recipe["geometry"]["scale"] = 0.8
        doc.update_layer_metadata("clothing-1", {"recipe": recipe})
        rendered = CompositeRenderer().render(doc)
        neutral = CompositeRenderer().render(two_layer_document())
        self.assertNotEqual(rendered, neutral)

    def test_retouch_smooths_locally(self):
        image = gradient_image(48, 48)
        retouch = {"strokes": [{"x": 24, "y": 24, "radius": 10, "strength": 80}]}
        result = apply_retouch(image, retouch)
        self.assertNotEqual(image, result)
        self.assertIs(apply_retouch(image, {"strokes": []}), image)


if __name__ == "__main__":
    unittest.main()
