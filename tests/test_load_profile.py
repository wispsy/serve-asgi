import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("load_profile", Path(__file__).parents[1] / "scripts/load_profile.py")
profile = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profile)


class LoadGateTests(unittest.TestCase):
    def test_latency_uses_nearest_rank_and_rejects_no_progress(self):
        result = profile.latency(list(range(1, 101)))
        self.assertEqual(result["p95_seconds"], 95)
        self.assertEqual(result["p99_seconds"], 99)
        with self.assertRaisesRegex(AssertionError, "no completed"):
            profile.latency([])

    def test_resource_gate_fails_each_independent_budget(self):
        baseline = {"tasks": 3, "descriptors": 10, "traced_bytes": 100, "peak_rss_bytes": 1}
        profile.check_resources(baseline, [baseline], 1)
        for field, value, label in (("tasks", 100, "task"), ("descriptors", 100, "descriptor"),
                                    ("traced_bytes", 40 * 1024**2, "allocation"), ("peak_rss_bytes", 150 * 1024**2, "RSS")):
            with self.subTest(field=field), self.assertRaisesRegex(AssertionError, label):
                profile.check_resources(baseline, [baseline | {field: value}], 1)

    def test_missing_descriptor_capability_is_explicit(self):
        profile.check_resources({"tasks": 1, "descriptors": None, "traced_bytes": 1, "peak_rss_bytes": 1},
                                [{"tasks": 1, "descriptors": None, "traced_bytes": 2, "peak_rss_bytes": 1}], 1)
