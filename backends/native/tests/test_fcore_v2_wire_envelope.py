#!/usr/bin/env python3
"""Unit and adversarial tests for the checksummed FcoreV2/HirCfg wire envelope (#433)."""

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

FNV1A_32_OFFSET = 0x811C9DC5
FNV1A_32_PRIME = 0x01000193
U32_MASK = 0xFFFFFFFF


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = _load_module("fermix_native_build", NATIVE_DIR / "build.py")

CANONICAL_SAMPLE_FMX = """module canonical_wire_envelope;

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
EXPECTED_RC = 27
SAMPLE_ABI_HASH = 0x1A2B3C4D


def fnv1a_32(data: bytes) -> int:
    h = FNV1A_32_OFFSET
    for b in data:
        h = (h ^ b) & U32_MASK
        h = (h * FNV1A_32_PRIME) & U32_MASK
    return h


def wrap_envelope(
    payload: str,
    *,
    schema: str = "fcore_v2_hir_cfg",
    ir_ver: str = "2",
    abi_hash: str | None = None,
    hir_cfg_lowered: str = "1",
    payload_len: int | None = None,
    checksum: str | None = None,
) -> str:
    payload_bytes = payload.encode("utf-8")
    if abi_hash is None:
        abi_hash = f"{SAMPLE_ABI_HASH:08x}"
    if payload_len is None:
        payload_len = len(payload_bytes)
    if checksum is None:
        checksum = f"{fnv1a_32(payload_bytes):08x}"
    header = (
        f"; FMX-ENV-V1 schema={schema} ir_ver={ir_ver} "
        f"abi_hash={abi_hash} hir_cfg_lowered={hir_cfg_lowered} "
        f"payload_len={payload_len} checksum={checksum}\n"
    )
    return header + payload


def _run(cmd: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )


class TestFcoreV2WireEnvelope(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    stage1: Path
    elf_bin: Path
    asm_bin: Path
    sample_fcore2: str

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_wire_envelope_")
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
        fmx_path = cls.work / "canonical_wire_envelope.fmx"
        fc2_path = cls.work / "canonical_wire_envelope.fcore2"
        fmx_path.write_text(CANONICAL_SAMPLE_FMX, encoding="utf-8")
        proc = _run([str(cls.stage1), "emit-fcore-v2", str(fmx_path), str(fc2_path)])
        assert proc.returncode == 0, f"emit-fcore-v2 failed: {proc.stderr or proc.stdout}"
        cls.sample_fcore2 = fc2_path.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _assert_both_fail(self, bad_input: str, expected_substr: str, label: str) -> None:
        with self.subTest(case=label):
            asm_proc = _run([str(self.asm_bin), "--O2"], input_text=bad_input)
            self.assertNotEqual(asm_proc.returncode, 0, f"x86_64 unexpectedly accepted {label}")
            self.assertIn(expected_substr, asm_proc.stderr.lower())

            out_elf = self.work / "rejected.elf"
            elf_proc = _run([str(self.elf_bin), "--O2", "-", "-o", str(out_elf)], input_text=bad_input)
            self.assertNotEqual(elf_proc.returncode, 0, f"elf64 unexpectedly accepted {label}")
            self.assertIn(expected_substr, elf_proc.stderr.lower())

    def test_wiring_and_symbols(self) -> None:
        core_src = NATIVE_CORE_FMX.read_text(encoding="utf-8")
        for marker in (
            "const NATIVE_IR_ERR_BAD_ENVELOPE: i64 = 7;",
            "const NATIVE_IR_ERR_BAD_CHECKSUM: i64 = 8;",
            "fn fcore_fnv1a_32_slice(inout c: Compiler, start: i64, len: i64) -> i64",
            "fn native_ir_emit_wire_envelope_header(",
            "fn native_ir_validate_wire_envelope(inout c: Compiler) -> i64",
            "ir_envelope_present: i64,",
            "ir_abi_hash: i64,",
            "ir_payload_len: i64,",
            "ir_checksum: i64,",
        ):
            self.assertIn(marker, core_src)

        for driver_path in (ELF_DRIVER_FMX, X86_EMITTER_FMX):
            src = driver_path.read_text(encoding="utf-8")
            self.assertIn("NATIVE_IR_ERR_BAD_ENVELOPE", src)
            self.assertIn("NATIVE_IR_ERR_BAD_CHECKSUM", src)

    def test_valid_checksummed_envelope_end_to_end(self) -> None:
        enveloped = wrap_envelope(self.sample_fcore2)

        for opt_flag in ("--O0", "--O2"):
            with self.subTest(backend="fermix-native", opt=opt_flag):
                out_elf = self.work / f"env_{opt_flag.strip('-')}.elf"
                build_p = _run([str(self.elf_bin), opt_flag, "-", "-o", str(out_elf)], input_text=enveloped)
                self.assertEqual(build_p.returncode, 0, build_p.stderr)
                run_p = _run([str(out_elf)])
                self.assertEqual(run_p.returncode, EXPECTED_RC)

        asm_p = _run([str(self.asm_bin), "--O2"], input_text=enveloped)
        self.assertEqual(asm_p.returncode, 0, asm_p.stderr)
        asm_path = self.work / "env_o2.s"
        asm_exe = self.work / "env_o2_asm"
        asm_path.write_text(asm_p.stdout, encoding="utf-8")
        cc_p = _run([self.cc, "-O0", str(asm_path), "-o", str(asm_exe)])
        self.assertEqual(cc_p.returncode, 0, cc_p.stderr)
        run_asm = _run([str(asm_exe)])
        self.assertEqual(run_asm.returncode, EXPECTED_RC)

    def test_emitter_roundtrip_matches_reference_fnv1a(self) -> None:
        driver_fmx = self.work / "emit_env_roundtrip.fmx"
        driver_fmx.write_text(
            f"""module emit_env_roundtrip;
