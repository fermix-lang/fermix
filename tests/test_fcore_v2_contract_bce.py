"""Tests for fermix#561 PR-B: contract-driven F-Core v2 BCE and __fmx_unchecked_* fast paths."""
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


def _parse_stat(fcore_text: str, key: str) -> int:
    m = re.search(rf"\b{re.escape(key)}=(\d+)\b", fcore_text)
    if not m:
        raise AssertionError(f"stat {key!r} not found in F-Core v2 output:\n{fcore_text[:500]}")
    return int(m.group(1))


class TestFcoreV2ContractBce(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = os.environ.get("CC", "gcc")

    def _emit_fcore_v2(self, fmx_path: Path, out_fcore: Path) -> str:
        res = subprocess.run(
            [str(self.fermix), "emit-fcore-v2", str(fmx_path), str(out_fcore)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"emit-fcore-v2 failed:\n{res.stderr}\n{res.stdout}")
        return out_fcore.read_text(encoding="utf-8")

    def _emit_c(self, fmx_path: Path, out_c: Path) -> str:
        res = subprocess.run(
            [str(self.fermix), "emit", str(fmx_path), str(out_c)],
            cwd=ROOT,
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
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(comp.returncode, 0, f"C compile failed:\n{comp.stderr}\n{comp.stdout}")
        return subprocess.run([str(bin_path)], cwd=ROOT, capture_output=True, text=True)

    def test_contract_bce_ir_and_unchecked_fastpath_codegen(self) -> None:
        src = """module contract_bce_pos;

fn read_u16_le(in buf: Slice[u8], off: usize) -> u16
    where requires(off + 2 <= buf.len)
{
    let b0: u16 = buf[off] as u16;
    let b1: u16 = buf[off + 1] as u16;
    return b0 | (b1 << 8);
}

fn read_u32_le(in buf: Slice[u8], off: usize) -> u32
    where requires(off + 4 <= buf.len)
{
    let b0: u32 = buf[off] as u32;
    let b1: u32 = buf[off + 1] as u32;
    let b2: u32 = buf[off + 2] as u32;
    let b3: u32 = buf[off + 3] as u32;
    return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
}

fn sum_frame(in buf: Slice[u8], off: usize) -> u64
    where requires(off + 16 <= buf.len)
{
    let sym: u16 = read_u16_le(in buf, off);
    let qty: u32 = read_u32_le(in buf, off + 4);
    let price: u32 = read_u32_le(in buf, off + 8);
    let flags: u16 = read_u16_le(in buf, off + 12);
    return (sym as u64) + (qty as u64) + (price as u64) + (flags as u64);
}

fn main() -> i32 {
    var data: [u8; 32] = [0; 32];
    data[0] = 7;
    data[1] = 1;
    data[4] = 10;
    data[8] = 20;
    data[12] = 3;
    let s: u64 = sum_frame(in data, 0);
    if s == 296 {
        return 0;
    }
    return 1;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_bce_pos_") as td:
            fmx_path = Path(td) / "pos.fmx"
            fcore_path = Path(td) / "pos.fcore"
            c_path = Path(td) / "pos.c"
            bin_path = Path(td) / "pos_bin"
            fmx_path.write_text(src, encoding="utf-8")

            fcore = self._emit_fcore_v2(fmx_path, fcore_path)
            self.assertIn("; verifier: ok", fcore)
            self.assertGreaterEqual(_parse_stat(fcore, "contracts"), 3)
            self.assertGreater(_parse_stat(fcore, "intervals"), 0)
            self.assertGreater(_parse_stat(fcore, "eliminated_asserts"), 0)

            c_src = self._emit_c(fmx_path, c_path)
            u16_body = _extract_fn_body(c_src, "__fmx_unchecked_read_u16_le")
            u32_body = _extract_fn_body(c_src, "__fmx_unchecked_read_u32_le")
            sum_body = _extract_fn_body(c_src, "__fmx_unchecked_sum_frame")
            self.assertNotIn("fmx_idx_check", u16_body)
            self.assertNotIn("fmx_idx_check", u32_body)
            self.assertNotIn("fmx_idx_check", sum_body)
            self.assertIn("__fmx_unchecked_read_u16_le(", sum_body)
            self.assertIn("__fmx_unchecked_read_u32_le(", sum_body)

            run = self._compile_and_run(c_path, bin_path)
            self.assertEqual(run.returncode, 0, f"unexpected rc={run.returncode}: {run.stderr}")

    def test_unproven_and_oob_callers_stay_checked_and_trap(self) -> None:
        src = """module contract_bce_neg;

fn read_u32_le(in buf: Slice[u8], off: usize) -> u32
    where requires(off + 4 <= buf.len)
{
    let b0: u32 = buf[off] as u32;
    let b1: u32 = buf[off + 1] as u32;
    let b2: u32 = buf[off + 2] as u32;
    let b3: u32 = buf[off + 3] as u32;
    return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
}

fn partial_window_oob_call(in buf: Slice[u8], off: usize) -> u32
    where requires(off + 16 <= buf.len)
{
    // 13 + 4 = 17 > 16: must NOT lower to __fmx_unchecked_read_u32_le
    return read_u32_le(in buf, off + 13);
}

fn oob_direct_idx(in buf: Slice[u8], off: usize) -> u8
    where requires(off + 16 <= buf.len)
{
    // off + 16 is NOT < off + 16: must retain fmx_idx_check
    return buf[off + 16];
}

fn unproven_caller(in buf: Slice[u8], off: usize) -> u32 {
    return read_u32_le(in buf, off);
}

fn main() -> i32 {
    var data: [u8; 4] = [1, 2, 3, 4];
    let _v: u32 = unproven_caller(in data, 2);
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_bce_neg_") as td:
            fmx_path = Path(td) / "neg.fmx"
            c_path = Path(td) / "neg.c"
            bin_path = Path(td) / "neg_bin"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)
            partial_body = _extract_fn_body(c_src, "__fmx_unchecked_partial_window_oob_call")
            self.assertNotIn("__fmx_unchecked_read_u32_le(", partial_body)
            self.assertIn("read_u32_le(", partial_body)

            direct_body = _extract_fn_body(c_src, "__fmx_unchecked_oob_direct_idx")
            self.assertIn("fmx_idx_check", direct_body)

            unproven_body = _extract_fn_body(c_src, "unproven_caller")
            self.assertNotIn("__fmx_unchecked_read_u32_le(", unproven_body)
            self.assertIn("read_u32_le(", unproven_body)

            run = self._compile_and_run(c_path, bin_path)
            self.assertNotEqual(run.returncode, 0, "expected OOB contract trap on unproven caller")

    def test_slice_length_equality_chain_bce_and_unchecked_c23(self) -> None:
        src = """module slice_eq_chain_pos;

export fn score_batch(
    in prices: Slice[i64],
    in qtys: Slice[i64],
    in weights: Slice[i64],
    in caps: Slice[i64],
    inout out_scores: Slice[i64]
) -> i64
    where requires prices.len == qtys.len && qtys.len == weights.len && weights.len == caps.len && caps.len == out_scores.len
{
    var acc: i64 = 0;
    var i: usize = 0;
    while i < prices.len {
        let s: i64 = prices[i] * qtys[i] + weights[i] - caps[i];
        out_scores[i] = s;
        acc += s;
        i += 1;
    }
    return acc;
}

fn main() -> i32 {
    var prices: [i64; 4] = [10, 20, 30, 40];
    var qtys: [i64; 4] = [1, 2, 3, 4];
    var weights: [i64; 4] = [5, 5, 5, 5];
    var caps: [i64; 4] = [2, 3, 4, 5];
    var out_scores: [i64; 4] = [0; 4];
    let total: i64 = score_batch(in prices, in qtys, in weights, in caps, inout out_scores);
    // (10+5-2) + (40+5-3) + (90+5-4) + (160+5-5) = 13 + 42 + 91 + 160 = 306
    if total == 306 && out_scores[0] == 13 && out_scores[3] == 160 {
        return 0;
    }
    return 1;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_bce_slice_eq_") as td:
            fmx_path = Path(td) / "slice_eq.fmx"
            fcore_path = Path(td) / "slice_eq.fcore"
            c_path = Path(td) / "slice_eq.c"
            bin_path = Path(td) / "slice_eq_bin"
            fmx_path.write_text(src, encoding="utf-8")

            fcore = self._emit_fcore_v2(fmx_path, fcore_path)
            self.assertIn("; verifier: ok", fcore)
            self.assertGreaterEqual(_parse_stat(fcore, "contracts"), 1)
            self.assertGreater(_parse_stat(fcore, "intervals"), 0)
            self.assertGreaterEqual(_parse_stat(fcore, "eliminated_asserts"), 5)

            c_src = self._emit_c(fmx_path, c_path)
            body = _extract_fn_body(c_src, "score_batch")
            self.assertNotIn("fmx_idx_check", body)

            run = self._compile_and_run(c_path, bin_path)
            self.assertEqual(run.returncode, 0, f"unexpected rc={run.returncode}: {run.stderr}")

    def test_slice_length_missing_contract_keeps_check_and_traps(self) -> None:
        src = """module slice_eq_neg;

fn dot_unchecked_missing_contract(in a: Slice[i64], in b: Slice[i64]) -> i64 {
    var acc: i64 = 0;
    var i: usize = 0;
    while i < a.len {
        acc += a[i] * b[i];
        i += 1;
    }
    return acc;
}

fn off_by_one_with_contract(in a: Slice[i64], in b: Slice[i64]) -> i64
    where requires a.len == b.len
{
    var acc: i64 = 0;
    var i: usize = 0;
    while i < a.len {
        acc += a[i] + b[i + 1];
        i += 1;
    }
    return acc;
}

fn main() -> i32 {
    var a: [i64; 4] = [1, 2, 3, 4];
    var b: [i64; 2] = [10, 20];
    let _v: i64 = dot_unchecked_missing_contract(in a, in b);
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_bce_slice_neg_") as td:
            fmx_path = Path(td) / "slice_neg.fmx"
            c_path = Path(td) / "slice_neg.c"
            bin_path = Path(td) / "slice_neg_bin"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)
            miss_body = _extract_fn_body(c_src, "dot_unchecked_missing_contract")
            self.assertIn("fmx_idx_check", miss_body)

            obo_body = _extract_fn_body(c_src, "__fmx_unchecked_off_by_one_with_contract")
            self.assertIn("fmx_idx_check", obo_body)

            run = self._compile_and_run(c_path, bin_path)
            self.assertNotEqual(run.returncode, 0, "expected OOB trap when b.len < a.len")

    def test_bitmask_min_len_contract_eliminates_idx_check(self) -> None:
        src = """module bitmask_min_len;

export fn lookup_bucket(in buckets: Slice[u64], idx: usize) -> u64
    where requires buckets.len == 64
{
    return buckets[idx & 63];
}

fn main() -> i32 {
    var buckets: [u64; 64] = [0; 64];
    buckets[5] = 42;
    let v: u64 = lookup_bucket(in buckets, 69);
    if v == 42 {
        return 0;
    }
    return 1;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_bce_mask_") as td:
            fmx_path = Path(td) / "mask.fmx"
            fcore_path = Path(td) / "mask.fcore"
            c_path = Path(td) / "mask.c"
            bin_path = Path(td) / "mask_bin"
            fmx_path.write_text(src, encoding="utf-8")

            fcore = self._emit_fcore_v2(fmx_path, fcore_path)
            self.assertIn("; verifier: ok", fcore)
            self.assertGreaterEqual(_parse_stat(fcore, "contracts"), 1)
            self.assertGreaterEqual(_parse_stat(fcore, "intervals"), 1)

            c_src = self._emit_c(fmx_path, c_path)
            body = _extract_fn_body(c_src, "lookup_bucket")
            self.assertNotIn("fmx_idx_check", body)

            run = self._compile_and_run(c_path, bin_path)
            self.assertEqual(run.returncode, 0, f"unexpected rc={run.returncode}: {run.stderr}")


if __name__ == "__main__":
    unittest.main()
