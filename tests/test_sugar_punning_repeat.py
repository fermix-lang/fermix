#!/usr/bin/env python3
"""Phase 1 constitutional ergonomic sugar regression tests:
1. Struct field punning inside canonical `.{ ... }` literals (`Point.{ x, y: 2 }`,
   all-punned, mixed order, nested structs).
2. Array repeat literal `[val; N]` (Copy primitives, Copy structs, zero fast-path,
   single evaluation of RHS, zero-length repeat, and E1002 rejection for Drop types).
3. Numeric literal underscore edge-case validation in dec/hex/bin/oct/float literals
   (valid separators and type suffixes accepted; leading, trailing, consecutive, and
   dot-adjacent underscores rejected with a compile error).

All positive cases emit C23, compile cleanly with
`gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined`, and run cleanly.
"""

from __future__ import annotations

import os
import unittest

try:
    from tests._stage1_harness import (
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        asan_env,
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        asan_env,
        run_cmd as _run,
    )


class SugarPunningRepeatTests(Stage1TestCase):
    work_prefix = "fermix_sugar_punning_repeat_"

    def _compile_c23_asan_run(self, stem: str, source: str, expected_rc: int = 0) -> str:
        c_text, _ = self.check_emit_compile_run(
            stem,
            source,
            link_runtime=True,
            sanitize="address,undefined",
            expected_rc=expected_rc,
        )
        return c_text

    def _expect_check_error(self, stem: str, source: str, expected_code: str) -> str:
        res = self.check_fmx(stem, source)
        combined = f"{res.stdout}\n{res.stderr}"
        self.assertNotEqual(
            res.returncode,
            0,
            f"Expected `check` failure ({expected_code}) for {stem}, but succeeded:\n{combined}",
        )
        self.assertIn(
            expected_code,
            combined,
            f"Expected diagnostic `{expected_code}` for {stem}, got:\n{combined}",
        )
        return combined

    # ---- 1. Struct field punning inside canonical `.{ ... }` literals ----

    def test_struct_field_punning_mixed_and_nested(self) -> None:
        source = """\
module punning_test;

struct Point {
    x: i64,
    y: i64,
}

struct Line {
    start: Point,
    end: Point,
}

struct Boxed {
    tag: u8,
    line: Line,
}

fn make_point(x: i64, y: i64) -> Point {
    return Point.{ x, y };
}

fn main() -> i32 {
    let x: i64 = 3;
    let y: i64 = 7;

    // Mixed punning + explicit key:value (both orders)
    let p1: Point = Point.{ x, y: 2 };
    let p2: Point = Point.{ x: 11, y };
    if p1.x != 3 || p1.y != 2 { return 1; }
    if p2.x != 11 || p2.y != 7 { return 2; }

    // All fields punned
    let p3: Point = make_point(5, 9);
    if p3.x != 5 || p3.y != 9 { return 3; }

    // Nested structs with punning at both outer and inner levels
    let start: Point = Point.{ x, y };
    let ln: Line = Line.{ start, end: Point.{ x: 20, y } };
    if ln.start.x != 3 || ln.start.y != 7 { return 4; }
    if ln.end.x != 20 || ln.end.y != 7 { return 5; }

    // Deeper nesting with mixed tag + punned line
    let tag: u8 = 42u8;
    let b: Boxed = Boxed.{ tag, line: Line.{ start: p1, end: Point.{ x, y: 99 } } };
    if b.tag != 42u8 { return 6; }
    if b.line.start.x != 3 || b.line.start.y != 2 { return 7; }
    if b.line.end.x != 3 || b.line.end.y != 99 { return 8; }

    return 0;
}
"""
        c_text = self._compile_c23_asan_run("punning_test", source, expected_rc=0)
        self.assertIn(".x = x", c_text)
        self.assertIn(".y = 2", c_text)

    # ---- 2. Array repeat literal `[val; N]` ----

    def test_array_repeat_copy_types_and_single_eval(self) -> None:
        source = """\
module array_repeat_test;

struct Point {
    x: i64,
    y: i64,
}

fn bump(inout calls: i64) -> i64 {
    calls += 1;
    return 17;
}

fn main() -> i32 {
    // Primitive Copy types (let & var)
    let ones: [i64; 5] = [42; 5];
    var sum: i64 = 0;
    for i in 0..5 {
        sum += ones[i];
    }
    if sum != 210 { return 1; }

    var bytes: [u8; 4] = [0xAAu8; 4];
    bytes[2] = 0x55u8;
    if bytes[0] != 0xAAu8 || bytes[1] != 0xAAu8 || bytes[2] != 0x55u8 || bytes[3] != 0xAAu8 {
        return 2;
    }

    let neg: [i64; 3] = [-7; 3];
    if neg[0] != -7 || neg[1] != -7 || neg[2] != -7 { return 3; }

    let flags: [bool; 4] = [true; 4];
    if !flags[0] || !flags[3] { return 4; }

    // Zero fast-path
    let zeros: [i64; 8] = [0; 8];
    if zeros[0] != 0 || zeros[7] != 0 { return 5; }
    let zbool: [bool; 4] = [false; 4];
    if zbool[0] || zbool[3] { return 6; }

    // Copy struct repeat
    let pts: [Point; 3] = [Point.{ x: 4, y: 9 }; 3];
    if pts[0].x != 4 || pts[0].y != 9 { return 7; }
    if pts[2].x != 4 || pts[2].y != 9 { return 8; }

    // Zero-length repeat
    let _empty: [i64; 0] = [99; 0];

    // Side-effecting RHS must be evaluated exactly once
    var calls: i64 = 0;
    let vals: [i64; 4] = [bump(inout calls); 4];
    if calls != 1 { return 10; }
    if vals[0] != 17 || vals[1] != 17 || vals[2] != 17 || vals[3] != 17 { return 11; }

    return 0;
}
"""
        self._compile_c23_asan_run("array_repeat_test", source, expected_rc=0)

    def test_array_repeat_drop_variable_rejected_e1002(self) -> None:
        source = """\
module drop_repeat_var;

struct Resource { fd: i64 }
impl Drop for Resource {
    fn drop(inout self) { }
}

fn main() -> i32 {
    let r: Resource = Resource.{ fd: 1 };
    let arr: [Resource; 3] = [r; 3];
    return 0;
}
"""
        self._expect_check_error("drop_repeat_var", source, "E1002")

    def test_array_repeat_drop_struct_lit_rejected_e1002(self) -> None:
        source = """\
module drop_repeat_lit;

struct Resource { fd: i64 }
impl Drop for Resource {
    fn drop(inout self) { }
}

fn main() -> i32 {
    let arr: [Resource; 3] = [Resource.{ fd: 1 }; 3];
    return 0;
}
"""
        self._expect_check_error("drop_repeat_lit", source, "E1002")

    def test_array_repeat_drop_call_rejected_e1002(self) -> None:
        source = """\
module drop_repeat_call;

struct Resource { fd: i64 }
impl Drop for Resource {
    fn drop(inout self) { }
}

fn make_resource() -> Resource {
    return Resource.{ fd: 7 };
}

fn main() -> i32 {
    let arr: [Resource; 3] = [make_resource(); 3];
    return 0;
}
"""
        self._expect_check_error("drop_repeat_call", source, "E1002")

    # ---- 3. Numeric literal underscore edge-case validation ----

    def test_numeric_underscores_valid(self) -> None:
        source = """\
module num_underscores_ok;

fn main() -> i32 {
    let dec: i64 = 1_000_000;
    let dec_sfx: u64 = 2_000_u64;
    let hex: i64 = 0xDE_AD_BE_EF;
    let hex_up: u32 = 0X00_FF_u32;
    let bin: u8 = 0b1010_0101u8;
    let bin_sfx: u16 = 0B1111_0000_u16;
    let oct: u32 = 0o7_5_5;
    let oct_sfx: u32 = 0O644_u32;
    let flt: f64 = 1_234.567_89;
    let flt_sfx: f64 = 3_0.5_f64;

    if dec != 1000000 || dec_sfx != 2000u64 { return 1; }
    if hex != 3735928559 || hex_up != 255u32 { return 2; }
    if bin != 165u8 || bin_sfx != 240u16 { return 3; }
    if oct != 493u32 || oct_sfx != 420u32 { return 4; }
    if flt < 1234.567 || flt > 1234.569 { return 5; }
    if flt_sfx < 30.49 || flt_sfx > 30.51 { return 6; }
    return 0;
}
"""
        self._compile_c23_asan_run("num_underscores_ok", source, expected_rc=0)

    def test_numeric_underscores_invalid_rejected(self) -> None:
        bad_cases = [
            ("hex_leading_us", "0x_1"),
            ("hex_trailing_us", "0x10_"),
            ("hex_double_us", "0x1__2"),
            ("hex_empty", "0x"),
            ("dec_trailing_us", "100_"),
            ("dec_double_us", "1__00"),
            ("bin_leading_us", "0b_10"),
            ("bin_trailing_us", "0b10_"),
            ("bin_double_us", "0b1__0"),
            ("oct_leading_us", "0o_7"),
            ("oct_trailing_us", "0o7_"),
            ("oct_double_us", "0o7__1"),
            ("flt_trailing_us", "1.5_"),
            ("flt_before_dot_us", "10_.5"),
            ("flt_after_dot_us", "10._5"),
            ("flt_double_us", "1.0__5"),
        ]
        for name, lit in bad_cases:
            with self.subTest(case=name, literal=lit):
                source = f"""\
module bad_{name};
fn main() -> i32 {{
    let x = {lit};
    return 0;
}}
"""
                self._expect_check_error(f"bad_{name}", source, "E1006")


if __name__ == "__main__":
    unittest.main()
