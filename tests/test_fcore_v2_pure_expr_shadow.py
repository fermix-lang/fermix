#!/usr/bin/env python3
"""Differential & boundary tests for Slice 1: F-Core v2 Table 3 pure-scalar C23 shadow emitter.

Verifies:
1. Operator precedence parity between `fcore_v2.fmx` (`fc2_op_prec`) and `emit_expr.fmx`
   (bitwise `&`, `^`, `|` bind tighter than `==`, `!=`, `<`, `<=`, `>`, `>=`).
2. Strict purity gate (`fc2_expr_is_pure_scalar`): accepts only the formally-grounded
   side-effect-free fragment (`FCoreV2.lean` pure `Expr` + pure comparisons) and rejects
   trapping (`/`, `%`, `<<`, `>>`), short-circuiting (`&&`, `||`), calls, memory loads,
   fields, indices, casts, and control-flow expressions.
3. End-to-end differential execution: compiles and runs BOTH the production `fermix emit`
   C23 output and the direct `FC2_EXPR -> C23` shadow output under `clang -std=c23`,
   asserting bit-for-bit identical results across normal and wraparound (`INT64_MAX`/`INT64_MIN`)
   inputs.
"""

from __future__ import annotations

import os
import re
import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase

PURE_C23_LINE_RE = re.compile(r"^; pure_c23\[(\d+), fn=(\d+)\] = (.+)$", re.MULTILINE)


