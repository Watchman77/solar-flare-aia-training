import unittest
from pathlib import Path
from unittest.mock import patch

import torch

from qualify_v3 import derivatives, review_outputs, stop_check


class QualificationIntegration(unittest.TestCase):
    def inputs(self):
        return torch.tensor([[1.0], [2.0]]), torch.tensor([[3.0], [4.0]])

    def test_two_branches_and_selected_path(self):
        inputs = self.inputs()
        original = [v.clone() for v in inputs]
        results = derivatives(lambda a, b: (a.square() + b.square()).squeeze(1),
                              inputs, (torch.zeros(1), torch.zeros(1)), 1, 0.5, lambda: None)
        self.assertEqual(set(results), {"aia", "sharp"})
        self.assertTrue(all(v["max_cross_slot"] == 0 for v in results.values()))
        self.assertTrue(all(torch.equal(a, b) for a, b in zip(inputs, original)))

    def test_coupling_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "cross-slot|scalar/summed"):
            derivatives(lambda a, b: (a + b.flip(0)).squeeze(1), self.inputs(),
                        (torch.zeros(1), torch.zeros(1)), 1, 0.5, lambda: None)

    def test_stop_and_incomplete_output(self):
        root = Path("synthetic-output")
        with patch.object(Path, "exists", return_value=False):
            stop_check(root)
        with patch.object(Path, "exists", return_value=True):
            with self.assertRaisesRegex(ValueError, "STOP"):
                stop_check(root)
        targets = [{"id": str(i)} for i in range(7)]
        incomplete = dict(phase="endpoint", role="worker", rows=[], model_state={})
        with self.assertRaisesRegex(ValueError, "incomplete"):
            review_outputs(incomplete, incomplete, targets, "endpoint")
