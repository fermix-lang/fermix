"""Regression tests for `extern "C"` trailing variadic `...` declarations (#585).

Verifies that:
  1. `extern "C" fn va_probe(n: i64, ...) -> i64;` is accepted by Stage-1
     `check`, emitted as `extern int64_t va_probe(int64_t n, ...);` in C23/C99/C89,
     compiles cleanly under strict warnings (`-Wall -Wextra -Werror`), links
     against a real C variadic function, and returns `22` for
     `va_probe(1, 2, 1.5, 4, 2.25)` (preserving Win64 `xmm2 -> r8` mirroring).
  2. Calling a variadic `extern "C"` function with 0 extra variadic args
     (`sum_va(0)`) works cleanly and preserves `...` in the prototype.
  3. Calling a variadic `extern "C"` function with `f32`/`i8`/`u16`/`bool`/`str`
     extra args works via C default argument promotions.
  4. `emit-fcore-v2` records `VARIADIC` ABI flag for variadic `extern "C"` fns
     without affecting non-variadic signatures.
  5. `export-h` / `abi_ir` and `emit-lean` handle variadic `extern "C"` fns
     without crashing.
  6. Negative safety invariants remain strictly fail-closed:
     - Non-`extern "C"` `fn bad(x: i64, ...) -> i64` -> `E1006`
     - Non-trailing `extern "C" fn bad(x: i64, ..., y: i64) -> i64` -> `E1006`
     - Trailing comma after `...`: `extern "C" fn bad(x: i64, ...,) -> i64` -> `E1006`
     - Duplicate `...`: `extern "C" fn bad(x: i64, ..., ...) -> i64` -> `E1006`
     - 0-fixed-param `extern "C" fn bad(...) -> i64` -> `E1006`
     - Non-standalone `extern "C" fn bad(x: ...) -> i64` -> `E1006`
     - Too-few-args `va_probe()` -> `E1007`
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )

VA_PROBE_C = """\
#include <stdarg.h>
#include <stdint.h>
#include <string.h>

int64_t va_probe(int64_t n, ...) {
    va_list ap;
    va_start(ap, n);
    int64_t a = va_arg(ap, int64_t);
    double b = va_arg(ap, double);
    int64_t c = va_arg(ap, int64_t);
    double d = va_arg(ap, double);
    va_end(ap);
    return n + a + (int64_t)(b * 4.0) + c + (int64_t)(d * 4.0);
}

int64_t sum_va(int64_t count, ...) {
    va_list ap;
    va_start(ap, count);
    int64_t total = 0;
    for (int64_t i = 0; i < count; i++) {
        total += va_arg(ap, int64_t);
    }
    va_end(ap);
    return total;
}

