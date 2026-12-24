"""Regression tests for Wave 1 expression sugars (Part of #532):
1. Range membership test: `x in a..b` and `x in a..=b` (single-evaluation temporary).
2. Optional fallback / diverge operator: `orelse` (lazy RHS, diverging return/break/continue, non-Option error).
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_stage1_bin() -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    candidate = ROOT / "target/fermix1"
    if candidate.is_file():
        return candidate
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


class TestSugarRangeInOrelse(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = os.environ.get("CC", "gcc")

    def _run_fmx(self, source: str, name: str) -> tuple[str, subprocess.CompletedProcess[str]]:
        with tempfile.TemporaryDirectory() as td:
            fmx_path = Path(td) / f"{name}.fmx"
            c_path = Path(td) / f"{name}.c"
            bin_path = Path(td) / name
            fmx_path.write_text(source, encoding="utf-8")

            chk = subprocess.run([str(self.fermix), "check", str(fmx_path)], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stderr}\n{chk.stdout}")

            emit = subprocess.run([str(self.fermix), "emit", str(fmx_path), str(c_path)], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stderr}\n{emit.stdout}")
            c_src = c_path.read_text(encoding="utf-8")

            cc_cmd = [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                str(c_path),
                "-o",
                str(bin_path),
            ]
            comp = subprocess.run(cc_cmd, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(comp.returncode, 0, f"gcc failed:\n{comp.stderr}\n--- C ---\n{c_src}")

            run = subprocess.run([str(bin_path)], cwd=ROOT, capture_output=True, text=True)
            return c_src, run

    def _check_fails(self, source: str, name: str, expected_substr: str = "E1006") -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as td:
            fmx_path = Path(td) / f"{name}.fmx"
            fmx_path.write_text(source, encoding="utf-8")
            chk = subprocess.run([str(self.fermix), "check", str(fmx_path)], cwd=ROOT, capture_output=True, text=True)
            self.assertNotEqual(chk.returncode, 0, f"expected check failure for {name}")
            combined = chk.stdout + chk.stderr
            self.assertIn(expected_substr, combined, f"expected {expected_substr!r} in:\n{combined}")
            return chk

    def test_range_in_exclusive_and_inclusive(self) -> None:
        src = """module sugar_range_in_basic;

fn main() -> i32 {
    let a: i64 = 5;
    @assert(a in 0..10);
    @assert(0 in 0..10);
    @assert(!(10 in 0..10));
    @assert(!(-1 in 0..10));

    @assert(0 in 0..=10);
    @assert(10 in 0..=10);
    @assert(!(11 in 0..=10));
    @assert(!(-1 in 0..=10));

    // Negative range
    let neg: i64 = -3;
    @assert(neg in -5..0);
    @assert(neg in -5..=-3);
    @assert(!(neg in -2..5));

    // Untyped bool inference
    let ok = a in 1..6;
    @assert(ok);

    // Compound boolean expression
    let y: i64 = 3;
    if a in 0..10 && y in 0..=3 {
        // Unsigned range
        let u: u64 = 7;
        @assert(u in 0..10);
        @assert(u in 7..=7);
        @assert(!(u in 8..10));
        return 0;
    }
    return 1;
}
"""
        c_src, run = self._run_fmx(src, "range_in_basic")
        self.assertEqual(run.returncode, 0, f"runtime failed: {run.stderr}")
        self.assertIn("__fmx_in_range_ex_i64", c_src)
        self.assertIn("__fmx_in_range_in_i64", c_src)

    def test_range_in_single_evaluation_side_effect(self) -> None:
        src = """module sugar_range_in_side_effect;

fn bump(inout count: i64, val: i64) -> i64 {
    count = count + 1;
    return val;
}

fn main() -> i32 {
    var count: i64 = 0;
    let r1: bool = bump(inout count, 5) in 0..10;
    @assert(r1);
    @assert(count == 1);

    let r2: bool = bump(inout count, 10) in 0..10;
    @assert(!r2);
    @assert(count == 2);

    let r3: bool = bump(inout count, 10) in 0..=10;
    @assert(r3);
    @assert(count == 3);

    return 0;
}
"""
        _, run = self._run_fmx(src, "range_in_side_effect")
        self.assertEqual(run.returncode, 0, f"runtime failed: {run.stderr}")

    def test_range_in_bce_dead_prelude_when_unused(self) -> None:
        src = """module sugar_no_range_in;
