"""Regression tests for Stage-1 parity diagnostics (E0101, E2003, E3006, E3007, E3008)
and real bounded comptime fuel / recursion-depth tracking (#432 Part A)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )


class Stage1ParityDiagnosticsComptimeTests(Stage1TestCase):
    work_prefix = "fermix_432a_"
    need_stage1 = False

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix=cls.work_prefix)
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)

        override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
        if override:
            cls.fermix1 = resolve_stage1_compiler(cls.work, cls.cc)
            cls.stage1 = cls.fermix1
            return

        seed_bin = resolve_stage1_compiler(cls.work, cls.cc)
        stage2_c = cls.work / "stage2.c"
        stage2_bin = cls.work / f"fermix_stage2{EXE_SUFFIX}"
        stage1_entry = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"

        emit_res = run_cmd([str(seed_bin), "emit", str(stage1_entry), str(stage2_c)])
        if emit_res.returncode != 0:
            raise RuntimeError(f"Failed to emit Stage-2 C:\n{emit_res.stdout}\n{emit_res.stderr}")
        cc_res = run_cmd(
            [
                cls.cc,
                cls.c_std,
                "-O2",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(stage2_c),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(stage2_bin),
            ]
        )
        if cc_res.returncode != 0 or not stage2_bin.is_file():
            raise RuntimeError(f"Failed to compile Stage-2:\n{cc_res.stdout}\n{cc_res.stderr}")
        cls.fermix1 = stage2_bin
        cls.stage1 = stage2_bin

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check_json(self, name: str, source: str, extra_args: list[str] | None = None) -> tuple[int, list[dict]]:
        src_path = self.work / f"{name}.fmx"
        src_path.write_text(source, encoding="utf-8")
        cmd = [str(self.stage1), "check", "--format=json"]
        if extra_args:
            cmd.extend(extra_args)
        cmd.append(str(src_path))
        res = run_cmd(cmd)
        payload = res.stdout.strip()
        if not payload:
            raise AssertionError(f"Expected JSON diagnostics on stdout, got stderr:\n{res.stderr}")
        return res.returncode, json.loads(payload)

    def test_e0101_unclosed_delimiter(self) -> None:
        src = """module e0101_unclosed;

