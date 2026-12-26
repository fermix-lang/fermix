#!/usr/bin/env python3
"""Contract tests for generic turbofish `using(...)` capability propagation (Refs: #639)."""

from __future__ import annotations

import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


class SimdTurbofishCapsTests(Stage1TestCase):
    work_prefix = "fermix_simd_turbofish_caps_"

    def _check_src(self, name: str, src: str):
        fmx: Path = self.write_file(f"{name}.fmx", src)
        return _run([str(self.stage1), "check", str(fmx)], check=False)

    def test_simd_turbofish_caller_with_using_simd_no_e2008(self) -> None:
        src = """module simd_turbofish_ok;

fn vla_copy[T](dst: [T], src: [T]) using (Simd) {
    let vl: usize = vsetvl(src.len);
    let _ = dst;
    let _ = vl;
}

fn caller_ok(dst: [i32], src: [i32]) using (Simd) {
    vla_copy.[i32](dst, src);
}

fn main() -> i32 {
    return 0;
}
"""
        res = self._check_src("simd_turbofish_ok", src)
        self.assertEqual(res.returncode, 0, f"expected check pass:\n{res.stdout}\n{res.stderr}")
        combined = res.stdout + res.stderr
        self.assertNotIn("E2008", combined)
        self.assertNotIn("E2007", combined)

    def test_simd_turbofish_caller_without_cap_emits_e2007(self) -> None:
        src = """module simd_turbofish_missing;

fn vla_copy[T](dst: [T], src: [T]) using (Simd) {
    let vl: usize = vsetvl(src.len);
    let _ = dst;
    let _ = vl;
}

fn caller_missing(dst: [i32], src: [i32]) {
    vla_copy.[i32](dst, src);
}

fn main() -> i32 {
    return 0;
}
"""
        res = self._check_src("simd_turbofish_missing", src)
        self.assertNotEqual(res.returncode, 0, "expected check failure with E2007")
        combined = res.stdout + res.stderr
        self.assertIn("E2007", combined)
        self.assertIn("vla_copy", combined)

    def test_simd_turbofish_caller_guarded_by_cpu_has_passes(self) -> None:
        src = """module simd_turbofish_guarded;

fn vla_copy[T](dst: [T], src: [T]) using (Simd) {
    let vl: usize = vsetvl(src.len);
    let _ = dst;
    let _ = vl;
}

fn caller_guarded(dst: [i32], src: [i32]) {
    if @cpu_has(Avx2) {
        vla_copy.[i32](dst, src);
    }
}

fn main() -> i32 {
    return 0;
}
"""
        res = self._check_src("simd_turbofish_guarded", src)
        self.assertEqual(res.returncode, 0, f"expected check pass:\n{res.stdout}\n{res.stderr}")
        combined = res.stdout + res.stderr
        self.assertNotIn("E2007", combined)
        self.assertNotIn("E2008", combined)

    def test_alloc_and_ffi_turbofish_propagation(self) -> None:
        src_alloc_ok = """module alloc_turbofish_ok;

fn alloc_gen[T](n: u64) using (Alloc) {
    let _ = n;
}

fn caller_ok(n: u64) using (Alloc) {
    alloc_gen.[u64](n);
}

fn main() -> i32 {
    return 0;
}
"""
        res_ok = self._check_src("alloc_turbofish_ok", src_alloc_ok)
        self.assertEqual(res_ok.returncode, 0, f"expected alloc pass:\n{res_ok.stdout}\n{res_ok.stderr}")
        self.assertNotIn("E2008", res_ok.stdout + res_ok.stderr)

        src_alloc_bad = """module alloc_turbofish_bad;

fn alloc_gen[T](n: u64) using (Alloc) {
    let _ = n;
}

fn caller_missing(n: u64) {
    alloc_gen.[u64](n);
}

fn main() -> i32 {
    return 0;
}
"""
        res_bad = self._check_src("alloc_turbofish_bad", src_alloc_bad)
        self.assertNotEqual(res_bad.returncode, 0)
        self.assertIn("E2007", res_bad.stdout + res_bad.stderr)
        self.assertIn("alloc_gen", res_bad.stdout + res_bad.stderr)

        src_ffi_ok = """module ffi_turbofish_ok;

extern "C" fn c_nop(x: u64) -> u64;

fn ffi_gen[T](n: u64) -> u64 using (FFI) {
    return c_nop(n);
}

fn caller_ok(n: u64) -> u64 using (FFI) {
    return ffi_gen.[u64](n);
}

fn main() -> i32 {
    return 0;
}
"""
        res_ffi_ok = self._check_src("ffi_turbofish_ok", src_ffi_ok)
        self.assertEqual(res_ffi_ok.returncode, 0, f"expected ffi pass:\n{res_ffi_ok.stdout}\n{res_ffi_ok.stderr}")
        self.assertNotIn("E2008", res_ffi_ok.stdout + res_ffi_ok.stderr)

        src_ffi_bad = """module ffi_turbofish_bad;

extern "C" fn c_nop(x: u64) -> u64;

fn ffi_gen[T](n: u64) -> u64 using (FFI) {
    return c_nop(n);
}

fn caller_missing(n: u64) -> u64 {
    return ffi_gen.[u64](n);
}

fn main() -> i32 {
    return 0;
}
"""
        res_ffi_bad = self._check_src("ffi_turbofish_bad", src_ffi_bad)
        self.assertNotEqual(res_ffi_bad.returncode, 0)
        self.assertIn("E2004", res_ffi_bad.stdout + res_ffi_bad.stderr)
        self.assertIn("ffi_gen", res_ffi_bad.stdout + res_ffi_bad.stderr)

    def test_non_call_dot_bracket_does_not_satisfy_using_simd(self) -> None:
        src = """module simd_turbofish_noncall;

fn vla_copy[T](dst: [T], src: [T]) using (Simd) {
    let vl: usize = vsetvl(src.len);
    let _ = dst;
    let _ = vl;
}

fn caller_noncall() using (Simd) {
    let f = vla_copy.[i32];
    let _ = f;
}

fn main() -> i32 {
    return 0;
}
"""
        res = self._check_src("simd_turbofish_noncall", src)
        self.assertNotEqual(res.returncode, 0, "non-call .[i32] must not mark Simd used")
        self.assertIn("E2008", res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
