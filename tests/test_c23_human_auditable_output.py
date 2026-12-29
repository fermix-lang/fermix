"""Regression tests for Phase 2.5 Human-Auditable C23 output cleanup."""

from __future__ import annotations

import re
import unittest

from tests._stage1_harness import Stage1TestCase


class C23HumanAuditableOutputTests(Stage1TestCase):
    work_prefix = "fermix_p25_clean_c23_"
    need_stage1 = True
    detect_c_std = True

    def test_clean_shortcircuit_neg_lit_match_and_print(self) -> None:
        src = """module clean_c23;

enum Kind {
    A(i64),
    B,
}

fn logic_and(a: bool, b: bool) -> bool {
    return a && b;
}

fn logic_or(a: bool, b: bool) -> bool {
    return a || b;
}

fn neg_lit() -> i64 {
    return -99;
}

fn classify(k: Kind) -> i64 {
    return match k {
        Kind.A(x) => x + 1,
        Kind.B => -1,
    };
}

fn main() -> i32 using (IO) {
    if !logic_and(true, true) || logic_and(true, false) { return 1; }
    if !logic_or(false, true) || logic_or(false, false) { return 2; }
    if neg_lit() != -99 { return 3; }
    if classify(Kind.A(41)) != 42 { return 4; }
    if classify(Kind.B) != -1 { return 5; }
    @print_kv("ans", 42);
    @print(7);
    return 0;
}
"""
        c_text, run_res = self.check_emit_compile_run(
            "clean_c23", src, expected_rc=0
        )
        self.assertEqual(run_res.stdout.replace("\r\n", "\n"), "ans = 42\n7\n")
        # 1. No nested ternary bool noise
        self.assertNotIn(") ? ((bool)(!!(", c_text)
        self.assertNotIn(") ? true : ((bool)(!!(", c_text)
        # 2. Safe negative literal folded directly (not fmx_wrap_neg_i64((int64_t)99))
        self.assertNotIn("fmx_wrap_neg_i64((int64_t)99)", c_text)
        # 3. No dead FMX_UNREACHABLE(); immediately after return in switch/match arms
        self.assertIsNone(
            re.search(r"return\s+[^;]+;\s*\n\s*FMX_UNREACHABLE\(\);", c_text),
            f"Found dead FMX_UNREACHABLE() after return:\n{c_text}",
        )
        # 4. @print / @print_kv call sites use FMX_PRINT / FMX_PRINT_KV macros
        self.assertIn('FMX_PRINT_KV("ans", 42)', c_text)
        self.assertIn("FMX_PRINT(7)", c_text)
        main_body = c_text.split("int main(", 1)[1]
        self.assertNotIn("_Generic(", main_body)


if __name__ == "__main__":
    unittest.main()
