"""Differential contract test: C23 vs native x86-64 compound bitwise/shift call args."""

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

BITWISE_CALL_ARGS_SRC = """\
fn id_u32(mask: u32) -> u32 {
    return mask;
}

fn id_u64(mask: u64) -> u64 {
    return mask;
}

fn mix2_u32(x: u32, y: u32) -> u32 {
    return (x ^ y) + (x & y);
}

fn main() -> i32 {
    let a: u32 = 1;
    let b: u32 = 2;

    let m1: u32 = id_u32((1u32 << 0) | (1u32 << 2) | (1u32 << 5));
    let m2: u32 = id_u32((1 << 0) | (1 << 2) | (1 << 5));
    let m3: u32 = id_u32((a << 1) | (b << 2));
    let m4: u32 = id_u32(((a << 2) | (b << 3)) ^ (1u32 << 0));
    let m5: u32 = id_u32(((1u32 << 0) | (1u32 << 2) | (1u32 << 5)) & 0x25u32);
    let m6: u32 = id_u32((0b101u32 << 1) | (0o7u32 << 4));
    let m7: u64 = id_u64((1u64 << 0) | (1u64 << 5) | (1u64 << 29));
    let m8: u32 = mix2_u32((1u32 << 0) | (1u32 << 3), (a << 2) | (b << 1));

    if m1 != 37u32 { return 1; }
    if m2 != 37u32 { return 2; }
    if m3 != 10u32 { return 3; }
    if m4 != 21u32 { return 4; }
    if m5 != 37u32 { return 5; }
    if m6 != 122u32 { return 6; }
    if m7 != 536870945u64 { return 7; }
    if m8 != 13u32 { return 8; }
    return 0;
}
"""


def _build_native_emitter(stage1: Path, cc: str, c_std: str, work: Path) -> Path:
    emit_c = work / "fcore_to_x86_64.c"
    res = run_cmd([str(stage1), str(NATIVE_EMITTER_FMX), str(emit_c)], check=False)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to emit fcore_to_x86_64.c:\n{res.stderr or res.stdout}")
    exe = work / f"fcore_to_x86_64{EXE_SUFFIX}"
    res = run_cmd(
        [cc, c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(emit_c), str(RUNTIME_C), "-pthread", "-o", str(exe)],
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed to compile fcore_to_x86_64:\n{res.stderr or res.stdout}")
    return exe


@unittest.skipUnless(
    sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64"),
    "Native x86-64 SysV execution test requires Linux x86_64",
)
class TestNativeX86_64BitwiseCallArgs(Stage1TestCase):
    work_prefix = "fmx_native_bitor_"
    detect_c_std = True

    def test_c23_and_native_x86_64_parity(self) -> None:
        src = self.write_file("bitwise_call_args.fmx", BITWISE_CALL_ARGS_SRC)

        # C23 reference run
        c_out = self.work / "bitwise_call_args.c"
        res = run_cmd([str(self.stage1), str(src), str(c_out)], check=False)
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_bin = self.work / f"bitwise_call_args_c23{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(c_out), str(RUNTIME_C), "-pthread", "-o", str(c_bin)],
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(c_run.returncode, 0, f"C23 failed with rc={c_run.returncode}")

        # Emit F-Core v2 and compile with native x86-64 backend at both --O0 and --O2
        fcore = self.work / "bitwise_call_args.fcore"
        res = run_cmd([str(self.stage1), "emit-fcore-v2", str(src), str(fcore)], check=False)
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        fcore_text = fcore.read_text(encoding="utf-8")

        emitter = _build_native_emitter(self.stage1, self.cc, self.c_std, self.work)
        for opt_flag in ("--O0", "--O2"):
            with self.subTest(opt=opt_flag):
                asm_proc = subprocess.run(
                    [str(emitter), opt_flag],
                    input=fcore_text,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
                asm_path = self.work / f"bitwise_call_args_{opt_flag.strip('-')}.s"
                asm_path.write_text(asm_proc.stdout, encoding="utf-8")
                nat_bin = self.work / f"bitwise_call_args_{opt_flag.strip('-')}{EXE_SUFFIX}"
                link = run_cmd([self.cc, str(asm_path), "-o", str(nat_bin)], check=False)
                self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(nat_run.returncode, c_run.returncode, f"native {opt_flag} rc={nat_run.returncode} != c23 rc={c_run.returncode}")


if __name__ == "__main__":
    unittest.main()
