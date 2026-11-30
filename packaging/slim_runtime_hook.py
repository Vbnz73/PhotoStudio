"""Заглушка matplotlib для сборки ``PHOTOSTUDIO_SLIM=1``.

``mediapipe/tasks/python/vision/__init__.py`` импортирует ``drawing_utils``, а тот на
уровне модуля делает ``import matplotlib.pyplot as plt``. Приложению matplotlib не нужен
вообще — он нужен, чтобы сам импорт ``mediapipe.tasks.vision`` не падал. Вместо 14 МБ
matplotlib в бандл кладётся этот runtime-хук: импорт находит подмену в ``sys.modules`` и
никуда дальше не идёт.

Если какой-нибудь код всё-таки попытается рисовать (``draw_landmarks`` и прочее), он
получит NotImplementedError с внятным текстом вместо тихой подмены.
"""

import sys
import types

_USED_NAMES = (
    "pyplot",
    "colors",
    "cm",
    "patches",
    "figure",
    "axes",
    "image",
    "collections",
    "path",
    "transforms",
    "lines",
    "markers",
)


class _Refused:
    """Любое обращение к заглушке заканчивается этой ошибкой."""

    def __init__(self, fullname):
        self._fullname = fullname

    def __getattr__(self, item):
        if item.startswith("__"):
            raise AttributeError(item)

        def _refused(*args, **kwargs):
            raise NotImplementedError(
                f"matplotlib исключён из сборки PhotoStudio (PHOTOSTUDIO_SLIM=1), "
                f"поэтому {self._fullname}.{item} недоступен. Для визуализации "
                f"mediapipe собирайте без PHOTOSTUDIO_SLIM."
            )

        return _refused


def _stub(fullname):
    module = types.ModuleType(fullname)
    module.__version__ = "0.0.0"
    module.__photostudio_stub__ = True
    module.__all__ = []
    module.__getattr__ = lambda item: getattr(_Refused(fullname), item)
    return module


if "matplotlib" not in sys.modules:
    _matplotlib = _stub("matplotlib")
    _matplotlib.use = lambda *args, **kwargs: None
    for _name in _USED_NAMES:
        setattr(_matplotlib, _name, _stub(f"matplotlib.{_name}"))
    sys.modules["matplotlib"] = _matplotlib
    for _name in _USED_NAMES:
        sys.modules[f"matplotlib.{_name}"] = getattr(_matplotlib, _name)
