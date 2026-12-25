"""Regression tests for `fail` error-effect return signature enforcement (#561).

Ensures that:
  1. `fail <expr>` inside a function or closure whose return signature omits
     `! <ErrorType>` is rejected with `E1006`, source line/column, and a hint.
  2. `fail <expr>` with a demonstrably incompatible concrete error type
     (mismatched enum variant, struct literal, literal against enum/struct, or
     direct call returning a different concrete type) is rejected with `E1006`.
  3. `fail` inside a nested closure is governed by the closure's own return
     signature (not the enclosing function's).
  4. `fail` inside a `catch` handler of a non-fallible caller is rejected
     because `fail` always exits the enclosing function/closure.
  5. Matching fallible functions pass `check`, emit C23, and compile cleanly
     under strict C23 warnings.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )


class CheckerFailEffectSignatureTests(Stage1TestCase):
    work_prefix = "fermix_561a_"
    need_stage1 = False

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix=cls.work_prefix)
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)

        override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
        if override:
            cls.fermix1 = resolve_stage1_compiler(cls.work, cls.cc)
            cls.stage1 = cls.fermix1
            return

        seed_bin = resolve_stage1_compiler(cls.work, cls.cc)
        stage2_c = cls.work / "stage2.c"
        stage2_bin = cls.work / f"fermix_stage2{EXE_SUFFIX}"
        stage1_entry = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"

        emit_res = run_cmd([str(seed_bin), "emit", str(stage1_entry), str(stage2_c)])
        if emit_res.returncode != 0:
            raise RuntimeError(f"Failed to emit Stage-2 C:\n{emit_res.stdout}\n{emit_res.stderr}")
        cc_res = run_cmd(
            [
                cls.cc,
                cls.c_std,
                "-O2",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(stage2_c),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(stage2_bin),
            ]
        )
        if cc_res.returncode != 0 or not stage2_bin.is_file():
            raise RuntimeError(f"Failed to compile Stage-2:\n{cc_res.stdout}\n{cc_res.stderr}")
        cls.fermix1 = stage2_bin
        cls.stage1 = stage2_bin

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check_json(self, name: str, source: str) -> tuple[int, list[dict]]:
        src_path = self.work / f"{name}.fmx"
        src_path.write_text(source, encoding="utf-8")
        res = run_cmd([str(self.stage1), "check", "--format=json", str(src_path)])
        payload = res.stdout.strip()
        if not payload:
            raise AssertionError(f"Expected JSON diagnostics on stdout, got stderr:\n{res.stderr}")
        return res.returncode, json.loads(payload)

    def _assert_fail_effect_error(
        self,
        name: str,
        source: str,
        *,
        expected_line: int,
        msg_substring: str,
    ) -> None:
        rc, diags = self._check_json(name, source)
        self.assertNotEqual(rc, 0, f"Expected check failure for {name}, got rc=0: {diags}")
        matches = [
            d
            for d in diags
            if d.get("code") == "E1006" and msg_substring in d.get("message", "")
        ]
        self.assertTrue(
            matches,
            f"Expected E1006 containing {msg_substring!r} for {name}, got: {diags}",
        )
        first = matches[0]
        self.assertEqual(first.get("line"), expected_line, f"Unexpected line in {first}")
        self.assertGreaterEqual(first.get("col", 0), 1, f"Expected 1-based col in {first}")
        self.assertTrue(first.get("hint"), f"Expected actionable hint in {first}")

    def test_fail_enum_in_non_fallible_fn_rejected(self) -> None:
        src = """module fail_missing_bang_enum;

enum RiskErr {
    Bad,
}

fn bad() -> u64 {
    fail RiskErr.Bad;
}
"""
        self._assert_fail_effect_error(
            "fail_missing_bang_enum",
            src,
            expected_line=8,
            msg_substring="T ! E",
        )

    def test_fail_in_branch_of_non_fallible_fn_rejected(self) -> None:
        src = """module fail_missing_bang_branch;

enum RiskErr {
    Bad,
}

fn bad(x: u64) -> u64 {
    if x == 0 {
        fail RiskErr.Bad;
    }
    return x;
}
"""
        self._assert_fail_effect_error(
            "fail_missing_bang_branch",
            src,
            expected_line=9,
            msg_substring="T ! E",
        )

    def test_fail_int_in_non_fallible_fn_rejected(self) -> None:
        src = """module fail_missing_bang_int;

fn bad() -> i64 {
    fail 1;
}
"""
        self._assert_fail_effect_error(
            "fail_missing_bang_int",
            src,
            expected_line=4,
            msg_substring="T ! E",
        )

    def test_return_fail_in_non_fallible_fn_rejected(self) -> None:
        src = """module return_fail_missing_bang;

enum RiskErr {
    Bad,
}

fn bad() -> u64 {
    return fail RiskErr.Bad;
}
"""
        self._assert_fail_effect_error(
            "return_fail_missing_bang",
            src,
            expected_line=8,
            msg_substring="T ! E",
        )

    def test_fail_in_catch_handler_of_non_fallible_fn_rejected(self) -> None:
        src = """module fail_in_catch_non_fallible;

enum RiskErr {
    Bad,
}

fn may_fail(x: u64) -> u64 ! RiskErr {
    if x == 0 {
        fail RiskErr.Bad;
    }
    return x;
}

fn caller(x: u64) -> u64 {
    let v: u64 = may_fail(x) catch _ => {
        fail RiskErr.Bad;
    };
    return v;
}
"""
        self._assert_fail_effect_error(
            "fail_in_catch_non_fallible",
            src,
            expected_line=16,
            msg_substring="T ! E",
        )

    def test_fail_mismatched_enum_rejected(self) -> None:
        src = """module fail_mismatch_enum;

