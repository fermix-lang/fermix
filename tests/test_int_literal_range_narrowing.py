#!/usr/bin/env python3
"""Contract-scoped tests for compile-time range-proven untyped integer literal narrowing.

Covers:
1. Positive in-range unsuffixed integer literals (including unary `-N` for signed types)
   across `let`/`var` bindings, assignment, function call arguments, `return` statements,
   and struct literal fields for `u8`, `i8`, `u16`, `i16`, `u32`, `i32`, plus warning-free
   C23 compilation (`-Wall -Wextra -Wconversion`) and execution.
2. Negative out-of-range integer literals rejected with `E1006` (`integer literal out of range`),
   including `u8` (256, -1), `i8` (128, -129), `u16` (65536), `i16` (32768), `u32` (4294967296),
   `i32` (2147483648), `u64` (-1), and `usize` (-1) across bindings, assignments, call args,
   returns, and struct fields.
3. Negative implicit non-literal variable narrowing rejected with `E1006`
   (`implicit integer narrowing`) across bindings, call args, returns, and struct fields.
4. Negative explicit suffixed integer literal type mismatches (e.g. `42i64` for `u8`/`u64`,
   `42i32` for `u8`) rejected with `E1006` across bindings, call args, returns, and struct fields.
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class IntLiteralRangeNarrowingTests(Stage1TestCase):
    work_prefix = "fermix_int_literal_range_narrowing_"

    def _expect_check_ok(self, stem: str, body: str) -> None:
        source = f"module {stem};\n{body}\n"
        res = self.check_fmx(stem, source)
        self.assertEqual(
            res.returncode,
            0,
            f"expected check ok for {stem}, got rc={res.returncode}\n"
            f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}",
        )

    def _expect_e1006(self, stem: str, body: str, expected_substr: str) -> None:
        source = f"module {stem};\n{body}\n"
        res = self.check_fmx(stem, source)
        combined = f"{res.stdout}\n{res.stderr}"
        self.assertNotEqual(
            res.returncode,
            0,
            f"expected E1006 for {stem}, but check passed\nstdout:\n{res.stdout}\nstderr:\n{res.stderr}",
        )
        self.assertIn("E1006", combined, f"missing E1006 for {stem}:\n{combined}")
        self.assertIn(
            expected_substr,
            combined,
            f"missing {expected_substr!r} for {stem}:\n{combined}",
        )

    def test_in_range_literals_c23_warning_free_and_run(self) -> None:
        source = """\
module int_narrow_e2e;

struct NarrowBag {
    a: u8,
    b: i8,
    c: u16,
    d: i16,
    e: u32,
    f: i32,
}

fn take_u8(x: u8) -> u8 { return x; }
fn take_i8(x: i8) -> i8 { return x; }
fn take_u16(x: u16) -> u16 { return x; }
fn take_i16(x: i16) -> i16 { return x; }
fn take_u32(x: u32) -> u32 { return x; }
fn take_i32(x: i32) -> i32 { return x; }

fn ret_u8() -> u8 { return 255; }
fn ret_i8() -> i8 { return -128; }
fn ret_u16() -> u16 { return 65535; }
fn ret_i16() -> i16 { return -32768; }
fn ret_u32() -> u32 { return 4294967295; }
fn ret_i32() -> i32 { return -2147483648; }

