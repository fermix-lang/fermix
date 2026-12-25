"""Contract tests verifying --c-std=c11 emits strict ISO C11 without GNU __auto_type."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GCC16 = Path("/home/spark/tools/gcc16/bin/gcc")
FERMIX1 = Path("/home/spark/tools/bin/fermix1")
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
STAGE1_ENTRY = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
DEFAULT_STAGE1_BIN = Path("/tmp/wt_w2b_c11_iso/fermix_test")


def _resolve_cc() -> str:
    if GCC16.is_file():
        return str(GCC16)
    return os.environ.get("CC", "gcc")


def _resolve_stage1(work: Path) -> Path:
    env_bin = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    if DEFAULT_STAGE1_BIN.is_file():
        return DEFAULT_STAGE1_BIN
    out_c = work / "fermix_stage1.c"
    out_bin = work / "fermix_stage1"
    cc = _resolve_cc()
    emit_proc = subprocess.run(
        [str(FERMIX1), "emit", str(STAGE1_ENTRY), str(out_c)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if emit_proc.returncode != 0:
        raise RuntimeError(f"Failed to emit Stage-1 C:\n{emit_proc.stderr}")
    cc_proc = subprocess.run(
        [
            cc,
            "-std=c23",
            "-O2",
            "-pipe",
            f"-I{RUNTIME_DIR}",
            str(out_c),
            str(RUNTIME_C),
            "-o",
            str(out_bin),
            "-lm",
            "-pthread",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if cc_proc.returncode != 0:
        raise RuntimeError(f"Failed to build Stage-1 binary:\n{cc_proc.stderr}")
    return out_bin


class C11StrictIsoNoGnuAutoTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="fmx_c11_iso_")
        self.work = Path(self._tmp.name)
        self.stage1 = _resolve_stage1(self.work)
        self.cc = _resolve_cc()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _emit_compile_and_run_c11(self, name: str, source: str) -> tuple[str, subprocess.CompletedProcess[str]]:
        src_path = self.work / f"{name}.fmx"
        out_c = self.work / f"{name}.c"
        out_bin = self.work / name
        src_path.write_text(source, encoding="utf-8")

        emit_proc = subprocess.run(
            [str(self.stage1), "emit", "--c-std=c11", str(src_path), str(out_c)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(emit_proc.returncode, 0, f"{name} emit failed:\n{emit_proc.stderr}")
        c_code = out_c.read_text(encoding="utf-8")

        self.assertNotIn("__auto_type", c_code, f"{name}: GNU __auto_type leaked into C11 output")
        self.assertNotIn("__extension__", c_code, f"{name}: GNU __extension__ leaked into C11 output")
        self.assertNotIn("FMX_AUTO", c_code, f"{name}: FMX_AUTO macro leaked into C11 output")

        cc_proc = subprocess.run(
            [
                self.cc,
                "-std=c11",
                "-pedantic-errors",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-pipe",
                str(out_c),
                "-o",
                str(out_bin),
            ],
            cwd=self.work,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            cc_proc.returncode,
            0,
            f"{name}: strict ISO C11 compile failed:\n{cc_proc.stderr}\n--- emitted C ---\n{c_code}",
        )

        run_proc = subprocess.run(
            [str(out_bin)],
            cwd=self.work,
            capture_output=True,
            text=True,
            check=False,
        )
        return c_code, run_proc

    def test_anf_indexed_compound_assign_and_calls_strict_c11(self) -> None:
        source = (
            "fn bump(inout c: i64, delta: i64) -> i64 {\n"
            "    c += delta;\n"
            "    return c;\n"
            "}\n\n"
            "fn combine(a: i64, b: i64, c: i64) -> i64 {\n"
            "    return a * 100 + b * 10 + c;\n"
            "}\n\n"
            "fn main() -> i32 using (IO) {\n"
            "    var c: i64 = 0;\n"
            "    var xs: [i64; 4] = [1, 2, 3, 4];\n"
            "    xs[bump(inout c, 1)] += bump(inout c, 2) + bump(inout c, 1);\n"
            "    let r: i64 = combine(bump(inout c, 1), bump(inout c, 1), xs[1]);\n"
            '    @print_kv("c", c);\n'
            '    @print_kv("x1", xs[1]);\n'
            '    @print_kv("r", r);\n'
            "    if c == 6 && xs[1] == 9 && r == 569 {\n"
            "        return 0;\n"
            "    }\n"
            "    return 1;\n"
            "}\n"
        )
        c_code, run_proc = self._emit_compile_and_run_c11("anf_c11", source)
        self.assertEqual(run_proc.returncode, 0, f"stderr={run_proc.stderr}\nstdout={run_proc.stdout}")
        self.assertIn("c = 6", run_proc.stdout)
        self.assertIn("x1 = 9", run_proc.stdout)
        self.assertIn("r = 569", run_proc.stdout)
        self.assertIn("__fmx_lp_", c_code)

    def test_inferred_locals_structs_slices_loops_match_and_closures_strict_c11(self) -> None:
        source = (
            "struct Point {\n"
            "    x: i64,\n"
            "    y: i64,\n"
            "}\n\n"
            "enum Mode {\n"
            "    Add,\n"
            "    Sub,\n"
            "}\n\n"
            "fn apply_slice(in xs: [i64; 3], m: Mode) -> i64 {\n"
            "    var acc: i64 = 0;\n"
            "    for i in 0..3 {\n"
            "        match m {\n"
            "            Mode.Add => { acc += xs[i]; },\n"
            "            Mode.Sub => { acc -= xs[i]; },\n"
            "        }\n"
            "    }\n"
            "    return acc;\n"
            "}\n\n"
            "fn call_closure(f: fn(i64) -> i64, v: i64) -> i64 {\n"
            "    return f(v);\n"
            "}\n\n"
            "fn main() -> i32 using (IO) {\n"
            "    var p: Point = Point.{ x: 10, y: 20 };\n"
            "    let a = p.x + p.y;\n"
            "    var arr: [i64; 3] = [3, 4, 5];\n"
            "    let s = apply_slice(in arr, Mode.Add);\n"
            "    let d = call_closure(fn(z: i64) -> i64 => z + 2, s);\n"
            "    let bonus = if d > 10 { 1 } else { 0 };\n"
            "    let total = a + s + d + bonus;\n"
            '    @print_kv("total", total);\n'
            "    if total == 57 {\n"
            "        return 0;\n"
            "    }\n"
            "    return 1;\n"
            "}\n"
        )
        _, run_proc = self._emit_compile_and_run_c11("features_c11", source)
        self.assertEqual(run_proc.returncode, 0, f"stderr={run_proc.stderr}\nstdout={run_proc.stdout}")
        self.assertIn("total = 57", run_proc.stdout)


if __name__ == "__main__":
    unittest.main()
