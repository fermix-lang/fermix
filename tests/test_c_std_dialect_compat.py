"""Contract tests verifying C11/C99/C23 dialect portability and print helper formatting."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GCC16 = Path("/home/spark/tools/gcc16/bin/gcc")
CLANG = Path("/home/spark/tools/bin/clang")
FERMIX1 = Path("/home/spark/tools/bin/fermix1")

_COMMENT_OR_STR_RE = re.compile(
    r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'",
    re.DOTALL,
)


def _strip_comments_and_strings(c_source: str) -> str:
    return _COMMENT_OR_STR_RE.sub(" ", c_source)


def _strip_pp_lines(c_source: str) -> str:
    return "\n".join(
        line for line in c_source.splitlines() if not line.lstrip().startswith("#")
    )


def _resolve_gcc() -> str:
    if GCC16.is_file():
        return str(GCC16)
    return shutil.which("gcc") or os.environ.get("CC", "gcc")


def _resolve_clang() -> str | None:
    if CLANG.is_file():
        return str(CLANG)
    return shutil.which("clang")


def _resolve_stage1() -> Path:
    env_bin = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    if FERMIX1.is_file():
        return FERMIX1
    raise RuntimeError("No Stage-1/Stage-2 Fermix binary found")


class CStdDialectCompatTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="fmx_c_dialect_")
        self.work = Path(self._tmp.name)
        self.stage1 = _resolve_stage1()
        self.gcc = _resolve_gcc()
        self.clang = _resolve_clang()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _emit(self, name: str, c_std: str, source: str) -> tuple[Path, str]:
        src_path = self.work / f"{name}_{c_std}.fmx"
        out_c = self.work / f"{name}_{c_std}.c"
        src_path.write_text(source, encoding="utf-8")
        proc = subprocess.run(
            [str(self.stage1), "emit", f"--c-std={c_std}", str(src_path), str(out_c)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"{name} ({c_std}) emit failed:\n{proc.stderr}")
        return out_c, out_c.read_text(encoding="utf-8")

    def _compile_and_run(
        self,
        compiler: str,
        label: str,
        c_std: str,
        out_c: Path,
        c_text: str,
    ) -> subprocess.CompletedProcess[str]:
        exe = self.work / f"{out_c.stem}_{label}"
        cmd = [compiler, "-pipe", f"-std={c_std}", "-O1", str(out_c), "-o", str(exe)]
        comp = subprocess.run(cmd, cwd=self.work, capture_output=True, text=True, check=False)
        self.assertEqual(
            comp.returncode,
            0,
            f"{out_c.name} failed {label} -std={c_std}:\n{comp.stderr}\n--- C ---\n{c_text}",
        )
        return subprocess.run([str(exe)], cwd=self.work, capture_output=True, text=True, check=False)

    def _assert_no_bare_auto_or_typeof(self, c_text: str, label: str) -> None:
        body = _strip_comments_and_strings(_strip_pp_lines(c_text))
        self.assertIsNone(
            re.search(r"\bauto\b", body),
            f"{label}: bare `auto` leaked outside preprocessor guard",
        )
        self.assertIsNone(
            re.search(r"\btypeof\s*\(", body),
            f"{label}: bare `typeof(` leaked outside FMX_TYPEOF macro",
        )
        self.assertIsNone(
            re.search(r"\b__typeof__\b", body),
            f"{label}: bare `__typeof__` leaked outside FMX_TYPEOF macro",
        )

    def test_representative_features_across_c11_c99_c23_gcc_and_clang(self) -> None:
        source = (
            "enum Op {\n"
            "    Add,\n"
            "    Mul,\n"
            "}\n\n"
            "fn bump(inout c: i64, v: i64) -> i64 {\n"
            "    c += 1;\n"
            "    return v;\n"
            "}\n\n"
            "fn compute_pair(a: i64, b: i64) -> (i64, i64) {\n"
            "    return (a + b, a * b);\n"
            "}\n\n"
            "fn apply_op(op: Op, x: i64, y: i64) -> i64 {\n"
            "    let res: i64 = match op {\n"
            "        Op.Add => x + y,\n"
            "        Op.Mul => x * y,\n"
            "    };\n"
            "    return res;\n"
            "}\n\n"
            "fn main() -> i32 using (IO) {\n"
            "    var calls: i64 = 0;\n"
            "    let in_range: bool = 0 < bump(inout calls, 5) < 10;\n"
            "    var arr: [i64; 4] = [3; 4];\n"
            "    var acc: i64 = 0;\n"
            "    for i in 0..4 {\n"
            "        acc += arr[i];\n"
            "    }\n"
            "    let (s, p) = compute_pair(4, 5);\n"
            "    let m = apply_op(Op.Mul, 3, 7);\n"
            '    @print_kv("calls", calls);\n'
            '    @print_kv("acc", acc);\n'
            '    @print_kv("s", s);\n'
            '    @print_kv("p", p);\n'
            '    @print_kv("m", m);\n'
            "    if in_range && calls == 1 && acc == 12 && s == 9 && p == 20 && m == 21 {\n"
            "        return 0;\n"
            "    }\n"
            "    return 1;\n"
            "}\n"
        )
        for c_std in ("c11", "c99", "c23"):
            with self.subTest(c_std=c_std):
                out_c, c_text = self._emit("dialect_suite", c_std, source)
                if c_std == "c23":
                    body = _strip_comments_and_strings(_strip_pp_lines(c_text))
                    self.assertIn("auto __fmx_rep_v = ", body)
                    self.assertIn("auto s = ", body)
                    self.assertIn("typeof(", body)
                    self.assertNotIn("FMX_AUTO", body)
                    self.assertNotIn("FMX_TYPEOF", body)
                else:
                    self._assert_no_bare_auto_or_typeof(c_text, f"dialect_suite/{c_std}")
                    self.assertIn("FMX_AUTO", c_text)
                    self.assertIn("FMX_TYPEOF(", c_text)
                self.assertIn(
                    "FMX_MAYBE_UNUSED static FMX_INLINE void __fmx_print_kv_i64(const char *k, int64_t v) {\n    printf(",
                    c_text,
                    "emit_print_helpers should format helper bodies across indented lines",
                )
                run_gcc = self._compile_and_run(self.gcc, "gcc", c_std, out_c, c_text)
                self.assertEqual(run_gcc.returncode, 0, run_gcc.stderr + run_gcc.stdout)
                self.assertIn("calls = 1", run_gcc.stdout)
                self.assertIn("acc = 12", run_gcc.stdout)
                self.assertIn("m = 21", run_gcc.stdout)

                if self.clang and c_std in ("c11", "c23"):
                    run_clang = self._compile_and_run(self.clang, "clang", c_std, out_c, c_text)
                    self.assertEqual(run_clang.returncode, 0, run_clang.stderr + run_clang.stdout)
                    self.assertIn("m = 21", run_clang.stdout)

    def test_extern_fn_ptr_typeof_with_commas_across_dialects(self) -> None:
        source = (
            "fn add2(a: i64, b: i64) -> i64 {\n"
            "    return a + b;\n"
            "}\n\n"
            "fn invoke_cb(cb: extern \"C\" fn(i64, i64) -> i64, x: i64, y: i64) -> i64 {\n"
            "    return cb(x, y);\n"
            "}\n\n"
            "fn main() -> i32 using (IO) {\n"
            "    let r: i64 = invoke_cb(add2, 19, 23);\n"
            '    @print_kv("r", r);\n'
            "    if r == 42 {\n"
            "        return 0;\n"
            "    }\n"
            "    return 1;\n"
            "}\n"
        )
        for c_std in ("c11", "c99", "c23"):
            with self.subTest(c_std=c_std):
                out_c, c_text = self._emit("extern_fn_ptr", c_std, source)
                self._assert_no_bare_auto_or_typeof(c_text, f"extern_fn_ptr/{c_std}")
                self.assertIn("FMX_TYPEOF(", c_text)
                self.assertIn("#define FMX_TYPEOF", c_text)

                run_gcc = self._compile_and_run(self.gcc, "gcc", c_std, out_c, c_text)
                self.assertEqual(run_gcc.returncode, 0, run_gcc.stderr + run_gcc.stdout)
                self.assertIn("r = 42", run_gcc.stdout)

                if self.clang and c_std in ("c11", "c23"):
                    run_clang = self._compile_and_run(self.clang, "clang", c_std, out_c, c_text)
                    self.assertEqual(run_clang.returncode, 0, run_clang.stderr + run_clang.stdout)
                    self.assertIn("r = 42", run_clang.stdout)

    def test_c23_generic_print_macros_formatted_multiline(self) -> None:
        source = (
            "fn main() -> i32 using (IO) {\n"
            '    @print_kv("v", 7);\n'
            "    return 0;\n"
            "}\n"
        )
        _, c_text = self._emit("print_fmt", "c23", source)
        self.assertIn("#define FMX_PRINT_KV(k, v) _Generic((v), \\\n    double:", c_text)
        self.assertIn("#define FMX_PRINT(v) _Generic((v), \\\n    double:", c_text)


if __name__ == "__main__":
    unittest.main()
