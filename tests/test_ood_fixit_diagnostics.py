"""Regression tests for #549 Addendum: OOD Fix-It Diagnostics for Humans & AI.

Verifies that the top out-of-distribution syntax mistakes observed in blind tests
emit both their preserved error code (`E1005` / `E1007`) and actionable `help:`
fix-it guidance, while canonical LL(2) Fermix syntax continues to pass cleanly.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _find_stage1_bin() -> str:
    for env_var in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
        val = os.environ.get(env_var)
        if val and Path(val).is_file():
            return val
    default_bin = Path("/home/spark/tools/bin/fermix1")
    if default_bin.is_file():
        return str(default_bin)
    raise RuntimeError(
        "Stage-1 compiler binary not found; set FERMIX_STAGE1_BIN or FERMIX1_BIN"
    )


def _run_check(compiler: str, source: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="fmx_ood_fixit_") as td:
        src_path = Path(td) / "case.fmx"
        src_path.write_text(source, encoding="utf-8")
        return subprocess.run(
            [compiler, "check", str(src_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )


class TestOodFixitDiagnostics(unittest.TestCase):
    def setUp(self) -> None:
        self.compiler = _find_stage1_bin()

    def test_turbofish_emits_e1005_and_help(self) -> None:
        src = """\
fn id.[T](x: T) -> T {
    return x;
}

fn main() -> i64 {
    return id::<i64>(42);
}
"""
        proc = _run_check(self.compiler, src)
        combined = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1005", combined)
        self.assertIn("help:", combined)
        self.assertIn("foo.[T](...)", combined)

    def test_dotless_struct_literal_emits_e1005_and_help(self) -> None:
        src = """\
struct Point {
    x: i64,
    y: i64,
}

fn main() -> i64 {
    let p: Point = Point { x: 1, y: 2 };
    return p.x;
}
"""
        proc = _run_check(self.compiler, src)
        combined = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1005", combined)
        self.assertIn("help:", combined)
        self.assertIn("Type.{ field: val }", combined)

    def test_missing_in_call_site_mode_emits_e1007_and_help(self) -> None:
        src = """\
fn take_in(in x: i64) -> i64 {
    return x;
}

fn main() -> i64 {
    let a: i64 = 1;
    return take_in(a);
}
"""
        proc = _run_check(self.compiler, src)
        combined = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1007", combined)
        self.assertIn("help:", combined)
        self.assertIn("in <arg>", combined)

    def test_missing_inout_call_site_mode_emits_e1007_and_help(self) -> None:
        src = """\
fn inc(inout x: i64) {
    x += 1;
}

fn main() -> i64 {
    var a: i64 = 1;
    inc(a);
    return a;
}
"""
        proc = _run_check(self.compiler, src)
        combined = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1007", combined)
        self.assertIn("help:", combined)
        self.assertIn("inout <arg>", combined)

    def test_valid_ll2_and_call_site_modes_compile_cleanly(self) -> None:
        src = """\
struct Point {
    x: i64,
    y: i64,
}

fn id.[T](x: T) -> T {
    return x;
}

fn read_point(in p: Point) -> i64 {
    return p.x + p.y;
}

fn bump(inout x: i64) {
    x += 1;
}

fn main() -> i64 {
    var v: i64 = id.[i64](1);
    bump(inout v);
    let p: Point = Point.{ x: v, y: 2 };
    return read_point(in p);
}
"""
        proc = _run_check(self.compiler, src)
        combined = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, f"expected success, got:\n{combined}")


if __name__ == "__main__":
    unittest.main()
