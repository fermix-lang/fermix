"""Differential contract test: C23 vs native x86-64 sub-word arrays, struct arrays, inout params, and tiny struct ABI."""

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

TINY_STRUCT_SRC = """\
struct Tiny { b: u8 }
fn bump(t: Tiny) -> Tiny { return Tiny.{ b: t.b + 5u8 }; }
fn main() -> i32 {
    let t: Tiny = Tiny.{ b: 12u8 };
    return bump(t).b as i32;
}
"""

SUBWORD_U8_ARRAY_SRC = """\
fn main() -> i32 {
    var a: [u8; 4] = [1u8, 2u8, 3u8, 4u8];
    a[2] = 13u8;
    return (a[0] + a[1] + a[2] + a[3]) as i32;
}
"""

SUBWORD_U16_ARRAY_SRC = """\
fn main() -> i32 {
    var b: [u16; 3] = [10u16, 20u16, 30u16];
    b[1] = 25u16;
    return (b[0] + b[1] + b[2]) as i32;
}
"""

STRUCT_ARRAY_SRC = """\
struct Item { id: i64, weight: i64 }
fn main() -> i32 {
    let items: [Item; 2] = [Item.{ id: 10, weight: 20 }, Item.{ id: 30, weight: 40 }];
    return (items[0].id + items[1].weight) as i32;
}
"""

INOUT_SCALAR_SRC = """\
fn inc_by(inout x: i64, delta: i64) { x += delta; }
fn main() -> i32 {
    var v: i64 = 10;
    inc_by(inout v, 15);
    inc_by(inout v, 17);
    return v as i32;
}
"""

INOUT_STRUCT_SRC = """\
struct Counter { val: i64, step: i64 }
fn tick(inout c: Counter) { c.val += c.step; }
fn main() -> i32 {
    var c: Counter = Counter.{ val: 10, step: 8 };
    tick(inout c);
    tick(inout c);
    return c.val as i32;
}
"""

CASES = (
    ("tiny_struct_u8", TINY_STRUCT_SRC, 17),
    ("subword_u8_array", SUBWORD_U8_ARRAY_SRC, 20),
    ("subword_u16_array", SUBWORD_U16_ARRAY_SRC, 65),
    ("struct_array", STRUCT_ARRAY_SRC, 50),
    ("inout_scalar", INOUT_SCALAR_SRC, 42),
    ("inout_struct", INOUT_STRUCT_SRC, 26),
)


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
class TestNativeX86_64MemAbiParity(Stage1TestCase):
    work_prefix = "fmx_native_memabi_"
    detect_c_std = True

    def test_c23_and_native_x86_64_mem_abi_parity(self) -> None:
        emitter = _build_native_emitter(self.stage1, self.cc, self.c_std, self.work)
        for name, source, expected in CASES:
            with self.subTest(case=name):
                src = self.write_file(f"{name}.fmx", source)

                c_out = self.work / f"{name}.c"
                res = run_cmd([str(self.stage1), str(src), str(c_out)], check=False)
                self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
                c_bin = self.work / f"{name}_c23{EXE_SUFFIX}"
                res = run_cmd(
                    [self.cc, self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(c_out), str(RUNTIME_C), "-pthread", "-o", str(c_bin)],
                    check=False,
                )
                self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
                c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(c_run.returncode, expected, f"{name} C23 rc={c_run.returncode} != {expected}")

                fcore = self.work / f"{name}.fcore"
                res = run_cmd([str(self.stage1), "emit-fcore-v2", str(src), str(fcore)], check=False)
                self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
                fcore_text = fcore.read_text(encoding="utf-8")

                for opt_flag in ("--O0", "--O2"):
                    with self.subTest(case=name, opt=opt_flag):
                        asm_proc = subprocess.run(
                            [str(emitter), opt_flag],
                            input=fcore_text,
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
                        asm_path = self.work / f"{name}_{opt_flag.strip('-')}.s"
                        asm_path.write_text(asm_proc.stdout, encoding="utf-8")
                        nat_bin = self.work / f"{name}_{opt_flag.strip('-')}{EXE_SUFFIX}"
                        link = run_cmd([self.cc, str(asm_path), "-o", str(nat_bin)], check=False)
                        self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                        nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                        self.assertEqual(
                            nat_run.returncode,
                            c_run.returncode,
                            f"{name} native {opt_flag} rc={nat_run.returncode} != c23 rc={c_run.returncode}",
                        )
                        self.assertEqual(
                            nat_run.stdout,
                            c_run.stdout,
                            f"{name} native {opt_flag} stdout={nat_run.stdout!r} != c23 stdout={c_run.stdout!r}",
                        )


if __name__ == "__main__":
    unittest.main()
