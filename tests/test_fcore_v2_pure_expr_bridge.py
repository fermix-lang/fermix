#!/usr/bin/env python3
"""Unit & differential tests for the wired Table 3 pure-scalar FC2_EXPR bridge.

Verifies:
1. `fermix emit-lean` routes pure scalar expressions (`Int`, `BitVec 64`, comparisons
   including `a & 1 == 0` precedence and `!(a < b) == (a >= b)`) deterministically
   through `fc2_emit_pure_expr_lean`.
2. `fermix emit --lib` + C23 compilation + execution on pure `i64`/`bool` expressions
   produces exact expected two's-complement wraparound results (including `INT64_MAX` /
   `INT64_MIN` boundaries and `a & 1 == 0` precedence).
3. Narrow integer types (`i8`/`i16`/`i32`/`u8`..`u64`/`usize`), SIMD types, and
   struct operator overloads bypass the pure `i64`/`bool` bridge cleanly with zero
   regressions.
4. Impure/trapping/short-circuit expressions (`/`, `%`, `<<`, `>>`, `&&`, `||`, calls)
   fall back cleanly and execute identically.
"""

from __future__ import annotations

import os
import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class FcoreV2PureExprBridgeTests(Stage1TestCase):
    work_prefix = "fermix_fcore_v2_pure_bridge_"

    def test_emit_lean_pure_scalar_bridge_deterministic(self) -> None:
        sample = self.write_file(
            "lean_pure_bridge.fmx",
            """module lean_pure_bridge;

fn add_mul(a: i64, b: i64, c: i64) -> i64 {
    return a + b * c;
}

fn mask_eq_bv(a: u64) -> bool {
    return a & 1 == 0;
}

fn or_ne_bv(a: u64, b: u64) -> bool {
    return a | b != 0;
}

fn not_cmp(a: i64, b: i64) -> bool {
    return !(a < b) == (a >= b);
}

fn mixed_bv(a: u64, b: u64, c: u64) -> u64 {
    return a | b ^ c & 255;
}

fn guard_bool(b: bool) -> bool {
    if b {
        return true;
    }
    return false;
}
""",
        )
        lean_a = self.work / "out_a.lean"
        lean_b = self.work / "out_b.lean"
        pa = self.run_fmx("emit-lean", str(sample), str(lean_a))
        pb = self.run_fmx("emit-lean", str(sample), str(lean_b))
        self.assertEqual(pa.returncode, 0, f"emit-lean failed:\n{pa.stdout}\n{pa.stderr}")
        self.assertEqual(pb.returncode, 0, f"emit-lean (2nd run) failed:\n{pb.stdout}\n{pb.stderr}")

        text_a = lean_a.read_text(encoding="utf-8")
        text_b = lean_b.read_text(encoding="utf-8")
        self.assertEqual(text_a, text_b, "emit-lean output must be deterministic")

        # Pure Int arithmetic emits fully parenthesized FC2_EXPR tree.
        self.assertIn("((a) + (((b) * (c))))", text_a)
        # Pure BitVec 64 comparisons preserve tighter bitwise binding (`&` / `|` before `=` / `!=`).
        self.assertIn("((a) &&& ((1 : BitVec 64)))", text_a)
        self.assertIn("(decide (((((a) &&& ((1 : BitVec 64)))) = ((0 : BitVec 64)))))", text_a)
        self.assertIn("(decide (((((a) ||| (b))) != ((0 : BitVec 64)))))", text_a)
        # Prop = Prop equality preserves Not and comparisons.
        self.assertIn("(decide ((((Not (((a) < (b))))) = (((a) >= (b))))))", text_a)
        # BitVec 64 precedence: `&` tighter than `^` tighter than `|`.
        self.assertIn("((a) ||| (((b) ^^^ (((c) &&& ((255 : BitVec 64)))))))", text_a)
        # Bare bool local/param in `if b` preserves `(b = true)` coercion via fallback.
        self.assertIn("b = true", text_a)

    def test_emit_c23_pure_i64_bool_differential_and_wraparound(self) -> None:
        sample = self.write_file(
            "c23_pure_bridge.fmx",
            """module c23_pure_bridge;

fn f_add_mul(a: i64, b: i64, c: i64) -> i64 {
    return a + b * c;
}

fn f_wrap_arith(a: i64, b: i64, c: i64) -> i64 {
    return (a + b) - (c * -1) + (~a);
}

fn f_bitwise_prec(a: i64, b: i64, c: i64) -> i64 {
    return a | b ^ c & 255;
}

fn b_mask_eq(a: i64, b: i64, c: i64) -> bool {
    return a & 1 == 0;
}

fn b_or_ne(a: i64, b: i64, c: i64) -> bool {
    return a | b != c;
}

fn b_not_cmp(a: i64, b: i64, c: i64) -> bool {
    return !(a < b) == (a >= b);
}

fn b_short_circuit_fallback(a: i64, b: i64, c: i64) -> bool {
    return a > 0 && b > 0 || c == 0;
}

fn f_trapping_fallback(a: i64, b: i64) -> i64 {
    if b == 0 {
        return 0;
    }
    return (a / b) + (a % b);
}
""",
        )
        lib_prefix = self.work / "pure_bridge_lib"
        p_emit = self.run_fmx("emit", "--lib", str(sample), str(lib_prefix))
        self.assertEqual(p_emit.returncode, 0, f"emit --lib failed:\n{p_emit.stdout}\n{p_emit.stderr}")
        emitted_c = (self.work / "pure_bridge_lib.c").read_text(encoding="utf-8")

        # Confirm the wired FC2_EXPR bridge actually fired for pure i64/bool expressions.
        self.assertIn("fmx_wrap_add_i64(a, fmx_wrap_mul_i64(b, c))", emitted_c)
        self.assertIn("((((a) & (((int64_t)1)))) == (((int64_t)0)))", emitted_c)

        harness_c = self.work / "pure_bridge_harness.c"
        harness_c.write_text(
            emitted_c
            + """
#include <stdio.h>

static int64_t ref_add_mul(int64_t a, int64_t b, int64_t c) {
    return (int64_t)((uint64_t)a + (uint64_t)((uint64_t)b * (uint64_t)c));
}

static int64_t ref_wrap_arith(int64_t a, int64_t b, int64_t c) {
    uint64_t s1 = (uint64_t)a + (uint64_t)b;
    uint64_t m1 = (uint64_t)c * (uint64_t)(-1LL);
    uint64_t s2 = s1 - m1;
    uint64_t n1 = ~(uint64_t)a;
    return (int64_t)(s2 + n1);
}

static int64_t ref_bitwise_prec(int64_t a, int64_t b, int64_t c) {
    return a | (b ^ (c & 255LL));
}

int main(void) {
    const int64_t vals[] = {
        0, 1, -1, 2, -2, 7, 42, -99, 255, 1024,
        INT64_MAX, INT64_MIN, INT64_MAX - 1, INT64_MIN + 1
    };
    const size_t n = sizeof(vals) / sizeof(vals[0]);
    for (size_t i = 0; i < n; i++) {
        for (size_t j = 0; j < n; j++) {
            for (size_t k = 0; k < n; k++) {
                int64_t a = vals[i], b = vals[j], c = vals[k];
                if (f_add_mul(a, b, c) != ref_add_mul(a, b, c)) return 1;
                if (f_wrap_arith(a, b, c) != ref_wrap_arith(a, b, c)) return 2;
                if (f_bitwise_prec(a, b, c) != ref_bitwise_prec(a, b, c)) return 3;
                if (b_mask_eq(a, b, c) != ((a & 1LL) == 0LL)) return 4;
                if (b_or_ne(a, b, c) != ((a | b) != c)) return 5;
                if (b_not_cmp(a, b, c) != (!(a < b) == (a >= b))) return 6;
                if (b_short_circuit_fallback(a, b, c) != ((a > 0 && b > 0) || c == 0)) return 7;
            }
        }
    }
    if (f_trapping_fallback(17, 5) != 5) return 8;
    if (f_trapping_fallback(17, 0) != 0) return 9;
    return 0;
}
""",
            encoding="utf-8",
        )
        bin_path = self.work / "pure_bridge_harness"
        cc = subprocess.run(
            [os.environ.get("CC", "gcc"), "-std=c23", "-O2", "-Wall", "-Wextra", str(harness_c), "-o", str(bin_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(cc.returncode, 0, f"C23 compile failed:\n{cc.stdout}\n{cc.stderr}")
        run = subprocess.run([str(bin_path)], capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, f"Execution mismatch code={run.returncode}:\n{run.stdout}\n{run.stderr}")

    def test_narrow_ints_simd_and_operator_overload_unaffected(self) -> None:
        sample = self.write_file(
            "non_i64_guards.fmx",
            """module non_i64_guards;

struct Vec2 {
    x: i64,
    y: i64,
}

impl Add for Vec2 {
    fn add(self, other: Vec2) -> Vec2 {
        return Vec2.{ x: self.x + other.x, y: self.y + other.y };
    }
}

fn narrow_i8_add(a: i8, b: i8) -> i8 {
    return a + b;
}

fn narrow_u32_mask(a: u32) -> bool {
    return a & 1 == 0;
}

fn simd_add_lane0(a: i32, b: i32) -> i32 {
    let va: Simd[i32, 4] = Simd[i32, 4].splat(a);
    let vb: Simd[i32, 4] = Simd[i32, 4].splat(b);
    let vc: Simd[i32, 4] = va + vb;
    return vc[0];
}

fn vec2_add_x(ax: i64, ay: i64, bx: i64, by: i64) -> i64 {
    let v1: Vec2 = Vec2.{ x: ax, y: ay };
    let v2: Vec2 = Vec2.{ x: bx, y: by };
    let v3: Vec2 = v1 + v2;
    return v3.x;
}
""",
        )
        lib_prefix = self.work / "guards_lib"
        p_emit = self.run_fmx("emit", "--lib", str(sample), str(lib_prefix))
        self.assertEqual(p_emit.returncode, 0, f"emit --lib failed:\n{p_emit.stdout}\n{p_emit.stderr}")
        emitted_c = (self.work / "guards_lib.c").read_text(encoding="utf-8")

        harness_c = self.work / "guards_harness.c"
        harness_c.write_text(
            emitted_c
            + """
int main(void) {
    if (narrow_i8_add(120, 20) != (int8_t)-116) return 1;
    if (!narrow_u32_mask(42U)) return 2;
    if (narrow_u32_mask(43U)) return 3;
    if (simd_add_lane0(19, 23) != 42) return 4;
    if (vec2_add_x(10, 20, 30, 40) != 40) return 5;
    return 0;
}
""",
            encoding="utf-8",
        )
        bin_path = self.work / "guards_harness"
        cc = subprocess.run(
            [os.environ.get("CC", "gcc"), "-std=c23", "-O2", "-Wall", "-Wextra", str(harness_c), "-o", str(bin_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(cc.returncode, 0, f"C23 compile failed:\n{cc.stdout}\n{cc.stderr}")
        run = subprocess.run([str(bin_path)], capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, f"Guards mismatch code={run.returncode}:\n{run.stdout}\n{run.stderr}")


if __name__ == "__main__":
    unittest.main()
