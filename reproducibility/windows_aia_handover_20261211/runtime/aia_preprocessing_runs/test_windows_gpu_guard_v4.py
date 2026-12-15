import copy
import unittest

from windows_gpu_guard_v4 import evaluate


class WddmGuardTests(unittest.TestCase):
    def setUp(self):
        self.resources = [["0", "WDDM", "596.51", "8192", "10"]] * 2
        chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        self.clients = {501: ("C+G", chrome), 888: ("C+G", "")}
        self.evidence = {
            "session": 3, "dwm_signature": "Valid", "dwm_signer": "CN=Microsoft Windows, O=Microsoft Corporation",
            "processes": [
                {"pid": 501, "name": "chrome.exe", "path": chrome, "session": 3},
                {"pid": 888, "name": "dwm.exe", "path": None, "session": 3, "parent": 999, "started": "2026-12-11T12:01"},
                {"pid": 999, "name": "winlogon.exe", "session": 3, "started": "2026-12-11T12:00"},
            ],
            "samples": [copy.deepcopy([
                {"pid": 501, "engine": "compute_0", "value": 0, "status": 0},
                {"pid": 888, "engine": "cuda", "value": 0, "status": 0},
                {"pid": 888, "engine": "3d", "value": 2, "status": 0},
            ]) for _ in range(3)],
        }

    def evaluate(self, after=None):
        return evaluate(self.resources, self.clients, self.clients if after is None else after, self.evidence)

    def test_reviewed_wddm_desktop_and_new_dwm_pid(self):
        self.assertEqual([], self.evaluate()["reasons"])

    def test_resource_limits(self):
        for index, value in [(2, "551.86"), (3, "8191"), (4, "11")]:
            with self.subTest(index=index):
                self.resources[0] = ["0", "WDDM", "596.51", "8192", "10"]
                self.resources[0][index] = value
                self.assertIn("Resource", self.evaluate()["reasons"][0])

    def test_unknown_path_and_compute_only_context(self):
        for kind, path in [("C", self.clients[501][1]), ("C+G", r"C:\temp\chrome.exe")]:
            with self.subTest(kind=kind):
                self.clients[501] = kind, path
                self.assertEqual(501, self.evaluate()["rejected"][0]["pid"])

    def test_unknown_other_session(self):
        self.evidence["processes"][0]["session"] = 1
        self.assertEqual(501, self.evaluate()["rejected"][0]["pid"])

    def test_active_compute_on_reviewed_and_unlisted_processes(self):
        for pid in (501, 1234):
            with self.subTest(pid=pid):
                self.evidence["samples"][0][0] = {"pid": pid, "engine": "cuda", "value": 1, "status": 0}
                self.assertTrue(self.evaluate()["active_compute_samples"])

    def test_missing_engine_evidence(self):
        self.evidence["samples"][0][0]["status"] = 2
        self.assertEqual(501, self.evaluate()["rejected"][0]["pid"])

    def test_unverified_protected_dwm(self):
        self.evidence["dwm_signature"] = "UnknownError"
        self.assertEqual(888, self.evaluate()["rejected"][0]["pid"])
        self.evidence["dwm_signature"] = "Valid"
        self.evidence["processes"][2]["name"] = "other.exe"
        self.assertEqual(888, self.evaluate()["rejected"][0]["pid"])

    def test_snapshot_change(self):
        self.assertIn("NVIDIA client snapshot changed during review", self.evaluate(after={})["reasons"])


if __name__ == "__main__":
    unittest.main()
