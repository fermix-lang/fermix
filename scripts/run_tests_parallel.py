#!/usr/bin/env python3
"""Run `tests/test_*.py` unittest modules in parallel subprocesses.

Zero external dependencies (stdlib only). When `FERMIX1_BIN` / `FERMIX_STAGE1_BIN`
are not already set, bootstraps a shared Stage-2 compiler (`seed -> stage2`) once
from `bootstrap/stage1/fermix1.fmx` and shares it across all test modules via
`FERMIX1_BIN` / `FERMIX_STAGE1_BIN`. This both avoids ~20x redundant C compiles
and ensures decoupled-seed PRs editing `bootstrap/stage1/` test their own changes.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


ALLOWED_STAGE2_OPT_FLAGS = frozenset({"-O0", "-O1", "-O2", "-O3", "-Os", "-Oz", "-Og"})
DEFAULT_MODULE_WEIGHT = 1.0

# Relative weight estimates (approximate cost units) for known heavy test modules
# so deterministic LPT sharding spreads slow compiler/subprocess suites evenly
# across CI shards. Unknown modules default to DEFAULT_MODULE_WEIGHT (1.0).
HEAVY_MODULE_WEIGHTS: dict[str, float] = {
    "test_stage1_c23_codegen_hygiene": 45.0,
    "test_hir_cfg_alias_projection": 40.0,
    "test_sugar_dot_enum_match_or": 35.0,
    "test_abi_diff": 35.0,
    "test_stage1_library_trap_hook": 30.0,
    "test_c23_dead_prelude_pruning": 28.0,
    "test_runtime_sync_safety": 26.0,
    "test_stage1_hot_loop_contract_folding": 24.0,
    "test_signed_wrap_zero_ub_codegen": 24.0,
    "test_sugar_pattern_bindings": 22.0,
    "test_stage1_eval_order_mmio_enum": 20.0,
    "test_std_library": 20.0,
    "test_cli_contract_matrix": 18.0,
    "test_tcb_seed_hygiene": 18.0,
    "test_stage1_wrap_arith_tv_stdio": 16.0,
    "test_abi_header_portability": 16.0,
    "test_c23_ir_expr_lowering": 15.0,
    "test_interface_default_method_codegen": 14.0,
    "test_abi_v2_e2e": 14.0,
    "test_stage1_flatten_obs1_guards": 14.0,
    "test_fcore_v2_anf_eval_order_tv": 14.0,
    "test_install_sh_security": 12.0,
    "test_seed_refresh_automation": 12.0,
    "test_verify_governance": 10.0,
    "test_verify_translation_validation": 10.0,
    "test_stage1_parity_diagnostics_comptime": 10.0,
    "test_sarif_adapter": 8.0,
}

# Fixed extra gate overhead (relative cost units) on the 4-shard Ubuntu CI matrix
# (ABI RC & showcase on shard 1, stress & @flatten asm on shard 2, quality gate
# on shard 3, standalone tool tests on shard 4).
CI_SHARD_BASE_LOAD_4: tuple[float, float, float, float] = (20.0, 50.0, 20.0, 10.0)


def resolve_stage2_opt_flag(env: dict[str, str] | None = None) -> str:
    """Resolve and validate the GCC optimization flag for Stage-2 bootstrap.

    Precedence:
    1. Explicit `FERMIX_STAGE2_OPT` env var (validated against ALLOWED_STAGE2_OPT_FLAGS).
    2. Truthy `CI` env var (`1`, `true`, `yes`) -> `-O1` (faster compile on cache miss).
    3. Default -> `-O2` (faster Stage-2 runtime for local dev runs).
    """
    source = os.environ if env is None else env
    explicit = (source.get("FERMIX_STAGE2_OPT") or "").strip()
    if explicit:
        if explicit not in ALLOWED_STAGE2_OPT_FLAGS:
            allowed = ", ".join(sorted(ALLOWED_STAGE2_OPT_FLAGS))
            raise ValueError(f"Invalid FERMIX_STAGE2_OPT={explicit!r}; expected one of: {allowed}")
        return explicit
    ci_val = (source.get("CI") or "").strip().lower()
    if ci_val in {"1", "true", "yes"}:
        return "-O1"
    return "-O2"


def find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found on PATH (set CC or install gcc/clang)")


def compile_c_binary(cc: str, c_src: Path, runtime_dir: Path, out: Path, opt_flag: str = "-O2") -> None:
    common = [
        opt_flag,
        "-fwrapv",
        f"-I{runtime_dir}",
        str(c_src),
        str(runtime_dir / "fermix_std.c"),
        "-o",
        str(out),
    ]
    last_err = ""
    for std in ("c23", "c2x"):
        proc = subprocess.run(
            [cc, f"-std={std}", *common],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and out.is_file():
            return
        last_err = (proc.stderr or proc.stdout).strip()
    raise RuntimeError(f"Failed to compile {c_src} with {cc}:\n{last_err}")


def bootstrap_shared_stage2(root: Path, work: Path, stage2_opt: str | None = None) -> Path:
    """Compile seed -> emit current stage1 source -> compile shared stage2 binary."""
    seed_c = root / "bootstrap" / "seed" / "fermix1.c"
    stage1_fmx = root / "bootstrap" / "stage1" / "fermix1.fmx"
    runtime_dir = root / "runtime"
    if not seed_c.is_file() or not stage1_fmx.is_file():
        raise RuntimeError(f"Missing bootstrap sources: {seed_c} / {stage1_fmx}")

    resolved_opt = (
        resolve_stage2_opt_flag()
        if stage2_opt is None
        else resolve_stage2_opt_flag({"FERMIX_STAGE2_OPT": stage2_opt})
    )
    t0 = time.monotonic()
    cc = find_cc()
    seed_bin = work / f"fermix1_seed{EXE_SUFFIX}"
    stage2_c = work / "fermix1_stage2.c"
    stage2_bin = work / f"fermix1_stage2{EXE_SUFFIX}"

    compile_c_binary(cc, seed_c, runtime_dir, seed_bin, opt_flag="-O2")
    emit = subprocess.run(
        [str(seed_bin), "emit", str(stage1_fmx), str(stage2_c)],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if emit.returncode != 0 or not stage2_c.is_file():
        err = (emit.stderr or emit.stdout).strip()
        raise RuntimeError(f"Stage-1 emit of {stage1_fmx} failed (rc={emit.returncode}):\n{err}")

    compile_c_binary(cc, stage2_c, runtime_dir, stage2_bin, opt_flag=resolved_opt)
    elapsed = time.monotonic() - t0
    print(f"Bootstrapped shared Stage-2 compiler in {elapsed:.2f}s ({stage2_bin.name}, {resolved_opt})", flush=True)
    return stage2_bin


def discover_modules(tests_dir: Path, pattern: str) -> list[str]:
    modules = sorted(p.stem for p in tests_dir.glob(pattern) if p.is_file())
    if not modules:
        raise RuntimeError(f"No test modules matching {pattern!r} under {tests_dir}")
    return modules


def module_weight(module: str, weights: dict[str, float] | None = None) -> float:
    table = HEAVY_MODULE_WEIGHTS if weights is None else weights
    return float(table.get(module, DEFAULT_MODULE_WEIGHT))


def shard_modules(
    modules: list[str],
    shard_index: int,
    shard_count: int,
    *,
    weights: dict[str, float] | None = None,
    base_loads: tuple[float, ...] | list[float] | None = None,
) -> list[str]:
    """Deterministically partition `modules` across `shard_count` 1-based shards using LPT.

    Assigns heaviest modules first to the shard with the lowest accumulated load
    (breaking ties by module count, then shard index). Returning each shard in
    assignment order also schedules heavy modules first within the shard pool.
    """
    if shard_count < 1:
        raise ValueError(f"shard_count must be >= 1, got {shard_count}")
    if shard_index < 1 or shard_index > shard_count:
        raise ValueError(f"shard_index must be in 1..{shard_count}, got {shard_index}")
    if shard_count == 1:
        return list(modules)

    table = HEAVY_MODULE_WEIGHTS if weights is None else weights
    if base_loads is not None:
        if len(base_loads) != shard_count:
            raise ValueError(f"base_loads length {len(base_loads)} must equal shard_count {shard_count}")
        loads = [float(x) for x in base_loads]
    elif shard_count == 4 and weights is None and len(modules) >= 2 * shard_count:
        loads = [float(x) for x in CI_SHARD_BASE_LOAD_4]
    else:
        loads = [0.0] * shard_count

    buckets: list[list[str]] = [[] for _ in range(shard_count)]
    ordered = sorted(modules, key=lambda m: (-module_weight(m, table), m))
    for mod in ordered:
        target = min(range(shard_count), key=lambda i: (loads[i], len(buckets[i]), i))
        buckets[target].append(mod)
        loads[target] += module_weight(mod, table)
    return buckets[shard_index - 1]


def run_module(
    module: str,
    root: Path,
    timeout_s: int,
    env: dict[str, str],
) -> tuple[str, int, float, str]:
    t0 = time.monotonic()
    cmd = [sys.executable, "-m", "unittest", f"tests.{module}", "-v"]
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
        return module, 124, elapsed, f"{out}{err}\n[TIMEOUT] tests.{module} exceeded {timeout_s}s\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run unittest modules in parallel.")
    default_jobs = max(1, min(os.cpu_count() or 2, 4))
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=int(os.environ.get("FERMIX_TEST_JOBS", str(default_jobs))),
        help=f"Max concurrent test modules (default: {default_jobs})",
    )
    parser.add_argument("--tests-dir", type=Path, default=ROOT / "tests")
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--timeout", type=int, default=600, help="Per-module timeout in seconds")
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
        help="Skip bootstrapping a shared Stage-2 compiler before running tests",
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
            f"Shard {args.shard_index}/{args.shard_count}: 0 of {len(all_modules)} test modules assigned; nothing to run.",
            flush=True,
        )
        return 0
    child_env = os.environ.copy()

    with tempfile.TemporaryDirectory(prefix="fermix_parallel_stage2_") as tmp_dir:
        if (
            not args.no_bootstrap
            and not child_env.get("FERMIX1_BIN")
            and not child_env.get("FERMIX_STAGE1_BIN")
            and (ROOT / "bootstrap" / "stage1" / "fermix1.fmx").is_file()
        ):
            stage2_bin = bootstrap_shared_stage2(ROOT, Path(tmp_dir))
            child_env["FERMIX1_BIN"] = str(stage2_bin)
            child_env["FERMIX_STAGE1_BIN"] = str(stage2_bin)

        if args.shard_count > 1:
            print(
                f"Shard {args.shard_index}/{args.shard_count}: running {len(modules)} of "
                f"{len(all_modules)} test modules with {jobs} parallel worker(s)...",
                flush=True,
            )
        else:
            print(f"Running {len(modules)} test modules with {jobs} parallel worker(s)...", flush=True)

        wall_start = time.monotonic()
        results: list[tuple[str, int, float, str]] = []
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = {pool.submit(run_module, mod, ROOT, args.timeout, child_env): mod for mod in modules}
            for fut in as_completed(futures):
                mod, rc, elapsed, output = fut.result()
                results.append((mod, rc, elapsed, output))
                status = "PASS" if rc == 0 else f"FAIL(rc={rc})"
                print(f"[{status}] tests.{mod} ({elapsed:.2f}s)", flush=True)

    wall_elapsed = time.monotonic() - wall_start
    cpu_sum = sum(elapsed for _, _, elapsed, _ in results)
    failures = [item for item in results if item[1] != 0]

    for mod, rc, elapsed, output in sorted(failures, key=lambda x: x[0]):
        print(f"\n===== FAILED: tests.{mod} (rc={rc}, {elapsed:.2f}s) =====", file=sys.stderr)
        print(output.rstrip(), file=sys.stderr)

    print("\nSlowest 5 test modules:")
    for mod, rc, elapsed, _ in sorted(results, key=lambda x: x[2], reverse=True)[:5]:
        print(f"  - tests.{mod}: {elapsed:.2f}s ({'ok' if rc == 0 else 'FAIL'})")

    speedup = (cpu_sum / wall_elapsed) if wall_elapsed > 0 else 1.0
    print(
        f"\nCompleted {len(results)} modules in {wall_elapsed:.2f}s wall "
        f"({cpu_sum:.2f}s total, {speedup:.2f}x parallelism); {len(failures)} failed."
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
