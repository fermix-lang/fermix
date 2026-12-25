#!/usr/bin/env python3
"""End-to-end Stage-2 tests for 5 pure-frontend lexer & literal syntax sugars:
1. Nested block comments `/* outer /* inner */ */` (SPEC.md 2.1)
2. Scientific-notation float literals (`1e-9`, `2.5e+4f64`, `1_000e-3`) (SPEC.md 2.3)
3. Raw string literals (`r"..."`, `r#"..."#`, arbitrary `#` count)
4. String literal `\\xNN` and `\\u{...}` validation & valid C23 lowering (SPEC.md 2.3)
5. Byte-string literals (`b"FMX1"` -> `[u8; N]`)
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run


class SugarLexerLiteralsTests(Stage1TestCase):
    work_prefix = "fermix_sugar_lexer_"

    def test_nested_block_comments_runtime(self) -> None:
        source = """\
module nested_comments;

/* Top-level block comment
   /* nested level 1
      /* nested level 2 with // line comment and "quote */
      still inside level 1
   */
   still inside outer
*/
fn add_vals(a: i64, /* inline comment */ b: i64) -> i64 {
    return a /* + 999 /* ignored */ */ + b;
}

fn main() -> i32 {
    /* single line */ let x: i64 = 10;
    let y: i64 = 32;
    if add_vals(x, y) != 42 { return 1; }
    return 0;
}
"""
        self.check_emit_compile_run("nested_comments", source, expected_rc=0)

    def _expect_e1006(self, name: str, src: str) -> None:
        fmx = self.write_file(f"{name}.fmx", src)
        c_out = self.work / f"{name}.c"
        res = self.run_fmx("emit", str(fmx), str(c_out))
        self.assertNotEqual(res.returncode, 0, msg=f"expected failure for {name}")
        self.assertIn("E1006", res.stderr + res.stdout)

    def test_unterminated_block_comment_rejected_e1006(self) -> None:
        bad_cases = [
            ("unterm_single", "module m;\n/* unclosed\nfn main() -> i32 { return 0; }\n"),
            ("unterm_nested", "module m;\n/* outer /* inner */\nfn main() -> i32 { return 0; }\n"),
        ]
        for name, src in bad_cases:
            with self.subTest(case=name):
                self._expect_e1006(name, src)

    def test_scientific_notation_floats_runtime(self) -> None:
        source = """\
module sci_floats;

fn abs_f64(x: f64) -> f64 {
    if x < 0.0 { return -x; }
    return x;
}

fn main() -> i32 {
    let tiny: f64 = 1e-9;
    let big: f64 = 2.5e+4f64;
    let us: f64 = 1_000e-3;
    let upper: f64 = 3E2;
    let f32_val: f32 = 1.5e2f32;
    let zero_e: f64 = 0e0;
    let us_exp: f64 = 1_0e+1_0;

    if abs_f64(tiny - 0.000000001) > 1e-12 { return 1; }
    if abs_f64(big - 25000.0) > 1e-6 { return 2; }
    if abs_f64(us - 1.0) > 1e-9 { return 3; }
    if abs_f64(upper - 300.0) > 1e-6 { return 4; }
    if abs_f64((f32_val as f64) - 150.0) > 1e-3 { return 5; }
    if zero_e != 0.0 { return 6; }
    if abs_f64(us_exp - 100000000000.0) > 1.0 { return 7; }
    return 0;
}
"""
        c_code, _ = self.check_emit_compile_run("sci_floats", source, expected_rc=0)
        self.assertIn("1.5e2f", c_code)

    def test_malformed_scientific_floats_rejected_e1006(self) -> None:
        bad_cases = [
            ("bare_e", "module m;\nfn main() -> i32 { let x: f64 = 1e; return 0; }\n"),
            ("e_plus", "module m;\nfn main() -> i32 { let x: f64 = 1e+; return 0; }\n"),
            ("e_minus", "module m;\nfn main() -> i32 { let x: f64 = 1e-; return 0; }\n"),
            ("e_lead_us", "module m;\nfn main() -> i32 { let x: f64 = 1e_5; return 0; }\n"),
            ("e_trail_us", "module m;\nfn main() -> i32 { let x: f64 = 1e5_; return 0; }\n"),
            ("us_before_e", "module m;\nfn main() -> i32 { let x: f64 = 1_e5; return 0; }\n"),
            ("frac_us_before_e", "module m;\nfn main() -> i32 { let x: f64 = 1.0_e5; return 0; }\n"),
        ]
        for name, src in bad_cases:
            with self.subTest(case=name):
                self._expect_e1006(name, src)

    def test_raw_string_literals_runtime(self) -> None:
        source = """\
module raw_strings;

