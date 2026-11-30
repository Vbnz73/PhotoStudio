"""Independent, CPU-only comparison; see README.md for the manifest and limits."""
import argparse
import csv
import hashlib
import html
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import threading
import time
import types

import numpy as np
from PIL import Image, ImageOps
import psutil

ROOT = Path(__file__).resolve().parents[2]
MODEL_MD5 = 'c3a64a6abf20250d090cd055f12a3b67'
SIZE = 1024


def digest(path, algorithm='sha256'):
    h = hashlib.new(algorithm)
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def read_rgb(path):
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        if img.convert('RGBA').getchannel('A').getextrema() != (255, 255):
            raise ValueError(f'{path}: transparent inputs are not supported')
        return img.convert('RGB')


def preprocess(image):
    # No source dimension is allowed to be reduced, even internally.
    if image.width > SIZE or image.height > SIZE:
        raise ValueError(f'{image.size}: fixed {SIZE}x{SIZE} model would reduce the input')
    image = image.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    x = np.asarray(image, dtype=np.float32) / 255.0
    x = (x - np.array([.485, .456, .406], np.float32)) / np.array([.229, .224, .225], np.float32)
    return np.ascontiguousarray(x.transpose(2, 0, 1)[None])


def postprocess(output, size):
    a = np.asarray(output)
    if a.ndim != 4 or a.shape[0:2] != (1, 1):
        raise ValueError(f'Unexpected output shape: {a.shape}')
    a = a[0, 0].astype(np.float32)
    if not np.isfinite(a).all():
        raise ValueError('Non-finite model output')
    # Stable sigmoid, without image-wise min/max normalization or extra feathering.
    a = 1.0 / (1.0 + np.exp(-np.clip(a, -80, 80)))
    a = np.rint(a * 255).astype(np.uint8)
    return Image.fromarray(a).resize(size, Image.Resampling.LANCZOS)


class PeakRSS:
    def __enter__(self):
        self.process = psutil.Process()
        self.peak = self.process.memory_info().rss
        self.stop = threading.Event()
        def sample():
            while not self.stop.wait(.01):
                self.peak = max(self.peak, self.process.memory_info().rss)
        self.thread = threading.Thread(target=sample, daemon=True)
        self.thread.start()
        return self
    def __exit__(self, *args):
        self.peak = max(self.peak, self.process.memory_info().rss)
        self.stop.set()
        self.thread.join()


def baseline_init():
    # thumbnail_provider is Windows-specific; it is irrelevant to this action.
    if sys.platform != 'win32':
        m = types.ModuleType('thumbnail_provider')
        m.get_thumbnail = lambda *args, **kwargs: None
        sys.modules['thumbnail_provider'] = m
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    sys.path.insert(0, str(ROOT))
    from PySide6.QtWidgets import QApplication
    import main
    app = QApplication.instance() or QApplication([])
    return main, app


