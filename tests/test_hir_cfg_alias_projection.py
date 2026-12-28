"""Tests for structured FcoreV2Module -> HirCfg alias & projection safety (Issue #393 Item 1)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests._stage1_harness import REPO_ROOT, Stage1TestCase

CHECKER_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "checker.fmx"
CHECKER_V2_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "checker_v2.fmx"
STAGE1_ENTRY = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
STD_C = REPO_ROOT / "runtime" / "fermix_std.c"


class HirCfgAliasProjectionTests(Stage1TestCase):
    work_prefix = "fmx_hir_cfg_alias_proj_"
    need_stage1 = True
    detect_c_std = False

    _rebuilt_dir: tempfile.TemporaryDirectory[str] | None = None
    _stage2_bin: Path | None = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        override = os.environ.get("FERMIX_STAGE2_BIN")
        if override:
            p = Path(override)
            if not p.is_file():
                raise RuntimeError(f"FERMIX_STAGE2_BIN does not exist: {p}")
            cls._stage2_bin = p
            return
        # Build stage2 from the current bootstrap/stage1/fermix1.fmx source so
        # tests exercise the updated checker_v2.fmx pass even when seed is frozen.
        cls._rebuilt_dir = tempfile.TemporaryDirectory(prefix="fmx_stage2_393_")
        tmp = Path(cls._rebuilt_dir.name)
        stage2_c = tmp / "stage2.c"
        stage2_bin = tmp / "fermix1_stage2"
        emit = subprocess.run(
            [str(cls.fermix1), "emit", str(STAGE1_ENTRY), str(stage2_c)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if emit.returncode != 0:
            raise RuntimeError(f"Failed to emit stage2.c:\n{emit.stdout}\n{emit.stderr}")
        cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("clang") or "cc"
        comp = subprocess.run(
            [
                cc,
                "-std=c23",
                "-O1",
                str(stage2_c),
                str(STD_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(stage2_bin),
                "-lm",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if comp.returncode != 0:
            raise RuntimeError(f"Failed to compile stage2:\n{comp.stdout}\n{comp.stderr}")
        cls._stage2_bin = stage2_bin

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._rebuilt_dir is not None:
            cls._rebuilt_dir.cleanup()
            cls._rebuilt_dir = None
        cls._stage2_bin = None
        super().tearDownClass()

    def run_check(self, filename: str, source: str) -> subprocess.CompletedProcess[str]:
        assert self._stage2_bin is not None
        path = self.write_file(filename, source)
        return subprocess.run(
            [str(self._stage2_bin), "check", str(path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_checker_delegates_to_checker_v2_structured_pass(self) -> None:
        chk = CHECKER_FMX.read_text(encoding="utf-8")
        v2 = CHECKER_V2_FMX.read_text(encoding="utf-8")
        self.assertIn("check_v2_inout_and_projection_safety(v2, toks, src, ctx, diag_out);", chk)
        self.assertNotIn("fn check_inout_and_projection_safety(", chk)
        self.assertNotIn("fn rhs_calls_mut_subscript(", chk)
        self.assertIn("fn check_v2_inout_and_projection_safety(", v2)
        self.assertIn("fn check_v2_hir_cfg_inout_sink_escape(", v2)
        self.assertIn("hir_cfg_lower_fn_from_fcore_v2(", v2)
        self.assertIn("FC2_DECL_FN", v2)
        self.assertIn("FC2_DFLAG_SUBSCRIPT", v2)

    def test_e1002_use_after_sink_and_e1003_inout_aliasing(self) -> None:
        sink_res = self.run_check(
            "e1002_sink.fmx",
            """module e1002_sink;

struct Res {
    fd: i64,
}

impl Drop for Res {
    fn drop(sink self: Res) {
        let _ = self.fd;
    }
}

fn consume(sink r: Res) -> i64 {
    return r.fd;
}

fn main() -> i32 {
    let r: Res = Res.{ fd: 1 };
    let a: i64 = consume(r);
    let b: i64 = consume(r);
    return if a + b == 2 { 0 } else { 1 };
}
""",
        )
        self.assertNotEqual(sink_res.returncode, 0)
        self.assertIn("E1002", (sink_res.stdout or "") + (sink_res.stderr or ""))

        alias_res = self.run_check(
            "e1003_alias.fmx",
            """module e1003_alias;

fn add_both(inout a: i64, inout b: i64) {
    a += 1;
    b += 2;
}

fn main() -> i32 {
    var x: i64 = 0;
    add_both(inout x, inout x);
    return if x == 3 { 0 } else { 1 };
}
""",
        )
        self.assertNotEqual(alias_res.returncode, 0)
        self.assertIn("E1003", (alias_res.stdout or "") + (alias_res.stderr or ""))

    def test_e1004_inout_sink_escape_and_reinit_cfg(self) -> None:
        bad = self.run_check(
            "inout_sink_escape.fmx",
            """module inout_sink_escape;

struct Boxed {
    v: i64,
}

fn take_owned(sink b: Boxed) -> i64 {
    return b.v;
}

