#!/usr/bin/env python3
"""End-to-end Stage-2 tests for:
1. `match` range patterns (`0..10`, `'a'..='z'`, `-10..=-1`) including
   or-patterns, `if` guards, boundary semantics, and negative checks
   (inverted/empty ranges, missing wildcard, non-literal bound, bool scrutinee).
2. Struct destructuring in `let` bindings (`let Point.{ x, y } = p;`,
   `let Point.{ x: px, .. } = p;`, `let .{ x, y } = p;`), including nested
   struct patterns, single evaluation, local type registration, `let ... else`
   compatibility, and negative irrefutability / unknown-field checks.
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
    for candidate in ("/home/spark/tools/gcc16/bin/gcc", "/home/spark/tools/gcc15/bin/gcc", "gcc", "cc"):
        if Path(candidate).is_file():
            return candidate
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("No C23 compiler found")


class SugarMatchRangeStructLetTests(Stage1TestCase):
    work_prefix = "fermix_sugar_range_struct_let_"

    def _compile_asan_and_run(
        self,
        name: str,
        source: str,
        expected_rc: int = 0,
        expect_stdout: str | None = None,
    ) -> str:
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
        self.assertEqual(
            run.returncode,
            expected_rc,
            f"{name} run rc={run.returncode} != {expected_rc}\n{run.stdout}\n{run.stderr}",
        )
        if expect_stdout is not None:
            self.assertEqual(run.stdout, expect_stdout)
        return c_path.read_text(encoding="utf-8")

    def _check_fails_with(self, name: str, source: str, *expected_substrings: str) -> str:
        fmx_path = self.write_file(f"{name}.fmx", source)
        chk = _run([str(self.stage1), "check", str(fmx_path)])
        self.assertNotEqual(
            chk.returncode,
            0,
            f"{name} expected check failure, got rc=0:\n{chk.stdout}\n{chk.stderr}",
        )
        combined = f"{chk.stdout}\n{chk.stderr}"
        for sub in expected_substrings:
            self.assertIn(
                sub,
                combined,
                f"{name} missing {sub!r} in diagnostics:\n{combined}",
            )
        return combined

    # ------------------------------------------------------------------
    # Feature 1: match range patterns
    # ------------------------------------------------------------------

    def test_match_range_int_bounds_and_negative(self) -> None:
        source = """\
module match_range_int;

fn bucket(x: i32) -> i32 {
    return match x {
        -100..-10 => 1,
        -10..=-1 => 2,
        0..10 => 3,
        10..=20 => 4,
        21..=21 => 5,
        _ => 9,
    };
}

fn main() -> i32 using (IO) {
    var ok: bool = true;
    ok = ok && bucket(-100) == 1;
    ok = ok && bucket(-11) == 1;
    ok = ok && bucket(-10) == 2;
    ok = ok && bucket(-1) == 2;
    ok = ok && bucket(0) == 3;
    ok = ok && bucket(9) == 3;
    ok = ok && bucket(10) == 4;
    ok = ok && bucket(20) == 4;
    ok = ok && bucket(21) == 5;
    ok = ok && bucket(22) == 9;
    ok = ok && bucket(-101) == 9;
    if ok {
        @print("ok");
        return 0;
    }
    return 1;
}
"""
        c_code = self._compile_asan_and_run("match_range_int", source, expect_stdout="ok\n")
        self.assertIn("(__fmx_match >= 0) && (__fmx_match < 10)", c_code)
        self.assertIn("(__fmx_match >= 10) && (__fmx_match <= 20)", c_code)
        self.assertIn("(__fmx_match >= -10) && (__fmx_match <= -1)", c_code)

    def test_match_range_char_literals(self) -> None:
        source = """\
module match_range_char;

fn classify_char(c: i32) -> i32 {
    return match c {
        '0'..='9' => 1,
        'a'..='z' => 2,
        'A'..'G' => 3,
        'G'..='Z' => 4,
        '_' => 5,
        _ => 0,
    };
}

fn main() -> i32 {
    if classify_char('0') != 1 { return 1; }
    if classify_char('9') != 1 { return 2; }
    if classify_char('a') != 2 { return 3; }
    if classify_char('z') != 2 { return 4; }
    if classify_char('A') != 3 { return 5; }
    if classify_char('F') != 3 { return 6; }
    if classify_char('G') != 4 { return 7; }
    if classify_char('Z') != 4 { return 8; }
    if classify_char('_') != 5 { return 9; }
    if classify_char('!') != 0 { return 10; }
    return 0;
}
"""
        self._compile_asan_and_run("match_range_char", source)

    def test_match_range_or_and_guard(self) -> None:
        source = """\
