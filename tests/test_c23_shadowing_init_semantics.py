"""Contract tests for self-referencing let/var shadowing initializers in C23 codegen."""
from __future__ import annotations

import os
import re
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


class TestC23ShadowingInitSemantics(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = os.environ.get("CC", "gcc")

    def _emit_c(self, src: str, tmpdir: Path, name: str) -> tuple[Path, str]:
        fmx_path = tmpdir / f"{name}.fmx"
        c_path = tmpdir / f"{name}.c"
        fmx_path.write_text(src, encoding="utf-8")
        res = subprocess.run(
            [str(self.fermix), "emit", str(fmx_path), str(c_path)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"emit failed:\n{res.stderr}\n{res.stdout}")
        return c_path, c_path.read_text(encoding="utf-8")

    def _compile_and_run(self, c_path: Path, bin_path: Path) -> subprocess.CompletedProcess[str]:
        comp = subprocess.run(
            [
                self.cc,
                "-pipe",
                "-std=c23",
                "-O1",
                "-fwrapv",
                "-Wall",
                "-Wextra",
                "-Wuninitialized",
                "-Werror",
                "-I",
                str(ROOT / "runtime"),
                str(c_path),
                str(ROOT / "runtime/fermix_std.c"),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(comp.returncode, 0, f"C compile failed:\n{comp.stderr}\n{comp.stdout}")
        return subprocess.run([str(bin_path)], cwd=ROOT, check=False, capture_output=True, text=True)

    def test_nested_let_self_shadowing_integer_expr(self) -> None:
        src = """module shadow_let_init;
fn main() -> i32 {
    let v: i64 = 10;
    {
        let v: i64 = v + 5;
        if v != 15 { return 1; }
    }
    if v != 10 { return 2; }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            c_path, c_src = self._emit_c(src, tdp, "shadow_let")
            self.assertIsNone(
                re.search(r"int64_t\s+v\s*=\s*fmx_wrap_add_i64\s*\(\s*v\b", c_src),
                f"emitted uninitialized self-referencing declaration:\n{c_src}",
            )
            self.assertRegex(c_src, r"int64_t\s+__fmx_init_\d+\s*=\s*fmx_wrap_add_i64\s*\(\s*v\s*,")
            res = self._compile_and_run(c_path, tdp / "shadow_let")
            self.assertEqual(res.returncode, 0, f"unexpected exit code {res.returncode}")

    def test_nested_var_and_inferred_self_shadowing(self) -> None:
        src = """module shadow_var_init;
fn main() -> i32 {
    var x: i64 = 7;
    {
        var x: i64 = x * 3 + 1;
        x = x + 2;
        if x != 24 { return 1; }
    }
    if x != 7 { return 2; }
    {
        let x = x + 100;
        if x != 107 { return 3; }
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            c_path, c_src = self._emit_c(src, tdp, "shadow_var")
            self.assertIsNone(
                re.search(r"int64_t\s+x\s*=\s*fmx_wrap_add_i64\s*\(\s*fmx_wrap_mul_i64\s*\(\s*x\b", c_src),
                f"emitted uninitialized self-referencing var declaration:\n{c_src}",
            )
            res = self._compile_and_run(c_path, tdp / "shadow_var")
            self.assertEqual(res.returncode, 0, f"unexpected exit code {res.returncode}")

    def test_multilevel_self_shadowing_and_direct_rebind(self) -> None:
        src = """module shadow_multilevel;
fn main() -> i32 {
    let n: i64 = 2;
    {
        let n: i64 = n;
        {
            let n: i64 = n + 10;
            {
                let n: i64 = n * 4;
                if n != 48 { return 1; }
            }
            if n != 12 { return 2; }
        }
        if n != 2 { return 3; }
    }
    if n != 2 { return 4; }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            c_path, c_src = self._emit_c(src, tdp, "shadow_multi")
            self.assertIsNone(
                re.search(r"int64_t\s+n\s*=\s*n\s*;", c_src),
                f"emitted self-referencing 'n = n;':\n{c_src}",
            )
            res = self._compile_and_run(c_path, tdp / "shadow_multi")
            self.assertEqual(res.returncode, 0, f"unexpected exit code {res.returncode}")

    def test_non_shadowing_let_does_not_emit_init_temp(self) -> None:
        src = """module shadow_none;
fn main() -> i32 {
    let a: i64 = 10;
    let b: i64 = a + 5;
    if b != 15 { return 1; }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            c_path, c_src = self._emit_c(src, tdp, "shadow_none")
            self.assertNotIn("__fmx_init_", c_src)
            res = self._compile_and_run(c_path, tdp / "shadow_none")
            self.assertEqual(res.returncode, 0, f"unexpected exit code {res.returncode}")


if __name__ == "__main__":
    unittest.main()
