#!/usr/bin/env python3
"""Deterministic ABI v1.0.0 (`1.0.0`) golden snapshot & cross-target verification gate.

Builds the zero-Rust Stage-1 compiler (`fermix1`) from `bootstrap/seed/fermix1.c`
(or uses `--compiler <path>`), regenerates all ABI v1.0.0 C header and Rust
binding outputs in a temporary directory, verifies key ABI contract invariants
(including opaque resilient `"FMX1"` VWT headers, private-field non-leakage,
fallible `! E` `__fmx_res_<T>_<E>` lowering, and versioned mangling contract),
compiles freestanding C99/C23 `_Static_assert` layout probes on native LP64 and
ILP32 (`-m32` when available), and diffs every generated file byte-for-byte
against `tests/abi_v1_rc_golden/`.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GOLDEN_DIR = ROOT / "tests" / "abi_v1_rc_golden"
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from abi_diff import diff_abi_texts


@dataclass(frozen=True)
class SnapshotSpec:
    """One deterministic ABI v1.0.0 output artifact to generate and verify."""

    golden_name: str
    subcommand: str
    source_rel: str
    extra_args: tuple[str, ...] = ()
    required_substrings: tuple[str, ...] = ()
    forbidden_substrings: tuple[str, ...] = ()


ABI_V1_RC_SNAPSHOTS: tuple[SnapshotSpec, ...] = (
    SnapshotSpec(
        golden_name="test_abi_v1_rc_contracts.freestanding.c89.h",
        subcommand="export-h",
        source_rel="bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx",
        extra_args=("--profile=freestanding", "--c-std=c89"),
        required_substrings=(
            "#ifndef FERMIX_ABI_TEST_ABI_V1_RC_CONTRACTS_H",
            "#define FMX_TRAP_OOB 1",
            "#define FMX_TRAP_ARITH 5",
            "FMX_NORETURN void fermix_trap_code(uint32_t trap_code);",
            "FMX_RESTRICT",
            "FMX_EXPORT",
            "FMX_HIDDEN",
            "typedef uint32_t AbiStatus;",
            "ATOMIC_POINTER_LOCK_FREE == 2",
        ),
        forbidden_substrings=("_Thread_local", "__thread"),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_rc_contracts.freestanding.c99.h",
        subcommand="export-h",
        source_rel="bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx",
        extra_args=("--profile=freestanding", "--c-std=c99"),
        required_substrings=(
            "#pragma once",
            "#ifndef FERMIX_ABI_TEST_ABI_V1_RC_CONTRACTS_H",
            "#define FMX_TRAP_OOB 1",
            "#define FMX_TRAP_ARITH 5",
            "FMX_NORETURN void fermix_trap_code(uint32_t trap_code);",
            "FMX_RESTRICT",
            "FMX_EXPORT",
            "typedef uint32_t AbiStatus;",
        ),
        forbidden_substrings=("_Thread_local", "__thread"),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_rc_contracts.freestanding.c23.h",
        subcommand="export-h",
        source_rel="bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx",
        extra_args=("--profile=freestanding", "--c-std=c23"),
        required_substrings=(
            "#pragma once",
            "#ifndef FERMIX_ABI_TEST_ABI_V1_RC_CONTRACTS_H",
            "#define FMX_TRAP_OOB 1",
            "#define FMX_TRAP_ARITH 5",
            "FMX_NORETURN void fermix_trap_code(uint32_t trap_code);",
            "FMX_RESTRICT",
            "FMX_EXPORT",
            "typedef uint32_t AbiStatus;",
        ),
        forbidden_substrings=("_Thread_local", "__thread"),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_rc_contracts.rs",
        subcommand="bindgen-rust",
        source_rel="bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx",
        required_substrings=(
            "#[repr(u32)]",
            "pub enum AbiStatus",
            "pub struct FixedLayoutFrame",
            "pub struct PtrWidthSpan",
            "fn abi_scalar_mix(",
            "fn abi_slice_sum(",
        ),
    ),
    SnapshotSpec(
        golden_name="resilient_export.h",
        subcommand="export-h",
        source_rel="examples/resilient_export.fmx",
        required_substrings=(
            "#ifndef FERMIX_ABI_RESILIENT_EXPORT_H",
            "#ifndef FERMIX_ABI_HEADER_DEFINED",
            "#define FERMIX_ABI_MAGIC UINT32_C(0x464D5831)",
            "#define FERMIX_ABI_MAJOR 1U",
            "#define FERMIX_ABI_HEADER_BYTES 16U",
            "typedef struct FmxAbiHeader",
            "#define FERMIX_VWT_MAGIC FERMIX_ABI_MAGIC",
            "#define FERMIX_VWT_FLAG_TRIVIAL (1u << 0)",
            "#define FERMIX_VWT_FLAG_BITWISE_TAKABLE (1u << 1)",
            "#define FERMIX_VWT_FLAG_COMPAT_MASK FERMIX_ABI_FLAG_COMPAT_MASK",
            "#define FERMIX_VWT_FLAG_INCOMPAT_MASK FERMIX_ABI_FLAG_INCOMPAT_MASK",
            "#define FERMIX_PROOF_ALG_NONE 0U",
            "#define FERMIX_PROOF_ALG_SHA256 1U",
            "#define FERMIX_PROOF_ALG_BLAKE3 2U",
            "_pad0 = 0; _pad1 = 0; reserved[0] = 0; reserved[1] = 0;",
            "typedef struct fermix_vwt_t",
            "FmxAbiHeader header;",
            "uint16_t proof_alg;",
            "uint16_t _pad0;",
            "uint32_t _pad1;",
            "uint8_t proof_hash[32];",
            "uint64_t reserved[2];",
            "_Static_assert(offsetof(fermix_vwt_t, header) == 0,",
            "_Static_assert(offsetof(fermix_vwt_t, proof_alg) == 16,",
            "_Static_assert(offsetof(fermix_vwt_t, size) == 24,",
            "_Static_assert(sizeof(fermix_vwt_t) == 144,",
            "_Static_assert(sizeof(fermix_vwt_t) == 120,",
            "typedef struct Money",
            "typedef struct Account Account;",
            "FMX_EXPORT extern const fermix_vwt_t fmx_vwt_resilient_export_Account;",
            "FMX_EXPORT Money money_add(Money a, Money b);",
            "FMX_EXPORT int64_t account_deposit(Account * FMX_RESTRICT acc, Money amount);",
        ),
        forbidden_substrings=(
            "internal_flags",
            "balance_cents",
            "owner_id",
            "proof_sha256",
            "_Thread_local",
            "__thread",
        ),
    ),
    SnapshotSpec(
        golden_name="resilient_export.rs",
        subcommand="bindgen-rust",
        source_rel="examples/resilient_export.fmx",
        required_substrings=(
            "pub struct Money",
            "Opaque ABI-resilient Fermix handle.",
            "pub struct Account",
            "_private: [u8; 0],",
        ),
        forbidden_substrings=(
            "internal_flags",
            "balance_cents",
            "owner_id",
        ),
    ),
    SnapshotSpec(
        golden_name="widget_v1.h",
        subcommand="export-h",
        source_rel="examples/resilient_abi_upgrade/widget_v1.fmx",
        required_substrings=(
            "#ifndef FERMIX_ABI_WIDGET_V1_H",
            "#ifndef FERMIX_ABI_HEADER_DEFINED",
            "#define FERMIX_ABI_MAGIC UINT32_C(0x464D5831)",
            "#define FERMIX_VWT_MAGIC FERMIX_ABI_MAGIC",
            "#define FERMIX_PROOF_ALG_NONE 0U",
            "_pad0 = 0; _pad1 = 0; reserved[0] = 0; reserved[1] = 0;",
            "typedef struct fermix_vwt_t",
            "FmxAbiHeader header;",
            "uint16_t proof_alg;",
            "uint8_t proof_hash[32];",
            "typedef struct Widget Widget;",
            "FMX_EXPORT extern const fermix_vwt_t fmx_vwt_widget_Widget;",
            "FMX_EXPORT uint32_t widget_abi_version(void);",
            "FMX_EXPORT uint64_t widget_size(void);",
            "FMX_EXPORT uint64_t widget_align(void);",
        ),
        forbidden_substrings=(
            "int64_t id;",
            "int64_t score;",
            "proof_sha256",
        ),
    ),
    SnapshotSpec(
        golden_name="widget_v1.rs",
        subcommand="bindgen-rust",
        source_rel="examples/resilient_abi_upgrade/widget_v1.fmx",
        required_substrings=(
            "Opaque ABI-resilient Fermix handle.",
            "pub struct Widget",
            "_private: [u8; 0],",
            "pub fn widget_abi_version() -> u32",
        ),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_0_1_fallible.h",
        subcommand="export-h",
        source_rel="bootstrap/stage1/tests/test_abi_v1_0_1_fallible.fmx",
        required_substrings=(
            "#ifndef FERMIX_ABI_TEST_ABI_V1_0_1_FALLIBLE_H",
            "#ifndef FMX_RES_test_abi_v1_0_1_fallible_i64_MathErr_DEFINED",
            "#ifndef FMX_RES_test_abi_v1_0_1_fallible_u32_i32_DEFINED",
            "typedef uint32_t MathErr;",
            "typedef struct __fmx_res_i64_MathErr",
            "uint8_t is_ok;",
            "union {",
            "typedef struct __fmx_res_u32_i32",
            "FMX_EXPORT __fmx_res_i64_MathErr abi_checked_div(int64_t a, int64_t b);",
            "FMX_EXPORT __fmx_res_u32_i32 abi_checked_u32_narrow(uint64_t v);",
        ),
        forbidden_substrings=("__FMX_RES_",),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_0_1_fallible.rs",
        subcommand="bindgen-rust",
        source_rel="bootstrap/stage1/tests/test_abi_v1_0_1_fallible.fmx",
        required_substrings=(
            "use core::ffi::{c_char, c_void};",
            "#[repr(u32)]",
            "pub enum MathErr",
            "pub union __fmx_res_i64_MathErr_u",
            "pub struct __fmx_res_i64_MathErr",
            "pub is_ok: u8,",
            "pub union __fmx_res_u32_i32_u",
            "pub struct __fmx_res_u32_i32",
            "pub fn abi_checked_div(a: i64, b: i64) -> core::result::Result<i64, MathErr>",
            "pub fn abi_checked_u32_narrow(v: u64) -> core::result::Result<u32, i32>",
        ),
        forbidden_substrings=("#![", "std::"),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_0_core_b1_b22.kernel.c89.h",
        subcommand="export-h",
        source_rel="bootstrap/stage1/tests/test_abi_v1_0_core_b1_b22.fmx",
        extra_args=("--profile=kernel", "--c-std=c89"),
        required_substrings=(
            "#ifndef FERMIX_ABI_TEST_ABI_V1_0_CORE_B1_B22_H",
            "fmx-kernel profile: Little-Endian, Two's Complement, -mno-red-zone -mno-sse -mno-avx",
            "FMX_NORETURN void fermix_trap_code(uint32_t trap_code);",
            "typedef uint32_t IoErr;",
            "typedef struct AbiEvent {",
            "uint32_t tag;",
            "} payload;",
            "typedef struct __fmx_res_unit_IoErr {",
            "#ifndef FMX_RES_test_abi_v1_0_core_b1_b22_unit_IoErr_DEFINED",
            "uint8_t is_ok;",
            "uint8_t _unit;",
            "FMX_EXPORT uint64_t abi_inspect_header(const PacketHeader * FMX_RESTRICT hdr);",
            "FMX_EXPORT size_t abi_cap_erased_read(const uint8_t * FMX_RESTRICT buf, size_t buf_len);",
            "FMX_EXPORT int64_t abi_cstr_and_closure(const char * path, FmxClosure cb);",
        ),
        forbidden_substrings=("FsCap", "NetCap", "Alloc", "_Thread_local", "__thread", "__FMX_RES_"),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_0_core_b1_b22.rs",
        subcommand="bindgen-rust",
        source_rel="bootstrap/stage1/tests/test_abi_v1_0_core_b1_b22.fmx",
        required_substrings=(
            "use core::ffi::{c_char, c_void};",
            "#[repr(u32)]",
            "pub enum IoErr",
            "pub union __fmx_res_unit_IoErr_u",
            "pub _unit: u8,",
            "pub fn abi_inspect_header(hdr: &PacketHeader) -> u64",
            "pub fn abi_check_unit_fallible(code: u32) -> core::result::Result<(), IoErr>",
            "pub fn abi_cap_erased_read(buf: &[u8]) -> usize",
            "pub struct FmxClosure",
            "pub unsafe fn abi_cstr_and_closure(path: *const c_char, cb: FmxClosure) -> i64",
        ),
        forbidden_substrings=("FsCap", "NetCap", "Alloc", "#![", "std::"),
    ),
    SnapshotSpec(
        golden_name="resilient_export.fmxi",
        subcommand="emit-fmxi",
        source_rel="examples/resilient_export.fmx",
        required_substrings=(
            "// fermix-module-interface v1.0",
            'abi_version = "FMX1";',
            'endian = "little";',
            "@frozen pub struct Money",
            "@resilient pub struct Account;",
            '@export("C") pub fn money_add(a: Money, b: Money) -> Money;',
            '@export("C") pub fn account_deposit(inout acc: Account, amount: Money) -> i64;',
            "vwt fmx_vwt_resilient_export_Account {",
            'magic = "FMX1";',
            'symbol = "fmx_vwt_resilient_export_Account";',
        ),
        forbidden_substrings=(
            "internal_flags",
            "balance_cents",
            "owner_id",
            "return ",
        ),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_0_core_b1_b22.fmxi",
        subcommand="emit-fmxi",
        source_rel="bootstrap/stage1/tests/test_abi_v1_0_core_b1_b22.fmx",
        required_substrings=(
            "// fermix-module-interface v1.0",
            'abi_version = "FMX1";',
            'endian = "little";',
            "pub enum IoErr {",
            "@frozen pub struct PacketHeader {",
            '@export("C") pub fn abi_inspect_header(@byref hdr: PacketHeader) -> u64;',
            '@export("C") pub fn abi_check_unit_fallible(code: u32) -> () ! IoErr;',
            '@export("C") pub fn abi_cap_erased_read(buf: [u8]) -> usize;',
            '@export("C") pub fn abi_cstr_and_closure(path: CStr, cb: FmxClosure) -> i64;',
        ),
        forbidden_substrings=(
            "FsCap",
            "NetCap",
            "Alloc",
            "return ",
        ),
    ),
)

def find_c_compiler() -> str:
    """Locate a C23-capable host compiler via CC / gcc / clang."""
    for candidate in (os.environ.get("CC"), "gcc", "clang"):
        if candidate and shutil.which(candidate):
            return candidate
    raise RuntimeError("No C compiler (CC/gcc/clang) found on PATH")


def build_stage1_from_seed(root: Path, work_dir: Path, cc: str) -> Path:
    """Compile zero-Rust Stage-1 `fermix1` directly from `bootstrap/seed/fermix1.c`."""
    seed = root / "bootstrap" / "seed" / "fermix1.c"
    std_c = root / "runtime" / "fermix_std.c"
    std_inc = root / "runtime"
    if not seed.is_file():
        raise FileNotFoundError(f"Missing C23 bootstrap seed: {seed}")
    if not std_c.is_file():
        raise FileNotFoundError(f"Missing Fermix C23 runtime: {std_c}")

    exe = ".exe" if os.name == "nt" else ""
    out_bin = work_dir / f"fermix1_abi_gate{exe}"
    subprocess.run(
        [
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            str(seed),
            str(std_c),
            f"-I{std_inc}",
            "-o",
            str(out_bin),
        ],
        cwd=root,
        check=True,
    )
    return out_bin


def generate_snapshots(
    compiler: Path,
    root: Path,
    out_dir: Path,
    specs: tuple[SnapshotSpec, ...] = ABI_V1_RC_SNAPSHOTS,
) -> dict[str, bytes]:
    """Run `compiler` to regenerate all ABI v1.0.0 snapshots into `out_dir`."""
    generated: dict[str, bytes] = {}
    for spec in specs:
        src = root / spec.source_rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing ABI fixture source: {src}")
        out_path = out_dir / spec.golden_name
        cmd = [
            str(compiler),
            spec.subcommand,
            *spec.extra_args,
            str(src),
            "-o",
            str(out_path),
        ]
        subprocess.run(cmd, cwd=root, check=True)
        generated[spec.golden_name] = out_path.read_bytes()
    return generated


def verify_vwt_fmx1_signature(root: Path) -> list[str]:
    """Verify the canonical `"FMX1"` VWT magic, mangler prefix, and SPEC §3.12 invariants."""
    errors: list[str] = []
    spec_md = root / "SPEC.md"
    if spec_md.is_file():
        spec_text = spec_md.read_text(encoding="utf-8")
        for token, label in (
            ("FMX1", 'canonical "FMX1" resilient VWT ABI specification'),
            ("FERMIX_PROOF_ALG_NONE", "V1 VWT proof_alg constants"),
            ("reserved[0] = 0; reserved[1] = 0;", "V2 VWT reserved[2] zero-initialization contract"),
            ("fmx_vwt_<module>_<Type>", "V3 namespaced VWT symbol contract"),
            ("__fmx_res_", "fallible `! E` tagged-result C ABI specification"),
            ("fermix_v1__", "versioned symbol mangling contract"),
        ):
            if token not in spec_text:
                errors.append(f"SPEC.md: missing {label} (`{token}`)")
    abi_md = root / "docs" / "abi.md"
    if abi_md.is_file():
        abi_text = abi_md.read_text(encoding="utf-8")
        for token, label in (
            ("reserved[0] = 0; reserved[1] = 0;", "V2 VWT reserved[2] zero-initialization contract"),
            ("fmx_vwt_<module>_<Type>", "V3 namespaced VWT symbol contract"),
            ("FERMIX_PROOF_ALG_NONE", "V1 VWT proof_alg constants"),
        ):
            if token not in abi_text:
                errors.append(f"docs/abi.md: missing {label} (`{token}`)")
    return errors


# ---------------------------------------------------------------------------
# "FMX1" Pre-Freeze Extensibility Gate (PR 3, Refs: #864)
#
# All checks validate invariants whenever the corresponding symbols/sections
# appear, so the gate passes cleanly on current main AND automatically
# tightens as PR 1 (docs/abi.md) and PR 2 (runtime/ headers) land.
# ---------------------------------------------------------------------------

FMX1_EXPECTED_INCOMPAT_BITS: dict[str, int] = {
    "REQUIRES_SIMD": 16,
    "VEC128": 17,
    "TABLE64": 18,
    "HAS_EXT_CHAIN": 19,
    "REQ_EXT_CHAIN": 20,
}

FMX1_FORBIDDEN_FLAG_TOKENS: tuple[str, ...] = ("NO_FLOAT_SIMD",)

FMXE_MAGIC_HEX = 0x464D5845  # ASCII "FMXE" (big-endian word)
FMXE_MAGIC_LE_HEX = 0x45584D46  # ASCII "FMXE" (little-endian word)
FMXE_ACCEPTED_MAGIC_HEXES = frozenset({FMXE_MAGIC_HEX, FMXE_MAGIC_LE_HEX})
FMXE_MAX_NODES = 16
FMXE_MAX_CUMULATIVE_BYTES = 4096
FMXE_CRITICAL_BIT = 31
FMXE_CRITICAL_MASK = 1 << FMXE_CRITICAL_BIT

TRAP_CODE_CORE_MIN = 0x0000
TRAP_CODE_CORE_MAX = 0x00FF
TRAP_CODE_MAX_VALUE = 0xFFFF
CANONICAL_CORE_TRAP_CODES: dict[str, int] = {
    "FMX_TRAP_OOB": 1,
    "FMX_TRAP_CONTRACT": 2,
    "FMX_TRAP_UNREACHABLE": 3,
    "FMX_TRAP_AUDIT": 4,
    "FMX_TRAP_ARITH": 5,
}
_TRAP_NON_CODE_SUFFIXES = frozenset(
    {"DECLARED", "MSG", "CORE_MIN", "CORE_MAX", "EXT_MIN", "EXT_MAX", "VENDOR_MIN", "VENDOR_MAX"}
)

_C_INT_LITERAL_RE = re.compile(
    r"^\(?\s*(?:UINT32_C\s*\(\s*)?(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\s*\)?\s*\)?$"
)
_C_SHIFT_EXPR_RE = re.compile(
    r"^\(?\s*(?:UINT32_C\s*\(\s*)?1[uUlL]*\s*\)?\s*<<\s*(\d+)[uUlL]*\s*\)?$"
)
_INCOMPAT_ASSIGN_RE = re.compile(
    r"\b(?:FERMIX_ABI_FLAG_|FMX_ABI_FLAG_|FERMIX_VWT_FLAG_)?("
    + "|".join(re.escape(k) for k in FMX1_EXPECTED_INCOMPAT_BITS)
    + r")\b\s*(?:=|\s+)\s*"
    r"(\(\s*(?:UINT32_C\s*\(\s*)?1[uUlL]*\s*\)?\s*<<\s*\d+[uUlL]*\s*\)"
    r"|(?:UINT32_C\s*\(\s*)?1[uUlL]*\s*\)?\s*<<\s*\d+[uUlL]*"
    r"|(?:UINT32_C\s*\(\s*)?0[xX][0-9A-Fa-f]+[uUlL]*\s*\)?)",
)
_FMX_EXT_STRUCT_RE = re.compile(
    r"struct\s+FmxExtHeader\s*\{([^}]*)\}",
    re.DOTALL,
)
_FMX_EXT_NEXT_UINT64_RE = re.compile(r"\buint64_t\s+next\s*;")
_FMX_EXT_NEXT_PTR_RE = re.compile(
    r"\b(?:const\s+)?(?:struct\s+)?FmxExtHeader\s*\*\s*(?:const\s+)?next\s*;"
)
_FMX_EXT_MAGIC_DEF_RE = re.compile(
    r"#define\s+(?:FERMIX_EXT_MAGIC|FMX_EXT_MAGIC|FMXE_MAGIC)\s+"
    r"(?:UINT32_C\s*\(\s*)?(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\s*\)?"
)
_FMX_EXT_MAX_NODES_DEF_RE = re.compile(
    r"#define\s+(?:FERMIX_EXT_MAX_NODES|FMX_EXT_MAX_NODES|FMXE_MAX_NODES)\s+"
    r"(?:UINT32_C\s*\(\s*)?(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\s*\)?"
)
_FMX_EXT_MAX_BYTES_DEF_RE = re.compile(
    r"#define\s+(?:FERMIX_EXT_MAX_BYTES|FMX_EXT_MAX_BYTES|FMXE_MAX_BYTES"
    r"|FERMIX_EXT_MAX_TOTAL_BYTES|FMX_EXT_MAX_TOTAL_BYTES)\s+"
    r"(?:UINT32_C\s*\(\s*)?(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\s*\)?"
)
_FMX_EXT_CRITICAL_BIT_DEF_RE = re.compile(
    r"#define\s+(?:FERMIX_EXT_CRITICAL_BIT|FMX_EXT_CRITICAL_BIT|FMXE_CRITICAL_BIT"
    r"|FMX_EXT_TAG_CRITICAL_BIT)\s+"
    r"(?:UINT32_C\s*\(\s*)?(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\s*\)?"
)
_FMX_EXT_CRITICAL_MASK_DEF_RE = re.compile(
    r"#define\s+(?:FERMIX_EXT_CRITICAL_MASK|FMX_EXT_CRITICAL_MASK|FMXE_CRITICAL_MASK"
    r"|FMX_EXT_TAG_CRITICAL_MASK)\s+"
    r"(\(\s*(?:UINT32_C\s*\(\s*)?1[uUlL]*\s*\)?\s*<<\s*\d+[uUlL]*\s*\)"
    r"|(?:UINT32_C\s*\(\s*)?1[uUlL]*\s*\)?\s*<<\s*\d+[uUlL]*"
    r"|(?:UINT32_C\s*\(\s*)?0[xX][0-9A-Fa-f]+[uUlL]*\s*\)?)"
)
_TRAP_DEFINE_RE = re.compile(
    r"^\s*#\s*define\s+(FMX_TRAP_([A-Z0-9_]+))\s+"
    r"(\(?\s*(?:UINT32_C\s*\(\s*)?-?(?:0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\s*\)?)\s*(?:/\*.*?\*/|//.*)?$",
    re.MULTILINE,
)


def _parse_c_u32_expr(expr: str) -> int | None:
    """Parse a simple C integer or `1 << N` expression."""
    cleaned = expr.strip()
    m_shift = _C_SHIFT_EXPR_RE.match(cleaned)
    if m_shift:
        shift = int(m_shift.group(1))
        return 1 << shift
    m_lit = _C_INT_LITERAL_RE.match(cleaned)
    if m_lit:
        raw = m_lit.group(1)
        return int(raw, 16) if raw.lower().startswith("0x") else int(raw, 10)
    return None


_FORBIDDEN_NEGATION_PREFIX_RE = re.compile(
    r"\b(?:not|never|killed|rejected|forbidden|removed|deprecated|replaced|replacing|instead\s+of|rather\s+than|avoid|no\s+longer)\b"
    r"(?:\s+(?:old|legacy|former|inverted|flag|name|macro|token)){0,3}"
    r"[\s`\"'(:—–-]*$",
    re.IGNORECASE,
)


def verify_incompat_flag_assignments(text: str, source: str = "<input>") -> list[str]:
    """Verify `FmxAbiHeader.flags` high-16 `INCOMPAT` bit polarity and assignments."""
    errors: list[str] = []
    for forbidden in FMX1_FORBIDDEN_FLAG_TOKENS:
        for match in re.finditer(re.escape(forbidden), text):
            line_start = text.rfind("\n", 0, match.start()) + 1
            line_prefix = text[line_start : match.start()]
            if _FORBIDDEN_NEGATION_PREFIX_RE.search(line_prefix):
                continue
            errors.append(
                f"{source}: forbidden inverted flag `{forbidden}` detected "
                "(must use positive `REQUIRES_SIMD = 1 << 16`)"
            )
            break

    seen_bits: dict[int, str] = {}
    for match in _INCOMPAT_ASSIGN_RE.finditer(text):
        name, raw_expr = match.group(1), match.group(2)
        value = _parse_c_u32_expr(raw_expr)
        if value is None:
            continue
        expected_bit = FMX1_EXPECTED_INCOMPAT_BITS[name]
        expected_val = 1 << expected_bit
        if value != expected_val:
            errors.append(
                f"{source}: INCOMPAT flag `{name}` assigned `{raw_expr}` ({value:#x}); "
                f"expected `1 << {expected_bit}` ({expected_val:#x})"
            )
            continue
        if value < (1 << 16) or value > 0xFFFFFFFF:
            errors.append(
                f"{source}: INCOMPAT flag `{name}` value {value:#x} falls outside high-16 mask 0xFFFF0000"
            )
        prev = seen_bits.get(value)
        if prev is not None and prev != name:
            errors.append(
                f"{source}: INCOMPAT flag collision on {value:#x} between `{prev}` and `{name}`"
            )
        seen_bits[value] = name
    return errors


def verify_fmx_ext_header_contract(text: str, source: str = "<input>") -> list[str]:
    """Verify `FmxExtHeader` contract when present (`FMXE` magic, pointer `next`, caps, bit31)."""
    if "FmxExtHeader" not in text and "FMXE" not in text:
        return []

    errors: list[str] = []
    for match in _FMX_EXT_STRUCT_RE.finditer(text):
        body = match.group(1)
        if _FMX_EXT_NEXT_UINT64_RE.search(body):
            errors.append(
                f"{source}: FmxExtHeader uses `uint64_t next`; must use native pointer `const struct FmxExtHeader *next`"
            )
        elif not _FMX_EXT_NEXT_PTR_RE.search(body):
            errors.append(
                f"{source}: FmxExtHeader missing native pointer `next` field (`const struct FmxExtHeader *next;`)"
            )

    for match in _FMX_EXT_MAGIC_DEF_RE.finditer(text):
        raw = match.group(1)
        val = int(raw, 16) if raw.lower().startswith("0x") else int(raw, 10)
        if val not in FMXE_ACCEPTED_MAGIC_HEXES:
            errors.append(
                f'{source}: FmxExtHeader magic {val:#x} != canonical "FMXE" '
                f"({FMXE_MAGIC_LE_HEX:#x} LE / {FMXE_MAGIC_HEX:#x} BE)"
            )

    for match in _FMX_EXT_MAX_NODES_DEF_RE.finditer(text):
        raw = match.group(1)
        val = int(raw, 16) if raw.lower().startswith("0x") else int(raw, 10)
        if val <= 0 or val > FMXE_MAX_NODES:
            errors.append(
                f"{source}: FmxExtHeader max nodes {val} violates 1..{FMXE_MAX_NODES} bound"
            )

    for match in _FMX_EXT_MAX_BYTES_DEF_RE.finditer(text):
        raw = match.group(1)
        val = int(raw, 16) if raw.lower().startswith("0x") else int(raw, 10)
        if val <= 0 or val > FMXE_MAX_CUMULATIVE_BYTES:
            errors.append(
                f"{source}: FmxExtHeader cumulative cap {val} B violates 1..{FMXE_MAX_CUMULATIVE_BYTES} B bound"
            )

    for match in _FMX_EXT_CRITICAL_BIT_DEF_RE.finditer(text):
        raw = match.group(1)
        val = int(raw, 16) if raw.lower().startswith("0x") else int(raw, 10)
        if val != FMXE_CRITICAL_BIT:
            errors.append(
                f"{source}: FmxExtHeader critical bit {val} != canonical bit {FMXE_CRITICAL_BIT}"
            )

    for match in _FMX_EXT_CRITICAL_MASK_DEF_RE.finditer(text):
        val = _parse_c_u32_expr(match.group(1))
        if val is not None and val != FMXE_CRITICAL_MASK:
            errors.append(
                f"{source}: FmxExtHeader critical mask {val:#x} != canonical {FMXE_CRITICAL_MASK:#x} (1u << {FMXE_CRITICAL_BIT})"
            )

    return errors


def verify_trap_code_partitions(text: str, source: str = "<input>") -> list[str]:
    """Verify `fermix_trap_code` partition hygiene (Core 0x0000..0x00FF, no collisions)."""
    errors: list[str] = []
    seen_values: dict[int, str] = {}
    for match in _TRAP_DEFINE_RE.finditer(text):
        macro, suffix, raw_expr = match.group(1), match.group(2), match.group(3)
        if suffix in _TRAP_NON_CODE_SUFFIXES:
            continue
        cleaned = raw_expr.strip().strip("()")
        if cleaned.startswith("-"):
            errors.append(f"{source}: trap code `{macro}` must be non-negative (got `{raw_expr.strip()}`)")
            continue
        val = _parse_c_u32_expr(raw_expr)
        if val is None:
            continue
        if val > TRAP_CODE_MAX_VALUE:
            errors.append(
                f"{source}: trap code `{macro}` = {val:#x} exceeds registered 16-bit partition range (0x0000..0xFFFF)"
            )
            continue
        if macro in CANONICAL_CORE_TRAP_CODES:
            expected = CANONICAL_CORE_TRAP_CODES[macro]
            if val != expected:
                errors.append(
                    f"{source}: canonical Core trap code `{macro}` = {val} != expected {expected}"
                )
        elif not suffix.startswith(("EXT_", "VENDOR_", "APP_")) and not (
            TRAP_CODE_CORE_MIN <= val <= TRAP_CODE_CORE_MAX
        ):
            errors.append(
                f"{source}: unregistered Core trap code `{macro}` = {val:#x} outside Core range 0x0000..0x00FF"
            )
        prev = seen_values.get(val)
        if prev is not None and prev != macro:
            errors.append(
                f"{source}: trap code collision on {val:#x} between `{prev}` and `{macro}`"
            )
        seen_values[val] = macro
    return errors


def verify_fmx1_docs_drift(root: Path) -> list[str]:
    """Verify SPEC.md / docs/abi.md / FMXLIB_AND_MANIFEST_RFC.md for FMX1 extensibility drift."""
    errors: list[str] = []
    for rel in ("SPEC.md", "docs/abi.md", "docs/specs/FMXLIB_AND_MANIFEST_RFC.md"):
        doc_path = root / rel
        if not doc_path.is_file():
            continue
        text = doc_path.read_text(encoding="utf-8")
        errors.extend(verify_incompat_flag_assignments(text, rel))
        errors.extend(verify_fmx_ext_header_contract(text, rel))
        if rel in ("SPEC.md", "docs/abi.md"):
            errors.extend(verify_trap_code_partitions(text, rel))
        if rel == "docs/specs/FMXLIB_AND_MANIFEST_RFC.md" and "FMXPKG1" not in text:
            errors.append(f"{rel}: missing canonical `FMXPKG1` container contract marker")
    return errors


def verify_fmx1_extensibility(root: Path) -> list[str]:
    """Run all FMX1 Pre-Freeze Extensibility checks across docs and runtime headers."""
    errors = verify_fmx1_docs_drift(root)
    runtime_dir = root / "runtime"
    if runtime_dir.is_dir():
        for path in sorted(runtime_dir.glob("*.h")):
            rel = path.relative_to(root).as_posix()
            text = path.read_text(encoding="utf-8")
            errors.extend(verify_incompat_flag_assignments(text, rel))
            errors.extend(verify_fmx_ext_header_contract(text, rel))
            errors.extend(verify_trap_code_partitions(text, rel))
    return errors


_FROZEN_STRUCT_RE = re.compile(r"^typedef\s+struct\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", re.MULTILINE)
_RESILIENT_STRUCT_RE = re.compile(r"^typedef\s+struct\s+([A-Za-z_][A-Za-z0-9_]*)\s+\1\s*;", re.MULTILINE)


def verify_born_frozen_compat(baseline_header: str, candidate_header: str) -> list[str]:
    """B24 Born Frozen ABI verifier: reject switching public types between frozen and resilient."""
    base_frozen = set(_FROZEN_STRUCT_RE.findall(baseline_header))
    base_resilient = set(_RESILIENT_STRUCT_RE.findall(baseline_header))
    cand_frozen = set(_FROZEN_STRUCT_RE.findall(candidate_header))
    cand_resilient = set(_RESILIENT_STRUCT_RE.findall(candidate_header))
    errors: list[str] = []
    for name in sorted(base_frozen & cand_resilient):
        errors.append(
            f"ABI B24 Born Frozen violation: type `{name}` changed from frozen (transparent) to resilient (opaque)"
        )
    for name in sorted(base_resilient & cand_frozen):
        errors.append(
            f"ABI B24 Born Frozen violation: type `{name}` changed from resilient (opaque) to frozen (transparent)"
        )
    return errors


def verify_c_header_static_asserts(
    gen_dir: Path,
    work_dir: Path,
    cc: str,
) -> tuple[list[str], str]:
    """Compile generated ABI v1.0 C headers with strict C89 -pedantic and LP64/ILP32 _Static_assert probes."""
    errors: list[str] = []

    # B6 + B16: Strict C89 -pedantic compilation check of emitted C89 ABI headers
    c89_probe_c = work_dir / "abi_v1_0_c89_pedantic_probe.c"
    c89_probe_c.write_text(
        """#include "test_abi_v1_rc_contracts.freestanding.c89.h"
