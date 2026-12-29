#!/usr/bin/env python3
"""Differential, trap, and short-circuit tests for F-Core v2 Table 3 ANF lowering.

Verifies:
1. Trapping scalar ops (`/`, `%`, `<<`, `>>`) and short-circuit logical ops (`&&`, `||`)
   are excluded from `; pure_c23[...]` and emitted through `; anf_c23[...]` with explicit
   UB-free C89/C99/C23 guards (`fmx_wrap_div_i64`, `fmx_wrap_mod_i64`,
   `fmx_wrap_shl_i64`, `fmx_wrap_shr_i64`, and sequenced ternary `? ... : ...`).
2. `fermix emit-lean` lowers `/`, `%` (Int mode), `<<`, `>>` (BitVec 64 mode), and
   `&&`, `||` (Prop mode) deterministically through `fc2_emit_anf_expr_lean`.
3. Differential execution across legacy `emit_expr*` (bypassing ANF via pure identity
   wrapper call), wired `FC2_EXPR` (`emit --lib`), and direct Table 3 `; anf_c23[...]`
   shadow output matches bit-for-bit across normal and boundary inputs (`0`, `-1`,
   `INT64_MAX`, `INT64_MIN`, shifts `0/1/7/31/63`) under
   `-O2 -fno-wrapv -fsanitize=undefined -fno-sanitize-recover=undefined`.
4. C89/C99/C23 compilation succeeds cleanly with `-Wall -Wextra -Werror`.
5. Division/modulo by zero and shift widths `< 0` or `>= 64` trap deterministically
   with `FERMIX TRAP: code 5` (`FMX_TRAP_ARITH`) and zero UBSan reports.
6. Short-circuit `&&` and `||` preserve left-to-right evaluation and provably skip
   RHS evaluation (both trapping RHS guards and side-effecting RHS negative tests).
"""

from __future__ import annotations

import os
import re
import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase  # type: ignore[no-redef]

PURE_C23_LINE_RE = re.compile(r"^; pure_c23\[(\d+), fn=(\d+)\] = (.+)$", re.MULTILINE)
ANF_C23_LINE_RE = re.compile(r"^; anf_c23\[(\d+), fn=(\d+)\] = (.+)$", re.MULTILINE)


