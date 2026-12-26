#!/usr/bin/env python3
"""Encoding and fail-closed capacity limit tests for the pure-Fermix native backends.

Covers:
1. N_UCOMIS precision operand check (av == PREC_F32 for f32 vs f64).
2. N_MOVSS_* single 0xF3 prefix emission (no 0xF2 0xF3 double prefix).
3. Fail-closed rejection of >256 top-level functions (preventing .Lf256_* collisions).
4. Fail-closed rejection of oversized .fcore input (>131071 bytes) instead of truncation.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"
FERMIX_NATIVE_SRC = NATIVE_DIR / "fermix_native.fmx"
FCORE_ASM_SRC = NATIVE_DIR / "fcore_to_x86_64.fmx"
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"

SRC_MAX_BYTES = 131071
FN_MAX_COUNT = 256

MINIMAL_ENV = {
    "PATH": "/nonexistent",
    **{k: v for k, v in os.environ.items() if k in ("HOME", "LANG", "LC_ALL")},
}


def _find_compiler_and_std() -> tuple[str, str]:
    for cand in ("clang", "gcc", "cc"):
        cc = shutil.which(cand)
        if cc is None:
            continue
        for std in ("-std=c23", "-std=c2x"):
            probe = subprocess.run(
                [cc, std, "-x", "c", "-c", "-", "-o", os.devnull],
                input="int main(void) { return 0; }\n",
                text=True,
                capture_output=True,
                check=False,
            )
            if probe.returncode == 0:
                return cc, std
    raise RuntimeError("No C compiler supporting -std=c23 or -std=c2x found")


def _compile_c(cc: str, std: str, c_file: Path, out: Path) -> None:
    cmd = [
        cc,
        std,
        "-O2",
        "-fno-asynchronous-unwind-tables",
        str(c_file),
        str(RUNTIME_C),
        f"-I{RUNTIME_INC}",
        *([] if os.name == "nt" else ["-pthread"]),
        "-o",
        str(out),
    ]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Compile failed for {c_file}:\n{proc.stderr}")


def _run(
    cmd: list[str],
    *,
    input_text: str | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
        env=env or MINIMAL_ENV,
    )


class TestNativeEncodingSourceContracts(unittest.TestCase):
    def test_ucomis_checks_precision_operand_av(self) -> None:
        native_src = FERMIX_NATIVE_SRC.read_text(encoding="utf-8")
        asm_src = FCORE_ASM_SRC.read_text(encoding="utf-8")

        m_native = re.search(r"op == N_UCOMIS \{(.*?)\n        \}", native_src, re.S)
        self.assertIsNotNone(m_native)
        assert m_native is not None
        self.assertIn("if av == PREC_F32", m_native.group(1))
        self.assertNotIn("if bv == PREC_F32", m_native.group(1))

        m_asm = re.search(r"op == N_UCOMIS \{(.*?)\n        \}", asm_src, re.S)
        self.assertIsNotNone(m_asm)
        assert m_asm is not None
        self.assertIn("if av == PREC_F32", m_asm.group(1))
        self.assertNotIn("if bv == PREC_F32", m_asm.group(1))

    def test_movss_emits_single_f3_prefix(self) -> None:
        native_src = FERMIX_NATIVE_SRC.read_text(encoding="utf-8")
        ops = (
            "N_MOVSS_RO",
            "N_MOVSS_SLOT",
            "N_MOVSS_SLOT_ST",
            "N_MOVSS_MEM",
            "N_MOVSS_MEM_ST",
            "N_MOVSS_RR",
        )
        for op in ops:
            expected = (
                f"if op == {op} {{ emit_u8(inout c, 243); }} else {{ emit_u8(inout c, 242); }}"
            )
            self.assertIn(expected, native_src, f"Missing single-prefix guard for {op}")

    def test_fail_closed_guards_present_in_both_backends(self) -> None:
        for path in (FERMIX_NATIVE_SRC, FCORE_ASM_SRC):
            src = path.read_text(encoding="utf-8")
            self.assertIn("count_top_level_fns_overflow", src)
            self.assertIn("exceeds maximum supported size", src)


class TestNativeEncodingAndLimitsBinary(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path
    native_bin: Path
    asm_bin: Path

    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util

        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_native_enc_")
        cls.work = Path(cls._tmp.name)
        spec = importlib.util.spec_from_file_location("fermix_native_build", NATIVE_DIR / "build.py")
        assert spec is not None and spec.loader is not None
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        cc = os.environ.get("CC") or _find_compiler_and_std()[0]
        cls.stage1 = build.resolve_stage1(cc=cc, work=cls.work)
        cls.native_bin = build.resolve_native_bin(
            "FERMIX_NATIVE_BIN",
            cls.stage1,
            FERMIX_NATIVE_SRC,
            cls.work / "fermix-native",
            cc=cc,
            work=cls.work,
        )
        cls.asm_bin = build.resolve_native_bin(
            "FERMIX_N1_BIN",
            cls.stage1,
            FCORE_ASM_SRC,
            cls.work / "fcore_to_x86_64",
            cc=cc,
            work=cls.work,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_movss_single_prefix_and_ucomis_encoding_bytes(self) -> None:
        fmx = self.work / "fp_enc.fmx"
        fmx.write_text(
            "\n".join(
                [
                    "fn cmp_f32_eq(a: f32, b: f32) -> i64 {",
                    "    if a == b { return 1; }",
                    "    return 0;",
                    "}",
                    "fn cmp_f64_eq(a: f64, b: f64) -> i64 {",
                    "    if a == b { return 1; }",
                    "    return 0;",
                    "}",
                    "fn mov_f32(a: f32) -> f32 {",
                    "    let b: f32 = a;",
                    "    return b;",
                    "}",
                    "fn main() -> i32 {",
                    "    let x: f32 = 1.5;",
                    "    let y: f32 = mov_f32(x);",
                    "    if cmp_f32_eq(x, y) == 1 && cmp_f64_eq(1.5, 1.5) == 1 { return 0; }",
                    "    return 1;",
                    "}",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        fc2 = self.work / "fp_enc.fcore2"
        em = _run([str(self.stage1), "emit-fcore-v2", str(fmx), str(fc2)], env=dict(os.environ))
        self.assertEqual(em.returncode, 0, em.stderr)

        asm = _run([str(self.asm_bin)], input_text=fc2.read_text(encoding="utf-8"))
        self.assertEqual(asm.returncode, 0, asm.stderr)
        self.assertIn("movss ", asm.stdout)
        self.assertIn("ucomisd ", asm.stdout)

        elf = self.work / "fp_enc.elf"
        nat = _run([str(self.native_bin), str(fc2), "-o", str(elf)])
        self.assertEqual(nat.returncode, 0, nat.stderr)
        raw = elf.read_bytes()
        self.assertNotIn(b"\xf2\xf3\x0f\x10", raw, "N_MOVSS load must not emit 0xF2 0xF3 prefix")
        self.assertNotIn(b"\xf2\xf3\x0f\x11", raw, "N_MOVSS store must not emit 0xF2 0xF3 prefix")
        self.assertIn(b"\xf3\x0f\x10", raw, "Expected single 0xF3 prefix for movss load")
        self.assertIn(b"\xf3\x0f\x11", raw, "Expected single 0xF3 prefix for movss store")
        self.assertIn(b"\x66\x0f\x2e", raw, "Expected 0x66 0x0F 0x2E encoding for ucomisd")

    def test_function_limit_exact_boundary_and_overflow(self) -> None:
        fns_256 = (
            "\n".join(
                f"fn f{i}() {{\n  CORE_TAGGED_RET[plain] const_i64({i})\n}}"
                for i in range(FN_MAX_COUNT)
            )
            + "\n"
        )
        ok_asm = _run([str(self.asm_bin)], input_text=fns_256)
        self.assertEqual(ok_asm.returncode, 0, ok_asm.stderr)

        fns_257 = fns_256 + "fn f256() {\n  CORE_TAGGED_RET[plain] const_i64(256)\n}\n"
        f257_path = self.work / "fns_257.fcore2"
        f257_path.write_text(fns_257, encoding="utf-8")

        bad_asm = _run([str(self.asm_bin)], input_text=fns_257)
        self.assertNotEqual(bad_asm.returncode, 0, "fcore_to_x86_64 must fail on >256 functions")
        self.assertIn("capacity overflow", bad_asm.stderr)

        elf_257 = self.work / "fns_257.elf"
        bad_nat = _run([str(self.native_bin), str(f257_path), "-o", str(elf_257)])
        self.assertNotEqual(bad_nat.returncode, 0, "fermix-native must fail on >256 functions")
        self.assertIn("capacity overflow", bad_nat.stderr)
        self.assertFalse(elf_257.exists(), "fermix-native must not emit ELF on >256 functions")

    def test_oversized_fcore_input_fails_closed(self) -> None:
        base = "fn main() {\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n"
        exact_text = base + (" " * (SRC_MAX_BYTES - len(base)))
        over_text = base + (" " * (SRC_MAX_BYTES + 1 - len(base)))
        self.assertEqual(len(exact_text), SRC_MAX_BYTES)
        self.assertEqual(len(over_text), SRC_MAX_BYTES + 1)

        exact_path = self.work / "exact_limit.fcore2"
        exact_path.write_text(exact_text, encoding="utf-8")
        over_path = self.work / "over_limit.fcore2"
        over_path.write_text(over_text, encoding="utf-8")

        ok_asm = _run([str(self.asm_bin)], input_text=exact_text)
        self.assertEqual(ok_asm.returncode, 0, ok_asm.stderr)
        ok_elf = self.work / "exact_limit.elf"
        ok_nat = _run([str(self.native_bin), str(exact_path), "-o", str(ok_elf)])
        self.assertEqual(ok_nat.returncode, 0, ok_nat.stderr)
        self.assertTrue(ok_elf.exists())

        bad_asm = _run([str(self.asm_bin)], input_text=over_text)
        self.assertNotEqual(bad_asm.returncode, 0, "fcore_to_x86_64 must reject oversized .fcore")
        self.assertIn("exceeds maximum supported size", bad_asm.stderr)

        bad_elf = self.work / "over_limit.elf"
        bad_nat = _run([str(self.native_bin), str(over_path), "-o", str(bad_elf)])
        self.assertNotEqual(bad_nat.returncode, 0, "fermix-native must reject oversized .fcore")
        self.assertIn("exceeds maximum supported size", bad_nat.stderr)
        self.assertFalse(bad_elf.exists(), "fermix-native must not emit ELF on oversized input")


if __name__ == "__main__":
    unittest.main()