#include "test_abi_v1_0_core_b1_b22.kernel.c89.h"

int fmx_c89_pedantic_anchor(const FixedLayoutFrame *frame, const PacketHeader *hdr) {
    return (frame != NULL && hdr != NULL && sizeof(AbiStatus) == 4 && sizeof(IoErr) == 4) ? 1 : 0;
}
""",
        encoding="utf-8",
    )
    c89_obj = work_dir / "abi_probe_c89_pedantic.o"
    c89_base_cmd = [
        cc,
        "-std=c89",
        "-pedantic",
        "-ffreestanding",
        "-fno-builtin",
        "-Wall",
        "-Wextra",
        "-Werror",
    ]
    c89_tail_cmd = [
        f"-I{gen_dir}",
        "-c",
        str(c89_probe_c),
        "-o",
        str(c89_obj),
    ]
    c89_proc = subprocess.run(
        [*c89_base_cmd, *c89_tail_cmd],
        capture_output=True,
        text=True,
        check=False,
    )
    if (
        c89_proc.returncode != 0
        and "stdint.h" in c89_proc.stderr
        and "-Wlong-long" in c89_proc.stderr
    ):
        c89_proc = subprocess.run(
            [*c89_base_cmd, "-Wno-long-long", *c89_tail_cmd],
            capture_output=True,
            text=True,
            check=False,
        )
    if c89_proc.returncode != 0:
        errors.append(f"C89 -pedantic freestanding ABI header probe FAILED:\n{c89_proc.stderr}")

    probe_c = work_dir / "abi_v1_0_1_static_assert_probe.c"
    probe_c.write_text(
        """#include "test_abi_v1_rc_contracts.freestanding.c99.h"
