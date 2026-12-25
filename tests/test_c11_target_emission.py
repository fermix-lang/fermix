"""Contract tests for the ISO C11 (`--c-std=c11`) output target across CLI and codegen."""

from __future__ import annotations

import json
import os
import re
import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import EXE_SUFFIX, Stage1TestCase, find_cc, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import EXE_SUFFIX, Stage1TestCase, find_cc, run_cmd

_COMMENT_OR_STR_RE = re.compile(
    r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'",
    re.DOTALL,
)


def _strip_comments_and_strings(c_source: str) -> str:
    """Replace C comments and string/char literals with spaces for syntax assertions."""
    return _COMMENT_OR_STR_RE.sub(" ", c_source)


def _strip_c23_pp_branches(c_source: str) -> str:
    """Drop inactive `#if ... >= 202311L` preprocessor branches for header checks."""
    out: list[str] = []
    skip_until_elif_or_else = False
    for line in c_source.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("#if") and "202311L" in stripped:
            skip_until_elif_or_else = True
            continue
        if skip_until_elif_or_else and stripped.startswith(("#elif", "#else", "#endif")):
            skip_until_elif_or_else = False
        if not skip_until_elif_or_else:
            out.append(line)
    return "".join(out)


def _assert_no_c23_only_syntax(
    testcase: unittest.TestCase,
    c_source: str,
    label: str,
    *,
    allow_c23_pp_branch: bool = False,
) -> None:
    """Ensure emitted C11 source avoids C23-only syntax outside comments and strings."""
    source = _strip_c23_pp_branches(c_source) if allow_c23_pp_branch else c_source
    code = _strip_comments_and_strings(source)
    testcase.assertIsNone(
        re.search(r"=\s*\{\s*\}", code),
        f"{label}: C23 empty initializer '= {{}}' leaked into C11 output",
    )
    for kw in ("nullptr", "constexpr", "typeof", "typeof_unqual"):
        testcase.assertIsNone(
            re.search(rf"\b{kw}\b", code),
            f"{label}: C23 keyword '{kw}' leaked into C11 output",
        )
    for attr in ("[[maybe_unused]]", "[[noreturn]]"):
        testcase.assertNotIn(
            attr,
            code,
            f"{label}: C23 attribute '{attr}' leaked into C11 output",
        )
    testcase.assertIsNone(
        re.search(r"\b0[bB][01]+\b", code),
        f"{label}: C23 binary literal leaked into C11 output",
    )