fn broken(x: i64) -> i64 {
    return (x + 1;
}
"""
        rc, diags = self._check_json("e0101_unclosed", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E0101", codes, f"Expected E0101, got: {diags}")

    def test_e0101_missing_semicolon_after_module(self) -> None:
        src = """module e0101_semi

fn ok() -> i64 {
    return 1;
}
"""
        rc, diags = self._check_json("e0101_semi", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E0101", codes, f"Expected E0101, got: {diags}")

    def test_e0101_missing_semicolon_after_statement(self) -> None:
        src = """module e0101_stmt;

fn bad() -> i64 {
    let x: i64 = 1
    return x;
}
"""
        rc, diags = self._check_json("e0101_stmt", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E0101", codes, f"Expected E0101, got: {diags}")

    def test_e2003_try_in_non_fallible_fn(self) -> None:
        src = """module e2003_bad;

fn may_fail(x: i64) -> i64 ! i32 {
    if x < 0 {
        return fail 1i32;
    }
    return x;
}

fn caller(x: i64) -> i64 {
    let v: i64 = may_fail(x)?;
    return v;
}
"""
        rc, diags = self._check_json("e2003_bad", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E2003", codes, f"Expected E2003, got: {diags}")

    def test_e2003_try_in_fallible_fn_ok(self) -> None:
        src = """module e2003_ok;

fn may_fail(x: i64) -> i64 ! i32 {
    if x < 0 {
        return fail 1i32;
    }
    return x;
}

fn caller(x: i64) -> i64 ! i32 {
    let v: i64 = may_fail(x)?;
    return v;
}
"""
        rc, diags = self._check_json("e2003_ok", src)
        self.assertEqual(rc, 0, f"Unexpected errors: {diags}")

    def test_e3006_impl_missing_method(self) -> None:
        src = """module e3006_missing;

interface Shape {
    fn area(self: Self) -> i64;
    fn perimeter(self: Self) -> i64;
}

frozen struct Square {
    pub side: i64,
}

impl Shape for Square {
    fn area(self: Square) -> i64 {
        return self.side * self.side;
    }
}
"""
        rc, diags = self._check_json("e3006_missing", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E3006", codes, f"Expected E3006, got: {diags}")

    def test_e3006_impl_mismatched_arity_and_ret(self) -> None:
        src = """module e3006_sig;

interface Scaler {
    fn scale(self: Self, k: i64) -> i64;
}

frozen struct Boxed {
    pub v: i64,
}

impl Scaler for Boxed {
    fn scale(self: Boxed) -> i32 {
        return 0i32;
    }
}
"""
        rc, diags = self._check_json("e3006_sig", src)
        self.assertNotEqual(rc, 0)
        e3006 = [d for d in diags if d["code"] == "E3006"]
        self.assertGreaterEqual(len(e3006), 2, f"Expected arity + return mismatch E3006, got: {diags}")

    def test_e3007_unproven_static_requires_decl(self) -> None:
        src = """module e3007_decl;

fn opaque_check() -> bool {
    return true;
}

fn guarded() -> i64
    where static requires(opaque_check())
{
    return 1;
}
"""
        rc, diags = self._check_json("e3007_decl", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E3007", codes, f"Expected E3007, got: {diags}")

    def test_e3007_unproven_static_requires_callsite(self) -> None:
        src = """module e3007_callsite;

fn safe_scale(x: i64, factor: i64) -> i64
    where static requires(factor > 0)
{
    return x * factor;
}

fn bad_caller(n: i64) -> i64 {
    return safe_scale(10, n);
}
"""
        rc, diags = self._check_json("e3007_callsite", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E3007", codes, f"Expected E3007, got: {diags}")

    def test_e3004_violated_static_requires_callsite(self) -> None:
        src = """module e3004_static_call;

fn safe_scale(x: i64, factor: i64) -> i64
    where static requires(factor > 0)
{
    return x * factor;
}

fn bad_caller() -> i64 {
    return safe_scale(10, -1);
}
"""
        rc, diags = self._check_json("e3004_static_call", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E3004", codes, f"Expected E3004, got: {diags}")

    def test_e3007_proven_static_requires_ok(self) -> None:
        src = """module e3007_ok;

fn safe_scale(x: i64, factor: i64) -> i64
    where static requires(factor > 0)
{
    return x * factor;
}

fn good_caller(n: i64) -> i64 {
    let a: i64 = safe_scale(n, 4);
    if n > 0 {
        return a + safe_scale(10, n);
    }
    return a;
}
"""
        rc, diags = self._check_json("e3007_ok", src)
        self.assertEqual(rc, 0, f"Unexpected errors: {diags}")

    def test_e3008_def_site_generic_unconstrained_method(self) -> None:
        src = """module e3008_unconstrained;

interface Area {
    fn area(self: Self) -> i64;
}

fn compute[T](x: T) -> i64 {
    return x.area();
}
"""
        rc, diags = self._check_json("e3008_unconstrained", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E3008", codes, f"Expected E3008, got: {diags}")

    def test_e3008_def_site_generic_missing_method_in_bound(self) -> None:
        src = """module e3008_missing_bound;

interface Area {
    fn area(self: Self) -> i64;
}

fn compute[T](x: T) -> i64
    where T: Area
{
    return x.perimeter();
}
"""
        rc, diags = self._check_json("e3008_missing_bound", src)
        self.assertNotEqual(rc, 0)
        codes = {d["code"] for d in diags}
        self.assertIn("E3008", codes, f"Expected E3008, got: {diags}")

    def test_e3008_def_site_generic_valid_bound_ok(self) -> None:
        src = """module e3008_ok;

interface Area {
    fn area(self: Self) -> i64;
}

fn compute[T](x: T) -> i64
    where T: Area
{
    return x.area();
}
"""
        rc, diags = self._check_json("e3008_ok", src)
        self.assertEqual(rc, 0, f"Unexpected errors: {diags}")

    def test_comptime_within_budget_ok(self) -> None:
        src = """module comptime_ok;

comptime fn sum_to(n: i64) -> i64 {
    if n <= 0 {
        return 0;
    }
    return n + sum_to(n - 1);
}

const TOTAL: i64 = sum_to(5);

fn main() -> i32 {
    return 0;
}
"""
        rc, diags = self._check_json("comptime_ok", src, extra_args=["--comptime-fuel=1000"])
        self.assertEqual(rc, 0, f"Unexpected errors: {diags}")

    def test_comptime_loop_step_fuel_exhaustion(self) -> None:
        src = """module comptime_fuel_exhaust;

comptime fn spin(n: i64) -> i64 {
    var i: i64 = 0;
    var acc: i64 = 0;
    while i < n {
        acc += i;
        i += 1;
    }
    return acc;
}

const BIG: i64 = spin(500);
"""
        rc, diags = self._check_json("comptime_fuel_exhaust", src, extra_args=["--comptime-fuel=50"])
        self.assertNotEqual(rc, 0)
        e0401 = [d for d in diags if d["code"] == "E0401"]
        self.assertTrue(e0401, f"Expected E0401 fuel exhaustion, got: {diags}")
        self.assertIn("fuel limit exhausted", e0401[0]["message"])

    def test_comptime_recursion_depth_exhaustion(self) -> None:
        src = """module comptime_depth_exhaust;

comptime fn recurse(n: i64) -> i64 {
    if n <= 0 {
        return 0;
    }
    return 1 + recurse(n - 1);
}

const DEEP: i64 = recurse(200);
"""
        rc, diags = self._check_json("comptime_depth_exhaust", src, extra_args=["--comptime-fuel=1000000"])
        self.assertNotEqual(rc, 0)
        e0401 = [d for d in diags if d["code"] == "E0401"]
        self.assertTrue(e0401, f"Expected E0401 recursion depth exhaustion, got: {diags}")
        self.assertIn("recursion depth limit exhausted", e0401[0]["message"])


if __name__ == "__main__":
    unittest.main()
