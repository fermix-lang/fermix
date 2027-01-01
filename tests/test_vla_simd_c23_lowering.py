#!/usr/bin/env python3
"""Contract tests for C23 backend lowering of `vvec[T]`, `vsetvl.[T](rem)`, and `simd_chunks`."""

from __future__ import annotations

import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


class VlaSimdC23LoweringTests(Stage1TestCase):
    work_prefix = "fermix_vla_c23_lowering_"

    def test_vsetvl_turbofish_and_vvec_locals_compile_and_run(self) -> None:
        src = """module vla_vsetvl_tf;

fn lane_f32(rem: usize) -> usize using (Simd) {
    return vsetvl.[f32](rem);
}

fn lane_i32_local(rem: usize) -> usize using (Simd) {
    let vl: usize = vsetvl.[i32](rem);
    let acc: vvec[i32] = vl;
    let _ = acc;
    return vl;
}

fn lane_signed(rem: i64) -> usize using (Simd) {
    return vsetvl.[i64](rem);
}

fn main() -> i32 using (Simd) {
    @assert(lane_f32(0) == 0);
    @assert(lane_signed(-7) == 0);
    @assert(lane_signed(0) == 0);
    let v3: usize = lane_f32(3);
    @assert(v3 >= 1 && v3 <= 3);
    let v16: usize = lane_i32_local(16);
    @assert(v16 >= 1 && v16 <= 16);
    let v37: usize = lane_f32(37);
    @assert(v37 >= 1 && v37 <= 37);
    return 0;
}
"""
        fmx: Path = self.write_file("vla_vsetvl_tf.fmx", src)
        c_out: Path = self.work / "vla_vsetvl_tf.c"
        exe_out: Path = self.work / "vla_vsetvl_tf"

        em = _run([str(self.stage1), "emit", str(fmx), str(c_out)], check=False)
        self.assertEqual(em.returncode, 0, em.stdout + em.stderr)
        c_text = c_out.read_text(encoding="utf-8")
        self.assertIn("__fmx_vsetvl_u(", c_text)
        self.assertIn("__fmx_vsetvl(", c_text)

        cc = _run(
            ["gcc", "-pipe", "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(c_out), "-o", str(exe_out)],
            check=False,
        )
        self.assertEqual(cc.returncode, 0, cc.stdout + cc.stderr)
        run = _run([str(exe_out)], check=False)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_simd_chunks_ro_rw_and_continue_on_all_lengths(self) -> None:
        src = """module vla_simd_chunks_exec;

fn sum_ro(xs: [i64]) -> i64 using (Simd) {
    var acc: i64 = 0;
    for (vl, chunk) in simd_chunks(xs) {
        var i: usize = 0;
        while i < vl {
            acc = acc + chunk[i];
            i = i + 1;
        }
    }
    return acc;
}

fn sum_skip_even_chunks(xs: [i64]) -> i64 using (Simd) {
    var acc: i64 = 0;
    var step: i64 = 0;
    for (vl, chunk) in simd_chunks(xs) {
        step = step + 1;
        if step % 2 == 0 {
            continue;
        }
        var i: usize = 0;
        while i < vl {
            acc = acc + chunk[i];
            i = i + 1;
        }
    }
    return acc;
}

fn scale_rw(inout xs: [i64], factor: i64) -> i64 using (Simd) {
    var total_lanes: i64 = 0;
    for (vl, inout chunk) in simd_chunks(inout xs) {
        total_lanes = total_lanes + (vl as i64);
        var i: usize = 0;
        while i < vl {
            chunk[i] = chunk[i] * factor;
            i = i + 1;
        }
    }
    return total_lanes;
}

fn expected_sum(n: i64) -> i64 {
    return n * (n + 1) / 2;
}

fn main() -> i32 using (Simd) {
    // 1. Empty slice (len = 0)
    var buf0: [i64; 1] = [0];
    let s0_ro: [i64] = buf0[0..0];
    @assert(sum_ro(s0_ro) == 0);
    var s0_rw: [i64] = buf0[0..0];
    @assert(scale_rw(inout s0_rw, 3) == 0);

    // 2. Tail-only slice (len = 3)
    var buf3: [i64; 3] = [1, 2, 3];
    @assert(sum_ro(buf3[0..3]) == expected_sum(3));
    @assert(scale_rw(inout buf3[0..3], 2) == 3);
    @assert(sum_ro(buf3[0..3]) == expected_sum(3) * 2);

    // 3. Exact-multiple slice (len = 16)
    var buf16: [i64; 16] = [0; 16];
    var i: usize = 0;
    while i < 16 {
        buf16[i] = (i as i64) + 1;
        i = i + 1;
    }
    @assert(sum_ro(buf16[0..16]) == expected_sum(16));
    @assert(scale_rw(inout buf16[0..16], 3) == 16);
    @assert(sum_ro(buf16[0..16]) == expected_sum(16) * 3);

    // 4. Odd-length slice (len = 37)
    var buf37: [i64; 37] = [0; 37];
    i = 0;
    while i < 37 {
        buf37[i] = (i as i64) + 1;
        i = i + 1;
    }
    @assert(sum_ro(buf37[0..37]) == expected_sum(37));
    @assert(sum_skip_even_chunks(buf37[0..37]) > 0);
    @assert(scale_rw(inout buf37[0..37], 5) == 37);
    @assert(sum_ro(buf37[0..37]) == expected_sum(37) * 5);

    return 0;
}
"""
        fmx: Path = self.write_file("vla_simd_chunks_exec.fmx", src)
        c_out: Path = self.work / "vla_simd_chunks_exec.c"
        exe_out: Path = self.work / "vla_simd_chunks_exec"

        em = _run([str(self.stage1), "emit", str(fmx), str(c_out)], check=False)
        self.assertEqual(em.returncode, 0, em.stdout + em.stderr)
        c_text = c_out.read_text(encoding="utf-8")
        self.assertIn("__fmx_vsetvl_u(", c_text)
        self.assertIn("__fmx_sc_off_", c_text)
        self.assertIn("FMX_RESTRICT", c_text)

        cc = _run(
            ["gcc", "-pipe", "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(c_out), "-o", str(exe_out)],
            check=False,
        )
        self.assertEqual(cc.returncode, 0, cc.stdout + cc.stderr)
        run = _run([str(exe_out)], check=False)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
