import json
import pathlib
import sys
import unittest
import uuid
from contextlib import contextmanager

from aia_first_block_supervisor import supervise


@contextmanager
def test_directory():
    path = pathlib.Path.cwd() / ("controller_test_" + uuid.uuid4().hex)
    path.mkdir()
    yield path


class RunBoundsTests(unittest.TestCase):
    expected = [f"case{i}" for i in range(8)]

    def fixture(self, source, *, runtime=3, limit=10000, reserve=0, stop=False):
        with test_directory() as out:
            if stop:
                (out / "STOP").touch()
            command = [sys.executable, "-B", "-c", source]
            passed = supervise(command, out, runtime, limit, reserve, self.expected)
            return passed, json.loads((out / "actual_exit.json").read_text()), {
                path.name for path in out.iterdir()
            }

    def test_timeout(self):
        passed, receipt, files = self.fixture("import time; time.sleep(10)", runtime=0.15)
        self.assertFalse(passed)
        self.assertEqual(receipt["termination"], "timeout")
        self.assertIn("actual_exit.json", files)

    def test_stop_and_output_limits(self):
        for source, settings, reason in [
            ("import time; time.sleep(10)", {"stop": True}, "stop_requested"),
            ("print('a'*2000, flush=True)", {"limit": 100}, "output_limit"),
            ("import time; time.sleep(10)", {"reserve": 10**18}, "disk_reserve"),
        ]:
            with self.subTest(reason=reason):
                passed, receipt, files = self.fixture(source, **settings)
                self.assertFalse(passed)
                self.assertEqual(receipt["termination"], reason)
                self.assertNotIn("ready_for_independent_review.json", files)

    def test_child_error_retains_partial(self):
        passed, receipt, files = self.fixture(
            "from pathlib import Path; import sys; "
            "Path('cases.partial.jsonl').write_text('partial'); sys.exit(7)"
        )
        self.assertFalse(passed)
        self.assertEqual(receipt["actual_process_exit"], 7)
        self.assertIn("cases.partial.jsonl", files)
        self.assertNotIn("ready_for_independent_review.json", files)

    def test_zero_exit_alone_is_insufficient(self):
        passed, receipt, files = self.fixture("pass")
        self.assertFalse(passed)
        self.assertEqual(receipt["actual_process_exit"], 0)
        self.assertIn("output_rejection.json", files)

    def test_complete_state_and_order(self):
        for ids, final, accepted in [(self.expected, "a" * 64, True),
                                      (self.expected[:-1], "a" * 64, False),
                                      (self.expected[::-1], "a" * 64, False),
                                      (self.expected, "b" * 64, False)]:
            with self.subTest(ids=ids, final=final):
                with test_directory() as out:
                    rows = "".join(json.dumps({"id": item}) + "\n" for item in ids)
                    source = ("from pathlib import Path; "
                              f"Path({str(out / 'cases.partial.jsonl')!r}).write_text({rows!r}); "
                              f"Path({str(out / 'worker_complete.json')!r}).write_text("
                              f"{json.dumps(dict(cases=8, batches=1, model_state_before='a'*64, model_state_after=final))!r})")
                    self.assertEqual(supervise([sys.executable, "-B", "-c", source], out, 3, 10000, 0,
                                               self.expected), accepted)


if __name__ == "__main__":
    unittest.main()
