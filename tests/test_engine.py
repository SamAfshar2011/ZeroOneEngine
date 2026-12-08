"""Correctness, ordering, boundary, checkpoint, and CLI regression tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from zeroone import runner


class NativeEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = runner.ensure_native_binary(runner.detected_platform(), lambda _: None)

    def events(self, number, start=2, stop=10000, batch=337, threads=8):
        result = subprocess.run(
            [str(self.exe), "--number", str(number), "--start", str(start),
             "--stop", str(stop), "--threads", str(threads), "--batch", str(batch),
             "--report-ms", "1"], capture_output=True, text=True, check=True,
        )
        return [json.loads(line) for line in result.stdout.splitlines()]

    @staticmethod
    def reference(number, start, stop):
        for multiplier in range(start, stop + 1):
            if all(digit in "01" for digit in str(number * multiplier)):
                return multiplier, number * multiplier
        return None

    def test_reference_differential(self):
        numbers = list(range(1, 101)) + [101, 105, 111, 120, 125, 200,
                                           999, 1000, 1234, 12345, 54321]
        for number in numbers:
            expected = self.reference(number, 2, 5000)
            with self.subTest(number=number):
                for threads in [1, 4]:
                    events = self.events(number, stop=5000, batch=251, threads=threads)
                    matches = [ev for ev in events if ev["event"] == "found"]
                    if expected is None:
                        self.assertEqual(matches, [])
                        self.assertEqual(events[-1]["event"], "limit")
                    else:
                        self.assertEqual(len(matches), 1)
                        self.assertEqual(int(matches[0]["multiplier"]), expected[0])
                        self.assertEqual(int(matches[0]["product"]), expected[1])

    def test_first_among_parallel_candidates(self):
        # Both 10 and 11 are valid multipliers for 1; must return 10.
        for n in (1, 11):
            expected = self.reference(n, 2, 10000)
            events = self.events(n, stop=10000, batch=5000, threads=16)
            self.assertEqual(int(events[-1]["multiplier"]), expected[0])

    def test_batch_boundary_and_resume_start(self):
        events = self.events(7, start=100, stop=200, batch=2, threads=3)
        self.assertEqual(events[-1]["multiplier"], "143")
        self.assertEqual(events[-1]["product"], "1001")

    def test_big_product_exact(self):
        # Fits uint64 as input; 10^19 * 10 exceeds uint64 output.
        events = self.events(10**19, stop=1000, batch=3, threads=6)
        self.assertEqual(events[-1]["multiplier"], "10")
        self.assertEqual(events[-1]["product"], "100000000000000000000")

    def test_uint64_boundary_no_rollover(self):
        top = runner.UINT64_MAX
        events = self.events(10, start=top - 1, stop=top, batch=16, threads=5)
        self.assertEqual(events[-1]["event"], "limit")
        self.assertEqual(events[-1]["last_completed"], str(top))

    def test_zero_rejected(self):
        proc = subprocess.run([str(self.exe), "--number", "0", "--start", "2"],
                              capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)


class OrchestratorTests(unittest.TestCase):
    def test_runner_produces_verified_result(self):
        result = runner.run_search(7, selected_platform=runner.detected_platform(),
                                   threads=4, batch_size=77, resume=False,
                                   progress=lambda _: None, announce=lambda _: None)
        self.assertIsNotNone(result)
        self.assertEqual((result.multiplier, result.product), (143, 1001))
        self.assertGreaterEqual(result.total_wall_seconds, 0)

    def test_checkpoint_and_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(runner, "ROOT", Path(temp)):
                # Native build is loaded from the real source but saved in the temp root.
                missing = runner.run_search(7, selected_platform=runner.detected_platform(),
                                            max_multiplier=100, threads=2, batch_size=20,
                                            resume=False, progress=lambda _: None,
                                            announce=lambda _: None)
                self.assertIsNone(missing)
                saved = runner._read_checkpoint(runner._checkpoint_path(7), 7)
                self.assertEqual(saved[0], 101)
                hit = runner.run_search(7, selected_platform=runner.detected_platform(),
                                        max_multiplier=200, threads=2, batch_size=13,
                                        progress=lambda _: None, announce=lambda _: None)
                self.assertEqual((hit.multiplier, hit.product), (143, 1001))
                self.assertFalse(runner._checkpoint_path(7).exists())

    def test_python_fallback_big_integer(self):
        n = 10**25
        expected = runner._python_fallback(n, 2, 20, lambda _: None)
        self.assertEqual(expected, (10, 10**26))

    def test_platform_mismatch_rejected(self):
        wrong = "windows" if runner.detected_platform() != "windows" else "mac"
        with self.assertRaises(ValueError):
            runner.run_search(7, selected_platform=wrong)

    def test_invalid_zero(self):
        with self.assertRaises(ValueError):
            runner.run_search(0, selected_platform=runner.detected_platform())


if __name__ == "__main__":
    unittest.main()
