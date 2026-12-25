#!/usr/bin/env python3
"""Regression tests for native C23 inclusive `for i in lo..=hi` lowering (Issue #605).

Verifies that `emit_c23_stmt.fmx` handles inclusive ranges natively without
`loader.fmx` source rewriting (`desugar_for_inclusive_src`):
- Exact loop variable types (`i8`, `i16`, `i32`, `i64`, `isize`, `u8`, `u16`, `u32`, `u64`, `usize`)
- Full-range / max-bound loops with zero wrap/overflow/UB
- Variable narrow bounds without parens/literal suffixes
- Empty ranges (`start > end`) and single-element ranges (`x..=x`) including MIN/MAX
- `continue` (including on the final iteration) and `break`
- Single left-to-right evaluation of start and end expressions
- Parenthesized and mixed literal+typed bounds
- Nested inclusive loops
- Strict `-std=c23 -O2 -Wall -Wextra -Werror` compilation and execution
"""

from __future__ import annotations

import os
import unittest

try:
    from tests._stage1_harness import (
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
    )
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import (
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
    )
    from _stage1_harness import run_cmd as _run


class ForInclusiveNativeIrTests(Stage1TestCase):
    work_prefix = "fermix_for_incl_ir_"

    def _emit_strict_compile_run(self, name: str, source: str, expected_rc: int = 0) -> str:
        src = self.work / f"{name}.fmx"
        out_c = self.work / f"{name}.c"
        out_exe = self.work / f"{name}.exe"
        src.write_text(source, encoding="utf-8")

        emit_proc = _run([str(self.fermix1), "emit", str(src), str(out_c)], cwd=self.work)
        self.assertEqual(
            emit_proc.returncode,
            0,
            msg=f"emit failed:\n{emit_proc.stdout}\n{emit_proc.stderr}",
        )
        c_code = out_c.read_text(encoding="utf-8")

        # Confirm the old loader.fmx source desugar is gone.
        self.assertNotIn("__fmx_for_started_", c_code)

        cc = find_cc()
        std_flag = detect_c_std_flag(cc, self.work)
        nt_flags = ["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread"]
        cc_proc = _run(
            [
                cc,
                std_flag,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                *nt_flags,
                "-I",
                str(RUNTIME_DIR),
                str(out_c),
                str(RUNTIME_C),
                "-o",
                str(out_exe),
            ],
            cwd=self.work,
        )
        self.assertEqual(
            cc_proc.returncode,
            0,
            msg=f"strict C23 compile failed:\n{cc_proc.stdout}\n{cc_proc.stderr}\n--- emitted C ---\n{c_code}",
        )

        run_proc = _run([str(out_exe)], cwd=self.work)
        self.assertEqual(
            run_proc.returncode,
            expected_rc,
            msg=f"unexpected rc={run_proc.returncode} (expected {expected_rc})\n{run_proc.stdout}\n{run_proc.stderr}",
        )
        return c_code

    def test_all_integer_types_max_bounds_no_overflow(self) -> None:
        source = """\
module for_incl_all_ints;

fn main() -> i32 {
    // u8 full range 0..=255
    var u8_cnt: i64 = 0;
    var u8_sum: i64 = 0;
    for i in 0u8..=255u8 {
        u8_cnt += 1;
        u8_sum += i as i64;
    }
    if u8_cnt != 256 || u8_sum != 32640 { return 1; }

    // i8 full range -128..=127 (`-127i8 - 1i8` avoids pre-existing fmx_wrap_neg_i8(128) warning in emit_expr)
    let i8_min: i8 = -127i8 - 1i8;
    var i8_cnt: i64 = 0;
    var i8_sum: i64 = 0;
    for i in i8_min..=127i8 {
        i8_cnt += 1;
        i8_sum += i as i64;
    }
    if i8_cnt != 256 || i8_sum != -128 { return 2; }

    // u16 max bound
    var u16_cnt: i64 = 0;
    var u16_last: u16 = 0u16;
    for i in 65530u16..=65535u16 {
        u16_cnt += 1;
        u16_last = i;
    }
    if u16_cnt != 6 || u16_last != 65535u16 { return 3; }

    // i16 max bound
    var i16_cnt: i64 = 0;
    var i16_last: i16 = 0i16;
    for i in 32762i16..=32767i16 {
        i16_cnt += 1;
        i16_last = i;
    }
    if i16_cnt != 6 || i16_last != 32767i16 { return 4; }

    // u32 max bound
    var u32_cnt: i64 = 0;
    var u32_last: u32 = 0u32;
    for i in 4294967292u32..=4294967295u32 {
        u32_cnt += 1;
        u32_last = i;
    }
    if u32_cnt != 4 || u32_last != 4294967295u32 { return 5; }

    // i32 max bound
    var i32_cnt: i64 = 0;
    var i32_last: i32 = 0i32;
    for i in 2147483644i32..=2147483647i32 {
        i32_cnt += 1;
        i32_last = i;
    }
    if i32_cnt != 4 || i32_last != 2147483647i32 { return 6; }

    // u64 max bound
    let u64_lo: u64 = 18446744073709551612u64;
    let u64_hi: u64 = 18446744073709551615u64;
    var u64_cnt: i64 = 0;
    var u64_last: u64 = 0u64;
    for i in u64_lo..=u64_hi {
        u64_cnt += 1;
        u64_last = i;
    }
    if u64_cnt != 4 || u64_last != u64_hi { return 7; }

    // i64 max bound
    let i64_lo: i64 = 9223372036854775804i64;
    let i64_hi: i64 = 9223372036854775807i64;
    var i64_cnt: i64 = 0;
    var i64_last: i64 = 0i64;
    for i in i64_lo..=i64_hi {
        i64_cnt += 1;
        i64_last = i;
    }
    if i64_cnt != 4 || i64_last != i64_hi { return 8; }

    // usize variable bounds
    let us_lo: usize = 3usize;
    let us_hi: usize = 6usize;
    var us_sum: usize = 0usize;
    for i in us_lo..=us_hi {
        us_sum += i;
    }
    if us_sum != 18usize { return 9; }

    // isize variable bounds
    let is_lo: isize = -2isize;
    let is_hi: isize = 2isize;
    var is_cnt: i64 = 0;
    var is_sum: isize = 0isize;
    for i in is_lo..=is_hi {
        is_cnt += 1;
        is_sum += i;
    }
    if is_cnt != 5 || is_sum != 0isize { return 10; }

    return 0;
}
"""
        c_code = self._emit_strict_compile_run("for_incl_all_ints", source, expected_rc=0)
        self.assertIn("const uint8_t i = __fmx_for_cur_", c_code)
        self.assertIn("const int8_t i = __fmx_for_cur_", c_code)
        self.assertIn("const uint16_t i = __fmx_for_cur_", c_code)
        self.assertIn("const int16_t i = __fmx_for_cur_", c_code)
        self.assertIn("const uint32_t i = __fmx_for_cur_", c_code)
        self.assertIn("const int32_t i = __fmx_for_cur_", c_code)
        self.assertIn("const uint64_t i = __fmx_for_cur_", c_code)
        self.assertIn("const int64_t i = __fmx_for_cur_", c_code)
        self.assertIn("const size_t i = __fmx_for_cur_", c_code)
        self.assertIn("const ptrdiff_t i = __fmx_for_cur_", c_code)

    def test_variable_narrow_bounds_empty_single_continue_break_eval_nested(self) -> None:
        source = """\
module for_incl_edge_cases;

fn bump(inout n: i64, ret: i64) -> i64 {
    n += 1;
    return ret;
}

fn main() -> i32 {
    // Variable narrow bounds (no parens, no literal suffix in range header)
    let lo8: u8 = 250u8;
    let hi8: u8 = 255u8;
    var cnt8: i64 = 0;
    var last8: u8 = 0u8;
    for i in lo8..=hi8 {
        cnt8 += 1;
        last8 = i;
    }
    if cnt8 != 6 || last8 != 255u8 { return 1; }

    // Empty ranges
    let i8_min: i8 = -127i8 - 1i8;
    var empty_hits: i64 = 0;
    for i in 255u8..=0u8 { empty_hits += 1 + i as i64; }
    for i in 127i8..=i8_min { empty_hits += 1 + i as i64; }
    for i in 5..=2 { empty_hits += 1 + i; }
    if empty_hits != 0 { return 2; }

    // Single-element ranges at boundaries
    var s1: i64 = 0;
    for i in 255u8..=255u8 { s1 += i as i64; }
    if s1 != 255 { return 3; }

    var s2: i64 = 0;
    for i in i8_min..=i8_min { s2 += i as i64; }
    if s2 != -128 { return 4; }

    // continue on both non-final and final iteration at u8 MAX
    var c_cnt: i64 = 0;
    var c_sum: i64 = 0;
    for i in 252u8..=255u8 {
        c_cnt += 1;
        if i == 253u8 || i == 255u8 {
            continue;
        }
        c_sum += i as i64;
    }
    if c_cnt != 4 || c_sum != 506 { return 5; }

    // break exits immediately
    var last_brk: i64 = -1;
    for i in 0..=100 {
        if i == 7 {
            last_brk = i;
            break;
        }
    }
    if last_brk != 7 { return 6; }

    // Single evaluation left-to-right of start and end
    var order: i64 = 0;
    var eval_lo: i64 = 0;
    var eval_hi: i64 = 0;
    var total: i64 = 0;
    for i in bump(inout eval_lo, 1)..=bump(inout eval_hi, 4) {
        total += i;
    }
    order = eval_lo * 10 + eval_hi;
    if order != 11 || total != 10 { return 7; }

    // Parenthesized bounds and mixed literal/typed bounds
    var p_sum: i64 = 0;
    for i in (1u8 + 1u8)..=(4u8 + 1u8) {
        p_sum += i as i64;
    }
    if p_sum != 14 { return 8; }

    var mix1: i64 = 0;
    for i in 0..=5u8 {
        mix1 += i as i64;
    }
    var mix2: i64 = 0;
    for i in 0u8..=5 {
        mix2 += i as i64;
    }
    if mix1 != 15 || mix2 != 15 { return 9; }

    // Nested inclusive loops with inner continue and break
    var pairs: i64 = 0;
    for a in 0u8..=3u8 {
        for b in 0u8..=3u8 {
            if b == a { continue; }
            if a == 3u8 && b == 2u8 { break; }
            pairs += 1;
        }
    }
    if pairs != 11 { return 10; }

    return 0;
}
"""
        self._emit_strict_compile_run("for_incl_edge_cases", source, expected_rc=0)


if __name__ == "__main__":
    unittest.main()
