"""Regression tests for flag-independent zero-UB signed integer wrapping in C codegen.

Verifies that emitted C23, C99, and C89 code compiles cleanly under
`-fno-wrapv -fsanitize=undefined -fno-sanitize-recover=undefined -Werror`
and produces exact two's-complement wraparound values with zero UB traps.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STAGE1_SRC = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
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


class TestSignedWrapZeroUbCodegen(unittest.TestCase):
    _tmpdir: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path
    sample_fmx: Path
    host_c: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_zero_ub_wrap_")
        cls.work = Path(cls._tmpdir.name)
        cls.stage1 = _resolve_stage1(cls.work)

        cls.sample_fmx = cls.work / "signed_wrap_lib.fmx"
        cls.sample_fmx.write_text(
            """\
pub fn add_i64(a: i64, b: i64) -> i64 {
    return a + b;
}

pub fn sub_i64(a: i64, b: i64) -> i64 {
    return a - b;
}

pub fn mul_i64(a: i64, b: i64) -> i64 {
    return a * b;
}

pub fn neg_i64(a: i64) -> i64 {
    return -a;
}

pub fn add_i32(a: i32, b: i32) -> i32 {
    return a + b;
}

pub fn neg_i32(a: i32) -> i32 {
    return -a;
}

pub fn compound_add_i64(a: i64, d: i64) -> i64 {
    var x: i64 = a;
    x += d;
    return x;
}

pub fn compound_sub_i64(a: i64, d: i64) -> i64 {
    var x: i64 = a;
    x -= d;
    return x;
}

pub fn chained_lit_add_i64() -> i64 {
    return 1000000000 + 1000000000 + 1000000000;
}

pub fn chained_lit_mul_i64() -> i64 {
    return 1000000000 * 1000000000 * 10;
}

pub fn chained_small_lit_mul_i64() -> i64 {
    return 10000 * 10000 * 10000;
}
""",
            encoding="utf-8",
        )
        cls.host_c = cls.work / "signed_wrap_host.c"
        cls.host_c.write_text(
            """\
#include "signed_wrap_lib.h"
#include <limits.h>
#include <stdint.h>

