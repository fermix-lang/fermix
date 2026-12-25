#!/usr/bin/env python3
"""Wave 3A ergonomic & safety tests for type-safe zero-cost BitSet[E, U].

Covers:
1. Backing widths: `u8`, `u16`, `u32`, `u64` with `@sizeof` equal to backing width.
2. Constructors: `BitSet.[E, U].empty()`, `singleton(flag)`, `from_raw(raw)`.
3. Queries & pure ops: `contains`, `is_empty`, `raw`, `with`, `without`,
   `union`, `intersect`, `diff`.
4. Mutating `inout` ops: `bs.inout.insert`, `bs.inout.remove`, `bs.inout.toggle`.
5. Local type inference (`let bs = BitSet.[E, U].empty();`).
6. Generated C23 inspection: pure bitwise arithmetic, explicit backing unsigned
   type, zero hidden heap allocations, zero traps.
7. Negative compile-time soundness tests:
   - payload enum rejected (`E1006`)
   - enum exceeding backing width (`> 8` variants in `u8`) rejected (`E3003`)
   - explicit discriminant `>= 8` in `u8` rejected (`E3003`)
   - signed backing type (`i32`) rejected (`E1006`)
   - non-integer backing type (`bool`) rejected (`E1006`)
   - undeclared enum rejected (`E1006`)
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class SugarBitSetTests(Stage1TestCase):
    work_prefix = "fermix_sugar_bitset_"

    def _compile_c23_run(self, stem: str, source: str, expected_rc: int = 0) -> str:
        c_text, _ = self.check_emit_compile_run(
            stem,
            source,
            link_runtime=True,
            sanitize="address,undefined",
            expected_rc=expected_rc,
        )
        return c_text

    def _expect_check_error(self, stem: str, source: str, expected_code: str) -> str:
        res = self.check_fmx(stem, source)
        combined = f"{res.stdout}\n{res.stderr}"
        self.assertNotEqual(
            res.returncode,
            0,
            f"Expected `check` failure ({expected_code}) for {stem}, but succeeded:\n{combined}",
        )
        self.assertIn(
            expected_code,
            combined,
            f"Expected `{expected_code}` in diagnostics for {stem}, got:\n{combined}",
        )
        return combined

    def test_u8_full_api_and_sizeof(self) -> None:
        src = """
enum Perm {
    Read,
    Write,
    Exec,
    Admin,
}

fn main() -> i32 {
    if @sizeof.[BitSet[Perm, u8]]() != 1 { return 1; }
    var bs: BitSet[Perm, u8] = BitSet.[Perm, u8].empty();
    if !bs.is_empty() { return 2; }
    if bs.raw() != 0 { return 3; }

    bs.inout.insert(Perm.Read);
    bs.inout.insert(Perm.Exec);
    if bs.is_empty() { return 4; }
    if !bs.contains(Perm.Read) { return 5; }
    if bs.contains(Perm.Write) { return 6; }
    if !bs.contains(Perm.Exec) { return 7; }
    if bs.raw() != 5 { return 8; }

    bs.inout.toggle(Perm.Write);
    bs.inout.toggle(Perm.Read);
    if bs.contains(Perm.Read) { return 9; }
    if !bs.contains(Perm.Write) { return 10; }
    if bs.raw() != 6 { return 11; }

    bs.inout.remove(Perm.Exec);
    if bs.contains(Perm.Exec) { return 12; }
    if bs.raw() != 2 { return 13; }

    let a: BitSet[Perm, u8] = BitSet.[Perm, u8].singleton(Perm.Read);
    let b: BitSet[Perm, u8] = a.with(Perm.Admin);
    if b.raw() != 9 { return 14; }
    let c: BitSet[Perm, u8] = b.without(Perm.Read);
    if c.raw() != 8 { return 15; }

    let u: BitSet[Perm, u8] = bs.union(b);
    if u.raw() != 11 { return 16; }
    let inter: BitSet[Perm, u8] = u.intersect(b);
    if inter.raw() != 9 { return 17; }
    let d: BitSet[Perm, u8] = u.diff(b);
    if d.raw() != 2 { return 18; }

    let fr: BitSet[Perm, u8] = BitSet.[Perm, u8].from_raw(15 as u8);
    if !fr.contains(Perm.Admin) { return 19; }
    if fr.raw() != 15 { return 20; }
    return 0;
}
"""
        c_text = self._compile_c23_run("bitset_u8_api", src)
        self.assertIn("uint8_t bs =", c_text)
        self.assertNotIn("malloc(", c_text)
        self.assertNotIn("fermix_trap(", c_text)
        self.assertIn("|=", c_text)
        self.assertIn("&=", c_text)
        self.assertIn("^=", c_text)

    def test_u16_u32_u64_widths_and_inference(self) -> None:
        src = """
enum Flag16 {
    F0, F1, F2, F3, F4, F5, F6, F7,
    F8, F9, F10, F11, F12, F13, F14, F15,
}

