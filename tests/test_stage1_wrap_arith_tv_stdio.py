"""Regression tests for Issue #260 (Wave 1D P0):
1. Default signed arithmetic lowered to UB-free `fmx_wrap_*` inline helpers
   (add, sub, mul, unary neg, div/mod INT_MIN/-1 protection, compound +=/-=)
   verified WITHOUT `-fwrapv` under `-O2 -fsanitize=undefined -fno-sanitize-recover=all`.
2. Zero host `<stdio.h>` leak in `emit --lib` C output.
3. Real (non-hardcoded) `emit-tv --mode=c23-refinement` JSON fields (`compilerFlags`,
   `wrapvEnabled`, `wrappingHelpersEnabled`, `signedOverflowUbCount`, `wrapHelperOpCount`).
"""

from __future__ import annotations

import json
import os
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

    # Bootstrap current bootstrap/stage1/fermix1.fmx via seed compiler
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


class TestIssue260WrapArithTvStdio(unittest.TestCase):
    _tmpdir: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path
    sample_fmx: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_issue_260_")
        cls.work = Path(cls._tmpdir.name)
        cls.stage1 = _resolve_stage1(cls.work)
        cls.sample_fmx = cls.work / "wrap_arith_lib.fmx"
        cls.sample_fmx.write_text(
            """\
pub fn wrap_add_i64(a: i64, b: i64) -> i64 {
    return a + b;
}

pub fn wrap_sub_i64(a: i64, b: i64) -> i64 {
    return a - b;
}

pub fn wrap_mul_i64(a: i64, b: i64) -> i64 {
    return a * b;
}

pub fn wrap_neg_i64(a: i64) -> i64 {
    return -a;
}

pub fn wrap_div_i64(a: i64, b: i64) -> i64 {
    return a / b;
}

pub fn wrap_mod_i64(a: i64, b: i64) -> i64 {
    return a % b;
}

pub fn wrap_compound_i64(a: i64, d: i64) -> i64 {
    var x: i64 = a;
    x += d;
    x -= d;
    x += d;
    return x;
}

pub fn wrap_arith_i32(a: i32, b: i32) -> i32 {
    let s: i32 = a + b;
    let n: i32 = -s;
    let q: i32 = n / -1;
    let r: i32 = n % -1;
    return q + r;
}
""",
            encoding="utf-8",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_emit_lib_zero_stdio_and_ubsan_clean_without_fwrapv(self) -> None:
        prefix = self.work / "wrap_arith_lib"
        subprocess.run(
            [str(self.stage1), "emit", "--lib", str(self.sample_fmx), str(prefix)],
            cwd=ROOT,
            check=True,
        )
        lib_c = self.work / "wrap_arith_lib.c"
        lib_h = self.work / "wrap_arith_lib.h"
        c_text = lib_c.read_text(encoding="utf-8")
        h_text = lib_h.read_text(encoding="utf-8")

        # Requirement 3: zero <stdio.h> in --lib emitted C and header
        self.assertNotIn("<stdio.h>", c_text)
        self.assertNotIn("<stdio.h>", h_text)

        # Requirement 1: lowered to fmx_wrap_* inline helpers
        for helper in (
            "fmx_wrap_add_i64(",
            "fmx_wrap_sub_i64(",
            "fmx_wrap_mul_i64(",
            "fmx_wrap_neg_i64(",
            "fmx_wrap_div_i64(",
            "fmx_wrap_mod_i64(",
            "fmx_wrap_add_i32(",
            "fmx_wrap_neg_i32(",
            "fmx_wrap_div_i32(",
            "fmx_wrap_mod_i32(",
        ):
            self.assertIn(helper, c_text, f"missing lowered helper {helper}")

        host_c = self.work / "wrap_arith_host.c"
        host_c.write_text(
            """\
#include "wrap_arith_lib.h"
#include <limits.h>
#include <stdint.h>

int main(void) {
    if (wrap_add_i64(INT64_MAX, 1) != INT64_MIN) return 1;
    if (wrap_sub_i64(INT64_MIN, 1) != INT64_MAX) return 2;
    if (wrap_mul_i64(INT64_MIN, -1) != INT64_MIN) return 3;
    if (wrap_mul_i64(INT64_MAX, 2) != -2) return 4;
    if (wrap_neg_i64(INT64_MIN) != INT64_MIN) return 5;
    if (wrap_div_i64(INT64_MIN, -1) != INT64_MIN) return 6;
    if (wrap_mod_i64(INT64_MIN, -1) != 0) return 7;
    if (wrap_compound_i64(INT64_MAX, 1) != INT64_MIN) return 8;
    if (wrap_compound_i64(INT64_MIN, -1) != INT64_MAX) return 9;
    if (wrap_arith_i32(INT32_MAX, 1) != INT32_MIN) return 10;
    return 0;
}
""",
            encoding="utf-8",
        )
        exe = self.work / "wrap_arith_host"
        # Compile explicitly WITHOUT -fwrapv, WITH -O2 -fsanitize=undefined -fno-sanitize-recover=all
        subprocess.run(
            [
                CC,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=undefined",
                "-fno-sanitize-recover=all",
                f"-I{self.work}",
                str(lib_c),
                str(host_c),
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
            f"UBSan host failed (rc={proc.returncode}):\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )
        self.assertNotIn("runtime error:", proc.stderr)
        self.assertNotIn("signed integer overflow", proc.stderr)

    def test_emit_tv_c23_refinement_computed_fields(self) -> None:
        # 1. Default mode: no -fwrapv, wrapping helpers active -> signedOverflowUbCount == 0
        default_json = self.work / "tv_default.json"
        subprocess.run(
            [str(self.stage1), "emit-tv", "--mode=c23-refinement", str(self.sample_fmx), str(default_json)],
            cwd=ROOT,
            check=True,
        )
        w_def = json.loads(default_json.read_text(encoding="utf-8"))
        self.assertEqual(w_def["compilerFlags"], ["-std=c23"])
        by_name_def = {fn["name"]: fn for fn in w_def["functions"]}
        for fname in ("wrap_add_i64", "wrap_sub_i64", "wrap_mul_i64", "wrap_neg_i64", "wrap_div_i64", "wrap_mod_i64"):
            fn = by_name_def[fname]
            self.assertIs(fn["wrapvEnabled"], False)
            self.assertIs(fn["wrappingHelpersEnabled"], True)
            self.assertEqual(fn["signedOverflowUbCount"], 0)
            self.assertGreaterEqual(fn["wrapHelperOpCount"], 1)
            arith_ops = [op for op in fn["ops"] if op["kind"] == "arith_wrapv"]
            self.assertGreaterEqual(len(arith_ops), 1)
            for op in arith_ops:
                self.assertTrue(op["c23Expr"].startswith("fmx_wrap_"), f"expected fmx_wrap_ expr in {op}")
                self.assertIs(op["signedWrapDefined"], True)

        # 2. Explicit --wrapv mode: compilerFlags includes -fwrapv and wrapvEnabled is True
        wrapv_json = self.work / "tv_wrapv.json"
        subprocess.run(
            [
                str(self.stage1),
                "emit-tv",
                "--mode=c23-refinement",
                "--wrapv",
                str(self.sample_fmx),
                str(wrapv_json),
            ],
            cwd=ROOT,
            check=True,
        )
        w_wrapv = json.loads(wrapv_json.read_text(encoding="utf-8"))
        self.assertEqual(w_wrapv["compilerFlags"], ["-std=c23", "-fwrapv"])
        for fn in w_wrapv["functions"]:
            self.assertIs(fn["wrapvEnabled"], True)
            self.assertEqual(fn["signedOverflowUbCount"], 0)

        # 3. Raw unlowered mode (--no-wrap-helpers without --wrapv): signedOverflowUbCount > 0 (proves non-hardcoded)
        raw_json = self.work / "tv_raw.json"
        subprocess.run(
            [
                str(self.stage1),
                "emit-tv",
                "--mode=c23-refinement",
                "--no-wrap-helpers",
                str(self.sample_fmx),
                str(raw_json),
            ],
            cwd=ROOT,
            check=True,
        )
        w_raw = json.loads(raw_json.read_text(encoding="utf-8"))
        self.assertEqual(w_raw["compilerFlags"], ["-std=c23"])
        by_name_raw = {fn["name"]: fn for fn in w_raw["functions"]}
        self.assertEqual(by_name_raw["wrap_add_i64"]["signedOverflowUbCount"], 1)
        self.assertEqual(by_name_raw["wrap_compound_i64"]["signedOverflowUbCount"], 3)
        self.assertEqual(by_name_raw["wrap_add_i64"]["wrapHelperOpCount"], 0)
        self.assertIs(by_name_raw["wrap_add_i64"]["wrapvEnabled"], False)
        self.assertIs(by_name_raw["wrap_add_i64"]["wrappingHelpersEnabled"], False)


if __name__ == "__main__":
    unittest.main()
