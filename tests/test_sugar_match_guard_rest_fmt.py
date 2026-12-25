#!/usr/bin/env python3
"""Tests for Issue #531 Phase 2 + Issue #532 Wave 2C:
1. `match` branch guards (`pat if cond => expr`), including bindings in scope
   inside `cond`, fallthrough when `cond` is false, or-pattern + guard,
   loop `break`/`continue` safety, non-bool guard rejection, and `E3005`
   soundness (guarded arms never satisfy exhaustiveness).
2. Nested literal & `..` rest struct patterns (`Point.{ x: 0, .. } => ...`),
   field/type validation (`E1006`), and `E3005` exhaustiveness when partial
   struct patterns lack an irrefutable fallback.
3. Zero-heap compile-time formatting sugar `@fmt(inout writer, "...")` with
   `{{`/`}}` escapes, signed/unsigned ints, bool, str, compile-time rejection
   of malformed format strings (`E1007`), and zero heap allocation in emitted C.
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


class SugarMatchGuardRestFmtTests(Stage1TestCase):
    work_prefix = "fermix_w2c_guard_rest_fmt_"

    def _compile_asan_and_run(self, name: str, source: str, expected_rc: int = 0) -> str:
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
        return c_path.read_text(encoding="utf-8")

    def test_match_guards_bindings_fallthrough_and_or(self) -> None:
        source = """\
module match_guards;

enum Maybe {
    None,
    Some(i32),
}

enum Color {
    Red,
    Green,
    Blue,
}

fn classify_maybe(m: Maybe) -> i32 {
    return match m {
        Maybe.Some(x) if x > 10 => x + 100,
        Maybe.Some(x) if x > 0 => x,
        Maybe.Some(x) if x < 0 => -x,
        Maybe.Some(_) => 0,
        Maybe.None => -1,
    };
}

fn classify_or_guard(c: Color, boost: bool) -> i32 {
    return match c {
        Color.Red | Color.Green if boost => 50,
        Color.Red => 1,
        Color.Green => 2,
        Color.Blue => 3,
    };
}

fn classify_int_guard(n: i32) -> i32 {
    return match n {
        1 | 2 | 3 if n % 2 == 0 => 20,
        1 | 2 | 3 => 10,
        _ if n > 100 => 99,
        _ => 0,
    };
}

fn find_first_big(limit: i32) -> i32 {
    var acc: i32 = 0;
    var i: i32 = 0;
    while i < limit {
        match i {
            _ if i == 5 => break,
            _ if i % 2 == 0 => { i += 1; continue; },
            _ => { acc += i; },
        }
        i += 1;
    }
    return acc;
}

fn main() -> i32 {
    if classify_maybe(Maybe.Some(15)) != 115 { return 1; }
    if classify_maybe(Maybe.Some(7)) != 7 { return 2; }
    if classify_maybe(Maybe.Some(-4)) != 4 { return 3; }
    if classify_maybe(Maybe.Some(0)) != 0 { return 4; }
    if classify_maybe(Maybe.None) != -1 { return 5; }

    if classify_or_guard(Color.Red, true) != 50 { return 6; }
    if classify_or_guard(Color.Green, true) != 50 { return 7; }
    if classify_or_guard(Color.Red, false) != 1 { return 8; }
    if classify_or_guard(Color.Green, false) != 2 { return 9; }
    if classify_or_guard(Color.Blue, true) != 3 { return 10; }

    if classify_int_guard(2) != 20 { return 11; }
    if classify_int_guard(1) != 10 { return 12; }
    if classify_int_guard(3) != 10 { return 13; }
    if classify_int_guard(200) != 99 { return 14; }
    if classify_int_guard(50) != 0 { return 15; }

    // Odd numbers < 5 are 1 + 3 = 4
    if find_first_big(10) != 4 { return 16; }
    return 0;
}
"""
        self._compile_asan_and_run("match_guards", source, expected_rc=0)

    def test_match_guard_exhaustiveness_soundness_e3005(self) -> None:
        cases = [
            (
                "guarded_enum_all.fmx",
                """\
module g1;
enum Flag { A, B }
fn f(x: Flag, cond: bool) -> i32 {
    return match x {
        Flag.A if cond => 1,
        Flag.B if cond => 2,
    };
}
fn main() -> i32 { return f(Flag.A, true); }
""",
            ),
            (
                "guarded_wildcard_only.fmx",
                """\
module g2;
enum Flag { A, B }
fn f(x: Flag, cond: bool) -> i32 {
    return match x {
        Flag.A => 1,
        _ if cond => 2,
    };
}
fn main() -> i32 { return f(Flag.A, true); }
""",
            ),
            (
                "guarded_bool.fmx",
                """\
module g3;
fn f(b: bool, c: bool) -> i32 {
    return match b {
        true if c => 1,
        false => 0,
    };
}
fn main() -> i32 { return f(true, true); }
""",
            ),
            (
                "guarded_int_wildcard.fmx",
                """\
