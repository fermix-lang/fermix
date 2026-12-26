"""Regression tests for F-Core v2 i64::MIN folding and unsigned integer typing.

Verifies:
1. `-9223372036854775807i64 - 1i64` folds to `ConstInt(-9223372036854775808)` in
   `emit-fcore-v2` (and preserves the full `- 1i64` subtraction when un-folded
   in Table 3), matching across C23 and native x86-64 `--O0`/`--O2`.
2. `emit-fcore-v2` preserves `Prim(u64)`, `Prim(u32)`, `Prim(u16)`, `Prim(u8)`,
   and `Prim(usize)` in Table 1 and Table 3 for suffixed literals, typed locals,
   casts, and `>>` shift expressions instead of erasing them to `Prim(i64)`.
3. C23 and native x86-64 (`--O0`/`--O2`) execution parity for unsigned
   comparisons (`<`, `<=`, `>`, `>=`), logical right shift (`>>`), and
   unsigned division/modulo (`/`, `%`) on `u64` values with the high bit set.
"""

from __future__ import annotations

import platform
import re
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

I64_MIN_FOLD_SRC = """\
fn main() -> i32 {
    let a: i64 = -9223372036854775807i64 - 1i64;
    let b: i64 = -9223372036854775807 - 1;
    let neg_max: i64 = -9223372036854775807i64;
    if a != b { return 1; }
    if a != -9223372036854775807i64 - 1i64 { return 2; }
    if a == neg_max { return 3; }
    if (a + 1i64) != neg_max { return 4; }
    return 0;
}
"""

U64_SIGNEDNESS_SRC = """\
fn main() -> i32 {
    let hi: u64 = 0x8000000000000000u64;
    let all1: u64 = 0xFFFFFFFFFFFFFFFFu64;
    let u32_v: u32 = 1u32;
    let u16_v: u16 = 2u16;
    let u8_v: u8 = 3u8;
    let usz_v: usize = 4usize;

    if !(hi > 0u64) { return 1; }
    if !(all1 > 1u64) { return 2; }
    if (hi >> 63) != 1u64 { return 3; }
    if (u32_v as i32) + (u16_v as i32) + (u8_v as i32) + (usz_v as i32) != 10 { return 4; }
    if !(0u64 < hi) { return 5; }
    if !(hi <= all1) { return 6; }
    if !(all1 >= hi) { return 7; }
    if (hi / 2u64) != 0x4000000000000000u64 { return 8; }
    if (all1 % 10u64) != 5u64 { return 9; }
    if (all1 / 10u64) != 1844674407370955161u64 { return 10; }
    return 0;
}
"""


class TestFcoreV2U64AndI64MinParity(Stage1TestCase):
    work_prefix = "fmx_fcore_v2_u64_i64_min_"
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

    def _emit_fcore_and_run_c23(self, stem: str, source: str) -> tuple[str, int]:
        src = self.write_file(f"{stem}.fmx", source)
        fcore = self.work / f"{stem}.fcore"
        res = run_cmd([str(self.stage1), "emit-fcore-v2", str(src), str(fcore)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        fcore_text = fcore.read_text(encoding="utf-8")

        c_out = self.work / f"{stem}.c"
        res = run_cmd([str(self.stage1), str(src), str(c_out)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_bin = self.work / f"{stem}_c23{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, "-pipe", self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(c_out), str(RUNTIME_C), "-pthread", "-o", str(c_bin)]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
        return fcore_text, c_run.returncode

    def _run_native(self, stem: str, fcore_text: str, opt_flag: str) -> int:
        emitter = self._get_native_emitter()
        asm_proc = subprocess.run(
            [str(emitter), opt_flag],
            input=fcore_text,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
        asm_path = self.work / f"{stem}_{opt_flag.strip('-')}.s"
        asm_path.write_text(asm_proc.stdout, encoding="utf-8")
        nat_bin = self.work / f"{stem}_{opt_flag.strip('-')}{EXE_SUFFIX}"
        link = run_cmd([self.cc, "-pipe", str(asm_path), "-o", str(nat_bin)])
        self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
        nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
        return nat_run.returncode

    def test_i64_min_suffixed_sub_fold_and_native_parity(self) -> None:
        fcore_text, c_rc = self._emit_fcore_and_run_c23("i64_min_fold", I64_MIN_FOLD_SRC)
        self.assertEqual(c_rc, 0)
        self.assertIn("CORE_LET a = const_i64(-9223372036854775808)", fcore_text)
        self.assertIn("CORE_LET b = const_i64(-9223372036854775808)", fcore_text)
        self.assertIn("CORE_LET neg_max = const_i64(-9223372036854775807)", fcore_text)
        self.assertIn("ConstInt(-9223372036854775808)", fcore_text)
        self.assertIn("fmx_wrap_sub_i64(fmx_wrap_neg_i64((int64_t)9223372036854775807LL), (int64_t)1)", fcore_text)
        self.assertNotIn("CORE_LET a = const_i64(-9223372036854775807)", fcore_text)

        if not IS_LINUX_X86_64:
            self.skipTest("Native x86-64 SysV execution requires Linux x86_64")
        for opt_flag in ("--O0", "--O2"):
            with self.subTest(opt=opt_flag):
                nat_rc = self._run_native("i64_min_fold", fcore_text, opt_flag)
                self.assertEqual(nat_rc, c_rc, f"native {opt_flag} rc={nat_rc} != C23 rc={c_rc}")

    def test_fcore_v2_preserves_unsigned_primitive_types_and_c23(self) -> None:
        fcore_text, c_rc = self._emit_fcore_and_run_c23("u64_signedness", U64_SIGNEDNESS_SRC)
        self.assertEqual(c_rc, 0)

        for prim in ("u64", "u32", "u16", "u8", "usize"):
            self.assertIn(f"Prim({prim})", fcore_text, f"missing Prim({prim}) in Table 1")

        m_u64 = re.search(r"type\[(\d+)\] = Prim\(u64\)", fcore_text)
        self.assertIsNotNone(m_u64, f"Prim(u64) missing from:\n{fcore_text}")
        u64_tid = m_u64.group(1)
        self.assertIn(f": type[{u64_tid}] = ConstInt(-9223372036854775808)", fcore_text)
        self.assertIn(f": type[{u64_tid}] = Ident(hi)", fcore_text)
        self.assertIn(f": type[{u64_tid}] = Ident(all1)", fcore_text)
        self.assertRegex(fcore_text, rf"expr\[\d+\] : type\[{u64_tid}\] = BinOp\(op=44,")

    def test_native_u64_unsigned_cmp_and_shr_parity(self) -> None:
        if not IS_LINUX_X86_64:
            self.skipTest("Native x86-64 SysV execution requires Linux x86_64")
        fcore_text, c_rc = self._emit_fcore_and_run_c23("u64_native", U64_SIGNEDNESS_SRC)
        self.assertEqual(c_rc, 0)
        for opt_flag in ("--O0", "--O2"):
            with self.subTest(opt=opt_flag):
                nat_rc = self._run_native("u64_native", fcore_text, opt_flag)
                self.assertEqual(nat_rc, c_rc, f"native {opt_flag} rc={nat_rc} != C23 rc={c_rc}")


if __name__ == "__main__":
    unittest.main()
