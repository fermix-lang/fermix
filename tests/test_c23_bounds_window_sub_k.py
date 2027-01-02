"""Contract tests for Issue #640 Part 2: `idx <= slice.len - K` / `idx < slice.len - K` bounds windows."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_stage1_bin() -> Path:
    for env_key in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    candidate = ROOT / "target/fermix1"
    if candidate.is_file():
        return candidate
    raise unittest.SkipTest("FERMIX_STAGE1_BIN / FERMIX1_BIN not set")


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


class TestC23BoundsWindowSubK(unittest.TestCase):
    detect_c_std = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = os.environ.get("CC", "gcc")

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

    def _compile_and_run(self, c_path: Path, bin_path: Path, opt: str = "-O2") -> subprocess.CompletedProcess[str]:
        comp = subprocess.run(
            [
                self.cc,
                "-pipe",
                "-std=c23",
                opt,
                "-Wall",
                "-Wextra",
                "-Wno-sign-compare",
                "-Werror",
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

    def test_read_u32_be_packet_loop_elides_all_checks(self) -> None:
        src = """module c23_bounds_window_sub_k_pos;

export fn sum_u32_be_guard_lt(buf: Slice[u8]) -> u64 {
    if buf.len < 16 {
        return 0;
    }
    var acc: u64 = 0;
    var off: usize = 0;
    while off <= buf.len - 16 {
        let b0: u32 = buf[off] as u32;
        let b1: u32 = buf[off + 1] as u32;
        let b2: u32 = buf[off + 2] as u32;
        let b3: u32 = buf[off + 3] as u32;
        let word: u32 = (b0 << 24) | (b1 << 16) | (b2 << 8) | b3;
        acc += word as u64;
        off += 16;
    }
    return acc;
}

export fn sum_u32_be_if_ge(buf: Slice[u8]) -> u64 {
    var acc: u64 = 0;
    if buf.len >= 16 {
        var off: usize = 0;
        while off <= buf.len - 16 {
            let b0: u32 = buf[off] as u32;
            let b1: u32 = buf[off + 1] as u32;
            let b2: u32 = buf[off + 2] as u32;
            let b3: u32 = buf[off + 3] as u32;
            let word: u32 = (b0 << 24) | (b1 << 16) | (b2 << 8) | b3;
            acc += word as u64;
            off += 16;
        }
    }
    return acc;
}

export fn sum_u32_be_strict_lt_exact_k(buf: Slice[u8]) -> u64 {
    if buf.len < 15 {
        return 0;
    }
    var acc: u64 = 0;
    var off: usize = 0;
    while off < buf.len - 15 {
        let b0: u32 = buf[off] as u32;
        let b1: u32 = buf[off + 1] as u32;
        let b2: u32 = buf[off + 2] as u32;
        let b3: u32 = buf[off + 3] as u32;
        let word: u32 = (b0 << 24) | (b1 << 16) | (b2 << 8) | b3;
        acc += word as u64;
        off += 16;
    }
    return acc;
}

export fn sum_u32_be_strict_gt_rev(buf: Slice[u8]) -> u64 {
    if buf.len < 15 {
        return 0;
    }
    var acc: u64 = 0;
    var off: usize = 0;
    while buf.len - 15 > off {
        let b0: u32 = buf[off] as u32;
        let b1: u32 = buf[off + 1] as u32;
        let b2: u32 = buf[off + 2] as u32;
        let b3: u32 = buf[off + 3] as u32;
        let word: u32 = (b0 << 24) | (b1 << 16) | (b2 << 8) | b3;
        acc += word as u64;
        off += 16;
    }
    return acc;
}

