"""Regression tests for Phase 1 F-Core v2 pattern & intrinsic extensions.

Covers:
1. Literal entries inside tuple enum payloads (`E.Pair(10, y)`, `E.Pair(-5, y)`, `E.Flag(true)`).
2. LL(2) dotted enum struct variant patterns (`E.Rect.{ w, h }`, `E.Rect.{ w: rw, .. }`) in `@matches`.
3. `match` exhaustiveness & codegen with mixed literal/binding payloads.
4. Turbofish `@intrinsic.[T](...)` expressions (`@sat_add.[u8]`) parsed cleanly by F-Core v2.
"""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

from tests._stage1_harness import Stage1TestCase


class FcoreV2P1PatternsIntrinsicsTests(Stage1TestCase):
    work_prefix = "fermix_p1_pat_intr_"
    need_stage1 = True
    detect_c_std = True

    def test_matches_literal_payloads_and_dotted_enum_struct(self) -> None:
        src = """module p1_pat_test;

enum Ev {
    Pair(i64, i64),
    Flag(bool),
    Rect { w: i64, h: i64 },
}

fn check_pair(e: Ev) -> i64 {
    if @matches(e, Ev.Pair(10, _)) {
        return 1;
    }
    if @matches(e, Ev.Pair(-5, _)) {
        return 2;
    }
    if @matches(e, Ev.Flag(true)) {
        return 3;
    }
    if @matches(e, Ev.Flag(false)) {
        return 4;
    }
    if @matches(e, Ev.Rect.{ w, h }) {
        return 5;
    }
    return 0;
}

fn check_match_payload(e: Ev) -> i64 {
    return match e {
        Ev.Pair(10, y) => 100 + y,
        Ev.Pair(-5, y) => 200 + y,
        Ev.Pair(x, y) => x + y,
        Ev.Flag(true) => 300,
        Ev.Flag(false) => 400,
        Ev.Rect { w, h } => w * h,
    };
}

fn main() -> i32 {
    if check_pair(Ev.Pair(10, 7)) != 1 { return 1; }
    if check_pair(Ev.Pair(-5, 3)) != 2 { return 2; }
    if check_pair(Ev.Pair(2, 3)) != 0 { return 3; }
    if check_pair(Ev.Flag(true)) != 3 { return 4; }
    if check_pair(Ev.Flag(false)) != 4 { return 5; }
    if check_pair(Ev.Rect.{ w: 3, h: 4 }) != 5 { return 6; }

    if check_match_payload(Ev.Pair(10, 7)) != 107 { return 11; }
    if check_match_payload(Ev.Pair(-5, 3)) != 203 { return 12; }
    if check_match_payload(Ev.Pair(2, 3)) != 5 { return 13; }
    if check_match_payload(Ev.Flag(true)) != 300 { return 14; }
    if check_match_payload(Ev.Flag(false)) != 400 { return 15; }
    if check_match_payload(Ev.Rect.{ w: 3, h: 4 }) != 12 { return 16; }

    let s: u8 = @sat_add.[u8](250, 20);
    if s != 255 { return 21; }
    return 0;
}
"""
        self.check_emit_compile_run("p1_pat_test", src, expected_rc=0)


if __name__ == "__main__":
    unittest.main()
