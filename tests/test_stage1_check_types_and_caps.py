"""Regression tests for call-site arg type checking and using(...) cap propagation (#354)."""

from __future__ import annotations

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


class Stage1CheckTypesAndCapsTests(Stage1TestCase):
    work_prefix = "fermix_w4_s2_"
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
            raise RuntimeError(
                f"Failed to emit Stage-2 C:\nstdout:\n{emit_res.stdout}\n"
                f"stderr:\n{emit_res.stderr}"
            )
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
            raise RuntimeError(
                f"Failed to compile Stage-2 binary:\nstdout:\n{cc_res.stdout}\n"
                f"stderr:\n{cc_res.stderr}"
            )
        cls.fermix1 = stage2_bin
        cls.stage1 = stage2_bin

    def test_call_site_arg_type_mismatches_fail(self) -> None:
        cases = [
            (
                "str_lit_to_i32",
                (
                    "module m1;\n"
                    "fn add(a: i32, b: i32) -> i32 { return a + b; }\n"
                    'fn main() -> i32 { return add(1, "two"); }\n'
                ),
                "expected integer, got str",
            ),
            (
                "str_var_to_i32",
                (
                    "module m2;\n"
                    "fn add(a: i32, b: i32) -> i32 { return a + b; }\n"
                    'fn main() -> i32 { let s: str = "two"; return add(1, s); }\n'
                ),
                "expected integer, got str",
            ),
            (
                "bool_lit_to_i32",
                (
                    "module m3;\n"
                    "fn take_i32(x: i32) -> i32 { return x; }\n"
                    "fn main() -> i32 { return take_i32(true); }\n"
                ),
                "expected integer, got bool",
            ),
            (
                "cmp_expr_to_i64",
                (
                    "module m4;\n"
                    "fn take_i64(x: i64) -> i64 { return x; }\n"
                    "fn main() -> i32 { let r: i64 = take_i64(1 == 2); return r as i32; }\n"
                ),
                "expected integer, got bool",
            ),
            (
                "float_lit_to_i32",
                (
                    "module m5;\n"
                    "fn take_i32(x: i32) -> i32 { return x; }\n"
                    "fn main() -> i32 { return take_i32(1.5); }\n"
                ),
                "expected integer, got float",
            ),
            (
                "int_lit_to_str",
                (
                    "module m6;\n"
                    "fn greet(s: str) {}\n"
                    "fn main() -> i32 { greet(42); return 0; }\n"
                ),
                "expected str, got integer",
            ),
            (
                "int_lit_to_bool",
                (
                    "module m7;\n"
                    "fn flag(b: bool) {}\n"
                    "fn main() -> i32 { flag(1); return 0; }\n"
                ),
                "expected bool, got integer",
            ),
            (
                "fn_ret_str_to_i32",
                (
                    "module m8;\n"
                    'fn get_str() -> str { return "hi"; }\n'
                    "fn add(a: i32, b: i32) -> i32 { return a + b; }\n"
                    "fn main() -> i32 { return add(1, get_str()); }\n"
                ),
                "expected integer, got str",
            ),
        ]
        for name, src, expected_msg in cases:
            with self.subTest(case=name):
                res = self.check_fmx(name, src)
                combined = res.stdout + res.stderr
                self.assertNotEqual(res.returncode, 0, f"[{name}] unexpectedly passed:\n{combined}")
                self.assertIn("E1006", combined)
                self.assertIn(expected_msg, combined)

    def test_call_site_arg_types_valid_pass(self) -> None:
        src = (
            "module m_valid_calls;\n"
            "fn add(a: i32, b: i32) -> i32 { return a + b; }\n"
            "fn take_f(x: f64) -> f64 { return x; }\n"
            "fn take_b(b: bool) -> bool { return b; }\n"
            "fn take_s(s: str) -> str { return s; }\n"
            "fn main() -> i32 {\n"
            "    let sum: i32 = add(1, 2);\n"
            "    let f: f64 = take_f(1.5);\n"
            "    let b: bool = take_b(1 < 2);\n"
            '    let s: str = take_s("ok");\n'
            "    let c: i32 = add((1 == 1) as i32, sum);\n"
            "    if b && f > 1.0 && s == \"ok\" {\n"
            "        return c;\n"
            "    }\n"
            "    return 0;\n"
            "}\n"
        )
        res = self.check_fmx("valid_calls", src)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_cross_function_using_caps_missing_fail(self) -> None:
        cases = [
            (
                "missing_io",
                (
                    "module c1;\n"
                    "fn do_io() using (IO) {}\n"
                    "fn caller() { do_io(); }\n"
                    "fn main() -> i32 { return 0; }\n"
                ),
                "using (IO)",
            ),
            (
                "missing_alloc",
                (
                    "module c2;\n"
                    "fn do_alloc() using (Alloc) {}\n"
                    "fn caller() { do_alloc(); }\n"
                    "fn main() -> i32 { return 0; }\n"
                ),
                "using (Alloc)",
            ),
            (
                "missing_fs",
                (
                    "module c3;\n"
                    "fn do_fs() using (FsCap) {}\n"
                    "fn caller() { do_fs(); }\n"
                    "fn main() -> i32 { return 0; }\n"
                ),
                "using (FsCap)",
            ),
            (
                "missing_net",
                (
                    "module c4;\n"
                    "fn do_net() using (NetCap) {}\n"
                    "fn caller() { do_net(); }\n"
                    "fn main() -> i32 { return 0; }\n"
                ),
                "using (NetCap)",
            ),
            (
                "transitive_missing_io",
                (
                    "module c5;\n"
                    "fn do_io() using (IO) {}\n"
                    "fn mid() using (IO) { do_io(); }\n"
                    "fn caller() { mid(); }\n"
                    "fn main() -> i32 { return 0; }\n"
                ),
                "using (IO)",
            ),
        ]
        for name, src, expected_msg in cases:
            with self.subTest(case=name):
                res = self.check_fmx(name, src)
                combined = res.stdout + res.stderr
                self.assertNotEqual(res.returncode, 0, f"[{name}] unexpectedly passed:\n{combined}")
                self.assertIn("E2007", combined)
                self.assertIn(expected_msg, combined)

    def test_cross_function_using_caps_declared_pass(self) -> None:
        src = (
            "module c_valid;\n"
            "fn do_io() using (IO) {}\n"
            "fn do_alloc() using (Alloc) {}\n"
            "fn do_fs() using (FsCap) {}\n"
            "fn do_net() using (NetCap) {}\n"
            "fn caller() using (IO, Alloc, FsCap, NetCap) {\n"
            "    do_io();\n"
            "    do_alloc();\n"
            "    do_fs();\n"
            "    do_net();\n"
            "}\n"
            "fn main() -> i32 using (IO, Alloc, FsCap, NetCap) {\n"
            "    caller();\n"
            "    return 0;\n"
            "}\n"
        )
        res = self.check_fmx("valid_caps", src)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_inout_aliasing_emits_e1003(self) -> None:
        cases = [
            (
                "duplicate_inout_scalar",
                (
                    "module dup_inout;\n"
                    "fn swap_both(inout a: i64, inout b: i64) {\n"
                    "    let tmp: i64 = a;\n"
                    "    a = b;\n"
                    "    b = tmp;\n"
                    "}\n"
                    "fn main() -> i32 {\n"
                    "    var x: i64 = 1;\n"
                    "    swap_both(inout x, inout x);\n"
                    "    return 0;\n"
                    "}\n"
                ),
            ),
            (
                "overlapping_inout_field",
                (
                    "module overlap_inout;\n"
                    "struct Pair { a: i64, b: i64 }\n"
                    "fn touch(inout p: Pair, inout field: i64) {\n"
                    "    field = field + 1;\n"
                    "    p.b = p.b + 1;\n"
                    "}\n"
                    "fn main() -> i32 {\n"
                    "    var p: Pair = Pair { a: 1, b: 2 };\n"
                    "    touch(inout p, inout p.a);\n"
                    "    return 0;\n"
                    "}\n"
                ),
            ),
        ]
        for name, src in cases:
            with self.subTest(case=name):
                res = self.check_fmx(name, src)
                combined = res.stdout + res.stderr
                self.assertNotEqual(res.returncode, 0, f"[{name}] unexpectedly passed:\n{combined}")
                self.assertIn("E1003", combined, f"[{name}] expected E1003:\n{combined}")
                self.assertNotIn("E1002", combined, f"[{name}] must not emit legacy E1002:\n{combined}")


if __name__ == "__main__":
    unittest.main()
