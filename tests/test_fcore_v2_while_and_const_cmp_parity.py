"""Differential C23-vs-native x86-64 parity tests for emit-fcore-v2.

Verifies two F-Core v2 lowering contracts with pure ``unittest``:
1. Single and nested ``while`` loops with ``break`` and ``continue`` lower to
   real loop-exit / loop-header control flow (never bare ``CORE_VALUE break`` or
   ``CORE_VALUE continue``) and match C23 at native ``--O0`` and ``--O2``.
2. Parenthesized / constant-folded binary expressions on the LHS of comparisons
   (including signed division and modulo such as ``(-7 / 2) != -3`` and
   ``(-7 % 2) != -1``) preserve the full comparison in ``CORE_BRANCH`` and
   match C23 at native ``--O0`` and ``--O2``.
"""

from __future__ import annotations

import os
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

SINGLE_WHILE_SRC = """\
fn single_while() -> i64 {
    var acc: i64 = 0;
    var i: i64 = 0;
    while i < 12 {
        i += 1;
        if (i % 2) == 0 {
            continue;
        }
        if i == 9 {
            break;
        }
        acc += i;
    }
    return acc;
}

fn main() -> i32 {
    return single_while() as i32;
}
"""

NESTED_WHILE_SRC = """\
fn nested_while() -> i64 {
    var total: i64 = 0;
    var i: i64 = 0;
    while i < 6 {
        i += 1;
        if i == 2 {
            continue;
        }
        var j: i64 = 0;
        while j < 6 {
            j += 1;
            if j == 3 {
                continue;
            }
            if j == 5 {
                break;
            }
            total += i * j;
        }
        if i == 4 {
            break;
        }
    }
    return total;
}

fn main() -> i32 {
    return (nested_while() % 250) as i32;
}
"""

WHILE_ELSE_CTRL_SRC = """\
fn branch_ctrl() -> i64 {
    var acc: i64 = 0;
    var i: i64 = 0;
    while i < 10 {
        i += 1;
        if i == 3 {
            continue;
        } else if i == 7 {
            break;
        } else {
            acc += i;
        }
        acc += 1;
    }
    return acc;
}

fn main() -> i32 {
    return branch_ctrl() as i32;
}
"""

CONST_DIV_MOD_CMP_SRC = """\
fn check_signed_div_mod() -> i64 {
    if (-7 / 2) != -3 { return 1; }
    if (-7 % 2) != -1 { return 2; }
    if (7 / -2) != -3 { return 3; }
    if (-7 / -2) != 3 { return 4; }
    if (7 % -2) != 1 { return 5; }
    if (-7 % -2) != -1 { return 6; }
    if (7 / -2) == -3 {
        if (-7 / 2) == -3 {
            if (-7 % 2) == -1 {
                return 0;
            }
        }
    }
    return 7;
}

fn main() -> i32 {
    return check_signed_div_mod() as i32;
}
"""


