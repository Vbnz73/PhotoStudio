"""Общая конфигурация тестов.

На Linux без системных GL/EGL библиотек Qt может требовать внешние стабы
(см. README/отчёт). Тесты не зависят от дисплея: используется minimal.
"""

import concurrent.futures.thread  # noqa: F401  (нужен старому main.py)
import os
import sys
import types

import pytest

os.environ["QT_QPA_PLATFORM"] = "minimal"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# MediaPipe нужен только для автоопределения лица; в тестах обработки
# достаточно заглушки, если пакет не установлен.
try:
    import mediapipe  # noqa: F401
except Exception:  # pragma: no cover - зависит от окружения
    sys.modules.setdefault("mediapipe", types.ModuleType("mediapipe"))

# Провайдер миниатюр — Windows-only модуль. На других ОС подменяем его,
# чтобы можно было импортировать main.py для интеграционных тестов.
if sys.platform != "win32":  # pragma: no cover - зависит от ОС
    provider = types.ModuleType("thumbnail_provider")
    provider.get_thumbnail = lambda *args, **kwargs: None
    sys.modules.setdefault("thumbnail_provider", provider)


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app