fn main() -> i32 {
    let x: i64 = 5;
    if x >= 0 && x < 10 {
        return 0;
    }
    return 1;
}
"""
        c_src, run = self._run_fmx(src, "no_range_in")
        self.assertEqual(run.returncode, 0)
        self.assertNotIn("__fmx_in_range_ex_i64", c_src)

    def test_orelse_lazy_fallback_and_variant_order(self) -> None:
        src = """module sugar_orelse_lazy;

pub enum Option {
    None,
    Some(i64),
}

pub enum OptRev {
    Some(i64),
    None,
}

fn compute_default(inout calls: i64, val: i64) -> i64 {
    calls = calls + 1;
    return val;
}

fn main() -> i32 {
    var calls: i64 = 0;
    let some_opt: Option = Option.Some(42);
    let none_opt: Option = Option.None;

    let v1: i64 = some_opt orelse compute_default(inout calls, 99);
    @assert(v1 == 42);
    @assert(calls == 0);

    let v2: i64 = none_opt orelse compute_default(inout calls, 99);
    @assert(v2 == 99);
    @assert(calls == 1);

    // Reversed variant order: Some before None
    let r_some: OptRev = OptRev.Some(7);
    let r_none: OptRev = OptRev.None;
    let v3: i64 = r_some orelse 123;
    let v4: i64 = r_none orelse 123;
    @assert(v3 == 7);
    @assert(v4 == 123);

    // Untyped let binding infers payload type `i64`
    let v5 = some_opt orelse 0;
    @assert(v5 == 42);

    return 0;
}
"""
        _, run = self._run_fmx(src, "orelse_lazy")
        self.assertEqual(run.returncode, 0, f"runtime failed: {run.stderr}")

    def test_orelse_diverge_return_and_break_and_continue(self) -> None:
        src = """module sugar_orelse_diverge;

pub enum Option {
    None,
    Some(i64),
}

fn unwrap_or_neg(o: Option) -> i64 {
    let v: i64 = o orelse return -1;
    return v * 2;
}

fn sum_until_none() -> i64 {
    var total: i64 = 0;
    for i in 0..5 {
        let cur: Option = if i == 3 { Option.None } else { Option.Some(i + 10) };
        let v: i64 = cur orelse break;
        total = total + v;
    }
    return total;
}

fn sum_skip_none() -> i64 {
    var total: i64 = 0;
    for i in 0..5 {
        let cur: Option = if i == 2 { Option.None } else { Option.Some(i + 1) };
        let v: i64 = cur orelse continue;
        total = total + v;
    }
    return total;
}

fn main() -> i32 {
    @assert(unwrap_or_neg(Option.Some(21)) == 42);
    @assert(unwrap_or_neg(Option.None) == -1);
    @assert(sum_until_none() == 33);
    @assert(sum_skip_none() == 12);
    return 0;
}
"""
        _, run = self._run_fmx(src, "orelse_diverge")
        self.assertEqual(run.returncode, 0, f"runtime failed: {run.stderr}")

    def test_orelse_rejects_non_option_literal(self) -> None:
        src = """module bad_orelse_lit;
fn main() -> i32 {
    let x: i64 = 42 orelse 0;
    return x as i32;
}
"""
        self._check_fails(src, "bad_orelse_lit", "E1006")

    def test_orelse_rejects_unit_enum(self) -> None:
        src = """module bad_orelse_unit_enum;
pub enum State { Idle, Running }
fn test_bad(s: State) -> State {
    let out: State = s orelse State.Idle;
    return out;
}
fn main() -> i32 { return 0; }
"""
        self._check_fails(src, "bad_orelse_unit_enum", "E1006")

    def test_orelse_rejects_non_option_payload_enum(self) -> None:
        src = """module bad_orelse_payload_enum;
pub enum Poll { Pending, Ready(i64), Failed(i32) }
fn test_bad(p: Poll) -> i64 {
    let out: i64 = p orelse 0;
    return out;
}
fn main() -> i32 { return 0; }
"""
        self._check_fails(src, "bad_orelse_payload_enum", "E1006")


if __name__ == "__main__":
    unittest.main()
