"""Unit tests for FMX1 Pre-Freeze Extensibility Gate in scripts/verify-abi-v1.py."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_abi() -> ModuleType:
    script = ROOT / "scripts" / "verify-abi-v1.py"
    spec = importlib.util.spec_from_file_location("verify_abi_v1_ext_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


abi_gate = _load_verify_abi()


class VerifyFmx1IncompatFlagsTests(unittest.TestCase):
    def test_valid_incompat_bit_assignments_pass(self) -> None:
        header = """
#define FERMIX_ABI_FLAG_REQUIRES_SIMD (1u << 16)
#define FERMIX_ABI_FLAG_VEC128        (1u << 17)
#define FERMIX_ABI_FLAG_TABLE64       (1u << 18)
#define FERMIX_ABI_FLAG_HAS_EXT_CHAIN (1u << 19)
#define FERMIX_ABI_FLAG_REQ_EXT_CHAIN (1u << 20)
"""
        self.assertEqual(abi_gate.verify_incompat_flag_assignments(header, "test.h"), [])

    def test_valid_hex_incompat_assignments_pass(self) -> None:
        header = """
#define FERMIX_ABI_FLAG_REQUIRES_SIMD UINT32_C(0x00010000)
#define FERMIX_ABI_FLAG_REQ_EXT_CHAIN UINT32_C(0x00100000)
"""
        self.assertEqual(abi_gate.verify_incompat_flag_assignments(header, "test.h"), [])

    def test_rejects_inverted_no_float_simd(self) -> None:
        header = "#define FERMIX_ABI_FLAG_NO_FLOAT_SIMD (1u << 16)\n"
        errors = abi_gate.verify_incompat_flag_assignments(header, "test.h")
        self.assertEqual(len(errors), 1)
        self.assertIn("NO_FLOAT_SIMD", errors[0])
        self.assertIn("REQUIRES_SIMD = 1 << 16", errors[0])

    def test_allows_negated_prose_mention_of_no_float_simd(self) -> None:
        doc = (
            "| `FMX_ABI_INCOMPAT_REQUIRES_SIMD` | `UINT32_C(1) << 16` | "
            "**Requires SIMD instructions.** Corrected polarity (NOT `NO_FLOAT_SIMD`). |\n"
            "Rejected old name: `NO_FLOAT_SIMD`.\n"
        )
        self.assertEqual(abi_gate.verify_incompat_flag_assignments(doc, "docs/abi.md"), [])

    def test_rejects_wrong_bit_position(self) -> None:
        header = "#define FERMIX_ABI_FLAG_VEC128 (1u << 18)\n"
        errors = abi_gate.verify_incompat_flag_assignments(header, "test.h")
        self.assertEqual(len(errors), 1)
        self.assertIn("VEC128", errors[0])
        self.assertIn("1 << 17", errors[0])

    def test_rejects_low16_compat_bit_for_incompat_flag(self) -> None:
        header = "#define FERMIX_ABI_FLAG_TABLE64 (1u << 2)\n"
        errors = abi_gate.verify_incompat_flag_assignments(header, "test.h")
        self.assertEqual(len(errors), 1)
        self.assertIn("TABLE64", errors[0])
        self.assertIn("1 << 18", errors[0])


class VerifyFmxExtHeaderTests(unittest.TestCase):
    def test_valid_fmx_ext_header_passes(self) -> None:
        header = """
#define FMX_EXT_MAGIC UINT32_C(0x464D5845)
#define FMX_EXT_MAX_NODES 16U
#define FMX_EXT_MAX_TOTAL_BYTES 4096U
#define FMX_EXT_CRITICAL_BIT 31U
#define FMX_EXT_CRITICAL_MASK (1u << 31)

typedef struct FmxExtHeader {
    uint32_t ext_magic;
    uint32_t ext_tag;
    uint32_t node_bytes;
    uint32_t _pad;
    const struct FmxExtHeader *next;
} FmxExtHeader;
"""
        self.assertEqual(abi_gate.verify_fmx_ext_header_contract(header, "ext.h"), [])

    def test_valid_little_endian_fmxe_magic_passes(self) -> None:
        header = """
#define FERMIX_EXT_MAGIC UINT32_C(0x45584D46) /* "FMXE" little-endian */
typedef struct FmxExtHeader {
    uint32_t magic;
    const struct FmxExtHeader *next;
} FmxExtHeader;
"""
        self.assertEqual(abi_gate.verify_fmx_ext_header_contract(header, "docs/abi.md"), [])

    def test_skips_when_ext_header_absent(self) -> None:
        self.assertEqual(abi_gate.verify_fmx_ext_header_contract("int x = 0;\n", "empty.h"), [])

    def test_rejects_uint64_next_pointer(self) -> None:
        header = """