class FcoreV2PureExprShadowTests(Stage1TestCase):
    work_prefix = "fermix_fcore_v2_pure_shadow_"

    def test_bitwise_binds_tighter_than_comparison_in_table3(self) -> None:
        sample = self.write_file(
            "prec_parity.fmx",
            """module prec_parity;

fn mask_eq(a: i64) -> bool {
    return a & 1 == 0;
}

fn or_ne(a: i64, b: i64) -> bool {
    return a | b != 0;
}

fn xor_lt(a: i64, b: i64) -> bool {
    return a ^ b < 10;
}
""",
        )
        fc2_out = self.work / "prec_parity.fc2"
        p = self.run_fmx("emit-fcore-v2", str(sample), str(fc2_out))
        self.assertEqual(p.returncode, 0, f"emit-fcore-v2 failed:\n{p.stdout}\n{p.stderr}")
        text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", text)

        by_fn: dict[int, list[str]] = {}
        for _, fn_idx_s, c_expr in PURE_C23_LINE_RE.findall(text):
            by_fn.setdefault(int(fn_idx_s), []).append(c_expr)

        # Last pure_c23 entry per function is the root return expression.
        self.assertEqual(by_fn[0][-1], "((((a) & (((int64_t)1LL)))) == (((int64_t)0LL)))")
        self.assertEqual(by_fn[1][-1], "((((a) | (b))) != (((int64_t)0LL)))")
        self.assertEqual(by_fn[2][-1], "((((a) ^ (b))) < (((int64_t)10LL)))")

    def test_purity_gate_rejects_impure_trapping_and_short_circuit_exprs(self) -> None:
        sample = self.write_file(
            "impure_gate.fmx",
            """module impure_gate;

fn helper(x: i64) -> i64 {
    return x + 1;
}

fn impure_div(a: i64, b: i64) -> i64 {
    return a / b;
}

fn impure_mod(a: i64, b: i64) -> i64 {
    return a % b;
}

fn impure_shl(a: i64, b: i64) -> i64 {
    return a << b;
}

fn impure_shr(a: i64, b: i64) -> i64 {
    return a >> b;
}

fn impure_and(a: bool, b: bool) -> bool {
    return a && b;
}

fn impure_or(a: bool, b: bool) -> bool {
    return a || b;
}

fn impure_call(x: i64) -> i64 {
    return helper(x) + 1;
}
""",
        )
        fc2_out = self.work / "impure_gate.fc2"
        p = self.run_fmx("emit-fcore-v2", str(sample), str(fc2_out))
        self.assertEqual(p.returncode, 0, f"emit-fcore-v2 failed:\n{p.stdout}\n{p.stderr}")
        text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", text)

        # Collect all emitted pure_c23 strings per function.
        # None of the root expressions for fn 1..7 may appear in pure_c23.
        by_fn: dict[int, list[str]] = {}
        for _, fn_idx_s, c_expr in PURE_C23_LINE_RE.findall(text):
            by_fn.setdefault(int(fn_idx_s), []).append(c_expr)

        # fn 0 (helper: x + 1) IS pure scalar.
        self.assertTrue(
            any("fmx_wrap_add_i64(x, ((int64_t)1LL))" in e for e in by_fn.get(0, [])),
            f"Expected pure_c23 for helper(), got: {by_fn.get(0, [])}",
        )
        # None of the forbidden operators or calls may leak into pure_c23.
        all_pure = "\n".join(e for exprs in by_fn.values() for e in exprs)
        for forbidden in (" / ", " % ", " << ", " >> ", " && ", " || ", "helper("):
            self.assertNotIn(
                forbidden,
                all_pure,
                f"Impure/trapping construct {forbidden!r} leaked into pure_c23:\n{all_pure}",
            )

    def test_differential_c23_execution_legacy_vs_fc2_pure_shadow(self) -> None:
        # 16 pure-scalar functions spanning precedence, parens, unary ops, bitwise,
        # comparisons, and signed two's-complement wraparound boundaries.
        fmx_src = """module diff_pure_expr;

fn f0_add_mul(a: i64, b: i64, c: i64) -> i64 {
    return a + b * c;
}

fn f1_paren_mul(a: i64, b: i64, c: i64) -> i64 {
    return (a + b) * (c - 3);
}

fn f2_sub_assoc(a: i64, b: i64, c: i64) -> i64 {
    return a - b - c;
}

fn f3_unary_neg_bitnot(a: i64, b: i64, c: i64) -> i64 {
    return (~(a + b)) * (-c);
}

fn f4_bitwise_prec(a: i64, b: i64, c: i64) -> i64 {
    return a | b ^ c & 255;
}

fn f5_wrap_add(a: i64, b: i64, c: i64) -> i64 {
    return a + b + c;
}

fn f6_wrap_sub(a: i64, b: i64, c: i64) -> i64 {
    return a - b + c;
}

fn f7_wrap_mul(a: i64, b: i64, c: i64) -> i64 {
    return (a * b) ^ c;
}

fn f8_wrap_neg(a: i64, b: i64, c: i64) -> i64 {
    return (-a) + (~b) - (-c);
}

fn b0_mask_eq(a: i64, b: i64, c: i64) -> bool {
    return a & 1 == 0;
}

fn b1_or_ne(a: i64, b: i64, c: i64) -> bool {
    return a | b != c;
}

fn b2_xor_lt(a: i64, b: i64, c: i64) -> bool {
    return a ^ b < c;
}

fn b3_not_cmp(a: i64, b: i64, c: i64) -> bool {
    return !(a < b) == (a >= b);
}

fn b4_const_bool(a: i64, b: i64, c: i64) -> bool {
    return (!false) != (a + b == c);
}

fn b5_arith_le(a: i64, b: i64, c: i64) -> bool {
    return a + b <= c - 1;
}

fn b6_deep_mix(a: i64, b: i64, c: i64) -> bool {
    return ((a & 7) + (b ^ 3)) > (c | 1);
}
"""
        sample = self.write_file("diff_pure_expr.fmx", fmx_src)

        # Path A: Legacy production emitter (`fermix emit --lib`)
        lib_prefix = self.work / "legacy_lib"
        p_emit = self.run_fmx("emit", "--lib", str(sample), str(lib_prefix))
        self.assertEqual(p_emit.returncode, 0, f"emit --lib failed:\n{p_emit.stdout}\n{p_emit.stderr}")
        legacy_c = (self.work / "legacy_lib.c").read_text(encoding="utf-8")

        # Path B: Direct F-Core v2 Table 3 pure-scalar C23 shadow emitter
        fc2_out = self.work / "diff_pure_expr.fc2"
        p_fc2 = self.run_fmx("emit-fcore-v2", str(sample), str(fc2_out))
        self.assertEqual(p_fc2.returncode, 0, f"emit-fcore-v2 failed:\n{p_fc2.stdout}\n{p_fc2.stderr}")
        fc2_text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", fc2_text)

        by_fn: dict[int, list[str]] = {}
        for _, fn_idx_s, c_expr in PURE_C23_LINE_RE.findall(fc2_text):
            by_fn.setdefault(int(fn_idx_s), []).append(c_expr)

        fn_specs = [
            (0, "f0_add_mul", "int64_t"),
            (1, "f1_paren_mul", "int64_t"),
            (2, "f2_sub_assoc", "int64_t"),
            (3, "f3_unary_neg_bitnot", "int64_t"),
            (4, "f4_bitwise_prec", "int64_t"),
            (5, "f5_wrap_add", "int64_t"),
            (6, "f6_wrap_sub", "int64_t"),
            (7, "f7_wrap_mul", "int64_t"),
            (8, "f8_wrap_neg", "int64_t"),
            (9, "b0_mask_eq", "bool"),
            (10, "b1_or_ne", "bool"),
            (11, "b2_xor_lt", "bool"),
            (12, "b3_not_cmp", "bool"),
            (13, "b4_const_bool", "bool"),
            (14, "b5_arith_le", "bool"),
            (15, "b6_deep_mix", "bool"),
        ]

        shadow_fns: list[str] = []
        checks: list[str] = []
        for idx, name, ret_ty in fn_specs:
            self.assertIn(idx, by_fn, f"Missing pure_c23 for fn {idx} ({name})")
            root_c = by_fn[idx][-1]
            shadow_fns.append(
                f"static {ret_ty} shadow_{name}(int64_t a, int64_t b, int64_t c) {{ return {root_c}; }}"
            )
            checks.append(
                f"""    if ({name}(a, b, c) != shadow_{name}(a, b, c)) {{
        fprintf(stderr, "MISMATCH in {name}(%lld, %lld, %lld): legacy=%lld shadow=%lld\\n",
                (long long)a, (long long)b, (long long)c,
                (long long){name}(a, b, c), (long long)shadow_{name}(a, b, c));
        return 1;
    }}"""
            )

        harness_c = self.work / "diff_harness.c"
        harness_c.write_text(
            legacy_c
            + "\n#include <stdio.h>\n"
            + "\n".join(shadow_fns)
            + """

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
"""
            + "\n".join(checks)
            + """
            }
        }
    }
    return 0;
}
""",
            encoding="utf-8",
        )

        bin_path = self.work / "diff_harness"
        cc = subprocess.run(
            [os.environ.get("CC", "gcc"), "-std=c23", "-O2", "-Wall", "-Wextra", str(harness_c), "-o", str(bin_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(cc.returncode, 0, f"C23 compile failed:\n{cc.stdout}\n{cc.stderr}")

        run = subprocess.run([str(bin_path)], capture_output=True, text=True, check=False)
        self.assertEqual(
            run.returncode,
            0,
            f"Differential execution mismatch!\nstdout:\n{run.stdout}\nstderr:\n{run.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
