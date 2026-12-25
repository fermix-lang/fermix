"""Contract test: @matches C23 codegen produces zero Clang -Wparentheses-equality warnings."""

from __future__ import annotations

import shutil
import unittest

from tests._stage1_harness import RUNTIME_C, RUNTIME_DIR, Stage1TestCase, run_cmd

MATCHES_HYGIENE_SRC = """
enum Color {
    Red,
    Green,
    Blue,
}

enum Opt {
    Some(i64),
    None,
}

fn is_hot(c: Color) -> bool {
    return @matches(c, Color.Red);
}

fn eval_matches(c: Color, o: Opt, x: i64, b: bool) -> i64 {
    var score: i64 = 0;
    if is_hot(c) {
        score += 1;
    }
    if @matches(o, Opt.Some(v) if v > 5) {
        score += 32;
    }
    if @matches(o, Opt.None) {
        score += 2;
    }
    if @matches(x, 42) {
        score += 4;
    }
    if @matches(b, true) {
        score += 8;
    }
    if @matches(x, 1 | 2 | 3) && !@matches(b, false) {
        score += 16;
    }
    return score;
}

fn main() -> i32 {
    let r1: i64 = eval_matches(Color.Red, Opt.Some(10), 42, true);
    let r2: i64 = eval_matches(Color.Blue, Opt.None, 2, true);
    let r3: i64 = eval_matches(Color.Green, Opt.Some(3), 99, false);
    if r1 == 45 && r2 == 26 && r3 == 0 {
        return 0;
    }
    return 1;
}
""".lstrip()


class MatchesC23ClangHygieneTests(Stage1TestCase):
    work_prefix = "fmx_matches_clang_hygiene_"
    detect_c_std = True

    def test_matches_gcc_execution(self) -> None:
        fmx = self.write_file("matches_hygiene.fmx", MATCHES_HYGIENE_SRC)
        c_out = self.work / "matches_hygiene.c"
        bin_out = self.work / "matches_hygiene"
        emit = self.run_fmx(str(fmx), str(c_out))
        self.assertEqual(emit.returncode, 0, emit.stderr or emit.stdout)

        compile_proc = run_cmd([
            self.cc,
            "-pipe",
            self.c_std,
            "-O1",
            "-Wall",
            "-Wextra",
            f"-I{RUNTIME_DIR}",
            str(c_out),
            str(RUNTIME_C),
            "-pthread",
            "-lm",
            "-o",
            str(bin_out),
        ])
        if compile_proc.returncode != 0 and "FMX_MAYBE_UNUSED auto" in compile_proc.stderr:
            self.skipTest("host C compiler lacks C23 auto type inference")
        self.assertEqual(compile_proc.returncode, 0, compile_proc.stderr or compile_proc.stdout)

        exec_proc = run_cmd([str(bin_out)])
        self.assertEqual(exec_proc.returncode, 0, exec_proc.stderr or exec_proc.stdout)

    def test_matches_no_clang_parentheses_equality(self) -> None:
        clang = shutil.which("clang")
        if clang is None:
            self.skipTest("clang not installed")

        fmx = self.write_file("matches_clang.fmx", MATCHES_HYGIENE_SRC)
        c_out = self.work / "matches_clang.c"
        emit = self.run_fmx(str(fmx), str(c_out))
        self.assertEqual(emit.returncode, 0, emit.stderr or emit.stdout)

        c_text = c_out.read_text(encoding="utf-8")
        self.assertNotIn("if ((__fmx_mt_", c_text)

        proc = run_cmd([
            clang,
            "-pipe",
            "-std=c2x",
            "-fsyntax-only",
            "-Werror=parentheses-equality",
            f"-I{RUNTIME_DIR}",
            str(c_out),
        ])
        self.assertNotIn("parentheses-equality", proc.stderr, proc.stderr)


if __name__ == "__main__":
    unittest.main()
