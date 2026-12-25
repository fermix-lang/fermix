#!/usr/bin/env python3
"""End-to-end Stage-1 tests for Wave 4B pure-frontend loader.fmx desugars (Issue #598):
1. Single-expression function bodies (`fn name(...) -> R => expr;`)
2. Inclusive `for` range loops (`for i in a..=b { ... }`) — overflow-safe, single-eval, break/continue
3. Boolean pattern predicate (`@matches(expr, pat)`)
4. Slice omitted bounds (`buf[..n]`, `buf[n..]`, `buf[..]`)
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


class Wave4BFrontendErgonomicsTests(Stage1TestCase):
    work_prefix = "fermix_wave4b_"

    def test_single_expr_fn_top_level_and_impl_methods(self) -> None:
        source = """\
module single_expr_fn;

struct Point {
    x: i64,
    y: i64,
}

impl Point {
    fn sum(in self) -> i64 => self.x + self.y;
    pub fn scale(in self, k: i64) -> Point => Point.{ x: self.x * k, y: self.y * k };
    fn bump(inout self, d: i64) => self.x += d;
}

fn add(a: i64, b: i64) -> i64 => a + b;
pub fn double(x: i64) -> i64 => x * 2;
fn unit_ret(inout v: i64) -> unit => v += 10;
fn paren_unit_ret(inout v: i64) -> () => v += 5;

fn classify(n: i64) -> i64 => match n {
    0 => 100,
    1 | 2 => 200,
    _ => 300,
};

fn main() -> i32 {
    if add(3, 4) != 7 { return 1; }
    if double(21) != 42 { return 2; }

    var p = Point.{ x: 3, y: 4 };
    if p.sum() != 7 { return 3; }
    let q = p.scale(2);
    if q.x != 6 || q.y != 8 { return 4; }
    p.inout.bump(10);
    if p.x != 13 { return 5; }

    var v: i64 = 0;
    unit_ret(inout v);
    if v != 10 { return 6; }
    paren_unit_ret(inout v);
    if v != 15 { return 7; }

    if classify(0) != 100 || classify(2) != 200 || classify(9) != 300 { return 8; }

    // Ensure closure syntax with => is untouched.
    let inc = fn(x: i64) -> i64 => x + 1;
    if inc(41) != 42 { return 9; }

    return 0;
}
"""
        self.check_emit_compile_run("single_expr_fn", source, expected_rc=0)

    def test_single_expr_fn_generics_and_clauses(self) -> None:
        source = """\
module single_expr_fn_generic;

fn id[T](x: T) -> T => x;

fn main() -> i32 {
    if id.[i64](99) != 99 { return 1; }
    if id.[bool](true) != true { return 2; }
    return 0;
}
"""
        self.check_emit_compile_run("single_expr_fn_generic", source, expected_rc=0)

    def test_inclusive_for_u8_max_no_overflow(self) -> None:
        source = """\
module for_inc_u8;

fn main() -> i32 {
    var count: i64 = 0;
    var sum: i64 = 0;
    for i in 0u8..=255u8 {
        count += 1;
        sum += i as i64;
    }
    if count != 256 { return 1; }
    if sum != 32640 { return 2; }
    return 0;
}
"""
        self.check_emit_compile_run("for_inc_u8", source, expected_rc=0)

    def test_inclusive_for_empty_single_continue_break_single_eval_nested(self) -> None:
        source = """\
module for_inc_semantics;

fn bump(inout n: i64, ret: i64) -> i64 {
    n += 1;
    return ret;
}

