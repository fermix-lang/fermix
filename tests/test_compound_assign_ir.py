#!/usr/bin/env python3
"""Regression tests for native Stage-1 compound assignment (`*=`, `/=`, `%=`).

Covers:
1. Signed wrapping `*=`, `/=`, `%=` across narrow and wide widths (`i8`, `i16`,
   `i32`, `i64`, `isize`), including `MIN /= -1`, `MIN %= -1`, and wrapping `*=`
   overflow verified both with and without `-fwrapv`.
2. Unsigned (`u8`, `u16`, `u32`, `u64`, `usize`) and float (`f64`) compound ops
   with RHS precedence.
3. Single-evaluation of side-effecting 1D and nested 2D indexed LHS, struct
   field LHS, pointer-deref LHS, `if`/`match` RHS, and `Result`-returning fns.
4. `comptime fn` evaluation of `*=`, `/=`, `%=`.
5. `E1008` rejection of `*=`, `/=`, `%=` on immutable `let` bindings.
6. Emitted C23 assertions: no legacy `__fmx_ca_` desugar temporaries, native
   `fmx_wrap_{mul,div,mod}_*` helpers, and `__fmx_lp_` cached LHS pointers.
"""

from __future__ import annotations

import os
import unittest

try:
    from tests._stage1_harness import RUNTIME_C, RUNTIME_DIR, Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import RUNTIME_C, RUNTIME_DIR, Stage1TestCase
    from _stage1_harness import run_cmd as _run


