"""Regression tests for Track B: recursive expression lowering and ANF temp hoisting.

Covers:
1. Postfix `?` in non-top-level expression positions (`if`, `while`, `match` scrutinee
   and arm, arithmetic, `let ... else`, `if let`, `while let`).
2. `orelse` combinations: chained, parenthesized, inside `match` guards and arms.
3. `catch` contexts: `return f(x) catch ...` (plain `! E` fns and closures),
   standalone `check_ok(x) catch e => { ... };`, `let _r: unit = check_ok(x) catch ...`,
   and `let a = f() catch { Fail.Bad => -1, ... }`.
4. Compound `if` condition with multiple overloaded `== Struct.{ ... }`.
5. Overloaded `eq` lowers `a != b` to `(!Type_eq(a, b))`.
6. `@matches(val, pat)` emits pure ISO C23 without GNU `({ ... })`.
7. Illegal prefix `try f(x)` is rejected at check time with `E1005`.
8. Repeated `let _ = ...;` in the same scope compiles without C redefinition.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"


def _resolve_stage1() -> Path:
    for key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN", "FERMIX_STAGE1"):
        val = os.environ.get(key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    cand = ROOT / "target" / "fermix1"
    if cand.is_file():
        return cand
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


def _resolve_cc() -> str:
    env_cc = os.environ.get("CC", "").strip()
    if env_cc and shutil.which(env_cc):
        return env_cc
    for name in ("clang", "gcc"):
        if shutil.which(name):
            return name
    raise unittest.SkipTest("no C compiler (clang/gcc) found")


class TrackBExprLoweringAnfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1()
        cls.cc = _resolve_cc()

    def _run_case(self, name: str, source: str) -> str:
        with tempfile.TemporaryDirectory(prefix=f"fmx_trb_{name}_") as td:
            fp = Path(td) / f"{name}.fmx"
            cp = Path(td) / f"{name}.c"
            exe = Path(td) / (f"{name}.exe" if sys.platform == "win32" else name)
            fp.write_text(source, encoding="utf-8")

            chk = subprocess.run([str(self.fermix), "check", str(fp)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(chk.returncode, 0, f"[{name}] check failed:\n{chk.stdout}\n{chk.stderr}")

            em = subprocess.run([str(self.fermix), str(fp), str(cp)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(em.returncode, 0, f"[{name}] emit failed:\n{em.stdout}\n{em.stderr}")
            c_text = cp.read_text(encoding="utf-8", errors="replace")

            cc_cmd = [
                self.cc,
                "-std=c23",
                "-Wall",
                "-Wextra",
                "-pedantic-errors",
                "-Werror",
                f"-I{RUNTIME_DIR}",
                str(cp),
                str(RUNTIME_C),
                "-o",
                str(exe),
            ]
            if sys.platform != "win32":
                cc_cmd.insert(-2, "-lm")
            cc = subprocess.run(cc_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(cc.returncode, 0, f"[{name}] C compile failed:\n{cc.stderr}\n--- C ---\n{c_text}")

            rn = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(rn.returncode, 0, f"[{name}] runtime failed: rc={rn.returncode}\n{rn.stderr}")
            return c_text

    def test_b1_postfix_qmark_positions(self) -> None:
        src = """
enum E { Bad }
enum Opt { None, Some(i64) }

fn pos(x: i64) -> i64 ! E { if x < 0 { fail E.Bad; } return x; }
fn next_ok(i: i64) -> bool ! E { if i > 10 { fail E.Bad; } return i < 3; }
fn step(i: i64) -> i64 ! E { if i < 0 { fail E.Bad; } return i + 1; }
fn maybe(x: i64) -> Opt ! E { if x < 0 { fail E.Bad; } if x == 0 { return Opt.None; } return Opt.Some(x); }

fn r_if(x: i64) -> i64 ! E { if pos(x)? > 0 { return 1; } return 0; }
fn r_while() -> i64 ! E { var i: i64 = 0; while next_ok(i)? { i += 1; } return i; }
fn r_match(x: i64) -> i64 ! E {
    return match pos(x)? {
        0 => 10,
        2 => pos(x + 1)? + 1,
        _ => 0,
    };
}
fn r_arith(s: i64, i: i64) -> i64 ! E { return s + step(i)?; }
fn r_let_else(x: i64) -> i64 ! E {
    let Opt.Some(v) = maybe(x)? else { return -1; };
    return v;
}
fn r_if_let(x: i64) -> i64 ! E {
    if let Opt.Some(v) = maybe(x)? { return v; }
    return 0;
}
fn r_while_let() -> i64 ! E {
    var i: i64 = 3;
    var sum: i64 = 0;
    while let Opt.Some(v) = maybe(i)? { sum += v; i -= 1; }
    return sum;
}

