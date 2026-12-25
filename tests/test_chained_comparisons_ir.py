"""Contract tests for native chained comparison lowering in the Stage-1 compiler."""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class ChainedComparisonIRTests(Stage1TestCase):
    work_prefix = "fermix_chained_cmp_ir_"
    def test_ascending_and_descending_chains_with_eq_ne_combinations(self) -> None:
        source = """\
module chained_cmp_ir_basic;

fn main() -> i32 {
    let a: i64 = 1;
    let b: i64 = 2;
    let c: i64 = 2;
    let d: i64 = 5;

    if !(a < b < d) { return 1; }
    if !(a < b <= c < d) { return 2; }
    if !(d > c >= b > a) { return 3; }
    if d > c > b > a { return 4; }

    // Equality/inequality remain left-associative and compose explicitly with chains.
    if !((a < b < d) == true) { return 5; }
    if !((a < c < b) == false) { return 6; }
    if !((a < b <= c) != (d < c < a)) { return 7; }
    if !((true == true) == true) { return 8; }
    if (true == false) != false { return 9; }

    return 0;
}
"""
        self.check_emit_compile_run("chained_cmp_ir_basic", source)

    def test_short_circuit_and_single_eval_middle_operand(self) -> None:
        source = """\
module chained_cmp_ir_eval;

fn trace(inout log: i64, tag: i64, val: i64) -> i64 {
    log = log * 10 + tag;
    return val;
}

fn bump(inout calls: i64, val: i64) -> i64 {
    calls += 1;
    return val;
}

fn main() -> i32 {
    var calls: i64 = 0;

    // Middle operand evaluated exactly once on true path.
    let ok1: bool = 0 <= bump(inout calls, 5) < 10;
    if !ok1 || calls != 1 { return 1; }

    // Middle operand evaluated exactly once when second comparison fails.
    let ok2: bool = 0 <= bump(inout calls, 12) < 10;
    if ok2 || calls != 2 { return 2; }

    // Short-circuit: third operand (tag 3) must NOT execute when first comparison fails.
    var log1: i64 = 0;
    let sc1: bool = 10 <= trace(inout log1, 1, 5) < trace(inout log1, 2, 20) <= trace(inout log1, 3, 30);
    if sc1 || log1 != 1 { return 3; }

    // Short-circuit: third operand (tag 3) must NOT execute when second comparison fails.
    var log2: i64 = 0;
    let sc2: bool = 0 <= trace(inout log2, 1, 5) < trace(inout log2, 2, 3) <= trace(inout log2, 3, 30);
    if sc2 || log2 != 12 { return 4; }

    // Full true path evaluates each operand once in left-to-right order.
    var log3: i64 = 0;
    let sc3: bool = 0 <= trace(inout log3, 1, 3) < trace(inout log3, 2, 7) <= trace(inout log3, 3, 10);
    if !sc3 || log3 != 123 { return 5; }

    return 0;
}
"""
        self.check_emit_compile_run("chained_cmp_ir_eval", source)


if __name__ == "__main__":
    unittest.main()
