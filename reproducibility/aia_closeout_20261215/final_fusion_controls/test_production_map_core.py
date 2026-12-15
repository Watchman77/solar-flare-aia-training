from contextlib import contextmanager
import unittest

import numpy as np
import torch

from production_map_core import integrate, map_conditions


@contextmanager
def wrapper(_model):
    yield 2


class ProductionMapTests(unittest.TestCase):
    def test_support_and_condition_count(self):
        self.assertEqual(7 * (len(map_conditions("zero")) + len(map_conditions("controls"))), 84)
        self.assertEqual(len(set(map_conditions("controls"))), 11)

    def test_two_branches_selected_slot_and_both_grids(self):
        a = torch.tensor([[80.0], [2.0]])
        s = torch.tensor([[70.0], [3.0]])
        def model(a, s):
            self.assertEqual(float(a[0, 0]), 80.0)
            self.assertEqual(float(s[0, 0]), 70.0)
            return (2*a + 3*s).squeeze(1)
        maps, diagnostics, endpoints = integrate(model, (a, s), (torch.zeros(1),) * 2, 1,
                                                 wrapper, lambda: None, steps=(2, 4))
        self.assertEqual(endpoints, [0, 13])
        for n in (2, 4):
            np.testing.assert_array_equal(np.concatenate(maps[n]), [4, 9])
            self.assertTrue(diagnostics[str(n)]["completeness_pass"])

    def test_stop_interrupts_before_forward(self):
        def stop():
            raise RuntimeError("STOP")
        with self.assertRaisesRegex(RuntimeError, "STOP"):
            integrate(None, (torch.ones((1,1)),)*2, (torch.zeros(1),)*2, 0, wrapper, stop)
