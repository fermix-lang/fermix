#!/usr/bin/env python3
"""Contract tests for legacy pmode == 2 (`in`) parameter mode in explain-abi and emit-fmxi."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_stage1() -> Path:
    env = os.environ.get("FERMIX_STAGE1_BIN")
    if env:
        return Path(env)
    return ROOT / "bootstrap" / "stage1" / "fermix1"


SAMPLE_SRC = """module legacy_in_mode_contract;

frozen struct Vec2 {
    pub x: f64,
    pub y: f64,
}

export "C" fn scalar_legacy_in(in a: i64) -> i64 {
    return a;
}

export "C" fn scalar_byref(@byref a: i64) -> i64 {
    return a;
}

export "C" fn scalar_bare(a: i64) -> i64 {
    return a;
}

export "C" fn struct_legacy_in(in v: Vec2) -> f64 {
    return v.x + v.y;
}

export "C" fn struct_byref(@byref v: Vec2) -> f64 {
    return v.x + v.y;
}

export "C" fn struct_bare(v: Vec2) -> f64 {
    return v.x + v.y;
}
"""


class AbiExplainLegacyInModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1()
        if not cls.fermix.exists():
            raise unittest.SkipTest(f"Stage-1 binary not found at {cls.fermix}")

    def _run(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            cwd=str(ROOT),
            text=True,
            capture_output=True,
            check=False,
        )

    def test_legacy_in_matches_byref_in_export_h_and_bindgen_rust(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_legacy_in_") as td:
            work = Path(td)
            src = work / "legacy_in_mode_contract.fmx"
            src.write_text(SAMPLE_SRC, encoding="utf-8")

            hdr = work / "legacy_in_mode_contract.h"
            res_h = self._run([str(self.fermix), "export-h", str(src), "-o", str(hdr)])
            self.assertEqual(res_h.returncode, 0, res_h.stderr)
            h_text = hdr.read_text(encoding="utf-8")

            # Legacy `in` matches `@byref` const-ptr C ABI for both scalar and struct.
            self.assertIn(
                "FMX_EXPORT int64_t scalar_legacy_in(const int64_t * FMX_RESTRICT a);",
                h_text,
            )
            self.assertIn(
                "FMX_EXPORT int64_t scalar_byref(const int64_t * FMX_RESTRICT a);",
                h_text,
            )
            self.assertIn("FMX_EXPORT int64_t scalar_bare(int64_t a);", h_text)
            self.assertIn(
                "FMX_EXPORT double struct_legacy_in(const Vec2 * FMX_RESTRICT v);",
                h_text,
            )
            self.assertIn(
                "FMX_EXPORT double struct_byref(const Vec2 * FMX_RESTRICT v);",
                h_text,
            )
            self.assertIn("FMX_EXPORT double struct_bare(Vec2 v);", h_text)

            rs = work / "legacy_in_mode_contract.rs"
            res_rs = self._run([str(self.fermix), "bindgen-rust", str(src), "-o", str(rs)])
            self.assertEqual(res_rs.returncode, 0, res_rs.stderr)
            rs_text = rs.read_text(encoding="utf-8")

            # Legacy `in` matches `@byref` raw FFI and safe wrapper signatures in Rust.
            self.assertIn("pub(super) fn scalar_legacy_in(a: *const i64) -> i64;", rs_text)
            self.assertIn("pub(super) fn scalar_byref(a: *const i64) -> i64;", rs_text)
            self.assertIn("pub(super) fn scalar_bare(a: i64) -> i64;", rs_text)
            self.assertIn("pub(super) fn struct_legacy_in(v: *const Vec2) -> f64;", rs_text)
            self.assertIn("pub(super) fn struct_byref(v: *const Vec2) -> f64;", rs_text)
            self.assertIn("pub(super) fn struct_bare(v: Vec2) -> f64;", rs_text)
            self.assertIn("pub fn scalar_legacy_in(a: &i64) -> i64", rs_text)
            self.assertIn("pub fn scalar_byref(a: &i64) -> i64", rs_text)
            self.assertIn("pub fn scalar_bare(a: i64) -> i64", rs_text)
            self.assertIn("pub fn struct_legacy_in(v: &Vec2) -> f64", rs_text)
            self.assertIn("pub fn struct_byref(v: &Vec2) -> f64", rs_text)
            self.assertIn("pub fn struct_bare(v: Vec2) -> f64", rs_text)

    def test_explain_abi_notes_legacy_in_canonicalization(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_legacy_in_exp_") as td:
            work = Path(td)
            src = work / "legacy_in_mode_contract.fmx"
            src.write_text(SAMPLE_SRC, encoding="utf-8")

            exp = self._run([str(self.fermix), "explain-abi", str(src)])
            self.assertEqual(exp.returncode, 0, exp.stderr)
            report = exp.stdout

            # Preserves existing mode substring while adding legacy deprecation/canonicalization note and const-ptr pass tag.
            self.assertIn(
                "param a: i64 [mode: in (immutable borrow)] [legacy: deprecated; canonicalize to @byref or bare read-only] [pass: const ptr] -> C: const int64_t * FMX_RESTRICT a",
                report,
            )
            self.assertIn(
                "param v: Vec2 [mode: in (immutable borrow)] [legacy: deprecated; canonicalize to @byref or bare read-only] [pass: const ptr] -> C: const Vec2 * FMX_RESTRICT v",
                report,
            )
            self.assertIn(
                "param a: i64 [mode: @byref (read-only borrow)] [pass: const ptr] -> C: const int64_t * FMX_RESTRICT a",
                report,
            )
            self.assertIn(
                "param a: i64 [mode: value] -> C: int64_t a",
                report,
            )

            via_export_h = self._run([str(self.fermix), "export-h", "--explain-abi", str(src)])
            self.assertEqual(via_export_h.returncode, 0, via_export_h.stderr)
            self.assertEqual(via_export_h.stdout, report)

    def test_emit_fmxi_preserves_backward_compatible_interface(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_legacy_in_fmxi_") as td:
            work = Path(td)
            src = work / "legacy_in_mode_contract.fmx"
            src.write_text(SAMPLE_SRC, encoding="utf-8")

            fmxi = work / "legacy_in_mode_contract.fmxi"
            res = self._run([str(self.fermix), "emit-fmxi", str(src), "-o", str(fmxi)])
            self.assertEqual(res.returncode, 0, res.stderr)
            text = fmxi.read_text(encoding="utf-8")

            self.assertIn("// fermix-module-interface v1.0", text)
            self.assertIn('abi_version = "FMX1";', text)
            self.assertIn('@export("C") pub fn scalar_legacy_in(in a: i64) -> i64;', text)
            self.assertIn('@export("C") pub fn scalar_byref(@byref a: i64) -> i64;', text)
            self.assertIn('@export("C") pub fn scalar_bare(a: i64) -> i64;', text)
            self.assertIn('@export("C") pub fn struct_legacy_in(in v: Vec2) -> f64;', text)
            self.assertIn('@export("C") pub fn struct_byref(@byref v: Vec2) -> f64;', text)
            self.assertIn('@export("C") pub fn struct_bare(v: Vec2) -> f64;', text)


if __name__ == "__main__":
    unittest.main()
