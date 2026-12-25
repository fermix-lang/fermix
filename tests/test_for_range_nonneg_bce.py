"""Tests for bounds-check elimination on range loops with non-negative lower bounds."""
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


class TestForRangeNonnegBce(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = os.environ.get("CC", "gcc")

    def _emit_c(self, fmx_path: Path, out_c: Path) -> str:
        cmd = [str(self.fermix), "emit", str(fmx_path), str(out_c)]
        res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"emit failed:\n{res.stderr}\n{res.stdout}")
        return out_c.read_text(encoding="utf-8")

    def _compile_and_run(self, c_path: Path, bin_path: Path) -> subprocess.CompletedProcess[str]:
        flags = [
            self.cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(ROOT / "runtime"),
            str(c_path),
            str(ROOT / "runtime/fermix_std.c"),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(bin_path),
            "-lm",
        ]
        comp = subprocess.run(flags, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(comp.returncode, 0, f"C compile failed:\n{comp.stderr}\n{comp.stdout}")
        return subprocess.run([str(bin_path)], cwd=ROOT, capture_output=True, text=True)

    def test_positive_literal_lower_bound_eliminates_idx_check(self) -> None:
        src = """module range_nonneg_lit;

const HEADER_LEN: i64 = 2;

fn parse_frame(buf: [u8]) -> i64 {
    var acc: i64 = 0;
    for i in 2..buf.len {
        acc += buf[i] as i64;
    }
    return acc;
}

fn sum_from_const(buf: [u8]) -> i64 {
    var acc: i64 = 0;
    for i in HEADER_LEN..buf.len {
        acc += buf[i] as i64;
    }
    return acc;
}

fn sum_from_usize(buf: [u8], start: usize) -> i64 {
    var acc: i64 = 0;
    for i in start..buf.len {
        acc += buf[i] as i64;
    }
    return acc;
}

fn sum_from_guarded_signed(buf: [u8], start: i64) -> i64 {
    var acc: i64 = 0;
    if start >= 0 {
        for i in start..buf.len {
            acc += buf[i] as i64;
        }
    }
    return acc;
}

fn main() -> i32 {
    let data: [u8; 6] = [10, 20, 3, 4, 5, 6];
    let s1: i64 = parse_frame(data[0..6]);
    let s2: i64 = sum_from_const(data[0..6]);
    let s3: i64 = sum_from_usize(data[0..6], 2);
    let s4: i64 = sum_from_guarded_signed(data[0..6], 2);
    if s1 != 18 || s2 != 18 || s3 != 18 || s4 != 18 {
        return 1;
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_nonneg_range_") as td:
            fmx_path = Path(td) / "pos.fmx"
            out_c = Path(td) / "pos.c"
            out_bin = Path(td) / "pos_bin"
            fmx_path.write_text(src, encoding="utf-8")
            c_src = self._emit_c(fmx_path, out_c)

            for fn_name in ("parse_frame", "sum_from_const", "sum_from_usize", "sum_from_guarded_signed"):
                body = _extract_fn_body(c_src, fn_name)
                self.assertNotIn("fmx_idx_check", body, f"{fn_name} should elide fmx_idx_check:\n{body}")

            run = self._compile_and_run(out_c, out_bin)
            self.assertEqual(run.returncode, 0, run.stderr)

    def test_negative_and_unbounded_signed_lower_bounds_keep_idx_check(self) -> None:
        src = """module range_neg_guard;

const NEG_OFFSET: i64 = -1;

fn sum_from_neg_lit(buf: [u8]) -> i64 {
    var acc: i64 = 0;
    for i in -1..buf.len {
        acc += buf[i] as i64;
    }
    return acc;
}

fn sum_from_neg_const(buf: [u8]) -> i64 {
    var acc: i64 = 0;
    for i in NEG_OFFSET..buf.len {
        acc += buf[i] as i64;
    }
    return acc;
}

fn sum_from_signed_param(buf: [u8], start: i64) -> i64 {
    var acc: i64 = 0;
    for i in start..buf.len {
        acc += buf[i] as i64;
    }
    return acc;
}

fn main() -> i32 {
    let data: [u8; 4] = [1, 2, 3, 4];
    if sum_from_signed_param(data[0..4], 1) != 9 {
        return 1;
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_neg_range_") as td:
            fmx_path = Path(td) / "neg.fmx"
            out_c = Path(td) / "neg.c"
            out_bin = Path(td) / "neg_bin"
            fmx_path.write_text(src, encoding="utf-8")
            c_src = self._emit_c(fmx_path, out_c)

            for fn_name in ("sum_from_neg_lit", "sum_from_neg_const", "sum_from_signed_param"):
                body = _extract_fn_body(c_src, fn_name)
                self.assertIn("fmx_idx_check", body, f"{fn_name} must retain fmx_idx_check:\n{body}")

            run = self._compile_and_run(out_c, out_bin)
            self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == "__main__":
    unittest.main()
