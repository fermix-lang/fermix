#!/usr/bin/env python3
"""End-to-end tests for Thin C23 Backend Slice 1 (`emit_c23_ir.fmx`).

Verifies F-Core v2 Table 3 -> C23 expression lowering across:
- Signed and unsigned integer widths: i8, i16, i32, i64, isize, u8, u16, u32, u64, usize
- Floating-point widths: f32, f64
- Bool, unary ops (-, ~, !), wrapping arithmetic (+, -, *), trapping ops (/, %, <<, >>)
- Comparisons, bitwise ops, short-circuit && / ||
- Explicit scalar `as` casts
- C reserved keyword identifier escaping
- Compilation and execution under both GCC `-O2` and Clang `-O2`
- Deterministic runtime traps on division/modulo by zero and out-of-range shifts
"""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest

try:
    from tests._stage1_harness import RUNTIME_C, RUNTIME_DIR, Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import RUNTIME_C, RUNTIME_DIR, Stage1TestCase  # type: ignore[no-redef]


TYPED_EXPR_PROGRAM = """module c23_ir_expr_slice1;

fn i8_arith(a: i8, b: i8) -> i8 {
    return (a + b) - (a * b);
}

fn i8_neg_bit(a: i8, b: i8) -> i8 {
    return (-a) ^ (~b);
}

fn i8_div_mod(a: i8, b: i8) -> i8 {
    return (a / b) + (a % b);
}

fn i16_arith(a: i16, b: i16) -> i16 {
    return ((a + b) * (a - b)) & (0x0FFF as i16);
}

fn i32_arith(a: i32, b: i32) -> i32 {
    return (a + b) - (a * b);
}

fn i32_div_mod(a: i32, b: i32) -> i32 {
    return (a / b) + (a % b);
}

fn i32_shift(a: i32, b: i32) -> i32 {
    return (a << b) | (a >> b);
}

fn isize_arith(a: isize, b: isize) -> isize {
    return (a + b) * (a - b);
}

fn u8_arith(a: u8, b: u8) -> u8 {
    return (a + b) - (a * b);
}

fn u16_arith(a: u16, b: u16) -> u16 {
    return (a + b) ^ (a - b);
}

fn u32_arith(a: u32, b: u32) -> u32 {
    return (a + b) - (a * b);
}

fn u32_div_mod_shift(a: u32, b: u32, s: u32) -> u32 {
    return ((a / b) + (a % b)) ^ ((a << s) | (a >> s));
}

fn u64_arith(a: u64, b: u64) -> u64 {
    return (a + b) * (a - b);
}

fn usize_arith(a: usize, b: usize) -> usize {
    return (a + b) - (a - b);
}

fn f32_arith(a: f32, b: f32) -> f32 {
    return (a + b) * (a - b);
}

fn f64_arith(a: f64, b: f64) -> f64 {
    return ((a + b) / (a - b)) + (-b);
}

fn scalar_casts(x: i32) -> i64 {
    let b: u8 = (x & 0xFF) as u8;
    let s: i16 = b as i16;
    let u: u32 = s as u32;
    return u as i64;
}

fn short_circuit_and(a: i32, b: i32) -> bool {
    return b != 0 && (a / b) > 2;
}

fn short_circuit_or(a: i32, b: i32) -> bool {
    return b == 0 || (a % b) == 0;
}

fn bool_ops(a: bool, b: bool) -> bool {
    return (!a && b) || (a && !b);
}

fn reserved_kw_ident(switch: i32, register: i32) -> i32 {
    return (switch + register) * 2;
}

fn main() -> i32 {
    // Wrapping signed i8
    if i8_arith(100, 50) != (150 as i8) - ((100 as i8) * (50 as i8)) { return 1; }
    if i8_neg_bit(5, 3) != (-5) ^ (~3) { return 2; }
    if i8_div_mod(20, 6) != 5 { return 3; }

    // i16
    if i16_arith(40, 10) != (1500 & 0x0FFF) { return 4; }

    // i32 wrapping, div/mod, shift
    if i32_arith(1000, 20) != -18980 { return 5; }
    if i32_div_mod(23, 5) != 7 { return 6; }
    if i32_shift(16, 2) != (64 | 4) { return 7; }

    // isize
    if isize_arith(10, 4) != 84 { return 8; }

    // Unsigned widths
    if u8_arith(200, 100) != ((200 as u8) + (100 as u8)) - ((200 as u8) * (100 as u8)) { return 9; }
    if u16_arith(500, 200) != (700 ^ 300) { return 10; }
    if u32_arith(100, 10) != (110 as u32) - (1000 as u32) { return 11; }
    if u32_div_mod_shift(16, 5, 1) != ((3 + 1) ^ (32 | 8)) { return 12; }
    if u64_arith(9, 4) != 65 { return 13; }
    if usize_arith(12, 5) != 10 { return 14; }

    // Floats
    let fr32: f32 = f32_arith(3.0, 1.0);
    if fr32 < 7.9 || fr32 > 8.1 { return 15; }
    let fr64: f64 = f64_arith(6.0, 2.0);
    if fr64 < -0.01 || fr64 > 0.01 { return 16; }

    // Casts
    if scalar_casts(300) != 44 { return 17; }

    // Short-circuit && / || (must not trap when b == 0)
    if short_circuit_and(10, 0) { return 18; }
    if !short_circuit_and(10, 3) { return 19; }
    if !short_circuit_or(10, 0) { return 20; }
    if !short_circuit_or(10, 5) { return 21; }

    // Bool unary/logical
    if !bool_ops(true, false) { return 22; }
    if bool_ops(true, true) { return 23; }

    // C reserved keyword escaping
    if reserved_kw_ident(7, 5) != 24 { return 24; }

    return 0;
}
"""

