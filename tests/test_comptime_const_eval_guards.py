"""Compile-time const evaluation guard tests for Stage-1 checker and F-Core v2.

Verifies that `fermix check` structurally rejects:
1. Division and modulo by zero in top-level and local `const` declarations.
2. Signed 64-bit division and modulo overflow (`i64::MIN / -1`, `i64::MIN % -1`).
3. Direct and mutual cyclic `const` dependencies.
While preserving valid `const` expressions, `i64::MIN` itself, and struct/array constants.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, run_cmd


class TestComptimeConstEvalGuards(Stage1TestCase):
    work_prefix = "fmx_const_eval_guards_"
    detect_c_std = True

    def _checker_bin(self) -> Path:
        for env_key in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
            env_bin = os.environ.get(env_key)
            if env_bin and Path(env_bin).is_file():
                return Path(env_bin)
        return self.stage1

    def _check_src(self, name: str, src: str):
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(src, encoding="utf-8")
        return run_cmd([str(self._checker_bin()), "check", str(fmx)])

    def test_top_level_div_by_zero_rejected(self) -> None:
        src = """\
const BAD: i64 = 10 / 0;
fn main() -> i32 {
    return BAD as i32;
}
"""
        res = self._check_src("top_div_zero", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("zero", combined.lower())

    def test_top_level_mod_by_zero_rejected(self) -> None:
        src = """\
const BAD: i64 = 10 % 0;
fn main() -> i32 {
    return BAD as i32;
}
"""
        res = self._check_src("top_mod_zero", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("zero", combined.lower())

    def test_top_level_folded_div_by_zero_rejected(self) -> None:
        src = """\
const BAD: i64 = 10 / (3 - 3);
fn main() -> i32 {
    return BAD as i32;
}
"""
        res = self._check_src("top_folded_div_zero", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("zero", combined.lower())

    def test_top_level_i64_min_div_neg_one_rejected(self) -> None:
        src = """\
const MIN_I64: i64 = -9223372036854775807 - 1;
const OVERFLOW: i64 = MIN_I64 / -1;
fn main() -> i32 {
    return OVERFLOW as i32;
}
"""
        res = self._check_src("top_min_div_neg1", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("overflow", combined.lower())

    def test_top_level_i64_min_mod_neg_one_rejected(self) -> None:
        src = """\
const MIN_I64: i64 = -9223372036854775807 - 1;
const OVERFLOW: i64 = MIN_I64 % -1;
fn main() -> i32 {
    return OVERFLOW as i32;
}
"""
        res = self._check_src("top_min_mod_neg1", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("overflow", combined.lower())

    def test_mutual_cyclic_const_rejected(self) -> None:
        src = """\
const A: i64 = B + 1;
const B: i64 = A + 1;
fn main() -> i32 {
    return A as i32;
}
"""
        res = self._check_src("mutual_cycle", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("cyclic", combined.lower())

    def test_self_cyclic_const_rejected(self) -> None:
        src = """\
const SELF: i64 = SELF + 1;
fn main() -> i32 {
    return SELF as i32;
}
"""
        res = self._check_src("self_cycle", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("cyclic", combined.lower())

    def test_three_node_cyclic_const_rejected(self) -> None:
        src = """\
const A: i64 = B;
const B: i64 = C;
const C: i64 = A;
fn main() -> i32 {
    return A as i32;
}
"""
        res = self._check_src("three_cycle", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("cyclic", combined.lower())

    def test_local_const_div_by_zero_rejected(self) -> None:
        src = """\
fn f() -> i64 {
    const BAD: i64 = 10 / 0;
    return BAD;
}
fn main() -> i32 {
    return f() as i32;
}
"""
        res = self._check_src("local_div_zero", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("zero", combined.lower())

    def test_local_const_i64_min_div_neg_one_rejected(self) -> None:
        src = """\
fn f() -> i64 {
    const MIN_I64: i64 = -9223372036854775807 - 1;
    const BAD: i64 = MIN_I64 / -1;
    return BAD;
}
fn main() -> i32 {
    return f() as i32;
}
"""
        res = self._check_src("local_min_div_neg1", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("E0401", combined)
        self.assertIn("overflow", combined.lower())

    def test_valid_consts_and_i64_min_accepted(self) -> None:
        src = """\
struct Point {
    x: i64,
    y: i64,
}

const MIN_I64: i64 = -9223372036854775807 - 1;
const HALF_MIN: i64 = MIN_I64 / 2;
const BASE: i64 = 10;
const DOUBLE: i64 = BASE * 2;
const REM: i64 = DOUBLE % 3;
const PT: Point = Point.{ x: 1, y: 2 };
const ARR: [i64; 3] = [1, 2, 3];

fn main() -> i32 {
    let _h: i64 = HALF_MIN;
    let _r: i64 = REM + PT.x + ARR[0];
    return 0;
}
"""
        res = self._check_src("valid_consts", src)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
