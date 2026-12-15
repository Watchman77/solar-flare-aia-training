import copy
import unittest

from windows_gpu_guard_v5 import evaluate


class WorkloadAwareGuardTests(unittest.TestCase):
    def setUp(self):
        self.resources = [["0", "WDDM", "596.51", "8192", "13"],
                          ["0", "WDDM", "596.51", "8300", "18"]]
        chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        self.clients = {501: ("C+G", chrome), 888: ("C+G", "")}
        rows = [{"pid": pid, "engine": engine, "value": 0, "status": 0}
                for pid in self.clients for engine in ("cuda", "compute_0", "compute_1")]
        rows.extend([{"pid": 501, "engine": "3d", "value": 13, "status": 0},
                     {"pid": 888, "engine": "3d", "value": 12, "status": 0}])
        self.evidence = {
            "session": 3, "dwm_signature": "Valid", "dwm_signer": "CN=Microsoft Windows, O=Microsoft Corporation",
            "processes": [
                {"pid": 501, "name": "chrome.exe", "path": chrome, "session": 3},
                {"pid": 888, "name": "dwm.exe", "path": None, "session": 3,
                 "parent": 999, "started": "2026-12-11T12:01"},
                {"pid": 999, "name": "winlogon.exe", "session": 3, "started": "2026-12-11T12:00"},
            ],
            "samples": [copy.deepcopy(rows) for _ in range(3)],
        }

    def result(self, after=None):
        return evaluate(self.resources, self.clients, self.clients if after is None else after, self.evidence)

    def test_desktop_graphics_above_ten_percent(self):
        result = self.result()
        self.assertEqual([], result["reasons"])
        self.assertTrue(result["graphics_activity_samples"])
        self.assertEqual([], result["active_compute_samples"])

    def test_active_compute_on_reviewed_client_or_unlisted_process(self):
        for pid in (501, 1234):
            with self.subTest(pid=pid):
                self.evidence["samples"][0][0] = {"pid": pid, "engine": "cuda", "value": 1, "status": 0}
                self.assertIn("Active CUDA or compute engine activity", self.result()["reasons"])

    def test_compute_only_context_without_engine_activity(self):
        self.clients[501] = ("C", self.clients[501][1])
        self.assertIn("Compute-only", self.result()["rejected"][0]["reason"])

    def test_unknown_client_path(self):
        self.clients[501] = ("C+G", r"C:\temp\chrome.exe")
        self.evidence["processes"][0]["path"] = self.clients[501][1]
        self.assertIn("Unreviewed", self.result()["rejected"][0]["reason"])

    def test_memory_floor_is_unchanged(self):
        self.resources[1][3] = "8191"
        self.assertIn("free-memory", self.result()["reasons"][0])

    def test_unavailable_telemetry_blocks(self):
        self.evidence["samples"] = []
        self.assertIn("Windows engine evidence unavailable", self.result()["reasons"])

    def test_missing_single_required_engine_blocks(self):
        self.evidence["samples"][1].pop(0)
        self.assertIn("insufficient per-process", self.result()["rejected"][0]["reason"])

    def test_failed_compute_counter_blocks(self):
        self.evidence["samples"][0][0]["status"] = 2
        self.assertIn("Invalid CUDA or compute counter evidence", self.result()["reasons"])

    def test_invalid_total_telemetry_blocks(self):
        self.resources[0][4] = "101"
        self.assertIn("utilization telemetry", self.result()["reasons"][0])

    def test_changed_snapshot_blocks(self):
        self.assertIn("NVIDIA client snapshot changed during review", self.result(after={})["reasons"])

    def test_protected_dwm_requires_corroboration(self):
        self.evidence["dwm_signature"] = "UnknownError"
        self.assertEqual(888, self.result()["rejected"][0]["pid"])


if __name__ == "__main__":
    unittest.main()
