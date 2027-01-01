"""Contract tests for signed narrowing casts in bitmask BCE upper bounds."""
from __future__ import annotations

import os
import re
import shutil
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
    for candidate in (
        ROOT / "target/fermix1",
        Path.home() / "tools/bin/fermix1",
    ):
        if candidate.is_file():
            return candidate
    found = shutil.which("fermix1")
    if found:
        return Path(found)
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


def _resolve_cc() -> str:
    env_cc = os.environ.get("CC", "").strip()
    if env_cc:
        return env_cc
    gcc16 = Path.home() / "tools/gcc16/bin/gcc"
    if gcc16.is_file():
        return str(gcc16)
    for name in ("gcc", "clang", "cc"):
        found = shutil.which(name)
        if found:
            return found
    raise unittest.SkipTest("No C compiler found")


def _extract_fn_body(c_src: str, fn_name: str) -> str:
    m = re.search(rf"\b{re.escape(fn_name)}\s*\([^)]*\)\s*\{{", c_src)
    if not m:
        raise AssertionError(f"function {fn_name!r} not found in emitted C")
    depth = 0
    i = m.end() - 1
    while i < len(c_src):
        ch = c_src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return c_src[m.start() : i + 1]
        i += 1
    raise AssertionError(f"unterminated body for {fn_name!r}")


class TestBitmaskCastBceContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = _resolve_cc()

    def _emit_c(self, fmx_path: Path, out_c: Path) -> str:
        res = subprocess.run(
            [str(self.fermix), "emit", str(fmx_path), str(out_c)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"emit failed:\n{res.stderr}\n{res.stdout}")
        return out_c.read_text(encoding="utf-8")

    def _compile_and_run(self, c_path: Path, bin_path: Path) -> subprocess.CompletedProcess[str]:
        comp = subprocess.run(
            [
                self.cc,
                "-pipe",
                "-std=c2x",
                "-O2",
                "-I",
                str(ROOT / "runtime"),
                str(c_path),
                str(ROOT / "runtime/fermix_std.c"),
                *([] if os.name == "nt" else ["-pthread"]),
                "-lm",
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

    def test_signed_narrowing_cast_keeps_idx_check_and_traps(self) -> None:
        cases = [
            ("direct_i8", "buf[(x & 255) as i8]", "128"),
            ("chained_i8_to_u64", "buf[((x & 255) as i8) as u64]", "128"),
            ("direct_i16", "buf[(x & 32768) as i16]", "32768"),
        ]
        for name, expr, x_val in cases:
            with self.subTest(case=name):
                src = f"""module bitmask_signed_cast_{name};

export fn read_bad(buf: [i64; 256], x: i64) -> i64 {{
    return {expr};
}}

fn main() -> i32 {{
    var buf: [i64; 256] = [0; 256];
    let v: i64 = read_bad(buf, {x_val});
    return v as i32;
}}
"""
                with tempfile.TemporaryDirectory(prefix=f"fmx_bm_{name}_") as td:
                    fmx_path = Path(td) / f"{name}.fmx"
                    c_path = Path(td) / f"{name}.c"
                    bin_path = Path(td) / f"{name}_bin"
                    fmx_path.write_text(src, encoding="utf-8")

                    c_src = self._emit_c(fmx_path, c_path)
                    body = _extract_fn_body(c_src, "read_bad")
                    self.assertIn("fmx_idx_check", body)

                    run = self._compile_and_run(c_path, bin_path)
                    self.assertNotEqual(run.returncode, 0, f"{name} should trap OOB, got rc=0")

    def test_safe_unsigned_and_in_range_signed_casts_elide_idx_check(self) -> None:
        src = """module bitmask_safe_casts;

export fn read_u8(buf: [i64; 256], x: i64) -> i64 {
    return buf[(x & 255) as u8];
}

export fn read_usize(buf: [i64; 256], x: i64) -> i64 {
    return buf[(x & 255) as usize];
}

export fn read_i8_safe(buf: [i64; 256], x: i64) -> i64 {
    return buf[(x & 127) as i8];
}

fn main() -> i32 {
    var buf: [i64; 256] = [0; 256];
    buf[128] = 11;
    buf[127] = 22;
    let a: i64 = read_u8(buf, 128);
    let b: i64 = read_usize(buf, 128);
    let c: i64 = read_i8_safe(buf, 127);
    if a == 11 && b == 11 && c == 22 {
        return 0;
    }
    return 1;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_bm_safe_") as td:
            fmx_path = Path(td) / "safe.fmx"
            c_path = Path(td) / "safe.c"
            bin_path = Path(td) / "safe_bin"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)
            for fn_name in ("read_u8", "read_usize", "read_i8_safe"):
                with self.subTest(fn=fn_name):
                    body = _extract_fn_body(c_src, fn_name)
                    self.assertNotIn("fmx_idx_check", body)

            run = self._compile_and_run(c_path, bin_path)
            self.assertEqual(run.returncode, 0, f"unexpected rc={run.returncode}: {run.stderr}")


if __name__ == "__main__":
    unittest.main()
