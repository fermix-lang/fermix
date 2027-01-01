#!/usr/bin/env python3
"""Unified zero-Rust Stage-1 self-hosted verification harness (parallel contract orchestrator).

Usage:
    python3 bootstrap/stage1/tests/verify_examples.py --stage1 <path_to_fermix1_bin> [--cc gcc|clang] [--jobs N]

Dispatches contract-scoped verification suites under `bootstrap/stage1/tests/suites/`:
  - `core_examples`: version, clean/negative checks, 13 runnable examples, --lib, stage1 build
  - `safety_and_types`: inout/E1008, P0 G1/G2/G4 drop-flags, narrow-int/E1006, unit-enum/E3005,
    generic containers, safety diagnostics, HIR/CFG G6, defer/errdefer, strict LL(2)
  - `bce_and_flatten`: slice views & BCE, bitmask BCE & comptime-fuel, bulk slice BCE,
    @flatten blocker/cursor/subslice audits, F-Core bounds-assert elimination
  - `abi_and_baremetal`: C/Rust ABI parity, freestanding C89/C99/C23, three-state arithmetic,
    bitfield/MMIO/bounded loops, ABI v1 RC contracts, native @asm & OS primitives,
    bindgen-rust/export-h interop, C ABI stress contracts
  - `formal_and_syntax`: verify/audit profiles, Lean 4 triple-check & code extraction,
    flagship demos, F-Core IR lowering, emit-tv witnesses, ghost/observe, syntax & JSON diagnostics
"""

from __future__ import annotations

import argparse
import concurrent.futures
import io
import os
import sys
import tempfile
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path

# Ensure `suites` package is importable when invoked as a script.
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from suites import (  # noqa: E402
    abi_and_baremetal,
    abi_bindgen_interop,
    bce_and_flatten,
    c_abi_contracts,
    core_examples,
    fcore_bce_contracts,
    formal_and_syntax,
    negative_soundness,
    safety_and_types,
)
from suites._common import resolve_c_compiler  # noqa: E402


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run unified zero-Rust Stage-1 self-hosted verification suites in parallel."
    )
    parser.add_argument(
        "--stage1",
        type=Path,
        required=True,
        help="Path to the compiled Stage-1 fermix binary.",
    )
    parser.add_argument(
        "--cc",
        default=None,
        help="C23 compiler to use (defaults to CC env var, then gcc, then clang).",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=min(8, os.cpu_count() or 4),
        help="Number of concurrent verification workers (default: min(8, cpu_count)).",
    )
    return parser.parse_args(argv)


def _run_unittest_module(module: object, label: str) -> None:
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    buf = io.StringIO()
    runner = unittest.TextTestRunner(stream=buf, verbosity=1)
    result = runner.run(suite)
    if not result.wasSuccessful():
        raise RuntimeError(f"{label} failed:\n{buf.getvalue().strip()}")
    print(f"[PASS] {label} ({result.testsRun} tests)")


