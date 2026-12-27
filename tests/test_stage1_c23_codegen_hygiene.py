"""Regression tests for Stage-1 C23 codegen readability and ISO-C/MSVC hygiene:
1. Zero `__fmx_inout_` parameter prefixes (direct `<name>` / `emit_c_ident` emission).
2. Zero C string literals >= 4,095 bytes in emitted Stage-1 C and clean
   `-Woverlength-strings -Werror=overlength-strings` syntax check.
3. Per-function 0-based `__fmx_try_<N>` numbering invariant to blank lines or
   comments inserted above a function, including multiple and nested `?`/`catch`
   expressions in the same function.
4. `@print_kv` / `@print` lowering to `__fmx_print_kv_*` with helper prototypes
   emitted (never leaking raw `print_kv(...)` calls) across `examples/hello.fmx`,
   all supported scalar/string types, nested/expression/`defer`/`errdefer`/`async`
   positions, and both executable and `--lib` builds.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STAGE1_SRC = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
INOUT_TEST_SRC = ROOT / "bootstrap" / "stage1" / "tests" / "test_inout_inplace_and_e1008.fmx"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
CC = os.environ.get("CC", "gcc")


def _resolve_stage1(work: Path) -> Path:
    env_bin = os.environ.get("FERMIX_STAGE1_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)

    seed_bin = work / "seed_fermix1"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(seed_bin)],
        cwd=ROOT,
        check=True,
    )
    stage1_c = work / "stage1_cur.c"
    subprocess.run(
        [str(seed_bin), "emit", str(STAGE1_SRC), str(stage1_c)],
        cwd=ROOT,
        check=True,
    )
    stage1_bin = work / "stage1_cur"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(stage1_c), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(stage1_bin)],
        cwd=ROOT,
        check=True,
    )
    return stage1_bin


def _extract_fn_body(c_src: str, fn_name: str) -> str:
    m = re.search(rf"\b{re.escape(fn_name)}\([^;{{}}]*\)\s*\{{", c_src)
    assert m is not None, f"Function definition {fn_name!r} not found in emitted C"
    start = m.start()
    brace = m.end() - 1
    depth = 0
    for idx in range(brace, len(c_src)):
        ch = c_src[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return c_src[start : idx + 1]
    raise AssertionError(f"Unbalanced braces for {fn_name!r}")


class TestStage1C23CodegenHygiene(unittest.TestCase):
    _tmpdir: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path
    stage1_emitted_c: Path
    stage1_emitted_text: str

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_c23_hygiene_")
        cls.work = Path(cls._tmpdir.name)
        cls.stage1 = _resolve_stage1(cls.work)
        cls.stage1_emitted_c = cls.work / "stage1_emitted.c"
        subprocess.run(
            [str(cls.stage1), "emit", str(STAGE1_SRC), str(cls.stage1_emitted_c)],
            cwd=ROOT,
            check=True,
        )
        cls.stage1_emitted_text = cls.stage1_emitted_c.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_no_fmx_inout_prefix_in_emitted_c(self) -> None:
        self.assertNotIn("__fmx_inout_", self.stage1_emitted_text)

        inout_c = self.work / "inout_audit.c"
        subprocess.run(
            [str(self.stage1), "emit", str(INOUT_TEST_SRC), str(inout_c)],
            cwd=ROOT,
            check=True,
        )
        emitted = inout_c.read_text(encoding="utf-8")
        self.assertNotIn("__fmx_inout_", emitted)
        self.assertIn("RingQueue * FMX_RESTRICT q", emitted)
        self.assertIn("q->head = head;", emitted)
        self.assertIn("(*x) = fmx_wrap_add_i64((*x), delta);", emitted)

    def test_inout_c_keyword_param_name_escaped_cleanly(self) -> None:
        kw_fmx = self.work / "inout_kw.fmx"
        kw_fmx.write_text(
            """\
module inout_kw;

fn bump(inout default: i64, delta: i64) {
    default = default + delta;
}

fn main() -> i32 {
    var v: i64 = 10;
    bump(inout v, 32);
    if v != 42 { return 1; }
    return 0;
}
""",
            encoding="utf-8",
        )
        kw_c = self.work / "inout_kw.c"
        kw_bin = self.work / "inout_kw_bin"
        subprocess.run([str(self.stage1), "emit", str(kw_fmx), str(kw_c)], cwd=ROOT, check=True)
        emitted = kw_c.read_text(encoding="utf-8")
        self.assertNotIn("__fmx_inout_", emitted)
        self.assertIn("int64_t * FMX_RESTRICT _fmx_default", emitted)
        subprocess.run(
            [CC, "-std=c23", "-Wall", "-Wextra", "-Werror", str(kw_c), "-o", str(kw_bin)],
            cwd=ROOT,
            check=True,
        )
        subprocess.run([str(kw_bin)], cwd=ROOT, check=True)

    def test_readonly_struct_param_call_escapes_c_keyword_var(self) -> None:
        ro_kw_fmx = self.work / "ro_struct_kw.fmx"
        ro_kw_fmx.write_text(
            """\
