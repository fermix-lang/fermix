#!/usr/bin/env python3
"""Contract tests for VLA SIMD lowering, `vsetvl(rem)` slice binding, `Simd` capability decoupling, and extended `E6002`."""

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


class VlaSimdLoweringTests(Stage1TestCase):
    work_prefix = "fermix_vla_simd_"

    def test_vsetvl_zero_tail_slice_loop_and_fcore_v2_lowering(self) -> None:
        src = """module vla_slice_loop;

fn vla_add_i64(a: [i64], b: [i64], inout dst: [i64]) -> usize using (Simd)
    where requires(a.len == b.len && b.len == dst.len)
{
    var i: usize = 0;
    let n: usize = a.len;
    while i < n {
        let rem: usize = n - i;
        let vl: usize = vsetvl(rem);
        @assert(vl >= 1 && vl <= rem);
        var j: usize = 0;
        while j < vl {
            dst[i + j] = a[i + j] + b[i + j];
            j += 1;
        }
        i += vl;
    }
    return i;
}

fn check_len(n: usize) -> bool using (Simd) {
    var a: [i64; 33] = [0; 33];
    var b: [i64; 33] = [0; 33];
    var dst: [i64; 33] = [0; 33];
    var k: usize = 0;
    while k < n {
        a[k] = (k as i64) * 3 + 1;
        b[k] = (k as i64) * 7 - 2;
        k += 1;
    }
    let processed: usize = vla_add_i64(a[0..n], b[0..n], inout dst[0..n]);
    if processed != n {
        return false;
    }
    var m: usize = 0;
    while m < n {
        if dst[m] != a[m] + b[m] {
            return false;
        }
        m += 1;
    }
    return true;
}

fn main() -> i32 using (Simd) {
    @assert(vsetvl(0) == 0);
    @assert(vsetvl(-5) == 0);
    @assert(vsetvl(1) == 1);
    @assert(check_len(0));
    @assert(check_len(1));
    @assert(check_len(3));
    @assert(check_len(7));
    @assert(check_len(8));
    @assert(check_len(9));
    @assert(check_len(16));
    @assert(check_len(17));
    @assert(check_len(33));
    return 0;
}
"""
        fmx: Path = self.write_file("vla_slice_loop.fmx", src)
        fc2_out: Path = self.work / "vla_slice_loop.fcore2"
        em2 = _run([str(self.stage1), "emit-fcore-v2", str(fmx), str(fc2_out)], check=False)
        self.assertEqual(em2.returncode, 0, f"emit-fcore-v2 failed:\n{em2.stdout}\n{em2.stderr}")
        fc2_text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", fc2_text)
        self.assertIn("effects=Simd", fc2_text)
        self.assertIn("Vsetvl(expr[", fc2_text)

        sanitize = None if platform.system() == "Windows" else "address,undefined"
        extra_cflags = ("-D_CRT_SECURE_NO_WARNINGS",) if platform.system() == "Windows" else ()
        c_text, _ = self.check_emit_compile_run(
            "vla_slice_loop_run",
            src,
            link_runtime=True,
            sanitize=sanitize,
            extra_cflags=extra_cflags,
        )
        self.assertIn("FMX_RESTRICT", c_text)
        self.assertIn("__fmx_vsetvl(", c_text)
        self.assertIn("FMX_MAYBE_UNUSED static FMX_INLINE size_t __fmx_vsetvl_u(uint64_t r)", c_text)
        self.assertIn("FMX_MAYBE_UNUSED static FMX_INLINE size_t __fmx_vsetvl(int64_t rem)", c_text)
        self.assertIn("#ifndef FMX_VLA_HELPERS", c_text)

    def test_simd_capability_decoupling_and_cpu_has_specialization(self) -> None:
        pos = self.write_file(
            "simd_cap_pos.fmx",
            """module simd_cap_pos;

fn vla_step(rem: usize) -> usize using (Simd) {
    return vsetvl(rem);
}

fn dispatch_rvv(rem: usize) -> usize {
    if @cpu_has(Rvv) {
        return vla_step(rem);
    } else {
        return rem;
    }
}

fn dispatch_neon(rem: usize) -> usize {
    if @cpu_has(Neon) {
        return vla_step(rem);
    } else {
        return rem;
    }
}

fn dispatch_avx2(rem: usize) -> usize {
    if @cpu_has(Avx2) {
        return vla_step(rem);
    } else {
        return rem;
    }
}

fn legacy_avx2_cap(rem: usize) -> usize using (Avx2) {
    return vsetvl(rem);
}

fn main() -> i32 using (Simd) {
    let r1: usize = dispatch_rvv(5);
    let r2: usize = dispatch_neon(5);
    let r3: usize = dispatch_avx2(5);
    let r4: usize = legacy_avx2_cap(5);
    @assert(r1 >= 1 && r1 <= 5);
    @assert(r2 >= 1 && r2 <= 5);
    @assert(r3 >= 1 && r3 <= 5);
    @assert(r4 >= 1 && r4 <= 5);
    return 0;
}
""",
        )
        chk = _run([str(self.stage1), "check", str(pos)], check=False)
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        fc2_out = self.work / "simd_cap_pos.fcore2"
        em2 = _run([str(self.stage1), "emit-fcore-v2", str(pos), str(fc2_out)], check=False)
        self.assertEqual(em2.returncode, 0, em2.stderr)
        fc2_text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("effects=Simd", fc2_text)
        self.assertNotIn("effects=Avx2", fc2_text)
        self.assertIn("CpuHas(Rvv)", fc2_text)
        self.assertIn("CpuHas(Neon)", fc2_text)
        self.assertIn("CpuHas(Avx2)", fc2_text)

        neg_cases = [
            (
                "vsetvl_unguarded.fmx",
                "module t;\nfn main() -> i32 { return vsetvl(4) as i32; }\n",
            ),
            (
                "simd_cap_unguarded.fmx",
                "module t;\nfn k(rem: usize) -> usize using (Simd) { return vsetvl(rem); }\nfn main() -> i32 { return k(4) as i32; }\n",
            ),
            (
                "simd_cap_else_branch.fmx",
                "module t;\nfn k(rem: usize) -> usize using (Simd) { return vsetvl(rem); }\nfn f(rem: usize) -> usize { if @cpu_has(Rvv) { return 1; } else { return k(rem); } }\n",
            ),
        ]
        for fname, body in neg_cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, body)
                proc = _run([str(self.stage1), "check", str(p)], check=False)
                self.assertEqual(proc.returncode, 1, f"{fname} must fail capability check")
                self.assertIn("E2007", proc.stdout + proc.stderr)

    def test_vla_fcore_v2_sizeless_layout_marker(self) -> None:
        src = self.write_file(
            "vla_type_ir.fmx",
            """module vla_type_ir;

fn use_vla(v: Vla[f32], rem: usize) -> usize using (Simd) {
    return vsetvl(rem);
}
""",
        )
        fc2_out = self.work / "vla_type_ir.fcore2"
        em2 = _run([str(self.stage1), "emit-fcore-v2", str(src), str(fc2_out)], check=False)
        self.assertEqual(em2.returncode, 0, em2.stdout + em2.stderr)
        fc2_text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", fc2_text)
        self.assertIn("Vla(type[", fc2_text)
        self.assertIn("SIZELESS", fc2_text)
        self.assertIn("LAYOUT_SIZELESS_VLA", fc2_text)

    def test_e6002_vla_sizeless_register_only_guards(self) -> None:
        neg_cases = [
            (
                "e6002_vla_struct_field.fmx",
                "module t;\nstruct Bad { lanes: Vla[f32] }\n",
            ),
            (
                "e6002_vla_frozen_struct_field.fmx",
                "module t;\nfrozen struct BadFrozen { lanes: Vla[i32] }\n",
            ),
            (
                "e6002_vla_resilient_struct_field.fmx",
                "module t;\nresilient struct BadRes { lanes: Vla[f64] }\n",
            ),
            (
                "e6002_vla_resilient_mod_field.fmx",
                'export module t abi("1.0") resilient;\npub struct ImplicitRes { lanes: Vla[u8] }\n',
            ),
            (
                "e6002_vla_sizeof_type.fmx",
                "module t;\nfn f() -> i64 using (Simd) { return sizeof(Vla[f32]) as i64; }\n",
            ),
            (
                "e6002_vla_at_sizeof_type.fmx",
                "module t;\nfn f() -> i64 using (Simd) { return @size_of(Vla[i32]) as i64; }\n",
            ),
            (
                "e6002_vla_alignof_type.fmx",
                "module t;\nfn f() -> i64 using (Simd) { return alignof(Vla[f64]) as i64; }\n",
            ),
            (
                "e6002_vla_sizeof_var.fmx",
                "module t;\nfn f(v: Vla[f32]) -> i64 using (Simd) { return sizeof(v) as i64; }\n",
            ),
            (
                "e6002_vla_export_c_param.fmx",
                'module t;\nexport "C" fn f(v: Vla[f32]) -> i32 using (Simd) { return 0; }\n',
            ),
            (
                "e6002_vla_export_c_in_param.fmx",
                'module t;\nexport "C" fn f(@byref v: Vla[f32]) -> i32 using (Simd) { return 0; }\n',
            ),
            (
                "e6002_vla_export_c_inout_param.fmx",
                'module t;\nexport "C" fn f(inout v: Vla[f32]) -> i32 using (Simd) { return 0; }\n',
            ),
            (
                "e6002_vla_export_c_ret.fmx",
                'module t;\nexport "C" fn f() -> Vla[i32] using (Simd) { var v: Vla[i32]; return v; }\n',
            ),
            (
                "e6002_vla_at_export.fmx",
                'module t;\n@export("C")\npub fn f(v: Vla[u8]) -> i32 using (Simd) { return 0; }\n',
            ),
            (
                "e6002_vla_extern_c.fmx",
                'module t;\nextern "C" fn ext_vla(v: Vla[f64]) -> i32;\n',
            ),
        ]
        for fname, body in neg_cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, body)
                proc = _run([str(self.stage1), "check", str(p)], check=False)
                self.assertEqual(proc.returncode, 1, f"{fname} must fail with E6002")
                self.assertIn("E6002", proc.stdout + proc.stderr)

    def test_vla_invalid_element_and_lane_count_rejected(self) -> None:
        cases = [
            ("vla_bad_elem.fmx", "module t;\nfn f(v: Vla[bool]) -> i32 using (Simd) { return 0; }\n"),
            ("vla_extra_lane.fmx", "module t;\nfn f(v: Vla[f32, 4]) -> i32 using (Simd) { return 0; }\n"),
        ]
        for fname, body in cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, body)
                proc = _run([str(self.stage1), "check", str(p)], check=False)
                self.assertEqual(proc.returncode, 1, f"{fname} must fail with E1006")
                self.assertIn("E1006", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