fn main() -> i32 {
    let a1 = r_if(5) catch _ => -1;
    let a2 = r_if(0) catch _ => -1;
    let a3 = r_if(-2) catch _ => -1;
    let w1 = r_while() catch _ => -1;
    let m1 = r_match(0) catch _ => -1;
    let m2 = r_match(2) catch _ => -1;
    let m3 = r_match(-1) catch _ => -1;
    let ar1 = r_arith(10, 5) catch _ => -1;
    let ar2 = r_arith(10, -1) catch _ => -1;
    let le1 = r_let_else(7) catch _ => -2;
    let le2 = r_let_else(0) catch _ => -2;
    let le3 = r_let_else(-1) catch _ => -2;
    let il1 = r_if_let(5) catch _ => -1;
    let il2 = r_if_let(0) catch _ => -1;
    let il3 = r_if_let(-1) catch _ => -1;
    let wl1 = r_while_let() catch _ => -1;
    if a1 != 1 || a2 != 0 || a3 != -1 { return 1; }
    if w1 != 3 { return 2; }
    if m1 != 10 || m2 != 4 || m3 != -1 { return 3; }
    if ar1 != 16 || ar2 != -1 { return 4; }
    if le1 != 7 || le2 != -1 || le3 != -2 { return 5; }
    if il1 != 5 || il2 != 0 || il3 != -1 { return 6; }
    if wl1 != 6 { return 7; }
    return 0;
}
"""
        c_text = self._run_case("b1_qmark_positions", src)
        self.assertNotIn("if (let)", c_text)
        self.assertNotIn("while (let)", c_text)

    def test_b2_orelse_combinations(self) -> None:
        src = """
enum Option { None, Some(i64) }
fn a() -> Option { return Option.None; }
fn b() -> Option { return Option.Some(42); }
fn r1() -> i64 { return a() orelse b() orelse -1; }
fn r2() -> i64 { return a() orelse (b() orelse -1); }
fn r3(x: i64) -> i64 {
    return match x {
        _ if (a() orelse x) > 0 => b() orelse -1,
        _ => 0,
    };
}
fn main() -> i32 {
    if r1() == 42 && r2() == 42 && r3(1) == 42 && r3(0) == 0 { return 0; }
    return 1;
}
"""
        self._run_case("b2_orelse_combos", src)

    def test_b3_catch_contexts(self) -> None:
        src = """
enum Fail { Bad, Other }
fn f(x: i64) -> i64 ! Fail { if x < 0 { fail Fail.Bad; } return x; }
fn check_ok(x: i64) -> unit ! Fail { if x < 0 { fail Fail.Bad; } }
fn c1(x: i64) -> i64 { return f(x) catch { Fail.Bad => -1, _ => -2 }; }
fn c2(x: i64) -> i64 {
    let g = fn(y: i64) -> i64 ! Fail { return f(y)?; };
    return g(x) catch _ => -1;
}
fn c3(x: i64) -> i64 {
    var bad: i64 = 0;
    check_ok(x) catch e => { bad = 1; };
    return bad;
}
fn c4(x: i64) -> i64 {
    let _r: unit = check_ok(x) catch e => { return -1; };
    return 1;
}
fn c5() -> i64 {
    let a = f(-1) catch { Fail.Bad => -1, _ => -2 };
    return a;
}
fn main() -> i32 {
    if c1(-1) == -1 && c1(5) == 5 && c2(-1) == -1 && c3(-1) == 1 && c3(1) == 0 && c4(1) == 1 && c4(-1) == -1 && c5() == -1 {
        return 0;
    }
    return 1;
}
"""
        c_text = self._run_case("b3_catch_contexts", src)
        self.assertNotIn("void _r;", c_text)
        self.assertNotIn("Fail_Bad =  -", c_text)
        self.assertNotIn("Fail_Bad = -1", c_text)

    def test_b4_b5_eq_neq_compound_if(self) -> None:
        src = """
struct P { x: i64, y: i64 }
impl P {
    fn eq(self: P, other: P) -> bool { return self.x == other.x && self.y == other.y; }
}
fn run(a: P, b: P) -> i64 {
    if a == P.{ x: 1, y: 2 } && b == P.{ x: 3, y: 4 } {
        return 1;
    }
    return 0;
}
fn main() -> i32 {
    let a = P.{ x: 1, y: 2 };
    let b = P.{ x: 1, y: 3 };
    if a != b && !(a != a) && run(a, P.{ x: 3, y: 4 }) == 1 {
        return 0;
    }
    return 1;
}
"""
        c_text = self._run_case("b4_b5_eq_neq", src)
        self.assertIn("(!P_eq(a, b))", c_text)
        self.assertNotIn("return;\n    {", c_text)

    def test_b6_matches_pure_iso_c23(self) -> None:
        src = """
enum K { A(i64), B }
fn mk(x: i64) -> K { return K.A(x); }
fn main() -> i32 {
    let v = K.A(5);
    if @matches(v, K.A(_)) && @matches(v, K.A(n) if n > 3) && !@matches(mk(2), K.A(n) if n > 3) {
        return 0;
    }
    return 1;
}
"""
        c_text = self._run_case("b6_matches_iso_c23", src)
        self.assertNotIn("({", c_text)

    def test_b7_prefix_try_rejected(self) -> None:
        src = """
enum E { Bad }
fn f(x: i64) -> i64 ! E { return x; }
fn run(x: i64) -> i64 ! E { return try f(x); }
fn main() -> i32 { return 0; }
"""
        with tempfile.TemporaryDirectory(prefix="fmx_trb_b7_") as td:
            fp = Path(td) / "b7_prefix_try.fmx"
            fp.write_text(src, encoding="utf-8")
            chk = subprocess.run([str(self.fermix), "check", str(fp)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
            combined = chk.stdout + "\n" + chk.stderr
            self.assertNotEqual(chk.returncode, 0)
            self.assertIn("E1005", combined)
            self.assertIn("prefix `try`", combined)

    def test_b8_repeated_discard_let(self) -> None:
        src = """
fn f(x: i64) -> i64 { return x; }
fn main() -> i32 {
    let _ = f(1);
    let _ = f(2);
    let _ = f(3);
    return 0;
}
"""
        self._run_case("b8_repeated_discard", src)


if __name__ == "__main__":
    unittest.main()