module ro_struct_kw;

struct FrameBuffer {
    short: i32,
    int: i32,
    long: i64,
    double: i32,
}

fn frame_total(fb: FrameBuffer) -> i64 {
    return (fb.short as i64) + (fb.int as i64) + fb.long + (fb.double as i64);
}

fn main() -> i32 {
    let short: FrameBuffer = FrameBuffer.{ short: 10, int: 20, long: 30, double: 40 };
    if frame_total(short) != 100 { return 1; }
    return 0;
}
""",
            encoding="utf-8",
        )
        ro_kw_c = self.work / "ro_struct_kw.c"
        ro_kw_bin = self.work / "ro_struct_kw_bin"
        subprocess.run([str(self.stage1), "emit", str(ro_kw_fmx), str(ro_kw_c)], cwd=ROOT, check=True)
        emitted = ro_kw_c.read_text(encoding="utf-8")
        self.assertIn("&_fmx_short", emitted)
        self.assertNotIn("&short", emitted)
        subprocess.run(
            [CC, "-std=c23", "-Wall", "-Wextra", "-Werror", str(ro_kw_c), "-o", str(ro_kw_bin)],
            cwd=ROOT,
            check=True,
        )
        subprocess.run([str(ro_kw_bin)], cwd=ROOT, check=True)

    def test_no_overlength_string_literals_in_stage1_c(self) -> None:
        overlength: list[tuple[int, str]] = []
        for match in re.finditer(r'"(?:\\.|[^"\\])*"', self.stage1_emitted_text):
            lit = match.group(0)
            if len(lit) >= 4095:
                overlength.append((len(lit), lit[:80]))
        self.assertEqual(
            overlength,
            [],
            f"Found C string literals >= 4095 bytes: {overlength}",
        )
        res = subprocess.run(
            [
                CC,
                "-std=c23",
                "-Woverlength-strings",
                "-Werror=overlength-strings",
                "-fsyntax-only",
                f"-I{RUNTIME_INC}",
                str(self.stage1_emitted_c),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"gcc -Woverlength-strings failed:\n{res.stderr}",
        )

    def test_per_function_zero_based_try_ids_invariant_to_leading_lines(self) -> None:
        base_body = """\
module try_hygiene;

fn check_pos(x: i64) -> i64 ! i32 {
    if x < 0 { fail 1; }
    return x;
}

fn check_unit(x: i64) -> () ! i32 {
    if x == 0 { fail 2; }
    return ();
}

fn first_fn(a: i64, b: i64) -> i64 ! i32 {
    let x: i64 = check_pos(a)?;
    check_unit(b)?;
    var y: i64 = 0;
    y = check_pos(b)?;
    return check_pos(x + y)?;
}

fn second_fn(a: i64, b: i64) -> i64 ! i32 {
    let u: i64 = check_pos(a) catch e => {
        let fallback: i64 = check_pos(b) catch _ => 7;
        fallback + (e as i64)
    };
    return check_pos(u)?;
}

