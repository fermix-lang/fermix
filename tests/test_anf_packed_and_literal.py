#!/usr/bin/env python3
"""Regression tests for fermix#497 ANF-lowering fixes:

1. Avoid taking `&(...)` (`__fmx_lp_`) of `@packed` struct members so GCC 15
   `-Werror=address-of-packed-member` passes (unblocks `fermix-os#107`).
2. Do not treat pure grouping parentheses as side effects in
   `anf_arg_has_side_effect`, and do not hoist bare `TOK_INT` literals into
   untyped `FMX_AUTO` (`int`) temporaries so GCC 15 `-std=c99 -Werror=sign-compare`
   passes (unblocks `fermix-wheels#105`).
3. Preserve left-to-right side-effect evaluation order for genuine calls and
   indexed non-packed assignments.
"""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase, find_cc
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, find_cc
    from _stage1_harness import run_cmd as _run

REPO_ROOT = Path(__file__).resolve().parent.parent

PACKED_IDT_PROGRAM = """module anf_packed_idt_test;

@packed
struct IdtEntry {
    offset_low: u16,
    selector: u16,
    ist: u8,
    type_attr: u8,
    offset_mid: u16,
    offset_high: u32,
    zero: u32,
}

struct OuterWithPacked {
    tag: u32,
    inner: IdtEntry,
}

static var g_idt: [IdtEntry; 16] = @zeroed;
static var g_outer: [OuterWithPacked; 4] = @zeroed;
static var g_side_idx: i64 = 0;
static var g_side_val: u64 = 0;

fn set_idt_entry(idx: usize, handler: u64, ist: u8) using (Mem) {
    if idx < 16 {
        raw(Mem) {
            g_idt[idx].offset_low = (handler & 0xFFFF) as u16;
            g_idt[idx].selector = 0x08;
            g_idt[idx].ist = ist & 0x7;
            g_idt[idx].type_attr = 0x8E;
            g_idt[idx].offset_mid = ((handler >> 16) & 0xFFFF) as u16;
            g_idt[idx].offset_high = ((handler >> 32) & 0xFFFFFFFF) as u32;
            g_idt[idx].zero = 0;
        }
    }
}

fn set_idt_entry_fx(idx: usize, slot: usize) using (Mem) {
    if idx < 16 {
        raw(Mem) {
            g_idt[idx].offset_low = (next_handler() & 0xFFFF) as u16;
            g_idt[next_idx()].offset_mid = ((next_handler() >> 16) & 0xFFFF) as u16;
        }
    }
    if slot < 4 {
        raw(Mem) {
            g_outer[slot].inner.offset_high = ((next_handler() >> 32) & 0xFFFFFFFF) as u32;
        }
    }
}

fn next_idx() -> usize using (Mem) {
    raw(Mem) {
        let cur: i64 = g_side_idx;
        g_side_idx = cur + 1;
        return cur as usize;
    }
}

fn next_handler() -> u64 using (Mem) {
    raw(Mem) {
        g_side_val = g_side_val + 1;
        return 0x1122334455667788 ^ (g_side_val * 0x0101);
    }
}

fn main() -> i32 using (Mem) {
    raw(Mem) {
        set_idt_entry(0, 0xAABBCCDDEEFF1234, 3);
        if g_idt[0].offset_low != 0x1234 { return 1; }
        if g_idt[0].offset_mid != 0xEEFF { return 2; }
        if g_idt[0].offset_high != 0xAABBCCDD as u32 { return 3; }
        if g_idt[0].selector != 0x08 { return 4; }
        if g_idt[0].ist != 3 { return 5; }
        if g_idt[0].type_attr != 0x8E { return 6; }
        if g_idt[0].zero != 0 { return 7; }

        g_side_idx = 2;
        g_side_val = 0;
        set_idt_entry_fx(1, 0);
        if g_side_idx != 3 { return 8; }
        if g_side_val != 3 { return 9; }
        if g_idt[1].offset_low != ((0x1122334455667788 ^ 0x0101) & 0xFFFF) as u16 { return 10; }
        if g_idt[2].offset_mid != (((0x1122334455667788 ^ 0x0202) >> 16) & 0xFFFF) as u16 { return 11; }
        if g_outer[0].inner.offset_high != (((0x1122334455667788 ^ 0x0303) >> 32) & 0xFFFFFFFF) as u32 { return 12; }
    }
    return 0;
}
"""

