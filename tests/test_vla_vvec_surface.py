#!/usr/bin/env python3
"""Contract tests for canonical `vvec[T]` surface, E1006/E6002 checks, and `simd_chunks` F-Core v2 lowering."""

from __future__ import annotations

import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


class VlaVvecSurfaceTests(Stage1TestCase):
    work_prefix = "fermix_vla_vvec_"

    def test_vvec_valid_in_local_and_signature_lowers_to_vla(self) -> None:
        src = """module vvec_valid;

fn use_vvec(v: vvec[f32], rem: usize) -> usize using (Simd) {
    return vsetvl(rem);
}

fn use_vvec_i32(rem: usize) -> usize using (Simd) {
    let acc: vvec[i32] = vsetvl.[i32](rem);
    return rem;
}
"""
        fmx: Path = self.write_file("vvec_valid.fmx", src)
        chk = _run([str(self.stage1), "check", str(fmx)], check=False)
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        fc2_out: Path = self.work / "vvec_valid.fcore2"
        em2 = _run([str(self.stage1), "emit-fcore-v2", str(fmx), str(fc2_out)], check=False)
        self.assertEqual(em2.returncode, 0, f"emit-fcore-v2 failed:\n{em2.stdout}\n{em2.stderr}")
        fc2_text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", fc2_text)
        self.assertIn("Vla(type[", fc2_text)
        self.assertIn("SIZELESS", fc2_text)

    def test_vvec_invalid_elem_or_lane_count_rejected_e1006(self) -> None:
        neg_cases = [
            (
                "vvec_lane_count.fmx",
                "module t;\nfn f(v: vvec[f32, 4]) using (Simd) {}\n",
            ),
            (
                "vvec_bool_elem.fmx",
                "module t;\nfn f(v: vvec[bool]) using (Simd) {}\n",
            ),
        ]
        for fname, body in neg_cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, body)
                proc = _run([str(self.stage1), "check", str(p)], check=False)
                self.assertNotEqual(proc.returncode, 0, f"{fname} must fail with E1006")
                self.assertIn("E1006", proc.stdout + proc.stderr)

    def test_vvec_rejected_e6002_in_struct_layout_and_abi(self) -> None:
        neg_cases = [
            (
                "vvec_struct_field.fmx",
                "module t;\nstruct Bad { v: vvec[f32], }\n",
            ),
            (
                "vvec_at_size_of.fmx",
                "module t;\nfn f() -> usize using (Simd) { return @size_of.[vvec[f32]](); }\n",
            ),
            (
                "vvec_sizeof.fmx",
                "module t;\nfn f() -> usize using (Simd) { return sizeof(vvec[f32]); }\n",
            ),
            (
                "vvec_export_param.fmx",
                "module t;\nexport fn f(v: vvec[f32]) -> i32 using (Simd) { return 0; }\n",
            ),
            (
                "vvec_export_ret.fmx",
                "module t;\nexport fn f(v: vvec[f32]) -> vvec[f32] using (Simd) { return v; }\n",
            ),
        ]
        for fname, body in neg_cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, body)
                proc = _run([str(self.stage1), "check", str(p)], check=False)
                self.assertNotEqual(proc.returncode, 0, f"{fname} must fail with E6002")
                self.assertIn("E6002", proc.stdout + proc.stderr)

    def test_simd_chunks_for_range_lowers_cleanly(self) -> None:
        src = """module simd_chunks_ir;

fn scan_ro(xs: [f32]) -> usize using (Simd) {
    var total: usize = 0;
    for (vl, chunk) in simd_chunks(xs) {
        total += vl;
    }
    return total;
}

fn scan_rw(inout xs: [f32]) -> usize using (Simd) {
    var total: usize = 0;
    for (vl, inout chunk) in simd_chunks(inout xs) {
        total += vl;
    }
    return total;
}
"""
        fmx: Path = self.write_file("simd_chunks_ir.fmx", src)
        chk = _run([str(self.stage1), "check", str(fmx)], check=False)
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        fc2_out: Path = self.work / "simd_chunks_ir.fcore2"
        em2 = _run([str(self.stage1), "emit-fcore-v2", str(fmx), str(fc2_out)], check=False)
        self.assertEqual(em2.returncode, 0, f"emit-fcore-v2 failed:\n{em2.stdout}\n{em2.stderr}")
        fc2_text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", fc2_text)
        self.assertIn("effects=Simd", fc2_text)
        self.assertIn("for ( vl , chunk ) in simd_chunks ( xs )", fc2_text)
        self.assertIn("for ( vl , inout chunk ) in simd_chunks ( inout xs )", fc2_text)


if __name__ == "__main__":
    unittest.main()