#include "resilient_export.h"
#include "test_abi_v1_0_1_fallible.h"
#include "test_abi_v1_0_core_b1_b22.kernel.c89.h"

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
#define FMX_SA(cond, msg) _Static_assert((cond), msg)
#else
#define FMX_SA_CAT_(a, b) a##b
#define FMX_SA_CAT(a, b) FMX_SA_CAT_(a, b)
#define FMX_SA(cond, msg) typedef char FMX_SA_CAT(fmx_sa_, __LINE__)[(cond) ? 1 : -1]
#endif

FMX_SA(sizeof(int8_t) == 1 && sizeof(uint8_t) == 1, "8-bit scalar width");
FMX_SA(sizeof(int16_t) == 2 && sizeof(uint16_t) == 2, "16-bit scalar width");
FMX_SA(sizeof(int32_t) == 4 && sizeof(uint32_t) == 4, "32-bit scalar width");
FMX_SA(sizeof(int64_t) == 8 && sizeof(uint64_t) == 8, "64-bit scalar width");
FMX_SA(sizeof(bool) == 1, "bool width");
FMX_SA(sizeof(size_t) == sizeof(void *), "size_t matches pointer width");
FMX_SA(sizeof(ptrdiff_t) == sizeof(void *), "ptrdiff_t matches pointer width");
FMX_SA(sizeof(AbiStatus) == 4 && sizeof(MathErr) == 4 && sizeof(IoErr) == 4, "B3 fixed uint32_t enum width");
FMX_SA(sizeof(fmx_str_t) == 2 * sizeof(void *), "B9 fmx_str_t fat slice view");
FMX_SA(sizeof(FmxClosure) == 2 * sizeof(void *), "B15 FmxClosure 16B LP64 / 8B ILP32 pair");

