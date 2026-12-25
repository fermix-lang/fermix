#!/usr/bin/env python3
"""End-to-end Stage-1 tests for pure frontend-desugaring syntax ergonomics:
1. Binary (`0b`/`0B`) and octal (`0o`/`0O`) integer literals (SPEC.md 2.3)
2. Character literals (`'a'`, escapes, `'\\xNN'`, `'\\u{...}'`, UTF-8 scalars) (SPEC.md 2.3)
3. Arithmetic compound assignments (`*=`, `/=`, `%=`) including precedence,
   single-evaluation of side-effecting array indices, wrapping signed arithmetic,
   comptime evaluation, and negative mutability checks (SPEC.md 4).
Also smoke-checks existing audit-confirmed sugars (`Point.{ x, y }`, `for i in a..=b`,
`for v in slice`, and bitwise compound assignments `&=`, `|=`, `^=`, `<<=`, `>>=`).
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


class Stage1FrontendDesugarErgonomicsTests(Stage1TestCase):
    work_prefix = "fermix_frontend_desugar_"

    def test_binary_and_octal_literals_runtime(self) -> None:
        source = """\
module bin_oct_literals;

const MASK_FLAG: u8 = 0b1010_0101u8;
const PERM_EXEC: u32 = 0o755_u32;
const ZERO_BIN: i64 = 0b0;
const ZERO_OCT: i64 = 0O0;

fn main() -> i32 {
    let b1: i64 = 0b1010_0101;
    let b2: i64 = 0B1111_0000;
    let b3: u8 = 0b0000_1111u8;
    let b4: u16 = 0b1000_0000_0000_0001_u16;
    let o1: i64 = 0o755;
    let o2: i64 = 0O644;
    let o3: u32 = 0o077_u32;

    if b1 != 165 || (MASK_FLAG as i64) != 165 { return 1; }
    if b2 != 240 { return 2; }
    if (b3 as i64) != 15 { return 3; }
    if (b4 as i64) != 32769 { return 4; }
    if o1 != 493 || (PERM_EXEC as i64) != 493 { return 5; }
    if o2 != 420 { return 6; }
    if (o3 as i64) != 63 { return 7; }
    if ZERO_BIN != 0 || ZERO_OCT != 0 { return 8; }

    // Bitwise compound assignments with binary/octal masks
    var flags: u32 = 0b0000_0001u32;
    flags |= 0b0000_0110u32;
    flags <<= 1;
    flags ^= 0b0000_0100u32;
    flags &= 0o377u32;
    flags >>= 1;
    if flags != 0b0000_0101u32 { return 9; }

    // Inclusive range loop bounded by binary literal
    var sum: i64 = 0;
    for i in 0..=0b101 {
        sum += i;
    }
    if sum != 15 { return 10; }
    return 0;
}
"""
        self.check_emit_compile_run("bin_oct_literals", source, expected_rc=0)

    def test_char_literals_and_escapes_runtime(self) -> None:
        source = """\
module char_literals;

fn is_eol(b: u8) -> bool {
    return b == '\\r' || b == '\\n';
}

fn main() -> i32 {
    let a: u8 = 'a';
    let z: u8 = 'Z';
    let digit: u8 = '0'u8;
    let colon: u8 = ':';
    let semi: u8 = ';';
    let sp: u8 = ' ';
    let nl: u8 = '\\n';
    let cr: u8 = '\\r';
    let tab: u8 = '\\t';
    let nul: u8 = '\\0';
    let bsl: u8 = '\\\\';
    let sq: u8 = '\\'';
    let dq: u8 = '\\"';
    let hex_zero: u8 = '\\x00';
    let hex_del: u8 = '\\x7F';
    let hex_max: u8 = '\\xFF';
    let u_eacute: i64 = '\\u{00E9}';
    let u_smile: i64 = '\\u{1F600}';
    let raw_eacute: i64 = 'é';
    let raw_cjk: i64 = '中';

    if a != 97 || z != 90 || digit != 48 { return 1; }
    if colon != 58 || semi != 59 || sp != 32 { return 2; }
    if nl != 10 || cr != 13 || tab != 9 || nul != 0 { return 3; }
    if bsl != 92 || sq != 39 || dq != 34 { return 4; }
    if hex_zero != 0 || hex_del != 127 || hex_max != 255 { return 5; }
    if u_eacute != 233 || raw_eacute != 233 { return 6; }
    if u_smile != 128512 || raw_cjk != 20013 { return 7; }
    if !is_eol(nl) || !is_eol(cr) || is_eol(tab) { return 8; }

    // Ensure operator/comment characters inside char literals don't confuse compound-assign desugar
    let star: u8 = '*';
    let slash: u8 = '/';
    let pct: u8 = '%';
    let eq: u8 = '=';
    if star != 42 || slash != 47 || pct != 37 || eq != 61 { return 9; }
    return 0;
}
"""
        self.check_emit_compile_run("char_literals", source, expected_rc=0)

    def test_arith_compound_assign_semantics_and_single_eval(self) -> None:
        source = """\
module arith_compound_assign;

struct Packet {
    magic: u8,
    flags: u8,
    mode: u32,
    acc: i64,
}

fn next_idx(inout calls: i64, v: usize) -> usize {
    calls += 1;
    return v;
}

fn scale_inout(inout p: Packet, factor: i64) {
    p.acc *= factor + 1;
}

comptime fn ct_compute(seed: i64) -> i64 {
    var x: i64 = seed;
    x *= 3 + 1;
    x /= 2;
    x %= 7;
    return x;
}

const CT_RES: i64 = ct_compute(5);