BARE_LITERAL_AND_ORDER_PROGRAM = """module anf_bare_lit_and_order_test;

static var g_log: [i64; 16] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
static var g_log_len: i64 = 0;
static var g_arr: [i64; 4] = [0, 0, 0, 0];

fn push_log(tag: i64, ret: u64) -> u64 using (Mem) {
    raw(Mem) {
        let i: i64 = g_log_len;
        if i >= 0 && i < 16 {
            g_log[i] = tag;
            g_log_len = i + 1;
        }
    }
    return ret;
}

fn push_idx(tag: i64, idx: usize) -> usize using (Mem) {
    let _u: u64 = push_log(tag, 0);
    return idx;
}

fn is_power_of_two(v: u64) -> bool {
    if v == 0 {
        return false;
    }
    return (v & (v - 1)) == 0;
}

fn is_masked_zero_fx(mask: u64) -> bool using (Mem) {
    return (push_log(1, 0x10) & mask) == 0;
}

fn is_zero_eq_masked_fx(mask: u64) -> bool using (Mem) {
    return 0 == (push_log(2, 0x20) & mask);
}

fn main() -> i32 using (Mem) {
    if is_power_of_two(0) { return 1; }
    if !is_power_of_two(1) { return 2; }
    if !is_power_of_two(16) { return 3; }
    if is_power_of_two(18) { return 4; }
    if !is_power_of_two((1 as u64) << 63) { return 5; }

    raw(Mem) {
        g_log_len = 0;
    }
    if !is_masked_zero_fx(0x0F) { return 6; }
    if is_masked_zero_fx(0x10) { return 7; }
    if !is_zero_eq_masked_fx(0x0F) { return 8; }
    if is_zero_eq_masked_fx(0x20) { return 9; }

    let sum: u64 = push_log(3, 10) + push_log(4, 20);
    if sum != 30 { return 10; }

    raw(Mem) {
        g_arr[push_idx(5, 1)] = push_log(6, 77) as i64;
        if g_arr[1] != 77 { return 11; }

        if g_log_len != 8 { return 12; }
        if g_log[0] != 1 { return 13; }
        if g_log[1] != 1 { return 14; }
        if g_log[2] != 2 { return 15; }
        if g_log[3] != 2 { return 16; }
        if g_log[4] != 3 { return 17; }
        if g_log[5] != 4 { return 18; }
        if g_log[6] != 5 { return 19; }
        if g_log[7] != 6 { return 20; }
    }
    return 0;
}
"""


class AnfPackedAndLiteralTests(Stage1TestCase):
    work_prefix = "fmx_anf_packed_lit_"
    need_stage1 = True

    def _emit_c(self, name: str, source: str, extra_args: tuple[str, ...] = ()) -> tuple[Path, str]:
        fmx_path = self.write_file(f"{name}.fmx", source)
        c_path = Path(self.work_dir.name) / f"{name}.c"
        emit = _run([str(self.stage1), "emit", *extra_args, str(fmx_path), str(c_path)])
        self.assertEqual(
            emit.returncode,
            0,
            f"{name} emit failed:\n{emit.stdout}\n{emit.stderr}",
        )
        return c_path, c_path.read_text(encoding="utf-8")

    def _compile_and_run(self, cc: str, std_flag: str, c_path: Path, bin_path: Path, extra_flags: tuple[str, ...]) -> None:
        cmd = [
            cc,
            std_flag,
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            *extra_flags,
            "-I",
            str(REPO_ROOT / "runtime"),
            str(c_path),
            "-o",
            str(bin_path),
        ]
        if os.name == "nt" and "clang" in Path(cc).name.lower():
            cmd.append("-D_CRT_SECURE_NO_WARNINGS")
        comp = _run(cmd)
        self.assertEqual(
            comp.returncode,
            0,
            f"{std_flag} compile failed ({' '.join(cmd)}):\n{comp.stdout}\n{comp.stderr}",
        )
        run = _run([str(bin_path)])
        self.assertEqual(
            run.returncode,
            0,
            f"{std_flag} run failed rc={run.returncode}:\n{run.stdout}\n{run.stderr}",
        )

    def test_packed_member_assign_avoids_address_of_packed_member(self) -> None:
        cc = find_cc()
        for std_flag in ("-std=c23", "-std=c99"):
            emit_args = ("--c-std=c99",) if std_flag == "-std=c99" else ()
            c_path, c_code = self._emit_c(f"packed_{std_flag[5:]}", PACKED_IDT_PROGRAM, emit_args)
            self.assertNotIn(
                "__fmx_lp_",
                c_code,
                f"Expected no __fmx_lp_ address-taking on @packed struct members ({std_flag}):\n{c_code}",
            )
            bin_path = Path(self.work_dir.name) / f"packed_{std_flag[5:]}"
            self._compile_and_run(cc, std_flag, c_path, bin_path, ("-Waddress-of-packed-member",))

    def test_bare_int_literal_not_hoisted_and_order_preserved(self) -> None:
        cc = find_cc()
        for std_flag in ("-std=c99", "-std=c23"):
            emit_args = ("--c-std=c99",) if std_flag == "-std=c99" else ()
            c_path, c_code = self._emit_c(f"bare_lit_{std_flag[5:]}", BARE_LITERAL_AND_ORDER_PROGRAM, emit_args)
            self.assertIsNone(
                re.search(r"__fmx_v_\d+\s*=\s*0\s*;", c_code),
                f"Expected bare literal 0 not to be hoisted to FMX_AUTO ({std_flag}):\n{c_code}",
            )
            self.assertIsNone(
                re.search(r"__fmx_v_\d+\s*=\s*1\s*;", c_code),
                f"Expected bare literal 1 not to be hoisted to FMX_AUTO ({std_flag}):\n{c_code}",
            )
            self.assertIn(
                "__fmx_lp_",
                c_code,
                f"Expected non-packed indexed assignment with side effects to keep __fmx_lp_ ({std_flag}):\n{c_code}",
            )
            bin_path = Path(self.work_dir.name) / f"bare_lit_{std_flag[5:]}"
            self._compile_and_run(cc, std_flag, c_path, bin_path, ("-Wsign-compare",))


if __name__ == "__main__":
    unittest.main()