fn main() -> i32 {
    var data: [u8; 32] = [0; 32];
    data[0] = 1;
    data[1] = 2;
    data[2] = 3;
    data[3] = 4;
    data[16] = 0;
    data[17] = 0;
    data[18] = 1;
    data[19] = 0;
    var exact15: [u8; 15] = [0; 15];
    let expected: u64 = 16909060 + 256;
    let r1: u64 = sum_u32_be_guard_lt(data);
    let r2: u64 = sum_u32_be_if_ge(data);
    let r3: u64 = sum_u32_be_strict_lt_exact_k(data);
    let r4: u64 = sum_u32_be_strict_gt_rev(data);
    let r5: u64 = sum_u32_be_strict_lt_exact_k(exact15);
    let r6: u64 = sum_u32_be_strict_gt_rev(exact15);
    if r1 == expected && r2 == expected && r3 == expected && r4 == expected && r5 == 0 && r6 == 0 {
        return 0;
    }
    return 1;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_win_subk_pos_") as td:
            fmx_path = Path(td) / "pos.fmx"
            c_path = Path(td) / "pos.c"
            bin_path = Path(td) / "pos_bin"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)
            for fn_name in (
                "sum_u32_be_guard_lt",
                "sum_u32_be_if_ge",
                "sum_u32_be_strict_lt_exact_k",
                "sum_u32_be_strict_gt_rev",
            ):
                body = _extract_fn_body(c_src, fn_name)
                self.assertEqual(
                    body.count("fmx_idx_check"),
                    0,
                    f"expected 0 fmx_idx_check in {fn_name}:\n{body}",
                )
                self.assertNotIn(
                    "fmx_wrap_sub_",
                    body,
                    f"expected proven non-underflowing slice.len - K without fmx_wrap_sub_* in {fn_name}:\n{body}",
                )

            run = self._compile_and_run(c_path, bin_path, opt="-O2")
            self.assertEqual(run.returncode, 0, f"unexpected rc={run.returncode}: {run.stderr}")

            # Verify -O3 assembly fuses the 4 byte loads in `sum_u32_be_guard_lt` into bswap/movbe/rev.
            asm_path = Path(td) / "pos.s"
            asm_proc = subprocess.run(
                [
                    self.cc,
                    "-std=c23",
                    "-O3",
                    "-S",
                    "-I",
                    str(ROOT / "runtime"),
                    str(c_path),
                    "-o",
                    str(asm_path),
                ],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
            if asm_proc.returncode == 0 and asm_path.is_file():
                asm_text = asm_path.read_text(encoding="utf-8", errors="replace").lower()
                # Under -O3, compilers either fuse scalar byte loads into bswap/movbe/rev
                # or auto-vectorize the strided big-endian gather with SIMD shuffles/packs.
                self.assertTrue(
                    any(
                        ins in asm_text
                        for ins in (
                            "bswap",
                            "movbe",
                            "\trev\t",
                            "\trev ",
                            "vpackuswb",
                            "packuswb",
                            "vpshufb",
                            "pshufb",
                        )
                    ),
                    f"expected fused byte-swap or SIMD gather under -O3:\n{asm_text[:2000]}",
                )

    def test_negative_soundness_and_edge_oob(self) -> None:
        src = """module c23_bounds_window_sub_k_neg;

export fn unguarded_sub_k(buf: Slice[u8]) -> u32 {
    var acc: u32 = 0;
    var off: usize = 0;
    while off <= buf.len - 16 {
        let b0: u32 = buf[off] as u32;
        let b1: u32 = buf[off + 1] as u32;
        let b2: u32 = buf[off + 2] as u32;
        let b3: u32 = buf[off + 3] as u32;
        acc += (b0 << 24) | (b1 << 16) | (b2 << 8) | b3;
        off += 16;
    }
    return acc;
}

export fn insufficient_guard_sub_k(buf: Slice[u8]) -> u32 {
    if buf.len < 15 {
        return 0;
    }
    var acc: u32 = 0;
    var off: usize = 0;
    while off <= buf.len - 16 {
        let b0: u32 = buf[off] as u32;
        let b1: u32 = buf[off + 1] as u32;
        let b2: u32 = buf[off + 2] as u32;
        let b3: u32 = buf[off + 3] as u32;
        acc += (b0 << 24) | (b1 << 16) | (b2 << 8) | b3;
        off += 16;
    }
    return acc;
}

export fn edge_off_plus_16_checked(buf: Slice[u8]) -> u8 {
    if buf.len < 16 {
        return 0;
    }
    var acc: u8 = 0;
    var off: usize = 0;
    while off <= buf.len - 16 {
        acc += buf[off + 16];
        off += 16;
    }
    return acc;
}

fn main() -> i32 {
    var short_buf: [u8; 4] = [1, 2, 3, 4];
    let _v: u32 = unguarded_sub_k(short_buf);
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_win_subk_neg_") as td:
            fmx_path = Path(td) / "neg.fmx"
            c_path = Path(td) / "neg.c"
            bin_path = Path(td) / "neg_bin"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)
            self.assertIn("fmx_idx_check", _extract_fn_body(c_src, "unguarded_sub_k"))
            self.assertIn("fmx_idx_check", _extract_fn_body(c_src, "insufficient_guard_sub_k"))
            self.assertIn("fmx_idx_check", _extract_fn_body(c_src, "edge_off_plus_16_checked"))

            run = self._compile_and_run(c_path, bin_path, opt="-O2")
            self.assertNotEqual(run.returncode, 0, "expected OOB trap when buf.len < 16 underflows")


if __name__ == "__main__":
    unittest.main()
