"""Отслеживаемые имя и порядок слоёв PhotoDocument (шаг 2.4).

Проверяются set_layer_name() и move_layer(): делегирование сеттеру
PhotoLayer.name и перестановка списка слоёв, инкремент ревизии ровно на 1
только при фактическом изменении (имени после str()-коэрции или позиции
в стеке), отсутствие роста при повторной установке того же значения,
при перемещении на текущую позицию и при ошибке (неизвестный layer_id,
нецелый или выходящий за диапазон индекс). Обязательно проверяется, что
перестановка реально меняет результат CompositeRenderer.render, а
переименование — нет; что copy() сохраняет имена и порядок и фиксирует
source_revision; и что изменения не затрагивают другие документы и
независимые копии.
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


def three_layer_document():
    """Красный нижний, зелёный средний, синий верхний — все видимы."""
    base = PhotoLayer(rgba_image(4, 2, "red"), name="Нижний", layer_id="base")
    middle = PhotoLayer(rgba_image(4, 2, "green"), name="Средний", layer_id="mid")
    top = PhotoLayer(rgba_image(4, 2, "blue"), name="Верхний", layer_id="top")
    return PhotoDocument(rgba_image(4, 2, "white"), canvas_size=QSize(4, 2),
                         layers=[base, middle, top])


def layer_ids(document):
    return [layer.layer_id for layer in document.layers]


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class LayerNameTests(unittest.TestCase):
    def test_rename_increments_revision(self):
        document = stacked_document()
        expected_id = document.document_id
        self.assertEqual(document.get_layer("top").name, "Слой")
        result = document.set_layer_name("top", "Верхний")
        self.assertIsNone(result)
        self.assertEqual(document.revision, 1)
        self.assertEqual(document.get_layer("top").name, "Верхний")
        self.assertEqual(document.document_id, expected_id)

    def test_repeat_same_name_no_increment(self):
        document = stacked_document()
        document.set_layer_name("top", "Верхний")
        self.assertEqual(document.revision, 1)
        document.set_layer_name("top", "Верхний")
        self.assertEqual(document.revision, 1)
        # base уже называется "Слой" — повтор не меняет ревизию.
        document.set_layer_name("base", "Слой")
        self.assertEqual(document.revision, 1)

    def test_name_coercion_counts_as_effective_change(self):
        document = stacked_document()
        document.set_layer_name("top", 123)      # str(123) -> "123", смена
        self.assertEqual(document.revision, 1)
        self.assertEqual(document.get_layer("top").name, "123")
        document.set_layer_name("top", 123)      # то же значение после str()
        self.assertEqual(document.revision, 1)
        document.set_layer_name("top", "123")    # строковый эквивалент
        self.assertEqual(document.revision, 1)

    def test_empty_name_is_allowed(self):
        document = stacked_document()
        document.set_layer_name("top", "")
        self.assertEqual(document.revision, 1)
        self.assertEqual(document.get_layer("top").name, "")
        document.set_layer_name("top", "")
        self.assertEqual(document.revision, 1)

    def test_unknown_layer_name_keeps_revision(self):
        document = stacked_document()
        before = document.revision
        with self.assertRaises(KeyError):
            document.set_layer_name("missing", "Нет")
        self.assertEqual(document.revision, before)

    def test_rename_does_not_change_render(self):
        document = stacked_document()
        renderer = CompositeRenderer()
        before_image = renderer.render(document)
        document.set_layer_name("top", "Переименованный верхний")
        document.set_layer_name("base", "Переименованный нижний")
        after_image = renderer.render(document)
        # Имя не влияет на композит, но отслеживается ревизией.
        self.assertEqual(before_image, after_image)
        self.assertEqual(document.revision, 2)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class LayerOrderTests(unittest.TestCase):
    def test_move_changes_order_and_increments_once(self):
        document = three_layer_document()
        expected_id = document.document_id
        self.assertEqual(layer_ids(document), ["base", "mid", "top"])
        result = document.move_layer("base", 2)
        self.assertIsNone(result)
        # Абсолютная целевая позиция в итоговом стеке.
        self.assertEqual(layer_ids(document), ["mid", "top", "base"])
        self.assertEqual(document.revision, 1)
        document.move_layer("base", 0)
        self.assertEqual(layer_ids(document), ["base", "mid", "top"])
        self.assertEqual(document.revision, 2)
        self.assertEqual(document.document_id, expected_id)

    def test_move_changes_render(self):
        document = stacked_document()
        renderer = CompositeRenderer()
        before_image = renderer.render(document)
        # Верхний непрозрачный синий слой закрывает красный нижний.
        self.assertEqual(before_image.pixelColor(0, 0), QColor("blue"))
        document.move_layer("top", 0)
        after_image = renderer.render(document)
        # Перестановка реально меняет композит: сверху теперь красный.
        self.assertNotEqual(before_image, after_image)
        self.assertEqual(after_image.pixelColor(0, 0), QColor("red"))
        self.assertEqual(document.revision, 1)

    def test_move_to_same_position_no_increment(self):
        document = stacked_document()
        document.move_layer("top", 1)    # top уже на позиции 1
        document.move_layer("base", 0)   # base уже на позиции 0
        self.assertEqual(document.revision, 0)
        self.assertEqual(layer_ids(document), ["base", "top"])

    def test_negative_index_raises_without_change(self):
        document = stacked_document()
        with self.assertRaises(IndexError):
            document.move_layer("top", -1)
        self.assertEqual(document.revision, 0)
        self.assertEqual(layer_ids(document), ["base", "top"])

    def test_index_out_of_range_raises_without_change(self):
        document = stacked_document()
        for index in (2, 99):
            with self.assertRaises(IndexError):
                document.move_layer("top", index)
        self.assertEqual(document.revision, 0)
        self.assertEqual(layer_ids(document), ["base", "top"])

    def test_non_integer_index_raises_type_error(self):
        document = stacked_document()
        for index in ("0", 1.5, None):
            with self.assertRaises(TypeError):
                document.move_layer("top", index)
        self.assertEqual(document.revision, 0)
        self.assertEqual(layer_ids(document), ["base", "top"])

    def test_unknown_layer_move_keeps_revision(self):
        document = stacked_document()
        with self.assertRaises(KeyError):
            document.move_layer("missing", 0)
        self.assertEqual(document.revision, 0)
        self.assertEqual(layer_ids(document), ["base", "top"])
        # Пустой документ: любой id неизвестен, ревизия не растёт.
        empty = PhotoDocument(rgba_image(4, 2, "green"), canvas_size=QSize(4, 2))
        with self.assertRaises(KeyError):
            empty.move_layer("any", 0)
        self.assertEqual(empty.revision, 0)

    def test_single_layer_move_is_noop(self):
        document = PhotoDocument(
            rgba_image(4, 2, "green"), canvas_size=QSize(4, 2),
            layers=[PhotoLayer(rgba_image(4, 2, "red"), layer_id="only")])
        document.move_layer("only", 0)
        self.assertEqual(document.revision, 0)
        self.assertEqual(layer_ids(document), ["only"])
        with self.assertRaises(IndexError):
            document.move_layer("only", 1)
        self.assertEqual(document.revision, 0)

    def test_move_preserves_layer_identity_and_content(self):
        document = three_layer_document()
        document.set_layer_opacity("mid", 0.5)
        layer_before = document.get_layer("mid")
        image_before = layer_before.image
        mask_before = layer_before.mask
        document.move_layer("mid", 2)
        self.assertEqual(document.revision, 2)
        self.assertEqual(layer_ids(document), ["base", "top", "mid"])
        layer_after = document.get_layer("mid")
        # Перестановка не копирует и не пересоздаёт слой.
        self.assertIs(layer_after, layer_before)
        self.assertEqual(layer_after.image, image_before)
        self.assertEqual(layer_after.mask, mask_before)
        self.assertEqual(layer_after.name, "Средний")
        self.assertIs(layer_after.visible, True)
        self.assertEqual(layer_after.opacity, 0.5)
        self.assertEqual(len(document.layers), 3)
        for layer_id in ("base", "mid", "top"):
            self.assertEqual(document.get_layer(layer_id).layer_id, layer_id)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class NameOrderCopyTests(unittest.TestCase):
    def test_copy_preserves_names_and_order(self):
        document = stacked_document()
        document.set_layer_name("top", "Верхний слой")
        document.move_layer("top", 0)
        self.assertEqual(document.revision, 2)
        clone = document.copy()
        self.assertEqual(clone.revision, 0)
        self.assertEqual(clone.source_revision, 2)
        self.assertEqual(clone.source_document_id, document.document_id)
        self.assertNotEqual(clone.document_id, document.document_id)
        self.assertEqual(layer_ids(clone), ["top", "base"])
        self.assertEqual(clone.get_layer("top").name, "Верхний слой")
        self.assertEqual(clone.get_layer("base").name, "Слой")

    def test_copy_fixes_source_revision_at_copy_time(self):
        document = stacked_document()
        document.set_layer_name("base", "Фон")
        clone = document.copy()
        self.assertEqual(clone.source_revision, 1)
        document.move_layer("base", 1)
        document.set_layer_name("top", "Передний")
        self.assertEqual(document.revision, 3)
        # Происхождение зафиксировано на момент копирования.
        self.assertEqual(clone.source_revision, 1)
        self.assertEqual(clone.revision, 0)

    def test_copy_chain_origin_preserved(self):
        root = stacked_document()
        branch = root.copy()
        branch.set_layer_name("top", "Ветка")
        branch.move_layer("top", 0)
        leaf = branch.copy()
        self.assertEqual(leaf.source_document_id, branch.document_id)
        self.assertEqual(leaf.source_revision, 2)
        self.assertEqual(leaf.origin_document_id, root.document_id)
        self.assertEqual(leaf.revision, 0)
        self.assertEqual(layer_ids(leaf), ["top", "base"])
        self.assertEqual(leaf.get_layer("top").name, "Ветка")


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class NameOrderIndependenceTests(unittest.TestCase):
    def test_clone_rename_independent(self):
        document = stacked_document()
        clone = document.copy()
        clone.set_layer_name("top", "Клон")
        self.assertEqual(clone.get_layer("top").name, "Клон")
        self.assertEqual(clone.revision, 1)
        # Оригинал не затронут правкой клона.
        self.assertEqual(document.get_layer("top").name, "Слой")
        self.assertEqual(document.revision, 0)
        # И наоборот: правка оригинала не меняет клон.
        document.set_layer_name("top", "Оригинал")
        self.assertEqual(document.revision, 1)
        self.assertEqual(clone.get_layer("top").name, "Клон")
        self.assertEqual(clone.revision, 1)

    def test_clone_move_independent(self):
        document = three_layer_document()
        clone = document.copy()
        clone.move_layer("base", 2)
        self.assertEqual(layer_ids(clone), ["mid", "top", "base"])
        self.assertEqual(clone.revision, 1)
        # Оригинал не затронут перестановкой в клоне.
        self.assertEqual(layer_ids(document), ["base", "mid", "top"])
        self.assertEqual(document.revision, 0)
        # И наоборот: перестановка оригинала не меняет клон.
        document.move_layer("top", 0)
        self.assertEqual(layer_ids(document), ["top", "base", "mid"])
        self.assertEqual(document.revision, 1)
        self.assertEqual(layer_ids(clone), ["mid", "top", "base"])
        self.assertEqual(clone.revision, 1)

    def test_other_documents_unaffected(self):
        first = stacked_document()
        second = stacked_document()
        first.set_layer_name("top", "Переименован")
        first.move_layer("top", 0)
        self.assertEqual(second.get_layer("top").name, "Слой")
        self.assertEqual(layer_ids(second), ["base", "top"])
        self.assertEqual(second.revision, 0)


if __name__ == "__main__":
    unittest.main()
