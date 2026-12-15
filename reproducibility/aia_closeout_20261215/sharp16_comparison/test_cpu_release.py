from pathlib import Path
import unittest

from official_cpu_launcher import JOBS, verify_approval


class TestRelease(unittest.TestCase):
    def test_exact_release_scope_and_checkpoint_exclusion(self):
        root = Path('official')
        approval = {'release_sha256':'test-pin','output':str(root),'scope':'authorize eight CPU fits only'}
        verify_approval(approval, 'test-pin', root)
        for wrong in ({}, dict(approval, checkpoint='synthetic.pt'), dict(approval, scope='diagnostic')):
            with self.assertRaises(ValueError):
                verify_approval(wrong, 'test-pin', root)
        with self.assertRaises(ValueError):
            verify_approval(approval, 'changed', root)

    def test_only_six_dev_fits_then_two_refits(self):
        self.assertEqual(len(set(JOBS)), 8)
        self.assertEqual(JOBS[-2:], (('recurrent', 'final'), ('transformer', 'final')))
        self.assertEqual({split for _, split in JOBS[:6]}, {'2013', '2014', '2015'})


if __name__ == '__main__':
    unittest.main()
