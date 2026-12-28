#!/usr/bin/env python3
"""Behavior contracts for the retired legacy `in` parameter mode."""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class InParamModeRetiredTests(Stage1TestCase):
    work_prefix = "fmx_in_param_retired_"
    detect_c_std = True

    def _assert_rejected_with_help(self, name: str, source: str) -> None:
        res = self.check_fmx(name, source)
        output = res.stdout + res.stderr
        self.assertNotEqual(res.returncode, 0, f"[{name}] expected non-zero check exit:\n{output}")
        self.assertIn("E1005", output, f"[{name}] expected legacy-syntax diagnostic:\n{output}")
        self.assertIn("help:", output, f"[{name}] expected actionable help:\n{output}")
        self.assertIn("in", output, f"[{name}] expected `in` mention:\n{output}")

    def test_in_parameter_declaration_rejected(self) -> None:
        self._assert_rejected_with_help(
            "in_param_declaration",
            """module in_param_declaration;
fn f(in x: i64) -> i64 { return x; }
fn main() -> i32 { return 0; }
""",
        )

    def test_using_in_binding_rejected(self) -> None:
        self._assert_rejected_with_help(
            "in_using_binding",
            """module in_using_binding;
struct Ctx { v: i64 }
fn g() -> i64 using (in c: Ctx) { return c.v; }
fn main() -> i32 { return 0; }
""",
        )

    def test_in_call_site_marker_rejected(self) -> None:
        self._assert_rejected_with_help(
            "in_call_site",
            """module in_call_site;
fn f(x: i64) -> i64 { return x; }
fn main() -> i32 {
    let v: i64 = 1;
    let y: i64 = f(in v);
    return 0;
}
""",
        )

    def test_for_in_loop_remains_supported(self) -> None:
        self.check_emit_compile_run(
            "for_in_loop_ok",
            """module for_in_loop_ok;
fn main() -> i32 {
    var sum: i64 = 0;
    for i in 0..4 {
        sum += i;
    }
    if sum == 6 { return 0; }
    return 1;
}
""",
        )


if __name__ == "__main__":
    unittest.main()
