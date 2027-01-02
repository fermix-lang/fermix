"""End-to-end Stage-1 contract tests for pure math operator overloading and SIMD ergonomics."""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class Stage1OperatorOverloadAndSimdErgonomicsTests(Stage1TestCase):
    work_prefix = "fmx_op_simd_ergonomics_"

    def _check_emit_compile_run(self, name: str, source: str) -> str:
        c_text, _ = self.check_emit_compile_run(name, source)
        return c_text

    def _expect_check_error(self, name: str, source: str, expected_code: str) -> None:
        chk = self.check_fmx(name, source)
        combined = chk.stdout + "\n" + chk.stderr
        self.assertNotEqual(chk.returncode, 0, f"[{name}] expected check failure, got 0")
        self.assertIn(expected_code, combined, f"[{name}] expected {expected_code} in:\n{combined}")

    def test_pure_math_operator_overloading_inherent_impl(self) -> None:
        src = """
struct Vec2 {
    x: i64,
    y: i64,
}

impl Vec2 {
    fn add(self: Vec2, rhs: Vec2) -> Vec2 {
        return Vec2.{ x: self.x + rhs.x, y: self.y + rhs.y };
    }

    fn sub(self: Vec2, rhs: Vec2) -> Vec2 {
        return Vec2.{ x: self.x - rhs.x, y: self.y - rhs.y };
    }

    fn mul(self: Vec2, rhs: Vec2) -> Vec2 {
        return Vec2.{ x: self.x * rhs.x, y: self.y * rhs.y };
    }

    fn neg(self: Vec2) -> Vec2 {
        return Vec2.{ x: -self.x, y: -self.y };
    }

    fn eq(self: Vec2, rhs: Vec2) -> bool {
        return self.x == rhs.x && self.y == rhs.y;
    }
}

fn main() -> i32 {
    let a: Vec2 = Vec2.{ x: 3, y: 4 };
    let b: Vec2 = Vec2.{ x: 1, y: 2 };
    let s: Vec2 = a + b;
    let d: Vec2 = a - b;
    let p: Vec2 = a * b;
    let n: Vec2 = -b;
    let expected: Vec2 = Vec2.{ x: 4, y: 6 };
    if !(s == expected) { return 1; }
    if d.x != 2 || d.y != 2 { return 2; }
    if p.x != 3 || p.y != 8 { return 3; }
    if n.x != -1 || n.y != -2 { return 4; }
    return 0;
}
"""
        self._check_emit_compile_run("op_overload_inherent", src)

    def test_pure_math_operator_overloading_trait_symbol(self) -> None:
        src = """
trait Add {
    fn +(self: Self, rhs: Self) -> Self;
}

struct Complex {
    re: i64,
    im: i64,
}

impl Add for Complex {
    fn +(self: Complex, rhs: Complex) -> Complex {
        return Complex.{ re: self.re + rhs.re, im: self.im + rhs.im };
    }
}

fn main() -> i32 {
    let a: Complex = Complex.{ re: 5, im: -2 };
    let b: Complex = Complex.{ re: 7, im: 9 };
    let c: Complex = a + b;
    if c.re != 12 || c.im != 7 { return 1; }
    return 0;
}
"""
        self._check_emit_compile_run("op_overload_trait_symbol", src)

    def test_operator_overload_negative_purity_and_resilient_guards(self) -> None:
        impure_using = """
struct V { x: i64 }
impl V {
    fn add(self: V, rhs: V) -> V using (FFI) {
        return V.{ x: self.x + rhs.x };
    }
}
fn main() -> i32 { return 0; }
"""
        self._expect_check_error("op_neg_using", impure_using, "E1006")

        inout_param = """
struct V { x: i64 }
impl V {
    fn add(inout self: V, rhs: V) -> V {
        return V.{ x: self.x + rhs.x };
    }
}
fn main() -> i32 { return 0; }
"""
        self._expect_check_error("op_neg_inout", inout_param, "E1006")

        resilient_target = """
resilient struct R { x: i64 }
impl R {
    fn add(self: R, rhs: R) -> R {
        return R.{ x: self.x + rhs.x };
    }
}
fn main() -> i32 { return 0; }
"""
        self._expect_check_error("op_neg_resilient", resilient_target, "E1006")

        asm_in_body = """
struct V { x: i64 }
impl V {
    fn add(self: V, rhs: V) -> V {
        @asm("nop");
        return V.{ x: self.x + rhs.x };
    }
}
fn main() -> i32 { return 0; }
"""
        self._expect_check_error("op_neg_asm", asm_in_body, "E1006")

        for_in_body = """
struct V { x: i64 }
impl V {
    fn add(self: V, rhs: V) -> V {
        for i in 0..1 {
            raw(Mem) {
                let p: *i64 = @ptr_of(self.x);
                let _v: i64 = *p;
            }
        }
        return V.{ x: self.x + rhs.x };
    }
}
fn main() -> i32 { return 0; }
"""
        self._expect_check_error("op_neg_for_raw_mem", for_in_body, "E1006")

        errdefer_in_body = """
struct V { x: i64 }
impl V {
    fn add(self: V, rhs: V) -> V {
        errdefer {
            raw(Mem) {
                let p: *i64 = @ptr_of(self.x);
                let _v: i64 = *p;
            }
        }
        return V.{ x: self.x + rhs.x };
    }
}
fn main() -> i32 { return 0; }
"""
        self._expect_check_error("op_neg_errdefer_raw_mem", errdefer_in_body, "E1006")

    def test_simd_reduce_add_and_scalar_broadcast_mul(self) -> None:
        src = """
fn main() -> i32 {
    let vi: Simd[i64, 5] = Simd[i64, 5].{ 1, 2, 3, 4, 5 };
    let scaled_i: Simd[i64, 5] = vi * 3;
    let sum_i: i64 = scaled_i.reduce_add();
    if sum_i != 45 { return 1; }

    let vf: Simd[f32, 5] = Simd[f32, 5].splat(2.0);
    let gain: f32 = 1.5;
    let scaled_f: Simd[f32, 5] = vf * gain;
    let sum_f: f32 = scaled_f.reduce_add();
    if sum_f < 14.9 || sum_f > 15.1 { return 2; }
    return 0;
}
"""
        self._check_emit_compile_run("simd_reduce_add_broadcast", src)

    def test_simd_32b_avx_vs_avx2_macro_split(self) -> None:
        src = """
fn main() -> i32 {
    let a_f: Simd[f32, 8] = Simd[f32, 8].splat(1.0);
    let b_f: Simd[f32, 8] = Simd[f32, 8].splat(2.0);
    let c_f: Simd[f32, 8] = a_f + b_f;
    if c_f.reduce_add() < 23.9 || c_f.reduce_add() > 24.1 { return 1; }

    let a_i: Simd[i32, 8] = Simd[i32, 8].splat(3);
    let b_i: Simd[i32, 8] = Simd[i32, 8].splat(4);
    let c_i: Simd[i32, 8] = a_i + b_i;
    if c_i.reduce_add() != 56 { return 2; }
    return 0;
}
"""
        c_text = self._check_emit_compile_run("simd_32b_avx_split", src)
        self.assertIn("#if defined(__AVX__)", c_text)
        self.assertIn("#if defined(__AVX2__)", c_text)


if __name__ == "__main__":
    unittest.main()
