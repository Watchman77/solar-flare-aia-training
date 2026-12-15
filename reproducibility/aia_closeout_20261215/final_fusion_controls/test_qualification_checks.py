import unittest

from qualification_checks import check_branch_jacobian, check_endpoint


class QualificationChecks(unittest.TestCase):
    def test_endpoint_accepts_reference(self):
        check_endpoint(2.0, 0.8, 1, dict(raw_logit=2, calibrated_probability=0.8, prediction=1))

    def test_endpoint_decisions_exact(self):
        with self.assertRaisesRegex(ValueError, "decision"):
            check_endpoint(2.0, 0.8, 0, dict(raw_logit=2, calibrated_probability=0.8, prediction=1))

    def test_scalar_summed_and_both_cross_slot_directions(self):
        check_branch_jacobian([[[2.0], [0.0]], [[0.0], [3.0]]], [[2.0], [3.0]], 0)
        for row, col in ((0, 1), (1, 0)):
            blocks = [[[2.0], [0.0]], [[0.0], [3.0]]]
            blocks[row][col] = [1e-7]
            with self.assertRaisesRegex(ValueError, "cross-slot"):
                check_branch_jacobian(blocks, [[2.0], [3.0]], 0)

    def test_missing_blocks_and_gradient_mismatch(self):
        with self.assertRaisesRegex(ValueError, "blocks"):
            check_branch_jacobian([[[2.0]], [[0.0], [3.0]]], [[2.0], [3.0]], 0)
        with self.assertRaisesRegex(ValueError, "scalar/summed"):
            check_branch_jacobian([[[2.0], [0.0]], [[0.0], [3.0]]], [[2.1], [3.0]], 0)
