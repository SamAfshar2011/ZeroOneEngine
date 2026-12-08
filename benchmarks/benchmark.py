"""Measure throughput across worker counts on the current machine."""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zeroone.runner import detected_platform, ensure_native_binary


def main():
    parser = argparse.ArgumentParser(description="Benchmark CPU worker counts.")
    parser.add_argument("--number", default="9123456789", type=str)
    parser.add_argument("--iterations", type=int, default=100_000_000)
    args = parser.parse_args()
    if not (args.number.isascii() and args.number.isdecimal() and 0 < int(args.number) <= (1 << 64) - 1):
        parser.error("Number must be a positive unsigned 64-bit integer.")
    if not (10_000 <= args.iterations < (1 << 63)):
        parser.error("Iterations must be between 10,000 and 2^63 - 1.")
    exe = ensure_native_binary(detected_platform())
    counts = sorted({1, 2, 4, 8, 12, os.cpu_count() or 4})
    print("Benchmark: exhaustive bounded search; results vary with hardware and input.")
    times = []
    for threads in counts:
        begin = time.perf_counter()
        completed = subprocess.run([
            str(exe), "--number", args.number, "--start", "2",
            "--stop", str(args.iterations + 1), "--batch", str(args.iterations),
            "--threads", str(threads), "--report-ms", "100000",
        ], capture_output=True, text=True, check=True)
        seconds = time.perf_counter() - begin
        events = [json.loads(line) for line in completed.stdout.splitlines()]
        if any(event.get("event") == "found" for event in events):
            print(f"{threads:>3} workers: answer found within benchmark window; rate is not comparable.")
            continue
        rate = args.iterations / seconds
        print(f"{threads:>3} workers: {seconds:>8.4f} seconds | {rate/1e6:>8.1f} million multipliers/sec")
        times.append((rate, threads))
    if times:
        print(f"Fastest measured worker count in this run: {max(times)[1]}")
        print("Set THREADS to that number in test.ipynb and repeat to confirm.")


if __name__ == "__main__":
    main()
