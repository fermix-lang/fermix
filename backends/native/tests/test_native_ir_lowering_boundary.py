#!/usr/bin/env python3
"""Ratchet and end-to-end tests for the canonical FcoreV2Module -> HirCfg -> native lowering boundary."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"
NATIVE_CORE_FMX = NATIVE_DIR / "native_core.fmx"
X86_EMITTER_FMX = NATIVE_DIR / "fcore_to_x86_64.fmx"
ELF_DRIVER_FMX = NATIVE_DIR / "fermix_native.fmx"
CORE_IR_DOC = ROOT / "docs" / "CORE_IR.md"
HIR_CFG_FMX = ROOT / "bootstrap" / "stage1" / "src" / "hir_cfg.fmx"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = _load_module("fermix_native_build", NATIVE_DIR / "build.py")

CANONICAL_SAMPLE_FMX = """module canonical_native_cf_arith;

fn step(x: i64, y: i64) -> i64 {
    if x > y {
        return (x - y) * 2 + 1;
    } else {
        return (y - x) + 3;
    }
}

fn main() -> i32 {
    var i: i64 = 0;
    var acc: i64 = 0;
    while i < 6 {
        acc = acc + step(i, 2);
        i = i + 1;
    }
    return acc as i32;
}
"""

# Expected result:
# i=0: step(0,2) = (2-0)+3 = 5
# i=1: step(1,2) = (2-1)+3 = 4
# i=2: step(2,2) = (2-2)+3 = 3
# i=3: step(3,2) = (3-2)*2+1 = 3
# i=4: step(4,2) = (4-2)*2+1 = 5
# i=5: step(5,2) = (5-2)*2+1 = 7
# sum = 5 + 4 + 3 + 3 + 5 + 7 = 27
EXPECTED_CF_ARITH_RC = 27


def _run(cmd: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )


class TestNativeIrLoweringBoundary(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    stage1: Path
    elf_bin: Path
    asm_bin: Path
    sample_fcore2: str

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_native_ir_boundary_")
        cls.work = Path(cls._tmp.name)
        cls.cc = os.environ.get("CC") or build.find_cc()
        cls.stage1 = build.resolve_stage1(cc=cls.cc, work=cls.work)
        cls.elf_bin = build.resolve_native_bin(
            "FERMIX_NATIVE_BIN",
            cls.stage1,
            ELF_DRIVER_FMX,
            cls.work / "fermix-native",
            cc=cls.cc,
            work=cls.work,
        )
        cls.asm_bin = build.resolve_native_bin(
            "FERMIX_N1_BIN",
            cls.stage1,
            X86_EMITTER_FMX,
            cls.work / "fcore_to_x86_64",
            cc=cls.cc,
            work=cls.work,
        )
        fmx_path = cls.work / "canonical_native_cf_arith.fmx"
        fc2_path = cls.work / "canonical_native_cf_arith.fcore2"
        fmx_path.write_text(CANONICAL_SAMPLE_FMX, encoding="utf-8")
        proc = _run([str(cls.stage1), "emit-fcore-v2", str(fmx_path), str(fc2_path)])
        assert proc.returncode == 0, f"emit-fcore-v2 failed: {proc.stderr or proc.stdout}"
        cls.sample_fcore2 = fc2_path.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_single_canonical_entrypoint_wiring(self) -> None:
        core_src = NATIVE_CORE_FMX.read_text(encoding="utf-8")
        for marker in (
            "const NATIVE_IR_SCHEMA_V1: i64 = 1;",
            "const NATIVE_IR_SCHEMA_V2: i64 = 2;",
            "const NATIVE_IR_ERR_BAD_SCHEMA: i64 = 5;",
            "const NATIVE_IR_ERR_BYPASS: i64 = 6;",
            "fn native_ir_validate_header_contract(inout c: Compiler) -> i64",
            "fn lower_fcore_v2_via_hir_cfg(inout c: Compiler, has_v2: i64) -> i64",
        ):
            self.assertIn(marker, core_src)

        for driver_path in (ELF_DRIVER_FMX, X86_EMITTER_FMX):
            src = driver_path.read_text(encoding="utf-8")
            self.assertIn("lower_fcore_v2_via_hir_cfg(inout c, 1)", src)
            self.assertNotIn("parse_tables_and_scan_fns(", src)
            self.assertIn("NATIVE_IR_ERR_BAD_SCHEMA", src)
            self.assertIn("NATIVE_IR_ERR_BYPASS", src)

    def test_bad_schema_version_fails_closed(self) -> None:
        for bad_hdr in (
            "; ir_schema=99\n",
            "; ir_schema=0\n",
            "; ir_schema=abc\n",
            "; ir_schema=\n",
        ):
            bad_input = bad_hdr + self.sample_fcore2
            with self.subTest(header=bad_hdr.strip()):
                asm_proc = _run([str(self.asm_bin), "--O2"], input_text=bad_input)
                self.assertNotEqual(asm_proc.returncode, 0)
                self.assertIn("schema", asm_proc.stderr.lower())

                out_elf = self.work / "bad_schema.elf"
                elf_proc = _run([str(self.elf_bin), "--O2", "-", "-o", str(out_elf)], input_text=bad_input)
                self.assertNotEqual(elf_proc.returncode, 0)
                self.assertIn("schema", elf_proc.stderr.lower())

    def test_bypass_marker_fails_closed(self) -> None:
        for bypass_hdr in (
            "; hir_cfg_bypass=1\n",
            "; lowering_boundary=bypass\n",
        ):
            bad_input = bypass_hdr + self.sample_fcore2
            with self.subTest(header=bypass_hdr.strip()):
                asm_proc = _run([str(self.asm_bin), "--O2"], input_text=bad_input)
                self.assertNotEqual(asm_proc.returncode, 0)
                self.assertIn("bypass", asm_proc.stderr.lower())

                out_elf = self.work / "bypass.elf"
                elf_proc = _run([str(self.elf_bin), "--O2", "-", "-o", str(out_elf)], input_text=bad_input)
                self.assertNotEqual(elf_proc.returncode, 0)
                self.assertIn("bypass", elf_proc.stderr.lower())

    def test_tab_delimited_ir_schema_v2_accepted(self) -> None:
        tagged_ir = (
            "; ir_schema=2\tcanonical\n"
            "; lowering_boundary=fcore_v2->hir_cfg\n"
            "; hir_cfg_lowered=1\n"
            + self.sample_fcore2
        )
        asm_p = _run([str(self.asm_bin), "--O2"], input_text=tagged_ir)
        self.assertEqual(asm_p.returncode, 0, asm_p.stderr)

        out_elf = self.work / "tab_delimited_v2.elf"
        elf_p = _run([str(self.elf_bin), "--O2", "-", "-o", str(out_elf)], input_text=tagged_ir)
        self.assertEqual(elf_p.returncode, 0, elf_p.stderr)
        run_p = _run([str(out_elf)])
        self.assertEqual(run_p.returncode, EXPECTED_CF_ARITH_RC)

    def test_untagged_ir_schema_v2_fails_closed(self) -> None:
        untagged_ir = "; ir_schema=2\n" + self.sample_fcore2
        asm_proc = _run([str(self.asm_bin), "--O2"], input_text=untagged_ir)
        self.assertNotEqual(asm_proc.returncode, 0)
        self.assertIn("bypass", asm_proc.stderr.lower())

        out_elf = self.work / "untagged_v2.elf"
        elf_proc = _run([str(self.elf_bin), "--O2", "-", "-o", str(out_elf)], input_text=untagged_ir)
        self.assertNotEqual(elf_proc.returncode, 0)
        self.assertIn("bypass", elf_proc.stderr.lower())

    def test_canonical_boundary_control_flow_and_arithmetic_end_to_end(self) -> None:
        tagged_ir = (
            "; ir_schema=2\n"
            "; lowering_boundary=fcore_v2->hir_cfg\n"
            "; hir_cfg_lowered=1\n"
            + self.sample_fcore2
        )

        # Direct ELF64 backend (--O0 and --O2)
        for opt_flag in ("--O0", "--O2"):
            with self.subTest(backend="fermix-native", opt=opt_flag):
                out_elf = self.work / f"canonical_{opt_flag.strip('-')}.elf"
                build_p = _run([str(self.elf_bin), opt_flag, "-", "-o", str(out_elf)], input_text=tagged_ir)
                self.assertEqual(build_p.returncode, 0, build_p.stderr)
                run_p = _run([str(out_elf)])
                self.assertEqual(run_p.returncode, EXPECTED_CF_ARITH_RC)

        # x86_64 SysV assembly backend (--O2)
        asm_p = _run([str(self.asm_bin), "--O2"], input_text=tagged_ir)
        self.assertEqual(asm_p.returncode, 0, asm_p.stderr)
        asm_path = self.work / "canonical_o2.s"
        asm_exe = self.work / "canonical_o2_asm"
        asm_path.write_text(asm_p.stdout, encoding="utf-8")
        cc_p = _run([self.cc, "-O0", str(asm_path), "-o", str(asm_exe)])
        self.assertEqual(cc_p.returncode, 0, cc_p.stderr)
        run_asm = _run([str(asm_exe)])
        self.assertEqual(run_asm.returncode, EXPECTED_CF_ARITH_RC)

    def test_core_ir_doc_and_hir_cfg_alignment(self) -> None:
        doc = CORE_IR_DOC.read_text(encoding="utf-8")
        self.assertIn("Two-Tier Core IR Contract: `FcoreV2Module` -> `HirCfg`", doc)
        self.assertIn("lower_fcore_v2_via_hir_cfg", doc)
        self.assertIn("native_ir_validate_header_contract", doc)
        self.assertIn("Step 1 (`FcoreV2Module -> HirCfg` lowering seam) — Converged", doc)
        self.assertIn("Step 2 (`checker.fmx` convergence) — Converged", doc)
        self.assertIn("Step 3 (`backends/native/` convergence) — Converged", doc)

        hir_src = HIR_CFG_FMX.read_text(encoding="utf-8")
        self.assertIn("fn hir_cfg_lower_module_from_fcore_v2(", hir_src)
        self.assertIn("fn hir_cfg_validate_fcore_v2_module(", hir_src)


if __name__ == "__main__":
    unittest.main()
