"""Contract tests for Single-Canonical-Spelling Enforcement (E1005)."""

from __future__ import annotations

import os
import shutil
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
    which_bin = shutil.which("fermix1")
    if which_bin:
        return which_bin
    repo_bin = ROOT / "fermix1"
    if repo_bin.is_file():
        return str(repo_bin)
    raise RuntimeError(
        "Stage-1 compiler binary not found; set FERMIX_STAGE1_BIN or FERMIX1_BIN"
    )


def _run_check(compiler: str, source: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="fmx_single_spell_") as td:
        src_path = Path(td) / "case.fmx"
        src_path.write_text(source, encoding="utf-8")
        return subprocess.run(
            [compiler, "check", str(src_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )


class TestSingleCanonicalSpelling(unittest.TestCase):
    def setUp(self) -> None:
        self.compiler = _find_stage1_bin()

    def _assert_e1005(self, source: str, expected_hint_substr: str) -> None:
        proc = _run_check(self.compiler, source)
        combined = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1005", combined, f"expected E1005, got:\n{combined}")
        self.assertIn("help:", combined, f"expected help:, got:\n{combined}")
        self.assertNotIn("hint: help:", combined, f"redundant prefix in:\n{combined}")
        self.assertIn(expected_hint_substr, combined, f"missing hint {expected_hint_substr!r} in:\n{combined}")

    def test_let_param_modifier_rejected(self) -> None:
        src = """\
fn f(let x: i64) -> i64 {
    return x;
}

fn main() -> i64 {
    return f(1);
}
"""
        self._assert_e1005(src, "x: T")

    def test_var_by_value_param_preserved(self) -> None:
        src = """\
fn f(a: i64, var b: i64) -> i64 {
    b += a;
    return b;
}

fn main() -> i64 {
    return f(1, 2);
}
"""
        proc = _run_check(self.compiler, src)
        self.assertEqual(proc.returncode, 0, f"var by-value param should pass:\n{proc.stdout}{proc.stderr}")

    def test_legacy_catch_pipe_rejected(self) -> None:
        src = """\
fn fallible(x: i64) -> i64! {
    return x;
}

fn main() -> i64 {
    return fallible(1) catch |e| 0;
}
"""
        self._assert_e1005(src, "catch e =>")

    def test_double_question_operator_rejected(self) -> None:
        src = """\
fn main() -> i64 {
    let a: i64 = 1;
    return a ?? 2;
}
"""
        self._assert_e1005(src, "orelse")

    def test_pipe_operator_rejected(self) -> None:
        src = """\
fn inc(x: i64) -> i64 {
    return x + 1;
}

fn main() -> i64 {
    return 1 |> inc;
}
"""
        self._assert_e1005(src, "f(x)")

    def test_optional_chaining_on_ident_rejected(self) -> None:
        src = """\
struct Node {
    val: i64,
}

fn main() -> i64 {
    let n: Node = Node.{ val: 7 };
    return n?.val;
}
"""
        self._assert_e1005(src, "foo()?.bar")

    def test_canonical_spellings_and_postfix_try_dot_pass(self) -> None:
        src = """\
struct Pair {
    val: i64,
}

fn make_pair(x: i64) -> Pair! {
    if x < 0 {
        fail 1;
    }
    return Pair.{ val: x };
}

fn read_val(p: Pair) -> i64 {
    return p.val;
}

fn bump(inout x: i64) {
    x += 1;
}

fn consume(sink x: i64) -> i64 {
    return x;
}

fn try_dot(x: i64) -> i64! {
    return make_pair(x)?.val;
}

fn main() -> i64 {
    var v: i64 = try_dot(4) catch e => e;
    bump(inout v);
    let p: Pair = make_pair(v) catch _e => Pair.{ val: 0 };
    let out: i64 = read_val(p);
    return consume(sink out);
}
"""
        proc = _run_check(self.compiler, src)
        combined = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, f"expected clean check, got:\n{combined}")


if __name__ == "__main__":
    unittest.main()
