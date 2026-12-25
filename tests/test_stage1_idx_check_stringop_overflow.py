"""Regression test for GCC -Werror=stringop-overflow= on inlined fmx_idx_check.

Reproduces the pattern from fermix-lang/fermix-os#75 where a small helper
appends bytes to a fixed-size struct array (`bytes: [u8; 128]`) indexed by a
signed `i64` field (`b.len`) guarded by `if b.len >= 127 { break; }`.
When inlined into a caller under GCC 15 `-O2 -Wall -Wextra -Werror`, the old
`int64_t fmx_idx_check(int64_t, int64_t)` using `(uint64_t)idx >= (uint64_t)len`
triggered:
  error: writing 1 byte into a region of size 0 [-Werror=stringop-overflow=]
  note: at offset [-9223372036854775808, -1] into destination object 'bytes' of size 128
"""

from __future__ import annotations

import os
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

REPRO_FMX = """struct FmtBuf {
    bytes: [u8; 128],
    len: i64,
}

fn fmt_puts(inout b: FmtBuf, in s: [u8]) {
    let n: i64 = s.len as i64;
    if n <= 0 {
        return;
    }
    var i: i64 = 0;
    loop(max=128) {
        if i >= n || b.len >= 127 {
            break;
        }
        let ch: u8 = s[i];
        if ch == 0 {
            break;
        }
        b.bytes[b.len] = ch;
        b.len += 1;
        i += 1;
    }
}

fn fmt_put_u64(inout b: FmtBuf, val: u64) {
    if val == 0 {
        if b.len < 127 {
            b.bytes[b.len] = 48;
            b.len += 1;
        }
        return;
    }
    var tmp: [u8; 24] = [0; 24];
    var v: u64 = val;
    var k: i64 = 0;
    loop(max=24) {
        if v == 0 {
            break;
        }
        tmp[k] = (48 + (v % 10)) as u8;
        v = v / 10;
        k += 1;
    }
    loop(max=24) {
        if k <= 0 || b.len >= 127 {
            break;
        }
        k -= 1;
        b.bytes[b.len] = tmp[k];
        b.len += 1;
    }
}

export fn render_panel_label(cores: u64, ram_mb: u64) -> i64 {
    var sbuf: FmtBuf = FmtBuf.{ bytes: [0; 128], len: 0 };
    if cores > 0 {
        fmt_put_u64(inout sbuf, cores);
        let p_plus: [u8; 2] = [80, 43];
        fmt_puts(inout sbuf, in p_plus);
    } else {
        let ram_s: [u8; 3] = [82, 65, 77];
        fmt_puts(inout sbuf, in ram_s);
    }
    let sep: [u8; 4] = [32, 194, 183, 32];
    fmt_puts(inout sbuf, in sep);
    if ram_mb > 0 {
        fmt_put_u64(inout sbuf, ram_mb);
        let mb_s: [u8; 2] = [77, 66];
        fmt_puts(inout sbuf, in mb_s);
    }
    return sbuf.len;
}
"""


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


class TestStage1IdxCheckStringopOverflow(unittest.TestCase):
    def test_inlined_fixed_array_idx_check_freestanding_werror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            stage1 = _resolve_stage1(work)
            src = work / "repro_panel.fmx"
            src.write_text(REPRO_FMX, encoding="utf-8")
            prefix = work / "repro_panel"

            subprocess.run(
                [str(stage1), "emit", "--lib", "--profile=freestanding", str(src), str(prefix)],
                cwd=ROOT,
                check=True,
            )

            c_path = work / "repro_panel.c"
            c_text = c_path.read_text(encoding="utf-8")
            self.assertIn("size_t fmx_idx_check(int64_t idx, int64_t len)", c_text)
            self.assertIn("len <= 0 || idx < 0 || idx >= len", c_text)

            obj_path = work / "repro_panel.o"
            subprocess.run(
                [
                    CC,
                    "-std=c17",
                    "-O2",
                    "-fwrapv",
                    "-ffreestanding",
                    "-fno-builtin",
                    "-fno-stack-protector",
                    "-DFMX_EXPORT=",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-c",
                    str(c_path),
                    "-o",
                    str(obj_path),
                ],
                cwd=work,
                check=True,
            )
            self.assertTrue(obj_path.is_file())


if __name__ == "__main__":
    unittest.main()
