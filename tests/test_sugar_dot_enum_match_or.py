#!/usr/bin/env python3
"""Tests for Wave 1 enum & match ergonomics:
1. Inferred dot-enum selectors (`.Variant`, `.Variant(x)`, `.Variant.{ ... }`)
   in match arms, return, typed let/var, assignment, function arg, and
   comparison with a known enum; LL(2) distinct from `.{`; deterministic E1006
   when expected enum type cannot be inferred.
2. `match` or-patterns (`A | B`) for unit enum variants and integer literals,
   preserving E3005 exhaustiveness checking.
"""

from __future__ import annotations

import os
import shutil
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run

REPO_ROOT = Path(__file__).resolve().parent.parent


def _resolve_cc() -> str:
    for candidate in ("/home/spark/tools/gcc15/bin/gcc", "gcc", "cc"):
        if Path(candidate).is_file():
            return candidate
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("No C23 compiler found")


class SugarDotEnumMatchOrTests(Stage1TestCase):
    work_prefix = "fermix_dot_enum_match_or_"

    def _compile_asan_and_run(self, name: str, source: str, expected_rc: int = 0) -> None:
        fmx_path = self.write_file(f"{name}.fmx", source)
        chk = _run([str(self.stage1), "check", str(fmx_path)])
        self.assertEqual(chk.returncode, 0, f"{name} check failed:\n{chk.stdout}\n{chk.stderr}")

        work = Path(self.work_dir.name)
        c_path = work / f"{name}.c"
        emit = _run([str(self.stage1), str(fmx_path), str(c_path)])
        self.assertEqual(emit.returncode, 0, f"{name} emit failed:\n{emit.stdout}\n{emit.stderr}")

        bin_path = work / name
        cc = _resolve_cc()
        comp = _run([
            cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror",
            "-fsanitize=address,undefined",
            "-I", str(REPO_ROOT / "runtime"),
            str(c_path),
            str(REPO_ROOT / "runtime" / "fermix_std.c"),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o", str(bin_path),
        ])
        self.assertEqual(comp.returncode, 0, f"{name} gcc failed:\n{comp.stdout}\n{comp.stderr}")

        run = _run([str(bin_path)])
        self.assertEqual(run.returncode, expected_rc, f"{name} run rc={run.returncode} != {expected_rc}\n{run.stdout}\n{run.stderr}")

    def test_dot_enum_unit_contexts_and_or_patterns(self) -> None:
        source = """\
module dot_enum_unit;

enum Color {
    Red,
    Green,
    Blue,
}

struct Point {
    x: i32,
    y: i32,
}

fn pick(flag: i32) -> Color {
    if flag > 0 {
        return .Red;
    }
    return if flag == 0 { .Green } else { .Blue };
}

fn score(c: Color) -> i32 {
    return match c {
        .Red => 10,
        .Green | .Blue => 20,
    };
}

fn score_qualified_or(c: Color) -> i32 {
    return match c {
        Color.Red | Color.Blue => 3,
        Color.Green => 7,
    };
}

fn is_warm(c: Color) -> bool {
    return c == .Red || .Green == c;
}

fn main() -> i32 {
    let c1: Color = .Red;
    var c2: Color = .Green;
    c2 = .Blue;

    // LL(2) check: `.{` struct literal remains distinct from `.Variant`
    let p: Point = Point.{ x: 3, y: 4 };
    if p.x + p.y != 7 { return 1; }

    if score(c1) != 10 { return 2; }
    if score(c2) != 20 { return 3; }
    if score(.Green) != 20 { return 4; }
    if score(pick(1)) != 10 { return 5; }
    if score(pick(0)) != 20 { return 6; }
    if score(pick(-1)) != 20 { return 7; }

    if score_qualified_or(.Red) != 3 { return 8; }
    if score_qualified_or(.Blue) != 3 { return 9; }
    if score_qualified_or(.Green) != 7 { return 10; }

    if !is_warm(.Red) || !is_warm(.Green) || is_warm(.Blue) { return 11; }
    if c1 != .Red || .Blue != c2 { return 12; }

    return 0;
}
"""
        self._compile_asan_and_run("dot_enum_unit", source, expected_rc=0)

    def test_dot_enum_payload_and_struct_variant_selectors(self) -> None:
        source = """\
module dot_enum_payload;

enum Event {
    Empty,
    Num(i32),
    Pair { a: i32, b: i32 },
}

fn make_num(v: i32) -> Event {
    return .Num(v);
}

fn make_pair(x: i32, y: i32) -> Event {
    return .Pair.{ a: x, b: y };
}

fn eval_event(e: Event) -> i32 {
    return match e {
        .Empty => 0,
        .Num(x) => x,
        .Pair { a, b } => a + b,
    };
}

fn main() -> i32 {
    let e0: Event = .Empty;
    let e1: Event = make_num(19);
    let e2: Event = make_pair(11, 12);

    if eval_event(e0) != 0 { return 1; }
    if eval_event(e1) != 19 { return 2; }
    if eval_event(e2) != 23 { return 3; }
    if eval_event(.Num(42)) != 42 { return 4; }
    if eval_event(.Pair.{ a: 5, b: 6 }) != 11 { return 5; }
    return 0;
}
"""
        self._compile_asan_and_run("dot_enum_payload", source, expected_rc=0)

    def test_match_or_patterns_integers_and_wildcard(self) -> None:
        source = """\
module match_or_ints;

fn classify(n: i32) -> i32 {
    return match n {
        -2 | -1 => 10,
        0 => 20,
        1 | 2 | 3 => 30,
        _ => 40,
    };
}

fn main() -> i32 {
    if classify(-2) != 10 { return 1; }
    if classify(-1) != 10 { return 2; }
    if classify(0) != 20 { return 3; }
    if classify(1) != 30 { return 4; }
    if classify(2) != 30 { return 5; }
    if classify(3) != 30 { return 6; }
    if classify(99) != 40 { return 7; }
    return 0;
}
"""
        self._compile_asan_and_run("match_or_ints", source, expected_rc=0)

    def test_dot_enum_unknown_type_rejected_e1006(self) -> None:
        cases = [
            (
                "untyped_let.fmx",
                "module u1;\nenum Color { Red, Blue }\nfn main() -> i32 { let c = .Red; return 0; }\n",
            ),
            (
                "unknown_fn_arg.fmx",
                "module u2;\nenum Color { Red, Blue }\nfn f(x: i32) -> i32 { return x; }\nfn main() -> i32 { return f(.Red); }\n",
            ),
            (
                "ambiguous_cmp.fmx",
                "module u3;\nenum Color { Red, Blue }\nfn main() -> i32 { if .Red == .Blue { return 1; } return 0; }\n",
            ),
        ]
        for fname, source in cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, source)
                chk = _run([str(self.stage1), "check", str(p)])
                self.assertNotEqual(chk.returncode, 0, f"{fname} should fail check")
                self.assertIn("E1006", chk.stdout + chk.stderr, f"{fname} output: {chk.stdout}{chk.stderr}")

    def test_match_or_pattern_non_exhaustive_rejected_e3005(self) -> None:
        cases = [
            (
                "missing_qualified.fmx",
                """\
module m1;
enum Color { Red, Green, Blue }
fn f(c: Color) -> i32 {
    return match c {
        Color.Red | Color.Green => 1,
    };
}
fn main() -> i32 { return f(Color.Red); }
""",
            ),
            (
                "missing_dot_enum.fmx",
                """\
module m2;
enum Color { Red, Green, Blue }
fn f(c: Color) -> i32 {
    return match c {
        .Red | .Green => 1,
    };
}
fn main() -> i32 { return f(.Red); }
""",
            ),
        ]
        for fname, source in cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, source)
                chk = _run([str(self.stage1), "check", str(p)])
                self.assertNotEqual(chk.returncode, 0, f"{fname} should fail check")
                self.assertIn("E3005", chk.stdout + chk.stderr, f"{fname} output: {chk.stdout}{chk.stderr}")


if __name__ == "__main__":
    unittest.main()
