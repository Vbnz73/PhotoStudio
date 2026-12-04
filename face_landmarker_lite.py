"""Лёгкая замена MediaPipe FaceLandmarker (режим IMAGE, одно лицо).

Использует те же модели из face_landmarker.task, но запускает их через
LiteRT (ai_edge_litert) и повторяет обработку MediaPipe: детектор лица
BlazeFace short-range -> повёрнутый квадратный ROI (x1.5) -> 478 точек.
"""
from __future__ import annotations

import math
import zipfile
from dataclasses import dataclass

import cv2
import numpy as np

try:
    from ai_edge_litert.interpreter import Interpreter
except ImportError:  # pragma: no cover - запасной вариант
    from tflite_runtime.interpreter import Interpreter  # type: ignore


@dataclass
class NormalizedLandmark:
    x: float
    y: float
    z: float


class FaceLandmarkerResult:
    def __init__(self, face_landmarks):
        self.face_landmarks = face_landmarks


def _ssd_anchors():
    # Параметры SsdAnchorsCalculator для face_detection_short_range.
    strides = [8, 16, 16, 16]
    num_layers = 4
    min_scale, max_scale = 0.1484375, 0.75
    size = 128
    anchors = []
    layer = 0
    while layer < num_layers:
        last = layer
        repeats = 0
        while last < num_layers and strides[last] == strides[layer]:
            repeats += 2  # aspect_ratio 1.0 + interpolated scale
            last += 1
        stride = strides[layer]
        fm = int(math.ceil(size / stride))
        for y in range(fm):
            for x in range(fm):
                for _ in range(repeats):
                    anchors.append(((x + 0.5) / fm, (y + 0.5) / fm))
        layer = last
    return np.asarray(anchors, dtype=np.float32)


