"""Идентичность, ревизия, происхождение и атомарность копии PhotoDocument (шаг 2.2).

Проверяются согласованные инварианты: уникальный неизменяемый document_id у
каждого экземпляра, монотонная ревизия с пятью точками инкремента и
content-guard, происхождение снимка (source_document_id/source_revision/
origin_document_id), отсутствие коллизий ключей (document_id, revision),
независимость экземпляров и атомарность copy(). Основная гарантия атомарности —
однопоточная дисциплина; проверка ревизии до/после copy() — лишь дополнительный
контроль реентерабельности. Прямая мутация слоя через get_layer() ревизией не
отслеживается и тестами не закрепляется как допустимая.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QRect, QRectF, QSize
    from PySide6.QtGui import QColor, QImage
except ImportError as error:
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = QRect = QRectF = QSize = QColor = QImage = None
else:
    DEPENDENCY_ERROR = None
    # Ошибки самих модулей проекта должны приводить к провалу тестов,
    # а не маскироваться под отсутствие тестовых зависимостей.
    from photo_document import CompositeRenderer, PhotoDocument, PhotoLayer
    from photo_export import prepare_export_image


def rgba_image(width, height, color):
    result = QImage(width, height, QImage.Format.Format_RGBA8888)
    result.fill(QColor(color))
    return result


def gray_image(width, height, value):
    result = QImage(width, height, QImage.Format.Format_Grayscale8)
    result.fill(value)
    return result


def gray_rows(image):
    """Пиксели Grayscale8 без выравнивания строк, независимая копия numpy."""
    rows = np.frombuffer(image.constBits(), dtype=np.uint8,
                         count=image.sizeInBytes())
    return rows.reshape(image.height(), image.bytesPerLine())[:, :image.width()].copy()


def sample_document():
    layers = [
        PhotoLayer(rgba_image(4, 2, "blue"), layer_id="a", mask=gray_image(4, 2, 100),
                   opacity=0.5, metadata={"k": [1]}),
        PhotoLayer(rgba_image(4, 2, "green"), layer_id="b", visible=False),
    ]
    return PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2), layers=layers,
                         composition_rect=QRectF(0.25, 0.5, 3.5, 1.25),
                         source_path="s.jpg", metadata={"nested": {"tags": ["doc"]}})


class _ReentrantMetadata:
    """Искусственный объект: его __deepcopy__ мутирует документ-источник.

    Используется только для проверки детектора реентерабельности в copy().
    В приложении метаданные — простые словари скаляров.
    """

    def __init__(self, document):
        self._document = document

    def __deepcopy__(self, memo):
        self._document.add_layer(
            PhotoLayer(rgba_image(4, 2, "yellow"), layer_id="intruder"))
        return _ReentrantMetadata(self._document)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class DocumentIdentityTests(unittest.TestCase):
    def test_document_id_is_unique_nonempty_string(self):
        first = sample_document()
        second = sample_document()
        for document in (first, second):
            self.assertIsInstance(document.document_id, str)
            self.assertTrue(document.document_id)
        self.assertNotEqual(first.document_id, second.document_id)

    def test_document_id_unique_for_same_source_path(self):
        first = PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2),
                              source_path="same.jpg")
        second = PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2),
                               source_path="same.jpg")
        self.assertEqual(first.source_path, second.source_path)
        self.assertNotEqual(first.document_id, second.document_id)

    def test_document_id_unique_from_working_copy(self):
        first = PhotoDocument.from_working_copy(rgba_image(4, 2, "red"),
                                                rgba_image(4, 2, "blue"))
        second = PhotoDocument.from_working_copy(rgba_image(4, 2, "red"),
                                                 rgba_image(4, 2, "blue"))
        self.assertNotEqual(first.document_id, second.document_id)

    def test_document_id_stable_across_reads(self):
        document = sample_document()
        expected = document.document_id
        for _ in range(3):
            _ = document.original_image, document.layers, document.metadata
            _ = document.canvas_size, document.composition_rect
        self.assertEqual(document.document_id, expected)

    def test_identity_properties_have_no_setter(self):
        document = sample_document()
        for attribute in ("document_id", "revision", "source_document_id",
                          "source_revision", "origin_document_id"):
            with self.subTest(property=attribute):
                with self.assertRaises(AttributeError):
                    setattr(document, attribute, "x")


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class DocumentProvenanceTests(unittest.TestCase):
    def test_fresh_document_provenance_is_none(self):
        empty = PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2))
        with_layers = sample_document()
        working = PhotoDocument.from_working_copy(rgba_image(4, 2, "red"),
                                                  rgba_image(4, 2, "blue"))
        for document in (empty, with_layers, working):
            with self.subTest(document=document.document_id):
                self.assertIsNone(document.source_document_id)
                self.assertIsNone(document.source_revision)
                self.assertIsNone(document.origin_document_id)

    def test_copy_gets_new_id_and_zero_revision(self):
        original = sample_document()
        original.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        clone = original.copy()
        self.assertIsNot(clone, original)
        self.assertNotEqual(clone.document_id, original.document_id)
        self.assertEqual(clone.revision, 0)

    def test_copy_records_source_provenance(self):
        original = sample_document()
        original.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        original.replace_layer_mask("a", gray_image(4, 2, 200))
        expected_revision = original.revision
        clone = original.copy()
        self.assertEqual(clone.source_document_id, original.document_id)
        self.assertEqual(clone.source_revision, expected_revision)
        self.assertEqual(clone.origin_document_id, original.document_id)

    def test_copy_of_copy_keeps_root_origin(self):
        a = sample_document()
        a.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        b = a.copy()
        b.replace_layer_mask("a", gray_image(4, 2, 200))
        c = b.copy()
        # Непосредственный родитель — B, первоначальный корень — A.
        self.assertEqual(c.source_document_id, b.document_id)
        self.assertEqual(c.source_revision, b.revision)
        self.assertEqual(c.origin_document_id, a.document_id)
        self.assertNotEqual(c.origin_document_id, b.document_id)
        # Происхождение B не изменилось.
        self.assertEqual(b.source_document_id, a.document_id)
        self.assertEqual(b.source_revision, 1)
        self.assertEqual(b.origin_document_id, a.document_id)

    def test_provenance_frozen_after_original_mutation(self):
        original = sample_document()
        original.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        clone = original.copy()
        frozen = (clone.source_document_id, clone.source_revision,
                  clone.origin_document_id)
        original.replace_layer_mask("a", gray_image(4, 2, 200))
        original.add_layer(PhotoLayer(rgba_image(4, 2, "white"), layer_id="c"))
        self.assertEqual((clone.source_document_id, clone.source_revision,
                          clone.origin_document_id), frozen)

    def test_provenance_frozen_after_copy_mutation(self):
        original = sample_document()
        clone = original.copy()
        frozen = (clone.source_document_id, clone.source_revision,
                  clone.origin_document_id)
        clone.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        clone.add_layer(PhotoLayer(rgba_image(4, 2, "white"), layer_id="c"))
        self.assertEqual((clone.source_document_id, clone.source_revision,
                          clone.origin_document_id), frozen)
        # Ревизия оригинала не затронута правками клона.
        self.assertEqual(original.revision, 0)

    def test_multiple_copies_same_revision_distinct_ids(self):
        original = sample_document()
        original.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        first = original.copy()
        second = original.copy()
        self.assertNotEqual(first.document_id, second.document_id)
        self.assertEqual(first.source_document_id, second.source_document_id)
        self.assertEqual(first.source_revision, second.source_revision)
        self.assertEqual(first.origin_document_id, second.origin_document_id)
        self.assertNotEqual((first.document_id, first.revision),
                            (second.document_id, second.revision))

    def test_copy_provenance_matches_source_not_identity(self):
        original = sample_document()
        snapshot = original.copy()
        self.assertEqual(snapshot.source_document_id, original.document_id)
        self.assertIsNot(snapshot, original)
        self.assertNotEqual(snapshot.document_id, original.document_id)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class DocumentRevisionInitialTests(unittest.TestCase):
    def test_initial_revision_zero_empty(self):
        document = PhotoDocument(rgba_image(4, 2, "red"), canvas_size=QSize(4, 2))
        self.assertEqual(document.revision, 0)

    def test_initial_revision_zero_with_layers(self):
        self.assertEqual(sample_document().revision, 0)

    def test_initial_revision_zero_from_working_copy(self):
        document = PhotoDocument.from_working_copy(rgba_image(4, 2, "red"),
                                                   rgba_image(4, 2, "blue"))
        self.assertEqual(document.revision, 0)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class DocumentRevisionIncrementTests(unittest.TestCase):
    def test_add_layer_increments(self):
        document = sample_document()
        document.add_layer(PhotoLayer(rgba_image(4, 2, "white"), layer_id="c"))
        self.assertEqual(document.revision, 1)

    def test_remove_layer_increments(self):
        document = sample_document()
        document.remove_layer("a")
        self.assertEqual(document.revision, 1)

    def test_replace_layer_image_increments_on_change(self):
        document = sample_document()
        document.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        self.assertEqual(document.revision, 1)

    def test_replace_layer_mask_increments_on_change(self):
        document = sample_document()
        document.replace_layer_mask("a", gray_image(4, 2, 200))
        self.assertEqual(document.revision, 1)

    def test_replace_layer_mask_region_increments_on_change(self):
        document = sample_document()
        document.replace_layer_mask_region("a", QRect(0, 0, 2, 1),
                                           np.full((1, 2), 200, dtype=np.uint8))
        self.assertEqual(document.revision, 1)

    def test_sequential_mutations_accumulate(self):
        document = sample_document()
        document.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        document.replace_layer_mask("a", gray_image(4, 2, 200))
        document.add_layer(PhotoLayer(rgba_image(4, 2, "white"), layer_id="c"))
        document.remove_layer("c")
        document.replace_layer_mask_region("a", QRect(0, 0, 1, 1),
                                           np.full((1, 1), 50, dtype=np.uint8))
        self.assertEqual(document.revision, 5)

    def test_revision_monotonic_series(self):
        document = sample_document()
        previous = document.revision
        rng = np.random.default_rng(11)
        for _ in range(100):
            value = int(rng.integers(0, 256))
            current = document.get_layer("a").mask.pixelColor(0, 0).red()
            if value == current:
                value = (value + 1) % 256
            document.replace_layer_mask_region(
                "a", QRect(0, 0, 1, 1), np.full((1, 1), value, dtype=np.uint8))
            self.assertEqual(document.revision, previous + 1)
            previous = document.revision
        self.assertEqual(document.revision, 100)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class DocumentRevisionNoBumpTests(unittest.TestCase):
    def test_reads_do_not_increment(self):
        document = sample_document()
        before = document.revision
        _ = document.original_image
        _ = document.canvas_size
        _ = document.composition_rect
        _ = document.source_path
        _ = document.metadata
        _ = document.layers
        _ = document.get_layer("a")
        _ = document.document_id
        _ = document.source_document_id
        self.assertEqual(document.revision, before)

    def test_render_does_not_increment(self):
        document = sample_document()
        before = document.revision
        renderer = CompositeRenderer()
        renderer.render(document)
        renderer.render_region(document, QRect(0, 0, 2, 1))
        self.assertEqual(document.revision, before)

    def test_copy_does_not_increment_source(self):
        document = sample_document()
        before = document.revision
        clone = document.copy()
        self.assertEqual(document.revision, before)
        self.assertEqual(clone.revision, 0)

    def test_failed_add_layer_keeps_revision(self):
        document = sample_document()
        before = document.revision
        with self.assertRaises(ValueError):
            document.add_layer(PhotoLayer(rgba_image(4, 2, "white"), layer_id="a"))
        with self.assertRaises(TypeError):
            document.add_layer("not a layer")
        with self.assertRaises(ValueError):
            document.add_layer(PhotoLayer(rgba_image(5, 2, "white"), layer_id="c"))
        self.assertEqual(document.revision, before)

    def test_failed_remove_keeps_revision(self):
        document = sample_document()
        before = document.revision
        with self.assertRaises(KeyError):
            document.remove_layer("missing")
        self.assertEqual(document.revision, before)

    def test_failed_replace_image_keeps_revision(self):
        document = sample_document()
        before = document.revision
        with self.assertRaises(ValueError):
            document.replace_layer_image("a", rgba_image(5, 2, "yellow"))
        with self.assertRaises(ValueError):
            document.replace_layer_image("a", QImage())
        with self.assertRaises(KeyError):
            document.replace_layer_image("missing", rgba_image(4, 2, "yellow"))
        self.assertEqual(document.revision, before)

    def test_failed_replace_mask_keeps_revision(self):
        document = sample_document()
        before = document.revision
        with self.assertRaises(ValueError):
            document.replace_layer_mask("a", gray_image(5, 2, 1))
        with self.assertRaises(KeyError):
            document.replace_layer_mask("missing", gray_image(4, 2, 1))
        self.assertEqual(document.revision, before)

    def test_failed_replace_region_keeps_revision(self):
        document = sample_document()
        before = document.revision
        with self.assertRaises(ValueError):
            document.replace_layer_mask_region("a", QRect(2, 0, 3, 1),
                                               np.zeros((1, 3), dtype=np.uint8))
        with self.assertRaises(ValueError):
            document.replace_layer_mask_region("a", QRect(0, 0, 1, 1),
                                               np.zeros((1, 1), dtype=np.int16))
        with self.assertRaises(KeyError):
            document.replace_layer_mask_region("missing", QRect(0, 0, 1, 1),
                                               np.zeros((1, 1), dtype=np.uint8))
        self.assertEqual(document.revision, before)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class DocumentContentGuardTests(unittest.TestCase):
    def test_identical_image_no_increment(self):
        document = sample_document()
        before = document.revision
        same = document.get_layer("a").image
        document.replace_layer_image("a", same)
        self.assertEqual(document.revision, before)

    def test_identical_mask_no_increment(self):
        document = sample_document()
        before = document.revision
        same_mask = document.get_layer("a").mask
        document.replace_layer_mask("a", same_mask)
        self.assertEqual(document.revision, before)

    def test_identical_region_no_increment(self):
        document = sample_document()
        before = document.revision
        patch = np.full((1, 2), 100, dtype=np.uint8)
        document.replace_layer_mask_region("a", QRect(1, 0, 2, 1), patch)
        self.assertEqual(document.revision, before)

    def test_same_pixels_different_format_increments(self):
        document = sample_document()
        before = document.revision
        rgb = QImage(4, 2, QImage.Format.Format_RGB888)
        rgb.fill(QColor("blue"))
        document.replace_layer_image("a", rgb)
        self.assertEqual(document.revision, before + 1)

    def test_region_odd_width_stride_correct(self):
        layer = PhotoLayer(rgba_image(7, 5, "red"), layer_id="a",
                           mask=gray_image(7, 5, 40))
        document = PhotoDocument(rgba_image(7, 5, "red"), canvas_size=QSize(7, 5),
                                 layers=[layer])
        before = document.revision
        rng = np.random.default_rng(7)
        patch = rng.integers(0, 256, (2, 3), dtype=np.uint8)
        document.replace_layer_mask_region("a", QRect(2, 1, 3, 2), patch)
        self.assertEqual(document.revision, before + 1)
        expected = np.full((5, 7), 40, dtype=np.uint8)
        expected[1:3, 2:5] = patch
        np.testing.assert_array_equal(gray_rows(document.get_layer("a").mask), expected)
        # Повторный идентичный патч не увеличивает ревизию.
        document.replace_layer_mask_region("a", QRect(2, 1, 3, 2), patch)
        self.assertEqual(document.revision, before + 1)


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class DocumentIndependenceTests(unittest.TestCase):
    def test_independent_revisions_diverge(self):
        original = sample_document()
        clone = original.copy()
        original.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        self.assertEqual(original.revision, 1)
        self.assertEqual(clone.revision, 0)
        clone.replace_layer_mask("a", gray_image(4, 2, 200))
        self.assertEqual(clone.revision, 1)
        self.assertEqual(original.revision, 1)
        self.assertEqual(clone.source_revision, 0)

    def test_no_key_collisions_in_family(self):
        a = sample_document()
        keys = {(a.document_id, a.revision)}
        a.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        keys.add((a.document_id, a.revision))
        b = a.copy()
        keys.add((b.document_id, b.revision))
        b.replace_layer_image("a", rgba_image(4, 2, "white"))
        keys.add((b.document_id, b.revision))
        c = b.copy()
        keys.add((c.document_id, c.revision))
        d = a.copy()
        keys.add((d.document_id, d.revision))
        # A и B доведены до одинаковой ревизии, но ключи различны.
        self.assertEqual(a.revision, b.revision)
        self.assertNotEqual(a.document_id, b.document_id)
        self.assertNotEqual((a.document_id, a.revision), (b.document_id, b.revision))
        self.assertEqual(len(keys), 6)

    def test_add_remove_does_not_rollback_revision(self):
        document = sample_document()
        document.add_layer(PhotoLayer(rgba_image(4, 2, "white"), layer_id="c"))
        document.remove_layer("c")
        self.assertEqual(document.revision, 2)

    def test_identity_vs_provenance_comparison(self):
        original = sample_document()
        snapshot = original.copy()
        self.assertEqual(snapshot.source_document_id, original.document_id)
        self.assertIsNot(snapshot, original)
        self.assertNotEqual(snapshot.document_id, original.document_id)
        self.assertNotEqual((snapshot.document_id, snapshot.revision),
                            (original.document_id, original.revision))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class DocumentCopyAtomicityTests(unittest.TestCase):
    def test_copy_content_matches_source_revision(self):
        document = sample_document()
        document.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        document.replace_layer_mask("b", gray_image(4, 2, 222))
        expected_revision = document.revision
        clone = document.copy()
        self.assertEqual(clone.source_revision, expected_revision)
        self.assertEqual(clone.revision, 0)
        self.assertNotEqual(clone.document_id, document.document_id)
        self.assertEqual(clone.original_image, document.original_image)
        self.assertEqual(clone.canvas_size, document.canvas_size)
        self.assertEqual(clone.composition_rect, document.composition_rect)
        self.assertEqual(clone.source_path, document.source_path)
        self.assertEqual(clone.metadata, document.metadata)
        self.assertEqual(len(clone.layers), len(document.layers))
        for source, target in zip(document.layers, clone.layers):
            with self.subTest(layer=source.layer_id):
                self.assertEqual(target.image, source.image)
                self.assertEqual(target.mask, source.mask)
                self.assertEqual(target.name, source.name)
                self.assertEqual(target.layer_id, source.layer_id)
                self.assertEqual(target.visible, source.visible)
                self.assertEqual(target.opacity, source.opacity)
                self.assertEqual(target.metadata, source.metadata)

    def test_copy_series_each_matches_its_revision(self):
        document = sample_document()
        clones = []
        for color in ("yellow", "white", "cyan"):
            document.replace_layer_image("a", rgba_image(4, 2, color))
            clone = document.copy()
            self.assertEqual(clone.source_revision, document.revision)
            self.assertEqual(clone.get_layer("a").image.pixelColor(0, 0), QColor(color))
            clones.append(clone)
        self.assertEqual([clone.source_revision for clone in clones], [1, 2, 3])

    def test_source_id_and_revision_single_snapshot(self):
        document = sample_document()
        document.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        expected_id = document.document_id
        expected_revision = document.revision
        clone = document.copy()
        self.assertEqual(clone.source_document_id, expected_id)
        self.assertEqual(clone.source_revision, expected_revision)

    def test_reentrancy_guard_raises(self):
        document = sample_document()
        # Искусственная реентерабельность через метаданные (в приложении не
        # используется): __deepcopy__ мутирует источник во время копирования.
        document._metadata["evil"] = _ReentrantMetadata(document)
        with self.assertRaises(RuntimeError):
            document.copy()

    def test_copy_of_copy_atomicity(self):
        a = sample_document()
        a.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        b = a.copy()
        b.replace_layer_mask("a", gray_image(4, 2, 200))
        expected_b_revision = b.revision
        c = b.copy()
        self.assertEqual(c.source_revision, expected_b_revision)
        self.assertEqual(c.source_document_id, b.document_id)
        self.assertEqual(c.origin_document_id, a.document_id)
        self.assertEqual(c.get_layer("a").mask, b.get_layer("a").mask)
        self.assertEqual(b.revision, expected_b_revision)

    def test_export_snapshot_does_not_change_working_revision(self):
        document = sample_document()
        document.replace_layer_image("a", rgba_image(4, 2, "yellow"))
        before = document.revision
        image = prepare_export_image(document, 4, 2, "px", 300, image_format="png")
        self.assertFalse(image.isNull())
        self.assertEqual(document.revision, before)


if __name__ == "__main__":
    unittest.main()
