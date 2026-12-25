#!/usr/bin/env python3
"""Regression tests for fermix#584: chained else-if lowering in emit-fcore-v2."""

from __future__ import annotations

import os
import re
import unittest
import uuid
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )

FIXTURE_OPT_BITWISE_ALG = REPO_ROOT / "backends" / "native" / "tests" / "fixtures" / "test_opt_bitwise_alg.fmx"
STAGE1_ENTRY = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"


def _win_clang_flags(cc: str) -> tuple[list[str], list[str]]:
    if os.name != "nt":
        return [], []
    stem = Path(cc).stem.lower()
    if "clang" not in stem or stem == "clang-cl":
        return [], []
    return (
        ["-DFMX_SINGLE_THREADED", "-D_CRT_SECURE_NO_WARNINGS", "-Wl,/stack:16777216"],
        ["-Wno-parentheses-equality"],
    )


def _extract_fn_body(fc2_text: str, fn_name: str) -> str:
    m = re.search(rf"^fn {re.escape(fn_name)}\b.*?\n\}}", fc2_text, re.DOTALL | re.MULTILINE)
    if m is None:
        raise AssertionError(f"Function {fn_name!r} not found in fcore-v2 output:\n{fc2_text}")
    return m.group(0)


class FcoreV2ChainedElseIfTests(Stage1TestCase):
    """Builds Stage-2 from the current branch so tests validate unseeded fcore_v2.fmx edits."""

    work_prefix = "fermix_fcore_v2_elseif_"
    stage2: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        override = os.environ.get("FERMIX_STAGE2_BIN")
        if override:
            p = Path(override)
            if not p.is_file():
                raise RuntimeError(f"FERMIX_STAGE2_BIN does not exist: {p}")
            cls.stage2 = p
            return

        win_pre, win_suf = _win_clang_flags(cls.cc)
        s2_c = cls.work / "stage2.c"
        s2_bin = cls.work / f"stage2{EXE_SUFFIX}"
        rel_c = REPO_ROOT / f"_tmp_s2_584_{os.getpid()}_{uuid.uuid4().hex[:8]}.c"
        try:
            src_arg = STAGE1_ENTRY.relative_to(REPO_ROOT).as_posix() if os.name == "nt" else str(STAGE1_ENTRY)
            dst_arg = rel_c.name if os.name == "nt" else str(s2_c)
            em = run_cmd([str(cls.stage1), "emit", src_arg, dst_arg], cwd=REPO_ROOT)
            if em.returncode != 0:
                raise RuntimeError(f"stage1 emit stage2.c failed:\n{em.stdout}\n{em.stderr}")
            if os.name == "nt":
                s2_c.write_bytes(rel_c.read_bytes())
        finally:
            if rel_c.exists():
                rel_c.unlink()

        cc_cmd = [
            cls.cc,
            "-std=c23",
            "-O2",
            *win_pre,
            "-Wall",
            "-Wextra",
            "-Werror",
            str(s2_c),
            str(RUNTIME_C),
            f"-I{RUNTIME_DIR}",
            "-o",
            str(s2_bin),
            *win_suf,
        ]
        if os.name != "nt":
            cc_cmd.append("-pthread")
        cp = run_cmd(cc_cmd, cwd=REPO_ROOT)
        if cp.returncode != 0:
            raise RuntimeError(f"stage2 compile failed:\n{cp.stdout}\n{cp.stderr}")
        cls.stage2 = s2_bin

    def _emit_fcore_v2(self, name: str, *, fmx_path: Path | None = None, fmx_text: str | None = None) -> str:
        tag = f"_tmp_fc2_{os.getpid()}_{uuid.uuid4().hex[:8]}_{name}"
        rel_fmx = REPO_ROOT / f"{tag}.fmx"
        rel_fc2 = REPO_ROOT / f"{tag}.fcore2"
        try:
            if fmx_path is not None:
                src_arg = fmx_path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
            else:
                assert fmx_text is not None
                rel_fmx.write_text(fmx_text, encoding="utf-8", newline="\n")
                src_arg = rel_fmx.name
            proc = run_cmd([str(self.stage2), "emit-fcore-v2", src_arg, rel_fc2.name], cwd=REPO_ROOT)
            self.assertEqual(proc.returncode, 0, f"{name}: emit-fcore-v2 failed:\n{proc.stdout}\n{proc.stderr}")
            return rel_fc2.read_text(encoding="utf-8").replace("\r\n", "\n")
        finally:
            for p in (rel_fmx, rel_fc2):
                if p.exists():
                    p.unlink()

    def test_opt_bitwise_alg_classify_nested_core_branch(self) -> None:
        fc2 = self._emit_fcore_v2("opt_bitwise", fmx_path=FIXTURE_OPT_BITWISE_ALG)
        self.assertIn("; verifier: ok", fc2)
        classify_ir = _extract_fn_body(fc2, "classify")
        self.assertNotIn("CORE_VALUE expr(else if", classify_ir)
        self.assertNotIn("expr(else", classify_ir)
        self.assertEqual(classify_ir.count("CORE_BRANCH "), 5)
        for cond in (
            "CORE_BRANCH expr(v < 0)",
            "CORE_BRANCH expr(v == 0)",
            "CORE_BRANCH expr(v <= 10)",
            "CORE_BRANCH expr(v < 100)",
            "CORE_BRANCH expr(v >= 100 && v != 256)",
        ):
            self.assertIn(cond, classify_ir)
        for ret_val in ("-1", "0", "1", "2", "3", "4"):
            self.assertIn(f"CORE_TAGGED_RET[plain] const_i64({ret_val})", classify_ir)

    def test_long_chain_without_else_and_nested_chains(self) -> None:
        fmx = """module elseif_edges;

fn no_else_6(x: i64) -> i64 {
    if x == 1 {
        return 10;
    } else if x == 2 {
        return 20;
    } else if x == 3 {
        return 30;
    } else if x == 4 {
        return 40;
    } else if x == 5 {
        return 50;
    } else if x == 6 {
        return 60;
    }
    return 99;
}

fn two_arm(x: i64) -> i64 {
    if x < 0 {
        return -1;
    } else if x > 0 {
        return 1;
    }
    return 0;
}

fn nested(x: i64, y: i64) -> i64 {
    if x == 0 {
        return 0;
    } else if x == 1 {
        if y == 0 {
            return 10;
        } else if y == 1 {
            return 11;
        } else if y == 2 {
            return 12;
        } else {
            return 19;
        }
    } else if x == 2 {
        return 20;
    } else {
        return 30;
    }
}

fn plain_if_else(x: i64) -> i64 {
    if x > 0 {
        return 1;
    } else {
        return 0;
    }
}
"""
        fc2 = self._emit_fcore_v2("edges", fmx_text=fmx)
        self.assertIn("; verifier: ok", fc2)
        self.assertNotIn("CORE_VALUE expr(else if", fc2)
        self.assertEqual(_extract_fn_body(fc2, "no_else_6").count("CORE_BRANCH "), 6)
        self.assertEqual(_extract_fn_body(fc2, "two_arm").count("CORE_BRANCH "), 2)
        self.assertEqual(_extract_fn_body(fc2, "nested").count("CORE_BRANCH "), 6)
        self.assertEqual(_extract_fn_body(fc2, "plain_if_else").count("CORE_BRANCH "), 1)


if __name__ == "__main__":
    unittest.main()
