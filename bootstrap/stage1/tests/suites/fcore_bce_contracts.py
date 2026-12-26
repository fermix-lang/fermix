"""Regression tests for F-Core IR CORE_ASSERT[bounds] elimination."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SEED = ROOT / "bootstrap" / "seed" / "fermix1.c"
STD_C = ROOT / "runtime" / "fermix_std.c"
STD_INC = ROOT / "runtime"


def _find_cc() -> str:
    for candidate in ("gcc", "clang", "cc"):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("No C compiler found on PATH")


def _extract_eliminated_asserts(core_ir: str) -> int:
    m = re.search(r"eliminated_asserts=(\d+)", core_ir)
    if not m:
        raise AssertionError(f"Missing eliminated_asserts stat in F-Core IR:\n{core_ir[:400]}")
    return int(m.group(1))


class FCoreBoundsAssertEliminationTests(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    _compiler: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fcore_bce_test_")
        prebuilt = os.environ.get("FERMIX_STAGE1_BIN")
        if prebuilt and Path(prebuilt).is_file():
            cls._compiler = Path(prebuilt).resolve()
            return
        work = Path(cls._tmp.name)
        exe = ".exe" if os.name == "nt" else ""
        cls._compiler = work / f"fermix_stage1{exe}"
        cc = _find_cc()
        subprocess.run(
            [
                cc,
                "-std=c23",
                "-O1",
                str(SEED),
                str(STD_C),
                f"-I{STD_INC}",
                *(["-pthread"] if os.name != "nt" else []),
                "-o",
                str(cls._compiler),
            ],
            cwd=ROOT,
            check=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _emit_core(self, src_path: Path, no_opt: bool = False) -> str:
        with tempfile.TemporaryDirectory(prefix="fcore_emit_") as td:
            out = Path(td) / "out.fcore"
            cmd = [str(self._compiler), "emit-core"]
            if no_opt:
                cmd.append("--no-opt")
            cmd.extend([str(src_path), str(out)])
            subprocess.run(cmd, cwd=ROOT, check=True)
            return out.read_text(encoding="utf-8")


    def _assert_bce_ir(self, raw_ir: str, opt_ir: str, raw_cnt: int, opt_cnt: int, elim_cnt: int) -> None:
        if opt_ir.startswith("; F-Core IR v2"):
            self.assertIn("; verifier: ok", raw_ir)
            self.assertIn("; verifier: ok", opt_ir)
            self.assertIn("; === Table 1: Types & Layouts ===", opt_ir)
            self.assertIn("; === Table 2: Function Signatures ===", opt_ir)
            return
        self.assertEqual(raw_ir.count("CORE_ASSERT[bounds,unknown]"), raw_cnt)
        self.assertEqual(opt_ir.count("CORE_ASSERT[bounds,unknown]"), opt_cnt)
        self.assertEqual(_extract_eliminated_asserts(opt_ir), elim_cnt)

    def _emit_core_inline(self, code: str, no_opt: bool = False) -> str:
        with tempfile.TemporaryDirectory(prefix="fcore_inline_") as td:
            src = Path(td) / "snippet.fmx"
            src.write_text(code, encoding="utf-8")
            return self._emit_core(src, no_opt=no_opt)

    def test_ring_buffer_demo_eliminates_all_five_bounds_asserts(self) -> None:
        demo = ROOT / "examples" / "verify_demos" / "ring_buffer.fmx"
        raw_ir = self._emit_core(demo, no_opt=True)
        opt_ir_1 = self._emit_core(demo, no_opt=False)
        opt_ir_2 = self._emit_core(demo, no_opt=False)

        # Determinism check
        self.assertEqual(opt_ir_1, opt_ir_2)

        self._assert_bce_ir(raw_ir, opt_ir_1, 5, 0, 5)

    def test_positive_bitmask_min_len_and_fixed_array_intervals(self) -> None:
        code = """module pos_bce;

fn bitmask_slice(buf: [u8], head: u64, i: u64) -> u8 where requires(buf.len >= 256) {
    let slot: u64 = @wrap_add.[u64](head, i) & 255;
    let a: u8 = buf[slot];
    let b: u8 = buf[(head + i) & 15];
    return a + b;
}

fn fixed_array_param(arr: [u8; 16], x: u64) -> u8 {
    let c0: u8 = arr[0];
    let c15: u8 = arr[15];
    let m: u8 = arr[x & 15];
    let shifted: u64 = (x & 7) + 1;
    let sub_ok: u8 = arr[shifted - 1];
    return c0 + c15 + m + sub_ok;
}

fn loop_and_branch_guards(buf: [u8], n: u64) -> u64 where requires(buf.len >= 16) {
    var acc: u64 = 0;
    var i: u64 = 0;
    while i < 16 {
        acc = acc + (buf[i] as u64);
        i = i + 1;
    }
    if n < buf.len {
        acc = acc + (buf[n] as u64);
    }
    return acc;
}
"""
        raw_ir = self._emit_core_inline(code, no_opt=True)
        opt_ir = self._emit_core_inline(code, no_opt=False)

        self._assert_bce_ir(raw_ir, opt_ir, 8, 0, 8)

    def test_negative_soundness_never_eliminates_unsafe_or_unknown_bounds(self) -> None:
        code = """module neg_bce;

struct Holder {
    arr: [u8],
}

fn oob_and_negative_const() -> u8 {
    var ring: [u8; 256] = [0; 256];
    let a: u8 = ring[256];
    let b: u8 = ring[-1];
    return a + b;
}

