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
import importlib.util
import os
import re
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

# Relative weight estimates (approximate cost units, grounded in PR #883 CI timings)
# for known heavy test modules so deterministic LPT sharding spreads slow
# compiler/subprocess suites evenly across CI shards. Unknown modules default to
# DEFAULT_MODULE_WEIGHT (1.0).
HEAVY_MODULE_WEIGHTS: dict[str, float] = {
    "test_stage1_c23_codegen_hygiene": 80.0,
    "test_cli_contract_matrix": 60.0,
    "test_fcore_tv_schema_offline": 59.0,
    "test_sugar_dot_enum_match_or": 35.0,
    "test_abi_diff": 35.0,
    "test_stage1_library_trap_hook": 30.0,
    "test_fcore_v2_simd_and_capability_lowering": 29.0,
    "test_c23_dead_prelude_pruning": 28.0,
    "test_native_subslice_lowering": 28.0,
    "test_runtime_sync_safety": 26.0,
    "test_hir_cfg_alias_projection": 40.0,
    "test_fcore_v2_chained_elseif": 38.0,
    "test_stage1_hot_loop_contract_folding": 24.0,
    "test_signed_wrap_zero_ub_codegen": 24.0,
    "test_sugar_pattern_bindings": 22.0,
    "test_abi_three_way_layout": 20.0,
    "test_stage1_eval_order_mmio_enum": 20.0,
    "test_std_library": 20.0,
    "test_native_x86_64_struct_enum_parity": 19.0,
    "test_tcb_seed_hygiene": 18.0,
    "test_fcore_v2_for_enum_match_parity": 17.0,
    "test_native_x86_64_agg_return_slot_parity": 16.0,
    "test_stage1_wrap_arith_tv_stdio": 16.0,
    "test_abi_header_portability": 16.0,
    "test_abi_v2_e2e": 15.0,
    "test_c23_ir_expr_lowering": 15.0,
    "test_interface_default_method_codegen": 14.0,
    "test_stage1_flatten_obs1_guards": 14.0,
    "test_fcore_v2_anf_eval_order_tv": 14.0,
    "test_abi_classifier_vectors": 14.0,
    "test_install_sh_security": 12.0,
    "test_seed_refresh_automation": 12.0,
    "test_native_x86_64_enum_param_and_payload_parity": 12.0,
    "test_native_payload_enum_sse_parity": 12.0,
    "test_native_x86_64_control_flow_parity": 11.0,
    "test_native_match_binder_scoping": 11.0,
    "test_new_syntax_gate": 11.0,
    "test_native_c23_differential_parity": 11.0,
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


_MULTI_TU_MIN_BYTES = 512 * 1024
_MULTI_TU_MIN_FNS = 32
_SPLIT_FN_PREFIX_RE = re.compile(
    r"^(?:FMX_MAYBE_UNUSED\s+)?static\s+(?:FMX_INLINE\s+)?([\w\s\*]+?)\b([A-Za-z_]\w*)\s*\("
)
_SPLIT_DECL_PREFIX_RE = re.compile(
    r"^(FMX_MAYBE_UNUSED\s+)?static\s+(?:FMX_INLINE\s+)?(?=[\w\s\*]+?\b([A-Za-z_]\w*)\s*\()"
)


def _strip_static_linkage(header_line: str, target_names: set[str]) -> str:
    """Drop `static [FMX_INLINE]` on a top-level fn decl/def if its name is in `target_names`."""
    m = _SPLIT_FN_PREFIX_RE.match(header_line)
    if not m or m.group(2) not in target_names:
        return header_line
    dm = _SPLIT_DECL_PREFIX_RE.match(header_line)
    if not dm:
        return header_line
    prefix = dm.group(1) or ""
    return prefix + header_line[dm.end():]


def _default_tu_shards() -> int:
    override = (os.environ.get("FERMIX_COMPILE_SHARDS") or "").strip()
    if override:
        return max(1, min(int(override), 16))
    return max(2, min(os.cpu_count() or 2, 8))


def _scan_brace_delta(line: str, in_block_comment: bool) -> tuple[int, bool]:
    """Return `(brace_delta, next_in_block_comment)` ignoring comments and string/char literals."""
    delta = 0
    in_str = False
    in_chr = False
    esc = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if in_block_comment:
            if ch == "*" and i + 1 < n and line[i + 1] == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if in_chr:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == "'":
                in_chr = False
            i += 1
            continue
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            break
        if ch == "/" and i + 1 < n and line[i + 1] == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == '"':
            in_str = True
        elif ch == "'":
            in_chr = True
        elif ch == "{":
            delta += 1
        elif ch == "}":
            delta -= 1
        i += 1
    return delta, in_block_comment


def split_monolithic_c(c_src: Path, out_dir: Path, num_shards: int) -> list[Path] | None:
    """Split a large generated monolithic C file into `common.h` + N shard `.c` files.

    Returns the list of generated `.c` paths, or `None` when the file is small or
    not safely splittable (caller falls back to single-TU compilation).
    """
    if num_shards < 2 or c_src.stat().st_size < _MULTI_TU_MIN_BYTES:
        return None

    lines = c_src.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    # Collect top-level function definition blocks (lines[start:end]).
    blocks: list[tuple[int, int, str | None]] = []
    preamble_end: int | None = None
    depth = 0
    in_bc = False
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if depth == 0 and not in_bc:
            stripped = line.lstrip()
            if stripped.startswith("#"):
                # Preprocessor directives after preamble starts -> abort split for safety.
                if preamble_end is not None:
                    return None
                i += 1
                continue
            m = _SPLIT_FN_PREFIX_RE.match(line)
            if m or line.startswith("int main("):
                is_main = line.startswith("int main(")
                name = None if is_main else m.group(2)
                # Keep tiny leading `fmx_*` inline runtime helpers in common.h.
                if preamble_end is None and name is not None and name.startswith("fmx_"):
                    d, in_bc = _scan_brace_delta(line, in_bc)
                    depth += d
                    i += 1
                    continue
                if preamble_end is None:
                    preamble_end = i
                start = i
                d, in_bc = _scan_brace_delta(line, in_bc)
                depth += d
                if depth == 0 and ";" in line and "{" not in line:
                    # Forward declaration only — stay in preamble.
                    if start == preamble_end:
                        preamble_end = None
                    i += 1
                    continue
                j = i + 1
                while j < n and depth > 0:
                    d, in_bc = _scan_brace_delta(lines[j], in_bc)
                    depth += d
                    j += 1
                if depth != 0:
                    return None
                blocks.append((start, j, name))
                i = j
                continue
            if preamble_end is not None and stripped and not stripped.startswith("//") and not stripped.startswith("/*"):
                return None
        d, in_bc = _scan_brace_delta(line, in_bc)
        depth += d
        i += 1

    if preamble_end is None or len(blocks) < _MULTI_TU_MIN_FNS:
        return None

    split_names = {name for _, _, name in blocks if name is not None}
    out_dir.mkdir(parents=True, exist_ok=True)

    # Build common.h with static linkage stripped on declarations of split functions.
    header_parts: list[str] = [
        "#ifndef FMX_MULTI_TU_COMMON_H\n#define FMX_MULTI_TU_COMMON_H\n"
    ]
    declared: set[str] = set()
    p_depth = 0
    p_bc = False
    for line in lines[:preamble_end]:
        if p_depth == 0 and not p_bc:
            m = _SPLIT_FN_PREFIX_RE.match(line)
            if m and m.group(2) in split_names:
                declared.add(m.group(2))
                header_parts.append(_strip_static_linkage(line, split_names))
            else:
                header_parts.append(line)
        else:
            header_parts.append(line)
        d, p_bc = _scan_brace_delta(line, p_bc)
        p_depth += d

    # Emit prototypes for any split function that lacked an explicit forward decl.
    for start, _, name in blocks:
        if name is not None and name not in declared:
            sig_line = lines[start].rstrip("\r\n")
            brace_idx = sig_line.find("{")
            if brace_idx > 0:
                proto = _strip_static_linkage(sig_line[:brace_idx].rstrip() + ";\n", split_names)
                header_parts.append(proto)
    header_parts.append("#endif\n")
    (out_dir / "common.h").write_text("".join(header_parts), encoding="utf-8")

    # Balance function blocks across shards by byte size (LPT greedy assignment).
    shards_bytes = [0] * num_shards
    shards_blocks: list[list[tuple[int, int, str | None]]] = [[] for _ in range(num_shards)]
    sized = sorted(
        ((sum(len(lines[k]) for k in range(s, e)), idx, (s, e, name)) for idx, (s, e, name) in enumerate(blocks)),
        key=lambda item: (-item[0], item[1]),
    )
    for bsz, _, blk in sized:
        target = min(range(num_shards), key=lambda k: (shards_bytes[k], len(shards_blocks[k]), k))
        shards_blocks[target].append(blk)
        shards_bytes[target] += bsz

    shard_paths: list[Path] = []
    for sidx, sblks in enumerate(shards_blocks):
        if not sblks:
            continue
        sblks.sort(key=lambda b: b[0])
        parts = ['#include "common.h"\n\n']
        for s, e, name in sblks:
            if name is not None:
                parts.append(_strip_static_linkage(lines[s], split_names))
                parts.extend(lines[s + 1 : e])
            else:
                parts.extend(lines[s:e])
            parts.append("\n")
        sp = out_dir / f"shard_{sidx:02d}.c"
        sp.write_text("".join(parts), encoding="utf-8")
        shard_paths.append(sp)
    return shard_paths


def compile_c_binary(
    cc: str,
    c_src: Path,
    runtime_dir: Path,
    out: Path,
    opt_flag: str = "-O2",
    *,
    shards: int | None = None,
    extra_cflags: tuple[str, ...] | list[str] = (),
    extra_ldflags: tuple[str, ...] | list[str] = (),
    include_fwrapv: bool = True,
    std_candidates: tuple[str, ...] = ("c23", "c2x"),
    cwd: Path | None = None,
) -> None:
    rt_c = runtime_dir / "fermix_std.c"
    num_shards = _default_tu_shards() if shards is None else max(1, shards)
    run_cwd = ROOT if cwd is None else cwd
    wrapv = ["-fwrapv"] if include_fwrapv else []
    last_err = ""
    for std in std_candidates:
        if num_shards >= 2:
            with tempfile.TemporaryDirectory(prefix="fmx_multitu_") as split_tmp:
                split_dir = Path(split_tmp)
                shard_srcs = split_monolithic_c(c_src, split_dir, num_shards)
                if shard_srcs is not None:
                    compile_jobs: list[tuple[Path, Path]] = [
                        (sp, split_dir / f"{sp.stem}.o") for sp in shard_srcs
                    ]
                    compile_jobs.append((rt_c, split_dir / "fermix_std.o"))
                    base_flags = [
                        f"-std={std}",
                        opt_flag,
                        *wrapv,
                        *extra_cflags,
                        "-pipe",
                        f"-I{split_dir}",
                        f"-I{runtime_dir}",
                        "-c",
                    ]

                    def _compile_one(job: tuple[Path, Path], flags: list[str] = base_flags) -> tuple[int, str]:
                        src_p, obj_p = job
                        proc = subprocess.run(
                            [cc, *flags, str(src_p), "-o", str(obj_p)],
                            cwd=run_cwd,
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        return proc.returncode, (proc.stderr or proc.stdout).strip()

                    failed = False
                    with ThreadPoolExecutor(max_workers=min(num_shards + 1, len(compile_jobs))) as pool:
                        futs = [pool.submit(_compile_one, job) for job in compile_jobs]
                        for fut in as_completed(futs):
                            rc, err = fut.result()
                            if rc != 0:
                                last_err = err
                                failed = True
                    if not failed:
                        objs = [str(obj_p) for _, obj_p in compile_jobs]
                        link_proc = subprocess.run(
                            [cc, f"-std={std}", opt_flag, *wrapv, *objs, *extra_ldflags, "-o", str(out)],
                            cwd=run_cwd,
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        if link_proc.returncode == 0 and out.is_file():
                            return
                        last_err = (link_proc.stderr or link_proc.stdout).strip()
                    continue

        common = [
            opt_flag,
            *wrapv,
            *extra_cflags,
            "-pipe",
            f"-I{runtime_dir}",
            str(c_src),
            str(rt_c),
            *extra_ldflags,
            "-o",
            str(out),
        ]
        proc = subprocess.run(
            [cc, f"-std={std}", *common],
            cwd=run_cwd,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and out.is_file():
            return
        last_err = (proc.stderr or proc.stdout).strip()
    raise RuntimeError(f"Failed to compile {c_src} with {cc}:\n{last_err}")


def _try_reuse_cached_seed(
    root: Path,
    cc: str,
    seed_c: Path,
    runtime_dir: Path,
    seed_bin: Path,
    seed_cache_dir: Path | None,
) -> bool:
    """Reuse precompiled Stage-1 seed binary from `verify-bootstrap.py` cache when available."""
    resolved_dir_str = os.environ.get("FERMIX_SEED_CACHE_DIR")
    cache_dir = seed_cache_dir if seed_cache_dir is not None else (Path(resolved_dir_str) if resolved_dir_str else None)
    if cache_dir is None:
        return False
    vb_path = root / "scripts" / "verify-bootstrap.py"
    if not vb_path.is_file():
        return False
    spec = importlib.util.spec_from_file_location("fermix_verify_bootstrap_cache", vb_path)
    if spec is None or spec.loader is None:
        return False
    vb_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vb_mod)
    std_c = runtime_dir / "fermix_std.c"
    return bool(
        vb_mod._compile_seed_with_cache(
            cc,
            seed_c,
            std_c,
            runtime_dir,
            seed_bin,
            root,
            opt_level="O1",
            use_cache=True,
            cache_dir=cache_dir,
        )
    )


def bootstrap_shared_stage2(
    root: Path,
    work: Path,
    stage2_opt: str | None = None,
    *,
    seed_cache_dir: Path | None = None,
) -> Path:
    """Compile seed (or reuse cached seed) -> emit current stage1 source -> compile shared stage2 binary."""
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

    t_seed = time.monotonic()
    used_cache = False
    if seed_cache_dir is not None or os.environ.get("FERMIX_SEED_CACHE_DIR"):
        used_cache = _try_reuse_cached_seed(root, cc, seed_c, runtime_dir, seed_bin, seed_cache_dir)
    else:
        compile_c_binary(cc, seed_c, runtime_dir, seed_bin, opt_flag="-O1")
    seed_elapsed = time.monotonic() - t_seed

    t_emit = time.monotonic()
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
    emit_elapsed = time.monotonic() - t_emit

    t_s2 = time.monotonic()
    compile_c_binary(cc, stage2_c, runtime_dir, stage2_bin, opt_flag=resolved_opt)
    s2_elapsed = time.monotonic() - t_s2

    elapsed = time.monotonic() - t0
    cache_tag = "hit" if used_cache else "miss"
    print(
        f"Bootstrapped shared Stage-2 compiler in {elapsed:.2f}s "
        f"({stage2_bin.name}, {resolved_opt}; "
        f"seed={seed_elapsed:.2f}s cache={cache_tag}, "
        f"emit_stage2={emit_elapsed:.2f}s, stage2_compile={s2_elapsed:.2f}s)",
        flush=True,
    )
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
            child_env["FERMIX_STAGE2_BIN"] = str(stage2_bin)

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
