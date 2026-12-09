"""Регрессионные тесты сценария «сначала обработка, затем формат и разметка».

Проверяются все 9 приёмочных сценариев:
1. Открытие фото без точек разметки — сразу доступен режим обработки.
2. Выполнение ретуши, пластики, проявки, поворота, резинки, одежды и
   удаления фона в свободном порядке до разметки.
3. Переход из обработки к формату и разметке с передачей подготовленного
   изображения.
4. Прямой переход к разметке для хорошей фотографии без обработки.
5. Многократная смена формата без потери обработки и истории.
6. Повторный возврат в разметку без сброса подготовленного изображения,
   точек разметки, выравнивания и рамки.
7. Возврат в обработку, внесение новых правок и обратный переход в разметку
   с отображением обновлённого изображения (включая поворот разметки).
8. Печать и экспорт по новому сценарию (в т.ч. повторное использование
   composition_document без изменений и пересборка после правок).
9. Undo/Redo (включая защиту в разметке и сохранность истории через lock),
   сохранение/открытие проекта (.psphoto и .pstudio) до и после фиксации,
   а также автосохранение/восстановление и защита несохранённой обработки.
"""
import io
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")


class _ThumbnailStub(types.ModuleType):
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


sys.modules.setdefault("thumbnail_provider", _ThumbnailStub("thumbnail_provider"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PySide6.QtCore import QEvent, QPointF, QRectF, QSettings, QSize, Qt
    from PySide6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent, QPainter
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox
except ImportError as error:  # pragma: no cover
    DEPENDENCY_ERROR = f"{type(error).__name__}: {error}"
else:
    DEPENDENCY_ERROR = None
    from layer_recipe import RECIPE_KEY, is_neutral_recipe
    from photo_export import calculate_export_size
    import recovery


_WARP_TEST_CLEANUP = None


def setUpModule():
    global _WARP_TEST_CLEANUP
    if DEPENDENCY_ERROR is None:
        from warp_test_support import install_identity_gegl_if_unavailable
        _WARP_TEST_CLEANUP = install_identity_gegl_if_unavailable()


def tearDownModule():
    if _WARP_TEST_CLEANUP is not None:
        _WARP_TEST_CLEANUP()


def _make_portrait(path: Path, width: int = 240, height: int = 300) -> Path:
    """Создать синтетический портрет: зелёный фон и ровное лицо в центре."""
    img = QImage(width, height, QImage.Format.Format_RGBA8888)
    img.fill(QColor(40, 170, 60, 255))
    painter = QPainter(img)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(110, 95, 85, 255))
    painter.drawRect(60, 70, 120, 160)
    # Контрастная полоска для проверки пластики и ретуши.
    painter.setBrush(QColor(210, 190, 175, 255))
    painter.drawRect(100, 120, 40, 40)
    painter.end()
    assert img.save(str(path), "PNG")
    return path


def _make_clothing_png(path: Path) -> Path:
    img = QImage(100, 80, QImage.Format.Format_RGBA8888)
    img.fill(QColor(0, 0, 0, 0))
    painter = QPainter(img)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(25, 35, 160, 255))
    painter.drawRect(10, 10, 80, 60)
    painter.end()
    assert img.save(str(path), "PNG")
    return path