typedef struct FmxExtHeader {
    uint32_t ext_magic;
    uint32_t ext_tag;
    uint64_t next;
} FmxExtHeader;
"""
        errors = abi_gate.verify_fmx_ext_header_contract(header, "ext.h")
        self.assertEqual(len(errors), 1)
        self.assertIn("uint64_t next", errors[0])

    def test_rejects_missing_next_pointer(self) -> None:
        header = """
typedef struct FmxExtHeader {
    uint32_t ext_magic;
    uint32_t ext_tag;
} FmxExtHeader;
"""
        errors = abi_gate.verify_fmx_ext_header_contract(header, "ext.h")
        self.assertEqual(len(errors), 1)
        self.assertIn("missing native pointer `next`", errors[0])

    def test_rejects_wrong_magic_caps_and_critical_bit(self) -> None:
        header = """
#define FMX_EXT_MAGIC UINT32_C(0x464D5831)
#define FMX_EXT_MAX_NODES 17U
#define FMX_EXT_MAX_BYTES 8192U
#define FMX_EXT_CRITICAL_BIT 30U
#define FMX_EXT_CRITICAL_MASK (1u << 30)

typedef struct FmxExtHeader {
    const struct FmxExtHeader *next;
} FmxExtHeader;
"""
        errors = abi_gate.verify_fmx_ext_header_contract(header, "ext.h")
        self.assertEqual(len(errors), 5)
        joined = "\n".join(errors)
        self.assertIn("FMXE", joined)
        self.assertIn("17", joined)
        self.assertIn("8192", joined)
        self.assertIn("bit 30", joined)
        self.assertIn("critical mask", joined)


class VerifyTrapCodePartitionsTests(unittest.TestCase):
    def test_valid_core_and_ext_trap_codes_pass(self) -> None:
        header = """
#define FMX_TRAP_OOB 1
#define FMX_TRAP_CONTRACT 2
#define FMX_TRAP_UNREACHABLE 3
#define FMX_TRAP_AUDIT 4
#define FMX_TRAP_ARITH 5
#define FMX_TRAP_EXT_CUSTOM 0x0100
#define FMX_TRAP_VENDOR_USER 0x8001
#define FMX_TRAP_DECLARED
"""
        self.assertEqual(abi_gate.verify_trap_code_partitions(header, "fermix_std.h"), [])

    def test_rejects_reassigned_canonical_core_code(self) -> None:
        header = "#define FMX_TRAP_OOB 42\n"
        errors = abi_gate.verify_trap_code_partitions(header, "fermix_std.h")
        self.assertEqual(len(errors), 1)
        self.assertIn("FMX_TRAP_OOB", errors[0])
        self.assertIn("expected 1", errors[0])

    def test_rejects_unregistered_core_code_outside_range(self) -> None:
        header = "#define FMX_TRAP_MYSTERY 0x0200\n"
        errors = abi_gate.verify_trap_code_partitions(header, "fermix_std.h")
        self.assertEqual(len(errors), 1)
        self.assertIn("0x0000..0x00FF", errors[0])

    def test_rejects_trap_code_collision(self) -> None:
        header = """
#define FMX_TRAP_OOB 1
#define FMX_TRAP_DUP 1
"""
        errors = abi_gate.verify_trap_code_partitions(header, "fermix_std.h")
        self.assertEqual(len(errors), 1)
        self.assertIn("collision", errors[0])

    def test_rejects_out_of_range_and_negative_trap_codes(self) -> None:
        header = """
#define FMX_TRAP_NEG -1
#define FMX_TRAP_EXT_HUGE 0x10000
"""
        errors = abi_gate.verify_trap_code_partitions(header, "fermix_std.h")
        self.assertEqual(len(errors), 2)
        joined = "\n".join(errors)
        self.assertIn("non-negative", joined)
        self.assertIn("0x0000..0xFFFF", joined)


class VerifyRepoFmx1ExtensibilityTests(unittest.TestCase):
    def test_repo_passes_fmx1_extensibility_gate(self) -> None:
        self.assertEqual(abi_gate.verify_fmx1_extensibility(ROOT), [])

    def test_docs_drift_catches_bad_rfc_marker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td)
            rfc = fake / "docs" / "specs" / "FMXLIB_AND_MANIFEST_RFC.md"
            rfc.parent.mkdir(parents=True)
            rfc.write_text("# RFC without marker\n", encoding="utf-8")
            errors = abi_gate.verify_fmx1_docs_drift(fake)
            self.assertEqual(len(errors), 1)
            self.assertIn("FMXPKG1", errors[0])


if __name__ == "__main__":
    unittest.main()