module g4;
fn f(n: i32) -> i32 {
    return match n {
        0 => 1,
        _ if n > 0 => 2,
    };
}
fn main() -> i32 { return f(0); }
""",
            ),
        ]
        for fname, source in cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, source)
                chk = _run([str(self.stage1), "check", str(p)])
                self.assertNotEqual(chk.returncode, 0, f"{fname} should fail check with E3005")
                self.assertIn("E3005", chk.stdout + chk.stderr, f"{fname} output: {chk.stdout}{chk.stderr}")

    def test_match_guard_non_bool_rejected_e1006(self) -> None:
        source = """\
module bad_guard;
fn f(n: i32) -> i32 {
    return match n {
        _ if 1 => 10,
        _ => 20,
    };
}
fn main() -> i32 { return f(0); }
"""
        p = self.write_file("bad_guard.fmx", source)
        chk = _run([str(self.stage1), "check", str(p)])
        self.assertNotEqual(chk.returncode, 0)
        self.assertIn("E1006", chk.stdout + chk.stderr)

    def test_struct_patterns_literal_rest_and_nested(self) -> None:
        source = """\
module struct_pats;

struct Point {
    x: i32,
    y: i32,
}

struct Rect {
    origin: Point,
    size: Point,
}

struct Flag {
    active: bool,
    code: i32,
}

fn classify_point(p: Point) -> i32 {
    return match p {
        Point.{ x: 0, y: 0 } => 100,
        Point.{ x: 0, y } => y,
        Point.{ x: -1, .. } => -10,
        Point.{ x, y } if x == y => x * 2,
        Point.{ x: a, y: b } => a + b,
    };
}

fn classify_rect(r: Rect) -> i32 {
    return match r {
        Rect.{ origin: Point.{ x: 0, .. }, size: Point.{ x: w, y: h } } => w * h,
        _ => -1,
    };
}

fn check_flag(f: Flag) -> i32 {
    return match f {
        Flag.{ active: true, code: 7 } => 70,
        Flag.{ active: true, .. } => 10,
        Flag.{ active: false, .. } => 0,
        _ => -1,
    };
}

fn main() -> i32 {
    if classify_point(Point.{ x: 0, y: 0 }) != 100 { return 1; }
    if classify_point(Point.{ x: 0, y: 42 }) != 42 { return 2; }
    if classify_point(Point.{ x: -1, y: 99 }) != -10 { return 3; }
    if classify_point(Point.{ x: 6, y: 6 }) != 12 { return 4; }
    if classify_point(Point.{ x: 3, y: 5 }) != 8 { return 5; }

    let r1: Rect = Rect.{ origin: Point.{ x: 0, y: 9 }, size: Point.{ x: 4, y: 5 } };
    let r2: Rect = Rect.{ origin: Point.{ x: 1, y: 0 }, size: Point.{ x: 4, y: 5 } };
    if classify_rect(r1) != 20 { return 6; }
    if classify_rect(r2) != -1 { return 7; }

    if check_flag(Flag.{ active: true, code: 7 }) != 70 { return 8; }
    if check_flag(Flag.{ active: true, code: 2 }) != 10 { return 9; }
    if check_flag(Flag.{ active: false, code: 7 }) != 0 { return 10; }
    return 0;
}
"""
        self._compile_asan_and_run("struct_pats", source, expected_rc=0)

    def test_struct_pattern_validation_and_exhaustiveness(self) -> None:
        p_unk = self.write_file(
            "unk_field.fmx",
            "module u;\nstruct Point { x: i32, y: i32 }\nfn f(p: Point) -> i32 { return match p { Point.{ z: 0, .. } => 1, _ => 0 }; }\nfn main() -> i32 { return f(Point.{ x: 0, y: 0 }); }\n",
        )
        chk = _run([str(self.stage1), "check", str(p_unk)])
        self.assertNotEqual(chk.returncode, 0)
        self.assertIn("E1006", chk.stdout + chk.stderr)

        p_type = self.write_file(
            "type_mismatch.fmx",
            "module t;\nstruct Flag { active: bool, code: i32 }\nfn f(fl: Flag) -> i32 { return match fl { Flag.{ active: 1, .. } => 1, _ => 0 }; }\nfn main() -> i32 { return f(Flag.{ active: true, code: 0 }); }\n",
        )
        chk = _run([str(self.stage1), "check", str(p_type)])
        self.assertNotEqual(chk.returncode, 0)
        self.assertIn("E1006", chk.stdout + chk.stderr)

        p_exh = self.write_file(
            "partial_struct.fmx",
            "module e;\nstruct Point { x: i32, y: i32 }\nfn f(p: Point) -> i32 { return match p { Point.{ x: 0, .. } => 1 }; }\nfn main() -> i32 { return f(Point.{ x: 0, y: 0 }); }\n",
        )
        chk = _run([str(self.stage1), "check", str(p_exh)])
        self.assertNotEqual(chk.returncode, 0)
        self.assertIn("E3005", chk.stdout + chk.stderr)

    def test_fmt_zero_heap_writer_and_escapes(self) -> None:
        source = """\