fn main() -> i32 using (IO) {
    let r: i64 = 42;
    let s1: str = r"hello\\nworld";
    let s2: str = r#"a "quoted" \\t path"#;
    let s3: str = r##"keep "# and " and \\\\ intact"##;
    @print(s1);
    @print(s2);
    @print(s3);
    if r != 42 { return 1; }
    return 0;
}
"""
        _, proc = self.check_emit_compile_run("raw_strings", source, expected_rc=0)
        lines = proc.stdout.splitlines()
        self.assertEqual(lines[0], r"hello\nworld")
        self.assertEqual(lines[1], r'a "quoted" \t path')
        self.assertEqual(lines[2], r'keep "# and " and \\ intact')

    def test_unterminated_raw_strings_rejected_e1006(self) -> None:
        bad_cases = [
            ("unterm_r", 'module m;\nfn main() -> i32 { let s: str = r"abc; return 0; }\n'),
            ("unterm_r_hash", 'module m;\nfn main() -> i32 { let s: str = r#"abc"; return 0; }\n'),
        ]
        for name, src in bad_cases:
            with self.subTest(case=name):
                self._expect_e1006(name, src)

    def test_string_hex_and_unicode_escapes_runtime(self) -> None:
        source = """\
module str_escapes;

fn main() -> i32 using (IO) {
    let hex_disambig: str = "\\x41a";
    let uni: str = "\\u{41}\\u{00E9}\\u{4E2D}\\u{1F600}";
    @print(hex_disambig);
    @print(uni);
    return 0;
}
"""
        _, proc = self.check_emit_compile_run("str_escapes", source, expected_rc=0)
        lines = proc.stdout.splitlines()
        self.assertEqual(lines[0], "Aa")
        self.assertEqual(lines[1], "Aé中😀")

    def test_invalid_string_escapes_rejected_e1006(self) -> None:
        bad_cases = [
            ("str_bad_hex_short", 'module m;\nfn main() -> i32 { let s: str = "\\x4"; return 0; }\n'),
            ("str_bad_hex_digit", 'module m;\nfn main() -> i32 { let s: str = "\\xZZ"; return 0; }\n'),
            ("str_u_empty", 'module m;\nfn main() -> i32 { let s: str = "\\u{}"; return 0; }\n'),
            ("str_u_surrogate_lo", 'module m;\nfn main() -> i32 { let s: str = "\\u{D800}"; return 0; }\n'),
            ("str_u_surrogate_hi", 'module m;\nfn main() -> i32 { let s: str = "\\u{DFFF}"; return 0; }\n'),
            ("str_u_overflow", 'module m;\nfn main() -> i32 { let s: str = "\\u{110000}"; return 0; }\n'),
            ("str_u_too_long", 'module m;\nfn main() -> i32 { let s: str = "\\u{1234567}"; return 0; }\n'),
            ("str_u_non_hex", 'module m;\nfn main() -> i32 { let s: str = "\\u{GG}"; return 0; }\n'),
            ("str_unterm", 'module m;\nfn main() -> i32 { let s: str = "unclosed; return 0; }\n'),
        ]
        for name, src in bad_cases:
            with self.subTest(case=name):
                self._expect_e1006(name, src)

    def test_byte_string_literals_runtime(self) -> None:
        source = """\
module byte_strings;

struct Header {
    magic: [u8; 4],
}

fn check_magic(m: [u8; 4]) -> bool {
    return m[0] == 70u8 && m[1] == 77u8 && m[2] == 88u8 && m[3] == 49u8;
}

fn main() -> i32 {
    let b: i64 = 7;
    let magic: [u8; 4] = b"FMX1";
    var esc: [u8; 6] = b"A\\n\\t\\r\\0\\\\";
    let hx: [u8; 5] = b"\\x00\\x7F\\xFF\\"'";
    let hdr: Header = Header.{ magic: b"FMX1" };

    if b != 7 { return 1; }
    if !check_magic(magic) { return 2; }
    if !check_magic(hdr.magic) { return 3; }
    if !check_magic(b"FMX1") { return 4; }
    if esc[0] != 65u8 || esc[1] != 10u8 || esc[2] != 9u8 || esc[3] != 13u8 || esc[4] != 0u8 || esc[5] != 92u8 { return 5; }
    esc[0] = 66u8;
    if esc[0] != 66u8 { return 6; }
    if hx[0] != 0u8 || hx[1] != 127u8 || hx[2] != 255u8 || hx[3] != 34u8 || hx[4] != 39u8 { return 7; }
    return 0;
}
"""
        self.check_emit_compile_run("byte_strings", source, expected_rc=0)

    def test_invalid_byte_strings_rejected_e1006(self) -> None:
        bad_cases = [
            ("bstr_non_ascii", 'module m;\nfn main() -> i32 { let x: [u8; 2] = b"é"; return 0; }\n'),
            ("bstr_unicode_esc", 'module m;\nfn main() -> i32 { let x: [u8; 1] = b"\\u{41}"; return 0; }\n'),
            ("bstr_bad_hex_short", 'module m;\nfn main() -> i32 { let x: [u8; 1] = b"\\x4"; return 0; }\n'),
            ("bstr_bad_hex_digit", 'module m;\nfn main() -> i32 { let x: [u8; 1] = b"\\xZZ"; return 0; }\n'),
            ("bstr_unterm", 'module m;\nfn main() -> i32 { let x: [u8; 1] = b"abc; return 0; }\n'),
        ]
        for name, src in bad_cases:
            with self.subTest(case=name):
                self._expect_e1006(name, src)


if __name__ == "__main__":
    unittest.main()
