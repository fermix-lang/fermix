"""Differential contract test: C23 vs native x86-64 value-producing if-expressions."""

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

IF_EXPR_PARITY_SRC = """\
fn id_i32(v: i32) -> i32 {
    return v;
}

fn pick_pair(a: i32, b: i32) -> i32 {
    return a * 10 + b;
}

fn simple_if(cond: i32, a: i32, b: i32) -> i32 {
    let x: i32 = if cond != 0 { a } else { b };
    return x;
}

fn chained_if(n: i32) -> i32 {
    let cls: i32 = if n < 0 { -1 } else if n == 0 { 0 } else if n < 10 { 1 } else { 2 };
    return cls;
}

fn nested_if(a: i32, b: i32) -> i32 {
    let x: i32 = if a > 0 {
        if b > 0 { 11 } else { 12 }
    } else {
        if b > 0 { 21 } else { 22 }
    };
    return x;
}

fn loop_acc_if(limit: i32) -> i32 {
    var acc: i32 = 0;
    var i: i32 = 0;
    while i < limit {
        let step: i32 = if (i % 2) == 0 { 3 } else { 5 };
        acc = acc + step;
        i = i + 1;
    }
    return acc;
}

fn bit_mask_loop(limit: i32) -> i32 {
    var acc: i32 = 0;
    var i: i32 = 0;
    while i < limit {
        let bit: i32 = if (i % 2) == 0 { 1 } else { 0 };
        acc = acc + (bit << (i % 6));
        i = i + 1;
    }
    return acc;
}

fn main() -> i32 {
    let s1: i32 = simple_if(1, 42, 7);
    let s2: i32 = simple_if(0, 42, 7);

    let c1: i32 = chained_if(-5);
    let c2: i32 = chained_if(0);
    let c3: i32 = chained_if(4);
    let c4: i32 = chained_if(10);

    let n1: i32 = nested_if(1, 1);
    let n2: i32 = nested_if(1, -1);
    let n3: i32 = nested_if(-1, 1);
    let n4: i32 = nested_if(-1, -1);

    let l1: i32 = loop_acc_if(6);
    let l2: i32 = bit_mask_loop(6);

    let a1: i32 = id_i32(if s1 == 42 { 9 } else { 0 });
    let a2: i32 = pick_pair(if s2 == 7 { 3 } else { 1 }, if c4 == 2 { 4 } else { 8 });

    if s1 != 42 { return 1; }
    if s2 != 7 { return 2; }
    if c1 != -1 { return 3; }
    if c2 != 0 { return 4; }
    if c3 != 1 { return 5; }
    if c4 != 2 { return 6; }
    if n1 != 11 { return 7; }
    if n2 != 12 { return 8; }
    if n3 != 21 { return 9; }
    if n4 != 22 { return 10; }
    if l1 != 24 { return 11; }
    if l2 != 21 { return 12; }
    if a1 != 9 { return 13; }
    if a2 != 34 { return 14; }

    return (s1 + s2 + c1 + c2 + c3 + c4 + n1 + n2 + n3 + n4 + l1 + l2 + a1 + a2) % 127;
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
class TestNativeX86_64IfExprParity(Stage1TestCase):
    work_prefix = "fmx_native_ifexpr_"
    detect_c_std = True

    def test_c23_and_native_x86_64_parity(self) -> None:
        src = self.write_file("if_expr_parity.fmx", IF_EXPR_PARITY_SRC)

        # C23 reference run
        c_out = self.work / "if_expr_parity.c"
        res = run_cmd([str(self.stage1), str(src), str(c_out)], check=False)
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_bin = self.work / f"if_expr_parity_c23{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(c_out), str(RUNTIME_C), "-pthread", "-o", str(c_bin)],
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
        self.assertGreaterEqual(c_run.returncode, 15, f"C23 assertion failed with rc={c_run.returncode}")

        # Emit F-Core v2 and compile with native x86-64 backend at both --O0 and --O2
        fcore = self.work / "if_expr_parity.fcore"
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
                asm_path = self.work / f"if_expr_parity_{opt_flag.strip('-')}.s"
                asm_path.write_text(asm_proc.stdout, encoding="utf-8")
                nat_bin = self.work / f"if_expr_parity_{opt_flag.strip('-')}{EXE_SUFFIX}"
                link = run_cmd([self.cc, str(asm_path), "-o", str(nat_bin)], check=False)
                self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(
                    nat_run.returncode,
                    c_run.returncode,
                    f"native {opt_flag} rc={nat_run.returncode} != c23 rc={c_run.returncode}",
                )
                self.assertEqual(
                    nat_run.stdout,
                    c_run.stdout,
                    f"native {opt_flag} stdout={nat_run.stdout!r} != c23 stdout={c_run.stdout!r}",
                )


if __name__ == "__main__":
    unittest.main()
