#!/usr/bin/env python3
"""Automated tests for declarative ISLE rules and minimal aegraph pass (#340).

Compiles `backends/native/isle_rules.fmx` and `backends/native/aegraph.fmx`
with the stage1 Fermix compiler and runs native test drivers covering:
- deterministic ISLE rule priority ordering and uniqueness
- integer arithmetic, shifts/masks, comparisons, fused branches, addressing
- ISLE fail-closed negative guards (bad scales, imm32 overflow, shift range)
- aegraph identity/constant/absorbing/involution/strength-reduction rewrites
- aegraph semantic equivalence before vs. after simplification
- aegraph negative & bound guards (cycle, bad op, capacity, div-by-zero)
- combined aegraph -> ISLE lowering pipeline
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"

DRIVER_FMX = r'''
module test_isle_aegraph_driver;

import "isle_rules.fmx";
import "aegraph.fmx";

extern "C" fn putchar(c: i32) -> i32;
extern "C" fn strlen(s: str) -> i64;

fn print_cstr(s: str) using (FFI) {
    let n: i64 = strlen(s);
    var i: i64 = 0;
    while i < n {
        let ch: u8 = s[i];
        raw(FFI) {
            putchar(ch as i32);
        }
        i += 1;
    }
}

fn print_i64(v: i64) using (FFI) {
    if v == 0 {
        raw(FFI) { putchar(48); }
        return;
    }
    var n: i64 = v;
    if n < 0 {
        raw(FFI) { putchar(45); }
        n = 0 - n;
    }
    var buf: [i32; 24];
    var len: i64 = 0;
    while n > 0 {
        buf[len] = (48 + (n % 10)) as i32;
        n = n / 10;
        len += 1;
    }
    while len > 0 {
        len -= 1;
        let d: i32 = buf[len];
        raw(FFI) { putchar(d); }
    }
}

fn make_q(
    ir_op: i64,
    lhs_is_imm: i64,
    lhs_val: i64,
    rhs_is_imm: i64,
    rhs_val: i64,
    same_reg: i64,
    cmp_cc: i64,
    has_index: i64,
    scale: i64,
    disp: i64
) -> IsleQuery {
    return IsleQuery.{
        ir_op: ir_op,
        lhs_is_imm: lhs_is_imm,
        lhs_val: lhs_val,
        rhs_is_imm: rhs_is_imm,
        rhs_val: rhs_val,
        same_reg: same_reg,
        cmp_cc: cmp_cc,
        has_index: has_index,
        scale: scale,
        disp: disp,
    };
}

fn check(cond: bool, code: i64, inout fails: i64) using (FFI) {
    if !cond {
        print_cstr("FAIL:");
        print_i64(code);
        raw(FFI) { putchar(10); }
        fails += 1;
    }
}

fn test_isle(inout fails: i64) using (FFI) {
    var t: IsleTable;
    isle_init_default_table(inout t);

    // 1. Table validity: sorted descending by priority, unique IDs
    check(isle_verify_table(inout t) == ISLE_OK, 1001, inout fails);
    check(t.n_rules > 40, 1002, inout fails);

    // 2. Constants and copies
    let m_c0: IsleMatch = isle_select(inout t, make_q(IR_CONST, 1, 0, 0, 0, 0, -1, 0, 0, 0));
    check(m_c0.status == ISLE_OK && m_c0.sel_op == SEL_ZERO_R, 1010, inout fails);

    let m_c42: IsleMatch = isle_select(inout t, make_q(IR_CONST, 1, 42, 0, 0, 0, -1, 0, 0, 0));
    check(m_c42.status == ISLE_OK
        && m_c42.sel_op == SEL_MOV_RI
        && m_c42.imm == 42, 1011, inout fails);

    // 3. Arithmetic + priority (imm0 > imm32 > imm64 > rr)
    let m_add0: IsleMatch = isle_select(inout t, make_q(IR_ADD, 0, 0, 1, 0, 0, -1, 0, 0, 0));
    check(m_add0.status == ISLE_OK
        && m_add0.rule_id == RULE_ADD_ZERO_R
        && m_add0.sel_op == SEL_NOP, 1020, inout fails);

    let m_add0l: IsleMatch = isle_select(inout t, make_q(IR_ADD, 1, 0, 0, 0, 0, -1, 0, 0, 0));
    check(m_add0l.status == ISLE_OK
        && m_add0l.rule_id == RULE_ADD_ZERO_L
        && m_add0l.sel_op == SEL_NOP, 1021, inout fails);

    let m_addi32: IsleMatch = isle_select(inout t, make_q(IR_ADD, 0, 0, 1, 100, 0, -1, 0, 0, 0));
    check(m_addi32.status == ISLE_OK
        && m_addi32.sel_op == SEL_ALU_RI
        && m_addi32.imm == 100, 1022, inout fails);

    let big: i64 = 5000000000;
    let m_addi64: IsleMatch = isle_select(inout t, make_q(IR_ADD, 0, 0, 1, big, 0, -1, 0, 0, 0));
    check(m_addi64.status == ISLE_OK
        && m_addi64.sel_op == SEL_MOV64_THEN_ALU
        && m_addi64.imm == big, 1023, inout fails);

    let m_addrr: IsleMatch = isle_select(inout t, make_q(IR_ADD, 0, 0, 0, 0, 0, -1, 0, 0, 0));
    check(m_addrr.status == ISLE_OK && m_addrr.sel_op == SEL_ALU_RR, 1024, inout fails);

    // 4. Subtraction & XOR self-zeroing
    let m_sub_self: IsleMatch = isle_select(inout t, make_q(IR_SUB, 0, 0, 0, 0, 1, -1, 0, 0, 0));
    check(m_sub_self.status == ISLE_OK && m_sub_self.sel_op == SEL_ZERO_R, 1030, inout fails);

    let m_xor_self: IsleMatch = isle_select(inout t, make_q(IR_XOR, 0, 0, 0, 0, 1, -1, 0, 0, 0));
    check(m_xor_self.status == ISLE_OK && m_xor_self.sel_op == SEL_ZERO_R, 1031, inout fails);

    // 5. Multiplication strength reduction & priority
    let m_mul0: IsleMatch = isle_select(inout t, make_q(IR_MUL, 0, 0, 1, 0, 0, -1, 0, 0, 0));
    check(m_mul0.status == ISLE_OK && m_mul0.sel_op == SEL_ZERO_R, 1040, inout fails);

    let m_mul1: IsleMatch = isle_select(inout t, make_q(IR_MUL, 0, 0, 1, 1, 0, -1, 0, 0, 0));
    check(m_mul1.status == ISLE_OK && m_mul1.sel_op == SEL_NOP, 1041, inout fails);

    let m_muln1: IsleMatch = isle_select(inout t, make_q(IR_MUL, 0, 0, 1, -1, 0, -1, 0, 0, 0));
    check(m_muln1.status == ISLE_OK && m_muln1.sel_op == SEL_NEG_R, 1042, inout fails);

    let m_mul16: IsleMatch = isle_select(inout t, make_q(IR_MUL, 0, 0, 1, 16, 0, -1, 0, 0, 0));
    check(m_mul16.status == ISLE_OK
        && m_mul16.sel_op == SEL_SHIFT_RI
        && m_mul16.shift_amt == 4, 1043, inout fails);

    let m_mul12: IsleMatch = isle_select(inout t, make_q(IR_MUL, 0, 0, 1, 12, 0, -1, 0, 0, 0));
    check(m_mul12.status == ISLE_OK
        && m_mul12.sel_op == SEL_ALU_RI
        && m_mul12.imm == 12, 1044, inout fails);

    // 6. Shifts & masks
    let m_shl0: IsleMatch = isle_select(inout t, make_q(IR_SHL, 0, 0, 1, 0, 0, -1, 0, 0, 0));
    check(m_shl0.status == ISLE_OK && m_shl0.sel_op == SEL_NOP, 1050, inout fails);

    let m_shl5: IsleMatch = isle_select(inout t, make_q(IR_SHL, 0, 0, 1, 5, 0, -1, 0, 0, 0));
    check(m_shl5.status == ISLE_OK
        && m_shl5.sel_op == SEL_SHIFT_RI
        && m_shl5.shift_amt == 5, 1051, inout fails);

    let m_sar_rc: IsleMatch = isle_select(inout t, make_q(IR_SAR, 0, 0, 0, 0, 0, -1, 0, 0, 0));
    check(m_sar_rc.status == ISLE_OK
        && m_sar_rc.sel_op == SEL_SHIFT_RC
        && m_sar_rc.subop == ISLE_SH_SAR, 1052, inout fails);

    let m_and_m1: IsleMatch = isle_select(inout t, make_q(IR_AND, 0, 0, 1, -1, 0, -1, 0, 0, 0));
    check(m_and_m1.status == ISLE_OK && m_and_m1.sel_op == SEL_NOP, 1053, inout fails);

    let m_and_0: IsleMatch = isle_select(inout t, make_q(IR_AND, 0, 0, 1, 0, 0, -1, 0, 0, 0));
    check(m_and_0.status == ISLE_OK && m_and_0.sel_op == SEL_ZERO_R, 1054, inout fails);

    let m_or_0: IsleMatch = isle_select(inout t, make_q(IR_OR, 0, 0, 1, 0, 0, -1, 0, 0, 0));
    check(m_or_0.status == ISLE_OK && m_or_0.sel_op == SEL_NOP, 1055, inout fails);

    let m_or_m1: IsleMatch = isle_select(inout t, make_q(IR_OR, 0, 0, 1, -1, 0, -1, 0, 0, 0));
    check(m_or_m1.status == ISLE_OK
        && m_or_m1.sel_op == SEL_MOV_RI
        && m_or_m1.imm == -1, 1056, inout fails);

    // 7. Comparisons & fused compare-branch
    let m_ceq0: IsleMatch = isle_select(inout t, make_q(IR_CMP_EQ, 0, 0, 1, 0, 0, -1, 0, 0, 0));
    check(m_ceq0.status == ISLE_OK
        && m_ceq0.sel_op == SEL_TEST_RR_SETCC
        && m_ceq0.cc == ISLE_CC_E, 1060, inout fails);

    let m_clt: IsleMatch = isle_select(inout t, make_q(IR_CMP_LT, 0, 0, 1, 7, 0, -1, 0, 0, 0));
    check(m_clt.status == ISLE_OK
        && m_clt.sel_op == SEL_CMP_RI_SETCC
        && m_clt.cc == ISLE_CC_L, 1061, inout fails);

    let m_cge_rr: IsleMatch = isle_select(inout t, make_q(IR_CMP_GE, 0, 0, 0, 0, 0, -1, 0, 0, 0));
    check(m_cge_rr.status == ISLE_OK
        && m_cge_rr.sel_op == SEL_CMP_RR_SETCC
        && m_cge_rr.cc == ISLE_CC_GE, 1062, inout fails);

    let m_bneq0: IsleMatch = isle_select(inout t, 
        make_q(IR_BRANCH_CMP, 0, 0, 1, 0, 0, ISLE_CC_NE, 0, 0, 0));
    check(m_bneq0.status == ISLE_OK
        && m_bneq0.sel_op == SEL_TEST_RR_JCC
        && m_bneq0.cc == ISLE_CC_NE, 1063, inout fails);

    let m_blt0: IsleMatch = isle_select(inout t, 
        make_q(IR_BRANCH_CMP, 0, 0, 1, 0, 0, ISLE_CC_L, 0, 0, 0));
    check(m_blt0.status == ISLE_OK
        && m_blt0.sel_op == SEL_CMP_RI_JCC
        && m_blt0.cc == ISLE_CC_L, 1064, inout fails);

    // 8. Addressing modes (valid)
    let m_ld_d: IsleMatch = isle_select(inout t, make_q(IR_LOAD_ADDR, 0, 0, 0, 0, 0, -1, 0, 0, 16));
    check(m_ld_d.status == ISLE_OK
        && m_ld_d.sel_op == SEL_LOAD_BASE_DISP
        && m_ld_d.disp == 16, 1070, inout fails);

    let m_ld_sib: IsleMatch = isle_select(inout t, 
        make_q(IR_LOAD_ADDR, 0, 0, 0, 0, 0, -1, 1, 8, 0));
    check(m_ld_sib.status == ISLE_OK
        && m_ld_sib.sel_op == SEL_LOAD_SIB
        && m_ld_sib.scale == 8, 1071, inout fails);

    let m_st_sibd: IsleMatch = isle_select(inout t, 
        make_q(IR_STORE_ADDR, 0, 0, 0, 0, 0, -1, 1, 4, -32));
    check(m_st_sibd.status == ISLE_OK
        && m_st_sibd.sel_op == SEL_STORE_SIB_DISP
        && m_st_sibd.scale == 4
        && m_st_sibd.disp == -32, 1072, inout fails);

    let m_ro: IsleMatch = isle_select(inout t, make_q(IR_LOAD_RO, 0, 0, 0, 0, 0, -1, 0, 0, 0));
    check(m_ro.status == ISLE_OK && m_ro.sel_op == SEL_LEA_RO, 1073, inout fails);

    // 9. Negative / fail-closed guards
    let m_bad_sc0: IsleMatch = isle_select(inout t, 
        make_q(IR_LOAD_ADDR, 0, 0, 0, 0, 0, -1, 1, 0, 0));
    check(m_bad_sc0.status == ISLE_ERR_BAD_SCALE, 1080, inout fails);

    let m_bad_sc3: IsleMatch = isle_select(inout t, 
        make_q(IR_LOAD_ADDR, 0, 0, 0, 0, 0, -1, 1, 3, 0));
    check(m_bad_sc3.status == ISLE_ERR_BAD_SCALE, 1081, inout fails);

    let m_bad_disp: IsleMatch = isle_select(inout t, 
        make_q(IR_STORE_ADDR, 0, 0, 0, 0, 0, -1, 0, 0, 5000000000));
    check(m_bad_disp.status == ISLE_ERR_IMM_RANGE, 1082, inout fails);

    let m_bad_sh1: IsleMatch = isle_select(inout t, make_q(IR_SHL, 0, 0, 1, 64, 0, -1, 0, 0, 0));
    check(m_bad_sh1.status == ISLE_ERR_IMM_RANGE, 1083, inout fails);

    let m_bad_sh2: IsleMatch = isle_select(inout t, make_q(IR_SHR, 0, 0, 1, -1, 0, -1, 0, 0, 0));
    check(m_bad_sh2.status == ISLE_ERR_IMM_RANGE, 1084, inout fails);

    let m_unmatch: IsleMatch = isle_select(inout t, make_q(999, 0, 0, 0, 0, 0, -1, 0, 0, 0));
    check(m_unmatch.status == ISLE_ERR_UNMATCHED, 1085, inout fails);

    // 10. Determinism fingerprint
    print_cstr("ISLE:");
    print_i64(t.n_rules);
    print_cstr(":");
    print_i64(m_mul16.rule_id);
    print_cstr(":");
    print_i64(m_bneq0.rule_id);
    print_cstr(":");
    print_i64(m_st_sibd.rule_id);
    print_cstr(":");
    print_i64(m_cge_rr.rule_id);
    raw(FFI) { putchar(10); }
}

fn check_equiv(inout g: AeGraph, root: i64, code: i64, inout fails: i64) using (FFI) {
    var vars: [i64; 32];
    var i: i64 = 0;
    while i < 32 {
        vars[i] = 0;
        i += 1;
    }

    // Deterministic input matrix covering 0, 1, -1, positive, negative, large values
    var xs: [i64; 7];
    xs[0] = 0;
    xs[1] = 1;
    xs[2] = -1;
    xs[3] = 7;
    xs[4] = -42;
    xs[5] = 1000003;
    xs[6] = -999999937;

    var yi: i64 = 0;
    while yi < 7 {
        vars[0] = xs[yi];
        vars[1] = xs[(yi + 3) % 7];
        vars[2] = xs[(yi + 5) % 7];
        let before: i64 = aeg_eval(inout g, root, vars);
        let after: i64 = aeg_eval_canon(inout g, root, vars);
        if before != after {
            print_cstr("EQUIV_FAIL:");
            print_i64(code);
            print_cstr(":yi=");
            print_i64(yi);
            print_cstr(":before=");
            print_i64(before);
            print_cstr(":after=");
            print_i64(after);
            raw(FFI) { putchar(10); }
            fails += 1;
            return;
        }
        yi += 1;
    }
}

fn test_aegraph(inout fails: i64) using (FFI) {
    var g: AeGraph;
    aeg_init(inout g);

    let x: i64 = aeg_add_var(inout g, 0);
    let y: i64 = aeg_add_var(inout g, 1);
    let c0: i64 = aeg_add_const(inout g, 0);
    let c1: i64 = aeg_add_const(inout g, 1);
    let cm1: i64 = aeg_add_const(inout g, -1);
    let c8: i64 = aeg_add_const(inout g, 8);
    let c5: i64 = aeg_add_const(inout g, 5);
    let c3: i64 = aeg_add_const(inout g, 3);
    let c10: i64 = aeg_add_const(inout g, 10);

    // Commutative canonicalization & hash-cons dedup: (x + y) == (y + x)
    let xy: i64 = aeg_add_binary(inout g, AEG_ADD, x, y);
    let yx: i64 = aeg_add_binary(inout g, AEG_ADD, y, x);
    check(xy == yx, 2001, inout fails);
    check(g.hash_hits >= 1, 2002, inout fails);

    // Build expressions to simplify
    let add_zero: i64 = aeg_add_binary(inout g, AEG_ADD, x, c0);
    let mul_one: i64 = aeg_add_binary(inout g, AEG_MUL, x, c1);
    let mul_zero: i64 = aeg_add_binary(inout g, AEG_MUL, x, c0);
    let mul_neg1: i64 = aeg_add_binary(inout g, AEG_MUL, x, cm1);
    let mul_pow2: i64 = aeg_add_binary(inout g, AEG_MUL, x, c8);
    let mul_nonp2: i64 = aeg_add_binary(inout g, AEG_MUL, x, c5);
    let sub_self: i64 = aeg_add_binary(inout g, AEG_SUB, x, x);
    let xor_self: i64 = aeg_add_binary(inout g, AEG_XOR, x, x);
    let and_self: i64 = aeg_add_binary(inout g, AEG_AND, x, x);
    let or_m1: i64 = aeg_add_binary(inout g, AEG_OR, x, cm1);
    let neg1: i64 = aeg_add_unary(inout g, AEG_NEG, x);
    let neg_neg: i64 = aeg_add_unary(inout g, AEG_NEG, neg1);
    let not1: i64 = aeg_add_unary(inout g, AEG_NOT, x);
    let not_not: i64 = aeg_add_unary(inout g, AEG_NOT, not1);
    let mul35: i64 = aeg_add_binary(inout g, AEG_MUL, c3, c5);
    let cfold: i64 = aeg_add_binary(inout g, AEG_ADD, mul35, c10);
    let cmp_eq_self: i64 = aeg_add_binary(inout g, AEG_CMP_EQ, x, x);
    let cmp_lt_self: i64 = aeg_add_binary(inout g, AEG_CMP_LT, x, x);
    let div_zero: i64 = aeg_add_binary(inout g, AEG_SDIV, c10, c0);
    let c64: i64 = aeg_add_const(inout g, 64);
    let sh_oob: i64 = aeg_add_binary(inout g, AEG_SHL, c5, c64);

    let rc: i64 = aeg_simplify(inout g);
    check(rc == AEG_OK, 2010, inout fails);
    check(g.passes_used >= 1 && g.passes_used <= AEG_MAX_PASSES, 2011, inout fails);

    // Check simplified targets
    check(aeg_best(inout g, add_zero) == x, 2020, inout fails);
    check(aeg_best(inout g, mul_one) == x, 2021, inout fails);
    check(g.nodes[aeg_best(inout g, mul_zero)].op == AEG_CONST
        && g.nodes[aeg_best(inout g, mul_zero)].val == 0, 2022, inout fails);
    check(g.nodes[aeg_best(inout g, mul_neg1)].op == AEG_NEG, 2023, inout fails);
    check(g.nodes[aeg_best(inout g, mul_pow2)].op == AEG_SHL, 2024, inout fails);
    check(g.nodes[aeg_best(inout g, mul_nonp2)].op == AEG_MUL, 2025, inout fails);
    check(g.nodes[aeg_best(inout g, sub_self)].op == AEG_CONST
        && g.nodes[aeg_best(inout g, sub_self)].val == 0, 2026, inout fails);
    check(g.nodes[aeg_best(inout g, xor_self)].op == AEG_CONST
        && g.nodes[aeg_best(inout g, xor_self)].val == 0, 2027, inout fails);
    check(aeg_best(inout g, and_self) == x, 2028, inout fails);
    check(g.nodes[aeg_best(inout g, or_m1)].op == AEG_CONST
        && g.nodes[aeg_best(inout g, or_m1)].val == -1, 2029, inout fails);
    check(aeg_best(inout g, neg_neg) == x, 2030, inout fails);
    check(aeg_best(inout g, not_not) == x, 2031, inout fails);
    check(g.nodes[aeg_best(inout g, cfold)].op == AEG_CONST
        && g.nodes[aeg_best(inout g, cfold)].val == 25, 2032, inout fails);
    check(g.nodes[aeg_best(inout g, cmp_eq_self)].op == AEG_CONST
        && g.nodes[aeg_best(inout g, cmp_eq_self)].val == 1, 2033, inout fails);
    check(g.nodes[aeg_best(inout g, cmp_lt_self)].op == AEG_CONST
        && g.nodes[aeg_best(inout g, cmp_lt_self)].val == 0, 2034, inout fails);

    // Div-by-zero and out-of-range shifts must NOT be folded
    check(g.nodes[aeg_best(inout g, div_zero)].op == AEG_SDIV, 2035, inout fails);
    check(g.nodes[aeg_best(inout g, sh_oob)].op == AEG_SHL, 2036, inout fails);

    // Semantic equivalence before vs. after simplification
    check_equiv(inout g, add_zero, 2101, inout fails);
    check_equiv(inout g, mul_one, 2102, inout fails);
    check_equiv(inout g, mul_zero, 2103, inout fails);
    check_equiv(inout g, mul_neg1, 2104, inout fails);
    check_equiv(inout g, mul_pow2, 2105, inout fails);
    check_equiv(inout g, mul_nonp2, 2106, inout fails);
    check_equiv(inout g, sub_self, 2107, inout fails);
    check_equiv(inout g, xor_self, 2108, inout fails);
    check_equiv(inout g, and_self, 2109, inout fails);
    check_equiv(inout g, or_m1, 2110, inout fails);
    check_equiv(inout g, neg_neg, 2111, inout fails);
    check_equiv(inout g, not_not, 2112, inout fails);
    check_equiv(inout g, cfold, 2113, inout fails);
    check_equiv(inout g, cmp_eq_self, 2114, inout fails);
    check_equiv(inout g, cmp_lt_self, 2115, inout fails);

    // Combined pipeline: aegraph simplified `x * 8 -> x << 3` lowers via ISLE to SEL_SHIFT_RI
    let best_mp2: i64 = aeg_best(inout g, mul_pow2);
    let best_n: AeNode = g.nodes[best_mp2];
    var t: IsleTable;
    isle_init_default_table(inout t);
    let sel: IsleMatch = isle_select(
        inout t,
        make_q(best_n.op, 0, 0, 1, g.nodes[best_n.rhs].val, 0, -1, 0, 0, 0)
    );
    check(sel.status == ISLE_OK
        && sel.sel_op == SEL_SHIFT_RI
        && sel.shift_amt == 3, 2201, inout fails);

    // Negative / bound tests
    let n_cur: i64 = g.n_nodes;
    let cyc: i64 = aeg_try_link_cycle(inout g, AEG_ADD, n_cur, x);
    check(cyc == AEG_ERR_CYCLE, 2301, inout fails);
    let neg_c: i64 = aeg_try_link_cycle(inout g, AEG_ADD, -1, x);
    check(neg_c == AEG_ERR_CYCLE, 2302, inout fails);
    let bad_op: i64 = aeg_add_binary(inout g, 999, x, y);
    check(bad_op == AEG_ERR_BAD_OP, 2303, inout fails);

    // Capacity exhaustion fail-closed
    var full: AeGraph;
    aeg_init(inout full);
    var k: i64 = 0;
    var cap_err: i64 = AEG_OK;
    while k < AEG_CAP + 5 {
        let id: i64 = aeg_add_const(inout full, k + 10000);
        if id < 0 {
            cap_err = id;
            break;
        }
        k += 1;
    }
    check(cap_err == AEG_ERR_CAPACITY, 2304, inout fails);

    print_cstr("AEG:");
    print_i64(g.rewrites);
    print_cstr(":");
    print_i64(g.passes_used);
    print_cstr(":");
    print_i64(g.hash_hits);
    raw(FFI) { putchar(10); }
}

fn main() -> i32 using (FFI) {
    var fails: i64 = 0;
    test_isle(inout fails);
    test_aegraph(inout fails);
    if fails != 0 {
        print_cstr("TOTAL_FAIL:");
        print_i64(fails);
        raw(FFI) { putchar(10); }
        return 1;
    }
    print_cstr("ALL_OK");
    raw(FFI) { putchar(10); }
    return 0;
}
'''


def _load_build_module():
    spec = importlib.util.spec_from_file_location("fermix_native_build", NATIVE_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestIsleAegraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_isle_aegraph_")
        cls.work = Path(cls._tmp.name)
        build = _load_build_module()
        cc = build.find_cc()
        cls.stage1 = build.resolve_stage1(cc=cc, work=cls.work)

        # Copy standalone modules alongside the driver so relative imports resolve.
        for name in ("isle_rules.fmx", "aegraph.fmx"):
            src = (NATIVE_DIR / name).read_text(encoding="utf-8")
            (cls.work / name).write_text(src, encoding="utf-8")
        driver = cls.work / "test_isle_aegraph_driver.fmx"
        driver.write_text(DRIVER_FMX, encoding="utf-8")

        cls.driver_bin = build.emit_and_build(
            cls.stage1,
            driver,
            cls.work / "test_isle_aegraph_driver",
            cc=cc,
            work=cls.work,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_isle_and_aegraph_pass_and_deterministic(self) -> None:
        run1 = subprocess.run(
            [str(self.driver_bin)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            run1.returncode,
            0,
            f"driver failed:\nstdout:\n{run1.stdout}\nstderr:\n{run1.stderr}",
        )
        self.assertIn("ALL_OK", run1.stdout)
        self.assertIn("ISLE:", run1.stdout)
        self.assertIn("AEG:", run1.stdout)

        run2 = subprocess.run(
            [str(self.driver_bin)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(run2.returncode, 0)
        self.assertEqual(run1.stdout, run2.stdout, "lowering/simplification must be deterministic")

    def test_module_files_exist_and_are_standalone(self) -> None:
        isle_text = (NATIVE_DIR / "isle_rules.fmx").read_text(encoding="utf-8")
        aeg_text = (NATIVE_DIR / "aegraph.fmx").read_text(encoding="utf-8")
        self.assertIn("module isle_rules;", isle_text)
        self.assertIn("module aegraph;", aeg_text)
        self.assertNotIn("import \"native_core.fmx\";", isle_text)
        self.assertNotIn("import \"native_core.fmx\";", aeg_text)


if __name__ == "__main__":
    unittest.main()
