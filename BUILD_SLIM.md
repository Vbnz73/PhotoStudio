# Облегчённая сборка PhotoStudio.exe

Изменения относительно исходной версии:

- `face_landmarker_lite.py` — замена MediaPipe: те же модели из
  `face_landmarker.task`, запуск через LiteRT (`ai-edge-litert`), повторяет
  конвейер MediaPipe FaceLandmarker (детектор -> повёрнутый ROI x1.5 -> 478 точек).
- `main.py` — изменены только создание и вызов распознавателя (3 места).
- `tests/test_photo_export_ui.py` — проверка зависимости `mediapipe` заменена на `face_landmarker_lite`.
- OpenCV — своя минимальная сборка (`build_tools/cv2.cp312-win_amd64.pyd`, флаги в
  `build_tools/opencv_cmake_flags.txt`). Вместо неё можно поставить
  `opencv-python-headless==5.0.0.93`, но exe станет больше.

Сборка (Windows, Python 3.12 x64):

    python -m venv venv
    venv\Scripts\pip install PySide6-Essentials==6.12.1 numpy==2.5.4 ai-edge-litert==2.4.1 pyinstaller
    copy build_tools\cv2.cp312-win_amd64.pyd venv\Lib\site-packages\
    venv\Scripts\pyinstaller --noconfirm --clean PhotoStudio_slim.spec

`build_tools/wine_icuuc_stub.c` нужен только при сборке под Wine на Linux.
