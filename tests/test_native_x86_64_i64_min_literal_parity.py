"""Differential C23-vs-native x86-64 parity test for i64::MIN and high-bit u64 literals.

Verifies that 0x8000000000000000u64, 0xFFFFFFFFFFFFFFFFu64, and i64::MIN
(-9223372036854775808) emit valid AT&T immediates without signed negation
overflow and execute identically across C23, native --O0, and native --O2.
"""

from __future__ import annotations

import platform
import subprocess
import sys
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )

NATIVE_EMITTER_FMX = REPO_ROOT / "backends" / "native" / "fcore_to_x86_64.fmx"
IS_LINUX_X86_64 = sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")

HIGH_BIT_U64_SRC = """\
fn id_i64(v: i64) -> i64 {
    return v;
}

fn main() -> i32 {
    let hi: u64 = 0x8000000000000000u64;
    let all1: u64 = 0xFFFFFFFFFFFFFFFFu64;
    let max_i64: i64 = 9223372036854775807i64;
    let neg_max: i64 = -9223372036854775807i64;
    let lo: i64 = neg_max - 1i64;
    let lo_direct: i64 = id_i64(hi as i64);

    if (hi as i64) != lo { return 1; }
    if (all1 as i64) != -1i64 { return 2; }
    if lo != lo_direct { return 3; }

    // Equality and high-bit checks on u64 literals (ordered u64 > is erased to
    // Prim(i64) by Stage 1 emit-fcore-v2, tracked separately from i64::MIN formatting).
    if !(hi != 0u64) { return 4; }
    if !(all1 != hi) { return 5; }
    if !((hi as i64) < 0i64) { return 6; }

    // Signed comparisons involving i64::MIN.
    if !(lo < 0i64) { return 7; }
    if !(lo < max_i64) { return 8; }
    if !(0i64 > lo) { return 9; }

    // Bitwise and shift operations on high-bit 64-bit literals.
    let one: u64 = 1u64;
    if (one << 63) != hi { return 10; }
    if ((hi >> 63) & 1u64) != 1u64 { return 11; }
    if (hi | 0x7FFFFFFFFFFFFFFFu64) != all1 { return 12; }
    if (all1 ^ hi) != 0x7FFFFFFFFFFFFFFFu64 { return 13; }
    if (all1 & hi) != hi { return 14; }
    if (hi & 0x7FFFFFFFFFFFFFFFu64) != 0u64 { return 15; }
    if (lo_direct as u64) != hi { return 16; }

    // Ensure arithmetic wraps cleanly without losing the high bit.
    if (lo + 1i64) != neg_max { return 17; }

    return 42;
}
"""

I64_MIN_EXACT_SRC = """\
fn check_min(x: i64) -> i32 {
    if x < 0i64 && (x + 1i64) == -9223372036854775807i64 {
        return 1;
    }
    return 0;
}

fn main() -> i32 {
    let neg_max: i64 = -9223372036854775807i64;
    let a: i64 = neg_max - 1i64;
    let b: i64 = 0x8000000000000000u64 as i64;
    let c: i64 = 0xFFFFFFFFFFFFFFFFu64 as i64;
    if check_min(a) != 1 { return 1; }
    if check_min(b) != 1 { return 2; }
    if c != -1i64 { return 3; }
    if (a & b) != a { return 4; }
    if (a | b) != b { return 5; }
    if (a ^ b) != 0i64 { return 6; }
    return 0;
}
"""


class TestNativeX8664I64MinLiteralParity(Stage1TestCase):
    work_prefix = "fmx_i64_min_parity_"
    detect_c_std = True
    _native_emitter: Path | None = None

    def _get_native_emitter(self) -> Path:
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        emit_c = self.work / "fcore_to_x86_64.c"
        res = run_cmd([str(self.stage1), str(NATIVE_EMITTER_FMX), str(emit_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = self.work / f"fcore_to_x86_64{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, "-pipe", self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(emit_c), str(RUNTIME_C), "-pthread", "-o", str(exe)]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._native_emitter = exe
        return exe

    def _assert_c23_vs_native(self, stem: str, source: str, expected_rc: int, require_i64_min_imm: bool = False) -> None:
        src = self.write_file(f"{stem}.fmx", source)

        c_out = self.work / f"{stem}.c"
        res = run_cmd([str(self.stage1), str(src), str(c_out)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_bin = self.work / f"{stem}_c23{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, "-pipe", self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(c_out), str(RUNTIME_C), "-pthread", "-o", str(c_bin)]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(c_run.returncode, expected_rc, f"{stem} C23 rc={c_run.returncode} != {expected_rc}")

        if not IS_LINUX_X86_64:
            self.skipTest("Native x86-64 SysV execution requires Linux x86_64")

        fcore = self.work / f"{stem}.fcore"
        res = run_cmd([str(self.stage1), "emit-fcore-v2", str(src), str(fcore)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        fcore_text = fcore.read_text(encoding="utf-8")

        emitter = self._get_native_emitter()
        for opt_flag in ("--O0", "--O2"):
            with self.subTest(stem=stem, opt=opt_flag):
                asm_proc = subprocess.run(
                    [str(emitter), opt_flag],
                    input=fcore_text,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
                self.assertNotIn("movabsq $-,", asm_proc.stdout)
                if require_i64_min_imm:
                    self.assertIn("movabsq $-9223372036854775808,", asm_proc.stdout)
                asm_path = self.work / f"{stem}_{opt_flag.strip('-')}.s"
                asm_path.write_text(asm_proc.stdout, encoding="utf-8")
                nat_bin = self.work / f"{stem}_{opt_flag.strip('-')}{EXE_SUFFIX}"
                link = run_cmd([self.cc, "-pipe", str(asm_path), "-o", str(nat_bin)])
                self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(
                    nat_run.returncode,
                    c_run.returncode,
                    f"{stem} native {opt_flag} rc={nat_run.returncode} != C23 rc={c_run.returncode}",
                )
                self.assertEqual(nat_run.stdout, c_run.stdout, f"{stem} native {opt_flag} stdout mismatch")

    def test_high_bit_u64_and_bitwise_shift_cmp_parity(self) -> None:
        self._assert_c23_vs_native("high_bit_u64", HIGH_BIT_U64_SRC, expected_rc=42, require_i64_min_imm=True)

    def test_i64_min_exact_boundary_parity(self) -> None:
        self._assert_c23_vs_native("i64_min_exact", I64_MIN_EXACT_SRC, expected_rc=0, require_i64_min_imm=True)


if __name__ == "__main__":
    unittest.main()
