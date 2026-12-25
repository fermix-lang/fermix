#!/usr/bin/env python3
"""End-to-end Stage-1 tests for same-direction chained comparisons (`0 <= x < len`):
1. Ascending (`<`, `<=`) and descending (`>`, `>=`) chains of length 3 and 4+
2. Struct fields, floats, unsigned ints, negative literals, `fn =>`, `while`, `else if`, `&&`/`||`
3. Single-evaluation temp hoisting for non-simple middle operands (`0 <= bump(...) < 10`)
4. Zero-trap BCE preservation on `if 0 <= i < 4 { return arr[i]; }`
5. Compile-time rejection of mixed-direction chains (`a < b > c`, `a >= b <= c`, etc.)
6. Compile-time rejection of complex middle operands in non-hoistable contexts (`while`, `else if`, `&&`)
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class ChainedComparisonSugarTests(Stage1TestCase):
    work_prefix = "fermix_chained_cmp_"

    def test_ascending_and_descending_chains(self) -> None:
        source = """\
module chained_cmp_basic;

struct Span {
    off: i64,
    len: i64,
}

fn in_range(x: i64, lo: i64, hi: i64) -> bool => lo <= x < hi;

fn main() -> i32 {
    if !in_range(0, 0, 10) { return 1; }
    if !in_range(9, 0, 10) { return 2; }
    if in_range(-1, 0, 10) { return 3; }
    if in_range(10, 0, 10) { return 4; }

    let a: i64 = 1;
    let b: i64 = 2;
    let c: i64 = 2;
    let d: i64 = 5;
    if !(a < b <= c < d) { return 5; }
    if !(d > c >= b > a) { return 6; }
    if d > c > b > a { return 7; }

    let neg: i64 = -5;
    if !(-10 <= neg <= -1) { return 8; }

    let s = Span.{ off: 3, len: 8 };
    if !(0 <= s.off < s.len) { return 9; }

    let f: f64 = 2.5;
    if !(1.0 < f <= 2.5) { return 10; }

    let byte: u8 = 200u8;
    if !(100u8 <= byte <= 250u8) { return 11; }

    var k: i64 = 0;
    var steps: i64 = 0;
    while 0 <= k < 4 {
        steps += 1;
        k += 1;
    }
    if steps != 4 { return 12; }

    let v: i64 = 15;
    var bucket: i64 = 0;
    if 0 <= v < 10 {
        bucket = 1;
    } else if 10 <= v < 20 {
        bucket = 2;
    } else {
        bucket = 3;
    }
    if bucket != 2 { return 13; }

    let ok_logic: bool = (0 <= a < 5) && (10 >= d > 1) || (100 < a < 200);
    if !ok_logic { return 14; }

    return 0;
}
"""
        self.check_emit_compile_run("chained_cmp_basic", source)

    def test_single_evaluation_for_complex_middle_operands(self) -> None:
        source = """\
module chained_cmp_single_eval;

fn bump(inout calls: i64, v: i64) -> i64 {
    calls += 1;
    return v;
}

fn ret_check(inout calls: i64, v: i64) -> bool {
    return 0 <= bump(inout calls, v) < 10;
}

fn main() -> i32 {
    var calls: i64 = 0;

    let ok1: bool = 0 <= bump(inout calls, 5) < 10;
    if !ok1 || calls != 1 { return 1; }

    let ok2: bool = 0 <= bump(inout calls, 12) < 10;
    if ok2 || calls != 2 { return 2; }

    if 0 <= bump(inout calls, 7) < 10 {
        if calls != 3 { return 3; }
    } else {
        return 4;
    }

    if !ret_check(inout calls, 9) || calls != 4 { return 5; }
    if ret_check(inout calls, 10) || calls != 5 { return 6; }

    let ok4: bool = 0 <= bump(inout calls, 3) < bump(inout calls, 7) <= 10;
    if !ok4 || calls != 7 { return 7; }

    return 0;
}
"""
        self.check_emit_compile_run("chained_cmp_single_eval", source)

    def test_bce_zero_traps_with_chained_comparison_guard(self) -> None:
        source = """\
module chained_cmp_bce;

fn safe_read(buf: [i64], lo: usize, idx: usize) -> i64 {
    if lo <= idx < buf.len {
        return buf[idx];
    }
    return -1;
}

fn main() -> i32 {
    let a: [i64; 4] = [10, 20, 30, 40];
    if safe_read(a[0..4], 1usize, 2usize) != 30 { return 1; }
    if safe_read(a[0..4], 1usize, 0usize) != -1 { return 2; }
    if safe_read(a[0..4], 1usize, 4usize) != -1 { return 3; }
    return 0;
}
"""
        c_src, _ = self.check_emit_compile_run("chained_cmp_bce", source)
        fn_start = c_src.find("int64_t safe_read(")
        self.assertGreater(fn_start, 0, "safe_read not found in emitted C")
        fn_end = c_src.find("\n}\n", fn_start)
        fn_body = c_src[fn_start:fn_end]
        self.assertNotIn("fmx_idx_check", fn_body, "chained comparison guard should prove BCE with 0 traps")

    def test_rejects_mixed_direction_chains(self) -> None:
        cases = [
            ("lt_gt", "0 < x > 1"),
            ("le_ge", "0 <= x >= 1"),
            ("gt_lt", "10 > x < 20"),
            ("ge_le", "10 >= x <= 20"),
            ("three_ops_mixed", "0 <= x < y > 1"),
        ]
        for tag, expr in cases:
            with self.subTest(tag=tag):
                source = f"""\
module chained_cmp_bad_{tag};

fn main() -> i32 {{
    let x: i64 = 5;
    let y: i64 = 8;
    if {expr} {{ return 1; }}
    return 0;
}}
"""
                proc = self.check_fmx(f"chained_cmp_bad_{tag}", source)
                self.assertNotEqual(proc.returncode, 0, f"expected failure for {expr}")
                combined = proc.stdout + proc.stderr
                self.assertIn("E3001", combined)
                self.assertIn("mixed-direction", combined)

    def test_rejects_complex_middle_in_non_hoistable_contexts(self) -> None:
        cases = [
            (
                "while_cond",
                "while 0 <= bump(inout c, 5) < 10 { break; }",
            ),
            (
                "else_if_cond",
                "if false { return 1; } else if 0 <= bump(inout c, 5) < 10 { return 0; }",
            ),
            (
                "short_circuit_and",
                "let ok: bool = (c == 0) && 0 <= bump(inout c, 5) < 10; if !ok { return 1; }",
            ),
        ]
        for tag, body in cases:
            with self.subTest(tag=tag):
                source = f"""\
module chained_cmp_nonhoist_{tag};

fn bump(inout c: i64, v: i64) -> i64 {{
    c += 1;
    return v;
}}

fn main() -> i32 {{
    var c: i64 = 0;
    {body}
    return 0;
}}
"""
                proc = self.check_fmx(f"chained_cmp_nonhoist_{tag}", source)
                self.assertNotEqual(proc.returncode, 0, f"expected failure for {tag}")
                combined = proc.stdout + proc.stderr
                self.assertIn("E3001", combined)


if __name__ == "__main__":
    unittest.main()
