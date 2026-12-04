"""Запуск набора тестов прототипа с чистым завершением процесса.

В песочнице Arena используется PySide6 6.12 с библиотеками-заглушками
(libGL/libEGL/libxkbcommon/libdbus). В этой конфигурации известен
refcount-баг shiboken на этапе ФИНАЛИЗАЦИИ интерпретатора (после вывода
результатов): циклический сборщик Qt-объектов вызывает
«bool_dealloc: deallocating True or False». Сами тесты проходят полностью;
сбой возникает только при завершении процесса и не влияет на результаты.

Этот runner запускает unittest discover, выводит итоги и завершает процесс
через os._exit с кодом результата, минуя проблемную финализацию. На Windows
с настоящими Qt-библиотеками стандартная команда
`python -m unittest discover -s tests` работает обычным образом; данный
runner предназначен для сред с указанным артефактом завершения.

Использование:
    python run_prototype_tests.py
"""

import os
import sys
import unittest


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    suite = unittest.TestLoader().discover("tests")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.stdout.flush()
    sys.stderr.flush()
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    code = main()
    # Обход refcount-бага shiboken при финализации (см. docstring).
    os._exit(code)
