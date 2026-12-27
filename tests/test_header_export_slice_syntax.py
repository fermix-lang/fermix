"""Regression tests for `export fn` `Slice[T]` lowering in generated C headers.

Ensures `export fn` parameters typed as `Slice[T]` (default, `in`, `inout`)
emit the exact same C ABI declarations in `export-h` as `[T]` slices instead
of malformed `Slice buf, uint8_t [` syntax, and that a strict C23 consumer
including the generated header compiles, links, and runs against the generated
`.c` library cleanly.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
CC = os.environ.get("CC", "gcc")


def _resolve_stage1(work: Path) -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        env_bin = os.environ.get(env_key)
        if env_bin and Path(env_bin).is_file():
            return Path(env_bin)

    seed_bin = work / "seed_fermix1"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(seed_bin)],
        cwd=ROOT,
        check=True,
    )
    return seed_bin


FMX_SOURCE = """\
module slice_hdr_repro;

@repr(C)
pub struct Pkt {
    id: u32,
    len: u16,
}

@export("C")
pub fn parse_vless_header(buf: Slice[u8], flags: u32) -> i32 {
    if buf.len == 0 {
        return -1;
    }
    return (buf[0] as i32) + (flags as i32);
}

@export("C")
pub fn parse_vless_header_bracket(buf: [u8], flags: u32) -> i32 {
    if buf.len == 0 {
        return -1;
    }
    return (buf[0] as i32) + (flags as i32);
}

@export("C")
pub fn fill_buf(inout out: Slice[u8], val: u8) -> i32 {
    if out.len == 0 {
        return 0;
    }
    out[0] = val;
    return 1;
}

@export("C")
pub fn fill_buf_bracket(inout out: [u8], val: u8) -> i32 {
    if out.len == 0 {
        return 0;
    }
    out[0] = val;
    return 1;
}

@export("C")
pub fn sum_i32(@byref xs: Slice[i32], n: i32) -> i32 {
    if xs.len == 0 {
        return n;
    }
    return xs[0] + n;
}

@export("C")
pub fn sum_i32_bracket(@byref xs: [i32], n: i32) -> i32 {
    if xs.len == 0 {
        return n;
    }
    return xs[0] + n;
}

@export("C")
pub fn count_pkts(pkts: Slice[Pkt], bonus: i32) -> i32 {
    if pkts.len == 0 {
        return bonus;
    }
    return (pkts.len as i32) + (pkts[0].id as i32) + bonus;
}

@export("C")
pub fn count_pkts_bracket(pkts: [Pkt], bonus: i32) -> i32 {
    if pkts.len == 0 {
        return bonus;
    }
    return (pkts.len as i32) + (pkts[0].id as i32) + bonus;
}
"""

C_CONSUMER = """\
#include "slice_hdr_repro.h"
#include <stdint.h>

int main(void) {
    uint8_t in_buf[4] = {10, 20, 30, 40};
    if (parse_vless_header(in_buf, 4, 5) != 15) return 1;
    if (parse_vless_header_bracket(in_buf, 4, 5) != 15) return 2;

    uint8_t out1[4] = {0, 0, 0, 0};
    uint8_t out2[4] = {0, 0, 0, 0};
    if (fill_buf(out1, 4, 77) != 1 || out1[0] != 77) return 3;
    if (fill_buf_bracket(out2, 4, 77) != 1 || out2[0] != 77) return 4;

    int32_t nums[3] = {12, 34, 56};
    if (sum_i32(nums, 3, 8) != 20) return 5;
    if (sum_i32_bracket(nums, 3, 8) != 20) return 6;

    Pkt pkts[2] = {{1, 64}, {2, 128}};
    if (count_pkts(pkts, 2, 10) != 13) return 7;
    if (count_pkts_bracket(pkts, 2, 10) != 13) return 8;
    return 0;
}
"""


class TestHeaderExportSliceSyntax(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_slice_hdr_test_")
        cls.work = Path(cls._tmpdir.name)
        cls.fermix = _resolve_stage1(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_export_header_slice_t_matches_bracket_and_links_c23(self) -> None:
        src_path = self.work / "slice_hdr_repro.fmx"
        hdr_path = self.work / "slice_hdr_repro.h"
        c_lib_path = self.work / "slice_hdr_repro.c"
        consumer_c = self.work / "consumer.c"
        consumer_bin = self.work / "consumer"

        src_path.write_text(FMX_SOURCE, encoding="utf-8")
        consumer_c.write_text(C_CONSUMER, encoding="utf-8")

        subprocess.run(
            [str(self.fermix), "export-h", str(src_path), "-o", str(hdr_path)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [str(self.fermix), str(src_path), str(c_lib_path)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )

        hdr_text = hdr_path.read_text(encoding="utf-8")

        # Must NOT contain malformed Slice token leaks.
        for bad in ("Slice buf", "Slice * ", "Slice * FMX_RESTRICT", "uint8_t [", "int32_t [", "Pkt ["):
            self.assertNotIn(bad, hdr_text, f"Malformed Slice[T] token found in header: {bad!r}\n{hdr_text}")

        # Exact C ABI declarations matching [T] lowering.
        expected_decls = [
            "FMX_EXPORT int32_t parse_vless_header(const uint8_t * FMX_RESTRICT buf, size_t buf_len, uint32_t flags);",
            "FMX_EXPORT int32_t parse_vless_header_bracket(const uint8_t * FMX_RESTRICT buf, size_t buf_len, uint32_t flags);",
            "FMX_EXPORT int32_t fill_buf(uint8_t * FMX_RESTRICT out, size_t out_len, uint8_t val);",
            "FMX_EXPORT int32_t fill_buf_bracket(uint8_t * FMX_RESTRICT out, size_t out_len, uint8_t val);",
            "FMX_EXPORT int32_t sum_i32(const int32_t * FMX_RESTRICT xs, size_t xs_len, int32_t n);",
            "FMX_EXPORT int32_t sum_i32_bracket(const int32_t * FMX_RESTRICT xs, size_t xs_len, int32_t n);",
            "FMX_EXPORT int32_t count_pkts(const Pkt * FMX_RESTRICT pkts, size_t pkts_len, int32_t bonus);",
            "FMX_EXPORT int32_t count_pkts_bracket(const Pkt * FMX_RESTRICT pkts, size_t pkts_len, int32_t bonus);",
        ]
        for decl in expected_decls:
            self.assertIn(decl, hdr_text, f"Missing expected declaration: {decl}\n{hdr_text}")

        # Compile, link, and run C23 consumer under strict warnings.
        subprocess.run(
            [
                CC,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{self.work}",
                f"-I{RUNTIME_INC}",
                str(consumer_c),
                str(c_lib_path),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(consumer_bin),
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        run_res = subprocess.run([str(consumer_bin)], cwd=ROOT, check=False, capture_output=True, text=True)
        self.assertEqual(run_res.returncode, 0, f"Consumer exited with {run_res.returncode}: {run_res.stderr}")


if __name__ == "__main__":
    unittest.main()