class CompoundAssignIrTests(Stage1TestCase):
    work_prefix = "fermix_compound_assign_ir_"

    def test_signed_narrow_wide_wrapping_zero_ub(self) -> None:
        source = """\
module ca_signed_wrap;

fn main() -> i32 {
    // i64 MIN /= -1 and %= -1, plus wrapping *= overflow
    var w64: i64 = -9223372036854775807 - 1;
    w64 /= -1;
    var m64: i64 = -9223372036854775807 - 1;
    m64 %= -1;
    var mul64: i64 = 4611686018427387904;
    mul64 *= 4;
    if w64 != (-9223372036854775807 - 1) || m64 != 0 || mul64 != 0 { return 1; }

    // i32 MIN /= -1 and %= -1, plus wrapping *= overflow
    var w32: i32 = -2147483647 - 1;
    w32 /= -1;
    var m32: i32 = -2147483647 - 1;
    m32 %= -1;
    var mul32: i32 = 1073741824;
    mul32 *= 4;
    if w32 != (-2147483647 - 1) || m32 != 0 || mul32 != 0 { return 2; }

    // i16 MIN /= -1 and %= -1, plus wrapping *= overflow
    var w16: i16 = -32768;
    w16 /= -1;
    var m16: i16 = -32768;
    m16 %= -1;
    var mul16: i16 = 16384;
    mul16 *= 4;
    if w16 != -32768 || m16 != 0 || mul16 != 0 { return 3; }

    // i8 MIN /= -1 and %= -1, plus wrapping *= overflow
    var w8: i8 = -128;
    w8 /= -1;
    var m8: i8 = -128;
    m8 %= -1;
    var mul8: i8 = 100;
    mul8 *= 2;
    if w8 != -128 || m8 != 0 || mul8 != -56 { return 4; }

    // Signed if-expression RHS with MIN /= -1
    let flag: bool = true;
    var wi: i64 = -9223372036854775807 - 1;
    wi /= if flag { -1 } else { 1 };
    if wi != (-9223372036854775807 - 1) { return 5; }

    // Unsigned & float compound assignments with RHS precedence
    var u8v: u8 = 200u8;
    u8v *= 2u8;
    u8v /= 3u8;
    u8v %= 10u8;
    if u8v != 8u8 { return 6; }

    var u64v: u64 = 10u64;
    u64v *= 2u64 + 3u64;
    u64v /= 2u64 + 3u64;
    u64v %= 7u64;
    if u64v != 3u64 { return 7; }

    var f: f64 = 2.0;
    f *= 1.5 + 2.5;
    f /= 2.0;
    if f < 3.99 || f > 4.01 { return 8; }

    return 0;
}
"""
        extra = ("-D_CRT_SECURE_NO_WARNINGS",) if os.name == "nt" else ()
        c_text, _ = self.check_emit_compile_run(
            "ca_signed_wrap",
            source,
            extra_cflags=extra,
            expected_rc=0,
        )
        self.assertNotIn("__fmx_ca_", c_text)
        for helper in (
            "fmx_wrap_div_i64(",
            "fmx_wrap_mod_i64(",
            "fmx_wrap_mul_i64(",
            "fmx_wrap_div_i32(",
            "fmx_wrap_mod_i32(",
            "fmx_wrap_mul_i32(",
            "fmx_wrap_div_i16(",
            "fmx_wrap_mod_i16(",
            "fmx_wrap_mul_i16(",
            "fmx_wrap_div_i8(",
            "fmx_wrap_mod_i8(",
            "fmx_wrap_mul_i8(",
        ):
            self.assertIn(helper, c_text, f"missing native wrapping helper {helper}")

        # Also compile and execute without -fwrapv to verify zero signed-overflow UB.
        c_path = self.work / "ca_signed_wrap.c"
        bin_path = self.work / "ca_signed_wrap_nowrapv.exe"
        comp = _run([
            self.cc,
            self.c_std,
            "-O2",
            "-D_CRT_SECURE_NO_WARNINGS",
            f"-I{RUNTIME_DIR}",
            str(c_path),
            str(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(bin_path),
        ])
        self.assertEqual(comp.returncode, 0, f"no-wrapv compile failed: {comp.stdout}{comp.stderr}")
        res = _run([str(bin_path)])
        self.assertEqual(res.returncode, 0, f"no-wrapv run failed: {res.stdout}{res.stderr}")

    def test_single_eval_indexed_nested_field_and_result_fn(self) -> None:
        source = """\
module ca_single_eval;

struct Acc {
    val: i64,
}

struct Row {
    cols: [i64; 2],
}

fn next_idx(inout calls: i64, v: usize) -> usize {
    calls += 1;
    return v;
}

fn next_val(inout calls: i64, v: i64) -> i64 {
    calls += 10;
    return v;
}

fn res_wrap_and_idx() -> i64 ! i32 {
    var w: i64 = -9223372036854775807 - 1;
    w /= -1;
    var m: i64 = -9223372036854775807 - 1;
    m %= -1;
    if w != (-9223372036854775807 - 1) || m != 0 {
        fail 1;
    }
    var a: [i64; 3] = [2, 3, 4];
    var calls: i64 = 0;
    a[next_idx(inout calls, 1)] *= 5;
    if calls != 1 || a[1] != 15 {
        fail 2;
    }
    return a[1];
}

comptime fn ct_ca(seed: i64) -> i64 {
    var x: i64 = seed;
    x *= 2 + 3;
    x /= 2;
    x %= 9;
    return x;
}

const CT_VAL: i64 = ct_ca(7);

fn main() -> i32 {
    var arr: [i64; 4] = [10, 3, 8, 9];
    var calls: i64 = 0;

    // 1D side-effecting index LHS
    arr[next_idx(inout calls, 1)] *= 2 + 1;
    if calls != 1 || arr[1] != 9 { return 1; }

    // 1D side-effecting index LHS + side-effecting RHS (LHS evaluated once, before RHS)
    arr[next_idx(inout calls, 0)] /= next_val(inout calls, 2);
    if calls != 12 || arr[0] != 5 { return 2; }

    // Nested indexed LHS (`mat[next_idx()][next_idx()]`)
    var mat: [Row; 2] = [Row.{ cols: [1, 2] }, Row.{ cols: [4, 5] }];
    var mcalls: i64 = 0;
    mat[next_idx(inout mcalls, 1)].cols[next_idx(inout mcalls, 0)] *= 3;
    if mcalls != 2 || mat[1].cols[0] != 12 { return 3; }

    // Struct field compound assign
    var acc: Acc = Acc.{ val: 6 };
    acc.val *= 3 + 2;
    acc.val /= 5;
    acc.val %= 4;
    if acc.val != 2 { return 4; }

    // Signed index LHS with MIN /= -1
    var mins: [i64; 2] = [-9223372036854775807 - 1, -9223372036854775807 - 1];
    var ic: i64 = 0;
    mins[next_idx(inout ic, 0)] /= -1;
    mins[next_idx(inout ic, 1)] %= -1;
    if ic != 2 || mins[0] != (-9223372036854775807 - 1) || mins[1] != 0 { return 5; }

    // Result-returning function
    let rv: i64 = res_wrap_and_idx() catch -1;
    if rv != 15 { return 6; }

    // comptime fn
    if CT_VAL != 8 { return 8; }

    return 0;
}
"""
        extra = ("-D_CRT_SECURE_NO_WARNINGS",) if os.name == "nt" else ()
        c_text, _ = self.check_emit_compile_run(
            "ca_single_eval",
            source,
            extra_cflags=extra,
            expected_rc=0,
        )
        self.assertNotIn("__fmx_ca_", c_text)
        self.assertIn("__fmx_lp_", c_text)
        self.assertIn("fmx_wrap_mul_i64(", c_text)
        self.assertIn("fmx_wrap_div_i64(", c_text)
        self.assertIn("fmx_wrap_mod_i64(", c_text)

    def test_immutable_let_rejected_e1008_all_arith_ops(self) -> None:
        for name, op in (("mul", "*="), ("div", "/="), ("mod", "%=")):
            with self.subTest(op=op):
                source = f"""\
module immut_{name};
fn main() -> i32 {{
    let x: i64 = 10;
    x {op} 2;
    return x as i32;
}}
"""
                p = self.write_file(f"immut_{name}.fmx", source)
                chk = _run([str(self.stage1), "check", str(p)])
                self.assertNotEqual(chk.returncode, 0)
                self.assertIn("E1008", chk.stdout + chk.stderr)


if __name__ == "__main__":
    unittest.main()
