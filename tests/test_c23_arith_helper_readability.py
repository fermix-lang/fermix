"""Tests for multi-line readability of emitted C23 arithmetic helper functions."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"

ARITH_HELPERS_FMX = """\
module arith_helper_readability;

fn signed_wrap(a: i64, b: i64, s: i64) -> i64 {
    let sum: i64 = a + b;
    let diff: i64 = sum - b;
    let prod: i64 = diff * 3;
    let negv: i64 = -prod;
    let quot: i64 = negv / 2;
    let remv: i64 = quot % 5;
    let shlv: i64 = remv << s;
    return shlv >> 1;
}

fn signed_sat_mul(a: i32, b: i32) -> i32 {
    return @sat_mul.[i32](a, b);
}

fn signed_sat_add_sub(a: i32, b: i32) -> i32 {
    return @sat_sub.[i32](@sat_add.[i32](a, b), 1);
}

fn unsigned_ops(a: u64, b: u64) -> u64 {
    let w: u64 = (a + b) - (a * 2);
    let s1: u64 = @sat_add(w, b);
    let s2: u64 = @sat_sub(s1, 1);
    return @sat_mul(s2, 2);
}

fn main() -> i32 {
    if signed_wrap(11, 4, 2) != -2 { return 1; }
    if signed_sat_mul(6, 7) != 42 { return 2; }
    if signed_sat_mul(2147483647, 2) != 2147483647 { return 3; }
    if signed_sat_mul(-2147483648, -1) != 2147483647 { return 4; }
    if signed_sat_add_sub(2147483647, 10) != 2147483646 { return 5; }
    if unsigned_ops(10, 20) != 58 { return 6; }
    return 0;
}
"""

HELPER_SIG_RE = re.compile(
    r"^(?:FMX_MAYBE_UNUSED\s+)?static\s+FMX_INLINE\s+[^\n]*\b"
    r"(fmx_(?:wrap|from_u|sat|checked|arith)_[a-z0-9_]+)\([^)]*\)\s*\{"
)


def _find_fermix1() -> str:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key)
        if val and Path(val).is_file():
            return val
    found = shutil.which("fermix1")
    if found:
        return found
    raise unittest.SkipTest("fermix1 binary not found")


def _extract_helper_blocks(c_text: str) -> dict[str, list[str]]:
    """Extract emitted arithmetic helper function definitions line-by-line."""
    blocks: dict[str, list[str]] = {}
    lines = c_text.splitlines()
    i = 0
    while i < len(lines):
        m = HELPER_SIG_RE.match(lines[i])
        if not m:
            i += 1
            continue
        name = m.group(1)
        fn_lines = [lines[i]]
        depth = lines[i].count("{") - lines[i].count("}")
        i += 1
        while i < len(lines) and depth > 0:
            fn_lines.append(lines[i])
            depth += lines[i].count("{") - lines[i].count("}")
            i += 1
        blocks[name] = fn_lines
    return blocks


class C23ArithHelperReadabilityTests(unittest.TestCase):
    def _emit_c(self, tmpdir: Path, name: str, src: str) -> tuple[Path, str]:
        fermix1 = _find_fermix1()
        fmx_path = tmpdir / f"{name}.fmx"
        c_path = tmpdir / f"{name}.c"
        fmx_path.write_text(src, encoding="utf-8")
        emit_res = subprocess.run(
            [fermix1, "emit", str(fmx_path), str(c_path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            emit_res.returncode,
            0,
            f"emit failed:\nstdout:\n{emit_res.stdout}\nstderr:\n{emit_res.stderr}",
        )
        return c_path, c_path.read_text(encoding="utf-8")

    def _compile_and_run(
        self, tmpdir: Path, compiler: str, extra_flags: list[str], c_path: Path, exe_name: str
    ) -> None:
        exe_path = tmpdir / exe_name
        cmd = [
            compiler,
            "-std=c23",
            *extra_flags,
            f"-I{RUNTIME_DIR}",
            str(c_path),
            str(RUNTIME_C),
            "-pthread",
            "-lm",
            "-o",
            str(exe_path),
        ]
        comp_res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        self.assertEqual(
            comp_res.returncode,
            0,
            f"{compiler} compile failed:\nstdout:\n{comp_res.stdout}\nstderr:\n{comp_res.stderr}",
        )
        run_res = subprocess.run([str(exe_path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(
            run_res.returncode,
            0,
            f"{compiler} binary exited {run_res.returncode}:\nstdout:\n{run_res.stdout}\nstderr:\n{run_res.stderr}",
        )

    def test_arith_helpers_are_multiline_and_run_under_gcc_and_clang(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_arith_read_") as td:
            tmpdir = Path(td)
            c_path, c_text = self._emit_c(tmpdir, "arith_read", ARITH_HELPERS_FMX)

            blocks = _extract_helper_blocks(c_text)
            expected_helpers = [
                "fmx_from_u_i64",
                "fmx_wrap_add_i64",
                "fmx_wrap_sub_i64",
                "fmx_wrap_mul_i64",
                "fmx_wrap_neg_i64",
                "fmx_wrap_div_i64",
                "fmx_wrap_mod_i64",
                "fmx_wrap_shl_i64",
                "fmx_wrap_shr_i64",
                "fmx_from_u_i32",
                "fmx_wrap_mul_i32",
                "fmx_checked_mul_i32",
                "fmx_sat_mul_i32",
                "fmx_sat_add_i32",
                "fmx_sat_sub_i32",
                "fmx_sat_add_u64",
                "fmx_sat_sub_u64",
                "fmx_sat_mul_u64",
                "fmx_arith_trap",
            ]
            for name in expected_helpers:
                self.assertIn(name, blocks, f"Missing expected helper {name}")

            for name, fn_lines in blocks.items():
                self.assertGreaterEqual(
                    len(fn_lines),
                    3,
                    f"Helper {name} should be formatted across multiple lines:\n"
                    + "\n".join(fn_lines),
                )
                self.assertEqual(
                    fn_lines[-1],
                    "}",
                    f"Helper {name} should end with closing brace on its own line:\n"
                    + "\n".join(fn_lines),
                )
                for line in fn_lines:
                    self.assertLessEqual(
                        len(line),
                        180,
                        f"Helper {name} contains a >180-char line ({len(line)} chars): {line}",
                    )
                for body_line in fn_lines[1:-1]:
                    if body_line.strip():
                        self.assertTrue(
                            body_line.startswith("    "),
                            f"Helper {name} body line not indented by 4 spaces: {body_line!r}",
                        )

            gcc = shutil.which("gcc")
            self.assertIsNotNone(gcc, "gcc is required for C23 verification")
            self._compile_and_run(
                tmpdir, gcc, ["-pipe", "-Wall", "-Wextra"], c_path, "arith_read_gcc"
            )

            clang = shutil.which("clang")
            if clang is not None:
                self._compile_and_run(tmpdir, clang, [], c_path, "arith_read_clang")


if __name__ == "__main__":
    unittest.main()
