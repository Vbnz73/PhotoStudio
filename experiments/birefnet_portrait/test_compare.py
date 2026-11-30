import csv
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image
import compare


class ExperimentTests(unittest.TestCase):
    def test_preprocess_uses_rgb_imagenet(self):
        x = compare.preprocess(Image.new('RGB', (32, 20), (255, 0, 0)))
        self.assertEqual(x.shape, (1, 3, 1024, 1024))
        self.assertEqual(x.dtype, np.float32)
        np.testing.assert_allclose(x[0, :, 0, 0], [(1-.485)/.229, -.456/.224, -.406/.225], rtol=1e-6)

    def test_reject_reduction_in_either_dimension(self):
        for size in ((1025, 100), (100, 1025)):
            with self.assertRaisesRegex(ValueError, 'reduce'):
                compare.preprocess(Image.new('RGB', size))

    def test_sigmoid_preserves_soft_values_not_minmax(self):
        mask = np.asarray(compare.postprocess(np.zeros((1, 1, 4, 4), dtype=np.float32), (4, 4)))
        self.assertTrue(np.all(mask == 128))
        with self.assertRaises(ValueError):
            compare.postprocess(np.array([[[[np.nan]]]]), (4, 4))

    def test_manifest_preflight_and_duplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            rows = []
            for i in range(25):
                name = f'{i}.png'
                Image.new('RGB', (10, 8)).save(folder / name)
                rows.append({'image': name, 'color': '#ffffff', 'threshold': 30, 'hue_threshold': 100})
            manifest = folder / 'manifest.csv'
            def save():
                with manifest.open('w', newline='', encoding='utf8') as f:
                    writer = csv.DictWriter(f, fieldnames=rows[0].keys())
                    writer.writeheader(); writer.writerows(rows)
            save()
            self.assertEqual(len(compare.load_rows(manifest)), 25)
            rows[-1]['image'] = rows[0]['image']; save()
            with self.assertRaisesRegex(ValueError, 'Duplicate'):
                compare.load_rows(manifest)
            rows[-1]['image'] = '24.png'; save()
            Image.new('RGB', (1025, 10)).save(folder / '24.png')
            with self.assertRaisesRegex(ValueError, 'reduced'):
                compare.load_rows(manifest)

    def test_alpha_input_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'transparent.png'
            Image.new('RGBA', (2, 2), (0, 0, 0, 0)).save(p)
            with self.assertRaisesRegex(ValueError, 'transparent'):
                compare.read_rgb(p)

    def test_baseline_action_if_qt_available(self):
        try:
            main, app = compare.baseline_init()
        except ImportError as error:
            self.skipTest(str(error))
        image = Image.new('RGB', (12, 10), 'white')
        image.paste('black', (4, 2, 8, 9))
        mask = np.asarray(compare.baseline(main, image, dict(color='#ffffff', threshold='30', hue_threshold='100')))
        self.assertEqual(mask[0, 0], 0)
        self.assertEqual(mask[5, 5], 255)


if __name__ == '__main__':
    unittest.main()
