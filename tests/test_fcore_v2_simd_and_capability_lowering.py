#!/usr/bin/env python3
"""Contract tests for F-Core v2 Table 3, Simd[T, N] lowering, and `@cpu_has(Avx2)` discharge.

Covers:
- F-Core v2 Table 3 (Explicit Expr / Load / Store)
- Simd[T, N] pow2-chunk + scalar-tail C23 lowering with __SSE2__/__AVX__ guards (ASan+UBSan)
- `if @cpu_has(Avx2)` capability-discharging branch (positive + negative)
- External N1 (`backends/native/fcore_to_x86_64.fmx`) and N4 (`backends/native/fermix_native.fmx`) F-Core v2 switch + Gate A fail-closed
"""

from __future__ import annotations

import os
import platform
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import REPO_ROOT as ROOT
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT as ROOT
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


class FcoreV2SimdAndCapabilityLoweringTests(Stage1TestCase):
    work_prefix = "fermix_fcore_v2_lowering_"

    def _write(self, name: str, src: str) -> Path:
        return self.write_file(name, src)

    def _compile_and_run_c23(self, src_path: Path, name: str, extra_cflags: list[str] | None = None) -> tuple[str, int]:
        out_c = self.work / f"{name}.c"
        emit = self.run_fmx("emit", str(src_path), str(out_c))
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")
        c_text = out_c.read_text(encoding="utf-8")
        run = self.compile_and_run_c(
            f"{name}_bin",
            out_c,
            link_runtime=True,
            sanitize="address,undefined",
            extra_cflags=extra_cflags or (),
        )
        return c_text, run.returncode

    def test_fcore_v2_table3_expr_load_store_emission(self) -> None:
        src = self._write(
            "t3_expr_load_store.fmx",
            """module t3_expr_load_store;

fn avx2_sum(a: Simd[i64, 3], b: Simd[i64, 3]) -> i64 using (Avx2) {
    var acc: i64 = 0;
    let c: Simd[i64, 3] = a + b;
    acc = c[0] + c[1] + c[2];
    return acc;
}

fn dispatch(a: Simd[i64, 3], b: Simd[i64, 3]) -> i64 {
    if @cpu_has(Avx2) {
        return avx2_sum(a, b);
    } else {
        return a[0] + b[0];
    }
}

fn main() -> i32 {
    let x: Simd[i64, 3] = Simd[i64, 3].{ 1, 2, 3 };
    let y: Simd[i64, 3] = Simd[i64, 3].splat(4);
    return dispatch(x, y) as i32;
}
""",
        )
        out_a = self.work / "t3_a.fcore2"
        out_b = self.work / "t3_b.fcore2"
        p1 = _run([str(self.stage1), "emit-fcore-v2", str(src), str(out_a)])
        p2 = _run([str(self.stage1), "emit-core", "--version=2", str(src), str(out_b)])
        self.assertEqual(p1.returncode, 0, p1.stderr)
        self.assertEqual(p2.returncode, 0, p2.stderr)
        text = out_a.read_text(encoding="utf-8")
        self.assertEqual(text, out_b.read_text(encoding="utf-8"))
        self.assertIn("; verifier: ok", text)
        self.assertIn("; === Table 3: Explicit Expr / Load / Store ===", text)
        self.assertIn("effects=Simd", text)
        self.assertIn("BinOp(", text)
        self.assertIn("LoadRef(load[", text)
        self.assertIn("CpuHas(Avx2)", text)
        self.assertIn("SimdCtor(lanes=3)", text)
        self.assertIn("load[0] :", text)
        self.assertIn("store[0] :", text)

    def test_simd_pow2_and_non_pow2_asan_ubsan_golden_baselines(self) -> None:
        src = self._write(
            "simd_golden.fmx",
            """module simd_golden;

fn main() -> i32 {
    // Matches stress/31_scalar_channel_golden_baselines.fmx N=3 (261, 148)
    let a3: Simd[i64, 3] = Simd[i64, 3].{ 1, 2, 3 };
    let b3: Simd[i64, 3] = Simd[i64, 3].{ 4, 5, 6 };
    let c3: Simd[i64, 3] = Simd[i64, 3].{ 7, 8, 9 };
    let mix3: Simd[i64, 3] = a3 * Simd[i64, 3].splat(3) + b3 * Simd[i64, 3].splat(5) + c3 * Simd[i64, 3].splat(7);
    @assert(mix3[0] + mix3[1] + mix3[2] == 261);

    let b3_rot: Simd[i64, 3] = Simd[i64, 3].{ b3[1], b3[2], b3[0] };
    let c3_rot: Simd[i64, 3] = Simd[i64, 3].{ c3[2], c3[0], c3[1] };
    let r3: Simd[i64, 3] = a3 * b3_rot + b3 * c3_rot;
    @assert(r3[0] + r3[1] + r3[2] == 148);

    // Matches stress/31 N=5 (478, 226)
    let x5: Simd[i64, 5] = Simd[i64, 5].{ 10, -3, 7, 25, 4 };
    let coeff5: Simd[i64, 5] = Simd[i64, 5].{ 4, 7, 10, 13, 16 };
    let w5: Simd[i64, 5] = x5 * coeff5;
    @assert(w5[0] + w5[1] + w5[2] + w5[3] + w5[4] == 478);

    let y5_rev: Simd[i64, 5] = Simd[i64, 5].{ 10, 8, 6, 4, 2 };
    let d5: Simd[i64, 5] = x5 * y5_rev;
    @assert(d5[0] + d5[1] + d5[2] + d5[3] + d5[4] == 226);

    // N=9 non-pow2 with lane store + bitwise &, ^, |
    var v9: Simd[i64, 9] = Simd[i64, 9].splat(5);
    v9[0] = 12;
    v9[8] = 30;
    let masked: Simd[i64, 9] = (v9 & Simd[i64, 9].splat(0xFF)) | Simd[i64, 9].splat(1);
    let xored: Simd[i64, 9] = masked ^ Simd[i64, 9].splat(3);
    @assert(xored[0] == 14);
    @assert(xored[4] == 6);
    @assert(xored[8] == 28);

    // Pow2 f32 N=4 and i32 N=8 (16B SSE2 / 32B AVX2)
    let f4a: Simd[f32, 4] = Simd[f32, 4].{ 1.0, 2.0, 3.0, 4.0 };
    let f4b: Simd[f32, 4] = Simd[f32, 4].{ 5.0, 6.0, 7.0, 8.0 };
    let f4c: Simd[f32, 4] = (f4a + f4b) - Simd[f32, 4].splat(1.0);
    @assert(f4c[0] > 4.5 && f4c[3] > 10.5);

    let i8a: Simd[i32, 8] = Simd[i32, 8].splat(7);
    let i8b: Simd[i32, 8] = Simd[i32, 8].splat(3);
    let i8c: Simd[i32, 8] = i8a * i8b + i8b;
    @assert(i8c[0] == 24 && i8c[7] == 24);
    return 0;
}
""",
        )
        chk = _run([str(self.stage1), "check", str(src)])
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        c_text, _ = self._compile_and_run_c23(src, "simd_golden_default")
        self.assertIn("#if defined(__AVX2__)", c_text)
        self.assertIn("#if defined(__SSE2__)", c_text)
        self.assertIn("__attribute__((vector_size(32)))", c_text)
        self.assertIn("__attribute__((vector_size(16)))", c_text)

        if platform.machine() in ("x86_64", "AMD64"):
            self._compile_and_run_c23(src, "simd_golden_avx2", extra_cflags=["-mavx2"])

    def test_cpu_has_avx2_capability_discharge_positive_and_negative(self) -> None:
        pos = self._write(
            "cpu_has_pos.fmx",
            """module cpu_has_pos;

fn avx2_kernel(a: Simd[i64, 4], b: Simd[i64, 4]) -> i64 using (Avx2) {
    let s: Simd[i64, 4] = a + b;
    return s[0] + s[1] + s[2] + s[3];
}

fn scalar_kernel(a: Simd[i64, 4], b: Simd[i64, 4]) -> i64 {
    return a[0] + b[0] + a[1] + b[1] + a[2] + b[2] + a[3] + b[3];
}

fn dispatch(a: Simd[i64, 4], b: Simd[i64, 4], flag: bool) -> i64 {
    if flag && @cpu_has(Avx2) {
        return avx2_kernel(a, b);
    } else {
        return scalar_kernel(a, b);
    }
}

fn main() -> i32 {
    let a: Simd[i64, 4] = Simd[i64, 4].{ 1, 2, 3, 4 };
    let b: Simd[i64, 4] = Simd[i64, 4].{ 10, 20, 30, 40 };
    @assert(dispatch(a, b, true) == 110);
    @assert(dispatch(a, b, false) == 110);
    return 0;
}
""",
        )
        chk = _run([str(self.stage1), "check", str(pos)])
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
        self._compile_and_run_c23(pos, "cpu_has_pos")

        neg_cases = [
            (
                "avx2_unguarded.fmx",
                "module t;\nfn k() -> i64 using (Avx2) { return 1; }\nfn main() -> i32 { return k() as i32; }\n",
            ),
            (
                "avx2_in_else.fmx",
                "module t;\nfn k() -> i64 using (Avx2) { return 1; }\nfn main() -> i32 { if @cpu_has(Avx2) { return 0; } else { return k() as i32; } }\n",
            ),
            (
                "avx2_negated.fmx",
                "module t;\nfn k() -> i64 using (Avx2) { return 1; }\nfn main() -> i32 { if !@cpu_has(Avx2) { return k() as i32; } return 0; }\n",
            ),
            (
                "avx2_disjunction.fmx",
                "module t;\nfn k() -> i64 using (Avx2) { return 1; }\nfn f(b: bool) -> i64 { if b || @cpu_has(Avx2) { return k(); } return 0; }\n",
            ),
        ]
        for fname, src in neg_cases:
            with self.subTest(case=fname):
                p = self._write(fname, src)
                proc = _run([str(self.stage1), "check", str(p)])
                self.assertEqual(proc.returncode, 1, f"{fname} must fail capability check")
                self.assertIn("E2007", proc.stdout + proc.stderr)

    @unittest.skipUnless(platform.system() == "Linux" and platform.machine() == "x86_64", "Linux x86_64 native backend execution test")
    def test_n1_and_n4_fcore_v2_execution_and_gate_a_fail_closed(self) -> None:
        # Build N1 and N4
        n1_c = self.work / "n1.c"
        n4_c = self.work / "n4.c"
        n1_bin = self.work / "n1_bin"
        n4_bin = self.work / "n4_bin"
        for src_rel, c_out, bin_out in (
            (ROOT / "backends" / "native" / "fcore_to_x86_64.fmx", n1_c, n1_bin),
            (ROOT / "backends" / "native" / "fermix_native.fmx", n4_c, n4_bin),
        ):
            em = _run([str(self.stage1), "emit", str(src_rel), str(c_out)])
            self.assertEqual(em.returncode, 0, em.stderr)
            cc_p = _run([
                self.cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror",
                str(c_out),
                str(ROOT / "runtime" / "fermix_std.c"),
                f"-I{ROOT / 'runtime'}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o", str(bin_out),
            ])
            self.assertEqual(cc_p.returncode, 0, cc_p.stderr)

        # All 4 N1 smoke tests via F-Core v2 -> N1 & N4
        for name, expected_rc in (
            ("test_fib_multi", 46),
            ("test_loop_sum", 45),
            ("test_opt_cse_shl", 45),
            ("test_spill_stress", 63),
        ):
            with self.subTest(fixture=name):
                fmx = ROOT / "backends" / "native" / "tests" / "fixtures" / f"{name}.fmx"
                fc2 = self.work / f"{name}.fcore2"
                em2 = _run([str(self.stage1), "emit-fcore-v2", str(fmx), str(fc2)])
                self.assertEqual(em2.returncode, 0, em2.stderr)
                fc2_text = fc2.read_text(encoding="utf-8")
                self.assertTrue(fc2_text.startswith("; F-Core IR v2"))

                asm_p = _run([str(n1_bin)], input_text=fc2_text)
                self.assertEqual(asm_p.returncode, 0, asm_p.stderr)
                asm_file = self.work / f"{name}.s"
                asm_file.write_text(asm_p.stdout, encoding="utf-8")
                n1_exe = self.work / f"{name}_n1"
                lk = _run([self.cc, str(asm_file), "-o", str(n1_exe)])
                self.assertEqual(lk.returncode, 0, lk.stderr)
                r1 = _run([str(n1_exe)])
                self.assertEqual(r1.returncode, expected_rc)

                n4_exe = self.work / f"{name}_n4"
                b4 = _run([str(n4_bin), str(fc2), "-o", str(n4_exe)])
                self.assertEqual(b4.returncode, 0, b4.stdout + b4.stderr)
                r4 = _run([str(n4_exe)])
                self.assertEqual(r4.returncode, expected_rc)

        # Gate A fail-closed on CORE_ASSERT and CORE_DROP
        for label, body, expect_tok in (
            ("assert", "module g;\nfn f(x: i64) -> i64 where requires(x > 0) { return x; }\nfn main() -> i32 { return f(1) as i32; }\n", "CORE_ASSERT"),
            ("drop", "module g;\nfn main() -> i32 { var x: i64 = 1; defer { x = 2; } return x as i32; }\n", "CORE_DROP"),
        ):
            with self.subTest(gate_a=label):
                p = self._write(f"gate_a_{label}.fmx", body)
                fc2 = self.work / f"gate_a_{label}.fcore2"
                em2 = _run([str(self.stage1), "emit-fcore-v2", str(p), str(fc2)])
                self.assertEqual(em2.returncode, 0, em2.stderr)
                fc2_text = fc2.read_text(encoding="utf-8")
                n1_res = _run([str(n1_bin)], input_text=fc2_text)
                self.assertEqual(n1_res.returncode, 1)
                self.assertIn(expect_tok, n1_res.stderr)
                n4_res = _run([str(n4_bin), str(fc2), "-o", str(self.work / f"ga_{label}.elf")])
                self.assertEqual(n4_res.returncode, 1)
                self.assertIn(expect_tok, n4_res.stdout + n4_res.stderr)


if __name__ == "__main__":
    unittest.main()