FMX_SA(sizeof(FixedLayoutFrame) == 32, "FixedLayoutFrame cross-target size");
FMX_SA(offsetof(FixedLayoutFrame, lanes) == 16, "FixedLayoutFrame lanes offset");

FMX_SA(
    (sizeof(void *) == 4 && sizeof(PtrWidthSpan) == 12 &&
     offsetof(PtrWidthSpan, delta) == 4 && offsetof(PtrWidthSpan, count) == 8) ||
    (sizeof(void *) == 8 && sizeof(PtrWidthSpan) == 24 &&
     offsetof(PtrWidthSpan, delta) == 8 && offsetof(PtrWidthSpan, count) == 16),
    "PtrWidthSpan ILP32/LP64 layout"
);

FMX_SA(sizeof(FmxAbiHeader) == 16, "canonical 16B FmxAbiHeader prefix");
FMX_SA(offsetof(FmxAbiHeader, abi_magic) == 0, "FmxAbiHeader abi_magic offset");
FMX_SA(offsetof(FmxAbiHeader, abi_major) == 4, "FmxAbiHeader abi_major offset");
FMX_SA(offsetof(FmxAbiHeader, abi_minor) == 6, "FmxAbiHeader abi_minor offset");
FMX_SA(offsetof(FmxAbiHeader, struct_bytes) == 8, "FmxAbiHeader struct_bytes offset");
FMX_SA(offsetof(FmxAbiHeader, flags) == 12, "FmxAbiHeader flags offset");

