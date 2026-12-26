"""Contract-scoped Stage-1 verification suite module."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from ._common import (
    C23_FLAGS,
    CLEAN_CHECK_FILES,
    EMIT_TARGETS,
    EXPECTED_DIAG_CODES,
    LIBRARY_EXAMPLE_REL,
    NEGATIVE_CHECKER_REL,
    NEGATIVE_SAFETY_REL,
    EmitTarget,
    _extract_c_fn_body,
    _find_lean_bin,
    _tv_collect_ops,
    resolve_c_compiler,
    run_cmd,
)

def verify_version(stage1: Path, root: Path, env: dict[str, str]) -> None:
    for flag in ("version", "--version", "-V"):
        proc = run_cmd([str(stage1), flag], cwd=root, env=env, expect_success=True)
        out = proc.stdout.strip()
        if "fermix 1.0.0-beta.2" not in out or "ABI 1.0.0-beta.2" not in out:
            raise RuntimeError(f"Unexpected output for `{flag}`: {out!r}")
    jproc = run_cmd([str(stage1), "version", "--format=json"], cwd=root, env=env, expect_success=True)
    jdata = json.loads(jproc.stdout)
    if (
        jdata.get("compiler") != "fermix"
        or jdata.get("version") != "1.0.0-beta.2"
        or jdata.get("abi") != "1.0.0-beta.2"
    ):
        raise RuntimeError(f"Unexpected JSON from `version --format=json`: {jdata!r}")
    print("[PASS] stage1 version / --version / -V / version --format=json")


def verify_clean_checks(stage1: Path, root: Path, env: dict[str, str]) -> None:
    for rel_path in CLEAN_CHECK_FILES:
        src = root / rel_path
        if not src.is_file():
            raise RuntimeError(f"Missing expected source file: {src}")
        run_cmd([str(stage1), "check", str(src)], cwd=root, env=env, expect_success=True)
        print(f"[PASS] stage1 check {rel_path}")


def verify_negative_checks(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    neg_fixture = root / NEGATIVE_CHECKER_REL
    if not neg_fixture.is_file():
        raise RuntimeError(f"Missing negative checker fixture: {neg_fixture}")
    diag_file = work / "test_checker_diag.txt"
    proc = run_cmd(
        [str(stage1), "check", str(neg_fixture), str(diag_file)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if proc.returncode == 0:
        raise RuntimeError(
            f"Stage-1 checker unexpectedly exited 0 on negative fixture {NEGATIVE_CHECKER_REL}"
        )
    if not diag_file.is_file():
        raise RuntimeError(f"Stage-1 checker did not create diagnostic file: {diag_file}")
    diag_text = diag_file.read_text(encoding="utf-8")
    missing = [code for code in EXPECTED_DIAG_CODES if code not in diag_text]
    if missing:
        raise RuntimeError(
            f"Stage-1 checker diagnostics missing codes {missing}.\nOutput:\n{diag_text}"
        )
    print(
        f"[PASS] stage1 check {NEGATIVE_CHECKER_REL} "
        f"(exit {proc.returncode}, all {len(EXPECTED_DIAG_CODES)} codes present)"
    )

    safety_src = root / NEGATIVE_SAFETY_REL
    if not safety_src.is_file():
        raise RuntimeError(f"Missing negative safety example: {safety_src}")
    s_proc = run_cmd(
        [str(stage1), "check", str(safety_src)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if s_proc.returncode == 0:
        raise RuntimeError(
            f"stage1 check unexpectedly exited 0 on negative safety fixture: {NEGATIVE_SAFETY_REL}"
        )
    print(f"[PASS] negative safety check (exit {s_proc.returncode}): {NEGATIVE_SAFETY_REL}")


def verify_emit_compile_run(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    std_dir = root / "runtime"
    std_c = std_dir / "fermix_std.c"
    if not std_c.is_file():
        raise RuntimeError(f"Missing Fermix runtime C source: {std_c}")

    for idx, spec in enumerate(EMIT_TARGETS):
        src = root / spec.rel_path
        if not src.is_file():
            raise RuntimeError(f"Missing emit target: {src}")
        stem = f"t{idx:02d}_{src.stem}"
        out_c = work / f"{stem}.c"
        out_bin = work / f"{stem}{exe_suffix}"

        run_cmd(
            [str(stage1), "emit", str(src), str(out_c)],
            cwd=root,
            env=env,
            expect_success=True,
        )
        if not out_c.is_file() or out_c.stat().st_size == 0:
            raise RuntimeError(f"stage1 emit did not produce non-empty C output: {out_c}")

        cc_cmd: list[str] = [cc, *C23_FLAGS, str(out_c)]
        if spec.link_std:
            cc_cmd.extend([str(std_c), f"-I{std_dir}"])
            if os.name != "nt":
                cc_cmd.append("-pthread")
        cc_cmd.extend(["-o", str(out_bin)])
        if spec.link_math:
            cc_cmd.append("-lm")

        run_cmd(cc_cmd, cwd=root, env=env, expect_success=True)
        run_cmd([str(out_bin)], cwd=root, env=env, expect_success=True)

        extras: list[str] = []
        if spec.link_std:
            extras.append("fermix_std.c")
        if spec.link_math:
            extras.append("-lm")
        tag = f" (+ {', '.join(extras)})" if extras else ""
        print(f"[PASS] stage1 emit + cc -std=c23{tag} + run: {spec.rel_path}")


def verify_library_export(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    src = root / LIBRARY_EXAMPLE_REL
    if not src.is_file():
        raise RuntimeError(f"Missing library export example: {src}")

    out_prefix = work / "resilient"
    out_h = work / "resilient.h"
    out_c = work / "resilient.c"
    out_obj = work / "resilient.o"

    run_cmd(
        [str(stage1), "emit", "--lib", str(src), str(out_prefix)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    if not out_h.is_file() or out_h.stat().st_size == 0:
        raise RuntimeError(f"stage1 emit --lib did not produce non-empty header: {out_h}")
    if not out_c.is_file() or out_c.stat().st_size == 0:
        raise RuntimeError(f"stage1 emit --lib did not produce non-empty C source: {out_c}")

    run_cmd(
        [cc, *C23_FLAGS, "-c", str(out_c), "-o", str(out_obj)],
        cwd=work,
        env=env,
        expect_success=True,
    )
    if not out_obj.is_file() or out_obj.stat().st_size == 0:
        raise RuntimeError(f"C compiler did not produce object file: {out_obj}")

    print(f"[PASS] library export (--lib + -c): {LIBRARY_EXAMPLE_REL}")


def verify_stage1_build(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    build_checks: tuple[tuple[str, str, tuple[str, ...]], ...] = (
        ("examples/scoped_unsafe.fmx", "scoped_unsafe_built", ()),
        (
            "bootstrap/stage1/tests/test_stack_array_struct.fmx",
            "test_stack_array_struct_built",
            (
                "stack_bst_count = 9",
                "stack_bst_min = 20",
                "stack_bst_max = 80",
                "stack_bst_sum = 450",
            ),
        ),
        (
            "bootstrap/stage1/tests/test_stdlib_core.fmx",
            "test_stdlib_core_built",
            (
                "strview_hash = 3214735720",
                "ringbuf_wrap_mut = 7777",
                "intvec_sum = 140",
                "intmap_probe_val = 4444",
            ),
        ),
    )

    for rel_path, bin_stem, expected_lines in build_checks:
        src = root / rel_path
        if not src.is_file():
            raise RuntimeError(f"Missing build target: {src}")
        out_bin = work / f"{bin_stem}{exe_suffix}"
        run_cmd(
            [str(stage1), "build", str(src), "-o", str(out_bin)],
            cwd=root,
            env=env,
            expect_success=True,
        )
        if not out_bin.is_file():
            raise RuntimeError(f"stage1 build did not produce binary: {out_bin}")
        proc = run_cmd([str(out_bin)], cwd=root, env=env, expect_success=True)
        for expected_line in expected_lines:
            if expected_line not in proc.stdout:
                raise RuntimeError(
                    f"Unexpected output from {rel_path}: {proc.stdout!r} "
                    f"(missing {expected_line!r})"
                )
        label = "build + run + output" if expected_lines else "build + run"
        print(f"[PASS] stage1 {label}: {rel_path}")