fn main() -> i32 {
    let r1: i64 = first_fn(10, 20) catch -1;
    let r2: i64 = second_fn(-5, 3) catch -1;
    if r1 != 30 { return 1; }
    if r2 != 4 { return 2; }
    return 0;
}
"""
        shifted_body = base_body.replace(
            "fn second_fn(",
            ("// padding comment line\n\n" * 15) + "fn second_fn(",
        )

        f1 = self.work / "try_base.fmx"
        f2 = self.work / "try_shifted.fmx"
        c1 = self.work / "try_base.c"
        c2 = self.work / "try_shifted.c"
        f1.write_text(base_body, encoding="utf-8")
        f2.write_text(shifted_body, encoding="utf-8")

        subprocess.run([str(self.stage1), "emit", str(f1), str(c1)], cwd=ROOT, check=True)
        subprocess.run([str(self.stage1), "emit", str(f2), str(c2)], cwd=ROOT, check=True)

        text1 = c1.read_text(encoding="utf-8")
        text2 = c2.read_text(encoding="utf-8")

        first_fn_1 = _extract_fn_body(text1, "first_fn")
        second_fn_1 = _extract_fn_body(text1, "second_fn")
        second_fn_2 = _extract_fn_body(text2, "second_fn")

        first_decls = re.findall(r"auto __fmx_try_(\d+)\b", first_fn_1)
        second_decls_1 = re.findall(r"auto __fmx_try_(\d+)\b", second_fn_1)
        second_decls_2 = re.findall(r"auto __fmx_try_(\d+)\b", second_fn_2)

        self.assertEqual(first_decls, ["0", "1", "2", "3"])
        self.assertEqual(second_decls_1, ["0", "1", "2"])
        self.assertEqual(second_decls_2, second_decls_1)
        self.assertEqual(second_fn_1, second_fn_2)

        # Verify generated C compiles cleanly and runs with expected results
        try_bin = self.work / "try_base_bin"
        subprocess.run(
            [CC, "-std=c23", "-Wall", "-Wextra", "-Werror", str(c1), "-o", str(try_bin)],
            cwd=ROOT,
            check=True,
        )
        subprocess.run([str(try_bin)], cwd=ROOT, check=True)


    def test_print_kv_lowering_and_helper_emission_end_to_end(self) -> None:
        raw_print_kv_re = re.compile(r"(?<![A-Za-z0-9_])print_kv\(")
        helper_names = (
            "__fmx_print_kv_i64",
            "__fmx_print_kv_u64",
            "__fmx_print_kv_f64",
            "__fmx_print_kv_bool",
            "__fmx_print_kv_str",
        )

        # 1. End-to-end check + emit + build + run on examples/hello.fmx
        hello_src = ROOT / "examples" / "hello.fmx"
        hello_c = self.work / "hello_e2e.c"
        hello_bin = self.work / "hello_e2e_bin"
        subprocess.run([str(self.stage1), "check", str(hello_src)], cwd=ROOT, check=True)
        subprocess.run([str(self.stage1), "emit", str(hello_src), str(hello_c)], cwd=ROOT, check=True)
        hello_c_text = hello_c.read_text(encoding="utf-8")
        self.assertIsNone(raw_print_kv_re.search(hello_c_text), "leaked raw print_kv() in hello.fmx C output")
        for helper in helper_names:
            self.assertIn(helper, hello_c_text)
        subprocess.run(
            [str(self.stage1), "build", str(hello_src), "-o", str(hello_bin)],
            cwd=ROOT,
            check=True,
        )
        hello_run = subprocess.run([str(hello_bin)], capture_output=True, text=True, check=True)
        self.assertEqual(
            hello_run.stdout.strip().splitlines(),
            ["dot_scaled = 220", "sum_1_to_10 = 55"],
        )

        # 2. All supported scalar/string types + nested, defer/errdefer, match, expr, async positions
        matrix_src = self.work / "print_kv_matrix.fmx"
        matrix_src.write_text(
            """\
module print_kv_matrix;

fn fallible_step(should_fail: bool) -> i64 ! i32 using (IO) {
    errdefer @print_kv("errdefer_kv", 99);
    defer @print_kv("defer_kv", 11);
    if should_fail {
        fail 7;
    }
    return 42;
}

async fn async_step(v: i64) -> i64 using (IO) {
    @print_kv("async_kv", v);
    return v + 1;
}