def _iou(a, b):
    x0 = max(a[0], b[0]); y0 = max(a[1], b[1])
    x1 = min(a[2], b[2]); y1 = min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _roi_to_tensor(rgb, cx, cy, rw, rh, angle, size, border):
    # Повторяет ImageToTensorOpenCvConverter из MediaPipe: углы повёрнутого
    # ROI отображаются на углы тензора, затем warpPerspective (INTER_LINEAR).
    box = cv2.boxPoints(((float(cx), float(cy)), (float(rw), float(rh)),
                         float(angle * 180.0 / math.pi)))
    dst = np.array([[0, size], [0, 0], [size, 0], [size, size]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(box.astype(np.float32), dst)
    return cv2.warpPerspective(rgb, m, (size, size), flags=cv2.INTER_LINEAR,
                               borderMode=border, borderValue=0)


class FaceLandmarker:
    DET_SIZE = 128
    LM_SIZE = 256

    def __init__(self, model_path, min_detection_confidence=0.5,
                 min_presence_confidence=0.5, num_threads=None):
        with zipfile.ZipFile(model_path) as archive:
            det = archive.read("face_detector.tflite")
            lm = archive.read("face_landmarks_detector.tflite")
        kwargs = {}
        if num_threads:
            kwargs["num_threads"] = num_threads
        self._det = Interpreter(model_content=det, **kwargs)
        self._lm = Interpreter(model_content=lm, **kwargs)
        self._det.allocate_tensors()
        self._lm.allocate_tensors()
        self._det_in = self._det.get_input_details()[0]["index"]
        outs = {d["name"]: d["index"] for d in self._det.get_output_details()}
        self._det_reg = outs["regressors"]
        self._det_cls = outs["classificators"]
        self._lm_in = self._lm.get_input_details()[0]["index"]
        lm_outs = self._lm.get_output_details()
        self._lm_pts = next(d["index"] for d in lm_outs if int(np.prod(d["shape"])) == 1434)
        self._lm_flag = next(d["index"] for d in lm_outs
                             if list(d["shape"]) == [1, 1, 1, 1])
        self._anchors = _ssd_anchors()
        self.min_det = min_detection_confidence
        self.min_presence = min_presence_confidence

    # --- детектор -----------------------------------------------------------
    def _detect(self, rgb):
        h, w = rgb.shape[:2]
        s = self.DET_SIZE
        scale = s / max(w, h)
        nw, nh = w * scale, h * scale
        pad_x = (s - nw) / 2.0
        pad_y = (s - nh) / 2.0
        # Как ImageToTensor (OpenCV): углы ROI -> углы тензора, без
        # полупиксельного сдвига.
        side = max(w, h)
        tensor = _roi_to_tensor(rgb, w / 2.0, h / 2.0, side, side, 0.0, s,
                                cv2.BORDER_CONSTANT)
        tensor = tensor.astype(np.float32) / 127.5 - 1.0
        self._det.set_tensor(self._det_in, tensor[None])
        self._det.invoke()
        raw = self._det.get_tensor(self._det_reg)[0]
        scores = self._det.get_tensor(self._det_cls)[0, :, 0]
        scores = 1.0 / (1.0 + np.exp(-np.clip(scores.astype(np.float64), -100, 100)))
        keep = np.nonzero(scores >= self.min_det)[0]
        if keep.size == 0:
            return None
        a = self._anchors[keep]
        r = raw[keep] / s
        cx = r[:, 0] + a[:, 0]
        cy = r[:, 1] + a[:, 1]
        bw = r[:, 2]
        bh = r[:, 3]
        boxes = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], 1)
        kps = r[:, 4:16].reshape(-1, 6, 2) + a[:, None, :]
        sc = scores[keep]
        # Взвешенный NMS (MediaPipe WEIGHTED, порог 0.3); нужно лучшее лицо.
        order = np.argsort(-sc)
        top = order[0]
        group = [i for i in order if _iou(boxes[top], boxes[i]) > 0.3]
        wts = sc[group][:, None]
        box = (boxes[group] * wts).sum(0) / wts.sum()
        kp = (kps[group] * wts[:, :, None]).sum(0) / wts.sum()
        # Снятие letterbox -> нормированные координаты исходного кадра.
        fx, fy = s / nw, s / nh
        ox, oy = pad_x / s, pad_y / s
        box = np.array([(box[0] - ox) * fx, (box[1] - oy) * fy,
                        (box[2] - ox) * fx, (box[3] - oy) * fy])
        kp = np.stack([(kp[:, 0] - ox) * fx, (kp[:, 1] - oy) * fy], 1)
        return box, kp

    # --- точки лица ---------------------------------------------------------
    def detect(self, rgb):
        rgb = np.ascontiguousarray(rgb[:, :, :3], dtype=np.uint8)
        h, w = rgb.shape[:2]
        found = self._detect(rgb)
        if found is None:
            return FaceLandmarkerResult([])
        box, kp = found
        # DetectionsToRects: поворот по глазам (ключевые точки 0 и 1).
        x0, y0 = kp[0, 0] * w, kp[0, 1] * h
        x1, y1 = kp[1, 0] * w, kp[1, 1] * h
        angle = -math.atan2(-(y1 - y0), x1 - x0)
        angle = angle - 2 * math.pi * math.floor((angle + math.pi) / (2 * math.pi))
        cx = (box[0] + box[2]) / 2 * w
        cy = (box[1] + box[3]) / 2 * h
        # RectTransformation: scale 1.5, square_long.
        side = max((box[2] - box[0]) * w, (box[3] - box[1]) * h) * 1.5
        s = self.LM_SIZE
        c, si = math.cos(angle), math.sin(angle)
        tensor = _roi_to_tensor(rgb, cx, cy, side, side, angle, s,
                                cv2.BORDER_REPLICATE)
        tensor = tensor.astype(np.float32) / 255.0
        self._lm.set_tensor(self._lm_in, tensor[None])
        self._lm.invoke()
        flag = float(self._lm.get_tensor(self._lm_flag).reshape(-1)[0])
        presence = 1.0 / (1.0 + math.exp(-flag))
        if presence < self.min_presence:
            return FaceLandmarkerResult([])
        pts = self._lm.get_tensor(self._lm_pts).reshape(-1, 3).astype(np.float64)
        u = pts[:, 0] / s - 0.5
        v = pts[:, 1] / s - 0.5
        px = cx + (c * u - si * v) * side
        py = cy + (si * u + c * v) * side
        pz = pts[:, 2] / s * side / w
        landmarks = [NormalizedLandmark(float(a) / w, float(b) / h, float(zz))
                     for a, b, zz in zip(px, py, pz)]
        return FaceLandmarkerResult([landmarks])