fn main() -> i32 {
    let a: u8 = 255;
    let b: i8 = -128;
    var c: u16 = 0;
    c = 65535;
    let d: i16 = -32768;
    let e: u32 = 4294967295;
    let f: i32 = -2147483648;
    let g: i8 = (-128);
    let h: u8 = 42u8;

    let bag = NarrowBag.{
        a: 255,
        b: -128,
        c: 65535,
        d: -32768,
        e: 4294967295,
        f: -2147483648,
    };

    if a != 255 || take_u8(255) != 255 || ret_u8() != 255 || bag.a != 255 { return 1; }
    if b != -128 || take_i8(-128) != -128 || ret_i8() != -128 || bag.b != -128 { return 2; }
    if c != 65535 || take_u16(65535) != 65535 || ret_u16() != 65535 || bag.c != 65535 { return 3; }
    if d != -32768 || take_i16(-32768) != -32768 || ret_i16() != -32768 || bag.d != -32768 { return 4; }
    if e != 4294967295 || take_u32(4294967295) != 4294967295 || ret_u32() != 4294967295 || bag.e != 4294967295 { return 5; }
    if f != -2147483648 || take_i32(-2147483648) != -2147483648 || ret_i32() != -2147483648 || bag.f != -2147483648 { return 6; }
    if g != -128 || h != 42 { return 7; }
    return 0;
}
"""
        self.check_emit_compile_run(
            "int_narrow_e2e",
            source,
            link_runtime=False,
            extra_cflags=["-Wall", "-Wextra", "-Wconversion", "-Werror", "-O2"],
            expected_rc=0,
        )

    def test_in_range_boundary_matrix(self) -> None:
        cases = [
            ("let_u8_min", "fn f() -> u8 { let x: u8 = 0; return x; }"),
            ("let_u8_max", "fn f() -> u8 { let x: u8 = 255; return x; }"),
            ("let_i8_max", "fn f() -> i8 { let x: i8 = 127; return x; }"),
            ("let_i8_min", "fn f() -> i8 { let x: i8 = -128; return x; }"),
            ("let_i16_max", "fn f() -> i16 { let x: i16 = 32767; return x; }"),
            ("let_i16_min", "fn f() -> i16 { let x: i16 = -32768; return x; }"),
            ("let_i32_max", "fn f() -> i32 { let x: i32 = 2147483647; return x; }"),
            ("let_i32_min", "fn f() -> i32 { let x: i32 = -2147483648; return x; }"),
            ("let_u32_max", "fn f() -> u32 { let x: u32 = 4294967295; return x; }"),
        ]
        for stem, body in cases:
            with self.subTest(case=stem):
                self._expect_check_ok(stem, body)

    def test_out_of_range_literals_rejected_e1006(self) -> None:
        cases = [
            ("let_u8_256", "fn f() -> u8 { let x: u8 = 256; return x; }"),
            ("let_u8_neg1", "fn f() -> u8 { let x: u8 = -1; return x; }"),
            ("let_i8_128", "fn f() -> i8 { let x: i8 = 128; return x; }"),
            ("let_i8_neg129", "fn f() -> i8 { let x: i8 = -129; return x; }"),
            ("let_u16_65536", "fn f() -> u16 { let x: u16 = 65536; return x; }"),
            ("let_i16_32768", "fn f() -> i16 { let x: i16 = 32768; return x; }"),
            ("let_u32_4294967296", "fn f() -> u32 { let x: u32 = 4294967296; return x; }"),
            ("let_i32_2147483648", "fn f() -> i32 { let x: i32 = 2147483648; return x; }"),
            ("let_u64_neg1", "fn f() -> u64 { let x: u64 = -1; return x; }"),
            ("let_usize_neg1", "fn f() -> usize { let x: usize = -1; return x; }"),
            ("var_u8_assign_256", "fn f() -> u8 { var x: u8 = 1; x = 256; return x; }"),
            ("fn_arg_u8_256", "fn g(x: u8) -> u8 { return x; } fn f() -> u8 { return g(256); }"),
            ("fn_arg_u8_neg1", "fn g(x: u8) -> u8 { return x; } fn f() -> u8 { return g(-1); }"),
            ("ret_u8_256", "fn f() -> u8 { return 256; }"),
            ("ret_i8_128", "fn f() -> i8 { return 128; }"),
            ("struct_u8_256", "struct S { b: u8 } fn f() -> S { return S.{ b: 256 }; }"),
            ("struct_u8_neg1", "struct S { b: u8 } fn f() -> S { return S.{ b: -1 }; }"),
            ("struct_i8_128", "struct S { b: i8 } fn f() -> S { return S.{ b: 128 }; }"),
        ]
        for stem, body in cases:
            with self.subTest(case=stem):
                self._expect_e1006(stem, body, "integer literal out of range")

    def test_variable_narrowing_rejected_e1006(self) -> None:
        cases = [
            ("let_u8_var", "fn f() -> u8 { let a: i64 = 10; let b: u8 = a; return b; }"),
            ("fn_arg_u8_var", "fn g(x: u8) -> u8 { return x; } fn f() -> u8 { let a: i64 = 10; return g(a); }"),
            ("ret_u8_var", "fn f() -> u8 { let a: i64 = 10; return a; }"),
            ("struct_u8_var", "struct S { b: u8 } fn f() -> S { let a: i64 = 10; return S.{ b: a }; }"),
        ]
        for stem, body in cases:
            with self.subTest(case=stem):
                self._expect_e1006(stem, body, "implicit integer narrowing")

    def test_mismatched_suffix_rejected_e1006(self) -> None:
        cases = [
            ("let_u8_i64_suf", "fn f() -> u8 { let x: u8 = 42i64; return x; }"),
            ("let_u8_i32_suf", "fn f() -> u8 { let x: u8 = 42i32; return x; }"),
            ("let_u64_i64_suf", "fn f() -> u64 { let x: u64 = 42i64; return x; }"),
            ("fn_arg_u8_i64_suf", "fn g(x: u8) -> u8 { return x; } fn f() -> u8 { return g(42i64); }"),
            ("ret_u8_i64_suf", "fn f() -> u8 { return 42i64; }"),
            ("struct_u8_i64_suf", "struct S { b: u8 } fn f() -> S { return S.{ b: 42i64 }; }"),
        ]
        for stem, body in cases:
            with self.subTest(case=stem):
                self._expect_e1006(stem, body, "E1006")


if __name__ == "__main__":
    unittest.main()
