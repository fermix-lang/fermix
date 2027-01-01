#!/usr/bin/env python3
"""Contract-scoped regression test for HIR CFG move-analysis fail-closed limits."""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path


def _run_check(stage1: Path, src_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(stage1), "check", str(src_path)],
        capture_output=True,
        text=True,
        check=False,
    )


def _gen_bindings_program(n_bindings: int) -> str:
    lines = ["fn main() -> i64 {"]
    for i in range(n_bindings):
        lines.append(f"    let v{i}: i64 = {i};")
    lines.append(f"    return v0 + v{n_bindings - 1};")
    lines.append("}")
    return "\n".join(lines) + "\n"


def run_tests(stage1: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="hir_cfg_fc_") as tmp:
        work = Path(tmp)

        # 1. Normal move analysis (small valid program) passes with exit 0.
        normal_fmx = work / "normal_move.fmx"
        normal_fmx.write_text(
            "fn main() -> i64 {\n"
            "    let a: i64 = 10;\n"
            "    let b: i64 = 32;\n"
            "    return a + b;\n"
            "}\n",
            encoding="utf-8",
        )
        p_norm = _run_check(stage1, normal_fmx)
        if p_norm.returncode != 0:
            raise AssertionError(
                f"Expected exit 0 for normal program, got {p_norm.returncode}\n"
                f"stdout:\n{p_norm.stdout}\nstderr:\n{p_norm.stderr}"
            )
        print("[PASS] normal move analysis exits 0")

        # 2. Boundary: 960 bindings fits within HIR_MAX_MOVE_SYMS (960) and exits 0.
        boundary_fmx = work / "boundary_960.fmx"
        boundary_fmx.write_text(_gen_bindings_program(960), encoding="utf-8")
        p_bnd = _run_check(stage1, boundary_fmx)
        if p_bnd.returncode != 0:
            raise AssertionError(
                f"Expected exit 0 for 960-binding boundary program, got {p_bnd.returncode}\n"
                f"stdout:\n{p_bnd.stdout}\nstderr:\n{p_bnd.stderr}"
            )
        print("[PASS] 960-binding boundary exits 0")

        # 3. Overflow: 961 bindings exceeds HIR_MAX_MOVE_SYMS and must fail closed with E3003.
        overflow_fmx = work / "overflow_961.fmx"
        overflow_fmx.write_text(_gen_bindings_program(961), encoding="utf-8")
        p_ov = _run_check(stage1, overflow_fmx)
        combined = p_ov.stdout + "\n" + p_ov.stderr
        if p_ov.returncode == 0 or "E3003" not in combined:
            raise AssertionError(
                f"Expected non-zero exit with E3003 for 961-binding program, got {p_ov.returncode}\n"
                f"stdout:\n{p_ov.stdout}\nstderr:\n{p_ov.stderr}"
            )
        print("[PASS] 961-binding overflow fails closed with E3003")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage1", type=Path, required=True, help="Path to fermix1 binary")
    args = parser.parse_args()
    run_tests(args.stage1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
