"""Shared constants and subprocess helpers for Stage-1 verification suites."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class EmitTarget:
    rel_path: str
    link_std: bool = False
    link_math: bool = False


CLEAN_CHECK_FILES: tuple[str, ...] = (
    "bootstrap/stage1/fermix1.fmx",
    "bootstrap/stage1/stdlib_core.fmx",
    "bootstrap/stage1/stdlib_generic.fmx",
    "bootstrap/stage1/tests/stage1_e2e_suite.fmx",
    "bootstrap/stage1/tests/test_stack_array_struct.fmx",
    "bootstrap/stage1/tests/test_stdlib_core.fmx",
    "bootstrap/stage1/tests/test_generic_containers.fmx",
    "bootstrap/stage1/tests/test_generic_containers_tsan.fmx",
    "bootstrap/stage1/tests/test_bitwise_pack_and_result.fmx",
    "bootstrap/stage1/tests/test_exhaustive_match_and_catch.fmx",
    "bootstrap/stage1/tests/test_inout_inplace_and_e1008.fmx",
    "bootstrap/stage1/tests/test_safety_p0_g1_g2_g4.fmx",
    "bootstrap/stage1/tests/test_narrow_int_layout.fmx",
    "bootstrap/stage1/tests/test_unit_enum_match.fmx",
    "bootstrap/stage1/tests/test_slice_views.fmx",
    "bootstrap/stage1/tests/test_impl_result_typedef.fmx",
    "bootstrap/stage1/tests/test_slice_array_literal.fmx",
    "bootstrap/stage1/tests/test_verify_triple_check.fmx",
    "bootstrap/stage1/tests/test_lean_code_extraction.fmx",
    "bootstrap/stage1/tests/test_native_asm_and_bare_metal.fmx",
    "bootstrap/stage1/tests/test_os_primitives_p1.fmx",
    "bootstrap/stage1/tests/test_os_primitives_p1_lib.fmx",
    "bootstrap/stage1/tests/test_syntax_expressiveness_e2_e4.fmx",
    "bootstrap/stage1/tests/test_core_ir_lowering.fmx",
    "bootstrap/stage1/tests/test_fcore_p2_p3_unified.fmx",
    "bootstrap/stage1/tests/test_resilient_module_abi.fmx",
    "bootstrap/stage1/tests/test_ghost_observe_contracts.fmx",
    "examples/hello.fmx",
    "examples/scoped_unsafe.fmx",
    "examples/self_host_primitives.fmx",
    "examples/fpga_dsp_axis.fmx",
)

EXPECTED_DIAG_CODES: tuple[str, ...] = (
    "E1010",
    "E2006",
    "E2007",
    "E2004",
    "E1008",
    "E1003",
)

EMIT_TARGETS: tuple[EmitTarget, ...] = (
    # Official runnable examples
    EmitTarget("examples/hello.fmx"),
    EmitTarget("examples/scoped_unsafe.fmx"),
    EmitTarget("examples/self_host_primitives.fmx", link_std=True),
    EmitTarget("examples/restrict_loop.fmx"),
    EmitTarget("examples/static_contracts.fmx"),
    EmitTarget("examples/c_ffi_math.fmx", link_math=True),
    EmitTarget("examples/subscript_yield.fmx"),
    EmitTarget("examples/enum_match.fmx"),
    EmitTarget("examples/error_handling.fmx"),
    EmitTarget("examples/drop_raii.fmx"),
    EmitTarget("examples/generic_bounds.fmx"),
    EmitTarget("examples/interface_dispatch.fmx"),
    EmitTarget("examples/fpga_dsp_axis.fmx"),
    # Stage-1 contract tests & multi-file import
    EmitTarget("bootstrap/stage1/stdlib_core.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_stdlib_core.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_generic_containers.fmx"),
    EmitTarget("bootstrap/stage1/tests/stage1_e2e_suite.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_bitwise_pack_and_result.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_exhaustive_match_and_catch.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_inout_inplace_and_e1008.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_safety_p0_g1_g2_g4.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_narrow_int_layout.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_unit_enum_match.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_slice_views.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_impl_result_typedef.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_slice_array_literal.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_verify_triple_check.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_lean_code_extraction.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_core_ir_lowering.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_fcore_p2_p3_unified.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_ghost_observe_contracts.fmx"),
    EmitTarget("bootstrap/stage1/tests/multi_file/main_app.fmx"),
)

LIBRARY_EXAMPLE_REL: str = "examples/resilient_export.fmx"
NEGATIVE_CHECKER_REL: str = "bootstrap/stage1/tests/test_checker.fmx"
NEGATIVE_SAFETY_REL: str = "examples/safety_fail.fmx"

C23_FLAGS: tuple[str, ...] = (
    "-std=c23",
    "-O2",
    "-Wall",
    "-Wextra",
    "-Werror",
)


def resolve_c_compiler(requested_cc: str | None) -> str:
    if requested_cc:
        if Path(requested_cc).is_file():
            return str(Path(requested_cc).resolve())
        resolved = shutil.which(requested_cc)
        if resolved:
            return resolved
        raise RuntimeError(f"Requested C compiler not found: {requested_cc}")

    for candidate in (os.environ.get("CC"), "gcc", "clang"):
        if not candidate:
            continue
        if Path(candidate).is_file():
            return str(Path(candidate).resolve())
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    raise RuntimeError("No C23 compiler (CC/gcc/clang) found on PATH")


def run_cmd(
    cmd: Sequence[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    expect_success: bool = True,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        list(cmd),
        check=False,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if expect_success and proc.returncode != 0:
        details = [f"Command failed with exit code {proc.returncode}: {' '.join(cmd)}"]
        if proc.stdout.strip():
            details.append(f"stdout:\n{proc.stdout.strip()}")
        if proc.stderr.strip():
            details.append(f"stderr:\n{proc.stderr.strip()}")
        raise RuntimeError("\n".join(details))
    return proc


def _extract_c_fn_body(c_text: str, fn_name: str) -> str:
    marker = f" {fn_name}("
    pos = 0
    while True:
        start = c_text.find(marker, pos)
        if start < 0:
            raise RuntimeError(f"Could not find function definition `{fn_name}` in emitted C")
        close_paren = c_text.find(")", start)
        if close_paren < 0:
            raise RuntimeError(f"Could not find closing paren for `{fn_name}` in emitted C")
        after = close_paren + 1
        while after < len(c_text) and c_text[after] in " \t\r\n":
            after += 1
        if after < len(c_text) and c_text[after] == "{":
            depth = 0
            for idx in range(after, len(c_text)):
                ch = c_text[idx]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return c_text[start : idx + 1]
            raise RuntimeError(f"Unterminated function body for `{fn_name}` in emitted C")
        pos = close_paren + 1


def _find_lean_bin() -> str | None:
    lean_bin = shutil.which("lean")
    if lean_bin:
        return lean_bin
    elan_lean = Path.home() / ".elan" / "bin" / ("lean.exe" if os.name == "nt" else "lean")
    if elan_lean.is_file():
        return str(elan_lean)
    return None


def _tv_collect_ops(node: dict) -> set[str]:
    ops: set[str] = set()
    op = node.get("op")
    if isinstance(op, str):
        ops.add(op)
    for key in ("s1", "s2", "body", "tBranch", "fBranch", "t", "e"):
        child = node.get(key)
        if isinstance(child, dict):
            ops.update(_tv_collect_ops(child))
    return ops