FMX_SA(FERMIX_VWT_MAGIC == UINT32_C(0x464D5831), "canonical FMX1 VWT magic");
FMX_SA(FERMIX_VWT_FLAG_TRIVIAL == 1u && FERMIX_VWT_FLAG_BITWISE_TAKABLE == 2u, "B4/B17 VWT flags");
FMX_SA(FERMIX_VWT_FLAG_INCOMPAT_MASK == UINT32_C(0xFFFF0000), "B4/B14 VWT incompat mask");
FMX_SA(sizeof(fermix_vwt_t) == 80 + 6 * sizeof(void (*)(void)) + 16, "fermix_vwt_t size matches FmxAbiHeader + metadata + 6 fn ptrs + reserved[2]");
FMX_SA(
    (sizeof(void *) == 8 && sizeof(fermix_vwt_t) == 144 && offsetof(fermix_vwt_t, reserved) == 128) ||
    (sizeof(void *) == 4 && sizeof(fermix_vwt_t) == 120 && offsetof(fermix_vwt_t, reserved) == 104),
    "fermix_vwt_t LP64 144B / ILP32 120B layout"
);
FMX_SA(FERMIX_PROOF_ALG_NONE == 0u && FERMIX_PROOF_ALG_SHA256 == 1u && FERMIX_PROOF_ALG_BLAKE3 == 2u, "V1 proof_alg constants");
FMX_SA(offsetof(fermix_vwt_t, header) == 0, "fermix_vwt_t header at offset 0");
FMX_SA(offsetof(fermix_vwt_t, proof_alg) == 16, "fermix_vwt_t proof_alg at offset 16");
FMX_SA(offsetof(fermix_vwt_t, _pad0) == 18, "fermix_vwt_t _pad0 at offset 18");
FMX_SA(offsetof(fermix_vwt_t, _pad1) == 20, "fermix_vwt_t _pad1 at offset 20");
FMX_SA(offsetof(fermix_vwt_t, size) == 24, "fermix_vwt_t size at offset 24");
FMX_SA(offsetof(fermix_vwt_t, align) == 32, "fermix_vwt_t align at offset 32");
FMX_SA(offsetof(fermix_vwt_t, stride) == 40, "fermix_vwt_t stride at offset 40");
FMX_SA(offsetof(fermix_vwt_t, proof_hash) == 48, "fermix_vwt_t algorithm-agnostic proof_hash");
FMX_SA(offsetof(fermix_vwt_t, init_default) == 80, "fermix_vwt_t init_default at offset 80");

