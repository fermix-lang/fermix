#!/usr/bin/env python3
"""Run `backends/native/tests/test_*.py` unittest modules in parallel subprocesses.

Zero external dependencies (stdlib only). Reuses a single Stage-1/Stage-2 compiler
(`FERMIX1_BIN` / `FERMIX_STAGE1_BIN` / `FERMIX1`, bootstrapping once if absent)
and builds shared `fermix-native` and `fcore_to_x86_64` binaries once in parallel,
passing them to all test modules via `FERMIX_NATIVE_BIN` and `FERMIX_N1_BIN`.
Each module runs in its own subprocess with an isolated `TMPDIR`.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
NATIVE_DIR = ROOT / "backends" / "native"
DEFAULT_TESTS_DIR = NATIVE_DIR / "tests"


def _load_build_module() -> Any:
    spec = importlib.util.spec_from_file_location("fermix_native_build", NATIVE_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def discover_modules(tests_dir: Path, pattern: str) -> list[str]:
    modules = sorted(p.stem for p in tests_dir.glob(pattern) if p.is_file())
    if not modules:
        raise RuntimeError(f"No test modules matching {pattern!r} under {tests_dir}")
    return modules


def shard_modules(modules: list[str], shard_index: int, shard_count: int) -> list[str]:
    """Deterministically partition `modules` across `shard_count` 1-based shards."""
    if shard_count < 1:
        raise ValueError(f"shard_count must be >= 1, got {shard_count}")
    if shard_index < 1 or shard_index > shard_count:
        raise ValueError(f"shard_index must be in 1..{shard_count}, got {shard_index}")
    if shard_count == 1:
        return list(modules)
    return [mod for idx, mod in enumerate(modules) if idx % shard_count == shard_index - 1]


def _resolve_existing_env_file(env: dict[str, str], *keys: str) -> str | None:
    for key in keys:
        val = env.get(key)
        if val and Path(val).is_file():
            return val
    return None


def _build_shared_native_tools(
    build: Any,
    stage1: Path,
    cc: str,
    work: Path,
    child_env: dict[str, str],
) -> None:
    targets: list[tuple[str, Path, Path]] = []
    if not _resolve_existing_env_file(child_env, "FERMIX_NATIVE_BIN"):
        targets.append(("FERMIX_NATIVE_BIN", NATIVE_DIR / "fermix_native.fmx", work / "fermix-native"))
    if not _resolve_existing_env_file(child_env, "FERMIX_N1_BIN"):
        targets.append(("FERMIX_N1_BIN", NATIVE_DIR / "fcore_to_x86_64.fmx", work / "fcore_to_x86_64"))
    if not targets:
        return

    t0 = time.monotonic()

    def _build_one(env_key: str, src: Path, out_bin: Path) -> tuple[str, Path]:
        sub_work = work / f"build_{out_bin.name}"
        sub_work.mkdir(parents=True, exist_ok=True)
        built = build.emit_and_build(stage1, src, out_bin, cc=cc, work=sub_work)
        return env_key, built

    with ThreadPoolExecutor(max_workers=len(targets)) as pool:
        futs = [pool.submit(_build_one, k, s, o) for k, s, o in targets]
        for fut in as_completed(futs):
            env_key, built_path = fut.result()
            child_env[env_key] = str(built_path)

    elapsed = time.monotonic() - t0
    names = ", ".join(out.name for _, _, out in targets)
    print(f"Built shared native tool(s) ({names}) in {elapsed:.2f}s", flush=True)


def run_module(
    module: str,
    root: Path,
    timeout_s: int,
    base_env: dict[str, str],
    tmp_root: Path,
) -> tuple[str, int, float, str]:
    t0 = time.monotonic()
    mod_tmp = tmp_root / f"mod_{module}"
    mod_tmp.mkdir(parents=True, exist_ok=True)
    env = base_env.copy()
    env["TMPDIR"] = str(mod_tmp)
    env["TEMP"] = str(mod_tmp)
    env["TMP"] = str(mod_tmp)
    cmd = [sys.executable, "-m", "unittest", f"backends.native.tests.{module}", "-v"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        elapsed = time.monotonic() - t0
        combined = (proc.stdout or "") + (proc.stderr or "")
        return module, proc.returncode, elapsed, combined
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - t0
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return (
            module,
            124,
            elapsed,
            f"{out}{err}\n[TIMEOUT] backends.native.tests.{module} exceeded {timeout_s}s\n",
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run backends/native/tests modules in parallel.")
    default_jobs = max(1, min(os.cpu_count() or 2, 4))
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=int(os.environ.get("FERMIX_NATIVE_TEST_JOBS", str(default_jobs))),
        help=f"Max concurrent test modules (default: {default_jobs})",
    )
    parser.add_argument("--tests-dir", type=Path, default=DEFAULT_TESTS_DIR)
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--timeout", type=int, default=300, help="Per-module timeout in seconds")
    parser.add_argument(
        "--shard-index",
        type=int,
        default=1,
        help="1-based shard index when partitioning tests (default: 1)",
    )
    parser.add_argument(
        "--shard-count",
        type=int,
        default=1,
        help="Total number of shards to partition tests across (default: 1)",
    )
    parser.add_argument(
        "--no-bootstrap",
        action="store_true",
        help="Skip building shared Stage-1 and native backend binaries before running tests",
    )
    args = parser.parse_args(argv)

    if args.shard_count < 1:
        parser.error(f"--shard-count must be >= 1, got {args.shard_count}")
    if args.shard_index < 1 or args.shard_index > args.shard_count:
        parser.error(f"--shard-index must be in 1..{args.shard_count}, got {args.shard_index}")

    jobs = max(1, args.jobs)
    all_modules = discover_modules(args.tests_dir, args.pattern)
    modules = shard_modules(all_modules, args.shard_index, args.shard_count)
    if not modules:
        print(
            f"Shard {args.shard_index}/{args.shard_count}: 0 of {len(all_modules)} native test modules assigned; nothing to run.",
            flush=True,
        )
        return 0

    child_env = os.environ.copy()
    overall_start = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="fermix_native_parallel_") as tmp_dir:
        work = Path(tmp_dir)
        build = _load_build_module()

        if not args.no_bootstrap:
            cc = child_env.get("CC") or build.find_cc()
            child_env["CC"] = cc
            existing_stage1 = _resolve_existing_env_file(
                child_env, "FERMIX1_BIN", "FERMIX_STAGE1_BIN", "FERMIX1"
            )
            if existing_stage1:
                stage1 = Path(existing_stage1)
            else:
                t0 = time.monotonic()
                stage1 = build.resolve_stage1(cc=cc, work=work)
                print(f"Bootstrapped shared Stage-1 compiler in {time.monotonic() - t0:.2f}s", flush=True)
            child_env["FERMIX1_BIN"] = str(stage1)
            child_env["FERMIX_STAGE1_BIN"] = str(stage1)
            child_env["FERMIX1"] = str(stage1)
            _build_shared_native_tools(build, stage1, cc, work, child_env)

        if args.shard_count > 1:
            print(
                f"Shard {args.shard_index}/{args.shard_count}: running {len(modules)} of "
                f"{len(all_modules)} native test modules with {jobs} parallel worker(s)...",
                flush=True,
            )
        else:
            print(f"Running {len(modules)} native test modules with {jobs} parallel worker(s)...", flush=True)

        wall_start = time.monotonic()
        results: list[tuple[str, int, float, str]] = []
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = {
                pool.submit(run_module, mod, ROOT, args.timeout, child_env, work): mod
                for mod in modules
            }
            for fut in as_completed(futures):
                mod, rc, elapsed, output = fut.result()
                results.append((mod, rc, elapsed, output))
                status = "PASS" if rc == 0 else f"FAIL(rc={rc})"
                print(f"[{status}] backends.native.tests.{mod} ({elapsed:.2f}s)", flush=True)

    wall_elapsed = time.monotonic() - wall_start
    total_wall = time.monotonic() - overall_start
    cpu_sum = sum(elapsed for _, _, elapsed, _ in results)
    failures = [item for item in results if item[1] != 0]

    for mod, rc, elapsed, output in sorted(failures, key=lambda x: x[0]):
        print(f"\n===== FAILED: backends.native.tests.{mod} (rc={rc}, {elapsed:.2f}s) =====", file=sys.stderr)
        print(output.rstrip(), file=sys.stderr)

    print("\nSlowest 5 native test modules:")
    for mod, rc, elapsed, _ in sorted(results, key=lambda x: x[2], reverse=True)[:5]:
        print(f"  - backends.native.tests.{mod}: {elapsed:.2f}s ({'ok' if rc == 0 else 'FAIL'})")

    speedup = (cpu_sum / wall_elapsed) if wall_elapsed > 0 else 1.0
    print(
        f"\nCompleted {len(results)} modules in {total_wall:.2f}s total wall "
        f"(tests: {wall_elapsed:.2f}s wall, {cpu_sum:.2f}s sum, {speedup:.2f}x parallelism); "
        f"{len(failures)} failed."
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
