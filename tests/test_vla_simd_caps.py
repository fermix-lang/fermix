#!/usr/bin/env python3
"""Contract tests for Simd capability enforcement on vvec, vsetvl, and simd_chunks."""

from __future__ import annotations

import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


class VlaSimdCapsTests(Stage1TestCase):
    work_prefix = "fermix_vla_simd_caps_"

    def test_vsetvl_turbofish_with_simd_cap_passes_without_e2008(self) -> None:
        src = """module vsetvl_turbofish_ok;

fn step(rem: usize) -> usize using (Simd) {
    return vsetvl.[f32](rem);
}

fn main() -> i32 using (Simd) {
    let vl: usize = step(16);
    @assert(vl >= 1);
    return 0;
}
"""
        fmx: Path = self.write_file("vsetvl_turbofish_ok.fmx", src)
        res = _run([str(self.stage1), "check", str(fmx)], check=False)
        out = res.stdout + res.stderr
        self.assertEqual(res.returncode, 0, out)
        self.assertNotIn("E2007", out)
        self.assertNotIn("E2008", out)

    def test_vsetvl_turbofish_without_simd_cap_fails_e2007(self) -> None:
        src = """module vsetvl_turbofish_missing_cap;

fn step(rem: usize) -> usize {
    return vsetvl.[f32](rem);
}

fn main() -> i32 {
    let vl: usize = step(16);
    return vl as i32;
}
"""
        fmx: Path = self.write_file("vsetvl_turbofish_missing_cap.fmx", src)
        res = _run([str(self.stage1), "check", str(fmx)], check=False)
        out = res.stdout + res.stderr
        self.assertNotEqual(res.returncode, 0, out)
        self.assertIn("E2007", out)
        self.assertIn("Simd", out)

    def test_vsetvl_direct_with_simd_and_avx2_alias_passes(self) -> None:
        src = """module vsetvl_aliases_ok;

fn step_simd(rem: usize) -> usize using (Simd) {
    return vsetvl(rem);
}

fn step_avx2(rem: usize) -> usize using (Avx2) {
    return vsetvl(rem);
}

fn main() -> i32 using (Simd) {
    let a: usize = step_simd(8);
    let b: usize = step_avx2(8);
    return (a + b) as i32;
}
"""
        fmx: Path = self.write_file("vsetvl_aliases_ok.fmx", src)
        res = _run([str(self.stage1), "check", str(fmx)], check=False)
        out = res.stdout + res.stderr
        self.assertEqual(res.returncode, 0, out)
        self.assertNotIn("E2007", out)
        self.assertNotIn("E2008", out)

    def test_simd_chunks_without_simd_cap_fails_e2007(self) -> None:
        src = """module simd_chunks_missing_cap;

fn simd_chunks(n: usize) -> usize {
    return n;
}

fn caller(n: usize) -> usize {
    return simd_chunks(n);
}

fn main() -> i32 {
    return caller(8) as i32;
}
"""
        fmx: Path = self.write_file("simd_chunks_missing_cap.fmx", src)
        res = _run([str(self.stage1), "check", str(fmx)], check=False)
        out = res.stdout + res.stderr
        self.assertNotEqual(res.returncode, 0, out)
        self.assertIn("E2007", out)
        self.assertIn("Simd", out)

    def test_simd_chunks_with_simd_cap_passes_without_e2008(self) -> None:
        src = """module simd_chunks_ok;

fn simd_chunks(n: usize) -> usize {
    return n;
}

fn caller(n: usize) -> usize using (Simd) {
    return simd_chunks(n);
}

fn main() -> i32 using (Simd) {
    return caller(8) as i32;
}
"""
        fmx: Path = self.write_file("simd_chunks_ok.fmx", src)
        res = _run([str(self.stage1), "check", str(fmx)], check=False)
        out = res.stdout + res.stderr
        self.assertEqual(res.returncode, 0, out)
        self.assertNotIn("E2007", out)
        self.assertNotIn("E2008", out)


if __name__ == "__main__":
    unittest.main()