int main(void) {
    if (add_i64(INT64_MAX, 1) != INT64_MIN) return 1;
    if (sub_i64(INT64_MIN, 1) != INT64_MAX) return 2;
    if (mul_i64(INT64_MAX, 2) != -2) return 3;
    if (neg_i64(INT64_MIN) != INT64_MIN) return 4;
    if (add_i32(INT32_MAX, 1) != INT32_MIN) return 5;
    if (neg_i32(INT32_MIN) != INT32_MIN) return 6;
    if (compound_add_i64(INT64_MAX, 1) != INT64_MIN) return 7;
    if (compound_sub_i64(INT64_MIN, 1) != INT64_MAX) return 8;
    if (chained_lit_add_i64() != (int64_t)3000000000ULL) return 9;
    if (chained_lit_mul_i64() != INT64_C(-8446744073709551616)) return 10;
    if (chained_small_lit_mul_i64() != ((int64_t)1000000 * (int64_t)1000000)) return 11;
    return 0;
}
""",
            encoding="utf-8",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _emit_and_run_std(self, c_std: str, compiler: str, cc_std_flag: str, extra_flags: list[str] | None = None) -> None:
        out_dir = self.work / f"out_{c_std}_{Path(compiler).name}"
        out_dir.mkdir(parents=True, exist_ok=True)
        prefix = out_dir / "signed_wrap_lib"
        cmd = [str(self.stage1), "emit", "--lib"]
        if c_std != "c23":
            cmd.append(f"--c-std={c_std}")
        cmd.extend([str(self.sample_fmx), str(prefix)])
        subprocess.run(cmd, cwd=ROOT, check=True)

        lib_c = out_dir / "signed_wrap_lib.c"
        c_text = lib_c.read_text(encoding="utf-8")
        for helper in (
            "fmx_wrap_add_i64(",
            "fmx_wrap_sub_i64(",
            "fmx_wrap_mul_i64(",
            "fmx_wrap_neg_i64(",
            "fmx_wrap_add_i32(",
            "fmx_wrap_neg_i32(",
        ):
            self.assertIn(helper, c_text, f"missing helper {helper} for --c-std={c_std}")

        exe = out_dir / "signed_wrap_host"
        cc_cmd = [
            compiler,
            cc_std_flag,
            "-O2",
            "-fno-wrapv",
            "-fsanitize=undefined",
            "-fno-sanitize-recover=undefined",
            "-Wall",
            "-Wextra",
            "-Werror",
        ]
        if extra_flags:
            cc_cmd.extend(extra_flags)
        cc_cmd.extend([f"-I{out_dir}", str(lib_c), str(self.host_c), "-o", str(exe)])
        subprocess.run(cc_cmd, cwd=ROOT, check=True)

        proc = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
        self.assertEqual(
            proc.returncode,
            0,
            f"{Path(compiler).name} ({c_std}) UBSan -fno-wrapv failed (rc={proc.returncode}):\n"
            f"stdout={proc.stdout}\nstderr={proc.stderr}",
        )
        self.assertNotIn("runtime error:", proc.stderr)
        self.assertNotIn("signed integer overflow", proc.stderr)

    def test_gcc_c23_ubsan_no_wrapv_execution(self) -> None:
        compiler = shutil.which(CC)
        if compiler is None:
            self.skipTest(f"{CC} not available")
        self._emit_and_run_std("c23", compiler, "-std=c23")

    def test_gcc_c99_ubsan_no_wrapv_execution(self) -> None:
        compiler = shutil.which(CC)
        if compiler is None:
            self.skipTest(f"{CC} not available")
        self._emit_and_run_std("c99", compiler, "-std=c99")

    def test_gcc_c89_ubsan_no_wrapv_execution(self) -> None:
        compiler = shutil.which(CC)
        if compiler is None:
            self.skipTest(f"{CC} not available")
        # Host harness uses stdint.h INT64_MIN/INT64_MAX; compile emitted C89 lib with -std=gnu89
        # and verify C89 codegen output compiles and runs cleanly under UBSan -fno-wrapv.
        out_dir = self.work / "out_c89_gcc_split"
        out_dir.mkdir(parents=True, exist_ok=True)
        prefix = out_dir / "signed_wrap_lib"
        subprocess.run(
            [str(self.stage1), "emit", "--lib", "--c-std=c89", str(self.sample_fmx), str(prefix)],
            cwd=ROOT,
            check=True,
        )
        lib_c = out_dir / "signed_wrap_lib.c"
        lib_o = out_dir / "signed_wrap_lib.o"
        c_text = lib_c.read_text(encoding="utf-8")
        for helper in (
            "fmx_wrap_add_i64(",
            "fmx_wrap_sub_i64(",
            "fmx_wrap_mul_i64(",
            "fmx_wrap_neg_i64(",
            "fmx_wrap_add_i32(",
            "fmx_wrap_neg_i32(",
        ):
            self.assertIn(helper, c_text, f"missing helper {helper} for --c-std=c89")
        subprocess.run(
            [
                compiler,
                "-std=c89",
                "-c",
                "-O2",
                "-fno-wrapv",
                "-fsanitize=undefined",
                "-fno-sanitize-recover=undefined",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Wno-long-long",
                f"-I{out_dir}",
                str(lib_c),
                "-o",
                str(lib_o),
            ],
            cwd=ROOT,
            check=True,
        )
        exe = out_dir / "signed_wrap_host"
        subprocess.run(
            [
                compiler,
                "-std=c99",
                "-O2",
                "-fno-wrapv",
                "-fsanitize=undefined",
                "-fno-sanitize-recover=undefined",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{out_dir}",
                str(lib_o),
                str(self.host_c),
                "-o",
                str(exe),
            ],
            cwd=ROOT,
            check=True,
        )
        proc = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
        self.assertEqual(
            proc.returncode,
            0,
            f"gcc (c89) UBSan -fno-wrapv failed (rc={proc.returncode}):\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )
        self.assertNotIn("runtime error:", proc.stderr)
        self.assertNotIn("signed integer overflow", proc.stderr)

    def test_clang_c11_ubsan_no_wrapv_execution(self) -> None:
        compiler = shutil.which("clang")
        if compiler is None:
            self.skipTest("clang not available")
        self._emit_and_run_std("c23", compiler, "-std=c11")


if __name__ == "__main__":
    unittest.main()
