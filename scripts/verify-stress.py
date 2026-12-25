#!/usr/bin/env python3
"""Standalone Stage-1 Adversarial Stress Testing Suite Runner (Issue #100).

Compiles `fermix1` directly from `bootstrap/seed/fermix1.c` (or accepts `--stage1`),
validates 1-to-1 sync between `tests/stress/*.fmx` and the stress manifest, and
executes curated adversarial `.fmx` stress cases across five categories:
  1. `generics_structs`    — nested generic containers, nested structs, inout writeback, RAII Drop
  2. `enums_match`         — multi-variant tagged enums (struct/tuple/unit), nested exhaustive match
  3. `control_flow_defer`  — nested blocks, early returns, error propagation, LIFO defer/errdefer
  4. `slice_bulk_bce`      — @copy_slice/@fill_slice/@move_slice, dominated interval BCE, OOB traps
  5. `kernel_freestanding` — @packed frozen struct, bitfields, @sat_*/@wrap_*, loop(max=N), freestanding

All hosted cases are compiled with `-std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined`
and executed under ASan + UBSan (+ LeakSanitizer on Linux). Known unfixed Stage-1 bugs discovered
by the stress corpus are tracked as `xfail` minimal repros so CI remains green while reporting
exact repro status.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
STRESS_DIR = REPO_ROOT / "tests" / "stress"
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"

REQUIRED_CATEGORIES: frozenset[str] = frozenset(
    {
        "generics_structs",
        "enums_match",
        "control_flow_defer",
        "slice_bulk_bce",
        "kernel_freestanding",
    }
)

VALID_MODES: frozenset[str] = frozenset(
    {
        "asan_ubsan",
        "expect_trap",
        "freestanding",
        "xfail",
    }
)

FORBIDDEN_FREESTANDING_HEADERS: tuple[str, ...] = (
    "<stdio.h>",
    "<stdlib.h>",
    "<string.h>",
)


@dataclass(frozen=True)
class StressCase:
    name: str
    file: str
    category: str
    mode: str
    bce_zero_checks: tuple[str, ...] = ()
    bce_nonzero_checks: tuple[str, ...] = ()
    expected_trap_stderr: str = ""
    xfail_reason: str = ""
    xfail_stage: str = ""  # "emit", "gcc", or "run"


@dataclass(frozen=True)
class CaseResult:
    name: str
    file: str
    category: str
    mode: str
    status: str  # "PASS", "FAIL", "XFAIL", "XPASS", "SKIP"
    detail: str = ""


STRESS_CASES: tuple[StressCase, ...] = (
    StressCase(
        name="01_nested_generics_structs",
        file="01_nested_generics_structs.fmx",
        category="generics_structs",
        mode="asan_ubsan",
    ),
    StressCase(
        name="02_inout_deep_writeback",
        file="02_inout_deep_writeback.fmx",
        category="generics_structs",
        mode="asan_ubsan",
    ),
    StressCase(
        name="03_tagged_enums_complex_match",
        file="03_tagged_enums_complex_match.fmx",
        category="enums_match",
        mode="asan_ubsan",
    ),
    StressCase(
        name="04_defer_errdefer_lifo_errors",
        file="04_defer_errdefer_lifo_errors.fmx",
        category="control_flow_defer",
        mode="asan_ubsan",
    ),
    StressCase(
        name="05_loop_control_defer_unwind",
        file="05_loop_control_defer_unwind.fmx",
        category="control_flow_defer",
        mode="asan_ubsan",
    ),
    StressCase(
        name="06_slice_bulk_intrinsics",
        file="06_slice_bulk_intrinsics.fmx",
        category="slice_bulk_bce",
        mode="asan_ubsan",
    ),
    StressCase(
        name="07_dominated_interval_bce",
        file="07_dominated_interval_bce.fmx",
        category="slice_bulk_bce",
        mode="asan_ubsan",
        bce_zero_checks=(
            "bce_sum_signed_guard",
            "bce_sum_unsigned_split",
            "bce_sum_early_return",
            "bce_sum_while_guard",
        ),
        bce_nonzero_checks=(
            "bce_control_unguarded",
            "bce_control_mutated_base",
        ),
    ),
    StressCase(
        name="08_slice_oob_trap",
        file="08_slice_oob_trap.fmx",
        category="slice_bulk_bce",
        mode="expect_trap",
        expected_trap_stderr="out of bounds",
    ),
    StressCase(
        name="09_bulk_slice_oob_trap",
        file="09_bulk_slice_oob_trap.fmx",
        category="slice_bulk_bce",
        mode="expect_trap",
        expected_trap_stderr="@copy_slice out of bounds",
    ),
    StressCase(
        name="10_kernel_packed_bitfields_arith",
        file="10_kernel_packed_bitfields_arith.fmx",
        category="kernel_freestanding",
        mode="asan_ubsan",
    ),
    StressCase(
        name="11_freestanding_zero_ffi_kernel",
        file="11_freestanding_zero_ffi_kernel.fmx",
        category="kernel_freestanding",
        mode="freestanding",
    ),
    # Promoted regression tests for Stage-1 bugs fixed in Issue #100:
    StressCase(
        name="12_transitive_generic_struct_order",
        file="12_transitive_generic_struct_order.fmx",
        category="generics_structs",
        mode="asan_ubsan",
    ),
    StressCase(
        name="13_field_reassign_drop_leak",
        file="13_field_reassign_drop_leak.fmx",
        category="generics_structs",
        mode="asan_ubsan",
    ),
    StressCase(
        name="14_catch_block_expr_codegen",
        file="14_catch_block_expr_codegen.fmx",
        category="control_flow_defer",
        mode="asan_ubsan",
    ),
    StressCase(
        name="15_loop_defer_break_continue",
        file="15_loop_defer_break_continue.fmx",
        category="control_flow_defer",
        mode="asan_ubsan",
    ),
    StressCase(
        name="16_match_unit_enum_returning_payload",
        file="16_match_unit_enum_returning_payload.fmx",
        category="enums_match",
        mode="asan_ubsan",
    ),
    StressCase(
        name="17_lz4_cursor_bce_wildcopy",
        file="17_lz4_cursor_bce_wildcopy.fmx",
        category="slice_bulk_bce",
        mode="asan_ubsan",
        bce_zero_checks=(
            "lz4_hot_loop_cursor_bce",
            "lz4_stepped_cursor_bce",
            "lz4_if_guard_cursor_bce",
        ),
        bce_nonzero_checks=(
            "lz4_control_insufficient_margin",
            "lz4_control_unguarded",
        ),
    ),
    StressCase(
        name="18_hir_cfg_dataflow",
        file="18_hir_cfg_dataflow.fmx",
        category="control_flow_defer",
        mode="asan_ubsan",
    ),
    StressCase(
        name="19_flatten_zero_overhead",
        file="19_flatten_zero_overhead.fmx",
        category="slice_bulk_bce",
        mode="asan_ubsan",
        bce_zero_checks=(
            "flatten_sum_guarded",
            "flatten_fsm_scan",
            "flatten_generic_fold",
        ),
    ),
    StressCase(
        name="20_in_readonly_borrow",
        file="20_in_readonly_borrow.fmx",
        category="generics_structs",
        mode="asan_ubsan",
        bce_zero_checks=(
            "read_u8",
            "read_u16_le",
            "pair_xor",
            "elf64_checksum_window",
        ),
    ),
    StressCase(
        name="21_slice_views_and_flat_branch",
        file="21_slice_views_and_flat_branch.fmx",
        category="slice_bulk_bce",
        mode="asan_ubsan",
        bce_zero_checks=(
            "slice_xor_checksum",
            "slice_cursor_copy_xor",
            "slice_window_sum",
        ),
    ),
    StressCase(
        name="22_cursor_flatten_and_expr_if_match",
        file="22_cursor_flatten_and_expr_if_match.fmx",
        category="slice_bulk_bce",
        mode="asan_ubsan",
        bce_zero_checks=(
            "flatten_dual_cursor_copy",
            "flatten_pkt_score",
        ),
    ),
    StressCase(
        name="23_dynamic_subslice_dns_quic",
        file="23_dynamic_subslice_dns_quic.fmx",
        category="slice_bulk_bce",
        mode="asan_ubsan",
        bce_zero_checks=(
            "quic_tls_record_checksum",
            "quic_positive_if_record_sum",
            "dns_tail_rr_checksum",
            "dynamic_window_subslice_sum",
            "dns_header_early_exit_id",
        ),
    ),
    StressCase(
        name="24_try_match_defer_fallthrough",
        file="24_try_match_defer_fallthrough.fmx",
        category="control_flow_defer",
        mode="asan_ubsan",
    ),
    StressCase(
        name="25_c_reserved_keyword_idents",
        file="25_c_reserved_keyword_idents.fmx",
        category="generics_structs",
        mode="asan_ubsan",
    ),
    StressCase(
        name="26_control_flow_multibranch_bounds",
        file="26_control_flow_multibranch_bounds.fmx",
        category="control_flow_defer",
        mode="asan_ubsan",
    ),
    StressCase(
        name="27_resilient_struct_vwt_layout_move",
        file="27_resilient_struct_vwt_layout_move.fmx",
        category="generics_structs",
        mode="asan_ubsan",
    ),
    StressCase(
        name="28_defer_errdefer_catch_unwind_stack",
        file="28_defer_errdefer_catch_unwind_stack.fmx",
        category="control_flow_defer",
        mode="asan_ubsan",
    ),
    StressCase(
        name="29_comptime_fold_and_fuel_oracle",
        file="29_comptime_fold_and_fuel_oracle.fmx",
        category="kernel_freestanding",
        mode="asan_ubsan",
    ),
    StressCase(
        name="30_flatten_bitwise_bce_hotpath",
        file="30_flatten_bitwise_bce_hotpath.fmx",
        category="slice_bulk_bce",
        mode="asan_ubsan",
    ),
    StressCase(
        name="31_scalar_channel_golden_baselines",
        file="31_scalar_channel_golden_baselines.fmx",
        category="kernel_freestanding",
        mode="asan_ubsan",
    ),
    StressCase(
        name="32_nested_generic_monomorph_stream",
        file="32_nested_generic_monomorph_stream.fmx",
        category="generics_structs",
        mode="asan_ubsan",
    ),
    StressCase(
        name="33_slice_projection_in_inout_pipeline",
        file="33_slice_projection_in_inout_pipeline.fmx",
        category="slice_bulk_bce",
        mode="asan_ubsan",
    ),
    StressCase(
        name="34_enum_payload_exhaustive_dispatch",
        file="34_enum_payload_exhaustive_dispatch.fmx",
        category="enums_match",
        mode="asan_ubsan",
    ),
    StressCase(
        name="35_export_c_abi_roundtrip",
        file="35_export_c_abi_roundtrip.fmx",
        category="generics_structs",
        mode="asan_ubsan",
    ),
)


def find_c_compiler(override: str | None = None) -> str:
    candidates: list[str | None] = [override, os.environ.get("CC"), "gcc", "clang", "cc"]
    for cand in candidates:
        if cand and shutil.which(cand):
            return cand
    raise RuntimeError("No C compiler (CC/gcc/clang/cc) found on PATH")


def discover_stress_files(stress_dir: Path = STRESS_DIR) -> list[str]:
    if not stress_dir.is_dir():
        return []
    return sorted(p.name for p in stress_dir.glob("*.fmx") if p.is_file())


def validate_manifest(
    cases: tuple[StressCase, ...] = STRESS_CASES,
    stress_dir: Path = STRESS_DIR,
) -> list[str]:
    errors: list[str] = []
    seen_names: set[str] = set()
    seen_files: set[str] = set()
    seen_categories: set[str] = set()

    for case in cases:
        if case.name in seen_names:
            errors.append(f"Duplicate stress case name: {case.name}")
        seen_names.add(case.name)

        if case.file in seen_files:
            errors.append(f"Duplicate stress case file: {case.file}")
        seen_files.add(case.file)

        if case.category not in REQUIRED_CATEGORIES:
            errors.append(f"{case.name}: unknown category `{case.category}`")
        else:
            seen_categories.add(case.category)

        if case.mode not in VALID_MODES:
            errors.append(f"{case.name}: invalid mode `{case.mode}`")

        if case.mode == "xfail" and (not case.xfail_reason or case.xfail_stage not in {"emit", "gcc", "run"}):
            errors.append(f"{case.name}: xfail case must set xfail_reason and xfail_stage in {{emit,gcc,run}}")

        if not (stress_dir / case.file).is_file():
            errors.append(f"{case.name}: missing stress fixture `{stress_dir / case.file}`")

    missing_cats = sorted(REQUIRED_CATEGORIES - seen_categories)
    if missing_cats:
        errors.append(f"Manifest missing required categories: {', '.join(missing_cats)}")

    discovered = set(discover_stress_files(stress_dir))
    unregistered = sorted(discovered - seen_files)
    if unregistered:
        errors.append(f"Unregistered .fmx files in {stress_dir}: {', '.join(unregistered)}")

    return errors


def extract_c_function_body(c_source: str, fn_name: str) -> str | None:
    pattern = re.compile(rf"\b{re.escape(fn_name)}\s*\([^)]*\)\s*\{{")
    match = pattern.search(c_source)
    if not match:
        return None
    start = match.end()
    depth = 1
    idx = start
    while idx < len(c_source) and depth > 0:
        ch = c_source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        idx += 1
    return c_source[start:idx]


def verify_bce_counts(c_source: str, case: StressCase) -> str | None:
    for fn_name in case.bce_zero_checks:
        body = extract_c_function_body(c_source, fn_name)
        if body is None:
            return f"BCE check: missing function `{fn_name}` in emitted C"
        count = body.count("fmx_idx_check")
        if count != 0:
            return f"BCE check: `{fn_name}` expected 0 fmx_idx_check, found {count}"
        range_count = body.count("fmx_slice_check_range") + body.count("_le_checked(")
        if range_count != 0:
            return f"BCE check: `{fn_name}` expected 0 fmx_slice_check_range/checked loads, found {range_count}"
    for fn_name in case.bce_nonzero_checks:
        body = extract_c_function_body(c_source, fn_name)
        if body is None:
            return f"BCE control: missing function `{fn_name}` in emitted C"
        count = body.count("fmx_idx_check") + body.count("fmx_slice_check_range") + body.count("_le_checked(")
        if count < 1:
            return f"BCE control: `{fn_name}` expected >= 1 runtime bounds check, found {count}"
    return None


def build_stage1_from_seed(cc: str, work: Path) -> Path:
    if not SEED_C.is_file():
        raise RuntimeError(f"Missing Stage-1 seed C source: {SEED_C}")
    exe = ".exe" if os.name == "nt" else ""
    stage1_bin = work / f"fermix1_stress{exe}"
    cmd = [
        cc,
        "-std=c23",
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        str(SEED_C),
        str(RUNTIME_C),
        f"-I{RUNTIME_DIR}",
        "-o",
        str(stage1_bin),
    ]
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)
    return stage1_bin


def strip_line_comments(source: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in source.splitlines())


def _run_freestanding_case(case: StressCase, src: Path, stage1: Path, cc: str, work: Path) -> CaseResult:
    fmx_code = strip_line_comments(src.read_text(encoding="utf-8"))
    if "raw(FFI)" in fmx_code:
        return CaseResult(case.name, case.file, case.category, case.mode, "FAIL", "Source must not contain raw(FFI)")

    standards: tuple[tuple[str, list[str]], ...] = (
        ("c23", ["-std=c23", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("c99", ["-std=c99", "-pedantic", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
    )
    for std_name, flags in standards:
        out_c = work / f"{case.name}_{std_name}.c"
        out_o = work / f"{case.name}_{std_name}.o"
        emit_proc = subprocess.run(
            [str(stage1), "emit", "--profile=freestanding", f"--c-std={std_name}", str(src), str(out_c)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if emit_proc.returncode != 0:
            return CaseResult(
                case.name,
                case.file,
                case.category,
                case.mode,
                "FAIL",
                f"emit ({std_name}) failed: {(emit_proc.stderr or emit_proc.stdout).strip()[:300]}",
            )
        c_text = out_c.read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_FREESTANDING_HEADERS:
            if forbidden in c_text:
                return CaseResult(
                    case.name,
                    case.file,
                    case.category,
                    case.mode,
                    "FAIL",
                    f"freestanding ({std_name}) leaked libc header {forbidden}",
                )
        cc_proc = subprocess.run(
            [cc, *flags, str(out_c), "-o", str(out_o)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if cc_proc.returncode != 0:
            return CaseResult(
                case.name,
                case.file,
                case.category,
                case.mode,
                "FAIL",
                f"gcc freestanding ({std_name}) failed: {(cc_proc.stderr or cc_proc.stdout).strip()[:300]}",
            )
    return CaseResult(case.name, case.file, case.category, case.mode, "PASS", "C23 + C99 freestanding -ffreestanding -fno-builtin clean")


def run_stress_case(
    case: StressCase,
    stage1: Path,
    cc: str,
    work: Path,
    stress_dir: Path = STRESS_DIR,
) -> CaseResult:
    src = stress_dir / case.file
    if case.mode == "freestanding":
        return _run_freestanding_case(case, src, stage1, cc, work)

    out_c = work / f"{case.name}.c"
    exe = ".exe" if os.name == "nt" else ""
    out_bin = work / f"{case.name}{exe}"

    emit_proc = subprocess.run(
        [str(stage1), "emit", str(src), str(out_c)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if emit_proc.returncode != 0:
        msg = (emit_proc.stderr or emit_proc.stdout).strip()[:300]
        if case.mode == "xfail" and case.xfail_stage == "emit":
            return CaseResult(case.name, case.file, case.category, case.mode, "XFAIL", f"{case.xfail_reason} (reproduced at emit)")
        return CaseResult(case.name, case.file, case.category, case.mode, "FAIL", f"emit failed: {msg}")

    c_text = out_c.read_text(encoding="utf-8")
    bce_err = verify_bce_counts(c_text, case)
    if bce_err is not None:
        return CaseResult(case.name, case.file, case.category, case.mode, "FAIL", bce_err)

    cc_cmd = [
        cc,
        "-std=c23",
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-Werror=implicit-fallthrough",
        "-Werror=int-conversion",
        "-fsanitize=address,undefined",
        str(out_c),
        str(RUNTIME_C),
        f"-I{RUNTIME_DIR}",
        "-o",
        str(out_bin),
    ]
    cc_proc = subprocess.run(cc_cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if cc_proc.returncode != 0:
        msg = (cc_proc.stderr or cc_proc.stdout).strip()[:300]
        if case.mode == "xfail" and case.xfail_stage == "gcc":
            return CaseResult(case.name, case.file, case.category, case.mode, "XFAIL", f"{case.xfail_reason} (reproduced at gcc)")
        return CaseResult(case.name, case.file, case.category, case.mode, "FAIL", f"gcc ASan+UBSan failed: {msg}")

    run_proc = subprocess.run([str(out_bin)], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if case.mode == "expect_trap":
        combined_err = (run_proc.stderr or "") + (run_proc.stdout or "")
        if run_proc.returncode == 0:
            return CaseResult(case.name, case.file, case.category, case.mode, "FAIL", "expected runtime trap, but binary exited 0")
        if case.expected_trap_stderr and case.expected_trap_stderr not in combined_err:
            return CaseResult(
                case.name,
                case.file,
                case.category,
                case.mode,
                "FAIL",
                f"trapped (rc={run_proc.returncode}) without expected message `{case.expected_trap_stderr}`",
            )
        return CaseResult(
            case.name,
            case.file,
            case.category,
            case.mode,
            "PASS",
            f"trapped as expected (rc={run_proc.returncode}, matched `{case.expected_trap_stderr}`)",
        )

    if case.mode == "xfail":
        if run_proc.returncode != 0 and case.xfail_stage == "run":
            return CaseResult(
                case.name,
                case.file,
                case.category,
                case.mode,
                "XFAIL",
                f"{case.xfail_reason} (reproduced at run, rc={run_proc.returncode})",
            )
        return CaseResult(
            case.name,
            case.file,
            case.category,
            case.mode,
            "XPASS",
            f"previously xfail bug now passes! ({case.xfail_reason})",
        )

    if run_proc.returncode != 0:
        msg = (run_proc.stderr or run_proc.stdout).strip()[:300]
        return CaseResult(
            case.name,
            case.file,
            case.category,
            case.mode,
            "FAIL",
            f"runtime failure (rc={run_proc.returncode}): {msg}",
        )
    return CaseResult(case.name, case.file, case.category, case.mode, "PASS", "ASan + UBSan clean")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the Fermix Stage-1 standalone adversarial stress testing suite (Issue #100)."
    )
    parser.add_argument("--stage1", type=Path, default=None, help="Path to prebuilt fermix1 compiler binary.")
    parser.add_argument("--cc", type=str, default=None, help="C23 compiler override (default: CC/gcc/clang).")
    parser.add_argument(
        "--category",
        choices=sorted(REQUIRED_CATEGORIES),
        default=None,
        help="Run only stress cases in the specified category.",
    )
    parser.add_argument(
        "--case",
        action="append",
        dest="cases",
        default=None,
        help="Run only the named stress case (repeatable).",
    )
    parser.add_argument("--list", action="store_true", help="List all registered stress cases and exit.")
    parser.add_argument("--skip-xfail", action="store_true", help="Skip known-bug xfail minimal repro cases.")
    parser.add_argument("--json", action="store_true", help="Print JSON summary report.")
    return parser


def select_cases(
    all_cases: tuple[StressCase, ...],
    category: str | None = None,
    names: list[str] | None = None,
    skip_xfail: bool = False,
) -> list[StressCase]:
    selected = list(all_cases)
    if category:
        selected = [c for c in selected if c.category == category]
    if names:
        wanted = set(names)
        selected = [c for c in selected if c.name in wanted]
    if skip_xfail:
        selected = [c for c in selected if c.mode != "xfail"]
    return selected


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    manifest_errors = validate_manifest(STRESS_CASES, STRESS_DIR)
    if manifest_errors:
        for err in manifest_errors:
            print(f"MANIFEST ERROR: {err}", file=sys.stderr)
        return 1

    selected = select_cases(
        STRESS_CASES,
        category=args.category,
        names=args.cases,
        skip_xfail=args.skip_xfail,
    )
    if not selected:
        print("No stress cases matched the requested filters.", file=sys.stderr)
        return 1

    if args.list:
        if args.json:
            print(json.dumps([asdict(c) for c in selected], indent=2))
        else:
            for c in selected:
                print(f"{c.name}\t{c.category}\t{c.mode}\t{c.file}")
        return 0

    cc = find_c_compiler(args.cc)
    with tempfile.TemporaryDirectory(prefix="fermix_stress_") as tmp:
        work = Path(tmp)
        stage1 = args.stage1.resolve() if args.stage1 is not None else build_stage1_from_seed(cc, work)
        if not stage1.is_file():
            print(f"ERROR: --stage1 binary not found: {stage1}", file=sys.stderr)
            return 1

        results: list[CaseResult] = []
        for case in selected:
            res = run_stress_case(case, stage1, cc, work, STRESS_DIR)
            results.append(res)
            if not args.json:
                print(f"[{res.status}] {res.name} ({res.category}, {res.mode}): {res.detail}")

    passed = sum(1 for r in results if r.status == "PASS")
    xfailed = sum(1 for r in results if r.status == "XFAIL")
    xpassed = sum(1 for r in results if r.status == "XPASS")
    failed = sum(1 for r in results if r.status == "FAIL")

    summary: dict[str, Any] = {
        "total": len(results),
        "passed": passed,
        "xfailed": xfailed,
        "xpassed": xpassed,
        "failed": failed,
        "results": [asdict(r) for r in results],
    }

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"Stage-1 Adversarial Stress Suite: {passed} passed, {xfailed} xfail, "
            f"{xpassed} xpass, {failed} failed (total {len(results)})."
        )

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