fn main() -> i32 using (IO) {
    let v_i8: i8 = -8;
    let v_i16: i16 = -16;
    let v_i32: i32 = -32;
    let v_i64: i64 = -64;
    let v_isize: isize = -128;
    let v_u8: u8 = 8;
    let v_u16: u16 = 16;
    let v_u32: u32 = 32;
    let v_u64: u64 = 18446744073709551615;
    let v_usize: usize = 256;
    let v_f32: f32 = 1.5;
    let v_f64: f64 = 2.5;
    let v_bool_t: bool = true;
    let v_bool_f: bool = false;
    let v_str: str = "hello_str";

    @print_kv("i8", v_i8);
    @print_kv("i16", v_i16);
    @print_kv("i32", v_i32);
    @print_kv("i64", v_i64);
    @print_kv("isize", v_isize);
    @print_kv("u8", v_u8);
    @print_kv("u16", v_u16);
    @print_kv("u32", v_u32);
    @print_kv("u64", v_u64);
    @print_kv("usize", v_usize);
    @print_kv("f32", v_f32);
    @print_kv("f64", v_f64);
    @print_kv("bool_t", v_bool_t);
    @print_kv("bool_f", v_bool_f);
    @print_kv("str_var", v_str);
    @print_kv("str_lit", "world_lit");

    (@print_kv("paren_expr", 123));

    let ok_v: i64 = fallible_step(false) catch -1;
    let err_v: i64 = fallible_step(true) catch e => {
        @print_kv("catch_err", e);
        -1
    };
    match ok_v {
        42 => @print_kv("match_arm_expr", ok_v),
        _ => @print_kv("match_arm_other", 0),
    }
    if err_v < 0 {
        @print_kv("nested_if", err_v);
    }
    return 0;
}
""",
            encoding="utf-8",
        )
        matrix_c = self.work / "print_kv_matrix.c"
        matrix_bin = self.work / "print_kv_matrix_bin"
        subprocess.run([str(self.stage1), "check", str(matrix_src)], cwd=ROOT, check=True)
        subprocess.run([str(self.stage1), "emit", str(matrix_src), str(matrix_c)], cwd=ROOT, check=True)
        matrix_c_text = matrix_c.read_text(encoding="utf-8")
        self.assertIsNone(raw_print_kv_re.search(matrix_c_text), "leaked raw print_kv() in matrix C output")
        for helper in helper_names:
            self.assertIn(helper, matrix_c_text)
        subprocess.run(
            [str(self.stage1), "build", str(matrix_src), "-o", str(matrix_bin)],
            cwd=ROOT,
            check=True,
        )
        matrix_run = subprocess.run([str(matrix_bin)], capture_output=True, text=True, check=True)
        self.assertEqual(
            matrix_run.stdout.strip().splitlines(),
            [
                "i8 = -8",
                "i16 = -16",
                "i32 = -32",
                "i64 = -64",
                "isize = -128",
                "u8 = 8",
                "u16 = 16",
                "u32 = 32",
                "u64 = 18446744073709551615",
                "usize = 256",
                "f32 = 1.5",
                "f64 = 2.5",
                "bool_t = true",
                "bool_f = false",
                "str_var = hello_str",
                "str_lit = world_lit",
                "paren_expr = 123",
                "defer_kv = 11",
                "defer_kv = 11",
                "errdefer_kv = 99",
                "catch_err = 7",
                "match_arm_expr = 42",
                "nested_if = -1",
            ],
        )

        # 3. --lib mode: hello.fmx only calls @print_kv inside main(), which --lib omits;
        # verify a library with @print_kv in an exported function emits <stdio.h> + helpers
        # and compiles cleanly under -Werror while still omitting main().
        hello_lib_prefix = self.work / "hello_print_kv_lib"
        subprocess.run(
            [str(self.stage1), "emit", "--lib", str(hello_src), str(hello_lib_prefix)],
            cwd=ROOT,
            check=True,
        )
        hello_lib_c_text = (self.work / "hello_print_kv_lib.c").read_text(encoding="utf-8")
        self.assertNotIn("int main(", hello_lib_c_text)
        self.assertNotIn("#include <stdio.h>", hello_lib_c_text)

        lib_src = self.work / "print_kv_lib_mod.fmx"
        lib_src.write_text(
            """\
module print_kv_lib_mod;

export "C" fn log_values(a: i64, b: bool, s: str) -> i64 using (IO) {
    @print_kv("a", a);
    @print_kv("b", b);
    @print_kv("s", s);
    return a;
}

fn main() -> i32 using (IO) {
    @print_kv("main_only", 999);
    return 0;
}
""",
            encoding="utf-8",
        )
        lib_prefix = self.work / "print_kv_lib"
        subprocess.run(
            [str(self.stage1), "emit", "--lib", str(lib_src), str(lib_prefix)],
            cwd=ROOT,
            check=True,
        )
        lib_c = self.work / "print_kv_lib.c"
        lib_c_text = lib_c.read_text(encoding="utf-8")
        self.assertNotIn("int main(", lib_c_text)
        self.assertIn("#include <stdio.h>", lib_c_text)
        self.assertIsNone(raw_print_kv_re.search(lib_c_text), "leaked raw print_kv() in --lib C output")
        for helper in helper_names:
            self.assertIn(helper, lib_c_text)
        subprocess.run(
            [CC, "-std=c23", "-Wall", "-Wextra", "-Werror", "-c", str(lib_c), "-o", str(self.work / "print_kv_lib.o")],
            cwd=ROOT,
            check=True,
        )


    def test_c89_c99_print_typed_dispatch_and_pedantic_compile(self) -> None:
        prog_src = self.work / "c89_c99_sort_print.fmx"
        prog_src.write_text(
            """\