enum Flag64 {
    B0, B1, B2, B3, B4, B5, B6, B7,
    B8, B9, B10, B11, B12, B13, B14, B15,
    B16, B17, B18, B19, B20, B21, B22, B23,
    B24, B25, B26, B27, B28, B29, B30, B31,
    B32, B33, B34, B35, B36, B37, B38, B39,
    B40, B41, B42, B43, B44, B45, B46, B47,
    B48, B49, B50, B51, B52, B53, B54, B55,
    B56, B57, B58, B59, B60, B61, B62, B63,
}

fn main() -> i32 {
    if @sizeof.[BitSet[Flag16, u16]]() != 2 { return 1; }
    if @sizeof.[BitSet[Flag16, u32]]() != 4 { return 2; }
    if @sizeof.[BitSet[Flag64, u64]]() != 8 { return 3; }

    var s16 = BitSet.[Flag16, u16].singleton(Flag16.F15);
    if s16.raw() != 32768 { return 4; }
    s16.inout.insert(Flag16.F0);
    if !s16.contains(Flag16.F0) || !s16.contains(Flag16.F15) { return 5; }

    let s32_base = BitSet.[Flag16, u32].from_raw(0);
    let s32 = s32_base.with(Flag16.F12);
    if s32.raw() != 4096 { return 6; }

    var s64 = BitSet.[Flag64, u64].empty();
    s64.inout.insert(Flag64.B0);
    s64.inout.insert(Flag64.B31);
    s64.inout.insert(Flag64.B32);
    s64.inout.insert(Flag64.B63);
    if !s64.contains(Flag64.B0) { return 7; }
    if !s64.contains(Flag64.B31) { return 8; }
    if !s64.contains(Flag64.B32) { return 9; }
    if !s64.contains(Flag64.B63) { return 10; }
    s64.inout.remove(Flag64.B32);
    if s64.contains(Flag64.B32) { return 11; }
    s64.inout.toggle(Flag64.B63);
    if s64.contains(Flag64.B63) { return 12; }
    return 0;
}
"""
        c_text = self._compile_c23_run("bitset_widths", src)
        self.assertIn("uint16_t s16 =", c_text)
        self.assertIn("uint32_t s32 =", c_text)
        self.assertIn("uint64_t s64 =", c_text)
        self.assertIn("1ull", c_text)
        self.assertNotIn("malloc(", c_text)
        self.assertNotIn("fermix_trap(", c_text)

    def test_pass_and_return_by_value(self) -> None:
        src = """
enum Mode {
    Read,
    Write,
    Append,
}

fn enable_write(m: BitSet[Mode, u32]) -> BitSet[Mode, u32] {
    return m.with(Mode.Write);
}

fn main() -> i32 {
    let base: BitSet[Mode, u32] = BitSet.[Mode, u32].singleton(Mode.Read);
    let updated: BitSet[Mode, u32] = enable_write(base);
    if base.contains(Mode.Write) { return 1; }
    if !updated.contains(Mode.Read) || !updated.contains(Mode.Write) { return 2; }
    if updated.contains(Mode.Append) { return 3; }
    return 0;
}
"""
        self._compile_c23_run("bitset_fn_abi", src)

    def test_reject_payload_enum(self) -> None:
        src = """
enum PayloadEnum {
    Unit,
    WithVal(i32),
}

fn main() -> i32 {
    let bs: BitSet[PayloadEnum, u32] = BitSet.[PayloadEnum, u32].empty();
    return bs.raw() as i32;
}
"""
        self._expect_check_error("bitset_neg_payload", src, "E1006")

    def test_reject_overflow_variant_count_u8(self) -> None:
        src = """
enum Nine {
    V0, V1, V2, V3, V4, V5, V6, V7, V8,
}

fn main() -> i32 {
    let bs: BitSet[Nine, u8] = BitSet.[Nine, u8].empty();
    return bs.raw() as i32;
}
"""
        self._expect_check_error("bitset_neg_overflow_u8", src, "E3003")

    def test_reject_overflow_discriminant_u8(self) -> None:
        src = """
enum HighDisc {
    A = 0,
    B = 8,
}

fn main() -> i32 {
    let bs: BitSet[HighDisc, u8] = BitSet.[HighDisc, u8].empty();
    return bs.raw() as i32;
}
"""
        self._expect_check_error("bitset_neg_disc_u8", src, "E3003")

    def test_reject_signed_backing_type(self) -> None:
        src = """
enum Perm {
    Read,
    Write,
}

fn main() -> i32 {
    let bs: BitSet[Perm, i32] = BitSet.[Perm, i32].empty();
    return bs.raw();
}
"""
        self._expect_check_error("bitset_neg_signed", src, "E1006")

    def test_reject_non_integer_backing_type(self) -> None:
        src = """
enum Perm {
    Read,
    Write,
}

fn main() -> i32 {
    let bs: BitSet[Perm, bool] = BitSet.[Perm, bool].empty();
    return 0;
}
"""
        self._expect_check_error("bitset_neg_bool", src, "E1006")

    def test_reject_undeclared_enum(self) -> None:
        src = """
fn main() -> i32 {
    let bs: BitSet[NoSuchEnum, u32] = BitSet.[NoSuchEnum, u32].empty();
    return bs.raw() as i32;
}
"""
        self._expect_check_error("bitset_neg_missing", src, "E1006")


if __name__ == "__main__":
    unittest.main()
