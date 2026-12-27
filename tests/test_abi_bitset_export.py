#!/usr/bin/env python3
"""End-to-end Stage-1 ABI tests for `BitSet[E, U]` cross-FFI export:
1. `export-h`: maps `BitSet[E, u8/u16/u32/u64]` to exact C integer types and emits deduplicated `#define <E>_BIT_<V>` bit-flag constants
2. `bindgen-rust`: maps `BitSet[E, u8/u16/u32/u64]` to exact Rust integer types and emits `pub const <E>_BIT_<V>` constants (zero-unsafe, compiles cleanly with rustc when available)
3. `emit-fmxi`: preserves canonical `BitSet[E, U]` signatures in module interface files
4. `explain-abi`: reports `[BitSets]` backing size, alignment, C/Rust type mapping, and per-bit variant layout
5. Cross-FFI C23 runtime execution against the exported header + compiled Fermix library
"""

from __future__ import annotations

import os
import shutil
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


BITSET_ABI_SRC = """\
module bitset_abi_demo;

pub enum Perm {
    Read,
    Write,
    Exec,
}

pub enum WideFlag {
    Low,
    Mid,
    High,
}

pub enum NarrowFlag {
    Alpha = 0,
    Gamma = 2,
    Omega = 5,
}

pub enum MidFlag {
    First = 1,
    Second = 9,
}

pub frozen struct AccessPolicy {
    pub narrow: BitSet[NarrowFlag, u8],
    pub mid: BitSet[MidFlag, u16],
    pub perms: BitSet[Perm, u32],
    pub flags: BitSet[WideFlag, u64],
}

pub export "C" fn policy_has_write(p: AccessPolicy) -> bool {
    return p.perms.contains(Perm.Write);
}

pub export "C" fn policy_add_exec(perms: BitSet[Perm, u32]) -> BitSet[Perm, u32] {
    var cur: BitSet[Perm, u32] = perms;
    cur.inout.insert(Perm.Exec);
    return cur;
}

pub export "C" fn wide_mask_or(a: BitSet[WideFlag, u64], b: BitSet[WideFlag, u64]) -> BitSet[WideFlag, u64] {
    return a | b;
}
"""


# Strict monotonic ratchet: remove entries once `emit --lib` validates BitSet VALID_MASK on entry.
KNOWN_MISSING_BITSET_GUARDS: frozenset[str] = frozenset()


