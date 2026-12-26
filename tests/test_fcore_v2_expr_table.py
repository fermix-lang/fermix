#!/usr/bin/env python3
"""Contract tests for Expr IR Wave 1A: expanded F-Core v2 Table 3 (FC2_EXPR_* 1..25)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import REPO_ROOT as ROOT, Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT as ROOT, Stage1TestCase

FCORE_V2_PATH = ROOT / "bootstrap" / "stage1" / "src" / "fcore_v2.fmx"

EXPECTED_OPCODES: dict[str, int] = {
    "FC2_EXPR_CONST_INT": 1,
    "FC2_EXPR_CONST_BOOL": 2,
    "FC2_EXPR_IDENT": 3,
    "FC2_EXPR_UNOP": 4,
    "FC2_EXPR_BINOP": 5,
    "FC2_EXPR_CALL": 6,
    "FC2_EXPR_LOAD_REF": 7,
    "FC2_EXPR_CPU_HAS": 8,
    "FC2_EXPR_SIMD_CTOR": 9,
    "FC2_EXPR_CONST_STR": 10,
    "FC2_EXPR_CONST_FLOAT": 11,
    "FC2_EXPR_CONST_CHAR": 12,
    "FC2_EXPR_FIELD": 13,
    "FC2_EXPR_INDEX": 14,
    "FC2_EXPR_SLICE": 15,
    "FC2_EXPR_CAST": 16,
    "FC2_EXPR_STRUCT_LIT": 17,
    "FC2_EXPR_ARRAY_LIT": 18,
    "FC2_EXPR_IF_EXPR": 19,
    "FC2_EXPR_MATCH_EXPR": 20,
    "FC2_EXPR_TRY": 21,
    "FC2_EXPR_CATCH": 22,
    "FC2_EXPR_METHOD_CALL": 23,
    "FC2_EXPR_CLOSURE": 24,
    "FC2_EXPR_AWAIT": 25,
}


class FcoreV2ExprIrWave1ATests(Stage1TestCase):
    work_prefix = "fermix_fcore_v2_expr_wave1a_"

    def test_table3_opcodes_1_to_25_defined_and_stable(self) -> None:
        src = FCORE_V2_PATH.read_text(encoding="utf-8")
        for name, expected_id in EXPECTED_OPCODES.items():
            pat = re.compile(rf"^const {name}: i64 = (\d+);", re.MULTILINE)
            m = pat.search(src)
            self.assertIsNotNone(m, f"Missing Table 3 opcode constant: {name}")
            self.assertEqual(
                int(m.group(1)),
                expected_id,
                f"Opcode {name} changed ID: got {m.group(1)}, expected {expected_id}",
            )

    def test_emit_fcore_v2_wave1a_exprs_verify_and_deterministic(self) -> None:
        sample = self.write_file(
            "wave1a_exprs.fmx",
            """module wave1a_exprs;

struct Pair {
    a: i64,
    b: i64,
}

fn demo(x: i64, xs: [i64]) -> i64 where requires(xs.len >= 4) {
    let s: i64 = xs[1..3].len as i64;
    let p: Pair = Pair.{ a: 1, b: 2 };
    let v: i64 = if x > 0 { p.a } else { p.b };
    let y: i64 = match v {
        1 => 10,
        _ => 20,
    };
    let arr: [i64; 2] = [1, 2];
    let msg: str = "hi";
    let f: f64 = 1.5;
    let z: i64 = fallible(x) catch |e| 0;
    let w: i64 = fallible(x)?;
    let r: i64 = p.sum(1, 2);
    let cl: i64 = |n| n + 1;
    let aw: i64 = await x;
    return s + y + z + w + r + cl + aw + arr[0];
}
""",
        )
        out_a = self.work / "wave1a_a.fc2"
        out_b = self.work / "wave1a_b.fc2"
        p1 = self.run_fmx("emit-fcore-v2", str(sample), str(out_a))
        self.assertEqual(p1.returncode, 0, f"emit-fcore-v2 failed:\n{p1.stdout}\n{p1.stderr}")
        p2 = self.run_fmx("emit-fcore-v2", str(sample), str(out_b))
        self.assertEqual(p2.returncode, 0, f"second emit-fcore-v2 failed:\n{p2.stdout}\n{p2.stderr}")

        text_a = out_a.read_text(encoding="utf-8")
        text_b = out_b.read_text(encoding="utf-8")
        self.assertEqual(text_a, text_b, "emit-fcore-v2 output is not deterministic")
        self.assertIn("; verifier: ok", text_a)
        for token in (
            "Slice(",
            "Cast(",
            "StructLit(Pair, fields=2)",
            "IfExpr(",
            "CORE_LET[mut] y = const_i64(0)",
            "CORE_BRANCH expr(_fmx_match_0 == 1)",
            "ArrayLit(count=2)",
            "ConstStr(",
            "ConstFloat(1.5)",
            "Catch(",
            "err=e)",
            "Try(",
            "MethodCall(",
            "Closure(params=1,",
            "Await(",
        ):
            self.assertIn(token, text_a, f"Missing expected Table 3 dump node {token!r} in:\n{text_a}")
        self.assertNotIn("MatchExpr(", text_a)


if __name__ == "__main__":
    unittest.main()
