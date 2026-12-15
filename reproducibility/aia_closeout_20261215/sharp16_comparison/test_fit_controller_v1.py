import csv
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import torch

from fit_controller_v1 import Fit, atomic_write, load_split, pinned_bytes, run_fit


def fixture():
    g = torch.Generator().manual_seed(635)
    x = torch.randn((135, 3, 16), dtype=torch.float64, generator=g)
    y = torch.arange(len(x)).remainder(2).float()
    return {'train': (x, y, list(range(len(x)))), 'validation': (x[:10], y[:10], list(range(10)))}


def csv_bytes(headers, rows):
    s = io.StringIO(newline='')
    writer = csv.writer(s)
    writer.writerow(headers)
    writer.writerows(rows)
    return s.getvalue().encode()


class TestController(unittest.TestCase):
    def test_interrupted_atomic_write_keeps_previous_checkpoint(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / 'checkpoint.pt'
            atomic_write(target, lambda f: f.write(b'accepted checkpoint'))
            def interrupted(f):
                f.write(b'torn')
                raise InterruptedError('injected write failure')
            with self.assertRaises(InterruptedError):
                atomic_write(target, interrupted)
            self.assertEqual(target.read_bytes(), b'accepted checkpoint')
            self.assertEqual(list(Path(root).iterdir()), [target])

    def test_changed_inputs_and_resume_binding(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'checkpoint.pt'
            fit = Fit(fixture(), 'recurrent', '2013', 'pin1')
            fit.save(path)
            saved = hashlib.sha256(path.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, 'binding'):
                Fit(fixture(), 'recurrent', '2013', 'pin2').restore(path, saved)
            path.write_bytes(path.read_bytes() + b'changed')
            with self.assertRaisesRegex(ValueError, 'changed input'):
                pinned_bytes(path, saved)

    def test_resume_bitwise_both_arms(self):
        for arm in ('recurrent', 'transformer'):
            with self.subTest(arm=arm), tempfile.TemporaryDirectory() as root:
                target = Path(root) / 'checkpoint.pt'
                continued = Fit(fixture(), arm, '2013', 'pin')
                continued.step()
                continued.save(target)
                saved = hashlib.sha256(target.read_bytes()).hexdigest()
                for _ in range(3):
                    continued.step()
                resumed = Fit(fixture(), arm, '2013', 'pin')
                resumed.restore(target, saved)
                for _ in range(3):
                    resumed.step()
                self.assertEqual(resumed.ap, continued.ap)
                self.assertEqual(resumed.updates, continued.updates)
                self.assertTrue(torch.equal(resumed.order, continued.order))
                for k, parameter in continued.model.state_dict().items():
                    torch.testing.assert_close(resumed.model.state_dict()[k], parameter, atol=0, rtol=0)
                for k, slots in continued.opt.state_dict()['state'].items():
                    for field, value in slots.items():
                        torch.testing.assert_close(resumed.opt.state_dict()['state'][k][field],
                                                   value, atol=0, rtol=0)

    def test_holdout_cannot_be_marked_training(self):
        raw = io.BytesIO()
        np.save(raw, np.zeros((1, 3, 16)))
        parent = csv_bytes(('target_sample_id', 'sharp16_row', 'label_48h_final',
                            'region_component_id', 'role'),
                           [('h', 0, 0, 'reserved', 'cycle24_calibration_holdout')])
        headers = ('ordinal', 'parent_row', 'case', 'component', 'label', 'decision')
        table = csv_bytes(headers, [(0, 0, 'h', 'reserved', 0, 'train')])
        final = csv_bytes(headers, [(0, 0, 'h', 'reserved', 0, 'calibration')])
        with self.assertRaisesRegex(ValueError, 'holdout leakage'):
            load_split(raw.getvalue(), parent, table, final, '2013')

    def test_stop_failure_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            (path / 'STOP').touch()
            with self.assertRaises(InterruptedError):
                run_fit(Fit(fixture(), 'recurrent', '2013', 'pin'), path, 30)
            receipt = json.loads((path / 'fit_receipt.json').read_text())
            self.assertEqual((receipt['status'], receipt['updates']), ('failed', 0))
            self.assertFalse((path / 'checkpoint.pt').exists())


if __name__ == '__main__':
    torch.set_num_threads(2)
    unittest.main()
