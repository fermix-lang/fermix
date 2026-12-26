"""Differential C23-vs-native x86-64 parity tests for emit-fcore-v2.

Verifies three F-Core v2 lowering contracts with pure ``unittest``:
1. ``for i in a..b`` and ``for i in a..=b`` range loops (including nested
   loops and ``break``/``continue``) lower to ``CORE_LET[mut]`` +
   ``CORE_BOUNDED_LOOP`` + increment and match C23 at native ``--O0``/``--O2``.
2. Unit enum variants (default and explicit discriminants, equality checks,
   explicit integer casts, and ``if``/``else`` chains) resolve to integer
   discriminants in ``emit-fcore-v2`` and match C23 at native ``--O0``/``--O2``.
3. ``match`` statements and expressions (integer, negative literal, OR-pattern,
   ``bool``, and unit enum; ``let``-bound, ``return match``, and statement
   arms) lower to ``CORE_LET[mut]`` + nested ``CORE_BRANCH`` chains and match
   C23 at native ``--O0``/``--O2``.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )

NATIVE_EMITTER_FMX = REPO_ROOT / "backends" / "native" / "fcore_to_x86_64.fmx"
IS_LINUX_X86_64 = sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")

FOR_EXCLUSIVE_SRC = """\
fn main() -> i32 {
    var sum: i64 = 0;
    for i in 1..6 {
        sum += i;
    }
    return sum as i32;
}
"""

FOR_INCLUSIVE_SRC = """\
fn main() -> i32 {
    var sum: i64 = 0;
    for i in 1..=6 {
        sum += i;
    }
    return sum as i32;
}
"""

FOR_BREAK_CONTINUE_SRC = """\
fn main() -> i32 {
    var sum: i64 = 0;
    for i in 1..=10 {
        if (i % 2) == 0 {
            continue;
        }
        if i == 9 {
            break;
        }
        sum += i;
    }
    return sum as i32;
}
"""

NESTED_FOR_SRC = """\
fn main() -> i32 {
    var total: i64 = 0;
    for i in 1..=5 {
        for j in 0..i {
            total += i;
        }
    }
    return total as i32;
}
"""

UNIT_ENUM_EQ_SRC = """\
enum Color { Red = 1, Green = 2, Blue = 5 }

fn main() -> i32 {
    let c: Color = Color.Blue;
    if c == Color.Blue { return 42; }
    if c == Color.Red { return 1; }
    return 0;
}
"""

UNIT_ENUM_CAST_SRC = """\
enum Code { Ok = 0, Warn = 10, Err = 25 }

fn main() -> i32 {
    let a: Code = Code.Ok;
    let b: Code = Code.Warn;
    let c: Code = Code.Err;
    return (a as i32) + (b as i32) + (c as i32);
}
"""

UNIT_ENUM_IF_ELSE_SRC = """\
enum Dir { North = 0, East = 1, South = 2, West = 3 }

fn main() -> i32 {
    let d: Dir = Dir.South;
    if d == Dir.North { return 10; }
    else if d == Dir.East { return 20; }
    else if d == Dir.South { return 30; }
    else if d == Dir.West { return 40; }
    return 0;
}
"""

UNIT_ENUM_DEFAULT_DISCRIM_SRC = """\
enum Rank { First, Second, Third, Fourth }

fn main() -> i32 {
    let r: Rank = Rank.Third;
    return ((Rank.First as i32) + (Rank.Second as i32) + (r as i32) + (Rank.Fourth as i32));
}
"""

MATCH_INT_STMT_SRC = """\
fn main() -> i32 {
    let x: i64 = 2;
    match x {
        0 => { return 10; },
        1 => { return 20; },
        2 => { return 30; },
        _ => { return 99; },
    }
}
"""

MATCH_INT_EXPR_SRC = """\
fn main() -> i32 {
    let x: i64 = 1;
    let r: i64 = match x {
        0 => 10,
        1 => 25,
        _ => 99,
    };
    return r as i32;
}
"""

MATCH_RETURN_AND_OR_SRC = """\
fn classify(x: i64) -> i64 {
    return match x {
        0 | 1 => 11,
        2 | 3 | 4 => 55,
        -1 => 88,
        _ => 99,
    };
}

