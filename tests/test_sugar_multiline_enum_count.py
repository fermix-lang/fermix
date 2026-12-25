#!/usr/bin/env python3
"""End-to-end Stage-2 tests for Wave 4A syntax sugars (Issue #598):
1. Zig-style multiline raw string literals (`\\\\` line-prefix continuation)
2. Compile-time enum variant count (`@enum_count(MyEnum)`)
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class SugarWave4AMultilineEnumCountTests(Stage1TestCase):
    work_prefix = "fermix_sugar_wave4a_"

    def _expect_e1006(self, name: str, src: str) -> None:
        fmx = self.write_file(f"{name}.fmx", src)
        c_out = self.work / f"{name}.c"
        res = self.run_fmx("emit", str(fmx), str(c_out))
        self.assertNotEqual(res.returncode, 0, msg=f"expected failure for {name}")
        self.assertIn("E1006", res.stderr + res.stdout)

    # ------------------------------------------------------------------
    # 1. Zig-style multiline raw string literals (`\\` prefix)
    # ------------------------------------------------------------------

    def test_multiline_raw_strings_runtime(self) -> None:
        source = (
            "module ml_raw_strings;\n"
            "\n"
            "fn main() -> i32 using (IO) {\n"
            "    let s1: str =\n"
            "        \\\\line one\n"
            "        \\\\line two\n"
            "        \\\\line three\n"
            "    ;\n"
            "    let s2: str =\n"
            "        \\\\keep \"quotes\" and \\backslashes\\n intact\n"
            "        \\\\\n"
            "        \\\\after empty line\n"
            "    ;\n"
            "    let single: str =\n"
            "        \\\\only one line\n"
            "    ;\n"
            "    @print(s1);\n"
            "    @print(s2);\n"
            "    @print(single);\n"
            "    @print(\n"
            "        \\\\direct one\n"
            "        \\\\direct two\n"
            "    );\n"
            "    return 0;\n"
            "}\n"
        )
        _, proc = self.check_emit_compile_run("ml_raw_strings", source, expected_rc=0)
        lines = proc.stdout.splitlines()
        self.assertEqual(
            lines,
            [
                "line one",
                "line two",
                "line three",
                'keep "quotes" and \\backslashes\\n intact',
                "",
                "after empty line",
                "only one line",
                "direct one",
                "direct two",
            ],
        )

    def test_multiline_raw_strings_crlf_and_termination(self) -> None:
        source = (
            "module ml_raw_crlf;\n"
            "\n"
            "fn main() -> i32 using (IO) {\n"
            "    let a: str = \\\\first\r\n"
            "        \\\\second\r\n"
            "    ;\n"
            "    // Comment terminates any preceding multiline string cleanly\n"
            "    let b: str = \\\\alpha\n"
            "\n"
            "    ;\n"
            "    let c: str = \\\\beta\n"
            "    // trailing comment\n"
            "    ;\n"
            "    let d: str =\n"
            "        \\\\tab\there\n"
            "    ;\n"
            "    @print(a);\n"
            "    @print(b);\n"
            "    @print(c);\n"
            "    @print(d);\n"
            "    return 0;\n"
            "}\n"
        )
        _, proc = self.check_emit_compile_run("ml_raw_crlf", source, expected_rc=0)
        lines = proc.stdout.splitlines()
        self.assertEqual(lines, ["first", "second", "alpha", "beta", "tab\there"])

    def test_multiline_raw_string_empty_only(self) -> None:
        source = (
            "module ml_raw_empty;\n"
            "\n"
            "fn main() -> i32 using (IO) {\n"
            "    let e: str = \\\\\n"
            "    ;\n"
            "    let two_empty: str = \\\\\n"
            "        \\\\\n"
            "    ;\n"
            "    @print(e);\n"
            "    @print(two_empty);\n"
            "    return 0;\n"
            "}\n"
        )
        _, proc = self.check_emit_compile_run("ml_raw_empty", source, expected_rc=0)
        self.assertEqual(proc.stdout, "\n\n\n")

    # ------------------------------------------------------------------
    # 2. Compile-time enum variant count (`@enum_count(MyEnum)`)
    # ------------------------------------------------------------------

    def test_enum_count_basic_payload_const_and_arrays(self) -> None:
        source = """\
module enum_count_ok;

enum Single {
    Only,
}

enum Color {
    Red,
    Green,
    Blue,
    Alpha,
}

enum Event {
    Quit,
    Key(u32),
    Resize { w: i32, h: i32 },
}

const COLOR_COUNT: usize = @enum_count(Color);
const EVENT_COUNT: usize = @enum_count(Event);

struct Histogram {
    buckets: [u8; @enum_count(Color)],
}

fn sum_bytes(arr: [u8; @enum_count(Color)]) -> i64 {
    var total: i64 = 0;
    var i: usize = 0;
    while i < @enum_count(Color) {
        total = total + (arr[i] as i64);
        i = i + 1;
    }
    return total;
}

fn main() -> i32 using (IO) {
    let n1: usize = @enum_count(Single);
    let n2: usize = @enum_count(Color);
    let n3: usize = @enum_count(Event);
    let expr: i64 = (@enum_count(Color) as i64) + (@enum_count(Event) as i64) * 2;
    let buf: [u8; @enum_count(Color)] = [10u8, 20u8, 30u8, 40u8];
    let h: Histogram = Histogram.{ buckets: [5u8, 5u8, 5u8, 5u8] };

    if n1 != 1usize { return 1; }
    if n2 != 4usize { return 2; }
    if n3 != 3usize { return 3; }
    if COLOR_COUNT != 4usize { return 4; }
    if EVENT_COUNT != 3usize { return 5; }
    if expr != 10 { return 6; }
    if sum_bytes(buf) != 100 { return 7; }
    if sum_bytes(h.buckets) != 20 { return 8; }

    @print(@enum_count(Color));
    return 0;
}
"""
        _, proc = self.check_emit_compile_run("enum_count_ok", source, expected_rc=0)
        self.assertEqual(proc.stdout.strip(), "4")

    def test_enum_count_negative_diagnostics_e1006(self) -> None:
        bad_cases = [
            (
                "ec_struct",
                "module m;\nstruct S { x: i64 }\nfn main() -> i32 { let n: usize = @enum_count(S); return 0; }\n",
            ),
            (
                "ec_prim",
                "module m;\nfn main() -> i32 { let n: usize = @enum_count(i64); return 0; }\n",
            ),
            (
                "ec_unknown",
                "module m;\nfn main() -> i32 { let n: usize = @enum_count(NoSuchEnum); return 0; }\n",
            ),
            (
                "ec_empty",
                "module m;\nfn main() -> i32 { let n: usize = @enum_count(); return 0; }\n",
            ),
            (
                "ec_no_parens",
                "module m;\nenum E { A }\nfn main() -> i32 { let n: usize = @enum_count E; return 0; }\n",
            ),
        ]
        for name, src in bad_cases:
            with self.subTest(case=name):
                self._expect_e1006(name, src)


if __name__ == "__main__":
    unittest.main()