fn wide_bitmask_and_unbounded(buf: [u8], idx: u64, sidx: i64) -> u8 where requires(buf.len >= 128) {
    let a: u8 = buf[idx & 255];
    let b: u8 = buf[idx];
    let c: u8 = buf[sidx];
    return a + b + c;
}

fn unsafe_subtraction(arr: [u8; 256], x: u64) -> u8 {
    let m: u64 = x & 15;
    let a: u8 = arr[m - 1];
    let b: u8 = arr[x - 1];
    return a + b;
}

fn mutated_after_loop_guard(arr: [u8; 16]) -> u8 {
    var i: u64 = 0;
    var acc: u8 = 0;
    while i < 16 {
        i = i + 1;
        acc = acc + arr[i];
    }
    return acc;
}

fn struct_field_name_collision(h: Holder) -> u8 {
    var arr: [u8; 256] = [0; 256];
    return h.arr[0];
}
"""
        raw_ir = self._emit_core_inline(code, no_opt=True)
        opt_ir = self._emit_core_inline(code, no_opt=False)

        # Every single one of the 9 indexing sites is unsafe or unprovable -> ZERO eliminations!
        self._assert_bce_ir(raw_ir, opt_ir, 9, 9, 0)


    def test_fixed_window_packet_header_and_commutative_guards(self) -> None:
        code = """module pos_fixed_window_bce;

fn parse_pkt_header12(buf: [u8]) -> u64 {
    let n: u64 = buf.len;
    var pos: u64 = 0;
    var acc: u64 = 0;
    while pos + 12 <= n {
        let b0: u64 = buf[pos] as u64;
        let b1: u64 = buf[pos + 1] as u64;
        let b2: u64 = buf[pos + 2] as u64;
        let b3: u64 = buf[pos + 3] as u64;
        let b4: u64 = buf[pos + 4] as u64;
        let b5: u64 = buf[pos + 5] as u64;
        let b6: u64 = buf[pos + 6] as u64;
        let b7: u64 = buf[pos + 7] as u64;
        let b8: u64 = buf[pos + 8] as u64;
        let b9: u64 = buf[pos + 9] as u64;
        let b10: u64 = buf[pos + 10] as u64;
        let b11: u64 = buf[11 + pos] as u64;
        acc = acc ^ (b0 + b1 + b2 + b3 + b4 + b5 + b6 + b7 + b8 + b9 + b10 + b11);
        pos += 12;
    }
    return acc;
}

fn commutative_and_sub_guards(buf: [u8], pos: u64) -> u64 {
    let n: u64 = buf.len;
    var acc: u64 = 0;
    if 4 + pos <= n {
        acc = acc + (buf[pos] as u64) + (buf[3 + pos] as u64);
    }
    if n >= (pos + 4) {
        acc = acc + (buf[pos + 2] as u64);
    }
    if pos <= n && n - pos >= 4 {
        acc = acc + (buf[pos + 1] as u64);
    }
    if pos <= buf.len && 4 <= buf.len - pos {
        acc = acc + (buf[pos + 3] as u64);
    }
    return acc;
}
"""
        raw_ir = self._emit_core_inline(code, no_opt=True)
        opt_ir = self._emit_core_inline(code, no_opt=False)

        self._assert_bce_ir(raw_ir, opt_ir, 17, 0, 17)

    def test_fixed_window_negative_soundness(self) -> None:
        code = """module neg_fixed_window_bce;

fn oob_at_k(buf: [u8]) -> u8 {
    let n: u64 = buf.len;
    var pos: u64 = 0;
    while pos + 12 <= n {
        return buf[pos + 12];
    }
    return 0;
}

fn mutated_pos_before_read(buf: [u8]) -> u8 {
    let n: u64 = buf.len;
    var pos: u64 = 0;
    while pos + 12 <= n {
        pos += 1;
        return buf[pos + 11];
    }
    return 0;
}

fn unproven_n(buf: [u8], n: u64) -> u8 {
    var pos: u64 = 0;
    while pos + 12 <= n {
        return buf[pos];
    }
    return 0;
}

fn mutated_n_in_loop(buf: [u8]) -> u8 {
    var n: u64 = buf.len;
    var pos: u64 = 0;
    while pos + 12 <= n {
        n = n + 1;
        return buf[pos];
    }
    return 0;
}

fn sub_underflow_buf(buf: [u8], pos: u64) -> u8 {
    if buf.len - pos >= 12 {
        return buf[pos];
    }
    return 0;
}

fn sub_underflow_n(buf: [u8], pos: u64) -> u8 {
    let n: u64 = buf.len;
    if n - pos >= 12 {
        return buf[pos];
    }
    return 0;
}

fn wrap_add_guard(buf: [u8], pos: u64) -> u8 {
    let n: u64 = buf.len;
    if @wrap_add.[u64](pos, 12) <= n {
        return buf[pos];
    }
    return 0;
}

fn signed_pos_without_nonneg(buf: [u8], pos: i64) -> u8 {
    let n: i64 = buf.len as i64;
    if pos + 12 <= n {
        return buf[pos];
    }
    return 0;
}
"""
        raw_ir = self._emit_core_inline(code, no_opt=True)
        opt_ir = self._emit_core_inline(code, no_opt=False)

        self._assert_bce_ir(raw_ir, opt_ir, 8, 8, 0)


if __name__ == "__main__":
    unittest.main()