class TestFcoreV2WhileAndConstCmpParity(Stage1TestCase):
    work_prefix = "fmx_fc2_while_cmp_"
    detect_c_std = True
    _native_emitter: Path | None = None
    _fresh_stage1: Path | None = None

    def _get_fresh_stage1(self) -> Path:
        for env_key in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
            env_bin = os.environ.get(env_key)
            if env_bin and Path(env_bin).is_file():
                return Path(env_bin)
        if self._fresh_stage1 is not None and self._fresh_stage1.is_file():
            return self._fresh_stage1
        stage1_fmx = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
        stage1_c = self.work / "stage1_boot.c"
        res = run_cmd([str(self.stage1), str(stage1_fmx), str(stage1_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = self.work / f"stage1_boot{EXE_SUFFIX}"
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(stage1_c),
                str(RUNTIME_C),
                "-pthread",
                "-o",
                str(exe),
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._fresh_stage1 = exe
        return exe

    def _get_native_emitter(self) -> Path:
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        emit_c = self.work / "fcore_to_x86_64.c"
        res = run_cmd([str(self.stage1), str(NATIVE_EMITTER_FMX), str(emit_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = self.work / f"fcore_to_x86_64{EXE_SUFFIX}"
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(emit_c),
                str(RUNTIME_C),
                "-pthread",
                "-o",
                str(exe),
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._native_emitter = exe
        return exe

    def _compile_and_run_c23(self, name: str, src: str) -> int:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(src, encoding="utf-8")
        c_out = self.work / f"{name}.c"
        stage1 = self._get_fresh_stage1()
        res = run_cmd([str(stage1), str(fmx), str(c_out)])
        self.assertEqual(res.returncode, 0, f"C23 emit failed for {name}: {res.stderr or res.stdout}")
        exe = self.work / f"{name}_c23{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, "-pipe", self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(c_out), str(RUNTIME_C), "-pthread", "-o", str(exe)]
        )
        self.assertEqual(res.returncode, 0, f"C23 gcc failed for {name}: {res.stderr or res.stdout}")
        run_res = run_cmd([str(exe)])
        return run_res.returncode

    def _emit_fcore_v2(self, name: str, src: str) -> Path:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(src, encoding="utf-8")
        fcore = self.work / f"{name}.fcore"
        stage1 = self._get_fresh_stage1()
        res = run_cmd([str(stage1), "emit-fcore-v2", str(fmx), str(fcore)])
        self.assertEqual(res.returncode, 0, f"emit-fcore-v2 failed for {name}: {res.stderr or res.stdout}")
        return fcore

    def _compile_and_run_native(self, name: str, fcore: Path, opt_flag: str) -> int:
        emitter = self._get_native_emitter()
        asm_out = self.work / f"{name}_{opt_flag.strip('-')}.s"
        with fcore.open("r", encoding="utf-8") as fin:
            res = subprocess.run(
                [str(emitter), opt_flag],
                stdin=fin,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        self.assertEqual(res.returncode, 0, f"native emit ({opt_flag}) failed for {name}: {res.stderr or res.stdout}")
        asm_out.write_text(res.stdout, encoding="utf-8")
        exe = self.work / f"{name}_{opt_flag.strip('-')}{EXE_SUFFIX}"
        res = run_cmd([self.cc, "-pipe", "-no-pie", str(asm_out), "-o", str(exe)])
        self.assertEqual(res.returncode, 0, f"native assemble/link ({opt_flag}) failed for {name}: {res.stderr or res.stdout}")
        run_res = run_cmd([str(exe)])
        return run_res.returncode

    def _assert_parity(self, name: str, src: str, expected_rc: int) -> str:
        c23_rc = self._compile_and_run_c23(name, src)
        self.assertEqual(c23_rc, expected_rc, f"{name}: C23 returned {c23_rc}, expected {expected_rc}")
        fcore = self._emit_fcore_v2(name, src)
        fcore_text = fcore.read_text(encoding="utf-8")
        if IS_LINUX_X86_64:
            for opt_flag in ("--O0", "--O2"):
                nat_rc = self._compile_and_run_native(name, fcore, opt_flag)
                self.assertEqual(nat_rc, c23_rc, f"{name}: native {opt_flag} returned {nat_rc}, expected C23={c23_rc}")
        return fcore_text

    def test_single_while_break_continue_parity(self) -> None:
        # odd values < 9: 1 + 3 + 5 + 7 = 16
        fcore_text = self._assert_parity("single_while", SINGLE_WHILE_SRC, 16)
        self.assertNotIn("CORE_VALUE break", fcore_text)
        self.assertNotIn("CORE_VALUE continue", fcore_text)

    def test_nested_while_break_continue_parity(self) -> None:
        # i in {1, 3, 4} (skip 2, break after 4), j in {1, 2, 4} (skip 3, break at 5)
        # sum(i) = 8, sum(j) = 7 -> 8 * 7 = 56
        fcore_text = self._assert_parity("nested_while", NESTED_WHILE_SRC, 56)
        self.assertNotIn("CORE_VALUE break", fcore_text)
        self.assertNotIn("CORE_VALUE continue", fcore_text)

    def test_while_else_if_break_continue_parity(self) -> None:
        # i=1: +1+1=2; i=2: +2+1=3; i=3: continue; i=4: +4+1=5; i=5: +5+1=6; i=6: +6+1=7; i=7: break
        # total = 2+3+5+6+7 = 23
        fcore_text = self._assert_parity("while_else_ctrl", WHILE_ELSE_CTRL_SRC, 23)
        self.assertNotIn("CORE_VALUE break", fcore_text)
        self.assertNotIn("CORE_VALUE continue", fcore_text)

    def test_signed_div_mod_const_cmp_parity(self) -> None:
        fcore_text = self._assert_parity("const_div_mod_cmp", CONST_DIV_MOD_CMP_SRC, 0)
        self.assertNotIn("CORE_BRANCH const_i64(-3)", fcore_text)
        self.assertNotIn("CORE_BRANCH const_i64(-1)", fcore_text)
        self.assertNotIn("CORE_BRANCH const_i64(3)", fcore_text)
        self.assertNotIn("CORE_BRANCH const_i64(1)", fcore_text)


if __name__ == "__main__":
    unittest.main()
