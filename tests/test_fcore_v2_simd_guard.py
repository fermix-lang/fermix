#!/usr/bin/env python3
"""Contract tests for F-Core v2 metadata tables, Simd[T, N] surface checking, and E6002 ABI guard."""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, run_cmd


def _run(exe: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return run_cmd([str(exe), *args])


class FcoreV2AndSimdGuardTests(Stage1TestCase):
    work_prefix = "fermix_fcore_v2_simd_"

    def _write(self, name: str, src: str) -> Path:
        return self.write_file(name, src)

    def test_fcore_v2_tables_resilient_opaque_and_determinism(self) -> None:
        src = self._write(
            "fcore_v2_tables.fmx",
            """module fcore_v2_tables;

pub const LANES: usize = 4;
const MAGIC: str = "FMX2";
static COUNTER: i64 = 0;

frozen struct Point {
    pub x: i64,
    pub y: i32,
}

@packed
frozen struct PackedPair {
    pub a: u8,
    pub b: u32,
}

resilient struct OpaqueHandle {
    secret_id: i64,
    secret_tag: u8,
}

frozen struct VecBundle {
    pub v1: Simd[i8, 1],
    pub v3: Simd[i32, 3],
    pub v4: Simd[f32, 4],
    pub v9: Simd[f64, 9],
    pub v64: Simd[u8, 64],
    pub vc: Simd[f32, LANES],
}

fn vec_identity(v: Simd[f32, 4]) -> Simd[f32, 4] {
    return v;
}

export "C" fn inspect_point(@byref p: Point, inout h: OpaqueHandle, @byref v: Simd[f32, 4]) -> i64 {
    return p.x;
}

fn main() -> i32 {
    return 0;
}
""",
        )
        chk = _run(self.stage1, ["check", str(src)])
        self.assertEqual(chk.returncode, 0, f"expected clean check, got:\n{chk.stdout}\n{chk.stderr}")

        out_a = self.work / "out_a.fcore2"
        out_b = self.work / "out_b.fcore2"
        out_v1 = self.work / "out_v1.fcore"

        for out_p, flags in ((out_a, ["--version=2"]), (out_b, ["--version", "2"]), (out_v1, [])):
            proc = _run(self.stage1, ["emit-core", *flags, str(src), str(out_p)])
            self.assertEqual(proc.returncode, 0, f"emit-core {flags} failed: {proc.stderr}")

        text_a = out_a.read_text(encoding="utf-8")
        self.assertEqual(text_a, out_b.read_text(encoding="utf-8"), "F-Core v2 dump must be deterministic")
        self.assertTrue(text_a.startswith("; F-Core IR v2"))
        self.assertIn("; verifier: ok", text_a)
        self.assertIn("; === Table 1: Types & Layouts ===", text_a)
        self.assertIn("; === Table 2: Function Signatures ===", text_a)
        self.assertIn("; === Table 4: Global Data ===", text_a)

        # Concrete frozen & packed struct layouts with exact offsets
        self.assertIn("concrete(size=16, align=8, stride=16) fields=[x@0:type[", text_a)
        self.assertIn("concrete(size=5, align=1, stride=5) fields=[a@0:type[", text_a)

        # Resilient struct MUST be LAYOUT_OPAQUE_VWT and NEVER expose internal field names/offsets
        res_m = re.search(r"type\[(\d+)\] = Struct\(OpaqueHandle\) layout=(\d+) flags=RESILIENT", text_a)
        self.assertIsNotNone(res_m, f"Missing resilient OpaqueHandle type entry:\n{text_a}")
        assert res_m is not None
        self.assertIn(f"layout[{res_m.group(2)}] = LAYOUT_OPAQUE_VWT", text_a)
        self.assertNotIn("secret_id@", text_a)
        self.assertNotIn("secret_tag@", text_a)

        # Simd[T, N] entries (N=1, 3, 4, 9, 64)
        self.assertIn("Simd(type[", text_a)
        self.assertIn(", 1)", text_a)
        self.assertIn(", 3)", text_a)
        self.assertIn(", 4)", text_a)
        self.assertIn(", 9)", text_a)
        self.assertIn(", 64)", text_a)
        self.assertIn("concrete(size=12, align=4, stride=12)", text_a)
        self.assertIn("concrete(size=16, align=16, stride=16)", text_a)
        self.assertIn("concrete(size=72, align=8, stride=72)", text_a)
        self.assertIn("concrete(size=64, align=64, stride=64)", text_a)

        # Function signatures & globals
        self.assertIn("inspect_point(", text_a)
        self.assertIn("EXPORT_C|PUB|RESILIENT_VWT", text_a)
        self.assertIn("global[0] = OpaqueHandle", text_a)
        self.assertIn("init=GLOBAL_VWT", text_a)
        self.assertIn("LANES", text_a)
        self.assertIn("init=CONST_INT(4)", text_a)
        self.assertIn("MAGIC", text_a)
        self.assertIn("init=BYTES(offset=0, len=4)", text_a)
        self.assertIn("data_blob=4", text_a)

        # Default emit-core outputs F-Core IR v2 matching --version=2 (pre-bump seed outputs v1)
        default_text = out_v1.read_text(encoding="utf-8")
        if default_text.startswith("; F-Core IR v2"):
            self.assertEqual(default_text, text_a)
        else:
            self.assertTrue(default_text.startswith("; F-Core IR v1"))

        # Invalid --version rejected with exit code 2
        bad_ver = _run(self.stage1, ["emit-core", "--version=99", str(src), str(self.work / "bad.fcore")])
        self.assertEqual(bad_ver.returncode, 2)

    def test_simd_valid_widths_const_and_generic_param_and_c23_build(self) -> None:
        src = self._write(
            "simd_valid.fmx",
            """module simd_valid;

const W: usize = 9;

frozen struct PairSimd {
    pub a: Simd[f32, 3],
    pub b: Simd[i32, W],
}

fn generic_lanes[const N: usize](x: Simd[f32, N]) -> i32 {
    return 0;
}

fn main() -> i32 {
    var s: Simd[f32, 4];
    let _ = s;
    return 0;
}
""",
        )
        chk = _run(self.stage1, ["check", str(src)])
        self.assertEqual(chk.returncode, 0, f"valid Simd check failed:\n{chk.stdout}\n{chk.stderr}")

        # Build & run a concrete Simd C23 binary
        runnable = self._write(
            "simd_runnable.fmx",
            """module simd_runnable;

const W: usize = 4;

frozen struct VecWrap {
    pub v: Simd[f32, W],
    pub tag: i32,
}

fn main() -> i32 {
    let w: VecWrap = VecWrap.{ v: w_zero(), tag: 0 };
    return w.tag;
}

fn w_zero() -> Simd[f32, 4] {
    var v: Simd[f32, 4];
    return v;
}
""",
        )
        out_c = self.work / "simd_runnable.c"
        emit = _run(self.stage1, ["emit", str(runnable), str(out_c)])
        self.assertEqual(emit.returncode, 0, f"emit failed: {emit.stderr}")
        c_text = out_c.read_text(encoding="utf-8")
        self.assertIn("typedef struct { float lanes[4]; } FmxSimd_f32_4;", c_text)

    def test_simd_invalid_widths_and_arithmetic_rejected(self) -> None:
        cases = [
            ("zero.fmx", "fn f(a: Simd[f32, 0]) -> i32 { return 0; }\n", "E3003"),
            ("neg.fmx", "fn f(a: Simd[f32, -4]) -> i32 { return 0; }\n", "E3003"),
            ("over64.fmx", "fn f(a: Simd[u8, 65]) -> i32 { return 0; }\n", "E3003"),
            ("const_over.fmx", "const BIG: usize = 128;\nfn f(a: Simd[i32, BIG]) -> i32 { return 0; }\n", "E3003"),
            ("arith_lit.fmx", "fn f(a: Simd[f32, 4 + 4]) -> i32 { return 0; }\n", "E1006"),
            ("arith_gen.fmx", "fn f[const N: usize](a: Simd[f32, N + 1]) -> i32 { return 0; }\n", "E1006"),
            ("bad_elem.fmx", "fn f(a: Simd[bool, 4]) -> i32 { return 0; }\n", "E1006"),
            ("bad_elem_str.fmx", "fn f(a: Simd[str, 4]) -> i32 { return 0; }\n", "E1006"),
        ]
        for fname, body, code in cases:
            with self.subTest(case=fname, expected=code):
                p = self._write(fname, f"module t;\n{body}")
                proc = _run(self.stage1, ["check", str(p)])
                self.assertEqual(proc.returncode, 1, f"{fname} should fail check")
                self.assertIn(code, proc.stdout + proc.stderr)

    def test_e6002_simd_abi_boundary_guard(self) -> None:
        neg_cases = [
            (
                "e6002_export_param.fmx",
                'module t;\nexport "C" fn f(v: Simd[f32, 4]) -> i32 { return 0; }\n',
            ),
            (
                "e6002_export_ret.fmx",
                'module t;\nexport "C" fn f() -> Simd[i32, 4] { var v: Simd[i32, 4]; return v; }\n',
            ),
            (
                "e6002_at_export.fmx",
                'module t;\n@export("C")\npub fn f(v: Simd[u8, 16]) -> i32 { return 0; }\n',
            ),
            (
                "e6002_extern_c.fmx",
                'module t;\nextern "C" fn c_vec(v: Simd[f64, 2]) -> i32;\n',
            ),
            (
                "e6002_resilient_field.fmx",
                "module t;\nresilient struct Bad { lanes: Simd[f32, 4] }\n",
            ),
            (
                "e6002_resilient_module_field.fmx",
                'export module t abi("1.0") resilient;\npub struct ImplicitRes { lanes: Simd[i32, 8] }\n',
            ),
        ]
        for fname, src in neg_cases:
            with self.subTest(case=fname):
                p = self._write(fname, src)
                proc = _run(self.stage1, ["check", str(p)])
                self.assertEqual(proc.returncode, 1, f"{fname} must fail with E6002")
                self.assertIn("E6002", proc.stdout + proc.stderr)

        # Positive ABI alternatives: in / inout / pointer / slice / frozen wrapper
        pos = self._write(
            "e6002_allowed.fmx",
            """module e6002_allowed;

frozen struct FrozenVec {
    pub lanes: Simd[f32, 4],
}

export "C" fn ok_in(@byref v: Simd[f32, 4]) -> i32 { return 0; }
export "C" fn ok_inout(inout v: Simd[f32, 4]) -> i32 { return 0; }
export "C" fn ok_ptr(v: *Simd[f32, 4]) -> i32 { return 0; }
export "C" fn ok_slice(v: [Simd[f32, 4]]) -> i32 { return 0; }
export "C" fn ok_frozen(w: FrozenVec) -> FrozenVec { return w; }
""",
        )
        proc = _run(self.stage1, ["check", str(pos)])
        self.assertEqual(proc.returncode, 0, f"allowed ABI forms failed:\n{proc.stdout}\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