module match_range_or_guard;

fn score(x: i32) -> i32 {
    let tag: i32 = match x {
        0..10 | 20..=30 if x % 2 == 0 => 100,
        0..10 | 20..=30 => 10,
        40 | 50..55 => 20,
        _ => -1,
    };
    return tag;
}

fn main() -> i32 {
    if score(4) != 100 { return 1; }
    if score(5) != 10 { return 2; }
    if score(20) != 100 { return 3; }
    if score(29) != 10 { return 4; }
    if score(30) != 100 { return 5; }
    if score(10) != -1 { return 6; }
    if score(15) != -1 { return 7; }
    if score(40) != 20 { return 8; }
    if score(54) != 20 { return 9; }
    if score(55) != -1 { return 10; }
    return 0;
}
"""
        self._compile_asan_and_run("match_range_or_guard", source)

    def test_match_range_rejects_inverted_inclusive(self) -> None:
        source = """\
module bad_range_inv_inc;
fn f(x: i32) -> i32 {
    return match x {
        10..=5 => 1,
        _ => 0,
    };
}
fn main() -> i32 { return f(7); }
"""
        self._check_fails_with("bad_range_inv_inc", source, "E1006", "inverted inclusive range")

    def test_match_range_rejects_empty_exclusive(self) -> None:
        source = """\
module bad_range_empty_exc;
fn f(x: i32) -> i32 {
    return match x {
        5..5 => 1,
        _ => 0,
    };
}
fn main() -> i32 { return f(5); }
"""
        self._check_fails_with("bad_range_empty_exc", source, "E1006", "empty or inverted exclusive range")

    def test_match_range_rejects_inverted_exclusive(self) -> None:
        source = """\
module bad_range_inv_exc;
fn f(x: i32) -> i32 {
    return match x {
        -1..-5 => 1,
        _ => 0,
    };
}
fn main() -> i32 { return f(-3); }
"""
        self._check_fails_with("bad_range_inv_exc", source, "E1006", "empty or inverted exclusive range")

    def test_match_range_rejects_non_exhaustive(self) -> None:
        source = """\
module bad_range_non_exh;
fn f(x: i32) -> i32 {
    return match x {
        0..10 => 1,
        10..=20 => 2,
    };
}
fn main() -> i32 { return f(5); }
"""
        self._check_fails_with("bad_range_non_exh", source, "E3005")

    def test_match_range_rejects_bool_scrutinee(self) -> None:
        source = """\
module bad_range_bool;
fn f(b: bool) -> i32 {
    return match b {
        0..2 => 1,
        _ => 0,
    };
}
fn main() -> i32 { return f(true); }
"""
        self._check_fails_with("bad_range_bool", source, "E1006", "integer or char scrutinee")

    def test_match_range_rejects_non_literal_upper_bound(self) -> None:
        source = """\
module bad_range_non_lit;
fn f(x: i32, hi: i32) -> i32 {
    return match x {
        0..hi => 1,
        _ => 0,
    };
}
fn main() -> i32 { return f(1, 5); }
"""
        self._check_fails_with("bad_range_non_lit", source, "E1006", "upper bound")

    # ------------------------------------------------------------------
    # Feature 2: struct destructuring in let bindings
    # ------------------------------------------------------------------

    def test_struct_let_named_rename_rest_and_inferred(self) -> None:
        source = """\
module struct_let_pos;

struct Point {
    x: i32,
    y: i32,
}

struct Line {
    start: Point,
    end: Point,
}

fn make_point(a: i32, b: i32) -> Point {
    return Point.{ x: a, y: b };
}

fn main() -> i32 using (IO) {
    let p: Point = Point.{ x: 10, y: 20 };

    // Named shorthand
    let Point.{ x, y } = p;
    if x + y != 30 { return 1; }

    // Renamed + rest wildcard
    let Point.{ x: px, .. } = p;
    if px != 10 { return 2; }

    // Ignored field + rename
    let Point.{ x: _, y: py } = p;
    if py != 20 { return 3; }

    // Inferred dot-brace from local
    let .{ x: ix, y: iy } = p;
    if ix * 2 + iy != 40 { return 4; }

    // Inferred dot-brace from function return
    let .{ x: fx, .. } = make_point(7, 9);
    if fx != 7 { return 5; }

    // Nested struct destructuring (named and inferred)
    let seg: Line = Line.{ start: Point.{ x: 1, y: 2 }, end: Point.{ x: 3, y: 4 } };
    let Line.{ start: Point.{ x: sx, y: sy }, .. } = seg;
    if sx + sy != 3 { return 6; }

    let .{ start: .{ x: nsx, .. }, end: .{ y: ney, .. } } = seg;
    if nsx + ney != 5 { return 7; }

    // Subsequent match on destructured local uses registered type
    let bucket: i32 = match x {
        0..=10 => 1,
        _ => 0,
    };
    if bucket != 1 { return 8; }

    @print("ok");
    return 0;
}
"""
        c_code = self._compile_asan_and_run("struct_let_pos", source, expect_stdout="ok\n")
        self.assertIn("auto __fmx_d_", c_code)

    def test_struct_let_single_evaluation(self) -> None:
        source = """\