fn main() -> i32 using (IO) {
    // 1. Basic scalar compound ops & RHS precedence (`x *= 2 + 3` == `x * (2 + 3)`)
    var x: i64 = 4;
    x *= 2 + 3;
    if x != 20 { return 1; }
    x /= 2 + 2;
    if x != 5 { return 2; }
    x %= 3;
    if x != 2 { return 3; }

    // 2. Unsigned & floating-point types
    var u: u32 = 10u32;
    u *= 5u32;
    u /= 4u32;
    u %= 7u32;
    if u != 5u32 { return 4; }

    var d: f64 = 3.0;
    d *= 2.0 + 2.0;
    d /= 3.0;
    if d < 3.99 || d > 4.01 { return 5; }

    // 3. Struct shorthand + field compound assign + inout param
    let magic: u8 = 'P';
    let flags: u8 = 0b0010_0001u8;
    let mode: u32 = 0o644u32;
    let acc: i64 = 3;
    var pkt: Packet = Packet.{ magic, flags, mode, acc };
    scale_inout(inout pkt, 4);
    if pkt.acc != 15 { return 6; }
    if pkt.magic != 80 || pkt.flags != 33 || pkt.mode != 420 { return 7; }

    // 4. Pure array/slice indexing & slice value iteration
    var arr: [i64; 4] = [2, 3, 4, 5];
    for i in 0..=3 {
        arr[i] *= 2;
    }
    arr[2] /= 4;
    arr[3] %= 3;
    var total: i64 = 0;
    for v in arr {
        total += v;
    }
    // [4, 6, 2, 1] -> 13
    if total != 13 { return 8; }

    // 5. Side-effecting index expression MUST be evaluated exactly once
    var calls: i64 = 0;
    arr[next_idx(inout calls, 1)] *= 3;
    if calls != 1 || arr[1] != 18 { return 9; }

    arr[next_idx(inout calls, 0)] /= 2;
    if calls != 2 || arr[0] != 2 { return 10; }

    arr[next_idx(inout calls, 1)] %= 5;
    if calls != 3 || arr[1] != 3 { return 11; }

    // 6. Compound assignment inside conditional block & if-expr RHS
    var y: i64 = 2;
    var z: i64 = 6;
    if z > 0 {
        z /= 2;
        y *= z + 1;
    }
    if z != 3 || y != 8 { return 12; }

    y *= if z == 3 { 2 } else { 5 };
    if y != 16 { return 13; }

    // 7. Signed wrapping zero-UB (`INT64_MIN /= -1`, `INT64_MIN %= -1`)
    var w: i64 = -9223372036854775807 - 1;
    w /= -1;
    var m: i64 = -9223372036854775807 - 1;
    m %= -1;
    if w != (-9223372036854775807 - 1) || m != 0 { return 14; }

    // 8. `comptime fn` evaluation
    if CT_RES != 3 { return 15; }

    // 9. Comments and strings containing compound operators stay intact
    // x *= 999; y /= 0;
    let s: str = "a *= b; c /= d; e %= f;";
    @print(s);

    return 0;
}
"""
        c_text, run_res = self.check_emit_compile_run("arith_compound_assign", source, expected_rc=0)
        self.assertIn("a *= b; c /= d; e %= f;", c_text)
        self.assertIn("a *= b; c /= d; e %= f;", run_res.stdout)

    def test_arith_compound_assign_immutable_rejected_e1008(self) -> None:
        source = """\
module immut_ca;
fn main() -> i32 {
    let x: i64 = 5;
    x *= 2;
    return x as i32;
}
"""
        p = self.write_file("immut_ca.fmx", source)
        chk = _run([str(self.stage1), "check", str(p)])
        self.assertNotEqual(chk.returncode, 0)
        self.assertIn("E1008", chk.stdout + chk.stderr)

    def test_malformed_bin_oct_and_char_literals_rejected_e1006(self) -> None:
        cases = [
            ("empty_bin.fmx", "module m1;\nfn main() -> i32 { let x: i64 = 0b; return x as i32; }\n"),
            ("empty_oct.fmx", "module m2;\nfn main() -> i32 { let x: i64 = 0o; return x as i32; }\n"),
            ("bad_bin_digit.fmx", "module m3;\nfn main() -> i32 { let x: i64 = 0b102; return x as i32; }\n"),
            ("bad_oct_digit.fmx", "module m4;\nfn main() -> i32 { let x: i64 = 0o89; return x as i32; }\n"),
            ("empty_char.fmx", "module m5;\nfn main() -> i32 { let c: u8 = ''; return c as i32; }\n"),
            ("multi_char.fmx", "module m6;\nfn main() -> i32 { let c: u8 = 'ab'; return c as i32; }\n"),
            ("bad_escape.fmx", "module m7;\nfn main() -> i32 { let c: u8 = '\\q'; return c as i32; }\n"),
            ("unclosed_char.fmx", "module m8;\nfn main() -> i32 { let c: u8 = 'a; return c as i32; }\n"),
            ("bad_unicode.fmx", "module m9;\nfn main() -> i32 { let c: i64 = '\\u{D800}'; return c as i32; }\n"),
        ]
        for fname, source in cases:
            with self.subTest(case=fname):
                p = self.write_file(fname, source)
                chk = _run([str(self.stage1), "check", str(p)])
                self.assertNotEqual(chk.returncode, 0, f"{fname} should fail check")
                self.assertIn("E1006", chk.stdout + chk.stderr, f"{fname} output: {chk.stdout}{chk.stderr}")


if __name__ == "__main__":
    unittest.main()