class AbiBitSetExportTests(Stage1TestCase):
    work_prefix = "fermix_abi_bitset_"

    def test_export_h_bindgen_rust_fmxi_and_explain_abi(self) -> None:
        fmx = self.write_file("bitset_abi_demo.fmx", BITSET_ABI_SRC)
        h_path = self.work / "bitset_abi_demo.h"
        rs_path = self.work / "bitset_abi_demo.rs"
        fmxi_path = self.work / "bitset_abi_demo.fmxi"
        explain_path = self.work / "bitset_abi_demo.explain.txt"

        # 1. export-h
        r_h = self.run_fmx("export-h", str(fmx), "-o", str(h_path))
        self.assertEqual(r_h.returncode, 0, r_h.stdout + r_h.stderr)
        h_text = h_path.read_text(encoding="utf-8")
        self.assertIn("#define NarrowFlag_BIT_Alpha ((uint8_t)1u << 0)", h_text)
        self.assertIn("#define NarrowFlag_BIT_Gamma ((uint8_t)1u << 2)", h_text)
        self.assertIn("#define NarrowFlag_BIT_Omega ((uint8_t)1u << 5)", h_text)
        self.assertIn("#define MidFlag_BIT_First ((uint16_t)1u << 1)", h_text)
        self.assertIn("#define MidFlag_BIT_Second ((uint16_t)1u << 9)", h_text)
        self.assertIn("#define Perm_BIT_Read ((uint32_t)1u << 0)", h_text)
        self.assertIn("#define Perm_BIT_Write ((uint32_t)1u << 1)", h_text)
        self.assertIn("#define Perm_BIT_Exec ((uint32_t)1u << 2)", h_text)
        self.assertEqual(h_text.count("#define Perm_BIT_Read"), 1, "bit-flag constants must be deduplicated")
        self.assertIn("#define WideFlag_BIT_Low ((uint64_t)UINT64_C(1) << 0)", h_text)
        self.assertIn("#define WideFlag_BIT_High ((uint64_t)UINT64_C(1) << 2)", h_text)
        self.assertIn(
            "#define NarrowFlag_VALID_MASK ((uint8_t)(NarrowFlag_BIT_Alpha | NarrowFlag_BIT_Gamma | NarrowFlag_BIT_Omega))",
            h_text,
        )
        self.assertIn(
            "#define MidFlag_VALID_MASK ((uint16_t)(MidFlag_BIT_First | MidFlag_BIT_Second))",
            h_text,
        )
        self.assertIn(
            "#define Perm_VALID_MASK ((uint32_t)(Perm_BIT_Read | Perm_BIT_Write | Perm_BIT_Exec))",
            h_text,
        )
        self.assertIn(
            "#define WideFlag_VALID_MASK ((uint64_t)(WideFlag_BIT_Low | WideFlag_BIT_Mid | WideFlag_BIT_High))",
            h_text,
        )
        self.assertIn("uint8_t narrow;", h_text)
        self.assertIn("uint16_t mid;", h_text)
        self.assertIn("uint32_t perms;", h_text)
        self.assertIn("uint64_t flags;", h_text)
        self.assertIn("uint32_t policy_add_exec(uint32_t perms);", h_text)
        self.assertIn("uint64_t wide_mask_or(uint64_t a, uint64_t b);", h_text)

        # 2. bindgen-rust
        r_rs = self.run_fmx("bindgen-rust", str(fmx), "-o", str(rs_path))
        self.assertEqual(r_rs.returncode, 0, r_rs.stdout + r_rs.stderr)
        rs_text = rs_path.read_text(encoding="utf-8")
        self.assertIn("pub const NarrowFlag_BIT_Alpha: u8 = 1u8 << 0;", rs_text)
        self.assertIn("pub const NarrowFlag_BIT_Gamma: u8 = 1u8 << 2;", rs_text)
        self.assertIn("pub const NarrowFlag_BIT_Omega: u8 = 1u8 << 5;", rs_text)
        self.assertIn("pub const MidFlag_BIT_Second: u16 = 1u16 << 9;", rs_text)
        self.assertIn("pub const Perm_BIT_Read: u32 = 1u32 << 0;", rs_text)
        self.assertIn("pub const Perm_BIT_Write: u32 = 1u32 << 1;", rs_text)
        self.assertIn("pub const Perm_BIT_Exec: u32 = 1u32 << 2;", rs_text)
        self.assertEqual(rs_text.count("pub const Perm_BIT_Read:"), 1, "Rust bit-flag constants must be deduplicated")
        self.assertIn("pub const WideFlag_BIT_High: u64 = 1u64 << 2;", rs_text)
        self.assertIn(
            "pub const NarrowFlag_VALID_MASK: u8 = NarrowFlag_BIT_Alpha | NarrowFlag_BIT_Gamma | NarrowFlag_BIT_Omega;",
            rs_text,
        )
        self.assertIn(
            "pub const MidFlag_VALID_MASK: u16 = MidFlag_BIT_First | MidFlag_BIT_Second;",
            rs_text,
        )
        self.assertIn(
            "pub const Perm_VALID_MASK: u32 = Perm_BIT_Read | Perm_BIT_Write | Perm_BIT_Exec;",
            rs_text,
        )
        self.assertIn(
            "pub const WideFlag_VALID_MASK: u64 = WideFlag_BIT_Low | WideFlag_BIT_Mid | WideFlag_BIT_High;",
            rs_text,
        )
        self.assertIn("pub narrow: u8,", rs_text)
        self.assertIn("pub mid: u16,", rs_text)
        self.assertIn("pub perms: u32,", rs_text)
        self.assertIn("pub flags: u64,", rs_text)
        self.assertIn("pub fn policy_add_exec(perms: u32) -> u32", rs_text)
        self.assertIn("pub fn wide_mask_or(a: u64, b: u64) -> u64", rs_text)

        rustc = shutil.which("rustc")
        if rustc:
            r_rc = _run([rustc, "--edition=2021", "--crate-type=lib", str(rs_path), "-o", str(self.work / "libbitset_abi.rlib")])
            self.assertEqual(r_rc.returncode, 0, f"rustc check failed:\n{r_rc.stdout}\n{r_rc.stderr}\n{rs_text}")

        # 3. emit-fmxi
        r_fmxi = self.run_fmx("emit-fmxi", str(fmx), "-o", str(fmxi_path))
        self.assertEqual(r_fmxi.returncode, 0, r_fmxi.stdout + r_fmxi.stderr)
        fmxi_text = fmxi_path.read_text(encoding="utf-8")
        self.assertIn("BitSet[NarrowFlag, u8]", fmxi_text)
        self.assertIn("BitSet[MidFlag, u16]", fmxi_text)
        self.assertIn("BitSet[Perm, u32]", fmxi_text)
        self.assertIn("BitSet[WideFlag, u64]", fmxi_text)

        # 4. explain-abi
        r_exp = self.run_fmx("explain-abi", str(fmx), "-o", str(explain_path))
        self.assertEqual(r_exp.returncode, 0, r_exp.stdout + r_exp.stderr)
        exp_text = explain_path.read_text(encoding="utf-8")
        self.assertIn("[BitSets]", exp_text)
        self.assertIn("BitSet[NarrowFlag, u8]: backing u8 (size 1, align 1) -> C: uint8_t, Rust: u8", exp_text)
        self.assertIn("bit 2: Gamma (1 << 2)", exp_text)
        self.assertIn("bit 5: Omega (1 << 5)", exp_text)
        self.assertIn("BitSet[MidFlag, u16]: backing u16 (size 2, align 2) -> C: uint16_t, Rust: u16", exp_text)
        self.assertIn("bit 9: Second (1 << 9)", exp_text)
        self.assertIn("BitSet[Perm, u32]: backing u32 (size 4, align 4) -> C: uint32_t, Rust: u32", exp_text)
        self.assertIn("bit 0: Read (1 << 0)", exp_text)
        self.assertIn("bit 1: Write (1 << 1)", exp_text)
        self.assertIn("bit 2: Exec (1 << 2)", exp_text)
        self.assertIn("BitSet[WideFlag, u64]: backing u64 (size 8, align 8) -> C: uint64_t, Rust: u64", exp_text)

    def test_c23_cross_ffi_roundtrip_with_exported_header(self) -> None:
        fmx = self.write_file("bitset_abi_rt.fmx", BITSET_ABI_SRC)
        c_path = self.work / "bitset_abi_rt.c"
        h_path = self.work / "bitset_abi_rt.h"

        r_lib = self.run_fmx("emit", "--profile=library", str(fmx), str(c_path))
        self.assertEqual(r_lib.returncode, 0, r_lib.stdout + r_lib.stderr)
        r_hdr = self.run_fmx("export-h", str(fmx), "-o", str(h_path))
        self.assertEqual(r_hdr.returncode, 0, r_hdr.stdout + r_hdr.stderr)

        c_host = self.write_file(
            "bitset_host.c",
            """\
#include "bitset_abi_rt.h"
#include <stddef.h>
#include <stdlib.h>

FMX_NORETURN void fermix_trap_code(uint32_t trap_code) {
    (void)trap_code;
    exit(42);
}

int main(int argc, char **argv) {
    if (argc > 1 && argv[1][0] == 'p') {
        (void)policy_add_exec(0x8u);
        return 9;
    }
    if (argc > 1 && argv[1][0] == 'w') {
        (void)wide_mask_or(WideFlag_BIT_Low, (uint64_t)0x8u);
        return 10;
    }
    AccessPolicy pol = {
        .narrow = (uint8_t)(NarrowFlag_BIT_Alpha | NarrowFlag_BIT_Omega),
        .mid = (uint16_t)(MidFlag_BIT_First | MidFlag_BIT_Second),
        .perms = (uint32_t)(Perm_BIT_Read | Perm_BIT_Write),
        .flags = (uint64_t)(WideFlag_BIT_Low | WideFlag_BIT_High),
    };
    if (!policy_has_write(pol)) return 1;
    pol.perms = Perm_BIT_Read;
    if (policy_has_write(pol)) return 2;
    uint32_t next = policy_add_exec(pol.perms);
    if (next != (uint32_t)(Perm_BIT_Read | Perm_BIT_Exec)) return 3;
    uint64_t combined = wide_mask_or(WideFlag_BIT_Low, WideFlag_BIT_Mid);
    if (combined != (uint64_t)(WideFlag_BIT_Low | WideFlag_BIT_Mid)) return 4;
    if (sizeof(pol.narrow) != 1 || sizeof(pol.mid) != 2 || sizeof(pol.perms) != 4 || sizeof(pol.flags) != 8) return 5;
    if (pol.narrow != 33u || pol.mid != 514u) return 6;
    if (NarrowFlag_VALID_MASK != 37u || MidFlag_VALID_MASK != 514u) return 7;
    if (Perm_VALID_MASK != 7u || WideFlag_VALID_MASK != 7u) return 8;
    return 0;
}
""",
        )
        cc_flags = [
            getattr(self, "c_std", "-std=c23"),
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            *(["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread"]),
            "-I",
            str(self.work),
            "-I",
            str(Path(__file__).resolve().parent.parent / "runtime"),
            str(c_path),
            str(c_host),
            str(Path(__file__).resolve().parent.parent / "runtime" / "fermix_std.c"),
            "-o",
            str(self.work / "bitset_host"),
        ]
        cc_res = _run([self.cc, *cc_flags])
        self.assertEqual(cc_res.returncode, 0, cc_res.stdout + cc_res.stderr)
        run_res = _run([str(self.work / "bitset_host")])
        self.assertEqual(run_res.returncode, 0, run_res.stdout + run_res.stderr)
        perm_trap = _run([str(self.work / "bitset_host"), "p"])
        self.assertEqual(perm_trap.returncode, 42, perm_trap.stdout + perm_trap.stderr)
        wide_trap = _run([str(self.work / "bitset_host"), "w"])
        self.assertEqual(wide_trap.returncode, 42, wide_trap.stdout + wide_trap.stderr)

    def test_export_c_bitset_valid_mask_entry_guard_ratchet(self) -> None:
        self.assertEqual(
            len(KNOWN_MISSING_BITSET_GUARDS),
            0,
            "KNOWN_MISSING_BITSET_GUARDS ratchet may only shrink, never grow",
        )
        src = """\
export module bitset_guard_demo;
pub enum Perm { Read = 0, Write = 1, Exec = 2 }
pub export "C" fn has_exec(p: BitSet[Perm, u32]) -> bool {
    return p.contains(Perm.Exec);
}
"""
        (self.work / "bitset_guard_demo.fmx").write_text(src, encoding="utf-8")
        r_emit = _run(
            [str(self.stage1), "emit", "--lib", "bitset_guard_demo.fmx", "bitset_guard_demo"],
            cwd=self.work,
        )
        self.assertEqual(r_emit.returncode, 0, r_emit.stdout + r_emit.stderr)
        h_text = (self.work / "bitset_guard_demo.h").read_text(encoding="utf-8")
        c_text = (self.work / "bitset_guard_demo.c").read_text(encoding="utf-8")
        self.assertIn("Perm_VALID_MASK", h_text)

        has_guard = "VALID_MASK" in c_text
        if "export_c_bitset_valid_mask_trap" in KNOWN_MISSING_BITSET_GUARDS:
            self.assertFalse(
                has_guard,
                "export_c_bitset_valid_mask_trap is now enforced in emit --lib! "
                "Remove it from KNOWN_MISSING_BITSET_GUARDS and assert runtime trap.",
            )
        else:
            self.assertTrue(
                has_guard,
                f"export \"C\" BitSet entry MUST validate ~VALID_MASK:\n{c_text}",
            )
            self.assertIn("if (FMX_UNLIKELY((p & ~(Perm_VALID_MASK)) != 0))", c_text)

        guard_host = self.write_file(
            "bitset_guard_host.c",
            """\
#include "bitset_guard_demo.h"
#include <stdint.h>

int main(int argc, char **argv) {
    if (argc > 1 && argv[1][0] == 't') {
        (void)has_exec(0x8u);
        return 9;
    }
    if (!has_exec(Perm_BIT_Exec)) return 1;
    if (has_exec(Perm_BIT_Read)) return 2;
    return 0;
}
""",
        )
        guard_bin = self.work / "bitset_guard_host"
        cc_flags = [
            getattr(self, "c_std", "-std=c23"),
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            *(["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread"]),
            "-I",
            str(self.work),
            str(self.work / "bitset_guard_demo.c"),
            str(guard_host),
            "-o",
            str(guard_bin),
        ]
        cc_res = _run([self.cc, *cc_flags])
        self.assertEqual(cc_res.returncode, 0, cc_res.stdout + cc_res.stderr)
        guard_ok = _run([str(guard_bin)])
        self.assertEqual(guard_ok.returncode, 0, guard_ok.stdout + guard_ok.stderr)
        guard_trap = _run([str(guard_bin), "t"])
        self.assertNotEqual(guard_trap.returncode, 0, "undefined BitSet high bits MUST trap")
        self.assertNotEqual(guard_trap.returncode, 9, "guard must trap before executing the body")


if __name__ == "__main__":
    unittest.main()
