import os
import unittest
from pathlib import Path

import torch
from torch import nn

from qualify_v3_gradient_r1 import derivatives, mode_snapshot, module, review_grus


class Fixture(nn.Module):
    def __init__(self):
        super().__init__()
        self.aia = nn.Module()
        self.sharp = nn.Module()
        self.aia.gru = nn.GRU(2, 2, batch_first=True)
        self.sharp.gru = nn.GRU(2, 2, batch_first=True)
        self.dropout = nn.Dropout(0.5)
        self.bn = nn.BatchNorm1d(2)

    def forward(self, a, s):
        a = self.aia.gru(self.dropout(a))[1][0]
        s = self.sharp.gru(s)[1][0]
        return (self.bn(a) + s).sum(dim=1)


class WrapperRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.model = Fixture().eval().requires_grad_(False)
        self.wrapper = module("reviewed_wrapper", Path(os.environ["AIA_V3_TEST_WRAPPER"])).backward_gru_backend

    def test_success_restores_modes_state_and_bindings(self):
        review_grus(self.model)
        original = mode_snapshot(self.model)
        state = {k: v.clone() for k, v in self.model.state_dict().items()}
        values = (torch.ones(2, 3, 2), torch.ones(2, 3, 2))
        result, _, _ = derivatives(self.model, values, (torch.zeros(3, 2),) * 2,
                                   0, 0.5, lambda: None, self.wrapper)
        self.assertEqual(set(result), {"aia", "sharp"})
        self.assertEqual(mode_snapshot(self.model), original)
        self.assertTrue(all(torch.equal(v, state[k]) for k, v in self.model.state_dict().items()))

    def test_interrupted_gru_restores_existing_forward(self):
        gru = self.model.aia.gru

        def interrupt(*args):
            self.assertTrue(gru.training)
            self.assertFalse(self.model.dropout.training)
            self.assertFalse(self.model.bn.training)
            raise KeyboardInterrupt

        gru.forward = interrupt
        original = mode_snapshot(self.model)
        with self.assertRaises(KeyboardInterrupt):
            with self.wrapper(self.model):
                gru(torch.ones(2, 3, 2))
        self.assertEqual(mode_snapshot(self.model), original)

    def test_rejects_dropout_or_extra_gru(self):
        self.model.sharp.gru.dropout = 0.2
        with self.assertRaisesRegex(ValueError, "prerequisites"):
            review_grus(self.model)
        self.model.sharp.gru.dropout = 0
        self.model.extra = nn.GRU(2, 2)
        with self.assertRaisesRegex(ValueError, "inventory"):
            review_grus(self.model)