fn main() -> i32 {
    // Empty range: start > end => 0 iterations
    var empty_hits: i64 = 0;
    for i in 5..=2 {
        empty_hits += 1 + i;
    }
    if empty_hits != 0 { return 1; }

    // Single-element range: start == end => 1 iteration
    var single_sum: i64 = 0;
    for i in 7..=7 {
        single_sum += i;
    }
    if single_sum != 7 { return 2; }

    // continue must still advance loop counter (and terminate at end)
    var odd_sum: i64 = 0;
    for i in 0..=10 {
        if i % 2 == 0 {
            continue;
        }
        odd_sum += i;
    }
    if odd_sum != 25 { return 3; }

    // break must exit immediately
    var last: i64 = -1;
    for i in 0..=100 {
        if i == 5 {
            last = i;
            break;
        }
    }
    if last != 5 { return 4; }

    // start and end expressions evaluated exactly once
    var eval_lo: i64 = 0;
    var eval_hi: i64 = 0;
    var total: i64 = 0;
    for i in bump(inout eval_lo, 1)..=bump(inout eval_hi, 4) {
        total += i;
    }
    if eval_lo != 1 || eval_hi != 1 || total != 10 { return 5; }

    // Nested inclusive loops with continue in inner loop
    var pairs: i64 = 0;
    for a in 0u8..=3u8 {
        for b in 0u8..=3u8 {
            if b == a {
                continue;
            }
            pairs += 1;
        }
    }
    if pairs != 12 { return 6; }

    // Negative signed range
    var neg_sum: i64 = 0;
    for i in -3..=2 {
        neg_sum += i;
    }
    if neg_sum != -3 { return 7; }

    return 0;
}
"""
        self.check_emit_compile_run("for_inc_semantics", source, expected_rc=0)

    def test_matches_predicate_patterns(self) -> None:
        source = """\
module matches_pred;

enum Color {
    Red,
    Green,
    Blue,
    Custom(i64),
}

struct Point {
    x: i64,
    y: i64,
}

fn main() -> i32 {
    // Literals and OR patterns
    let x: i64 = 2;
    if !@matches(x, 2) { return 1; }
    if @matches(x, 3) { return 2; }
    if !@matches(x, 1 | 2 | 3) { return 3; }
    if @matches(x, 4 | 5) { return 4; }

    // Range pattern
    let c: u8 = '5';
    if !@matches(c, '0'..='9') { return 5; }
    if @matches(c, 'a'..='z') { return 6; }

    // Enum variants (qualified and shorthand)
    let col = Color.Green;
    if !@matches(col, Color.Green) { return 7; }
    if @matches(col, Color.Red) { return 8; }
    let cust = Color.Custom(42);
    if !@matches(cust, Color.Custom(v) if v == 42) { return 9; }
    if @matches(cust, Color.Custom(v) if v > 100) { return 10; }

    // Struct pattern with rest
    let p = Point.{ x: 1, y: 9 };
    if !@matches(p, Point.{ x: 1, .. }) { return 11; }
    if @matches(p, Point.{ x: 2, .. }) { return 12; }

    // Nested @matches
    if !@matches(@matches(x, 1 | 2), true) { return 13; }

    return 0;
}
"""
        self.check_emit_compile_run("matches_pred", source, expected_rc=0)

    def test_matches_wrong_arity_rejected_e1005(self) -> None:
        source = """\
module matches_bad_arity;

fn main() -> i32 {
    let x: i64 = 1;
    if @matches(x) { return 1; }
    return 0;
}
"""
        src = self.work / "matches_bad_arity.fmx"
        out_c = self.work / "matches_bad_arity.c"
        src.write_text(source, encoding="utf-8")
        proc = _run([str(self.fermix1), "emit", str(src), str(out_c)], cwd=self.work)
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        self.assertNotEqual(proc.returncode, 0, msg=combined)
        self.assertIn("E1005", combined)

    def test_slice_omitted_bounds_array_and_slice(self) -> None:
        source = """\
module slice_omitted_bounds;

fn sum_slice(s: [u8]) -> i64 {
    var total: i64 = 0;
    for b in s {
        total += b as i64;
    }
    return total;
}

struct Pair {
    a: i64,
    b: i64,
}

fn main() -> i32 {
    let arr: [u8; 5] = [10u8, 20u8, 30u8, 40u8, 50u8];
    if sum_slice(arr[..3]) != 60 { return 1; }
    if sum_slice(arr[2..]) != 120 { return 2; }
    if sum_slice(arr[..]) != 150 { return 3; }

    let s: [u8] = arr[..];
    if sum_slice(s[..2]) != 30 { return 4; }
    if sum_slice(s[3..]) != 90 { return 5; }
    if sum_slice(s[..]) != 150 { return 6; }

    // Ensure array literal, repeat literal, and struct rest are untouched.
    let rep: [u8; 4] = [7u8; 4];
    if sum_slice(rep[..]) != 28 { return 7; }
    let base = Pair.{ a: 1, b: 2 };
    let upd = Pair.{ ..base, a: 9 };
    if upd.a != 9 || upd.b != 2 { return 8; }

    return 0;
}
"""
        self.check_emit_compile_run("slice_omitted_bounds", source, expected_rc=0)


if __name__ == "__main__":
    unittest.main()
