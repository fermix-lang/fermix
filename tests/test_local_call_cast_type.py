#!/usr/bin/env python3
"""Regression tests for unannotated local `let`/`var` bindings initialized from
direct calls, method calls, index expressions, or parenthesized expressions
followed by a cast (`as T`), binary op, or postfix chain.

Covers the bare-metal `fermix-os` `read_le64` trap where:
    let lo = read_le32(addr) as u64;
    let hi = read_le32(addr + 4) as u64;
    return lo | (hi << 32);
previously recorded `lo` and `hi` in `locals` as `u32` (ignoring `as u64`),
causing `c23_ir_emit_shift` to emit an unconditionally trapping `32 >= 32`
`FMX_TRAP_ARITH` guard and truncate the result to `uint32_t`.
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import EXE_SUFFIX, Stage1TestCase, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import EXE_SUFFIX, Stage1TestCase, run_cmd


class LocalCallCastTypeTests(Stage1TestCase):
    work_prefix = "fermix_local_call_cast_type_"

    def _emit_freestanding_compile_and_run(
        self,
        stem: str,
        lib_source: str,
        driver_c: str,
        *,
        expected_rc: int = 0,
    ) -> str:
        fmx_path = self.write_file(f"{stem}.fmx", lib_source)
        out_prefix = self.work / stem
        c_path = self.work / f"{stem}.c"
        h_path = self.work / f"{stem}.h"

        chk = self.run_fmx("check", str(fmx_path))
        self.assertEqual(
            chk.returncode,
            0,
            f"[{stem}] check failed (rc={chk.returncode}):\nstdout:\n{chk.stdout}\nstderr:\n{chk.stderr}",
        )
        em = self.run_fmx("emit", "--lib", "--profile=freestanding", str(fmx_path), str(out_prefix))
        self.assertEqual(
            em.returncode,
            0,
            f"[{stem}] emit --lib --profile=freestanding failed:\nstdout:\n{em.stdout}\nstderr:\n{em.stderr}",
        )
        c_text = c_path.read_text(encoding="utf-8")
        self.assertTrue(h_path.is_file(), f"Missing generated header: {h_path}")

        drv_path = self.write_file(f"{stem}_driver.c", driver_c)
        exe_path = self.work / f"{stem}{EXE_SUFFIX}"

        cc_res = run_cmd(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-fwrapv",
                f"-I{self.work}",
                str(c_path),
                str(drv_path),
                "-o",
                str(exe_path),
            ],
            cwd=self.work,
        )
        self.assertEqual(cc_res.returncode, 0, f"C compile failed:\n{cc_res.stdout}\n{cc_res.stderr}")

        run_res = run_cmd([str(exe_path)], cwd=self.work)
        self.assertEqual(
            run_res.returncode,
            expected_rc,
            f"Expected exit {expected_rc}, got {run_res.returncode}:\n{run_res.stdout}\n{run_res.stderr}",
        )
        return c_text

    def test_freestanding_read_le64_call_cast_u64_shift(self) -> None:
        lib_src = """\
module local_call_cast_le64;

fn read_le32_mock(sel: u32) -> u32 {
    if sel == 0 {
        return 0x78563412;
    }
    return 0xF0DEBC9A;
}

export "C" fn read_le64_demo(base: u32) -> u64 {
    let lo = read_le32_mock(base) as u64;
    let hi = read_le32_mock(base + 1) as u64;
    return lo | (hi << 32);
}

export "C" fn direct_call_u32_no_cast(sel: u32) -> u32 {
    let y = read_le32_mock(sel);
    return y + 1;
}
"""
        driver_c = """\
#include <stdint.h>
#include <stdlib.h>
#include "read_le64_cast.h"

void fermix_trap_code(uint32_t code) {
    exit((int)(100u + code));
}

int main(void) {
    uint64_t got = read_le64_demo(0u);
    if (got != UINT64_C(0xF0DEBC9A78563412)) {
        return 1;
    }
    uint32_t y = direct_call_u32_no_cast(0u);
    if (y != UINT32_C(0x78563413)) {
        return 2;
    }
    return 0;
}
"""
        c_text = self._emit_freestanding_compile_and_run("read_le64_cast", lib_src, driver_c)
        self.assertIn("((int64_t)64)", c_text)
        self.assertNotIn(">= ((int64_t)32)", c_text)
        self.assertNotIn("return ((uint32_t)((lo)", c_text)
        self.assertIn("uint32_t y = read_le32_mock(sel);", c_text)

    def test_call_cast_siblings_postfix_and_binops(self) -> None:
        src = """\
module local_call_cast_misc;

struct Item {
    field: u32,
}

struct Dev {
    val: u32,
}

impl Dev {
    fn read_le32(self: Dev, off: u32) -> u32 {
        return self.val + off;
    }
}

fn read_u32(v: u32) -> u32 {
    return v;
}

fn get_item(v: u32) -> Item {
    return Item.{ field: v };
}

fn main() -> i32 {
    let dev = Dev.{ val: 100 };
    var buf: [u32; 4] = [10, 20, 30, 40];
    let y = read_u32(7);
    let z = get_item(11).field;
    let w = get_item(19).field as u64;
    let hi_method = dev.read_le32(5) as u64;
    let hi_index = buf[1] as u64;
    let hi_paren = (read_u32(23)) as u64;
    let masked = read_u32(0x12345) & 0xFFFF;
    let shifted = (read_u32(3) as u64) << 32;
    let s = (w << 32) | (z as u64);
    let b = read_u32(5) == 5;
    if y == 7
        && b
        && masked == 0x2345
        && shifted == ((3 as u64) << 32)
        && ((hi_method << 32) | 1) == (((105 as u64) << 32) | 1)
        && ((hi_index << 32) | 2) == (((20 as u64) << 32) | 2)
        && ((hi_paren << 32) | 3) == (((23 as u64) << 32) | 3)
        && s == (((19 as u64) << 32) | (11 as u64)) {
        return 0;
    }
    return 1;
}
"""
        c_text, _ = self.check_emit_compile_run(
            "call_cast_misc",
            src,
            link_runtime=False,
            extra_cflags=["-O2"],
            expected_rc=0,
        )
        self.assertIn("uint32_t y = read_u32(7);", c_text)
        self.assertIn("uint32_t z = get_item(11).field;", c_text)
        self.assertIn("uint64_t w = ((uint64_t)(get_item(19).field));", c_text)
        self.assertIn("uint64_t hi_method = ((uint64_t)(Dev_read_le32(dev, 5)));", c_text)
        self.assertIn("uint64_t hi_index = ((uint64_t)(buf[", c_text)
        self.assertIn("uint64_t hi_paren = ((uint64_t)((read_u32(23))));", c_text)
        self.assertIn("uint32_t masked =", c_text)
        self.assertIn("uint64_t shifted =", c_text)
        self.assertIn("bool b =", c_text)
        self.assertNotIn(">= ((int64_t)32)", c_text)


if __name__ == "__main__":
    unittest.main()