enum RiskErr {
    Bad,
}

enum OtherErr {
    X,
}

fn bad() -> u64 ! RiskErr {
    fail OtherErr.X;
}
"""
        self._assert_fail_effect_error(
            "fail_mismatch_enum",
            src,
            expected_line=12,
            msg_substring="does not match declared return error type `RiskErr`",
        )

    def test_fail_mismatched_struct_literal_rejected(self) -> None:
        src = """module fail_mismatch_struct;

enum RiskErr {
    Bad,
}

struct OtherErr {
    code: i32,
}

fn bad() -> u64 ! RiskErr {
    fail OtherErr.{ code: 1 };
}
"""
        self._assert_fail_effect_error(
            "fail_mismatch_struct",
            src,
            expected_line=12,
            msg_substring="does not match declared return error type `RiskErr`",
        )

    def test_fail_mismatched_literal_against_enum_rejected(self) -> None:
        src = """module fail_mismatch_lit;

enum RiskErr {
    Bad,
}

fn bad() -> u64 ! RiskErr {
    fail 42;
}
"""
        self._assert_fail_effect_error(
            "fail_mismatch_lit",
            src,
            expected_line=8,
            msg_substring="does not match declared return error type `RiskErr`",
        )

    def test_fail_mismatched_helper_call_rejected(self) -> None:
        src = """module fail_mismatch_call;

enum RiskErr {
    Bad,
}

enum OtherErr {
    X,
}

fn make_other() -> OtherErr {
    return OtherErr.X;
}

fn bad() -> u64 ! RiskErr {
    fail make_other();
}
"""
        self._assert_fail_effect_error(
            "fail_mismatch_call",
            src,
            expected_line=16,
            msg_substring="does not match declared return error type `RiskErr`",
        )

    def test_fail_in_non_fallible_closure_inside_fallible_fn_rejected(self) -> None:
        src = """module fail_in_inner_pure_closure;

enum RiskErr {
    Bad,
}

fn outer() -> u64 ! RiskErr {
    let _c: fn(u64) -> u64 = fn(x: u64) -> u64 {
        fail RiskErr.Bad;
    };
    return 1;
}
"""
        self._assert_fail_effect_error(
            "fail_in_inner_pure_closure",
            src,
            expected_line=9,
            msg_substring="enclosing closure return type `T ! E`",
        )

    def test_fail_in_fallible_closure_inside_non_fallible_fn_accepted(self) -> None:
        src = """module fail_in_inner_fallible_closure;

enum RiskErr {
    Bad,
}

fn outer() -> u64 {
    let _c: fn(u64) -> u64 ! RiskErr = fn(x: u64) -> u64 ! RiskErr {
        if x == 0 {
            fail RiskErr.Bad;
        }
        return x;
    };
    return 7;
}
"""
        rc, diags = self._check_json("fail_in_inner_fallible_closure", src)
        self.assertEqual(rc, 0, f"Unexpected errors for valid fallible closure: {diags}")

    def test_fail_matching_enum_and_helper_compiles_strict_c23(self) -> None:
        src = """module fail_valid_compile;

enum RiskErr {
    Bad,
    Empty,
}

fn make_empty() -> RiskErr {
    return RiskErr.Empty;
}

fn checked_val(x: u64) -> u64 ! RiskErr {
    if x == 0 {
        fail RiskErr.Bad;
    }
    if x == 1 {
        fail make_empty();
    }
    return x + 10;
}

fn main() -> i32 {
    let a: u64 = checked_val(0) catch 99;
    let b: u64 = checked_val(1) catch 88;
    let c: u64 = checked_val(5) catch 0;
    @assert(a == 99);
    @assert(b == 88);
    @assert(c == 15);
    return 0;
}
"""
        src_path = self.work / "fail_valid_compile.fmx"
        src_path.write_text(src, encoding="utf-8")

        rc, diags = self._check_json("fail_valid_compile", src)
        self.assertEqual(rc, 0, f"Unexpected errors for valid fallible module: {diags}")

        out_c = self.work / "fail_valid_compile.c"
        out_bin = self.work / f"fail_valid_compile{EXE_SUFFIX}"
        emit_res = run_cmd([str(self.stage1), "emit", str(src_path), str(out_c)])
        self.assertEqual(
            emit_res.returncode,
            0,
            f"emit failed:\n{emit_res.stdout}\n{emit_res.stderr}",
        )
        cc_res = run_cmd(
            [
                self.cc,
                self.c_std,
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(out_c),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(out_bin),
            ]
        )
        self.assertEqual(
            cc_res.returncode,
            0,
            f"strict C23 compile failed:\n{cc_res.stdout}\n{cc_res.stderr}",
        )
        run_res = run_cmd([str(out_bin)])
        self.assertEqual(
            run_res.returncode,
            0,
            f"compiled binary failed:\n{run_res.stdout}\n{run_res.stderr}",
        )

    def test_fail_matching_primitive_error_accepted(self) -> None:
        src = """module fail_valid_prim;

fn may_fail(x: i64) -> i64 ! i32 {
    if x < 0 {
        fail 1;
    }
    return x;
}
"""
        rc, diags = self._check_json("fail_valid_prim", src)
        self.assertEqual(rc, 0, f"Unexpected errors for valid primitive fail: {diags}")


if __name__ == "__main__":
    unittest.main()
