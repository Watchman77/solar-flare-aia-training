import json
from pathlib import Path
import sys
import tempfile
import unittest

from fit_supervisor_v1 import supervise


class TestSupervisor(unittest.TestCase):
    def test_actual_failed_exit_and_incomplete_output(self):
        for code in (7, 0):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                with self.assertRaises(RuntimeError):
                    supervise([sys.executable, '-B', '-c', f'raise SystemExit({code})'],
                              root, 10, 1024 * 1024)
                receipt = json.loads((root / 'actual_exit.json').read_text())
                self.assertEqual(receipt['actual_exit'], code)


if __name__ == '__main__':
    unittest.main()