fn main() -> i32 {
    return (classify(3) + classify(-1)) as i32;
}
"""

MATCH_BOOL_SRC = """\
fn main() -> i32 {
    let flag: bool = true;
    let r: i64 = match flag {
        true => 77,
        false => 11,
    };
    return r as i32;
}
"""

MATCH_UNIT_ENUM_DEFAULT_SRC = """\
enum Dir { North, East, South, West }

fn main() -> i32 {
    let d: Dir = Dir.West;
    let r: i64 = match d {
        Dir.North => 10,
        Dir.East => 20,
        Dir.South => 30,
        Dir.West => 40,
    };
    return r as i32;
}
"""

MATCH_UNIT_ENUM_EXPLICIT_SRC = """\
enum Dir { North = 0, East = 1, South = 2, West = 3 }

fn main() -> i32 {
    let d: Dir = Dir.South;
    let r: i64 = match d {
        Dir.North => 10,
        Dir.East => 20,
        Dir.South => 30,
        _ => 40,
    };
    return r as i32;
}
"""


class TestFcoreV2ForEnumMatchParity(Stage1TestCase):
    work_prefix = "fmx_fc2_w4a_"
    detect_c_std = True
    _native_emitter: Path | None = None
    _fresh_stage1: Path | None = None

    def _get_fresh_stage1(self) -> Path:
        for env_key in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
            env_bin = os.environ.get(env_key)
            if env_bin and Path(env_bin).is_file():
                return Path(env_bin)
        if self._fresh_stage1 is not None and self._fresh_stage1.is_file():
            return self._fresh_stage1
        stage1_fmx = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
        stage1_c = self.work / "stage1_boot.c"
        res = run_cmd([str(self.stage1), str(stage1_fmx), str(stage1_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = self.work / f"stage1_boot{EXE_SUFFIX}"
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(stage1_c),
                str(RUNTIME_C),
                "-pthread",
                "-o",
                str(exe),
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._fresh_stage1 = exe
        return exe

    def _get_native_emitter(self) -> Path:
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        emit_c = self.work / "fcore_to_x86_64.c"
        res = run_cmd([str(self.stage1), str(NATIVE_EMITTER_FMX), str(emit_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = self.work / f"fcore_to_x86_64{EXE_SUFFIX}"
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(emit_c),
                str(RUNTIME_C),
                "-pthread",
                "-o",
                str(exe),
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._native_emitter = exe
        return exe

    def _compile_and_run_c23(self, name: str, src: str) -> int:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(src, encoding="utf-8")
        c_out = self.work / f"{name}.c"
        stage1 = self._get_fresh_stage1()
        res = run_cmd([str(stage1), str(fmx), str(c_out)])
        self.assertEqual(res.returncode, 0, f"C23 emit failed for {name}: {res.stderr or res.stdout}")
        exe = self.work / f"{name}_c23{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, "-pipe", self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(c_out), str(RUNTIME_C), "-pthread", "-o", str(exe)]
        )
        self.assertEqual(res.returncode, 0, f"C23 gcc failed for {name}: {res.stderr or res.stdout}")
        return run_cmd([str(exe)]).returncode

    def _emit_fcore_v2(self, name: str, src: str) -> Path:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(src, encoding="utf-8")
        fcore = self.work / f"{name}.fcore"
        stage1 = self._get_fresh_stage1()
        res = run_cmd([str(stage1), "emit-fcore-v2", str(fmx), str(fcore)])
        self.assertEqual(res.returncode, 0, f"emit-fcore-v2 failed for {name}: {res.stderr or res.stdout}")
        return fcore

    def _compile_and_run_native(self, name: str, fcore: Path, opt_flag: str) -> int:
        emitter = self._get_native_emitter()
        asm_out = self.work / f"{name}_{opt_flag.strip('-')}.s"
        with fcore.open("r", encoding="utf-8") as fin:
            res = subprocess.run(
                [str(emitter), opt_flag],
                stdin=fin,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        self.assertEqual(res.returncode, 0, f"native emit ({opt_flag}) failed for {name}: {res.stderr or res.stdout}")
        asm_out.write_text(res.stdout, encoding="utf-8")
        exe = self.work / f"{name}_{opt_flag.strip('-')}{EXE_SUFFIX}"
        res = run_cmd([self.cc, "-pipe", "-no-pie", str(asm_out), "-o", str(exe)])
        self.assertEqual(res.returncode, 0, f"native assemble/link ({opt_flag}) failed for {name}: {res.stderr or res.stdout}")
        return run_cmd([str(exe)]).returncode

    def _assert_parity(self, name: str, src: str, expected_rc: int) -> str:
        c23_rc = self._compile_and_run_c23(name, src)
        self.assertEqual(c23_rc, expected_rc, f"{name}: C23 returned {c23_rc}, expected {expected_rc}")
        fcore = self._emit_fcore_v2(name, src)
        fcore_text = fcore.read_text(encoding="utf-8")
        if IS_LINUX_X86_64:
            for opt_flag in ("--O0", "--O2"):
                nat_rc = self._compile_and_run_native(name, fcore, opt_flag)
                self.assertEqual(nat_rc, c23_rc, f"{name}: native {opt_flag} returned {nat_rc}, expected C23={c23_rc}")
        return fcore_text

    def test_for_exclusive_range_parity(self) -> None:
        fcore = self._assert_parity("for_excl", FOR_EXCLUSIVE_SRC, 15)
        self.assertIn("CORE_BOUNDED_LOOP", fcore)
        self.assertNotIn("CORE_VALUE expr(for ", fcore)

    def test_for_inclusive_range_parity(self) -> None:
        fcore = self._assert_parity("for_incl", FOR_INCLUSIVE_SRC, 21)
        self.assertIn("CORE_BOUNDED_LOOP", fcore)
        self.assertIn(" <= _fmx_for_end_", fcore)

    def test_for_break_continue_parity(self) -> None:
        fcore = self._assert_parity("for_brk_cnt", FOR_BREAK_CONTINUE_SRC, 16)
        self.assertNotIn("CORE_VALUE break", fcore)
        self.assertNotIn("CORE_VALUE continue", fcore)

    def test_nested_for_range_parity(self) -> None:
        self._assert_parity("nested_for", NESTED_FOR_SRC, 55)

    def test_unit_enum_equality_parity(self) -> None:
        fcore = self._assert_parity("unit_enum_eq", UNIT_ENUM_EQ_SRC, 42)
        self.assertNotIn("Color . Blue", fcore)
        self.assertNotIn("Color . Red", fcore)

    def test_unit_enum_cast_parity(self) -> None:
        self._assert_parity("unit_enum_cast", UNIT_ENUM_CAST_SRC, 35)

    def test_unit_enum_if_else_parity(self) -> None:
        self._assert_parity("unit_enum_if_else", UNIT_ENUM_IF_ELSE_SRC, 30)

    def test_unit_enum_default_discriminants_parity(self) -> None:
        # 0 + 1 + 2 + 3 = 6
        self._assert_parity("unit_enum_default", UNIT_ENUM_DEFAULT_DISCRIM_SRC, 6)

    def test_match_int_stmt_parity(self) -> None:
        fcore = self._assert_parity("match_int_stmt", MATCH_INT_STMT_SRC, 30)
        self.assertIn("CORE_BRANCH", fcore)
        self.assertNotIn("CORE_VALUE expr(match ", fcore)

    def test_match_int_expr_parity(self) -> None:
        fcore = self._assert_parity("match_int_expr", MATCH_INT_EXPR_SRC, 25)
        self.assertIn("CORE_BRANCH", fcore)
        self.assertNotIn("expr(match ", fcore)

    def test_match_return_or_and_neg_parity(self) -> None:
        # 55 + 88 = 143
        self._assert_parity("match_ret_or_neg", MATCH_RETURN_AND_OR_SRC, 143)

    def test_match_bool_parity(self) -> None:
        self._assert_parity("match_bool", MATCH_BOOL_SRC, 77)

    def test_match_unit_enum_default_parity(self) -> None:
        fcore = self._assert_parity("match_unit_enum_default", MATCH_UNIT_ENUM_DEFAULT_SRC, 40)
        self.assertNotIn("Dir . West", fcore)

    def test_match_unit_enum_explicit_parity(self) -> None:
        self._assert_parity("match_unit_enum_explicit", MATCH_UNIT_ENUM_EXPLICIT_SRC, 30)


if __name__ == "__main__":
    unittest.main()
