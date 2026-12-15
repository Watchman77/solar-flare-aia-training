import unittest

import torch

from replay_probe_v2 import digest, intermediate_trace


class Split(torch.nn.Module):
    def forward(self, left, right):
        return (left + right).unbind()


class Model(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.split = Split()

    def forward(self, left, right):
        selected, unused = self.split(left, right)
        return selected * 2


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.model = Model()
        self.inputs = tuple(torch.tensor(x, requires_grad=True) for x in ([2., 3.], [5., 7.]))
        self.forward, self.backward = [], {"scalar": []}

    def test_unused_output_and_bitwise_equivalence(self):
        expected = self.model(*self.inputs)
        gradients = torch.autograd.grad(expected, self.inputs)
        with intermediate_trace(self.model, self.forward, self.backward, lambda: "scalar"):
            actual = self.model(*self.inputs)
            traced = torch.autograd.grad(actual, self.inputs)
        self.assertEqual(digest(expected), digest(actual))
        self.assertEqual(list(map(digest, gradients)), list(map(digest, traced)))
        self.assertEqual(len(self.forward[0]["outputs"]), 2)
        by_slot = {event["key"][1]: event["digest"] for event in self.backward["scalar"]}
        self.assertIsNone(by_slot[1])
        self.assertEqual(by_slot[0], digest(torch.tensor(2.)))
        self.assertNotEqual(by_slot[1], digest(torch.tensor(0.)))

    def test_cleanup_after_failure(self):
        with self.assertRaisesRegex(RuntimeError, "synthetic interruption"):
            with intermediate_trace(self.model, self.forward, self.backward, lambda: "scalar"):
                output = self.model(*self.inputs)
                raise RuntimeError("synthetic interruption")
        torch.autograd.grad(output, self.inputs)
        self.assertFalse(self.backward["scalar"])
        self.model(*self.inputs)
        self.assertEqual(len(self.forward), 1)


if __name__ == "__main__":
    unittest.main()
