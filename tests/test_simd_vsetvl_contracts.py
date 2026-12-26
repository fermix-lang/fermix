#!/usr/bin/env python3
"""End-to-end contract tests for `vsetvl(rem)` signed/unsigned C23 lowering and invariants."""

from __future__ import annotations

import platform
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


class SimdVsetvlContractsTests(Stage1TestCase):
    work_prefix = "fermix_simd_vsetvl_contracts_"

    def test_vsetvl_unsigned_high_bit_no_wrap_and_signed_clamping(self) -> None:
        src = """module vsetvl_signed_unsigned;

fn step_u64(rem: u64) -> usize using (Simd) {
    return vsetvl(rem);
}

fn step_usize(rem: usize) -> usize using (Simd) {
    return vsetvl(rem);
}

fn step_u32(rem: u32) -> usize using (Simd) {
    return vsetvl(rem);
}

fn step_i64(rem: i64) -> usize using (Simd) {
    return vsetvl(rem);
}

fn step_i32(rem: i32) -> usize using (Simd) {
    return vsetvl(rem);
}

fn main() -> i32 using (Simd) {
    // Unsigned zero and high-bit values (> INT64_MAX) must never wrap to 0.
    @assert(step_u64(0u64) == 0);
    let vl_hi: usize = step_u64(0x8000000000000000u64);
    @assert(vl_hi >= 1);
    let vl_max: usize = step_u64(0xFFFFFFFFFFFFFFFFu64);
    @assert(vl_max >= 1);

    // Normal unsigned ranges satisfy 1 <= vl <= rem.
    @assert(step_u64(1u64) == 1);
    let vl_u64_7: usize = step_u64(7u64);
    @assert(vl_u64_7 >= 1 && vl_u64_7 <= 7);

    @assert(step_usize(0) == 0);
    let vl_usize_33: usize = step_usize(33);
    @assert(vl_usize_33 >= 1 && vl_usize_33 <= 33);

    @assert(step_u32(0u32) == 0);
    let vl_u32_9: usize = step_u32(9u32);
    @assert(vl_u32_9 >= 1 && vl_u32_9 <= 9);

    // Signed negative and zero values clamp to 0; positive values satisfy 1 <= vl <= rem.
    @assert(step_i64(0) == 0);
    @assert(step_i64(-1) == 0);
    @assert(step_i64(-9223372036854775807) == 0);
    let vl_i64_5: usize = step_i64(5);
    @assert(vl_i64_5 >= 1 && vl_i64_5 <= 5);

    @assert(step_i32(0) == 0);
    @assert(step_i32(-42) == 0);
    let vl_i32_16: usize = step_i32(16);
    @assert(vl_i32_16 >= 1 && vl_i32_16 <= 16);

    // Literal zero-arg and negative-literal forms.
    @assert(vsetvl() == 0);
    @assert(vsetvl(0) == 0);
    @assert(vsetvl(-5) == 0);
    @assert(vsetvl(1) == 1);
    return 0;
}
"""
        fmx: Path = self.write_file("vsetvl_signed_unsigned.fmx", src)
        chk = _run([str(self.stage1), "check", str(fmx)], check=False)
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        extra_cflags: tuple[str, ...] = (
            ("-D_CRT_SECURE_NO_WARNINGS",)
            if platform.system() == "Windows"
            else ("-Wall", "-Wextra", "-Werror")
        )
        c_text, _ = self.check_emit_compile_run(
            "vsetvl_signed_unsigned_run",
            src,
            link_runtime=True,
            extra_cflags=extra_cflags,
        )
        self.assertIn("#ifndef FMX_VLA_HELPERS", c_text)
        self.assertIn("__fmx_vsetvl_u(uint64_t r)", c_text)
        self.assertIn("__fmx_vsetvl_u((uint64_t)(", c_text)
        self.assertIn("__fmx_vsetvl(int64_t rem)", c_text)
        self.assertIn("__fmx_vsetvl((int64_t)(0))", c_text)

    def test_vsetvl_inferred_let_in_zero_tail_slice_loop(self) -> None:
        src = """module vsetvl_inferred_loop;

fn vla_scale_i32(src: [i32], factor: i32, inout dst: [i32]) -> usize using (Simd)
    where requires(src.len == dst.len)
{
    var i: usize = 0;
    let n: usize = src.len;
    while i < n {
        let vl = vsetvl(n - i);
        @assert(vl >= 1 && vl <= n - i);
        var j: usize = 0;
        while j < vl {
            dst[i + j] = src[i + j] * factor;
            j += 1;
        }
        i += vl;
    }
    return i;
}

fn verify_len(n: usize) -> bool using (Simd) {
    var src: [i32; 33] = [0; 33];
    var dst: [i32; 33] = [0; 33];
    var k: usize = 0;
    while k < n {
        src[k] = (k as i32) * 2 - 5;
        k += 1;
    }
    let done: usize = vla_scale_i32(src[0..n], 3, inout dst[0..n]);
    if done != n {
        return false;
    }
    var m: usize = 0;
    while m < n {
        if dst[m] != src[m] * 3 {
            return false;
        }
        m += 1;
    }
    return true;
}

fn main() -> i32 using (Simd) {
    @assert(verify_len(0));
    @assert(verify_len(1));
    @assert(verify_len(3));
    @assert(verify_len(4));
    @assert(verify_len(7));
    @assert(verify_len(8));
    @assert(verify_len(9));
    @assert(verify_len(15));
    @assert(verify_len(16));
    @assert(verify_len(17));
    @assert(verify_len(33));
    return 0;
}
"""
        extra_cflags: tuple[str, ...] = (
            ("-D_CRT_SECURE_NO_WARNINGS",)
            if platform.system() == "Windows"
            else ("-Wall", "-Wextra", "-Werror")
        )
        c_text, _ = self.check_emit_compile_run(
            "vsetvl_inferred_loop_run",
            src,
            link_runtime=True,
            extra_cflags=extra_cflags,
        )
        self.assertIn("FMX_RESTRICT", c_text)
        self.assertIn("__fmx_vsetvl_u((uint64_t)(", c_text)


if __name__ == "__main__":
    unittest.main()
