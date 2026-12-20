"""Tests for checker FcoreV2Module -> HirCfg wiring and nominal struct argument checking."""

from __future__ import annotations

import subprocess
import unittest

from tests._stage1_harness import REPO_ROOT, Stage1TestCase

CHECKER_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "checker.fmx"
CHECKER_V2_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "checker_v2.fmx"


class CheckerFcoreV2HirCfgTests(Stage1TestCase):
    work_prefix = "fmx_chk_v2_cfg_"
    need_stage1 = True
    detect_c_std = False

    def test_checker_routes_hir_cfg_through_fcore_v2_seam(self) -> None:
        src = CHECKER_FMX.read_text(encoding="utf-8")
        v2_src = CHECKER_V2_FMX.read_text(encoding="utf-8")
        self.assertIn("import checker_v2;", src)
        self.assertIn("check_hir_cfg_from_v2(v2, toks, src, diag_out, ctx);", src)
        self.assertNotIn("errs += check_hir_cfg_module(toks, src, diag_out, ctx);", src)
        self.assertIn("hir_cfg_validate_fcore_v2_module(", v2_src)
        self.assertIn("hir_cfg_lower_module_from_fcore_v2(", v2_src)

    def test_nominal_struct_argument_mismatch_rejected(self) -> None:
        bad_path = self.write_file(
            "nominal_mismatch.fmx",
            """module nominal_mismatch;

struct TypeId {
    idx: i64,
}

struct FnId {
    idx: i64,
}

fn accept_type(t: TypeId) -> i64 {
    return t.idx;
}

fn main() -> i32 {
    let f: FnId = FnId.{ idx: 1 };
    let v: i64 = accept_type(f);
    return if v == 1 { 0 } else { 1 };
}
""",
        )
        check = subprocess.run(
            [str(self.fermix1), "check", str(bad_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(check.returncode, 0, msg="Expected E1006 for FnId -> TypeId mismatch")
        combined = (check.stdout or "") + (check.stderr or "")
        self.assertIn("E1006", combined)

    def test_nominal_struct_argument_match_accepted(self) -> None:
        ok_path = self.write_file(
            "nominal_match.fmx",
            """module nominal_match;

struct TypeId {
    idx: i64,
}

struct FnId {
    idx: i64,
}

fn accept_type(t: TypeId) -> i64 {
    return t.idx;
}

fn main() -> i32 {
    let t: TypeId = TypeId.{ idx: 7 };
    let v: i64 = accept_type(t);
    return if v == 7 { 0 } else { 1 };
}
""",
        )
        check = subprocess.run(
            [str(self.fermix1), "check", str(ok_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(check.returncode, 0, msg=(check.stdout or "") + (check.stderr or ""))

    def test_sink_move_and_inout_aliasing_still_enforced(self) -> None:
        sink_bad = self.write_file(
            "sink_after_move.fmx",
            """module sink_after_move;

struct Handle {
    fd: i64,
}

impl Drop for Handle {
    fn drop(sink self: Handle) {
        let _ = self.fd;
    }
}

fn close_handle(sink h: Handle) -> i64 {
    return h.fd;
}

fn main() -> i32 {
    let h: Handle = Handle.{ fd: 3 };
    let a: i64 = close_handle(h);
    let b: i64 = close_handle(h);
    return if a + b == 6 { 0 } else { 1 };
}
""",
        )
        check_sink = subprocess.run(
            [str(self.fermix1), "check", str(sink_bad)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(check_sink.returncode, 0, msg="Expected E1002 for use after sink move")
        self.assertIn("E1002", (check_sink.stdout or "") + (check_sink.stderr or ""))

        alias_bad = self.write_file(
            "inout_alias.fmx",
            """module inout_alias;

fn bump_both(inout a: i64, inout b: i64) {
    a += 1;
    b += 2;
}

fn main() -> i32 {
    var x: i64 = 0;
    bump_both(inout x, inout x);
    return if x == 3 { 0 } else { 1 };
}
""",
        )
        check_alias = subprocess.run(
            [str(self.fermix1), "check", str(alias_bad)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(check_alias.returncode, 0, msg="Expected E1003 for inout aliasing")
        self.assertIn("E1003", (check_alias.stdout or "") + (check_alias.stderr or ""))


if __name__ == "__main__":
    unittest.main()
