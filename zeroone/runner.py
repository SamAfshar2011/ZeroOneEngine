"""Portable Python controller with native C++17 CPU search and exact fallback."""
from __future__ import annotations

import hashlib
import json
import os
import platform as host_platform
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "native" / "search.cpp"
UINT64_MAX = (1 << 64) - 1


class BuildError(RuntimeError):
    """Native compiler was missing or failed."""


@dataclass(frozen=True)
class SearchResult:
    number: int
    multiplier: int
    product: int
    total_wall_seconds: float
    session_wall_seconds: float
    previous_wall_seconds: float
    platform: str
    backend: str
    workers: int


def detected_platform() -> str:
    if sys.platform == "darwin":
        return "mac"
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"  # Used by automated CI tests.
    raise RuntimeError(f"Unsupported operating system: {sys.platform}")


def _program_exists(name: str, env: dict[str, str] | None = None) -> bool:
    path = (env or os.environ).get("PATH", os.defpath)
    return shutil.which(name, path=path) is not None


def _windows_msvc_environment() -> dict[str, str] | None:
    """Find Visual C++ Build Tools without requiring a Developer Shell."""
    if sys.platform != "win32":
        return None
    program_files = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    vswhere = Path(program_files) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not vswhere.exists():
        return None
    query = subprocess.run(
        [str(vswhere), "-latest", "-products", "*", "-requires",
         "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
        capture_output=True, text=True, check=False,
    )
    if query.returncode != 0 or not query.stdout.strip():
        return None
    vcvars = Path(query.stdout.strip()) / "VC" / "Auxiliary" / "Build" / "vcvarsall.bat"
    if not vcvars.exists():
        return None
    target_arch = "arm64" if host_platform.machine().lower() in ("arm64", "aarch64") else "amd64"
    # cmd /c accepts a quoted batch path via shell builtins.
    command = f'call "{vcvars}" {target_arch} >nul && set'
    proc = subprocess.run(["cmd.exe", "/d", "/c", command],
                          capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return None
    env = dict(os.environ)
    for line in proc.stdout.splitlines():
        if "=" in line and not line.startswith("="):
            name, value = line.split("=", 1)
            env[name] = value
    return env if _program_exists("cl.exe", env) else None


def _choose_compiler(target: str) -> tuple[list[str], dict[str, str]]:
    env = dict(os.environ)
    if target == "windows":
        if _program_exists("cl.exe", env):
            return ["cl"], env
        vs_env = _windows_msvc_environment()
        if vs_env:
            return ["cl"], vs_env
        for name in ("clang++", "g++"):
            if _program_exists(name, env):
                return [name], env
    elif target == "mac":
        for name in ("clang++", "g++"):
            if _program_exists(name, env):
                return [name], env
    else:
        for name in ("g++", "clang++"):
            if _program_exists(name, env):
                return [name], env
    help_msg = (
        "Windows: install Visual Studio Build Tools with the Desktop development with C++ workload "
        "(or install LLVM/MinGW-w64 and add the compiler to PATH)."
        if target == "windows" else
        "macOS: install the Xcode Command Line Tools: xcode-select --install"
        if target == "mac" else
        "Linux: install g++ or clang++."
    )
    raise BuildError("No supported native C++ compiler found. " + help_msg)


def ensure_native_binary(target: str, announce: Callable[[str], None] = print) -> Path:
    if target not in {"mac", "windows", "linux"}:
        raise ValueError("Platform must be mac or windows (linux only for automated tests).")
    actual = detected_platform()
    if target != actual:
        raise ValueError(f"Selected '{target}', but this machine is '{actual}'. Select the actual OS.")
    compiler, env = _choose_compiler(target)
    arch = host_platform.machine().lower()
    binary_dir = ROOT / ".build" / f"{target}-{arch}"
    binary_dir.mkdir(parents=True, exist_ok=True)
    binary = binary_dir / ("zeroone.exe" if target == "windows" else "zeroone")
    marker = binary_dir / "build.json"
    signature = hashlib.sha256(
        SOURCE.read_bytes() + b"|" + target.encode() + b"|" + arch.encode() +
        b"|" + " ".join(compiler).encode() + b"|build-v4"
    ).hexdigest()
    if binary.exists() and marker.exists():
        try:
            if json.loads(marker.read_text(encoding="utf-8")).get("signature") == signature:
                return binary
        except (OSError, ValueError):
            pass
    announce("Compiling native C++17 search engine (first run only)...")
    if compiler[0] == "cl":
        command = compiler + ["/nologo", "/std:c++17", "/O2", "/EHsc", "/DNDEBUG",
                              "/W4", "/GL", str(SOURCE), "/link", f"/OUT:{binary}", "/OPT:REF", "/OPT:ICF", "/LTCG"]
    else:
        architecture_flag = "-mcpu=native" if target == "mac" and arch in ("arm64", "aarch64") else "-march=native"
        command = compiler + ["-std=c++17", "-O3", "-DNDEBUG", "-pthread", architecture_flag,
                              str(SOURCE), "-o", str(binary)]
    build = subprocess.run(command, cwd=binary_dir, env=env, capture_output=True, text=True,
                           errors="replace", check=False)
    # If a compiler does not recognize the optional hardware-tuning flag,
    # retain full -O3 optimization rather than failing installation.
    if build.returncode != 0 and compiler[0] != "cl":
        fallback = [item for item in command if item not in ("-mcpu=native", "-march=native")]
        build = subprocess.run(fallback, cwd=binary_dir, env=env, capture_output=True,
                               text=True, errors="replace", check=False)
        if build.returncode == 0:
            announce("Compiled with portable -O3 settings; native CPU flag unavailable.")
        command = fallback
    if build.returncode != 0:
        raise BuildError(f"Compiler exited with code {build.returncode}.\n"
                         f"Command: {' '.join(command)}\n{build.stdout}\n{build.stderr}")
    marker.write_text(json.dumps({"signature": signature, "compiler": compiler[0]}, indent=2),
                      encoding="utf-8")
    announce(f"Native binary ready: {binary.name} ({target}/{arch})")
    return binary


def _checkpoint_path(number: int) -> Path:
    digest = hashlib.sha256(str(number).encode("ascii")).hexdigest()[:20]
    path = ROOT / ".progress"
    path.mkdir(parents=True, exist_ok=True)
    return path / f"checkpoint_{digest}.json"


def _write_checkpoint(path: Path, *, number: int, next_multiplier: int, elapsed: float) -> None:
    payload = {"version": 1, "number": str(number), "next_multiplier": str(next_multiplier),
               "total_wall_seconds": elapsed}
    # os.replace works on both POSIX and Windows for an existing target.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                     dir=path.parent, prefix="tmp_", suffix=".json") as handle:
        temp = Path(handle.name)
        json.dump(payload, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read_checkpoint(path: Path, number: int) -> tuple[int, float] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != 1 or data.get("number") != str(number):
        raise ValueError("Checkpoint data does not match the chosen number.")
    pos, elapsed = int(data["next_multiplier"]), float(data["total_wall_seconds"])
    if pos < 2 or elapsed < 0:
        raise ValueError("Invalid checkpoint values.")
    return pos, elapsed


def _only_binary_digits(value: int) -> bool:
    return all(c in "01" for c in str(value))


def _python_fallback(
    number: int, start: int, limit: Optional[int], update: Callable[[int], None],
    interval_s: float = 1.2,
) -> tuple[int, int] | None:
    """Unbounded integer-correct sequential continuation (slower than native)."""
    m = start
    core = number
    while core % 10 == 0:
        core //= 10
    valid = bytearray(1_000_000)
    for mask in range(64):
        tail = sum(((mask >> bit) & 1) * (10 ** bit) for bit in range(6))
        valid[tail] = 1
    n6 = core % 1_000_000
    n9 = core % 1_000_000_000
    tail = (n6 * (m % 1_000_000)) % 1_000_000
    last_report = time.perf_counter()
    while limit is None or m <= limit:
        if valid[tail] and _only_binary_digits(n9 * (m % 1_000_000_000) % 1_000_000_000):
            if _only_binary_digits(core * m):
                return m, number * m
        m += 1
        tail += n6
        if tail >= 1_000_000:
            tail -= 1_000_000
        now = time.perf_counter()
        if now - last_report >= interval_s:
            update(m)
            last_report = now
    update(m)
    return None


def run_search(
    number: int | str,
    *,
    selected_platform: str,
    threads: Optional[int] = None,
    batch_size: int = 96_000_000,
    max_multiplier: Optional[int] = None,
    resume: bool = True,
    report_seconds: float = 1.2,
    progress: Optional[Callable[[dict], None]] = None,
    announce: Callable[[str], None] = print,
) -> Optional[SearchResult]:
    """Search every integer multiplier from 2 onward, in ascending ordered batches.

    A completed batch cannot be missing a smaller solution. Workers partition each
    batch, and the minimum worker result is selected before reporting a match.
    """
    began = time.perf_counter()
    target = selected_platform.strip().lower()
    actual = detected_platform()
    if target not in ("mac", "windows", "linux") or target != actual:
        raise ValueError(f"Selected platform '{target}' does not match detected platform '{actual}'.")
    try:
        n = int(number)
    except (ValueError, TypeError) as exc:
        raise ValueError("Number must be an integer.") from exc
    if n <= 0:
        raise ValueError("Number must be positive; zero has no nonzero binary-decimal product.")
    if threads is None:
        threads = min(os.cpu_count() or 4, 32)
    if not (1 <= threads <= 1024):
        raise ValueError("Thread count must be between 1 and 1024.")
    if batch_size <= 0 or batch_size > UINT64_MAX - 1:
        raise ValueError("Batch size must be in [1, UINT64_MAX - 1].")
    if max_multiplier is not None and max_multiplier < 2:
        raise ValueError("Max multiplier must be >= 2.")
    if report_seconds <= 0:
        raise ValueError("Report interval must be positive.")
    on_progress = progress if progress is not None else (lambda ev: announce(
        f"Checked to multiplier {ev['last_completed']:,} | "
        f"elapsed {ev['session_wall_seconds']:.1f} s"))
    checkpoint = _checkpoint_path(n)
    initial, prior = 2, 0.0
    if resume:
        saved = _read_checkpoint(checkpoint, n)
        if saved:
            initial, prior = saved
            announce(f"Resuming from multiplier {initial:,}; previous time: {prior:.2f} s")
    else:
        checkpoint.unlink(missing_ok=True)
    if max_multiplier is not None and initial > max_multiplier:
        announce("The saved checkpoint is already beyond the requested maximum multiplier.")
        return None

    def time_total() -> float:
        return prior + time.perf_counter() - began

    def emit(last: int, backend: str) -> None:
        _write_checkpoint(checkpoint, number=n, next_multiplier=last + 1,
                          elapsed=time_total())
        on_progress({"last_completed": last, "next_multiplier": last + 1,
                     "session_wall_seconds": time.perf_counter() - began,
                     "total_wall_seconds": time_total(), "backend": backend})

    multiplier = None
    product = None
    backend = "Native C++17"
    if n <= UINT64_MAX and initial <= UINT64_MAX:
        exe = ensure_native_binary(target, announce)
        native_stop = min(UINT64_MAX, max_multiplier if max_multiplier is not None else UINT64_MAX)
        command = [str(exe), "--number", str(n), "--start", str(initial),
                   "--batch", str(batch_size), "--stop", str(native_stop),
                   "--threads", str(threads), "--report-ms", str(max(1, int(report_seconds * 1000)))]
        process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, bufsize=1)
        lines = []
        saw_limit = False
        try:
            assert process.stdout is not None
            for raw in process.stdout:
                line = raw.strip()
                try:
                    event = json.loads(line)
                except ValueError:
                    lines.append(line)
                    continue
                if event.get("event") == "progress":
                    emit(int(event["last_completed"]), "Native C++17")
                elif event.get("event") == "found":
                    multiplier = int(event["multiplier"])
                    product = int(event["product"])
                    break
                elif event.get("event") == "limit":
                    saw_limit = True
                    initial = int(event["last_completed"]) + 1
            if multiplier is not None and process.poll() is None:
                # Native process exits immediately after emitting a found event.
                process.wait(timeout=10)
            elif process.poll() is None:
                process.wait(timeout=10)
            if process.returncode != 0:
                raise RuntimeError("Native engine error:\n" + "\n".join(lines[-15:]))
            if multiplier is None and not saw_limit:
                raise RuntimeError("Native engine exited without a final found/limit event.")
        except BaseException:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            raise
        finally:
            if process.stdout:
                process.stdout.close()
    if multiplier is None and (max_multiplier is None or initial <= max_multiplier):
        if initial <= UINT64_MAX and n <= UINT64_MAX:
            # No match up to the requested native limit; do not re-check an interval.
            initial = UINT64_MAX + 1
        backend = "Python arbitrary-precision continuation"
        announce("Switching to exact arbitrary-precision integer continuation (slower).")
        match = _python_fallback(n, initial, max_multiplier,
                                 lambda next_m: emit(next_m - 1, backend), report_seconds)
        if match is not None:
            multiplier, product = match
    if multiplier is None:
        announce("No result in the requested bounded interval; a resume checkpoint was saved.")
        return None
    assert product == n * multiplier and multiplier >= 2
    assert _only_binary_digits(product)
    checkpoint.unlink(missing_ok=True)
    return SearchResult(number=n, multiplier=multiplier, product=product,
                        total_wall_seconds=time_total(),
                        session_wall_seconds=time.perf_counter() - began,
                        previous_wall_seconds=prior, platform=target,
                        backend=backend, workers=threads)
