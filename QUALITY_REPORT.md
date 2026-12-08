# Engineering Quality Report

## Release acceptance checks

- [x] Search starts at integer multiplier 2 (or a verified resume point).
- [x] Every integer multiplier is considered in contiguous ranges; no BFS.
- [x] Every rejection uses a mathematically necessary decimal suffix test.
- [x] Parallel workers return the **minimum** matching multiplier, not the earliest-completed worker.
- [x] Large exact decimal products are supported (no floating-point predicate).
- [x] uint64 boundary loop has explicit rollover protection.
- [x] Arbitrary-precision Python continuation beyond the native multiplier domain.
- [x] Resumable checkpoint saves completed intervals atomically.
- [x] Notebook input includes explicit `mac` / `windows` selection and positive integer validation.
- [x] Notebook displays elapsed wall-clock time, first valid multiplier, and exact product.
- [x] Operating-system and compiler-specific compilation profiles implemented.
- [x] English-only source, prompts, comments, and documentation.
- [x] Runs without downloading dependencies at search time.

## Validation actually performed in the release environment

- `python -m unittest discover -s tests -v`: **11 tests passed**.
- Differential oracle test: integers 1-100 and 11 additional tricky integers, compared with a plain Python brute-force implementation at multiple thread counts.
- GCC 14 native release build: compiled, executed, and benchmarked on Linux x86_64.
- Clang 17 build: compiled and executed on Linux x86_64.
- Clang 17 ASan/UBSan build: compiled and exercised without sanitizer errors.
- Full notebook cell executed in a headless Jupyter kernel after adapting the platform input to the Linux test host (the released notebook still asks for `mac` or `windows` only).
- Notebook format validated with `nbformat.validate`, including stable cell IDs.
- English-only source scan performed; no Persian characters in the project.

## Performance interpretation

For one test machine (Linux x86_64), the native engine scanned 100,000,000
multipliers for input `9123456789` in approximately 0.04 seconds using four
threads. This is **not** a prediction for macOS or Windows. Longer repeated
runs and target-machine measurements are needed to establish stable rates.
Performance depends on the input, CPU, compiler, worker count, and system load.

## Platform verification limitations

This environment is **Linux x86_64**. It cannot run Windows MSVC executables
or Apple Silicon/macOS binaries. Both platform-specific compilation paths are
provided, and CI workflow definitions target Windows and macOS, but this
release does not claim that CI was run or that those binaries were benchmarked
on physical target systems.

The GPU backend is deliberately omitted: no proven measurement established
that Metal or CUDA would outperform the optimized exact-integer CPU engine.

## Fundamental limitation

This is exhaustive search. A 10-digit input can require an astronomically large
multiplier even with a highly optimized native CPU loop. No wall-time guarantee
or guaranteed fast solution is possible under the no-BFS requirement.