import "{NATIVE_CORE_FMX.as_posix()}";

extern "C" fn getchar() -> i32;
extern "C" fn putchar(c: i32) -> i32;

fn tgt_emit_begin(inout c: Compiler) using (FFI) {{
    if c.has_error < 0 {{ emit_ch(0); }}
}}
fn tgt_emit_function(inout c: Compiler, name_id: i64) using (FFI) {{
    if c.has_error < 0 && name_id < 0 {{ emit_ch(0); }}
}}
fn tgt_emit_end(inout c: Compiler) using (FFI) {{
    if c.has_error < 0 {{ emit_ch(0); }}
}}

fn main() -> i32 using (FFI) {{
    var c: Compiler;
    var ch: i32 = getchar();
    c.src_len = 0;
    while ch >= 0 && c.src_len < 131072 {{
        c.src[c.src_len] = ch as u8;
        c.src_len += 1;
        ch = getchar();
    }}
    let slen: i64 = c.src_len;
    native_ir_emit_wire_envelope_header(inout c, 439041101, 0, slen);
    var i: i64 = 0;
    while i < slen {{
        emit_ch(c.src[i] as i64);
        i += 1;
    }}
    return 0;
}}
""",
            encoding="utf-8",
        )
        # Note: 439041101 == 0x1a2b3c4d
        self.assertEqual(439041101, SAMPLE_ABI_HASH)
        emitter_bin = build.emit_and_build(
            self.stage1,
            driver_fmx,
            self.work / "emit_env_roundtrip",
            cc=self.cc,
            work=self.work,
        )
        proc = _run([str(emitter_bin)], input_text=self.sample_fcore2)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        expected = wrap_envelope(self.sample_fcore2)
        self.assertEqual(proc.stdout, expected)

        # Round-trip back into fermix-native.
        out_elf = self.work / "roundtrip.elf"
        build_p = _run([str(self.elf_bin), "--O2", "-", "-o", str(out_elf)], input_text=proc.stdout)
        self.assertEqual(build_p.returncode, 0, build_p.stderr)
        run_p = _run([str(out_elf)])
        self.assertEqual(run_p.returncode, EXPECTED_RC)

    def test_tampered_payload_or_checksum_fails_closed(self) -> None:
        orig_bytes = self.sample_fcore2.encode("utf-8")
        orig_csum = f"{fnv1a_32(orig_bytes):08x}"

        # Flip one byte in payload while keeping length and checksum identical.
        mutated_payload = self.sample_fcore2.replace("four-table", "five-table", 1)
        self.assertEqual(len(mutated_payload.encode("utf-8")), len(orig_bytes))
        self._assert_both_fail(
            wrap_envelope(mutated_payload, checksum=orig_csum),
            "checksum",
            "tampered_payload_same_len",
        )

        # Flip one hex digit in checksum header.
        bad_csum = f"{(fnv1a_32(orig_bytes) ^ 1):08x}"
        self._assert_both_fail(
            wrap_envelope(self.sample_fcore2, checksum=bad_csum),
            "checksum",
            "tampered_checksum_header",
        )

    def test_length_mismatch_and_malformed_envelope_fail_closed(self) -> None:
        # Wrong payload_len declared.
        self._assert_both_fail(
            wrap_envelope(self.sample_fcore2, payload_len=len(self.sample_fcore2.encode("utf-8")) + 1),
            "envelope",
            "payload_len_too_large",
        )
        # Trailing garbage byte after payload.
        self._assert_both_fail(
            wrap_envelope(self.sample_fcore2) + "\n",
            "envelope",
            "trailing_byte_after_payload",
        )
        # Truncated payload.
        enveloped = wrap_envelope(self.sample_fcore2)
        self._assert_both_fail(
            enveloped[:-1],
            "envelope",
            "truncated_payload",
        )
        # Uppercase hex checksum rejected (must be canonical lowercase).
        upper_csum = f"{fnv1a_32(self.sample_fcore2.encode('utf-8')):08X}"
        if upper_csum != upper_csum.lower():
            self._assert_both_fail(
                wrap_envelope(self.sample_fcore2, checksum=upper_csum),
                "envelope",
                "uppercase_hex_checksum",
            )
        # Short abi_hash rejected.
        self._assert_both_fail(
            wrap_envelope(self.sample_fcore2, abi_hash="1234"),
            "envelope",
            "short_abi_hash",
        )
        # Leading un-checksummed comment before envelope rejected.
        self._assert_both_fail(
            "; unverified leading comment\n" + wrap_envelope(self.sample_fcore2),
            "envelope",
            "leading_comment_before_envelope",
        )

    def test_schema_mismatch_fails_closed(self) -> None:
        self._assert_both_fail(
            wrap_envelope(self.sample_fcore2, schema="fcore_v1"),
            "schema",
            "wrong_schema_name",
        )
        self._assert_both_fail(
            wrap_envelope(self.sample_fcore2, schema="unknown_schema"),
            "schema",
            "unknown_schema_name",
        )
        self._assert_both_fail(
            wrap_envelope(self.sample_fcore2, ir_ver="1"),
            "schema",
            "wrong_ir_ver_1",
        )
        self._assert_both_fail(
            wrap_envelope(self.sample_fcore2, ir_ver="99"),
            "schema",
            "wrong_ir_ver_99",
        )

    def test_non_bypass_invariant_fails_closed(self) -> None:
        # Envelope with hir_cfg_lowered=0 fails closed even with valid checksum.
        self._assert_both_fail(
            wrap_envelope(self.sample_fcore2, hir_cfg_lowered="0"),
            "bypass",
            "envelope_hir_cfg_lowered_0",
        )
        # Re-signed envelope carrying bypass marker in payload header comment.
        self._assert_both_fail(
            wrap_envelope("; hir_cfg_bypass=1\n" + self.sample_fcore2),
            "bypass",
            "resigned_payload_hir_cfg_bypass",
        )
        self._assert_both_fail(
            wrap_envelope("; lowering_boundary=bypass\n" + self.sample_fcore2),
            "bypass",
            "resigned_payload_lowering_boundary_bypass",
        )
        # Leading bypass marker before envelope.
        self._assert_both_fail(
            "; hir_cfg_bypass=1\n" + wrap_envelope(self.sample_fcore2),
            "bypass",
            "leading_bypass_before_envelope",
        )


if __name__ == "__main__":
    unittest.main()