def baseline(main, image, row):
    from PySide6.QtGui import QImage, QPixmap, QColor
    from types import SimpleNamespace
    raw = np.ascontiguousarray(np.asarray(image.convert('RGBA')))
    h, w = raw.shape[:2]
    qi = QImage(raw.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
    pixmap = QPixmap.fromImage(qi)
    color = QColor(row['color'])
    if not color.isValid():
        raise ValueError('Invalid color: ' + row['color'])
    class Adapter:
        remove_background = main.PhotoStudio.remove_background
        working_pixmap = pixmap
        background_source_pixmap = pixmap
        photo_document = None
        background_protected_mask = None
        background_color = color
        background_threshold = SimpleNamespace(value=lambda: int(row['threshold']))
        background_hue_threshold = SimpleNamespace(value=lambda: int(row['hue_threshold']))
        photo_view = SimpleNamespace(set_editor_background_mask=lambda x: None)
        def finish_background_brush(self): pass
        def _defer_until_brush_finished(self, *args): return False
        def _set_background_mask_edit(self, mask): self.mask = mask.copy()
        def _get_background_feathered_mask(self): return self.mask
        def create_background_replacement_pixmap(self, mask): return None
    adapter = Adapter()
    # Execute the checked-in implementation, not a copy. Intercept its mask before compositing.
    main.PhotoStudio.remove_background(adapter)
    return Image.fromarray(adapter.mask)


def load_rows(manifest):
    with open(manifest, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    if len(rows) != 25:
        raise ValueError(f'Expected exactly 25 manifest rows, got {len(rows)}')
    seen = set()
    for r in rows:
        for key in ('image', 'color', 'threshold', 'hue_threshold'):
            if not r.get(key): raise ValueError(f'Missing {key}')
        path = (manifest.parent / r['image']).resolve()
        if path in seen: raise ValueError(f'Duplicate image: {path}')
        seen.add(path)
        r['image'] = str(path)
        if not (1 <= int(r['threshold']) <= 150 and 0 <= int(r['hue_threshold']) <= 100):
            raise ValueError('Threshold out of PhotoStudio slider range')
        if r.get('reference'):
            r['reference'] = str((manifest.parent / r['reference']).resolve())
        image = read_rgb(path)
        if image.width > SIZE or image.height > SIZE:
            raise ValueError(f'{path}: {image.size} would be reduced to {SIZE}x{SIZE}; comparison stopped')
        if r.get('reference'):
            with Image.open(r['reference']) as ref:
                if ref.size != image.size or ref.mode not in ('L', '1'):
                    raise ValueError(f'Reference must be a same-size grayscale alpha mask: {r["reference"]}')
    return rows


def worker(method, manifest, model, out):
    rows = load_rows(manifest)
    with PeakRSS() as peak:
        start = time.perf_counter()
        if method == 'baseline':
            main, app = baseline_init()
        else:
            import onnxruntime as ort
            session = ort.InferenceSession(str(model), providers=['CPUExecutionProvider'])
            if session.get_providers() != ['CPUExecutionProvider']:
                raise RuntimeError('CPU provider not active')
            inputs = session.get_inputs()
            if len(inputs) != 1 or inputs[0].type != 'tensor(float)' or inputs[0].shape != [1, 3, SIZE, SIZE]:
                raise ValueError(f'Unexpected model input: {[(x.name, x.type, x.shape) for x in inputs]}')
        load_seconds = time.perf_counter() - start
        records = []
        for i, row in enumerate(rows):
            image = read_rgb(row['image'])
            start = time.perf_counter()
            if method == 'baseline':
                mask = baseline(main, image, row)
            else:
                x = preprocess(image)
                result = session.run(None, {inputs[0].name: x})
                mask = postprocess(result[0], image.size)
            seconds = time.perf_counter() - start
            mask.save(out / method / f'{i+1:02d}.png')
            records.append({'seconds': seconds})
        result = {'load_seconds': load_seconds, 'items': records}
    result['peak_rss_bytes'] = peak.peak
    (out / f'{method}.json').write_text(json.dumps(result, indent=2), encoding='utf-8')


def composite(image, mask, color):
    background = Image.new('RGB', image.size, color)
    return Image.composite(image, background, mask)


def run(manifest, model, out):
    rows = load_rows(manifest)
    if digest(model, 'md5') != MODEL_MD5:
        raise ValueError('Model MD5 does not match the rembg portrait release')
    out.mkdir(parents=True, exist_ok=False)
    for method in ('baseline', 'birefnet'):
        (out / method).mkdir()
        subprocess.run([sys.executable, __file__, '--worker', method, '--manifest', str(manifest), '--model', str(model), '--output', str(out)], check=True)
    results = {m: json.loads((out / f'{m}.json').read_text(encoding='utf-8')) for m in ('baseline', 'birefnet')}
    summary = []
    page = ['<!doctype html><meta charset="utf-8"><title>Mask comparison</title>', '<h1>Маски: исходный масштаб</h1><p>Изображения ниже в исходных пикселях; используйте прокрутку. Цвета: белый, серый, чёрный.</p>']
    for i, row in enumerate(rows):
        n = f'{i+1:02d}'
        image = read_rgb(row['image'])
        rec = {'index': n, 'image': row['image'], 'image_sha256': digest(row['image']), 'size': image.size, 'color': row['color'], 'threshold': int(row['threshold']), 'hue_threshold': int(row['hue_threshold'])}
        if row.get('reference'): rec['reference_sha256'] = digest(row['reference'])
        page.append(f'<h2>{n}: {html.escape(Path(row["image"]).name)}</h2>')
        for m in ('baseline', 'birefnet'):
            mask = Image.open(out / m / f'{n}.png').convert('L')
            rec[m] = {'seconds': results[m]['items'][i]['seconds']}
            if row.get('reference'):
                with Image.open(row['reference']) as ref:
                    gt = np.asarray(ref.convert('L'), dtype=np.float32) / 255
                pred = np.asarray(mask, dtype=np.float32) / 255
                intersection = np.logical_and(pred >= .5, gt >= .5).sum()
                union = np.logical_or(pred >= .5, gt >= .5).sum()
                rec[m]['mae'] = float(np.mean(np.abs(pred - gt)))
                rec[m]['iou_05'] = float(intersection / union) if union else 1.0
            page.append(f'<h3>{m} · маска</h3><img loading="lazy" src="{m}/{n}.png">')
            for name, color in [('white', 'white'), ('gray', '#808080'), ('black', 'black')]:
                fn = f'{n}_{name}.png'
                composite(image, mask, color).save(out / m / fn)
                page.append(f'<h3>{m} · {name}</h3><img loading="lazy" src="{m}/{fn}">')
        summary.append(rec)
    versions = {}
    for package in ('numpy', 'Pillow', 'onnxruntime', 'ai-edge-litert', 'PySide6-Essentials', 'opencv-python-headless', 'psutil'):
        try: versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError: versions[package] = None
    report = {'python': sys.version, 'platform': platform.platform(), 'package_versions': versions, 'model': str(model), 'model_md5': MODEL_MD5, 'model_sha256': digest(model), 'manifest_sha256': digest(manifest), 'sampling_interval_ms': 10, 'method_results': results, 'images': summary}
    (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    (out / 'comparison.html').write_text('\n'.join(page), encoding='utf-8')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--model', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--worker', choices=('baseline', 'birefnet'), help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.worker: worker(a.worker, a.manifest.resolve(), a.model.resolve(), a.output.resolve())
    else: run(a.manifest.resolve(), a.model.resolve(), a.output.resolve())


if __name__ == '__main__':
    main()
