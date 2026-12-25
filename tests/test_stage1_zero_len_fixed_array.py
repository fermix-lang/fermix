"""Regression tests for zero-length fixed arrays `[T; 0]` passed to `[T]` slice parameters."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STAGE1_SRC = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
CC = os.environ.get("CC", "gcc")


def _resolve_stage1(work: Path) -> Path:
    env_bin = os.environ.get("FERMIX_STAGE1_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)

    seed_bin = work / "seed_fermix1"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(seed_bin)],
        cwd=ROOT,
        check=True,
    )
    stage1_c = work / "stage1_cur.c"
    subprocess.run(
        [str(seed_bin), "emit", str(STAGE1_SRC), str(stage1_c)],
        cwd=ROOT,
        check=True,
    )
    stage1_bin = work / "stage1_cur"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(stage1_c), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(stage1_bin)],
        cwd=ROOT,
        check=True,
    )
    return stage1_bin


class TestStage1ZeroLenFixedArray(unittest.TestCase):
    _tmpdir: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_zero_len_arr_")
        cls.work = Path(cls._tmpdir.name)
        cls.stage1 = _resolve_stage1(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _emit_compile_run(self, stem: str, source: str) -> tuple[str, str]:
        fmx_path = self.work / f"{stem}.fmx"
        c_path = self.work / f"{stem}.c"
        bin_path = self.work / stem
        fmx_path.write_text(source, encoding="utf-8")

        subprocess.run(
            [str(self.stage1), "emit", str(fmx_path), str(c_path)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        c_text = c_path.read_text(encoding="utf-8")

        compile_res = subprocess.run(
            [
                CC,
                "-std=c23",
                "-pedantic",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{RUNTIME_INC}",
                str(c_path),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            compile_res.returncode,
            0,
            f"C23 pedantic compile failed for {stem}:\n{compile_res.stderr}\n--- emitted C ---\n{c_text}",
        )

        run_res = subprocess.run(
            [str(bin_path)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        return c_text, run_res.stdout

    def test_zero_len_array_slice_arg_subslice_and_pedantic_c23(self) -> None:
        src = """fn f(s: [u8]) -> usize {
    if s.len == 0 {
        return 0;
    }
    return s.len + (s[0] as usize) - (s[0] as usize);
}
fn main() -> i32 using (IO) {
    let a: [u8; 0] = [];
    let v: [u8] = a;
    var count: i32 = 0;
    for x in a {
        let _y: u8 = x;
        count += 1;
    }
    @print_kv("len", f(a));
    @print_kv("sub", f(a[0..0]));
    @print_kv("view", f(v));
    @print_kv("iter", count);
    return 0;
}
"""
        c_text, stdout = self._emit_compile_run("zero_len_slice_arg", src)
        self.assertNotRegex(c_text, re.compile(r"\ba\s*\[\s*0\s*\]"))
        self.assertIn("f(a, (size_t)0)", c_text)
        self.assertIn("uint8_t a[1] = {0};", c_text)
        self.assertIn("len = 0", stdout)
        self.assertIn("sub = 0", stdout)
        self.assertIn("view = 0", stdout)
        self.assertIn("iter = 0", stdout)


if __name__ == "__main__":
    unittest.main()
