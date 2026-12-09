"""Этап 1: правильная фиксация каждого мазка пластики и корректность Undo/Redo.

Критерии приёмки (принятая спецификация Этапа 1):

 1. каждый завершённый мазок = отдельная запись истории «Пластика»;
 2. Undo отменяет ровно один мазок; последовательный Undo снимает мазки по одному;
 3. Redo восстанавливает мазки по одному и в исходном порядке;
 4. повторные последовательности Undo/Redo стабильны (бит-в-бит рендера);
 5. после Undo + новый мазок повтор (Redo) не возвращает отменённые мазки;
 6. Ctrl+Z во время рисования: один Ctrl+Z завершает текущий жест и отменяет
    только этот мазок, предыдущие мазки нетронуты;
 7. переходы между инструментами/вкладками и сохранение/открытие проекта
    не ломают историю пластики (мазок не теряется, не дублируется и не
    сливается с соседним).

Дополнительно проверяются «длинная последовательность» мазков и восстановление
истории из снимка сессии. Формат проекта не меняется: в файле по-прежнему
хранится документ без истории (история переживает только in-memory сессию).
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

DEPENDENCY_ERROR = None
try:
    import numpy as np
    from PySide6.QtCore import QEvent, QPoint, QRectF, QSettings, Qt
    from PySide6.QtGui import QImage, QKeySequence
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from unittest.mock import patch
except ImportError as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
    np = None
else:
    from develop_engine import qimage_to_rgba
    from document_history import RecipeReplaceStep, WarpDeltaStep
    from layer_recipe import RECIPE_KEY, default_recipe
    from photo_document import CompositeRenderer, PhotoDocument
    from processing_controller import ProcessingController
    import psphoto
    import gegl_warp_backend as gegl_backend

    def _identity_gegl_process(rgba, recipe, *, diagnostic=False):
        pixels = np.ascontiguousarray(rgba, dtype=np.uint8)
        return pixels.copy(), np.zeros((*pixels.shape[:2], 2), dtype=np.float32)

    _GEGL_TEST_PATCHES = [
        patch.object(gegl_backend, "availability", return_value=(True, "test ABI v2")),
        patch.object(gegl_backend, "process_rgba", side_effect=_identity_gegl_process),
    ]

    # main.py на не-Windows платформе требует заглушки thumbnail_provider
    # (паттерн из test_layer_mouse_interaction).
    if sys.platform != "win32" and "main" not in sys.modules:
        import types
        _thumb_stub = types.ModuleType("thumbnail_provider")
        _thumb_stub.get_thumbnail = lambda *args, **kwargs: None
        _orig_thumb = sys.modules.get("thumbnail_provider")
        sys.modules["thumbnail_provider"] = _thumb_stub
        try:
            import main as studio  # noqa: F401
        finally:
            if _orig_thumb is None:
                sys.modules.pop("thumbnail_provider", None)
            else:
                sys.modules["thumbnail_provider"] = _orig_thumb
    else:
        import main as studio  # noqa: F401

# Координаты вкладок/кнопок общего окна (как в test_layer_mouse_interaction).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def setUpModule():
    for _patch in globals().get("_GEGL_TEST_PATCHES", ()):
        _patch.start()


def tearDownModule():
    for _patch in globals().get("_GEGL_TEST_PATCHES", ()):
        _patch.stop()


def gradient(width, height, alpha=255):
    yy, xx = np.mgrid[0:height, 0:width]
    px = np.zeros((height, width, 4), np.uint8)
    px[:, :, 0] = (xx * 255 // max(1, width - 1)).astype(np.uint8)
    px[:, :, 1] = (yy * 255 // max(1, height - 1)).astype(np.uint8)
    px[:, :, 2] = 128
    px[:, :, 3] = alpha
    return QImage(px.data, width, height, px.strides[0],
                  QImage.Format.Format_RGBA8888).copy()


def make_controller(width=96, height=64):
    photo = gradient(width, height)
    doc = PhotoDocument.from_working_copy(photo, photo.copy())
    controller = ProcessingController()
    controller.set_document(doc)
    return controller, doc


def stroke(controller, segments=1, shift=0.0, radius=12.0, strength=18.0):
    """Штампует сегменты одного мазка БЕЗ открытия жеста (внутри жеста)."""
    x = 18.0 + shift
    y = 22.0
    for i in range(segments):
        controller.add_warp_stroke(
            x + i * 5.0, y + i * 2.0,
            x + i * 5.0 + 5.0, y + i * 2.0 + 2.0,
            radius, strength,
        )


def gesture(controller, segments=2, shift=0.0, radius=12.0, strength=18.0):
    """Один пользовательский мазок: press → сегменты → release."""
    controller.begin_warp_gesture()
    stroke(controller, segments, shift, radius, strength)
    return controller.end_warp_gesture()


def committed_recipe(controller, layer_id="working-image"):
    layer = controller.document().get_layer(layer_id)
    return layer.metadata.get(RECIPE_KEY)


def stroke_count(controller, layer_id="working-image"):
    recipe = committed_recipe(controller, layer_id)
    if recipe is None:
        return 0
    return len((recipe.get("warp") or {}).get("strokes") or [])


def active_labels(controller):
    """Метки применённой части истории (без хвоста redo)."""
    history = controller.history()
    return history.labels()[:history.index()]


def snapshot(controller):
    """Бит-в-бит рендер документа свежим рендерером (без кэшей контроллера)."""
    return qimage_to_rgba(CompositeRenderer().render(controller.document()))


def make_portrait(width=240, height=300):
    from PySide6.QtGui import QColor, QPainter
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(235, 240, 245, 255))
    painter = QPainter(image)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(195, 130, 105, 255))
    painter.drawEllipse(85, 55, 70, 90)
    painter.drawRect(55, 140, 130, 160)
    painter.end()
    return image


def view_pos(view, doc_x, doc_y):
    from PySide6.QtCore import QPointF
    from layer_interaction import document_to_view
    pt = document_to_view(view.image_rect, view.pixmap.size(),
                          QPointF(doc_x, doc_y))
    assert pt is not None
    return QPoint(int(round(pt.x())), int(round(pt.y())))


def drag_on_view(view, start_doc, end_doc):
    p0 = view_pos(view, *start_doc)
    p1 = view_pos(view, *end_doc)
    mid = QPoint((p0.x() + p1.x()) // 2, (p0.y() + p1.y()) // 2)
    QTest.mousePress(view, Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, p0)
    QTest.mouseMove(view, mid)
    QTest.mouseMove(view, p1)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier, p1)
    QApplication.processEvents()


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class WarpGestureHistoryTests(unittest.TestCase):
    """Контроллерный уровень: жест мазка, записи истории, Undo/Redo."""

    # ---- критерий 1 -----------------------------------------------------

    def test_single_gesture_single_entry(self):
        controller, _ = make_controller()
        gesture(controller, segments=3)
        history = controller.history()
        self.assertEqual(history.labels(), ["Пластика"])
        self.assertEqual(history.index(), 1)
        self.assertEqual(stroke_count(controller), 1)
        self.assertEqual(len(committed_recipe(controller)["warp"]["strokes"][0]["points"]), 4)
        self.assertFalse(controller.has_pending("working-image"))
        self.assertFalse(controller.is_warp_gesture_open())
        # Запись состоит из компактной дельты пластики, а не полной замены.
        for entry in history.entries():
            for step in entry.steps:
                self.assertIsInstance(step, WarpDeltaStep)

    def test_three_mouse_events_in_one_gesture_are_one_recipe_stroke(self):
        controller, _ = make_controller()
        controller.begin_warp_gesture()
        controller.begin_warp_stroke(18.0, 22.0, 12.0, 18.0)
        controller.add_warp_point(23.0, 24.0)
        controller.add_warp_point(28.0, 26.0)
        controller.end_warp_gesture()
        self.assertEqual(stroke_count(controller), 1)
        path = committed_recipe(controller)["warp"]["strokes"][0]
        self.assertEqual(path["points"], [[18.0, 22.0], [23.0, 24.0], [28.0, 26.0]])
        self.assertEqual(controller.history().labels(), ["Пластика"])
        self.assertEqual(controller.history().index(), 1)

    def test_empty_click_undo_does_not_undo_previous_stroke(self):
        controller, _ = make_controller()
        gesture(controller, segments=2)
        before = snapshot(controller)
        controller.begin_warp_gesture()
        controller.begin_warp_stroke(40.0, 30.0, 12.0, 18.0)
        self.assertFalse(controller.undo())
        self.assertFalse(controller.is_warp_gesture_open())
        self.assertEqual(stroke_count(controller), 1)
        self.assertEqual(controller.history().index(), 1)
        self.assertTrue(np.array_equal(before, snapshot(controller)))

    def test_three_gestures_three_entries(self):
        controller, _ = make_controller()
        for k in range(3):
            gesture(controller, segments=2, shift=k * 12.0)
        history = controller.history()
        self.assertEqual(history.labels(), ["Пластика"] * 3)
        self.assertEqual(history.index(), 3)
        self.assertEqual(stroke_count(controller), 3)

    # ---- критерии 2 и 3 -------------------------------------------------

    def test_undo_redo_by_single_strokes(self):
        controller, _ = make_controller()
        for k in range(3):
            gesture(controller, segments=2, shift=k * 12.0)
        self.assertEqual(stroke_count(controller), 3)

        self.assertTrue(controller.undo())
        self.assertEqual(stroke_count(controller), 2)
        self.assertEqual(controller.history().index(), 2)

        self.assertTrue(controller.undo())
        self.assertEqual(stroke_count(controller), 1)
        self.assertEqual(controller.history().index(), 1)

        self.assertTrue(controller.undo())
        self.assertEqual(stroke_count(controller), 0)
        self.assertEqual(controller.history().index(), 0)
        self.assertIsNone(committed_recipe(controller))

        self.assertTrue(controller.redo())
        self.assertEqual(stroke_count(controller), 1)
        self.assertTrue(controller.redo())
        self.assertEqual(stroke_count(controller), 2)
        self.assertTrue(controller.redo())
        self.assertEqual(stroke_count(controller), 3)
        self.assertEqual(controller.history().labels(), ["Пластика"] * 3)
        self.assertFalse(controller.history().can_redo())
        self.assertFalse(controller.redo())

    # ---- критерии 4 и 5 -------------------------------------------------

    def test_repeated_undo_redo_sequence_is_bit_exact(self):
        controller, _ = make_controller()
        initial = snapshot(controller)
        self.assertTrue(np.array_equal(
            initial, snapshot(controller)))

        for k in range(6):
            gesture(controller, segments=2, shift=k * 9.0)
        after_all = snapshot(controller)
        self.assertTrue(np.array_equal(
            after_all, snapshot(controller)))

        for _ in range(6):
            self.assertTrue(controller.undo())
        undone = snapshot(controller)
        self.assertTrue(np.array_equal(initial, undone),
                        "после полной отмены рендер не совпал с исходным")
        self.assertEqual(stroke_count(controller), 0)

        for _ in range(6):
            self.assertTrue(controller.redo())
        redone = snapshot(controller)
        self.assertTrue(np.array_equal(after_all, redone),
                        "после повтора рендер не совпал с состоянием до отмены")
        self.assertEqual(stroke_count(controller), 6)

        # Повторный цикл — стабильность повторных последовательностей.
        for _ in range(6):
            self.assertTrue(controller.undo())
        for _ in range(6):
            self.assertTrue(controller.redo())
        self.assertTrue(np.array_equal(
            after_all, snapshot(controller)))

    def test_new_stroke_after_undo_clears_redo(self):
        controller, _ = make_controller()
        for k in range(3):
            gesture(controller, segments=2, shift=k * 12.0)
        self.assertTrue(controller.undo())
        self.assertEqual(stroke_count(controller), 2)
        self.assertTrue(controller.history().can_redo())

        gesture(controller, segments=2, shift=99.0)
        history = controller.history()
        # Отменённые мазки не вернулись: отредактированный мазок в конце.
        self.assertEqual(stroke_count(controller), 3)
        self.assertEqual(history.labels(), ["Пластика"] * 3)
        self.assertFalse(history.can_redo())
        self.assertFalse(controller.redo())
        self.assertEqual(stroke_count(controller), 3)

        # Отмена после нового мазка снимает только его.
        self.assertTrue(controller.undo())
        self.assertEqual(stroke_count(controller), 2)

    def test_jump_to_history_among_strokes(self):
        controller, _ = make_controller()
        for k in range(4):
            gesture(controller, segments=2, shift=k * 12.0)
        self.assertTrue(controller.jump_to_history(2))
        self.assertEqual(stroke_count(controller), 2)
        self.assertEqual(controller.history().index(), 2)
        self.assertTrue(controller.jump_to_history(4))
        self.assertEqual(stroke_count(controller), 4)
        self.assertTrue(controller.jump_to_history(1))
        self.assertEqual(stroke_count(controller), 1)
        # Прыжок не удаляет записи: полный список меток сохраняется.
        self.assertEqual(controller.history().labels(), ["Пластика"] * 4)
        self.assertEqual(active_labels(controller), ["Пластика"])

    # ---- критерий 6: Ctrl+Z во время рисования --------------------------

    def test_undo_during_gesture_cancels_only_current_stroke(self):
        controller, _ = make_controller()
        # Два завершённых мазка.
        gesture(controller, segments=2, shift=0.0)
        gesture(controller, segments=2, shift=20.0)
        self.assertEqual(stroke_count(controller), 2)

        # Третий мазок начат, но не завершён (кнопка мыши ещё нажата).
        controller.begin_warp_gesture()
        stroke(controller, segments=3, shift=40.0)
        self.assertEqual(stroke_count(controller), 2)  # pending мазок не закреплён

        # Один Ctrl+Z: жест завершается, отменяется ровно он.
        self.assertTrue(controller.undo())
        self.assertFalse(controller.is_warp_gesture_open())
        self.assertEqual(controller.history().index(), 2)
        self.assertEqual(active_labels(controller), ["Пластика"] * 2)
        self.assertEqual(stroke_count(controller), 2,
                         "предыдущие мазки должны остаться нетронутыми")
        self.assertTrue(controller.history().can_undo())

        # Release приходит ПОСЛЕ Ctrl+Z: мусорная запись не создаётся.
        self.assertIsNone(controller.end_warp_gesture())
        self.assertEqual(controller.history().index(), 2)
        self.assertEqual(active_labels(controller), ["Пластика"] * 2)
        self.assertEqual(stroke_count(controller), 2)

        # Красный хвост после Ctrl+Z сохранён: повтор возвращает мазок целиком.
        self.assertTrue(controller.redo())
        self.assertEqual(controller.history().index(), 3)
        self.assertEqual(stroke_count(controller), 3)
        self.assertEqual(controller.history().labels(), ["Пластика"] * 3)

    def test_api_stamps_without_gesture_commit_as_own_entry(self):
        """Прямой API без мышного обработчика: прежняя pending-семантика.

        UI оборачивает мышиный мазок press/release в отдельную запись истории.
        Прямые вызовы API вне жеста сохраняют pending-семантику, но всё равно
        создают канонический GEGL points-путь.
        """
        controller, _ = make_controller()
        gesture(controller, segments=2, shift=0.0)

        stroke(controller, segments=2, shift=50.0)
        self.assertTrue(controller.has_pending("working-image"))
        controller.end_warp_gesture()
        history = controller.history()
        self.assertEqual(active_labels(controller), ["Пластика", "Пластика"])
        self.assertEqual(history.index(), 2)
        self.assertEqual(stroke_count(controller), 3)
        self.assertFalse(history.can_redo())

        self.assertTrue(controller.undo())
        self.assertEqual(stroke_count(controller), 1)
        self.assertTrue(controller.redo())
        self.assertEqual(stroke_count(controller), 3)

    # ---- критерий 7: инструменты, вкладки, сессия, проект ---------------

    def test_tool_switch_during_gesture_commits_stroke(self):
        controller, _ = make_controller()
        gesture(controller, segments=2, shift=0.0)
        controller.begin_warp_gesture()
        stroke(controller, segments=2, shift=20.0)

        controller.set_active_tool(None)
        self.assertFalse(controller.is_warp_gesture_open())
        self.assertEqual(controller.history().labels(), ["Пластика"] * 2)
        self.assertEqual(stroke_count(controller), 2)
        self.assertFalse(controller.has_pending("working-image"))

        # Повторное переключение ничего не добавляет.
        controller.set_active_tool(None)
        self.assertEqual(controller.history().index(), 2)

    def test_tab_switch_during_gesture_commits_stroke(self):
        controller, _ = make_controller()
        gesture(controller, segments=2, shift=0.0)
        controller.begin_warp_gesture()
        stroke(controller, segments=2, shift=20.0)

        controller.set_active_section("eraser")
        self.assertFalse(controller.is_warp_gesture_open())
        self.assertEqual(controller.history().labels(), ["Пластика"] * 2)
        self.assertEqual(stroke_count(controller), 2)

        controller.set_active_section("warp")
        self.assertEqual(controller.history().index(), 2)

    def test_capture_restore_session_keeps_history(self):
        controller, _ = make_controller()
        gesture(controller, segments=2, shift=0.0)
        gesture(controller, segments=2, shift=20.0)
        session = controller.capture_session()

        restored = ProcessingController()
        restored.restore_session(session)
        history = restored.history()
        self.assertEqual(history.labels(), ["Пластика"] * 2)
        self.assertEqual(history.index(), 2)
        self.assertEqual(stroke_count(restored), 2)
        # История работает и после восстановления сессии.
        self.assertTrue(restored.undo())
        self.assertEqual(stroke_count(restored), 1)
        self.assertTrue(restored.redo())
        self.assertEqual(stroke_count(restored), 2)

    def test_project_save_reopen_keeps_result_and_history_works(self):
        controller, doc = make_controller()
        gesture(controller, segments=2, shift=0.0)
        gesture(controller, segments=2, shift=20.0)
        before = snapshot(controller)

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "project.psphoto")
            psphoto.save_psphoto(path, doc)
            payload = psphoto.read_psphoto(path)
            reopened = psphoto.build_document(payload)

        # Результат пластики в рецепте переживает переоткрытие (бит-в-бит).
        fresh = ProcessingController()
        fresh.set_document(reopened)
        self.assertEqual(stroke_count(fresh), 2)
        self.assertTrue(np.array_equal(before, snapshot(fresh)),
                        "после переоткрытия рендер не совпал")
        # Формат проекта не меняется: история на диск по-прежнему не пишется.
        self.assertEqual(fresh.history().labels(), [])

        # Новый мазок после открытия создаёт запись и отменяется/повторяется.
        gesture(fresh, segments=1)
        self.assertEqual(fresh.history().labels(), ["Пластика"])
        self.assertEqual(stroke_count(fresh), 3)
        self.assertTrue(fresh.undo())
        self.assertEqual(stroke_count(fresh), 2)
        self.assertTrue(fresh.redo())
        self.assertEqual(stroke_count(fresh), 3)

    def test_segment_api_without_gesture_stores_canonical_gegl_path(self):
        # API сохраняет pending-семантику и только GEGL-compatible recipe data.
        controller, _ = make_controller()
        stroke(controller, segments=2)
        self.assertTrue(controller.has_pending("working-image"))
        self.assertEqual(controller.history().index(), 0)
        self.assertTrue(controller.accept_pending_as_history())
        self.assertEqual(controller.history().labels(), ["Пластика"])
        self.assertEqual(stroke_count(controller), 2)
        strokes = committed_recipe(controller)["warp"]["strokes"]
        self.assertTrue(all("points" in item for item in strokes))
        self.assertTrue(controller.undo())
        self.assertIsNone(committed_recipe(controller))

    def test_warp_delta_step_selection(self):
        step1 = {"points": [[0, 0], [1, 1]],
                 "radius": 10.0, "strength": 5.0}
        step2 = {"points": [[2, 2], [3, 3]],
                 "radius": 10.0, "strength": 5.0}

        def with_warp(strokes):
            recipe = default_recipe()
            recipe["warp"] = {"strokes": list(strokes), "protection": []}
            return recipe

        # Чистая пластика → компактная дельта.
        step = ProcessingController._warp_delta_step(
            "working-image", None, with_warp([step1]))
        self.assertIsInstance(step, WarpDeltaStep)
        self.assertFalse(step.before_recipe_exists)
        self.assertEqual(step.n_strokes, 0)

        step = ProcessingController._warp_delta_step(
            "working-image", with_warp([step1]), with_warp([step1, step2]))
        self.assertIsInstance(step, WarpDeltaStep)
        self.assertTrue(step.before_recipe_exists)
        self.assertEqual(step.n_strokes, 1)
        self.assertEqual(len(step.strokes), 1)

        # Усечение списка штрихов → прежний RecipeReplaceStep.
        step = ProcessingController._warp_delta_step(
            "working-image", with_warp([step1, step2]), with_warp([step1]))
        self.assertIsInstance(step, RecipeReplaceStep)

        # Изменение проявки в том же pending → RecipeReplaceStep.
        after = with_warp([step1, step2])
        after["develop"] = {"exposure": 0.5}
        step = ProcessingController._warp_delta_step(
            "working-image", with_warp([step1]), after)
        self.assertIsInstance(step, RecipeReplaceStep)

        # Изменение геометрии → RecipeReplaceStep.
        after = with_warp([step1, step2])
        after["geometry"] = dict(after["geometry"], dx=5.0)
        step = ProcessingController._warp_delta_step(
            "working-image", with_warp([step1]), after)
        self.assertIsInstance(step, RecipeReplaceStep)

        # Без изменений поля пластики → RecipeReplaceStep (прежний путь).
        step = ProcessingController._warp_delta_step(
            "working-image", with_warp([step1]), with_warp([step1]))
        self.assertIsInstance(step, RecipeReplaceStep)

    # ---- длинная последовательность (как в первом круге) ----------------

    def test_long_sequence_30_strokes_undo_redo_jump(self):
        controller, _ = make_controller()
        initial = snapshot(controller)

        for k in range(30):
            gesture(controller, segments=2, shift=(k % 10) * 6.0 + k * 0.5)
        self.assertEqual(controller.history().labels(), ["Пластика"] * 30)
        self.assertEqual(stroke_count(controller), 30)
        after_all = snapshot(controller)
        self.assertTrue(np.array_equal(
            after_all, snapshot(controller)))

        for _ in range(30):
            self.assertTrue(controller.undo())
        self.assertEqual(controller.history().index(), 0)
        self.assertEqual(stroke_count(controller), 0)
        self.assertTrue(np.array_equal(initial, snapshot(controller)))

        for _ in range(30):
            self.assertTrue(controller.redo())
        self.assertEqual(stroke_count(controller), 30)
        self.assertTrue(np.array_equal(after_all, snapshot(controller)))

        self.assertTrue(controller.jump_to_history(15))
        self.assertEqual(stroke_count(controller), 15)
        mid = snapshot(controller)
        self.assertTrue(np.array_equal(mid, snapshot(controller)))

        self.assertTrue(controller.jump_to_history(30))
        self.assertTrue(np.array_equal(after_all, snapshot(controller)))

        # Новый мазок после прыжка в конец: запись растёт, рендер меняется.
        gesture(controller, segments=1, shift=77.0)
        self.assertEqual(controller.history().labels(), ["Пластика"] * 31)
        self.assertEqual(stroke_count(controller), 31)
        self.assertTrue(controller.undo())
        self.assertEqual(stroke_count(controller), 30)
        self.assertTrue(np.array_equal(after_all, snapshot(controller)))


@unittest.skipIf(DEPENDENCY_ERROR is not None,
                 f"Недоступны Qt/NumPy: {DEPENDENCY_ERROR}")
class WarpStrokeUiTests(unittest.TestCase):
    """Сквозные сценарии в реальном окне PhotoStudio (условия пользователя)."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        import main as studio
        self.studio = studio

        settings = QSettings(os.path.join(self.tmp.name, "settings.ini"),
                             QSettings.Format.IniFormat)
        patcher = patch.object(studio, "QSettings", return_value=settings)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.window = studio.PhotoStudio()
        self.window.resize(1200, 780)
        self.window.show()
        self.app.processEvents()

        photo_path = os.path.join(self.tmp.name, "portrait.png")
        self.assertTrue(make_portrait().save(photo_path, "PNG"))
        self.window.load_photo(photo_path)
        self.window.photo_view.crop_rect = QRectF(0, 0, 240, 300)
        self.window.lock_composition()
        self.app.processEvents()

        sections = self.window.processing_section.registry.sections()
        warp_tab = next(i for i, item in enumerate(sections)
                        if item[0] == "warp")
        self.window.processing_section.tabs.setCurrentIndex(warp_tab)
        self.app.processEvents()
        self.window.processing_section.warp_brush_button.click()
        self.assertTrue(
            self.window.processing_section.warp_brush_button.isChecked())
        self.controller = self.window.processing_controller
        self.view = self.window.photo_view

    def tearDown(self):
        window = self.window
        window.background_border_preview_timer.stop()
        window.photo_document = None
        window.processing_controller.set_document(None)
        window.close()
        window.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    # ---- критерий 7: мышь, вкладки, потеря фокуса, выход за холст -------

    def test_two_drags_two_entries(self):
        drag_on_view(self.view, (120.0, 120.0), (135.0, 128.0))
        history = self.controller.history()
        self.assertEqual(history.labels(), ["Пластика"])
        self.assertEqual(history.index(), 1)
        self.assertGreaterEqual(stroke_count(self.controller), 1)
        self.assertFalse(self.controller.has_pending("working-image"))

        drag_on_view(self.view, (120.0, 140.0), (138.0, 150.0))
        history = self.controller.history()
        self.assertEqual(history.labels(), ["Пластика", "Пластика"])
        self.assertEqual(history.index(), 2)
        self.assertGreater(stroke_count(self.controller), 1)

        # Undo снимает мазки по одному, как в контроллерных тестах.
        self.assertTrue(self.controller.undo())
        self.assertEqual(active_labels(self.controller), ["Пластика"])
        self.assertEqual(self.controller.history().index(), 1)

    def test_ctrl_z_during_drag_cancels_only_current_stroke(self):
        # Ctrl+Z подключён именно к обработчику отмены.
        shortcut = getattr(self.window, "shortcut_undo", None)
        self.assertIsNotNone(shortcut)
        # В этой версии PySide6 у QShortcut метод key()/keys() вместо keySequence().
        self.assertEqual(QKeySequence(shortcut.key()).toString(), "Ctrl+Z")

        drag_on_view(self.view, (120.0, 120.0), (135.0, 128.0))
        first_count = stroke_count(self.controller)
        self.assertGreater(first_count, 0)

        # Второй мазок: press → move → Ctrl+Z → release.
        p0 = view_pos(self.view, 120.0, 140.0)
        p1 = view_pos(self.view, 140.0, 152.0)
        QTest.mousePress(self.view, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, p0)
        QTest.mouseMove(self.view, p1)
        self.app.processEvents()
        self.assertTrue(self.controller.is_warp_gesture_open())

        self.window.undo_document_action()
        self.app.processEvents()
        # Один Ctrl+Z завершил текущий жест и отменил только его.
        self.assertEqual(active_labels(self.controller), ["Пластика"])
        self.assertEqual(self.controller.history().index(), 1)
        self.assertEqual(stroke_count(self.controller), first_count)

        QTest.mouseRelease(self.view, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier, p1)
        self.app.processEvents()
        # Release после Ctrl+Z не создаёт мусорную запись.
        self.assertEqual(active_labels(self.controller), ["Пластика"])
        self.assertEqual(self.controller.history().index(), 1)
        self.assertEqual(stroke_count(self.controller), first_count)

        # Повтор возвращает отменённый мазок целиком.
        self.window.redo_document_action()
        self.app.processEvents()
        self.assertEqual(self.controller.history().labels(),
                         ["Пластика", "Пластика"])
        self.assertEqual(self.controller.history().index(), 2)
        self.assertGreater(stroke_count(self.controller), first_count)

    def test_ctrl_z_then_continue_drag_creates_nothing(self):
        """Ctrl+Z во время мазка: остаток нажатия не пишет ни записей, ни пикселей.

        Сценарий проверки (условие 2, уточнение):
          1. начать мазок, не отпуская левую кнопку;
          2. нажать Ctrl+Z;
          3. продолжить движение мыши;
          4. отпустить кнопку.
        Ожидание: история и изображение остаются ровно в состоянии после Ctrl+Z —
        случайная дополнительная запись не появляется, изображение не меняется
        без начала нового жеста.
        """
        drag_on_view(self.view, (120.0, 120.0), (135.0, 128.0))
        self.assertEqual(self.controller.history().index(), 1)
        first_count = stroke_count(self.controller)

        # Мазок начат (кнопка нажата), Ctrl+Z отменяет его.
        p0 = view_pos(self.view, 120.0, 140.0)
        p1 = view_pos(self.view, 140.0, 152.0)
        QTest.mousePress(self.view, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, p0)
        QTest.mouseMove(self.view, p1)
        self.app.processEvents()
        self.assertTrue(self.controller.is_warp_gesture_open())
        self.window.undo_document_action()
        self.app.processEvents()
        self.assertEqual(self.controller.history().index(), 1)
        self.assertEqual(stroke_count(self.controller), first_count)
        state_after_undo = snapshot(self.controller)

        # Продолжаем движение мыши с зажатой кнопкой после Ctrl+Z.
        p2 = view_pos(self.view, 160.0, 165.0)
        QTest.mouseMove(self.view, p2)
        self.app.processEvents()
        # И отпускаем кнопку.
        QTest.mouseRelease(self.view, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier, p2)
        self.app.processEvents()

        # Ни записи, ни изменения изображения, ни открытого жеста.
        self.assertEqual(self.controller.history().index(), 1)
        self.assertEqual(active_labels(self.controller), ["Пластика"])
        self.assertEqual(stroke_count(self.controller), first_count)
        self.assertFalse(self.controller.has_pending("working-image"))
        self.assertFalse(self.controller.is_warp_gesture_open())
        self.assertFalse(getattr(self.window, "_warp_gesture_active", None))
        self.assertTrue(np.array_equal(
            state_after_undo, snapshot(self.controller)),
            "остаток нажатия после Ctrl+Z изменил изображение")

        # Новое нажатие начинает новый мазок как обычно (heal + новый жест).
        drag_on_view(self.view, (120.0, 170.0), (140.0, 180.0))
        self.assertEqual(self.controller.history().index(), 2)
        self.assertEqual(active_labels(self.controller),
                         ["Пластика", "Пластика"])
        self.assertGreater(stroke_count(self.controller), first_count)

    def test_tab_switch_during_drag_commits_stroke(self):
        p0 = view_pos(self.view, 120.0, 120.0)
        p1 = view_pos(self.view, 138.0, 130.0)
        QTest.mousePress(self.view, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, p0)
        QTest.mouseMove(self.view, p1)
        self.app.processEvents()
        self.assertTrue(self.controller.is_warp_gesture_open())

        sections = self.window.processing_section.registry.sections()
        retouch_tab = next(i for i, item in enumerate(sections)
                           if item[0] == "retouch")
        self.window.processing_section.tabs.setCurrentIndex(retouch_tab)
        self.app.processEvents()

        # Мазок зафиксирован при смене вкладки, не потерян и не слит.
        self.assertFalse(self.controller.is_warp_gesture_open())
        self.assertEqual(self.controller.history().labels(), ["Пластика"])
        self.assertEqual(self.controller.history().index(), 1)
        self.assertGreater(stroke_count(self.controller), 0)

        QTest.mouseRelease(self.view, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier, p1)
        self.app.processEvents()
        self.assertEqual(active_labels(self.controller), ["Пластика"])
        self.assertEqual(self.controller.history().index(), 1)

        # Возврат на вкладку пластики: следующий мазок — новая запись.
        warp_tab = next(i for i, item in enumerate(sections)
                        if item[0] == "warp")
        self.window.processing_section.tabs.setCurrentIndex(warp_tab)
        self.app.processEvents()
        self.window.processing_section.warp_brush_button.click()
        drag_on_view(self.view, (120.0, 150.0), (140.0, 160.0))
        self.assertEqual(self.controller.history().labels(),
                         ["Пластика", "Пластика"])
        self.assertEqual(self.controller.history().index(), 2)

    def test_window_deactivate_during_drag_commits_stroke(self):
        p0 = view_pos(self.view, 120.0, 120.0)
        p1 = view_pos(self.view, 138.0, 130.0)
        QTest.mousePress(self.view, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, p0)
        QTest.mouseMove(self.view, p1)
        self.app.processEvents()
        self.assertTrue(self.controller.is_warp_gesture_open())

        # Потеря фокуса окна посреди рисования.
        QApplication.sendEvent(
            self.window, QEvent(QEvent.Type.WindowDeactivate))
        self.app.processEvents()
        self.assertFalse(self.controller.is_warp_gesture_open())
        self.assertEqual(self.controller.history().labels(), ["Пластика"])
        self.assertEqual(self.controller.history().index(), 1)
        self.assertGreater(stroke_count(self.controller), 0)

        # Отпускание кнопки после потери фокуса не дублирует мазок.
        QTest.mouseRelease(self.view, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier, p1)
        self.app.processEvents()
        self.assertEqual(active_labels(self.controller), ["Пластика"])
        self.assertEqual(self.controller.history().index(), 1)

        # Следующий мазок после восстановления фокуса — новая запись.
        drag_on_view(self.view, (120.0, 150.0), (140.0, 160.0))
        self.assertEqual(self.controller.history().labels(),
                         ["Пластика", "Пластика"])
        self.assertEqual(self.controller.history().index(), 2)

    def test_release_outside_canvas_commits_stroke(self):
        drag_on_view(self.view, (120.0, 120.0), (135.0, 128.0))
        self.assertEqual(self.controller.history().index(), 1)

        # Второй мазок заканчивается за пределами холста/окна.
        p0 = view_pos(self.view, 130.0, 140.0)
        QTest.mousePress(self.view, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, p0)
        QTest.mouseMove(self.view, view_pos(self.view, 145.0, 150.0))
        outside = self.view.rect().bottomRight() + QPoint(60, 60)
        QTest.mouseRelease(self.view, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier, outside)
        self.app.processEvents()

        history = self.controller.history()
        self.assertEqual(history.labels(), ["Пластика", "Пластика"])
        self.assertEqual(history.index(), 2)
        self.assertFalse(self.controller.has_pending("working-image"))
        self.assertFalse(self.controller.is_warp_gesture_open())
        self.assertGreater(stroke_count(self.controller), 1)

        # Мазок отменяется обычным Undo.
        self.assertTrue(self.controller.undo())
        self.assertEqual(self.controller.history().index(), 1)

    def test_brush_toggle_off_during_drag_commits_stroke(self):
        p0 = view_pos(self.view, 120.0, 120.0)
        p1 = view_pos(self.view, 138.0, 130.0)
        QTest.mousePress(self.view, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, p0)
        QTest.mouseMove(self.view, p1)
        self.app.processEvents()
        self.assertTrue(self.controller.is_warp_gesture_open())

        # Выключение кисти пластики посреди рисования (инструмент
        # становится неактивным): мазок фиксируется, а не теряется.
        self.window.processing_section.warp_brush_button.click()
        self.app.processEvents()
        self.assertFalse(
            self.window.processing_section.warp_brush_button.isChecked())

        QTest.mouseRelease(self.view, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier, p1)
        self.app.processEvents()
        history = self.controller.history()
        self.assertEqual(history.labels(), ["Пластика"])
        self.assertEqual(history.index(), 1)
        self.assertGreater(stroke_count(self.controller), 0)
        self.assertFalse(self.controller.has_pending("working-image"))

    def test_save_open_project_after_drags_keeps_result(self):
        drag_on_view(self.view, (120.0, 120.0), (135.0, 128.0))
        drag_on_view(self.view, (120.0, 140.0), (138.0, 150.0))
        self.assertEqual(self.controller.history().index(), 2)
        before = snapshot(self.controller)

        with tempfile.TemporaryDirectory() as tmp2:
            path = os.path.join(tmp2, "window_project.psphoto")
            psphoto.save_psphoto(path, self.controller.document())
            payload = psphoto.read_psphoto(path)
            reopened = psphoto.build_document(payload)

        fresh = ProcessingController()
        fresh.set_document(reopened)
        self.assertTrue(np.array_equal(before, snapshot(fresh)),
                        "после сохранения/открытия рендер не совпал")
        self.assertEqual(fresh.history().labels(), [])
        # История после открытия проекта работает заново.
        gesture(fresh, segments=1)
        self.assertEqual(fresh.history().labels(), ["Пластика"])
        self.assertTrue(fresh.undo())
        self.assertEqual(fresh.history().index(), 0)

    def test_close_document_mid_stroke_does_not_leak(self):
        """Закрытие документа посреди незавершённого мазка не даёт утечек.

        Сценарий: начат мазок → инициировано закрытие (открытие другой
        фотографии) без отпускания кнопки → проверка истории/документа/
        инструмента → остаток нажатия игнорируется → на новом документе
        незавершённый мазок не появляется, новый мазок пишется отдельно.
        """
        drag_on_view(self.view, (120.0, 120.0), (135.0, 128.0))
        self.assertEqual(self.controller.history().index(), 1)

        # Мазок начат, кнопка мыши нажата, сегменты накопились в pending.
        p0 = view_pos(self.view, 120.0, 140.0)
        p1 = view_pos(self.view, 140.0, 152.0)
        QTest.mousePress(self.view, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, p0)
        QTest.mouseMove(self.view, p1)
        self.app.processEvents()
        self.assertTrue(self.controller.is_warp_gesture_open())
        self.assertTrue(self.controller.has_pending("working-image"))

        # Инициируем закрытие документа: открываем другую фотографию
        # (диалог подтверждения в тесте подменён на «да»).
        other_path = os.path.join(self.tmp.name, "other.png")
        self.assertTrue(make_portrait(240, 300).save(other_path, "PNG"))
        with patch.object(self.window, "_confirm_discard_processing",
                          return_value=True):
            self.window.load_photo(other_path)
        self.app.processEvents()

        # История, документ и инструмент в корректном состоянии.
        history = self.controller.history()
        self.assertEqual(history.labels(), [])
        self.assertEqual(history.index(), 0)
        self.assertFalse(self.controller.has_pending())
        self.assertFalse(self.controller.is_warp_gesture_open())
        if self.controller.document() is not None:
            # Старого рецепта пластики на документе нет.
            self.assertEqual(stroke_count(self.controller), 0)

        # Остаток нажатия (движение + release) не создаёт ничего.
        p2 = view_pos(self.view, 160.0, 165.0)
        QTest.mouseMove(self.view, p2)
        self.app.processEvents()
        QTest.mouseRelease(self.view, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier, p2)
        self.app.processEvents()
        self.assertEqual(self.controller.history().labels(), [])
        self.assertEqual(self.controller.history().index(), 0)
        self.assertFalse(self.controller.has_pending())
        self.assertFalse(self.controller.is_warp_gesture_open())
        self.assertFalse(getattr(self.window, "_warp_gesture_active", None))

        # Открываем новый документ: незавершённый мазок не переносится.
        self.window.photo_view.crop_rect = QRectF(0, 0, 240, 300)
        self.window.lock_composition()
        self.app.processEvents()
        self.assertIsNotNone(self.controller.document())
        self.assertEqual(self.controller.history().labels(), [])
        self.assertEqual(stroke_count(self.controller), 0,
                         "незавершённый мазок не должен перенестись "
                         "в новый документ")

        # Перенастраиваем кисть (set_document сбрасывает активный инструмент)
        # и рисуем новый мазок — ровно одна запись.
        sections = self.window.processing_section.registry.sections()
        warp_tab = next(i for i, item in enumerate(sections)
                        if item[0] == "warp")
        self.window.processing_section.tabs.setCurrentIndex(warp_tab)
        self.app.processEvents()
        if not self.window.processing_section.warp_brush_button.isChecked():
            self.window.processing_section.warp_brush_button.click()
        drag_on_view(self.view, (120.0, 120.0), (135.0, 128.0))
        self.assertEqual(self.controller.history().labels(), ["Пластика"])
        self.assertEqual(self.controller.history().index(), 1)
        self.assertGreater(stroke_count(self.controller), 0)


if __name__ == "__main__":
    unittest.main()