FMX_SA(offsetof(__fmx_res_i64_MathErr, is_ok) == 0, "B1 fallible result is_ok at offset 0");
FMX_SA(sizeof(__fmx_res_i64_MathErr) <= 16, "B1 16B dual-register return for i64 ! MathErr");
FMX_SA(offsetof(__fmx_res_u32_i32, is_ok) == 0, "B1 fallible u32/i32 tag at offset 0");
FMX_SA(sizeof(__fmx_res_u32_i32) == 8, "B1 8B union layout for u32 ! i32");
FMX_SA(offsetof(__fmx_res_unit_IoErr, is_ok) == 0 && sizeof(__fmx_res_unit_IoErr) == 8, "B1 unit fallible layout");
#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
#define FMX_ABI_ALIGNOF(T) _Alignof(T)
#else
#define FMX_ABI_ALIGNOF(T) __alignof__(T)
#endif
FMX_SA(
    offsetof(AbiEvent, tag) == 0 &&
    ((sizeof(void *) == 4 &&
      ((offsetof(AbiEvent, payload) == 4 && sizeof(AbiEvent) == 12) ||
       (offsetof(AbiEvent, payload) == 8 && FMX_ABI_ALIGNOF(uint64_t) >= 8 && sizeof(AbiEvent) == 16))) ||
     (sizeof(void *) == 8 && sizeof(AbiEvent) == 16)),
    "B8 tagged frozen enum layout"
);

