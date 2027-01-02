"""End-to-end regression tests for Stage-1 C23 codegen stress-test fixes."""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class CodegenStressFixesTests(Stage1TestCase):
    work_prefix = "fmx_codegen_stress_"

    def test_tail_match_and_return_match_fallible_and_plain(self) -> None:
        src = """
module m;

enum Op {
    Add(i64),
    Mul(i64),
}

enum E {
    Zero,
}

fn apply_op_tail_fallible(acc: i64, op: Op) -> i64 ! E {
    match op {
        Op.Add(v) => acc + v,
        Op.Mul(v) if v == 0 => fail E.Zero,
        Op.Mul(v) => acc * v,
    }
}

fn apply_op_ret_fallible(acc: i64, op: Op) -> i64 ! E {
    return match op {
        Op.Add(v) => acc + v,
        Op.Mul(v) if v == 0 => fail E.Zero,
        Op.Mul(v) => acc * v,
    };
}

fn apply_op_tail_plain(acc: i64, op: Op) -> i64 {
    match op {
        Op.Add(v) => acc + v,
        Op.Mul(v) if v == 0 => 0,
        Op.Mul(v) => acc * v,
    }
}

fn main() -> i32 {
    let r1: i64 = apply_op_tail_fallible(10, Op.Add(5)) catch e => { -1 };
    if r1 != 15 { return 1; }
    let r2: i64 = apply_op_tail_fallible(10, Op.Mul(3)) catch e => { -1 };
    if r2 != 30 { return 2; }
    let r3: i64 = apply_op_tail_fallible(10, Op.Mul(0)) catch e => { -99 };
    if r3 != -99 { return 3; }
    let r4: i64 = apply_op_ret_fallible(7, Op.Add(8)) catch e => { -1 };
    if r4 != 15 { return 4; }
    let r5: i64 = apply_op_tail_plain(6, Op.Mul(7));
    if r5 != 42 { return 5; }
    let r6: i64 = apply_op_tail_plain(6, Op.Mul(0));
    if r6 != 0 { return 6; }
    return 0;
}
"""
        self.check_emit_compile_run("tail_match_fallible_plain", src)

    def test_same_scope_let_shadowing(self) -> None:
        src = """
module m;

fn main() -> i32 {
    let x = 10;
    let y: i64 = 20;
    let z = x + y;
    let x = z * 2;
    if x != 60 { return 1; }
    let x = x + 5;
    if x != 65 { return 2; }
    let x: bool = true;
    if !x { return 3; }
    return 0;
}
"""
        self.check_emit_compile_run("same_scope_shadowing", src)

    def test_block_form_catch_match_arms(self) -> None:
        src = """
module m;

enum E {
    DivZero,
    Neg,
}

fn safe_div(a: i64, b: i64) -> i64 ! E {
    if b == 0 { fail E.DivZero; }
    if a < 0 { fail E.Neg; }
    return a / b;
}

fn tail_catch(a: i64, b: i64) -> i64 {
    let flag: bool = true;
    match flag {
        true => {
            safe_div(a, b) catch {
                E.DivZero => -1,
                _ => -2,
            }
        },
        false => 0,
    }
}

fn main() -> i32 {
    let r1: i64 = safe_div(18, 3) catch { _ => 0, };
    if r1 != 6 { return 1; }
    let r2: i64 = safe_div(18, 0) catch { E.DivZero => 77, _ => 0, };
    if r2 != 77 { return 2; }
    let r3: i64 = safe_div(-1, 2) catch { E.DivZero => 1, _ => 88, };
    if r3 != 88 { return 3; }
    if tail_catch(20, 4) != 5 { return 4; }
    if tail_catch(20, 0) != -1 { return 5; }
    return 0;
}
"""
        self.check_emit_compile_run("catch_block_match_arms", src)

    def test_mutable_slice_var_param(self) -> None:
        src = """
module m;

fn bump(inout xs: Slice[var i64]) {
    if xs.len > 0 {
        xs[0] = xs[0] + 1;
    }
}

fn main() -> i32 {
    var arr: [i64; 3] = [41, 2, 3];
    bump(inout arr[..]);
    if arr[0] != 42 { return 1; }
    return 0;
}
"""
        c_text, _ = self.check_emit_compile_run("slice_var_param", src)
        self.assertNotIn("var * FMX_RESTRICT", c_text)

    def test_impl_self_colon_self_substitution(self) -> None:
        src = """
module m;

interface Measurable {
    fn score(self: Self) -> i64;
}

struct Task {
    weight: i64,
}

impl Measurable for Task {
    fn score(self: Self) -> i64 {
        return self.weight * 2;
    }
}

fn eval_score(item: dyn Measurable) -> i64 {
    return item.score();
}

fn main() -> i32 {
    let t = Task.{ weight: 21 };
    if eval_score(t) == 42 {
        return 0;
    }
    return 1;
}
"""
        c_text, _ = self.check_emit_compile_run("impl_self_colon_self", src)
        self.assertNotIn("Self self", c_text)


if __name__ == "__main__":
    unittest.main()
