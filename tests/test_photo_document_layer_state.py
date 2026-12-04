"""Отслеживаемое визуальное состояние слоёв PhotoDocument (шаг 2.3).

Проверяются set_layer_visible() и set_layer_opacity(): делегирование сеттерам
PhotoLayer, инкремент ревизии ровно на 1 только при фактическом изменении
значения (с учётом клэмпинга opacity), отсутствие роста при повторной установке
того же значения и при ошибке (неизвестный layer_id). Обязательно проверяется,
что изменение видимости реально меняет результат CompositeRenderer.render,
что copy() сохраняет визуальное состояние и фиксирует source_revision, и что
изменения не затрагивают другие слои, документы и независимые копии.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor, QImage
except ImportError as error:
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QSize = QColor = QImage = None
else:
    DEPENDENCY_ERROR = None
    # Ошибки самих модулей проекта должны приводить к провалу тестов,
    # а не маскироваться под отсутствие тестовых зависимостей.
    from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer


def rgba_image(width, height, color):
    result = QImage(width, height, QImage.Format.Format_RGBA8888)
    result.fill(QColor(color))
    return result


def stacked_document():
    """Красный нижний слой и синий верхний, оба непрозрачны и видимы."""
    base = PhotoLayer(rgba_image(4, 2, "red"), layer_id="base")
    top = PhotoLayer(rgba_image(4, 2, "blue"), layer_id="top")
    return PhotoDocument(rgba_image(4, 2, "green"), canvas_size=QSize(4, 2),
                         layers=[base, top])


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class LayerVisibilityTests(unittest.TestCase):
    def test_toggle_visible_increments(self):
        document = stacked_document()
        self.assertEqual(document.revision, 0)
        document.set_layer_visible("top", False)
        self.assertEqual(document.revision, 1)
        self.assertIs(document.get_layer("top").visible, False)

    def test_repeat_same_visible_no_increment(self):
        document = stacked_document()
        document.set_layer_visible("top", False)
        self.assertEqual(document.revision, 1)
        document.set_layer_visible("top", False)
        self.assertEqual(document.revision, 1)
        # top уже невидим; base уже видим — повтор не меняет ревизию.
        document.set_layer_visible("base", True)
        self.assertEqual(document.revision, 1)

    def test_visible_coercion_bumps_only_on_effective_change(self):
        document = stacked_document()
        document.set_layer_visible("top", 0)        # bool(0) -> False, смена
        self.assertEqual(document.revision, 1)
        self.assertIs(document.get_layer("top").visible, False)
        document.set_layer_visible("top", "yes")    # bool("yes") -> True, смена
        self.assertEqual(document.revision, 2)
        self.assertIs(document.get_layer("top").visible, True)
        document.set_layer_visible("top", 1)        # bool(1) -> True, уже True
        self.assertEqual(document.revision, 2)

    def test_unknown_layer_visible_keeps_revision(self):
        document = stacked_document()
        before = document.revision
        with self.assertRaises(KeyError):
            document.set_layer_visible("missing", False)
        self.assertEqual(document.revision, before)

    def test_visibility_changes_render(self):
        document = stacked_document()
        renderer = CompositeRenderer()
        before_image = renderer.render(document)
        # Верхний непрозрачный синий слой закрывает красный нижний.
        self.assertEqual(before_image.pixelColor(0, 0), QColor("blue"))
        document.set_layer_visible("top", False)
        after_image = renderer.render(document)
        # Скрытие верхнего слоя реально меняет композит: виден красный нижний.
        self.assertNotEqual(before_image, after_image)
        self.assertEqual(after_image.pixelColor(0, 0), QColor("red"))
        self.assertEqual(document.revision, 1)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class LayerOpacityTests(unittest.TestCase):
    def test_opacity_change_increments(self):
        document = stacked_document()
        document.set_layer_opacity("top", 0.5)
        self.assertEqual(document.revision, 1)
        self.assertEqual(document.get_layer("top").opacity, 0.5)

    def test_opacity_clamp_to_same_value_no_increment(self):
        document = stacked_document()
        # top.opacity == 1.0; значения выше 1 клэмпятся в 1.0 — смены нет.
        document.set_layer_opacity("top", 2.0)
        self.assertEqual(document.revision, 0)
        self.assertEqual(document.get_layer("top").opacity, 1.0)
        document.set_layer_opacity("top", 1.0)
        self.assertEqual(document.revision, 0)

    def test_opacity_clamp_change_increments(self):
        document = stacked_document()
        document.set_layer_opacity("top", 0.5)
        self.assertEqual(document.revision, 1)
        document.set_layer_opacity("top", -1.0)     # клэмпится в 0.0 — смена
        self.assertEqual(document.revision, 2)
        self.assertEqual(document.get_layer("top").opacity, 0.0)

    def test_opacity_repeat_same_clamped_no_increment(self):
        document = stacked_document()
        document.set_layer_opacity("top", 0.5)
        self.assertEqual(document.revision, 1)
        document.set_layer_opacity("top", 0.5)
        self.assertEqual(document.revision, 1)
        # Повторный клэмп в то же значение также не меняет ревизию.
        document.set_layer_opacity("top", 0.0)
        self.assertEqual(document.revision, 2)
        document.set_layer_opacity("top", -5.0)     # клэмпится в 0.0, уже 0.0
        self.assertEqual(document.revision, 2)

    def test_opacity_coercion(self):
        document = stacked_document()
        document.set_layer_opacity("top", "0.5")    # float("0.5") -> 0.5
        self.assertEqual(document.revision, 1)
        self.assertEqual(document.get_layer("top").opacity, 0.5)

    def test_unknown_layer_opacity_keeps_revision(self):
        document = stacked_document()
        before = document.revision
        with self.assertRaises(KeyError):
            document.set_layer_opacity("missing", 0.5)
        self.assertEqual(document.revision, before)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class LayerStateCopyTests(unittest.TestCase):
    def test_copy_preserves_visual_state_and_source_revision(self):
        document = stacked_document()
        document.set_layer_visible("top", False)
        document.set_layer_opacity("base", 0.5)
        expected_revision = document.revision
        self.assertEqual(expected_revision, 2)
        clone = document.copy()
        self.assertEqual(clone.source_revision, expected_revision)
        self.assertEqual(clone.revision, 0)
        self.assertNotEqual(clone.document_id, document.document_id)
        self.assertIs(clone.get_layer("top").visible, False)
        self.assertEqual(clone.get_layer("base").opacity, 0.5)
        self.assertIs(clone.get_layer("base").visible, True)
        self.assertEqual(clone.get_layer("top").opacity, 1.0)

    def test_copy_visual_state_independent(self):
        document = stacked_document()
        document.set_layer_visible("top", False)
        clone = document.copy()
        clone.set_layer_visible("top", True)
        self.assertEqual(clone.revision, 1)
        self.assertIs(clone.get_layer("top").visible, True)
        # Оригинал не затронут правкой клона.
        self.assertIs(document.get_layer("top").visible, False)
        self.assertEqual(document.revision, 1)
        # И наоборот: правка оригинала не меняет клон.
        document.set_layer_opacity("top", 0.25)
        self.assertEqual(document.revision, 2)
        self.assertEqual(clone.get_layer("top").opacity, 1.0)
        self.assertEqual(clone.revision, 1)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class LayerStateIndependenceTests(unittest.TestCase):
    def test_other_layers_unaffected(self):
        document = stacked_document()
        document.set_layer_visible("top", False)
        document.set_layer_opacity("top", 0.3)
        self.assertIs(document.get_layer("base").visible, True)
        self.assertEqual(document.get_layer("base").opacity, 1.0)

    def test_other_documents_unaffected(self):
        first = stacked_document()
        second = stacked_document()
        first.set_layer_visible("top", False)
        first.set_layer_opacity("top", 0.3)
        self.assertIs(second.get_layer("top").visible, True)
        self.assertEqual(second.get_layer("top").opacity, 1.0)
        self.assertEqual(second.revision, 0)

    def test_document_id_stable_across_state_changes(self):
        document = stacked_document()
        expected_id = document.document_id
        document.set_layer_visible("top", False)
        document.set_layer_opacity("top", 0.3)
        self.assertEqual(document.document_id, expected_id)

    def test_monotonic_series_of_toggles(self):
        document = stacked_document()
        previous = document.revision
        for index in range(50):
            target = (index % 2 == 1)
            document.set_layer_visible("top", target)
            self.assertEqual(document.revision, previous + 1)
            previous = document.revision
        self.assertEqual(document.revision, 50)


if __name__ == "__main__":
    unittest.main()