class C11TargetEmissionTests(Stage1TestCase):
    work_prefix = "fermix_c11_target_"

    def _compile_c11(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        cc = find_cc()
        cmd = [cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Wpedantic", "-Werror", *args]
        return run_cmd(cmd, cwd=self.work, check=check)

    def test_cli_help_and_capabilities_advertise_c11(self) -> None:
        caps_proc = run_cmd([str(self.stage1), "capabilities", "--format=json"])
        self.assertEqual(caps_proc.returncode, 0, caps_proc.stderr)
        caps = json.loads(caps_proc.stdout)
        self.assertEqual(caps.get("c_standards"), ["c23", "c11", "c99", "c89"])

        for subcmd in ("emit", "build", "export-h"):
            with self.subTest(subcmd=subcmd):
                proc = run_cmd([str(self.stage1), subcmd, "--help"])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("c23|c11|c99|c89", proc.stdout)
                self.assertIn("(default: c23)", proc.stdout)

        ghelp = run_cmd([str(self.stage1), "--help"])
        self.assertEqual(ghelp.returncode, 0, ghelp.stderr)
        self.assertIn("C23/C11/C99/C89", ghelp.stdout)

    def test_hosted_emit_build_and_execute_strict_c11(self) -> None:
        src = self.work / "hosted_c11.fmx"
        src.write_text(
            "struct Pair {\n"
            "    a: i64,\n"
            "    b: i64,\n"
            "}\n\n"
            "fn sum_arr(inout xs: [i64; 4]) -> i64 {\n"
            "    xs[0] += 10;\n"
            "    xs[1] += 20;\n"
            "    var total: i64 = 0;\n"
            "    for i in 0..4 {\n"
            "        total += xs[i];\n"
            "    }\n"
            "    return total;\n"
            "}\n\n"
            "fn main() -> i32 using (IO) {\n"
            "    var p: Pair = Pair.{ a: 0, b: 0 };\n"
            "    var arr: [i64; 4] = [0; 4];\n"
            "    p.a = sum_arr(inout arr);\n"
            "    p.b = 12;\n"
            '    @print_kv("sum", p.a + p.b);\n'
            "    if p.a + p.b == 42 {\n"
            "        return 0;\n"
            "    }\n"
            "    return 1;\n"
            "}\n",
            encoding="utf-8",
        )

        out_c = self.work / "hosted_c11.c"
        emit_proc = run_cmd([str(self.stage1), "emit", "--c-std=c11", str(src), str(out_c)])
        self.assertEqual(emit_proc.returncode, 0, emit_proc.stderr)
        c_text = out_c.read_text(encoding="utf-8")

        _assert_no_c23_only_syntax(self, c_text, "hosted emit --c-std=c11")
        self.assertIn("#include <stdatomic.h>", c_text)
        self.assertIn("!defined(__STDC_NO_ATOMICS__)", c_text)
        self.assertIn("__fmx_print_kv_i64(", c_text)
        self.assertNotIn("_Generic", c_text)

        # Space-separated uppercase flag produces identical output
        out_c_alt = self.work / "hosted_c11_alt.c"
        emit_alt = run_cmd([str(self.stage1), "emit", "--c-std", "C11", str(src), str(out_c_alt)])
        self.assertEqual(emit_alt.returncode, 0, emit_alt.stderr)
        self.assertEqual(out_c_alt.read_text(encoding="utf-8"), c_text)

        exe = self.work / f"hosted_c11{EXE_SUFFIX}"
        comp = self._compile_c11([str(out_c), "-o", str(exe)], check=False)
        self.assertEqual(comp.returncode, 0, f"clang/gcc -std=c11 failed:\n{comp.stderr}")
        run_exe = run_cmd([str(exe)])
        self.assertEqual(run_exe.returncode, 0, run_exe.stderr)
        self.assertIn("sum = 42", run_exe.stdout)

        # `fermix build --emit-c --c-std=c11` emits identical C11 source on all platforms
        build_c = self.work / "hosted_build_c11.c"
        build_emit_proc = run_cmd(
            [str(self.stage1), "build", "--emit-c", "--c-std=c11", str(src), "-o", str(build_c)]
        )
        self.assertEqual(build_emit_proc.returncode, 0, f"{build_emit_proc.stdout}\n{build_emit_proc.stderr}")
        self.assertEqual(build_c.read_text(encoding="utf-8"), c_text)

        # End-to-end `fermix build --c-std=c11 --no-cache` (POSIX shell quoting in cli.fmx)
        if os.name != "nt":
            cc = find_cc()
            env = os.environ.copy()
            env["CC"] = cc
            build_exe = self.work / f"hosted_build_c11{EXE_SUFFIX}"
            build_proc = run_cmd(
                [str(self.stage1), "build", "--c-std=c11", "--no-cache", str(src), "-o", str(build_exe)],
                env=env,
            )
            self.assertEqual(build_proc.returncode, 0, f"{build_proc.stdout}\n{build_proc.stderr}")
            run_built = run_cmd([str(build_exe)])
            self.assertEqual(run_built.returncode, 0, run_built.stderr)
            self.assertIn("sum = 42", run_built.stdout)

    def test_freestanding_emit_strict_c11_object(self) -> None:
        src = self.work / "fs_c11.fmx"
        src.write_text(
            "fn make_adder() -> sink fn(i64) -> i64 {\n"
            "    return sink fn(x: i64) -> i64 => x + 7;\n"
            "}\n\n"
            "export \"C\" fn fs_entry(n: i64) -> i64 {\n"
            "    var buf: [i64; 4] = [0; 4];\n"
            "    var acc: i64 = n;\n"
            "    loop(max = 4) {\n"
            "        acc += buf[0];\n"
            "        break;\n"
            "    }\n"
            "    return acc;\n"
            "}\n",
            encoding="utf-8",
        )
        out_c = self.work / "fs_c11.c"
        emit_proc = run_cmd(
            [str(self.stage1), "emit", "--profile=freestanding", "--c-std=c11", str(src), str(out_c)]
        )
        self.assertEqual(emit_proc.returncode, 0, emit_proc.stderr)
        c_text = out_c.read_text(encoding="utf-8")

        _assert_no_c23_only_syntax(self, c_text, "freestanding --c-std=c11")
        self.assertNotIn("#include <stdio.h>", c_text)
        self.assertNotIn("#include <stdlib.h>", c_text)
        self.assertNotIn("#include <string.h>", c_text)
        self.assertNotIn("#include <stdatomic.h>", c_text)
        self.assertIn("_Static_assert(", c_text)
        self.assertIn("_Alignof(", c_text)
        self.assertIn("{0}", c_text)

        cc = find_cc()
        inc_proc = run_cmd([cc, "-print-file-name=include"])
        extra = ["-nostdinc", f"-I{inc_proc.stdout.strip()}"] if inc_proc.returncode == 0 else []
        out_o = self.work / "fs_c11.o"
        comp = self._compile_c11(["-ffreestanding", *extra, "-c", str(out_c), "-o", str(out_o)], check=False)
        self.assertEqual(comp.returncode, 0, f"freestanding -std=c11 failed:\n{comp.stderr}")

    def test_lib_export_and_c11_caller_interop(self) -> None:
        fixture = Path("examples/resilient_export.fmx").resolve()
        prefix = "resilient_c11"
        emit_proc = run_cmd(
            [str(self.stage1), "emit", "--lib", "--c-std=c11", str(fixture), prefix],
            cwd=self.work,
        )
        self.assertEqual(emit_proc.returncode, 0, emit_proc.stderr)
        lib_c = self.work / "resilient_c11.c"
        lib_h = self.work / "resilient_c11.h"
        self.assertTrue(lib_c.is_file())
        self.assertTrue(lib_h.is_file())

        c_text = lib_c.read_text(encoding="utf-8")
        h_text = lib_h.read_text(encoding="utf-8")
        _assert_no_c23_only_syntax(self, c_text, "lib .c --c-std=c11")
        _assert_no_c23_only_syntax(self, h_text, "lib .h --c-std=c11", allow_c23_pp_branch=True)
        self.assertIn("_Static_assert(", h_text)
        self.assertIn("_Alignof(", h_text)

        exp_h = self.work / "resilient_export_h_c11.h"
        exp_proc = run_cmd(
            [str(self.stage1), "export-h", "--c-std=c11", str(fixture), "-o", str(exp_h)]
        )
        self.assertEqual(exp_proc.returncode, 0, exp_proc.stderr)
        self.assertEqual(exp_h.read_text(encoding="utf-8"), h_text)

        caller = self.work / "caller_c11.c"
        caller.write_text(
            '#include "resilient_c11.h"\n'
            "int main(void) {\n"
            "    Money a = { 150, 840 };\n"
            "    Money b = { 275, 840 };\n"
            "    Money s = money_add(a, b);\n"
            "    return (s.cents == 425 && s.currency_code == 840) ? 0 : 1;\n"
            "}\n",
            encoding="utf-8",
        )
        exe = self.work / f"caller_c11{EXE_SUFFIX}"
        comp = self._compile_c11(
            [f"-I{self.work}", str(lib_c), str(caller), "-o", str(exe)],
            check=False,
        )
        self.assertEqual(comp.returncode, 0, f"lib C11 interop compile failed:\n{comp.stderr}")
        run_exe = run_cmd([str(exe)])
        self.assertEqual(run_exe.returncode, 0, run_exe.stderr)

    def test_other_standards_remain_functional(self) -> None:
        src = self.work / "compat.fmx"
        src.write_text(
            "fn main() -> i32 {\n"
            "    var x: [i64; 2] = [0; 2];\n"
            "    return (x[0] + x[1]) as i32;\n"
            "}\n",
            encoding="utf-8",
        )
        out_default = self.work / "compat_default.c"
        out_c23 = self.work / "compat_c23.c"
        out_c99 = self.work / "compat_c99.c"
        out_c89 = self.work / "compat_c89.c"

        for label, args in (
            ("default", ["emit", str(src), str(out_default)]),
            ("c23", ["emit", "--c-std=c23", str(src), str(out_c23)]),
            ("c99", ["emit", "--c-std=c99", str(src), str(out_c99)]),
            ("c89", ["emit", "--c-std=c89", str(src), str(out_c89)]),
        ):
            with self.subTest(std=label):
                proc = run_cmd([str(self.stage1), *args])
                self.assertEqual(proc.returncode, 0, proc.stderr)

        self.assertEqual(
            out_default.read_text(encoding="utf-8"),
            out_c23.read_text(encoding="utf-8"),
        )
        self.assertIn("{}", out_c23.read_text(encoding="utf-8"))
        self.assertIn("{0}", out_c99.read_text(encoding="utf-8"))
        self.assertIn("{0}", out_c89.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