TRAP_DIV_ZERO_PROGRAM = """module c23_ir_trap_div;

fn div_i32(a: i32, b: i32) -> i32 {
    return a / b;
}

fn main() -> i32 {
    return div_i32(10, 0);
}
"""

TRAP_MOD_ZERO_PROGRAM = """module c23_ir_trap_mod;

fn mod_u32(a: u32, b: u32) -> u32 {
    return a % b;
}

fn main() -> i32 {
    return mod_u32(10, 0) as i32;
}
"""

TRAP_SHIFT_OOB_PROGRAM = """module c23_ir_trap_shl;

fn shl_i32(a: i32, b: i32) -> i32 {
    return a << b;
}

fn main() -> i32 {
    return shl_i32(1, 32);
}
"""


class C23IrExprLoweringTests(Stage1TestCase):
    work_prefix = "fermix_c23_ir_expr_"

    def _emit_c(self, name: str, source: str) -> tuple[str, object]:
        src_path = self.write_file(f"{name}.fmx", source)
        c_path = self.work / f"{name}.c"
        proc = self.run_fmx(str(src_path), str(c_path))
        self.assertEqual(
            proc.returncode,
            0,
            f"[{name}] fermix1 emit failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        return c_path.read_text(encoding="utf-8"), c_path

    def _compile_and_run(self, compiler: str, c_path: object, out_name: str) -> subprocess.CompletedProcess[str]:
        exe_path = self.work / out_name
        last_err = ""
        for std in ("c23", "c2x"):
            cmd = [
                compiler,
                "-O2",
                f"-std={std}",
                f"-I{RUNTIME_DIR}",
                str(c_path),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(exe_path),
            ]
            comp = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if comp.returncode == 0 and exe_path.is_file():
                return subprocess.run([str(exe_path)], capture_output=True, text=True, check=False)
            last_err = f"stdout:\n{comp.stdout}\nstderr:\n{comp.stderr}"
        self.fail(f"[{out_name}] {compiler} compile failed:\n{last_err}")

    def test_typed_expressions_gcc_and_clang_o2(self) -> None:
        c_text, c_path = self._emit_c("typed_expr", TYPED_EXPR_PROGRAM)

        # Confirm emit_c23_ir.fmx lowered typed ops with explicit wrapping helpers / trap guards.
        for marker in (
            "fmx_wrap_add_i8(",
            "fmx_wrap_sub_i8(",
            "fmx_wrap_mul_i8(",
            "fmx_wrap_add_i32(",
            "fmx_wrap_sub_i32(",
            "fmx_wrap_mul_i32(",
            "fmx_wrap_div_i32(",
            "fmx_wrap_mod_i32(",
            "fmx_wrap_add_u32(",
        ):
            self.assertIn(marker, c_text, f"Expected typed IR lowering marker {marker!r} in generated C")

        compilers = [c for c in ("gcc", "clang") if shutil.which(c)]
        self.assertIn("gcc", compilers, "Expected gcc on PATH for C23 IR lowering verification")

        for compiler in compilers:
            run = self._compile_and_run(compiler, c_path, f"typed_expr_{compiler}")
            self.assertEqual(
                run.returncode,
                0,
                f"[{compiler}] typed_expr failed with rc={run.returncode}:\nstdout:\n{run.stdout}\nstderr:\n{run.stderr}",
            )

    def test_trapping_ops_trap_deterministically(self) -> None:
        compilers = [c for c in ("gcc", "clang") if shutil.which(c)]
        cases = (
            ("trap_div_zero", TRAP_DIV_ZERO_PROGRAM),
            ("trap_mod_zero", TRAP_MOD_ZERO_PROGRAM),
            ("trap_shift_oob", TRAP_SHIFT_OOB_PROGRAM),
        )
        for name, src in cases:
            _, c_path = self._emit_c(name, src)
            for compiler in compilers:
                run = self._compile_and_run(compiler, c_path, f"{name}_{compiler}")
                self.assertNotEqual(run.returncode, 0, f"[{name}/{compiler}] expected arithmetic trap, got rc=0")
                combined = f"{run.stdout}\n{run.stderr}"
                self.assertIn(
                    "FERMIX TRAP: code 5",
                    combined,
                    f"[{name}/{compiler}] expected FERMIX TRAP: code 5, got:\n{combined}",
                )


if __name__ == "__main__":
    unittest.main()
