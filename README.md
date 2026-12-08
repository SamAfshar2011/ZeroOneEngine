# ZeroOne Engine

ZeroOne Engine finds the smallest integer multiplier, starting at 2, that turns a positive integer into a product whose decimal digits are all `0` or `1`.

For example, the first match for `7` is `7 × 143 = 1001`. The engine searches multipliers in order, so it can tell you that `143` is the smallest one that works.

The search runs locally on the CPU. It is exhaustive, so even a ten-digit input can take a very long time. Start with `7` to check your setup, and set a search limit when you want a run to stop at a known multiplier.

## Run the notebook

You'll need Python 3.10 or newer and a C++17 compiler:

- **macOS** — Install the Xcode Command Line Tools with `xcode-select --install`.
- **Windows** — Install Visual Studio Build Tools with the **Desktop development with C++** workload. LLVM or MinGW-w64 also works when `clang++` or `g++` is on your `PATH`.

From the project directory, install Jupyter Notebook and start it:

```sh
python -m pip install -r requirements.txt
python -m notebook
```

On macOS, use `python3` if your installation uses that command. On Windows, you can use `py`.

Open [`test.ipynb`](test.ipynb) and run the code cell. Enter `mac` or `windows` when prompted, followed by a positive integer. The notebook accepts decimal digits only and treats leading zeros as part of the input formatting. For example, `0007` is searched as `7`.

The runner builds the native executable on first use and caches it under `.build/`. A successful search shows the multiplier, the exact product, and the elapsed wall-clock time, including any time carried over from a checkpoint.

## Search limits and checkpoints

Edit the settings at the top of the notebook cell.

| Setting | Default | What it controls |
| --- | --- | --- |
| `MAX_MULTIPLIER` | `None` | Inclusive upper bound. With `None`, the search has no configured limit. |
| `RESUME` | `True` | Continue from the saved checkpoint for this input. Set to `False` to discard it and start at 2. |
| `THREADS` | `None` | Number of native workers. Automatic selection uses up to 32 logical CPUs. |
| `BATCH_SIZE` | `96_000_000` | Maximum number of consecutive multipliers in each native batch. |
| `REPORT_SECONDS` | `1.2` | Target interval for progress updates and checkpoint saves. The native engine reports at batch boundaries. |

To try resuming, search for `7` with `MAX_MULTIPLIER = 100` and `RESUME = False`. The run ends without a match and saves `101` as the next multiplier. Change the limit to `200`, set `RESUME = True`, and run the cell again. It picks up at `101` and finds `143`.

If you interrupt the kernel, rerun the cell with the same input and `RESUME = True`. The engine resumes from the last saved checkpoint, so it can repeat work done since that save. A successful result clears the checkpoint.

Checkpoint files under `.progress/` contain the input as plain text. If you use a private input, clear the notebook's saved outputs before sharing it.

## Use it from Python

The Python interface and tests use the standard library. Jupyter is only needed for the notebook. Run this from the project directory:

```python
from zeroone import run_search
from zeroone.runner import detected_platform

result = run_search(
    7,
    selected_platform=detected_platform(),
    max_multiplier=200,
    resume=False,
)

if result is not None:
    print(f"{result.number} × {result.multiplier} = {result.product}")
```

This prints `7 × 143 = 1001` after any build or progress messages. A bounded run returns `None` if it reaches the limit without finding a match. The Python interface also runs on Linux with `g++` or `clang++`, while the notebook prompts for macOS or Windows.

## How the search works

The C++ engine splits each batch into disjoint ranges. Each worker scans its own range in ascending order. When a worker finds a match, other workers can stop once their remaining candidates cannot beat it. The engine finishes accounting for all smaller multipliers before returning the batch minimum.

Most candidates are rejected after checking the last six digits of the product in a lookup table. A nine-digit suffix check narrows the remaining candidates before the engine checks the full product. Both filters are exact because every suffix of a product made up of `0` and `1` must also use only those digits. The digit check can ignore trailing zeros in the input because they only add trailing zeros to the product.

The native engine accepts unsigned 64-bit inputs and multipliers, and it can check exact products wider than 64 bits. The runner switches to Python's arbitrary-precision integers if the input or next multiplier exceeds `2^64 - 1`. That path runs on one worker and is slower than the native search.

## Tests and benchmarks

```sh
python -m unittest discover -s tests -v
python benchmarks/benchmark.py --number 9123456789 --iterations 100000000
```

The tests compare the native engine with a simple Python brute-force implementation and cover parallel ordering, integer boundaries, and checkpoint resumption. The [CI workflow](.github/workflows/ci.yml) defines test jobs for Linux, macOS, and Windows.

The benchmark scans the same bounded range at several worker counts and reports multipliers per second. It omits throughput for any run that finds a match within the range. Repeat the benchmark on your machine before choosing a value for `THREADS`.

## Acknowledgment

AI tools helped during the development of ZeroOne Engine.