module fmt_zero_heap;

struct StackWriter {
    buf: [u8; 128],
    len: usize,
}

fn write_byte(inout w: StackWriter, b: u8) {
    if w.len < 128 {
        w.buf[w.len] = b;
        w.len += 1;
    }
}

fn write_str(inout w: StackWriter, s: str) {
    var i: usize = 0;
    while s[i] != 0 {
        write_byte(inout w, s[i]);
        i += 1;
    }
}

fn write_u64(inout w: StackWriter, val: u64) {
    if val == 0 {
        write_byte(inout w, 48);
        return;
    }
    var tmp: [u8; 24] = [0; 24];
    var n: usize = 0;
    var v: u64 = val;
    while v > 0 {
        tmp[n] = (48 + (v % 10)) as u8;
        v /= 10;
        n += 1;
    }
    while n > 0 {
        n -= 1;
        write_byte(inout w, tmp[n]);
    }
}

fn write_i64(inout w: StackWriter, val: i64) {
    if val < 0 {
        write_byte(inout w, 45);
        write_u64(inout w, (0 - val) as u64);
    } else {
        write_u64(inout w, val as u64);
    }
}

fn write_bool(inout w: StackWriter, val: bool) {
    if val {
        write_str(inout w, "true");
    } else {
        write_str(inout w, "false");
    }
}

fn eq_expected(inout w: StackWriter, expected: str) -> bool {
    var i: usize = 0;
    while i < w.len {
        if expected[i] == 0 || w.buf[i] != expected[i] {
            return false;
        }
        i += 1;
    }
    return expected[i] == 0;
}

fn main() -> i32 {
    var w: StackWriter = StackWriter.{ buf: [0; 128], len: 0 };
    let id: i32 = -42;
    let n: u64 = 123;
    let ok: bool = true;
    let tag: str = "hi";
    @fmt(inout w, "id={id}, len={n}, ok={ok}, tag={tag}, {{esc}}");
    if !eq_expected(inout w, "id=-42, len=123, ok=true, tag=hi, {esc}") {
        return 1;
    }
    return 0;
}
"""
        c_code = self._compile_asan_and_run("fmt_zero_heap", source, expected_rc=0)
        # Verify zero heap allocation calls emitted in generated C for main()
        main_idx = c_code.find("int main(")
        self.assertGreaterEqual(main_idx, 0)
        main_body = c_code[main_idx:]
        for forbidden in ("malloc(", "calloc(", "realloc(", "fermix_str_new("):
            self.assertNotIn(forbidden, main_body, f"Unexpected heap call `{forbidden}` in generated main")
        self.assertIn("write_str(&w, \"id=\");", main_body)
        self.assertIn("write_i64(&w, (int64_t)(id));", main_body)
        self.assertIn("write_u64(&w, (uint64_t)(n));", main_body)
        self.assertIn("write_bool(&w, (bool)(ok));", main_body)
        self.assertIn("write_str(&w, tag);", main_body)

    def test_fmt_malformed_rejected_e1007(self) -> None:
        cases = [
            ("unclosed.fmx", "module m1;\nstruct W { n: i32 }\nfn main() -> i32 { var w: W = W.{ n: 0 }; @fmt(inout w, \"id={id\"); return 0; }\n"),
            ("unmatched_close.fmx", "module m2;\nstruct W { n: i32 }\nfn main() -> i32 { var w: W = W.{ n: 0 }; @fmt(inout w, \"id=}\"); return 0; }\n"),
            ("empty_brace.fmx", "module m3;\nstruct W { n: i32 }\nfn main() -> i32 { var w: W = W.{ n: 0 }; @fmt(inout w, \"id={}\"); return 0; }\n"),
            ("non_literal.fmx", "module m4;\nstruct W { n: i32 }\nfn main() -> i32 { var w: W = W.{ n: 0 }; let s: str = \"x\"; @fmt(inout w, s); return 0; }\n"),
            ("bad_arity.fmx", "module m5;\nstruct W { n: i32 }\nfn main() -> i32 { var w: W = W.{ n: 0 }; @fmt(inout w); return 0; }\n"),
        ]
        for fname, source in cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, source)
                chk = _run([str(self.stage1), "check", str(p)])
                self.assertNotEqual(chk.returncode, 0, f"{fname} should fail check with E1007")
                self.assertIn("E1007", chk.stdout + chk.stderr, f"{fname} output: {chk.stdout}{chk.stderr}")


if __name__ == "__main__":
    unittest.main()