module struct_let_eval_once;

struct Pair {
    a: i32,
    b: i32,
}

fn next_pair(inout calls: i32) -> Pair {
    calls += 1;
    return Pair.{ a: 11, b: 31 };
}

fn main() -> i32 {
    var calls: i32 = 0;
    let Pair.{ a, b } = next_pair(inout calls);
    if calls != 1 { return 1; }
    if a + b != 42 { return 2; }
    return 0;
}
"""
        self._compile_asan_and_run("struct_let_eval_once", source)

    def test_struct_let_match_still_allows_refutable(self) -> None:
        source = """\
module struct_let_match_ok;

struct Point {
    x: i32,
    y: i32,
}

fn on_y_axis(p: Point) -> i32 {
    return match p {
        Point.{ x: 0, y } => y,
        _ => -1,
    };
}

fn main() -> i32 {
    if on_y_axis(Point.{ x: 0, y: 17 }) != 17 { return 1; }
    if on_y_axis(Point.{ x: 3, y: 17 }) != -1 { return 2; }
    return 0;
}
"""
        self._compile_asan_and_run("struct_let_match_ok", source)

    def test_struct_let_rejects_refutable_int_literal(self) -> None:
        source = """\
module bad_struct_let_int;
struct Point { x: i32, y: i32 }
fn main() -> i32 {
    let p: Point = Point.{ x: 0, y: 5 };
    let Point.{ x: 0, y } = p;
    return y;
}
"""
        self._check_fails_with("bad_struct_let_int", source, "E1006", "refutable", "let ... else")

    def test_struct_let_rejects_refutable_neg_int_literal(self) -> None:
        source = """\
module bad_struct_let_neg;
struct Point { x: i32, y: i32 }
fn main() -> i32 {
    let p: Point = Point.{ x: -1, y: 5 };
    let Point.{ x: -1, y } = p;
    return y;
}
"""
        self._check_fails_with("bad_struct_let_neg", source, "E1006", "refutable")

    def test_struct_let_rejects_refutable_bool_literal(self) -> None:
        source = """\
module bad_struct_let_bool;
struct Flag { ok: bool, val: i32 }
fn main() -> i32 {
    let f: Flag = Flag.{ ok: true, val: 9 };
    let .{ ok: true, val } = f;
    return val;
}
"""
        self._check_fails_with("bad_struct_let_bool", source, "E1006", "refutable")

    def test_struct_let_rejects_refutable_nested(self) -> None:
        source = """\
module bad_struct_let_nested;
struct Point { x: i32, y: i32 }
struct Line { start: Point, end: Point }
fn main() -> i32 {
    let seg: Line = Line.{ start: Point.{ x: 0, y: 1 }, end: Point.{ x: 2, y: 3 } };
    let Line.{ start: Point.{ x: 0, y }, .. } = seg;
    return y;
}
"""
        self._check_fails_with("bad_struct_let_nested", source, "E1006", "refutable")

    def test_struct_let_rejects_unknown_field_named(self) -> None:
        source = """\
module bad_struct_let_field_named;
struct Point { x: i32, y: i32 }
fn main() -> i32 {
    let p: Point = Point.{ x: 1, y: 2 };
    let Point.{ z, .. } = p;
    return z;
}
"""
        self._check_fails_with("bad_struct_let_field_named", source, "E1006", "unknown field")

    def test_struct_let_rejects_unknown_field_inferred(self) -> None:
        source = """\
module bad_struct_let_field_inf;
struct Point { x: i32, y: i32 }
fn main() -> i32 {
    let p: Point = Point.{ x: 1, y: 2 };
    let .{ z, .. } = p;
    return z;
}
"""
        self._check_fails_with("bad_struct_let_field_inf", source, "E1006", "unknown field")


if __name__ == "__main__":
    unittest.main()