@unittest.skipIf(DEPENDENCY_ERROR, f"Нет зависимостей: {DEPENDENCY_ERROR}")
class ProcessingFirstWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        with redirect_stdout(io.StringIO()):
            import main as studio
        cls.studio = studio

    def _create_window(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        appdata = root / "appdata"
        appdata.mkdir(parents=True, exist_ok=True)
        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        settings.clear()
        with patch.dict(os.environ, {"APPDATA": str(appdata), "LOCALAPPDATA": str(appdata)}), \
             patch.object(self.studio, "QSettings", return_value=settings), \
             redirect_stdout(io.StringIO()):
            win = self.studio.PhotoStudio()
        win.recovery_dir = root / "recovery"
        win.recovery_dir.mkdir(parents=True, exist_ok=True)
        win.formats_file = str(root / "formats_custom.json")
        win.resize(1200, 800)
        win.show()
        self.app.processEvents()
        return win

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.photo_path = _make_portrait(self.root / "portrait.png")
        self.other_path = _make_portrait(self.root / "other.png", 180, 220)
        self.suit_path = _make_clothing_png(self.root / "suit.png")
        self.window = self._create_window(self.root)
        self.extra_windows = []

        # Два предсказуемых формата для тестов смены формата, печати и экспорта.
        self.fmt_a = {
            "name": "Тест 35x45 с уголком",
            "width": 35,
            "height": 45,
            "units": "mm",
            "corner_enabled": True,
            "corner_width": 12,
            "corner_height": 12,
            "corner_type": 4,
            "corner_shape": "Закруглённый срез",
            "_favorite_id": "wf-35x45",
        }
        self.fmt_b = {
            "name": "Тест 30x40 без уголка",
            "width": 30,
            "height": 40,
            "units": "mm",
            "corner_enabled": False,
            "_favorite_id": "wf-30x40",
        }
        self.fmt_c = {
            "name": "Тест 40x50 без уголка",
            "width": 40,
            "height": 50,
            "units": "mm",
            "corner_enabled": False,
            "_favorite_id": "wf-40x50",
        }
        self.window.formats.extend([self.fmt_a, self.fmt_b, self.fmt_c])
        self.window.refresh_format_list()
        self._select_format(self.window, "wf-35x45")

    def tearDown(self):
        for win in [self.window, *self.extra_windows]:
            try:
                win.close()
                win.deleteLater()
            except RuntimeError:
                pass
        self.app.processEvents()
        self._tmp.cleanup()

    @staticmethod
    def _select_format(win, fav_id: str):
        for idx in range(win.format_combo.count()):
            data = win.format_combo.itemData(idx)
            if isinstance(data, dict) and data.get("_favorite_id") == fav_id:
                win.format_combo.setCurrentIndex(idx)
                return
        raise AssertionError(f"Формат {fav_id!r} не найден")

    def _export_png(self, win, output: Path, width_px: int = 413, height_px: int = 531, dpi: int = 300):
        fake_size = calculate_export_size(width_px, height_px, "px", dpi)

        class _FakeDialog:
            def __init__(self, *_args, **_kwargs):
                pass

            def exec(self):
                return QDialog.DialogCode.Accepted

            def selected_size(self):
                return fake_size

        with patch.object(self.studio, "ExportOptionsDialog", _FakeDialog), \
             patch.object(QFileDialog, "getSaveFileName", return_value=(str(output), self.studio.EXPORT_PNG_FILTER)), \
             patch.object(QMessageBox, "warning") as warn, \
             patch.object(QMessageBox, "critical") as crit:
            win.export_composition()
        self.assertFalse(warn.called, f"Неожиданное предупреждение экспорта: {warn.call_args}")
        self.assertFalse(crit.called, f"Неожиданная ошибка экспорта: {crit.call_args}")
        self.assertTrue(output.exists())
        return QImage(str(output))

    # --- Сценарий 1 ------------------------------------------------------
    def test_1_open_photo_enters_processing_without_markup_points(self):
        w = self.window
        # Проверяем порядок режимов в меню и на панели инструментов.
        self.assertEqual(
            [w.mode_combo.itemText(i) for i in range(w.mode_combo.count())],
            ["Форматы фотографий", "Обработка", "Разметка", "Раскладка на печатном листе"],
        )
        menu_actions = w.mode_menu.actions()
        self.assertEqual(
            menu_actions,
            [w.mode_actions[m] for m in ("formats", "processing", "markup", "print")],
        )

        w.load_photo(str(self.photo_path))
        self.app.processEvents()

        view = w.photo_view
        self.assertEqual(w.mode_combo.currentText(), "Обработка")
        self.assertTrue(w.mode_actions["processing"].isChecked())
        self.assertFalse(w.processing_dock.isHidden())
        self.assertTrue(w.markup_dock.isHidden())
        self.assertTrue(view.is_processing_active())
        self.assertFalse(view.markup_enabled)
        self.assertFalse(view.composition_locked)

        # Рабочий документ создан сразу, полнокадровый, без фиктивных точек разметки.
        self.assertIsNotNone(w.processing_document)
        self.assertIs(w.photo_document, w.processing_document)
        self.assertIs(w.processing_controller.document(), w.processing_document)
        self.assertIsNone(w.composition_document)
        self.assertEqual(w.processing_document.canvas_size, QSize(240, 300))
        self.assertEqual(
            [layer.layer_id for layer in w.processing_document.layers],
            ["background-fill", "working-image"],
        )
        self.assertIsNone(view.left_eye)
        self.assertIsNone(view.right_eye)
        self.assertIsNone(view.head_top)
        self.assertIsNone(view.chin)
        self.assertIsNone(view.face_rect)

        # Двойной щелчок в режиме обработки подгоняет фото, а не вызывает авторазметку.
        view.zoom = 2.0
        view._auto_fit = False
        detect_calls = []
        view.double_click_callback = lambda: detect_calls.append(True)
        dbl = QMouseEvent(
            QEvent.Type.MouseButtonDblClick,
            QPointF(100, 100),
            QPointF(100, 100),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        view.mouseDoubleClickEvent(dbl)
        self.assertEqual(detect_calls, [])
        self.assertTrue(view._auto_fit)

        # Сдвиг слоя стрелками доступен сразу в «Обработке» и отключён в «Разметке».
        right_key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
        self.assertEqual(w._layer_arrow_step(right_key), (1.0, 0.0))
        w.change_mode("markup")
        self.assertIsNone(w._layer_arrow_step(right_key))
        # В «Разметке» двойной щелчок запускает автопоиск лица.
        view.mouseDoubleClickEvent(dbl)
        self.assertEqual(detect_calls, [True])

    # --- Сценарий 2 ------------------------------------------------------
    def test_2_processing_tools_work_in_free_order_before_markup(self):
        w = self.window
        w.load_photo(str(self.photo_path))
        ctrl = w.processing_controller
        sec = w.processing_section
        sec.set_catalog(w.clothing_catalog)
        before_pixel = w.photo_view.pixmap.toImage().pixelColor(80, 90)
        original_copy = w.original_pixmap.toImage().copy()

        # 1) Проявка (экспозиция).
        ctrl.set_develop_param("exposure", 45)
        ctrl.accept_pending_as_history()

        # 2) Ретушь: кисть активна и курсор отображается без lock_composition.
        ctrl.set_active_section("retouch")
        ctrl.set_active_tool("smooth_brush")
        w._update_processing_brush_cursor()
        self.assertTrue(w._processing_stroke_active())
        self.assertIsNotNone(w.photo_view.processing_brush_cursor)
        sec.dispatcher.brush_stroke("retouch", 95, 130, 115, 130, 18, 80)
        ctrl.accept_pending_as_history()

        # 3) Пластика (warp).
        ctrl.set_active_section("warp")
        ctrl.set_active_tool("warp_brush")
        w._update_processing_brush_cursor()
        self.assertTrue(w._processing_stroke_active())
        self.assertIsNotNone(w.photo_view.processing_brush_cursor)
        sec.dispatcher.brush_stroke("warp", 105, 140, 125, 140, 20, 70, protect=False)
        ctrl.accept_pending_as_history()

        # 4) Свободный поворот.
        ctrl.begin_gesture("Поворот")
        ctrl.set_geometry(rotation=3.5, layer_id="working-image")
        ctrl.end_gesture()

        # 5) Резинка.
        ctrl.set_active_section("eraser")
        ctrl.set_active_tool("eraser_brush")
        ctrl.begin_gesture("Резинка")
        ctrl.erase_stroke(70, 80, 78, 80, 8, 0.2)
        ctrl.end_gesture()
        self.assertLess(ctrl.layer_alpha_at("working-image", 74, 80), 255)

        # 6) Одежда.
        suit = w.clothing_catalog.add_png(str(self.suit_path), name="Пиджак")
        clothing_id = sec.place_clothing(suit["id"])
        self.assertIsNotNone(w.processing_document.get_layer(clothing_id))

        # 7) Удаление и замена фона.
        w.set_background_color(QColor(40, 170, 60))
        w.background_replacement_color = QColor(200, 220, 245)
        w.remove_background()
        self.app.processEvents()

        # Ни одной точки разметки так и не потребовалось.
        self.assertFalse(w.photo_view.composition_locked)
        self.assertIsNone(w.photo_view.left_eye)
        self.assertIsNone(w.photo_view.right_eye)
        self.assertIsNone(w.photo_view.head_top)
        self.assertIsNone(w.photo_view.chin)

        after_img = w.composite_renderer.render(w.processing_document)
        # Фон в углу заменён на светло-голубой.
        corner = after_img.pixelColor(5, 5)
        self.assertGreater(corner.blue(), corner.green())
        # Лицо стало светлее от экспозиции.
        self.assertGreater(after_img.pixelColor(85, 100).red(), before_pixel.red())
        # Исходник не тронут.
        self.assertEqual(w.original_pixmap.toImage(), original_copy)

        # При переходе в разметку курсор кисти исчезает.
        w.change_mode("markup")
        self.assertIsNone(w.photo_view.processing_brush_cursor)
        self.assertFalse(w._processing_stroke_active())

    # --- Сценарий 3 ------------------------------------------------------
    def test_3_transition_to_markup_passes_prepared_image_and_commits_pending(self):
        w = self.window
        w.load_photo(str(self.photo_path))
        raw_red = w.original_pixmap.toImage().pixelColor(80, 100).red()

        # Незавершённый предпросмотр проявки должен автоматически зафиксироваться.
        w.processing_controller.set_develop_param("exposure", 60)
        self.assertTrue(w.processing_controller.has_pending())

        # Активная кисть фона отключается в разметке, но цвет замены и маска сохраняются.
        w.set_background_color(QColor(40, 170, 60))
        w.background_replacement_color = QColor(210, 230, 250)
        w.remove_background()
        w.set_background_brush_type("paint", True)
        self.assertTrue(w.photo_view.background_brush_enabled)

        w.change_mode("markup")
        self.app.processEvents()

        self.assertFalse(w.processing_controller.has_pending())
        self.assertTrue(w.photo_view.markup_enabled)
        self.assertFalse(w.photo_view.is_processing_active())
        self.assertFalse(w.photo_view.background_brush_enabled)
        self.assertIsNotNone(w.background_replacement_color)
        self.assertTrue(w.lock_composition_button.isEnabled())
        self.assertTrue(w.detect_button.isEnabled())

        markup_img = w.photo_view.pixmap.toImage()
        self.assertGreater(markup_img.pixelColor(80, 100).red(), raw_red + 20)
        corner = markup_img.pixelColor(5, 5)
        self.assertGreater(corner.blue(), corner.green())

    # --- Сценарий 4 ------------------------------------------------------
    def test_4_good_photo_skips_processing_straight_to_markup(self):
        w = self.window
        w.load_photo(str(self.photo_path))
        # Для нетронутого открытого фото автосохранение не срабатывает.
        self.assertFalse(w._recovery_is_active())

        w.change_mode("markup")
        self.assertTrue(w.photo_view.markup_enabled)
        w.photo_view.crop_rect = QRectF(20, 30, 140, 180)
        w.lock_composition()
        self.app.processEvents()

        self.assertTrue(w.photo_view.composition_locked)
        self.assertIsNotNone(w.composition_document)
        self.assertEqual(w.composition_document.canvas_size, QSize(140, 180))
        self.assertTrue(w.unlock_composition_button.isEnabled())
        self.assertFalse(w.lock_composition_button.isEnabled())
        # Без изменений пиксели совпадают с соответствующей областью исходника.
        comp_img = w.composite_renderer.render(w.composition_document)
        self.assertEqual(
            comp_img.pixelColor(70, 70),
            w.original_pixmap.toImage().pixelColor(90, 100),
        )

    # --- Сценарий 5 ------------------------------------------------------
    def test_5_multiple_format_changes_preserve_processing_and_history(self):
        w = self.window
        w.load_photo(str(self.photo_path))
        ctrl = w.processing_controller
        sec = w.processing_section
        sec.set_catalog(w.clothing_catalog)

        ctrl.set_develop_param("exposure", 50)
        ctrl.accept_pending_as_history()
        ctrl.begin_gesture("Сдвиг")
        ctrl.set_geometry(dx=4, dy=-2, layer_id="working-image")
        ctrl.end_gesture()
        suit = w.clothing_catalog.add_png(str(self.suit_path), name="Пиджак")
        clothing_id = sec.place_clothing(suit["id"])
        w.set_background_color(QColor(40, 170, 60))
        w.background_replacement_color = QColor(235, 220, 245)
        w.remove_background()
        entries_before = ctrl.history().entries()
        self.assertGreaterEqual(len(entries_before), 2)

        with patch.object(QMessageBox, "exec") as msg_exec:
            for fav_id, expected_w in (("wf-35x45", 35), ("wf-30x40", 30), ("wf-40x50", 40), ("wf-35x45", 35)):
                w.mode_actions["markup"].trigger()
                self._select_format(w, fav_id)
                w.lock_composition()
                self.assertEqual(w.composition_document.metadata["export_format"]["width"], expected_w)
            # Ни одного диалога потери обработки при возврате в разметку не было.
            msg_exec.assert_not_called()

        # Возвращаемся в «Обработку» и убеждаемся, что слои, рецепт, фон и история целы.
        w.mode_actions["processing"].trigger()
        self.assertIs(w.photo_document, w.processing_document)
        self.assertIsNotNone(w.processing_document.get_layer(clothing_id))
        recipe = w.processing_document.get_layer("working-image").metadata.get(RECIPE_KEY)
        self.assertFalse(is_neutral_recipe(recipe))
        self.assertEqual(w.background_replacement_color, QColor(235, 220, 245))
        self.assertEqual(w.processing_controller.history().entries(), entries_before)

    # --- Сценарии 6 и 7 --------------------------------------------------
    def test_6_and_7_reenter_markup_and_update_image_after_returning_to_processing(self):
        w = self.window
        w.load_photo(str(self.photo_path))
        ctrl = w.processing_controller

        ctrl.set_develop_param("exposure", 10)
        ctrl.accept_pending_as_history()

        # Переходим в разметку, задаём точки, выполняем выравнивание по глазам.
        w.mode_actions["markup"].trigger()
        view = w.photo_view
        view.left_eye = QPointF(95, 115)
        view.right_eye = QPointF(145, 123)
        view.head_top = QPointF(120, 72)
        view.chin = QPointF(120, 220)
        self.assertTrue(view.align_eyes())
        self.assertEqual(len(view._markup_ops), 1)
        self.assertEqual(view._markup_ops[0][0], "rotate_white")
        rotated_size = view.pixmap.size()
        saved_left = QPointF(view.left_eye)
        saved_right = QPointF(view.right_eye)
        saved_top = QPointF(view.head_top)
        saved_chin = QPointF(view.chin)
        saved_crop = QRectF(view.crop_rect)
        saved_angle = view.rotation_angle
        sample_x, sample_y = int(saved_left.x()), int(saved_left.y()) - 18
        before_markup_red = view.pixmap.toImage().pixelColor(sample_x, sample_y).red()

        w.lock_composition()
        self.assertTrue(view.composition_locked)

        # Сценарий 6: повторный вход в разметку не сбрасывает точки, поворот и обработанное фото.
        w.mode_actions["markup"].trigger()
        self.assertFalse(view.composition_locked)
        self.assertTrue(view.markup_enabled)
        self.assertEqual(view.pixmap.size(), rotated_size)
        self.assertEqual(view.crop_rect, saved_crop)
        self.assertEqual(view.left_eye, saved_left)
        self.assertEqual(view.right_eye, saved_right)
        self.assertEqual(view.head_top, saved_top)
        self.assertEqual(view.chin, saved_chin)
        self.assertAlmostEqual(view.rotation_angle, saved_angle, places=5)
        self.assertEqual(
            view.pixmap.toImage().pixelColor(sample_x, sample_y).red(),
            before_markup_red,
        )

        # Фиксируем, затем сценарий 7: возвращаемся в обработку, усиливаем экспозицию и идём в разметку.
        w.lock_composition()
        w.mode_actions["processing"].trigger()
        self.assertIs(w.photo_document, w.processing_document)
        self.assertEqual(view.pixmap.size(), QSize(240, 300))

        ctrl.set_develop_param("exposure", 85)
        ctrl.accept_pending_as_history()

        w.mode_actions["markup"].trigger()
        self.assertEqual(view.pixmap.size(), rotated_size)
        self.assertEqual(view.crop_rect, saved_crop)
        self.assertEqual(view.left_eye, saved_left)
        after_markup_red = view.pixmap.toImage().pixelColor(sample_x, sample_y).red()
        self.assertGreater(after_markup_red, before_markup_red + 20)

    # --- Сценарий 8 ------------------------------------------------------
    def test_8_print_and_export_reflect_processing_and_post_return_edits(self):
        w = self.window
        w.load_photo(str(self.photo_path))
        ctrl = w.processing_controller
        ctrl.set_develop_param("exposure", 20)
        ctrl.accept_pending_as_history()

        w.mode_actions["markup"].trigger()
        self._select_format(w, "wf-35x45")
        w.photo_view.crop_rect = QRectF(50, 60, 140, 180)
        w.lock_composition()
        initial_comp = w.composition_document

        out1 = self.root / "export1.png"
        img1 = self._export_png(w, out1)
        self.assertEqual(img1.size(), QSize(413, 531))
        # Нижний левый уголок для штампа (type=4) белый.
        self.assertEqual(img1.pixelColor(20, 510), QColor("white"))
        center_red_1 = img1.pixelColor(100, 150).red()

        # Печать получает актуальный документ.
        w.mode_actions["print"].trigger()
        self.assertIs(w._print_document, initial_comp)
        self.assertIsNotNone(w.print_panel.current_layout)

        # Заходим в обработку БЕЗ правок и возвращаемся в печать — тот же composition_document.
        w.mode_actions["processing"].trigger()
        w.mode_actions["print"].trigger()
        self.assertIs(w._print_document, initial_comp)

        # Теперь вносим правку в обработке и экспортируем / печатаем напрямую.
        w.mode_actions["processing"].trigger()
        ctrl.set_develop_param("exposure", 80)
        ctrl.accept_pending_as_history()

        out2 = self.root / "export2.png"
        img2 = self._export_png(w, out2)
        self.assertIsNot(w.composition_document, initial_comp)
        # Остались в режиме «Обработка» на полнокадровом документе.
        self.assertIs(w.photo_document, w.processing_document)
        self.assertEqual(img2.pixelColor(20, 510), QColor("white"))
        self.assertGreater(img2.pixelColor(100, 150).red(), center_red_1 + 20)

        w.mode_actions["print"].trigger()
        self.assertIs(w._print_document, w.composition_document)
        self.assertGreater(w._print_image.pixelColor(100, 150).red(), center_red_1 + 20)

    # --- Сценарий 9 ------------------------------------------------------
    def test_9_undo_redo_project_save_load_and_recovery(self):
        w = self.window
        w.load_photo(str(self.photo_path))
        ctrl = w.processing_controller
        sec = w.processing_section
        sec.set_catalog(w.clothing_catalog)

        # Два действия в истории + слой одежды до разметки.
        ctrl.set_develop_param("exposure", 35)
        ctrl.accept_pending_as_history()
        ctrl.begin_gesture("Сдвиг")
        ctrl.set_geometry(dx=6, dy=-4, layer_id="working-image")
        ctrl.end_gesture()
        suit = w.clothing_catalog.add_png(str(self.suit_path), name="Пиджак")
        clothing_id = sec.place_clothing(suit["id"])
        # Размещение одежды теперь тоже фиксируется третьим пунктом истории.
        self.assertEqual(len(ctrl.history().entries()), 3)

        # Автосохранение активно после правок до фиксации и создаёт читаемый снимок.
        self.assertTrue(w._recovery_is_active())
        w._schedule_recovery_snapshot(force=True)
        self.assertIsNotNone(recovery.read_snapshot(w.recovery_dir))

        # Частичная разметка без фиксации.
        w.mode_actions["markup"].trigger()
        w.photo_view.left_eye = QPointF(92, 118)
        w.photo_view.right_eye = QPointF(146, 120)
        w.photo_view.crop_rect = QRectF(30, 40, 140, 180)

        # В режиме разметки undo_document_action / redo_document_action заблокированы.
        w.undo_document_action()
        self.assertEqual(ctrl.history().index(), 3)

        # Сохранение НЕЗАФИКСИРОВАННОГО проекта (.psphoto и .pstudio).
        unlocked_psphoto = self.root / "before_lock.psphoto"
        unlocked_pstudio = self.root / "before_lock.pstudio"
        for proj_path in (unlocked_psphoto, unlocked_pstudio):
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(proj_path), "")):
                w.save_project()
            self.assertTrue(proj_path.exists())

        # Открываем незафиксированный .psphoto в новом окне.
        w2 = self._create_window(self.root / "w2")
        self.extra_windows.append(w2)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(unlocked_psphoto), "")):
            w2.open_project()
        self.assertFalse(w2.photo_view.composition_locked)
        self.assertEqual(w2.mode_combo.currentText(), "Обработка")
        self.assertEqual(w2.processing_document.canvas_size, QSize(240, 300))
        self.assertIsNotNone(w2.processing_document.get_layer(clothing_id))
        self.assertFalse(is_neutral_recipe(
            w2.processing_document.get_layer("working-image").metadata.get(RECIPE_KEY)
        ))
        self.assertEqual(w2.photo_view.left_eye, QPointF(92, 118))
        self.assertEqual(w2.photo_view.right_eye, QPointF(146, 120))
        self.assertEqual(w2.photo_view.crop_rect, QRectF(30, 40, 140, 180))

        # Защита несохранённой обработки до фиксации при открытии другого фото.
        w2.processing_controller.set_develop_param("exposure", 55)
        w2.processing_controller.accept_pending_as_history()
        prev_doc = w2.processing_document
        with patch.object(w2, "_confirm_discard_processing", return_value=False) as confirm:
            w2.load_photo(str(self.other_path))
        confirm.assert_called_once()
        self.assertIs(w2.processing_document, prev_doc)

        # Фиксируем в исходном окне и сохраняем v2-проект ПОСЛЕ фиксации.
        w.photo_view.align_eyes()
        aligned_size = w.photo_view.pixmap.size()
        aligned_crop = QRectF(w.photo_view.crop_rect)
        w.lock_composition()
        locked_psphoto = self.root / "after_lock.psphoto"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(locked_psphoto), "")):
            w.save_project()
        self.assertTrue(locked_psphoto.exists())

        # Возвращаемся в «Обработку» и отменяем действие, сделанное ДО разметки!
        w.mode_actions["processing"].trigger()
        self.assertTrue(w.processing_controller.history().can_undo())
        w.undo_document_action()
        self.assertEqual(w.processing_controller.history().index(), 2)
        self.assertFalse(any(
            layer.layer_id == clothing_id for layer in w.processing_document.layers
        ))
        w.redo_document_action()
        self.assertEqual(w.processing_controller.history().index(), 3)
        self.assertIsNotNone(w.processing_document.get_layer(clothing_id))

        # Открываем зафиксированный v2 .psphoto в третьем окне:
        # все неразрушающие слои, экспорт и возврат в разметку с поворотом работают.
        w3 = self._create_window(self.root / "w3")
        self.extra_windows.append(w3)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(locked_psphoto), "")):
            w3.open_project()
        self.assertTrue(w3.photo_view.composition_locked)
        self.assertIsNotNone(w3.processing_document)
        self.assertIsNotNone(w3.composition_document)
        self.assertIsNotNone(w3.processing_document.get_layer(clothing_id))
        self.assertEqual(w3.processing_document.canvas_size, QSize(240, 300))
        exported = self._export_png(w3, self.root / "from_v2_project.png")
        self.assertEqual(exported.size(), QSize(413, 531))
        w3.mode_actions["markup"].trigger()
        self.assertFalse(w3.photo_view.composition_locked)
        self.assertEqual(w3.photo_view.pixmap.size(), aligned_size)
        self.assertEqual(w3.photo_view.crop_rect, aligned_crop)


if __name__ == "__main__":
    unittest.main()