module c89_c99_sort_print;

fn main() -> i32 using (IO) {
    var scores: [i64; 6] = [42, 7, 19, 3, 99, 12];
    var i: i64 = 0;
    while i < 6 {
        var j: i64 = i + 1;
        while j < 6 {
            if scores[j] < scores[i] {
                let tmp: i64 = scores[i];
                scores[i] = scores[j];
                scores[j] = tmp;
            }
            j += 1;
        }
        i += 1;
    }
    var k: i64 = 0;
    while k < 6 {
        @print(scores[k]);
        k += 1;
    }
    let neg: i64 = -42;
    let zero: i64 = 0;
    let big_u: u64 = 18446744073709551615;
    let sz: usize = 128;
    let f_val: f64 = 3.5;
    let f32_val: f32 = 1.25;
    let flag_t: bool = true;
    let flag_f: bool = false;
    let label: str = "sorted";

    @print(neg);
    @print(zero);
    @print(big_u);
    @print(sz);
    @print(f_val);
    @print(f32_val);
    @print(flag_t);
    @print(flag_f);
    @print(scores[0] < scores[5]);
    @print(label);
    @print("done");
    @print_kv("sum", scores[0] + scores[5]);
    @print_kv("big_u", big_u);
    @print_kv("f_val", f_val);
    @print_kv("flag", flag_t);
    @print_kv("label", label);
    return 0;
}
""",
            encoding="utf-8",
        )

        expected_lines = [
            "3",
            "7",
            "12",
            "19",
            "42",
            "99",
            "-42",
            "0",
            "18446744073709551615",
            "128",
            "3.5",
            "1.25",
            "true",
            "false",
            "true",
            "sorted",
            "done",
            "sum = 102",
            "big_u = 18446744073709551615",
            "f_val = 3.5",
            "flag = true",
            "label = sorted",
        ]

        for c_std in ("c89", "c99"):
            out_c = self.work / f"sort_print_{c_std}.c"
            out_bin = self.work / f"sort_print_{c_std}_bin"
            subprocess.run(
                [str(self.stage1), "emit", f"--c-std={c_std}", str(prog_src), str(out_c)],
                cwd=ROOT,
                check=True,
            )
            emitted = out_c.read_text(encoding="utf-8")
            self.assertNotIn("_Generic", emitted, f"C11 _Generic leaked in --c-std={c_std}")
            for call_tok in (
                "__fmx_print_v_i64(",
                "__fmx_print_v_u64(",
                "__fmx_print_v_f64(",
                "__fmx_print_v_bool(",
                "__fmx_print_v_str(",
                "__fmx_print_kv_i64(",
                "__fmx_print_kv_u64(",
                "__fmx_print_kv_f64(",
                "__fmx_print_kv_bool(",
                "__fmx_print_kv_str(",
            ):
                self.assertIn(call_tok, emitted, f"Missing typed print dispatch {call_tok} in --c-std={c_std}")

            if c_std == "c89":
                self.assertNotIn("long long", emitted, "C99 'long long' leaked in --c-std=c89")
                self.assertNotIn("%lld", emitted, "C99 '%lld' leaked in --c-std=c89")
                self.assertNotIn("%llu", emitted, "C99 '%llu' leaked in --c-std=c89")
                self.assertIn("__fmx_print_v_bool(int v)", emitted)
                self.assertIn("__fmx_print_kv_bool(const char *k, int v)", emitted)

            subprocess.run(
                [CC, f"-std={c_std}", "-pedantic", "-Wall", "-Wextra", "-Werror", str(out_c), "-o", str(out_bin)],
                cwd=ROOT,
                check=True,
            )
            run_res = subprocess.run([str(out_bin)], capture_output=True, text=True, check=True)
            self.assertEqual(run_res.stdout.strip().splitlines(), expected_lines)

            if c_std == "c89":
                # Also verify the non-LP64 strict ISO C89 64-bit formatting fallback
                nolp64_bin = self.work / "sort_print_c89_nolp64_bin"
                subprocess.run(
                    [
                        CC,
                        "-std=c89",
                        "-pedantic",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        "-U__LP64__",
                        "-U_LP64",
                        str(out_c),
                        "-o",
                        str(nolp64_bin),
                    ],
                    cwd=ROOT,
                    check=True,
                )
                nolp64_res = subprocess.run([str(nolp64_bin)], capture_output=True, text=True, check=True)
                self.assertEqual(nolp64_res.stdout.strip().splitlines(), expected_lines)


if __name__ == "__main__":
    unittest.main()