fn escape_param(inout b: Boxed) -> i64 {
    return take_owned(sink b);
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(bad.returncode, 0)
        out = (bad.stdout or "") + (bad.stderr or "")
        self.assertIn("E1004", out)
        self.assertIn("cannot move `inout` parameter `b` via `sink`", out)

        ok_reinit = self.run_check(
            "inout_sink_reinit.fmx",
            """module inout_sink_reinit;

struct Boxed {
    v: i64,
}

fn take_owned(sink b: Boxed) -> i64 {
    return b.v;
}

fn replace_param(inout b: Boxed) -> i64 {
    let old: i64 = take_owned(sink b);
    b = Boxed.{ v: old + 1 };
    return old;
}

fn main() -> i32 {
    var x: Boxed = Boxed.{ v: 5 };
    let prev: i64 = replace_param(inout x);
    return if prev == 5 && x.v == 6 { 0 } else { 1 };
}
""",
        )
        self.assertEqual(ok_reinit.returncode, 0, msg=(ok_reinit.stdout or "") + (ok_reinit.stderr or ""))

    def test_e1004_shadowed_local_sink_does_not_false_positive(self) -> None:
        ok = self.run_check(
            "inout_shadow_sink.fmx",
            """module inout_shadow_sink;

struct Boxed {
    v: i64,
}

fn take_owned(sink b: Boxed) -> i64 {
    return b.v;
}

fn shadowed(inout b: Boxed) -> i64 {
    {
        let b: Boxed = Boxed.{ v: 9 };
        let r: i64 = take_owned(sink b);
        if r == 9 {
            return r;
        }
    }
    return b.v;
}

fn main() -> i32 {
    var x: Boxed = Boxed.{ v: 3 };
    let r: i64 = shadowed(inout x);
    return if r == 9 { 0 } else { 1 };
}
""",
        )
        self.assertEqual(ok.returncode, 0, msg=(ok.stdout or "") + (ok.stderr or ""))

    def test_e1004_projection_and_slice_escape_diagnostics(self) -> None:
        bad_local = self.run_check(
            "proj_local.fmx",
            """module proj_local;

struct Pair {
    a: i64,
    b: i64,
}

subscript first_mut(inout p: Pair) -> inout i64 {
    yield inout p.a;
}

fn main() -> i32 {
    var p: Pair = Pair.{ a: 1, b: 2 };
    let bad = first_mut(inout p);
    return if bad == 1 { 0 } else { 1 };
}
""",
        )
        self.assertNotEqual(bad_local.returncode, 0)
        self.assertIn("E1004", (bad_local.stdout or "") + (bad_local.stderr or ""))

        bad_slice_ret = self.run_check(
            "slice_ret.fmx",
            """module slice_ret;

fn leak(buf: [i64]) -> [i64] {
    return buf[0..1];
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(bad_slice_ret.returncode, 0)
        self.assertIn("E1004", (bad_slice_ret.stdout or "") + (bad_slice_ret.stderr or ""))

        bad_ret_ref = self.run_check(
            "ret_inout_ref.fmx",
            """module ret_inout_ref;

fn leak_ref(inout x: i64) -> inout i64 {
    return inout x;
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(bad_ret_ref.returncode, 0)
        self.assertIn("E1004", (bad_ret_ref.stdout or "") + (bad_ret_ref.stderr or ""))

    def test_e1009_yield_placement_mode_and_missing(self) -> None:
        yield_in_fn = self.run_check(
            "yield_in_fn.fmx",
            """module yield_in_fn;

fn bad(x: i64) -> i64 {
    yield x;
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(yield_in_fn.returncode, 0)
        self.assertIn("E1009", (yield_in_fn.stdout or "") + (yield_in_fn.stderr or ""))

        mut_missing_inout = self.run_check(
            "mut_sub_no_inout_yield.fmx",
            """module mut_sub_no_inout_yield;

struct Boxed {
    v: i64,
}

subscript elem(inout b: Boxed) -> inout i64 {
    yield b.v;
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(mut_missing_inout.returncode, 0)
        self.assertIn("E1009", (mut_missing_inout.stdout or "") + (mut_missing_inout.stderr or ""))

        imm_uses_inout = self.run_check(
            "imm_sub_inout_yield.fmx",
            """module imm_sub_inout_yield;

struct Boxed {
    v: i64,
}

subscript elem(b: Boxed) -> i64 {
    yield inout b.v;
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(imm_uses_inout.returncode, 0)
        self.assertIn("E1009", (imm_uses_inout.stdout or "") + (imm_uses_inout.stderr or ""))

        missing_yield = self.run_check(
            "sub_missing_yield.fmx",
            """module sub_missing_yield;

struct Boxed {
    v: i64,
}

subscript elem(inout b: Boxed) -> inout i64 {
    let _ = b.v;
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(missing_yield.returncode, 0)
        self.assertIn("E1009", (missing_yield.stdout or "") + (missing_yield.stderr or ""))

        ok_sub = self.run_check(
            "sub_valid.fmx",
            """module sub_valid;

struct Boxed {
    v: i64,
}

subscript elem(inout b: Boxed) -> inout i64 {
    yield inout b.v;
}

fn main() -> i32 {
    var b: Boxed = Boxed.{ v: 10 };
    elem(inout b) = 42;
    return if b.v == 42 { 0 } else { 1 };
}
""",
        )
        self.assertEqual(ok_sub.returncode, 0, msg=(ok_sub.stdout or "") + (ok_sub.stderr or ""))


if __name__ == "__main__":
    unittest.main()