class FcoreV2AnfTrappingShortcircuitTests(Stage1TestCase):
    work_prefix = "fermix_fcore_v2_anf_trap_sc_"

    def test_emit_fcore_v2_anf_shadow_and_purity_boundary(self) -> None:
        sample = self.write_file(
            "anf_shadow_boundary.fmx",
            """module anf_shadow_boundary;

fn helper(x: i64) -> i64 {
    return x + 1;
}

fn s_div(a: i64, b: i64) -> i64 {
    return a / b;
}

fn s_mod(a: i64, b: i64) -> i64 {
    return a % b;
}

fn s_shl(a: i64, b: i64) -> i64 {
    return a << b;
}

fn s_shr(a: i64, b: i64) -> i64 {
    return a >> b;
}

fn s_and(a: i64, b: i64) -> bool {
    return a > 0 && b > 0;
}

fn s_or(a: i64, b: i64) -> bool {
    return a == 0 || b == 0;
}

fn s_call_excluded(x: i64) -> i64 {
    return helper(x) / 2;
}
""",
        )
        fc2_a = self.work / "anf_a.fc2"
        fc2_b = self.work / "anf_b.fc2"
        pa = self.run_fmx("emit-fcore-v2", str(sample), str(fc2_a))
        pb = self.run_fmx("emit-fcore-v2", str(sample), str(fc2_b))
        self.assertEqual(pa.returncode, 0, f"emit-fcore-v2 failed:\n{pa.stdout}\n{pa.stderr}")
        self.assertEqual(pb.returncode, 0, f"emit-fcore-v2 (2nd) failed:\n{pb.stdout}\n{pb.stderr}")

        text_a = fc2_a.read_text(encoding="utf-8")
        text_b = fc2_b.read_text(encoding="utf-8")
        self.assertEqual(text_a, text_b, "emit-fcore-v2 output must be deterministic")
        self.assertIn("; verifier: ok", text_a)

        pure_by_fn: dict[int, list[str]] = {}
        for _, fn_idx_s, c_expr in PURE_C23_LINE_RE.findall(text_a):
            pure_by_fn.setdefault(int(fn_idx_s), []).append(c_expr)
        all_pure = "\n".join(e for exprs in pure_by_fn.values() for e in exprs)
        for forbidden in ("fmx_wrap_div_i64", "fmx_wrap_mod_i64", "fmx_wrap_shl_i64", "fmx_wrap_shr_i64", " ? ", "helper("):
            self.assertNotIn(forbidden, all_pure, f"ANF/impure op {forbidden!r} leaked into pure_c23:\n{all_pure}")

        anf_by_fn: dict[int, list[str]] = {}
        for _, fn_idx_s, c_expr in ANF_C23_LINE_RE.findall(text_a):
            anf_by_fn.setdefault(int(fn_idx_s), []).append(c_expr)

        self.assertEqual(anf_by_fn[1][-1], "fmx_wrap_div_i64(a, b)")
        self.assertEqual(anf_by_fn[2][-1], "fmx_wrap_mod_i64(a, b)")
        self.assertEqual(anf_by_fn[3][-1], "fmx_wrap_shl_i64(a, b)")
        self.assertEqual(anf_by_fn[4][-1], "fmx_wrap_shr_i64(a, b)")
        self.assertIn(" && ", anf_by_fn[5][-1])
        self.assertNotIn(") ? ((bool)(!!(", anf_by_fn[5][-1])
        self.assertIn(" || ", anf_by_fn[6][-1])
        self.assertNotIn(") ? true : ((bool)(!!(", anf_by_fn[6][-1])
        self.assertNotIn(7, anf_by_fn, "Call-bearing expression must not enter anf_c23")

    def test_emit_lean_anf_trapping_and_shortcircuit_deterministic(self) -> None:
        sample = self.write_file(
            "lean_anf.fmx",
            """module lean_anf;

fn div_mod_int(a: i64, b: i64) -> i64 {
    return (a / b) + (a % b);
}

fn shifts_bv(a: u64, b: u64) -> u64 {
    return (a << b) | (a >> b);
}

fn logic_prec(a: i64, b: i64, c: i64) -> bool {
    return a > 0 && b > 0 || c == 0;
}

fn guard_div(a: i64) -> bool {
    return a != 0 && (100 / a > 1);
}

fn prop_eq_logic(a: i64, b: i64, c: i64) -> bool {
    return (a > 0 && b > 0) == (c > 0);
}
""",
        )
        lean_a = self.work / "lean_anf_a.lean"
        lean_b = self.work / "lean_anf_b.lean"
        pa = self.run_fmx("emit-lean", str(sample), str(lean_a))
        pb = self.run_fmx("emit-lean", str(sample), str(lean_b))
        self.assertEqual(pa.returncode, 0, f"emit-lean failed:\n{pa.stdout}\n{pa.stderr}")
        self.assertEqual(pb.returncode, 0, f"emit-lean (2nd) failed:\n{pb.stdout}\n{pb.stderr}")

        text_a = lean_a.read_text(encoding="utf-8")
        text_b = lean_b.read_text(encoding="utf-8")
        self.assertEqual(text_a, text_b, "emit-lean output must be deterministic")

        self.assertIn("((((a) / (b))) + (((a) % (b))))", text_a)
        self.assertIn("((((a) <<< (b))) ||| (((a) >>> (b))))", text_a)
        self.assertIn("(decide (((((((a) > (0))) /\\ (((b) > (0))))) \\/ (((c) = (0))))))", text_a)
        self.assertIn("(decide (((((a) != (0))) /\\ (((((100) / (a))) > (1))))))", text_a)
        self.assertIn("(decide (((((((a) > (0))) /\\ (((b) > (0))))) = (((c) > (0))))))", text_a)

    def test_differential_c23_c99_c89_and_boundary_execution(self) -> None:
        sample = self.write_file(
            "diff_anf.fmx",
            """module diff_anf;

fn id_i64(x: i64) -> i64 {
    return x;
}

fn f_div(a: i64, b: i64) -> i64 {
    return a / b;
}

fn f_mod(a: i64, b: i64) -> i64 {
    return a % b;
}

fn f_div_mod_mix(a: i64, b: i64) -> i64 {
    return (a / b) + (a % b);
}

fn f_shl(a: i64, b: i64) -> i64 {
    return a << b;
}

fn f_shr(a: i64, b: i64) -> i64 {
    return a >> b;
}

fn f_shl_const_signbit() -> i64 {
    return 1 << 63;
}

fn f_div_legacy(a: i64, b: i64) -> i64 {
    return id_i64(a) / b;
}

fn f_mod_legacy(a: i64, b: i64) -> i64 {
    return id_i64(a) % b;
}

fn f_shl_legacy(a: i64, b: i64) -> i64 {
    return id_i64(a) << b;
}

fn f_shr_legacy(a: i64, b: i64) -> i64 {
    return id_i64(a) >> b;
}

fn b_and_or(a: i64, b: i64, c: i64) -> bool {
    return a > 0 && b > 0 || c == 0;
}

fn b_guard_div(a: i64) -> bool {
    return a != 0 && (100 / a > 1);
}

fn b_guard_or_div(a: i64) -> bool {
    return a == 0 || (100 / a > 1);
}

fn b_guard_shift(a: i64) -> bool {
    return a >= 0 && a < 64 && ((1 << a) != 0);
}

fn b_const_sc_and() -> bool {
    return false && (10 / 0 == 0);
}

fn b_const_sc_or() -> bool {
    return true || (10 / 0 == 0);
}

fn f_div_const_zero() -> i64 {
    return 10 / 0;
}

fn f_shl_const_oob() -> i64 {
    return 1 << 64;
}

fn bump(inout counter: i64) -> bool {
    counter = counter + 1;
    return true;
}

fn log_step(inout log0: i64, inout log1: i64, inout idx: i64, tag: i64, ret: bool) -> bool {
    if idx == 0 {
        log0 = tag;
    } else {
        log1 = tag;
    }
    idx = idx + 1;
    return ret;
}

fn sc_side_effect_and_skip(a: i64, inout counter: i64) -> bool {
    return a > 0 && bump(inout counter);
}

fn sc_side_effect_or_skip(a: i64, inout counter: i64) -> bool {
    return a == 0 || bump(inout counter);
}

fn sc_l2r_trace_and(first_ok: bool, second_ok: bool, inout log0: i64, inout log1: i64, inout idx: i64) -> bool {
    return log_step(inout log0, inout log1, inout idx, 1, first_ok) && log_step(inout log0, inout log1, inout idx, 2, second_ok);
}

fn sc_l2r_trace_or(first_ok: bool, second_ok: bool, inout log0: i64, inout log1: i64, inout idx: i64) -> bool {
    return log_step(inout log0, inout log1, inout idx, 1, first_ok) || log_step(inout log0, inout log1, inout idx, 2, second_ok);
}
""",
        )

        # Verify direct Table 3 ANF shadow dump matches wired codegen.
        fc2_out = self.work / "diff_anf.fc2"
        p_fc2 = self.run_fmx("emit-fcore-v2", str(sample), str(fc2_out))
        self.assertEqual(p_fc2.returncode, 0, f"emit-fcore-v2 failed:\n{p_fc2.stdout}\n{p_fc2.stderr}")
        fc2_text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", fc2_text)
        anf_by_fn: dict[int, list[str]] = {}
        for _, fn_idx_s, c_expr in ANF_C23_LINE_RE.findall(fc2_text):
            anf_by_fn.setdefault(int(fn_idx_s), []).append(c_expr)

        # Emit C23, C99, and C89 libraries to verify cross-standard portability.
        cc = os.environ.get("CC", "gcc")
        lib_prefix = self.work / "diff_anf_lib"
        p_emit = self.run_fmx("emit", "--lib", str(sample), str(lib_prefix))
        self.assertEqual(p_emit.returncode, 0, f"emit --lib failed:\n{p_emit.stdout}\n{p_emit.stderr}")
        emitted_c = (self.work / "diff_anf_lib.c").read_text(encoding="utf-8")

        for marker in (
            "fmx_wrap_div_i64(a, b)",
            "fmx_wrap_mod_i64(a, b)",
            "fmx_wrap_shl_i64(a, b)",
            "fmx_wrap_shr_i64(a, b)",
            "fmx_wrap_shl_i64((int64_t)1, (int64_t)63)",
            " && ",
            " || ",
        ):
            self.assertIn(marker, emitted_c, f"Missing expected FC2_EXPR ANF marker {marker!r}")
        for noisy in (") ? ((bool)(!!(", ") ? true : ((bool)(!!("):
            self.assertNotIn(noisy, emitted_c, f"Unexpected nested ternary bool noise {noisy!r}")

        for c_std, std_flags in (
            ("c99", ["-std=c99", "-Wall", "-Wextra", "-Werror"]),
            ("c89", ["-std=c89", "-pedantic", "-Wall", "-Wextra", "-Werror", "-Wno-long-long"]),
        ):
            std_prefix = self.work / f"diff_anf_{c_std}"
            ps = self.run_fmx("emit", "--lib", f"--c-std={c_std}", str(sample), str(std_prefix))
            self.assertEqual(ps.returncode, 0, f"emit --c-std={c_std} failed:\n{ps.stdout}\n{ps.stderr}")
            std_c = self.work / f"diff_anf_{c_std}.c"
            std_o = self.work / f"diff_anf_{c_std}.o"
            cs = subprocess.run([cc, *std_flags, "-fno-wrapv", "-c", str(std_c), "-o", str(std_o)], capture_output=True, text=True, check=False)
            self.assertEqual(cs.returncode, 0, f"{c_std} compile failed:\n{cs.stdout}\n{cs.stderr}")

        shadow_defs = [
            f"static int64_t shadow_div(int64_t a, int64_t b) {{ return {anf_by_fn[1][-1]}; }}",
            f"static int64_t shadow_mod(int64_t a, int64_t b) {{ return {anf_by_fn[2][-1]}; }}",
            f"static int64_t shadow_div_mod_mix(int64_t a, int64_t b) {{ return {anf_by_fn[3][-1]}; }}",
            f"static int64_t shadow_shl(int64_t a, int64_t b) {{ return {anf_by_fn[4][-1]}; }}",
            f"static int64_t shadow_shr(int64_t a, int64_t b) {{ return {anf_by_fn[5][-1]}; }}",
            f"static bool shadow_and_or(int64_t a, int64_t b, int64_t c) {{ return {anf_by_fn[11][-1]}; }}",
        ]

        harness_c = self.work / "diff_anf_harness.c"
        harness_c.write_text(
            emitted_c
            + "\n#include <stdio.h>\n#include <string.h>\n"
            + "\n".join(shadow_defs)
            + """
static int64_t ref_shl_i64(int64_t a, int64_t b) {
    uint64_t u = (uint64_t)a << (unsigned int)b;
    return fmx_from_u_i64(u);
}

static int64_t ref_shr_i64(int64_t a, int64_t b) {
    uint64_t u = (uint64_t)a;
    if (a < 0 && b > 0) {
        return fmx_from_u_i64((u >> (unsigned int)b) | ((~(uint64_t)0) << (unsigned int)(64 - b)));
    }
    return fmx_from_u_i64(u >> (unsigned int)b);
}

int main(int argc, char **argv) {
    const char *mode = (argc > 1) ? argv[1] : "all";
    if (strcmp(mode, "trap_div_zero") == 0) { (void)f_div(42, 0); return 0; }
    if (strcmp(mode, "trap_mod_zero") == 0) { (void)f_mod(42, 0); return 0; }
    if (strcmp(mode, "trap_div_const_zero") == 0) { (void)f_div_const_zero(); return 0; }
    if (strcmp(mode, "trap_shl_neg") == 0) { (void)f_shl(1, -1); return 0; }
    if (strcmp(mode, "trap_shl_64") == 0) { (void)f_shl(1, 64); return 0; }
    if (strcmp(mode, "trap_shl_min") == 0) { (void)f_shl(1, INT64_MIN); return 0; }
    if (strcmp(mode, "trap_shl_max") == 0) { (void)f_shl(1, INT64_MAX); return 0; }
    if (strcmp(mode, "trap_shl_const_oob") == 0) { (void)f_shl_const_oob(); return 0; }
    if (strcmp(mode, "trap_shr_neg") == 0) { (void)f_shr(-1, -1); return 0; }
    if (strcmp(mode, "trap_shr_64") == 0) { (void)f_shr(-1, 64); return 0; }
    if (strcmp(mode, "trap_shr_min") == 0) { (void)f_shr(-1, INT64_MIN); return 0; }
    if (strcmp(mode, "trap_shr_max") == 0) { (void)f_shr(-1, INT64_MAX); return 0; }

    const int64_t vals[] = {
        0, 1, -1, 2, -2, 7, 42, -99, 255, 1024,
        INT64_MAX, INT64_MIN, INT64_MAX - 1, INT64_MIN + 1
    };
    const int64_t shifts[] = { 0, 1, 7, 31, 63 };
    const size_t nv = sizeof(vals) / sizeof(vals[0]);
    const size_t ns = sizeof(shifts) / sizeof(shifts[0]);

    for (size_t i = 0; i < nv; i++) {
        int64_t a = vals[i];
        for (size_t j = 0; j < nv; j++) {
            int64_t b = vals[j];
            if (b != 0) {
                int64_t q = f_div(a, b);
                int64_t r = f_mod(a, b);
                if (q != shadow_div(a, b) || q != f_div_legacy(a, b)) return 1;
                if (r != shadow_mod(a, b) || r != f_mod_legacy(a, b)) return 2;
                if (f_div_mod_mix(a, b) != shadow_div_mod_mix(a, b)) return 3;
            }
            for (size_t k = 0; k < nv; k++) {
                int64_t c = vals[k];
                bool ref_bo = ((a > 0 && b > 0) || c == 0);
                if (b_and_or(a, b, c) != ref_bo || shadow_and_or(a, b, c) != ref_bo) return 4;
            }
        }
        for (size_t s = 0; s < ns; s++) {
            int64_t sh = shifts[s];
            int64_t l = f_shl(a, sh);
            int64_t r = f_shr(a, sh);
            if (l != shadow_shl(a, sh) || l != ref_shl_i64(a, sh)) return 5;
            if (r != shadow_shr(a, sh) || r != ref_shr_i64(a, sh)) return 6;
            if (a >= 0) {
                if (sh < 63 && ((uint64_t)a <= ((uint64_t)INT64_MAX >> (unsigned int)sh))) {
                    if (l != f_shl_legacy(a, sh)) return 7;
                }
                if (r != f_shr_legacy(a, sh)) return 8;
            }
        }
    }

    if (f_div(INT64_MIN, -1) != INT64_MIN) return 9;
    if (f_mod(INT64_MIN, -1) != 0) return 10;
    if (f_shl_const_signbit() != INT64_MIN) return 11;
    if (f_shl(1, 63) != INT64_MIN) return 12;
    if (f_shl(-1, 1) != -2) return 13;
    if (f_shr(INT64_MIN, 1) != (INT64_MIN / 2)) return 14;
    if (f_shr(INT64_MIN, 63) != -1) return 15;
    if (f_shr(-1, 63) != -1) return 16;

    /* Short-circuit trapping RHS guards (must NOT trap). */
    if (b_guard_div(0) != false) return 20;
    if (b_guard_div(50) != true) return 21;
    if (b_guard_or_div(0) != true) return 22;
    if (b_guard_or_div(200) != false) return 23;
    if (b_guard_shift(-1) != false) return 24;
    if (b_guard_shift(64) != false) return 25;
    if (b_guard_shift(63) != true) return 26;
    if (b_const_sc_and() != false) return 27;
    if (b_const_sc_or() != true) return 28;

    /* Short-circuit side-effect skip negative tests and left-to-right trace checks. */
    int64_t counter = 0;
    if (sc_side_effect_and_skip(0, &counter) != false || counter != 0) return 30;
    if (sc_side_effect_and_skip(1, &counter) != true || counter != 1) return 31;
    counter = 0;
    if (sc_side_effect_or_skip(0, &counter) != true || counter != 0) return 32;
    if (sc_side_effect_or_skip(1, &counter) != true || counter != 1) return 33;

    int64_t log0 = 0, log1 = 0;
    int64_t idx = 0;
    if (sc_l2r_trace_and(false, true, &log0, &log1, &idx) != false || idx != 1 || log0 != 1) return 34;
    log0 = 0; log1 = 0; idx = 0;
    if (sc_l2r_trace_and(true, false, &log0, &log1, &idx) != false || idx != 2 || log0 != 1 || log1 != 2) return 35;
    log0 = 0; log1 = 0; idx = 0;
    if (sc_l2r_trace_or(true, false, &log0, &log1, &idx) != true || idx != 1 || log0 != 1) return 36;
    log0 = 0; log1 = 0; idx = 0;
    if (sc_l2r_trace_or(false, true, &log0, &log1, &idx) != true || idx != 2 || log0 != 1 || log1 != 2) return 37;
    return 0;
}
""",
            encoding="utf-8",
        )

        bin_path = self.work / "diff_anf_harness"
        cc_res = subprocess.run(
            [
                cc,
                "-std=c23",
                "-O2",
                "-fno-wrapv",
                "-fsanitize=undefined",
                "-fno-sanitize-recover=undefined",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(harness_c),
                "-o",
                str(bin_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(cc_res.returncode, 0, f"C23 UBSan compile failed:\n{cc_res.stdout}\n{cc_res.stderr}")

        run_ok = subprocess.run([str(bin_path), "all"], capture_output=True, text=True, check=False)
        self.assertEqual(run_ok.returncode, 0, f"Differential run failed rc={run_ok.returncode}:\n{run_ok.stdout}\n{run_ok.stderr}")
        self.assertNotIn("runtime error:", run_ok.stderr)

        for trap_mode in (
            "trap_div_zero",
            "trap_mod_zero",
            "trap_div_const_zero",
            "trap_shl_neg",
            "trap_shl_64",
            "trap_shl_min",
            "trap_shl_max",
            "trap_shl_const_oob",
            "trap_shr_neg",
            "trap_shr_64",
            "trap_shr_min",
            "trap_shr_max",
        ):
            proc = subprocess.run([str(bin_path), trap_mode], capture_output=True, text=True, check=False)
            self.assertNotEqual(proc.returncode, 0, f"{trap_mode} must trap cleanly")
            self.assertNotIn("runtime error:", proc.stderr, f"{trap_mode} triggered UBSan:\n{proc.stderr}")

    def test_standalone_trapping_ops_emit_fmx_trap_arith_code(self) -> None:
        cc = os.environ.get("CC", "gcc")
        cases = (
            ("trap_div_zero_exe", "let a: i64 = 42; let b: i64 = 0; let r: i64 = a / b; if r == 999 { return 1; } return 0;"),
            ("trap_mod_zero_exe", "let a: i64 = 42; let b: i64 = 0; let r: i64 = a % b; if r == 999 { return 1; } return 0;"),
            ("trap_shl_neg_exe", "let a: i64 = 1; let b: i64 = -1; let r: i64 = a << b; if r == 999 { return 1; } return 0;"),
            ("trap_shl_64_exe", "let a: i64 = 1; let b: i64 = 64; let r: i64 = a << b; if r == 999 { return 1; } return 0;"),
            ("trap_shr_64_exe", "let a: i64 = -1; let b: i64 = 64; let r: i64 = a >> b; if r == 999 { return 1; } return 0;"),
        )
        for name, body in cases:
            src = self.write_file(f"{name}.fmx", f"module {name};\n\nfn main() -> i32 {{\n    {body}\n}}\n")
            c_out = self.work / f"{name}.c"
            bin_out = self.work / name
            p_emit = self.run_fmx("emit", str(src), str(c_out))
            self.assertEqual(p_emit.returncode, 0, f"emit {name} failed:\n{p_emit.stdout}\n{p_emit.stderr}")
            cc_res = subprocess.run(
                [
                    cc,
                    "-std=c23",
                    "-O2",
                    "-fno-wrapv",
                    "-fsanitize=undefined",
                    "-fno-sanitize-recover=undefined",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    str(c_out),
                    "-o",
                    str(bin_out),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cc_res.returncode, 0, f"compile {name} failed:\n{cc_res.stdout}\n{cc_res.stderr}")
            proc = subprocess.run([str(bin_out)], capture_output=True, text=True, check=False)
            self.assertNotEqual(proc.returncode, 0, f"{name} must trap cleanly")
            self.assertIn("FERMIX TRAP: code 5", proc.stderr, f"{name} stderr mismatch:\n{proc.stderr}")
            self.assertNotIn("runtime error:", proc.stderr, f"{name} triggered UBSan:\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
