import unittest

import torch

from matched_models import BATCH, Model, average_precision, choose_epoch, criterion, epoch_order
from matched_models import fit_transform, optimizer, transform


class TestMatched(unittest.TestCase):
    def test_forward_replay_and_parameter_count(self):
        x = torch.randn(8, 3, 16)
        for arm, count in (('recurrent', 51201), ('transformer', 68225)):
            torch.manual_seed(42)
            model = Model(arm).eval()
            self.assertEqual(sum(p.numel() for p in model.parameters()), count)
            y = model(x)
            self.assertEqual(y.shape, (8,))
            self.assertTrue(torch.isfinite(y).all())
            torch.testing.assert_close(y, model(x))
            torch.testing.assert_close(y[:1], model(x[:1]), atol=2e-6, rtol=2e-6)
            with self.assertRaises(ValueError):
                model(x[:, :2])

    def test_optimizer_updates_both(self):
        x = torch.randn(BATCH, 3, 16)
        y = (torch.arange(BATCH) % 11 == 0).float()
        for arm in ('recurrent', 'transformer'):
            model = Model(arm)
            before = model.head[-1].weight.detach().clone()
            opt = optimizer(model)
            loss = criterion(y)(model(x), y)
            loss.backward()
            self.assertTrue(all(p.grad is not None and torch.isfinite(p.grad).all()
                                for p in model.parameters()))
            opt.step()
            self.assertFalse(torch.equal(before, model.head[-1].weight))

    def test_fit_only_stats_and_shuffle(self):
        x = torch.randn(15, 3, 16, dtype=torch.float64)
        stats = fit_transform(x)
        z = transform(x, stats)
        torch.testing.assert_close(z.mean(dim=(0, 1)), torch.zeros(16), atol=1e-6, rtol=0)
        self.assertGreater(float(transform(x + 10, stats).mean()), 5)
        self.assertTrue(torch.equal(epoch_order(19, 1), epoch_order(19, 1)))
        self.assertEqual(sorted(epoch_order(19, 1).tolist()), list(range(19)))
        with self.assertRaises(ValueError):
            fit_transform(torch.zeros_like(x))

    def test_ap_ties_and_epoch_rule(self):
        y = torch.tensor([1., 0., 1., 0.])
        self.assertEqual(average_precision(torch.zeros(4), y), .5)
        self.assertEqual(average_precision(y, y), 1.)
        self.assertEqual(choose_epoch([[.5, .6, .6] + [.4] * 6] * 3), 2)
        with self.assertRaises(ValueError):
            choose_epoch([[.5] * 9] * 2)
        with self.assertRaises(ValueError):
            criterion(torch.zeros(4))


if __name__ == '__main__':
    torch.set_num_threads(2)
    unittest.main()
