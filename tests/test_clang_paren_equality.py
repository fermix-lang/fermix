"""Regression test for Clang -Werror,-Wparentheses-equality on emitted C17/C23.

Verifies that pure and ANF F-Core v2 scalar expression lowering in
`fcore_v2.fmx` does not emit redundant outer parentheses around equality
conditions in `if`, `else if`, `while`, and compound `&&` statements
(e.g. `if (cy == (int64_t)16)` rather than `if (((cy) == (((int64_t)16))))`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"

SAMPLE_FMX = """\
module clang_paren_equality;

fn check_branch(cy: i64, x: i64, y: i64) -> i64 {
    var acc: i64 = 0;
    if cy == 16 {
        acc = 1;
    } else if x != 0 {
        acc = 2;
    }
    var n: i64 = x;
    while n == 1 {
        acc = acc + 10;
        n = 0;
    }
    if (x == 1 && y == 2) {
        acc = acc + 100;
    }
    if (cy & 1) == 0 {
        acc = acc + 1000;
    }
    if cy % 2 == 0 {
        acc = acc + 10000;
    }
    return acc;
}

fn main() -> i32 {
    if check_branch(16, 1, 2) != 11111 { return 1; }
    if check_branch(17, 3, 2) != 2 { return 2; }
    if check_branch(18, 0, 0) != 11000 { return 3; }
    return 0;
}
"""


def _find_fermix1() -> str:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key)
        if val and Path(val).is_file():
            return val
    found = shutil.which("fermix1")
    if found:
        return found
    raise unittest.SkipTest("fermix1 binary not found (set FERMIX1_BIN)")


def _find_clang() -> str:
    for env_key in ("CLANG", "CC"):
        val = os.environ.get(env_key)
        if val and Path(val).is_file() and "clang" in Path(val).name.lower():
            return val
    found = shutil.which("clang")
    if found:
        return found
    win_default = Path(r"C:\Program Files\LLVM\bin\clang.exe")
    if win_default.is_file():
        return str(win_default)
    raise unittest.SkipTest("clang compiler not found (set CLANG or CC)")


class TestClangParenEquality(unittest.TestCase):
    def setUp(self) -> None:
        self.fermix1 = _find_fermix1()
        self.clang = _find_clang()
        self.tmpdir = Path(tempfile.mkdtemp(prefix="fmx_paren_eq_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_emitted_c17_and_c23_compile_clean_under_clang_wparentheses_equality(self) -> None:
        fmx_path = self.tmpdir / "paren_eq.fmx"
        fmx_path.write_text(SAMPLE_FMX, encoding="utf-8")

        c_path = self.tmpdir / "paren_eq.c"
        emit_res = subprocess.run(
            [self.fermix1, "emit", "--c-std=c23", str(fmx_path), str(c_path)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            emit_res.returncode,
            0,
            f"emit failed:\n{emit_res.stdout}\n{emit_res.stderr}",
        )
        c_text = c_path.read_text(encoding="utf-8")

        body = c_text[c_text.index("int64_t check_branch(int64_t cy, int64_t x, int64_t y) {"):]
        self.assertIn("if (cy == (int64_t)16) {", body)
        self.assertIn("else if (x != (int64_t)0) {", body)
        self.assertIn("while (n == (int64_t)1) {", body)
        self.assertIn("if ((cy & (int64_t)1) == (int64_t)0) {", body)
        self.assertIn("if (fmx_wrap_mod_i64(cy, (int64_t)2) == (int64_t)0) {", body)
        self.assertNotIn("((int64_t)", body)

        for std in ("c17", "c23"):
            with self.subTest(std=std):
                obj_path = self.tmpdir / f"paren_eq_{std}.o"
                cc_cmd = [
                    self.clang,
                    f"-std={std}",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-Wparentheses-equality",
                    f"-I{RUNTIME_DIR}",
                    "-c",
                    str(c_path),
                    "-o",
                    str(obj_path),
                ]
                cres = subprocess.run(
                    cc_cmd,
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    cres.returncode,
                    0,
                    f"clang ({std}) failed:\n{cres.stderr}\n--- C ---\n{c_text}",
                )


if __name__ == "__main__":
    unittest.main()