def _build_tasks(
    stage1: Path,
    cc: str,
    root: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> list[tuple[str, Callable[[Path], None]]]:
    return [
        # core_examples
        ("clean_checks", lambda _w: core_examples.verify_clean_checks(stage1, root, env)),
        ("negative_checks", lambda w: core_examples.verify_negative_checks(stage1, root, w, env)),
        ("emit_compile_run", lambda w: core_examples.verify_emit_compile_run(stage1, cc, root, w, env, exe_suffix)),
        ("library_export", lambda w: core_examples.verify_library_export(stage1, cc, root, w, env)),
        ("stage1_build", lambda w: core_examples.verify_stage1_build(stage1, root, w, env, exe_suffix)),
        # safety_and_types
        ("inout_inplace_e1008", lambda w: safety_and_types.verify_inout_inplace_and_e1008(stage1, cc, root, w, env, exe_suffix)),
        ("safety_p0_g1_g2_g4", lambda w: safety_and_types.verify_safety_p0_g1_g2_g4(stage1, cc, root, w, env, exe_suffix)),
        ("narrow_int_e1006", lambda w: safety_and_types.verify_narrow_int_layout_and_e1006(stage1, cc, root, w, env, exe_suffix)),
        ("unit_enum_e3005", lambda w: safety_and_types.verify_unit_enum_and_e3005(stage1, cc, root, w, env, exe_suffix)),
        ("generic_containers", lambda w: safety_and_types.verify_generic_containers(stage1, cc, root, w, env, exe_suffix)),
        ("stage1_safety_diags", lambda w: safety_and_types.verify_stage1_safety_diagnostics(stage1, root, w, env)),
        ("hir_cfg_g6", lambda w: safety_and_types.verify_hir_cfg_g6(stage1, root, w, env)),
        ("defer_stmt_builtins", lambda w: safety_and_types.verify_defer_stmt_builtins(stage1, cc, root, w, env, exe_suffix)),
        ("strict_ll2_ffi_main", lambda w: safety_and_types.verify_strict_ll2_and_ffi_main_guard(stage1, root, w, env)),
        ("unit_fallible_loop_move", lambda w: safety_and_types.verify_unit_fallible_underflow_loop_move(stage1, cc, root, w, env, exe_suffix)),
        ("closure_dyn_capability_contracts", lambda w: safety_and_types.verify_closure_and_dyn_capability_contracts(stage1, cc, root, w, env, exe_suffix)),
        # bce_and_flatten
        ("slice_views_bce", lambda w: bce_and_flatten.verify_slice_views_and_bounds_elim(stage1, cc, root, w, env, exe_suffix)),
        ("cli_bitmask_bce_fuel", lambda w: bce_and_flatten.verify_cli_ux_bitmask_bce_and_comptime_fuel(stage1, cc, root, w, env, exe_suffix)),
        ("slice_bulk_dominated_bce", lambda w: bce_and_flatten.verify_slice_bulk_dominated_bce(stage1, cc, root, w, env, exe_suffix)),
        ("flatten_blocker_audit", lambda w: bce_and_flatten.verify_flatten_blocker_audit(stage1, root, w, env)),
        ("in_readonly_borrow_flatten", lambda w: bce_and_flatten.verify_in_readonly_borrow_and_flatten(stage1, cc, root, w, env, exe_suffix)),
        ("slice_views_flat_branch", lambda w: bce_and_flatten.verify_slice_views_and_flat_branch(stage1, cc, root, w, env, exe_suffix)),
        ("cursor_flatten_if_match", lambda w: bce_and_flatten.verify_cursor_flatten_sync_and_expr_if_match(stage1, cc, root, w, env, exe_suffix)),
        ("dynamic_subslice_flatten", lambda w: bce_and_flatten.verify_dynamic_subslice_flatten_audit(stage1, cc, root, w, env, exe_suffix)),
        ("early_exit_fcore_funnel", lambda w: bce_and_flatten.verify_early_exit_const_idx_and_fcore_funnel(stage1, cc, root, w, env, exe_suffix)),
        ("fcore_bce_contracts", lambda _w: _run_unittest_module(fcore_bce_contracts, "F-Core CORE_ASSERT[bounds] elimination contracts")),
        # abi_and_baremetal
        ("abi_ssot_rust_parity", lambda w: abi_and_baremetal.verify_abi_ssot_rust_parity(stage1, cc, root, w, env, exe_suffix)),
        ("freestanding_c_std", lambda w: abi_and_baremetal.verify_freestanding_and_c_std(stage1, cc, root, w, env, exe_suffix)),
        ("three_state_arith", lambda w: abi_and_baremetal.verify_three_state_arith(stage1, cc, root, w, env, exe_suffix)),
        ("bitfield_mmio_loops", lambda w: abi_and_baremetal.verify_bitfield_mmio_and_bounded_loops(stage1, cc, root, w, env, exe_suffix)),
        ("abi_v1_rc_contracts", lambda w: abi_and_baremetal.verify_abi_v1_rc_contracts(stage1, cc, root, w, env, exe_suffix)),
        ("native_asm_baremetal", lambda w: abi_and_baremetal.verify_native_asm_and_bare_metal(stage1, cc, root, w, env, exe_suffix)),
        ("os_primitives_p1", lambda w: abi_and_baremetal.verify_os_primitives_p1_and_lib_headers(stage1, cc, root, w, env, exe_suffix)),
        ("naked_global_asm", lambda w: abi_and_baremetal.verify_naked_global_asm_and_imm(stage1, cc, root, w, env, exe_suffix)),
        ("bare_metal_errdefer_abi", lambda w: abi_and_baremetal.verify_bare_metal_errdefer_abi(stage1, cc, root, w, env, exe_suffix)),
        ("import_h_safety_contracts", lambda w: abi_and_baremetal.verify_import_h_safety_contracts(stage1, cc, root, w, env, exe_suffix)),
        ("abi_gbuf_packed_atomic_guards", lambda w: abi_and_baremetal.verify_abi_gbuf_packed_atomic_guards(stage1, cc, root, w, env, exe_suffix)),
        ("abi_bindgen_interop", lambda _w: _run_unittest_module(abi_bindgen_interop, "ABI bindgen-rust & export-h interop contracts")),
        ("c_abi_contracts", lambda _w: _run_unittest_module(c_abi_contracts, "C ABI void/opaque/E4001/trap/BCE contracts")),
        # formal_and_syntax
        ("verify_audit_profiles", lambda w: formal_and_syntax.verify_verify_and_audit_profiles(stage1, cc, root, w, env, exe_suffix)),
        ("lean_triple_check", lambda w: formal_and_syntax.verify_triple_check(stage1, cc, root, w, env, exe_suffix)),
        ("lean_code_extraction", lambda w: formal_and_syntax.verify_lean_code_extraction(stage1, cc, root, w, env, exe_suffix)),
        ("flagship_demos_triple_check", lambda _w: formal_and_syntax.verify_flagship_demos_triple_check(stage1, root, env)),
        ("core_ir_lowering", lambda w: formal_and_syntax.verify_core_ir_lowering(stage1, root, w, env)),
        ("emit_tv_witness", lambda w: formal_and_syntax.verify_emit_tv_witness(stage1, root, w, env)),
        ("fcore_resilient_ghost", lambda w: formal_and_syntax.verify_fcore_resilient_ghost_contracts(stage1, cc, root, w, env, exe_suffix)),
        ("syntax_expressiveness_e2_e4", lambda w: formal_and_syntax.verify_syntax_expressiveness_e2_e4(stage1, cc, root, w, env, exe_suffix)),
        ("syntax_ergonomics_e1_e2", lambda w: formal_and_syntax.verify_syntax_ergonomics_e1_e2(stage1, cc, root, w, env, exe_suffix)),
        ("json_diagnostics_hints", lambda w: formal_and_syntax.verify_json_diagnostics_and_hints(stage1, root, w, env)),
        ("unused_capability_policy", lambda w: formal_and_syntax.verify_unused_capability_strict_policy(stage1, root, w, env)),
        ("unused_binding_resilient", lambda w: formal_and_syntax.verify_unused_binding_resilient_guard(stage1, cc, root, w, env, exe_suffix)),
        ("match_tuples_for_bce", lambda w: formal_and_syntax.verify_match_tuples_for_bce(stage1, cc, root, w, env, exe_suffix)),
        ("const_bce_if_expr_diag", lambda w: formal_and_syntax.verify_const_bce_if_expr_diag(stage1, cc, root, w, env, exe_suffix)),
        ("where_requires_and_angle_generics_diag", lambda w: formal_and_syntax.verify_where_requires_and_angle_generics_diag(stage1, root, w, env)),
        ("negative_soundness_suite", lambda w: negative_soundness.verify_negative_soundness_suite(stage1, root, w, env, cc, exe_suffix)),
    ]


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(__file__).resolve().parents[3]
    stage1 = args.stage1.resolve()
    if not stage1.is_file():
        print(f"error: Stage-1 binary not found: {stage1}", file=sys.stderr)
        return 1

    try:
        cc = resolve_c_compiler(args.cc)
        env = os.environ.copy()
        env["CC"] = cc
        env["FERMIX_STAGE1_BIN"] = str(stage1)
        os.environ["FERMIX_STAGE1_BIN"] = str(stage1)
        os.environ["CC"] = cc
        exe_suffix = ".exe" if os.name == "nt" else ""

        with tempfile.TemporaryDirectory(prefix="fermix_stage1_verify_") as tmp:
            work_root = Path(tmp)
            core_examples.verify_version(stage1, root, env)

            tasks = _build_tasks(stage1, cc, root, env, exe_suffix)
            jobs = max(1, args.jobs)

            if jobs == 1:
                for name, fn in tasks:
                    sub = work_root / name
                    sub.mkdir(parents=True, exist_ok=True)
                    fn(sub)
            else:
                failures: list[str] = []

                def _run_one(name: str, fn: Callable[[Path], None]) -> tuple[str, str | None]:
                    sub = work_root / name
                    sub.mkdir(parents=True, exist_ok=True)
                    try:
                        fn(sub)
                        return name, None
                    except Exception as exc:  # noqa: BLE001
                        return name, str(exc)

                with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
                    futures = [pool.submit(_run_one, name, fn) for name, fn in tasks]
                    for fut in concurrent.futures.as_completed(futures):
                        name, err = fut.result()
                        if err is not None:
                            failures.append(f"[{name}] {err}")

                if failures:
                    raise RuntimeError("\n".join(failures))

        print(f"UNIFIED STAGE-1 SELF-HOSTED VERIFICATION SUITE PASSED ({len(tasks) + 1} contract checks)")
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