int fmx_abi_probe_anchor(const Account *acc, const fermix_vwt_t *vwt) {
    return (acc != NULL && vwt != NULL && vwt->header.abi_magic == FERMIX_ABI_MAGIC) ? 1 : 0;
}
""",
        encoding="utf-8",
    )

    for std_flag in ("-std=c99", "-std=c23"):
        out_obj = work_dir / f"abi_probe_{std_flag.lstrip('-')}.o"
        proc = subprocess.run(
            [
                cc,
                std_flag,
                "-ffreestanding",
                "-fno-builtin",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{gen_dir}",
                "-c",
                str(probe_c),
                "-o",
                str(out_obj),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            errors.append(
                f"C header freestanding static_assert probe ({std_flag}) FAILED:\n{proc.stderr}"
            )

    ilp32_status = "skipped (no -m32 multilib)"
    ilp32_obj = work_dir / "abi_probe_ilp32_c99.o"
    m32_proc = subprocess.run(
        [
            cc,
            "-m32",
            "-std=c99",
            "-ffreestanding",
            "-fno-builtin",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{gen_dir}",
            "-c",
            str(probe_c),
            "-o",
            str(ilp32_obj),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if m32_proc.returncode == 0:
        ilp32_status = "PASS (-m32)"
    elif (
        "unrecognized command-line option" not in m32_proc.stderr
        and "unsupported option" not in m32_proc.stderr
        and "gnu/stubs-32.h" not in m32_proc.stderr
        and "cannot find" not in m32_proc.stderr
    ):
        errors.append(f"C header ILP32 (-m32) static_assert probe FAILED:\n{m32_proc.stderr}")

    return errors, ilp32_status


def verify_runtime_vwt_contract(
    compiler: Path,
    root: Path,
    work_dir: Path,
    cc: str,
) -> list[str]:
    """Compile resilient `.so` libraries and verify V1-V4 runtime VWT symbols, reserved[2] == 0, and 6 trampolines."""
    if os.name == "nt":
        return []
    errors: list[str] = []
    example_dir = root / "examples" / "resilient_abi_upgrade"
    state_c = example_dir / "widget_state.c"
    if not state_c.is_file():
        return [f"missing {state_c}"]

    so_paths: list[Path] = []
    for stem in ("widget_v1", "widget_v1_1"):
        fmx = example_dir / f"{stem}.fmx"
        prefix = work_dir / f"rt_{stem}"
        so_out = work_dir / f"lib{stem}.so"
        emit_proc = subprocess.run(
            [str(compiler), "emit", "--lib", str(fmx), str(prefix)],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if emit_proc.returncode != 0:
            errors.append(f"runtime VWT emit --lib {stem} FAILED:\n{emit_proc.stderr}")
            return errors
        cc_proc = subprocess.run(
            [
                cc,
                "-shared",
                "-fPIC",
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(prefix.with_suffix(".c")),
                str(state_c),
                f"-I{work_dir}",
                "-o",
                str(so_out),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if cc_proc.returncode != 0:
            errors.append(f"runtime VWT build {so_out.name} FAILED:\n{cc_proc.stderr}")
            return errors
        so_paths.append(so_out)

    host_c = example_dir / "host_c_asan.c"
    host_bin = work_dir / "vwt_runtime_host"
    dl_flags = ["-ldl"] if sys.platform.startswith("linux") else []
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    build_host = subprocess.run(
        [
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            *san_flags,
            str(host_c),
            *dl_flags,
            "-o",
            str(host_bin),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    if build_host.returncode != 0:
        errors.append(f"runtime VWT host compile FAILED:\n{build_host.stderr}")
        return errors

    run_host = subprocess.run(
        [str(host_bin), str(so_paths[0]), str(so_paths[1])],
        cwd=work_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if run_host.returncode != 0:
        errors.append(
            f"runtime VWT host execution FAILED (exit {run_host.returncode}):\n{run_host.stdout}\n{run_host.stderr}"
        )
        return errors

    lines = [ln.strip() for ln in run_host.stdout.splitlines() if ln.strip()]
    expected = [
        "C23 ASan+UBSan host OK: abi=v1.0 size=16 align=8 score=115 drops=2",
        "C23 ASan+UBSan host OK: abi=v1.1 size=32 align=8 score=115 drops=2",
    ]
    if lines != expected:
        errors.append(f"runtime VWT host output mismatch:\n  expected: {expected}\n  actual:   {lines}")
    return errors

def diff_snapshots(
    generated: dict[str, bytes],
    golden_dir: Path,
    specs: tuple[SnapshotSpec, ...] = ABI_V1_RC_SNAPSHOTS,
) -> list[str]:
    """Compare regenerated snapshots byte-for-byte against `golden_dir`."""
    errors: list[str] = []
    for spec in specs:
        name = spec.golden_name
        actual_bytes = generated.get(name)
        if actual_bytes is None:
            errors.append(f"{name}: snapshot was not generated")
            continue

        actual_text = actual_bytes.decode("utf-8", errors="replace")
        for needle in spec.required_substrings:
            if needle not in actual_text:
                errors.append(f"{name}: missing required ABI v1.0.0 contract token `{needle}`")

        for forbidden in spec.forbidden_substrings:
            if forbidden in actual_text:
                errors.append(
                    f"{name}: leaked forbidden private/internal token `{forbidden}` across ABI boundary"
                )

        golden_path = golden_dir / name
        if not golden_path.is_file():
            errors.append(
                f"{name}: missing golden snapshot file at {golden_path.as_posix()} "
                "(run `python3 scripts/verify-abi-v1.py --update` if intentionally updating)"
            )
            continue

        expected_bytes = golden_path.read_bytes()
        expected_text = expected_bytes.decode("utf-8", errors="replace")
        if name.endswith(".h"):
            for bf_err in verify_born_frozen_compat(expected_text, actual_text):
                errors.append(f"{name}: {bf_err}")
        diff_lines = diff_abi_texts(
            expected_text,
            actual_text,
            ignore_provenance=True,
            fromfile=f"golden/{name}",
            tofile=f"generated/{name}",
        )
        if diff_lines:
            diff_text = "".join(diff_lines)
            errors.append(f"{name}: ABI v1.0 RC golden snapshot mismatch:\n{diff_text}")

    return errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify Fermix ABI v1.0.0 (`1.0.0`) golden snapshots and LP64/ILP32 static assertions."
    )
    parser.add_argument(
        "--compiler",
        type=Path,
        default=None,
        help="Path to an existing Stage-1 `fermix1` executable (default: build from bootstrap/seed/fermix1.c).",
    )
    parser.add_argument(
        "--golden-dir",
        type=Path,
        default=DEFAULT_GOLDEN_DIR,
        help="Directory containing checked-in golden ABI snapshots.",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Overwrite golden snapshot files with freshly generated Stage-1 outputs.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    golden_dir: Path = args.golden_dir

    with tempfile.TemporaryDirectory(prefix="fermix_abi_v1_rc_") as tmp:
        work_dir = Path(tmp)
        cc = find_c_compiler()
        if args.compiler is not None:
            compiler = args.compiler.resolve()
            if not compiler.is_file():
                print(f"error: specified --compiler does not exist: {compiler}", file=sys.stderr)
                return 1
        else:
            compiler = build_stage1_from_seed(ROOT, work_dir, cc)

        gen_dir = work_dir / "generated"
        gen_dir.mkdir(parents=True, exist_ok=True)
        generated = generate_snapshots(compiler, ROOT, gen_dir)

        if args.update:
            golden_dir.mkdir(parents=True, exist_ok=True)
            for name, payload in generated.items():
                (golden_dir / name).write_bytes(payload)
            print(
                f"Updated {len(generated)} ABI v1.0.0 golden snapshots in "
                f"{golden_dir.relative_to(ROOT).as_posix() if golden_dir.is_relative_to(ROOT) else golden_dir}."
            )
            return 0

        errors = verify_vwt_fmx1_signature(ROOT)
        errors.extend(verify_fmx1_extensibility(ROOT))
        errors.extend(diff_snapshots(generated, golden_dir))
        probe_errors, ilp32_status = verify_c_header_static_asserts(gen_dir, work_dir, cc)
        errors.extend(probe_errors)
        errors.extend(verify_runtime_vwt_contract(compiler, ROOT, work_dir, cc))
        if errors:
            print("ABI v1.0.0 golden snapshot gate FAILED:", file=sys.stderr)
            for err in errors:
                print(f"\n{err}", file=sys.stderr)
            return 1

    print(
        f"ABI v1.0.0 golden snapshot gate PASSED: {len(ABI_V1_RC_SNAPSHOTS)} snapshots "
        f"matched byte-for-byte (C89/C99/C23 freestanding headers, Rust bindings, opaque FMX1 VWT, "
        f"fallible ! E ABI, LP64 + ILP32={ilp32_status})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
