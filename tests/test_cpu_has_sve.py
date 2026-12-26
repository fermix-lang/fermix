#!/usr/bin/env python3
"""Contract tests for `@cpu_has(Sve)` and `@cpu_has(Sve2)` end-to-end support."""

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


class CpuHasSveTests(Stage1TestCase):
    work_prefix = "fermix_cpu_has_sve_"

    def test_cpu_has_sve_and_sve2_dispatch_and_runtime_bool(self) -> None:
        src = """module cpu_has_sve_pos;

fn simd_step(rem: i64) -> usize using (Simd) {
    return vsetvl(rem);
}

fn dispatch_sve(rem: i64) -> usize {
    if @cpu_has(Sve) {
        return simd_step(rem);
    } else {
        return rem as usize;
    }
}

fn dispatch_sve2(rem: i64) -> usize {
    if @cpu_has(Sve2) {
        return simd_step(rem);
    } else {
        return rem as usize;
    }
}

fn dispatch_sve_conj(rem: i64, flag: bool) -> usize {
    if flag && @cpu_has(Sve) {
        return simd_step(rem);
    } else {
        return rem as usize;
    }
}

fn dispatch_sve_and_sve2(rem: i64) -> usize {
    if @cpu_has(Sve) && @cpu_has(Sve2) {
        return simd_step(rem);
    } else {
        return rem as usize;
    }
}

fn probe_sve() -> bool {
    return @cpu_has(Sve);
}

fn probe_sve2() -> bool {
    return @cpu_has(Sve2);
}

fn main() -> i32 {
    let b1: bool = probe_sve();
    let b2: bool = probe_sve2();
    let v1: i32 = if b1 { 1 } else { 0 };
    let v2: i32 = if b2 { 1 } else { 0 };
    @assert(v1 == 0 || v1 == 1);
    @assert(v2 == 0 || v2 == 1);
    if b2 {
        @assert(b1);
    }
    let r1: usize = dispatch_sve(5);
    let r2: usize = dispatch_sve2(5);
    let r3: usize = dispatch_sve_conj(5, true);
    let r4: usize = dispatch_sve_conj(5, false);
    let r5: usize = dispatch_sve_and_sve2(5);
    @assert(r1 >= 1 && r1 <= 5);
    @assert(r2 >= 1 && r2 <= 5);
    @assert(r3 >= 1 && r3 <= 5);
    @assert(r4 == 5);
    @assert(r5 >= 1 && r5 <= 5);
    return 0;
}
"""
        fmx: Path = self.write_file("cpu_has_sve_pos.fmx", src)
        fc2_out: Path = self.work / "cpu_has_sve_pos.fcore2"
        em2 = _run([str(self.stage1), "emit-fcore-v2", str(fmx), str(fc2_out)], check=False)
        self.assertEqual(em2.returncode, 0, f"emit-fcore-v2 failed:\n{em2.stdout}\n{em2.stderr}")
        fc2_text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", fc2_text)
        self.assertIn("CpuHas(Sve)", fc2_text)
        self.assertIn("CpuHas(Sve2)", fc2_text)

        sanitize = None if platform.system() == "Windows" else "address,undefined"
        extra_cflags = ("-D_CRT_SECURE_NO_WARNINGS",) if platform.system() == "Windows" else ()
        c_text, _ = self.check_emit_compile_run(
            "cpu_has_sve_pos",
            src,
            link_runtime=True,
            sanitize=sanitize,
            extra_cflags=extra_cflags,
        )
        self.assertIn("__fmx_cpu_has_sve()", c_text)
        self.assertIn("__fmx_cpu_has_sve2()", c_text)
        self.assertIn("defined(__aarch64__) && defined(__linux__)", c_text)
        self.assertIn("HWCAP_SVE", c_text)
        self.assertIn("HWCAP2_SVE2", c_text)
        self.assertIn("getauxval", c_text)
        self.assertIn("__ARM_FEATURE_SVE", c_text)
        self.assertIn("__ARM_FEATURE_SVE2", c_text)

        # Verify freestanding C23 compilation succeeds with zero warnings and no auxv dependency.
        fs_c = self.work / "cpu_has_sve_fs.c"
        fs_src = self.write_file(
            "cpu_has_sve_fs.fmx",
            """module cpu_has_sve_fs;

export "C" fn fmx_probe_sve() -> bool {
    return @cpu_has(Sve);
}
""",
        )
        em_fs = _run(
            [str(self.stage1), "emit", "--lib", "--profile=freestanding", fs_src.name, "cpu_has_sve_fs"],
            cwd=self.work,
            check=False,
        )
        self.assertEqual(em_fs.returncode, 0, f"freestanding emit failed:\n{em_fs.stdout}\n{em_fs.stderr}")
        fs_obj = self.work / "cpu_has_sve_fs.o"
        cc_fs = _run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-ffreestanding",
                "-c",
                fs_c.name,
                "-o",
                fs_obj.name,
            ],
            cwd=self.work,
            check=False,
        )
        self.assertEqual(cc_fs.returncode, 0, f"freestanding compile failed:\n{cc_fs.stdout}\n{cc_fs.stderr}")

    def test_cpu_has_sve_capability_discharge_negative_cases(self) -> None:
        neg_cases = [
            (
                "sve_unguarded_simd_call.fmx",
                "module t;\nfn k(rem: usize) -> usize using (Simd) { return vsetvl(rem); }\nfn main() -> i32 { return k(4) as i32; }\n",
            ),
            (
                "sve_else_branch_simd_call.fmx",
                "module t;\nfn k(rem: usize) -> usize using (Simd) { return vsetvl(rem); }\nfn f(rem: usize) -> usize { if @cpu_has(Sve) { return 1; } else { return k(rem); } }\n",
            ),
            (
                "sve2_else_branch_simd_call.fmx",
                "module t;\nfn k(rem: usize) -> usize using (Simd) { return vsetvl(rem); }\nfn f(rem: usize) -> usize { if @cpu_has(Sve2) { return 1; } else { return k(rem); } }\n",
            ),
            (
                "sve_negated_guard.fmx",
                "module t;\nfn k(rem: usize) -> usize using (Simd) { return vsetvl(rem); }\nfn f(rem: usize) -> usize { if !@cpu_has(Sve) { return k(rem); } return 0; }\n",
            ),
            (
                "sve2_negated_guard.fmx",
                "module t;\nfn k(rem: usize) -> usize using (Simd) { return vsetvl(rem); }\nfn f(rem: usize) -> usize { if !@cpu_has(Sve2) { return k(rem); } return 0; }\n",
            ),
            (
                "sve_disjunction_guard.fmx",
                "module t;\nfn k(rem: usize) -> usize using (Simd) { return vsetvl(rem); }\nfn f(rem: usize, b: bool) -> usize { if b || @cpu_has(Sve) { return k(rem); } return 0; }\n",
            ),
            (
                "sve2_disjunction_guard.fmx",
                "module t;\nfn k(rem: usize) -> usize using (Simd) { return vsetvl(rem); }\nfn f(rem: usize, b: bool) -> usize { if b || @cpu_has(Sve2) { return k(rem); } return 0; }\n",
            ),
            (
                "sve_else_branch_vsetvl.fmx",
                "module t;\nfn f(rem: usize) -> usize { if @cpu_has(Sve) { return 1; } else { return vsetvl(rem); } }\n",
            ),
        ]
        for fname, body in neg_cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, body)
                proc = _run([str(self.stage1), "check", str(p)], check=False)
                self.assertEqual(proc.returncode, 1, f"{fname} must fail capability check")
                self.assertIn("E2007", proc.stdout + proc.stderr)

    def test_cpu_has_sve_in_owned_closure_requires_simd(self) -> None:
        neg_cases = [
            (
                "closure_sve_no_simd.fmx",
                "module t;\nfn make() -> sink fn() -> bool { return sink fn() -> bool { return @cpu_has(Sve); }; }\n",
            ),
            (
                "closure_sve2_no_simd.fmx",
                "module t;\nfn make() -> sink fn() -> bool { return sink fn() -> bool { return @cpu_has(Sve2); }; }\n",
            ),
        ]
        for fname, body in neg_cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, body)
                proc = _run([str(self.stage1), "check", str(p)], check=False)
                self.assertEqual(proc.returncode, 1, f"{fname} must fail capability check")
                self.assertIn("E2001", proc.stdout + proc.stderr)
                self.assertIn("Simd", proc.stdout + proc.stderr)

    def test_cpu_has_sve_unused_capability_check(self) -> None:
        pos_cases = [
            (
                "sve_using_simd_direct.fmx",
                "module t;\nfn probe() -> bool using (Simd) { return @cpu_has(Sve); }\n",
            ),
            (
                "sve2_using_simd_direct.fmx",
                "module t;\nfn probe() -> bool using (Simd) { return @cpu_has(Sve2); }\n",
            ),
            (
                "sve_using_simd_if.fmx",
                "module t;\nfn probe() -> i32 using (Simd) { if @cpu_has(Sve) { return 1; } return 0; }\n",
            ),
            (
                "sve2_using_simd_if.fmx",
                "module t;\nfn probe() -> i32 using (Simd) { if @cpu_has(Sve2) { return 1; } return 0; }\n",
            ),
        ]
        for fname, body in pos_cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, body)
                proc = _run([str(self.stage1), "check", str(p)], check=False)
                self.assertEqual(proc.returncode, 0, f"{fname} must not emit spurious E2008:\n{proc.stdout}\n{proc.stderr}")
                self.assertNotIn("E2008", proc.stdout + proc.stderr)

        neg_p = self.write_file(
            "genuine_unused_simd.fmx",
            "module t;\nfn idle() -> i32 using (Simd) { return 42; }\n",
        )
        neg_proc = _run([str(self.stage1), "check", str(neg_p)], check=False)
        self.assertEqual(neg_proc.returncode, 1, "genuine unused using(Simd) must still emit E2008")
        self.assertIn("E2008", neg_proc.stdout + neg_proc.stderr)


if __name__ == "__main__":
    unittest.main()