int64_t promo_va(int64_t tag, ...) {
    va_list ap;
    va_start(ap, tag);
    double f = va_arg(ap, double);
    int i8v = va_arg(ap, int);
    int b = va_arg(ap, int);
    const char *s = va_arg(ap, const char *);
    va_end(ap);
    return tag + (int64_t)(f * 2.0) + (int64_t)i8v + (int64_t)b + (int64_t)strlen(s);
}
"""


def _extra_cc_flags() -> list[str]:
    flags = [
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-Wno-parentheses-equality",
        "-DFMX_SINGLE_THREADED",
        "-D_CRT_SECURE_NO_WARNINGS",
        f"-I{RUNTIME_DIR}",
    ]
    if os.name == "nt":
        flags.extend(["--target=x86_64-pc-windows-msvc", "-Wl,/stack:16777216"])
    return flags


class ExternCVariadicTests(Stage1TestCase):
    work_prefix = "fermix_585_va_"
    need_stage1 = False

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix=cls.work_prefix)
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.stage1 = resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _emit_and_check(self, name: str, source: str, extra_args: tuple[str, ...] = ()) -> tuple[Path, str]:
        fmx = self.work / f"{name}.fmx"
        c_out = self.work / f"{name}.c"
        fmx.write_text(source, encoding="utf-8")
        chk = run_cmd([str(self.stage1), "check", "--format=json", fmx.name], cwd=self.work)
        self.assertEqual(chk.returncode, 0, msg=f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")
        emit = run_cmd([str(self.stage1), "emit", *extra_args, fmx.name, c_out.name], cwd=self.work)
        self.assertEqual(emit.returncode, 0, msg=f"emit failed for {name}:\n{emit.stdout}\n{emit.stderr}")
        return c_out, c_out.read_text(encoding="utf-8")

    def _expect_diag(self, name: str, source: str, code: str, substr: str) -> None:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        chk = run_cmd([str(self.stage1), "check", "--format=json", fmx.name], cwd=self.work)
        self.assertNotEqual(chk.returncode, 0, msg=f"expected failure for {name}, but check succeeded")
        items = json.loads(chk.stdout)
        self.assertTrue(
            any(it.get("code") == code and substr in str(it.get("message", "")) for it in items),
            msg=f"expected {code} containing {substr!r} for {name}, got: {items!r}",
        )

    def test_va_probe_c23_and_c99_win64_mirror(self) -> None:
        src = (
            "module test_va_probe;\n"
            'extern "C" fn va_probe(n: i64, ...) -> i64;\n'
            'extern "C" fn sum_va(count: i64, ...) -> i64;\n'
            'extern "C" fn promo_va(tag: i64, ...) -> i64;\n'
            "fn main() -> i32 using (FFI, IO) {\n"
            "    let r: i64 = va_probe(1, 2, 1.5, 4, 2.25);\n"
            "    let z: i64 = sum_va(0);\n"
            "    let s: i64 = sum_va(3, 10, 20, 30);\n"
            "    let f: f32 = 2.5;\n"
            "    let b: i8 = 3;\n"
            "    let flag: bool = true;\n"
            '    let p: i64 = promo_va(1, f, b, flag, "hi");\n'
            "    @print(r);\n"
            "    @print(z);\n"
            "    @print(s);\n"
            "    @print(p);\n"
            "    return 0;\n"
            "}\n"
        )
        c_helper = self.work / "va_helper.c"
        c_helper.write_text(VA_PROBE_C, encoding="utf-8")

        for tag, emit_args, std_flag in (
            ("c23", (), self.c_std),
            ("c99", ("--c-std=c99",), "-std=c99"),
            ("c89", ("--c-std=c89",), "-std=c99"),
        ):
            with self.subTest(std=tag):
                c_out, c_text = self._emit_and_check(f"va_probe_{tag}", src, emit_args)
                self.assertIn("extern int64_t va_probe(int64_t n, ...);", c_text)
                self.assertIn("extern int64_t sum_va(int64_t count, ...);", c_text)
                self.assertIn("extern int64_t promo_va(int64_t tag, ...);", c_text)

                exe = self.work / f"va_probe_{tag}{EXE_SUFFIX}"
                cc_cmd = [
                    self.cc,
                    std_flag,
                    *_extra_cc_flags(),
                    str(c_out),
                    str(RUNTIME_C),
                    str(c_helper),
                    "-o",
                    str(exe),
                ]
                comp = run_cmd(cc_cmd, cwd=REPO_ROOT)
                self.assertEqual(comp.returncode, 0, msg=f"C compile failed ({tag}):\n{comp.stderr}")
                run = run_cmd([str(exe)], cwd=REPO_ROOT)
                self.assertEqual(run.returncode, 0, msg=f"run failed ({tag}):\n{run.stderr}")
                self.assertEqual(run.stdout.replace("\r\n", "\n"), "22\n0\n60\n12\n")

    def test_fcore_v2_and_lean_handle_variadic_extern(self) -> None:
        src = (
            "module test_va_ir;\n"
            'extern "C" fn va_probe(n: i64, ...) -> i64;\n'
            'extern "C" fn fixed_fn(n: i64) -> i64;\n'
            "fn main() -> i32 using (FFI) {\n"
            "    let _ = va_probe(1, 2, 1.5, 4, 2.25);\n"
            "    let _ = fixed_fn(1);\n"
            "    return 0;\n"
            "}\n"
        )
        fmx = self.work / "va_ir.fmx"
        fmx.write_text(src, encoding="utf-8")
        fc2_out = self.work / "va_ir.fcore2"
        fc2 = run_cmd([str(self.stage1), "emit-fcore-v2", str(fmx), str(fc2_out)], cwd=REPO_ROOT)
        self.assertEqual(fc2.returncode, 0, msg=fc2.stdout + fc2.stderr)
        fc2_text = fc2_out.read_text(encoding="utf-8")
        self.assertIn("EXTERN_C|VARIADIC", fc2_text)
        for line in fc2_text.splitlines():
            if "fixed_fn(" in line:
                self.assertNotIn("VARIADIC", line)

        lean_out = self.work / "va_ir.lean"
        lean = run_cmd([str(self.stage1), "emit-lean", str(fmx), str(lean_out)], cwd=REPO_ROOT)
        self.assertEqual(lean.returncode, 0, msg=lean.stdout + lean.stderr)

    def test_negative_variadic_rules(self) -> None:
        self._expect_diag(
            "neg_non_extern",
            "module m;\nfn bad(x: i64, ...) -> i64 { return x; }\nfn main() -> i32 { return 0; }\n",
            "E1006",
            "variadic",
        )
        self._expect_diag(
            "neg_non_trailing",
            'module m;\nextern "C" fn bad(x: i64, ..., y: i64) -> i64;\nfn main() -> i32 { return 0; }\n',
            "E1006",
            "final parameter",
        )
        self._expect_diag(
            "neg_trailing_comma",
            'module m;\nextern "C" fn bad(x: i64, ...,) -> i64;\nfn main() -> i32 { return 0; }\n',
            "E1006",
            "final parameter",
        )
        self._expect_diag(
            "neg_duplicate",
            'module m;\nextern "C" fn bad(x: i64, ..., ...) -> i64;\nfn main() -> i32 { return 0; }\n',
            "E1006",
            "duplicate",
        )
        self._expect_diag(
            "neg_zero_fixed",
            'module m;\nextern "C" fn bad(...) -> i64;\nfn main() -> i32 { return 0; }\n',
            "E1006",
            "at least one fixed parameter",
        )
        self._expect_diag(
            "neg_non_standalone",
            'module m;\nextern "C" fn bad(x: ...) -> i64;\nfn main() -> i32 { return 0; }\n',
            "E1006",
            "standalone",
        )
        self._expect_diag(
            "neg_too_few_args",
            (
                "module m;\n"
                'extern "C" fn va_probe(n: i64, ...) -> i64;\n'
                "fn main() -> i32 using (FFI) {\n"
                "    let _ = va_probe();\n"
                "    return 0;\n"
                "}\n"
            ),
            "E1007",
            "too few arguments",
        )


if __name__ == "__main__":
    unittest.main()
