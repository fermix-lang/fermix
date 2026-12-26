"""Contract tests for @byref FFI projection across export-h, bindgen-rust, emit-fmxi, and explain-abi."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests._stage1_harness import resolve_stage1_compiler

ROOT = Path(__file__).resolve().parent.parent
_FALLBACK_TMP: tempfile.TemporaryDirectory[str] | None = None


def _find_stage1(cc: str | None = None) -> Path:
    global _FALLBACK_TMP
    for env_name in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN", "FERMIX_TEST_COMPILER", "FERMIX_COMPILER"):
        val = os.environ.get(env_name)
        if val:
            cand = Path(val)
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
    if _FALLBACK_TMP is None:
        _FALLBACK_TMP = tempfile.TemporaryDirectory(prefix="fmx_byref_stage1_")
    return resolve_stage1_compiler(Path(_FALLBACK_TMP.name), cc=cc)


def _find_cc() -> str:
    for cand in (
        os.environ.get("CC"),
        shutil.which("gcc"),
        shutil.which("clang"),
        shutil.which("cc"),
    ):
        if cand and Path(cand).is_file():
            return str(cand)
    raise unittest.SkipTest("No C compiler available")


def _find_rustc() -> str | None:
    for cand in (os.environ.get("RUSTC"), shutil.which("rustc")):
        if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


SAMPLE_SRC = """module byref_ffi_proj;

frozen struct Inner {
    a: u64,
    b: u64,
}

frozen struct Medium {
    head: Inner,
    tag: u64,
}

frozen struct BigJar {
    head: Inner,
    count: u64,
    data: [u8; 8192],
}

export "C" fn read_medium_byval(m: Medium) -> u64 {
    return m.head.a + m.tag;
}

export "C" fn read_medium_byref(@byref m: Medium) -> u64 {
    return m.head.a + m.head.b + m.tag;
}

export "C" fn read_big_byref(@byref jar: BigJar) -> u64 {
    return jar.head.a + jar.count + (jar.data[8191] as u64);
}

export "C" fn bump_big_inout(inout jar: BigJar) -> u64 {
    jar.count = jar.count + 1;
    return jar.count;
}

export "C" fn first_byte_byref(@byref buf: [u8; 4096]) -> u8 {
    return buf[0];
}
"""


class AbiByrefFfiProjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cc = _find_cc()
        self.fermix = _find_stage1(self.cc)
        self.rustc = _find_rustc()

    def _run(self, args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_four_way_byref_projection_parity(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_byref_proj_") as td:
            work = Path(td)
            src = work / "byref_ffi_proj.fmx"
            src.write_text(SAMPLE_SRC, encoding="utf-8")

            # 1. export-h
            hdr = work / "byref_ffi_proj.h"
            h_res = self._run([str(self.fermix), "export-h", str(src), "-o", str(hdr)])
            self.assertEqual(h_res.returncode, 0, h_res.stderr)
            h_text = hdr.read_text(encoding="utf-8")
            self.assertIn("FMX_EXPORT uint64_t read_medium_byval(Medium m);", h_text)
            self.assertIn(
                "FMX_EXPORT uint64_t read_medium_byref(const Medium * FMX_RESTRICT m);",
                h_text,
            )
            self.assertIn(
                "FMX_EXPORT uint64_t read_big_byref(const BigJar * FMX_RESTRICT jar);",
                h_text,
            )
            self.assertIn(
                "FMX_EXPORT uint64_t bump_big_inout(BigJar * FMX_RESTRICT jar);",
                h_text,
            )
            self.assertIn(
                "FMX_EXPORT uint8_t first_byte_byref(const uint8_t buf[4096]);",
                h_text,
            )

            # 2. bindgen-rust
            rs = work / "byref_ffi_proj.rs"
            rs_res = self._run([str(self.fermix), "bindgen-rust", str(src), "-o", str(rs)])
            self.assertEqual(rs_res.returncode, 0, rs_res.stderr)
            rs_text = rs.read_text(encoding="utf-8")
            self.assertIn("pub(super) fn read_medium_byval(m: Medium) -> u64;", rs_text)
            self.assertIn("pub(super) fn read_medium_byref(m: *const Medium) -> u64;", rs_text)
            self.assertIn("pub(super) fn read_big_byref(jar: *const BigJar) -> u64;", rs_text)
            self.assertIn("pub(super) fn bump_big_inout(jar: *mut BigJar) -> u64;", rs_text)
            self.assertIn("pub(super) fn first_byte_byref(buf: *const u8) -> u8;", rs_text)
            self.assertIn("pub fn read_medium_byref(m: &Medium) -> u64", rs_text)
            self.assertIn("pub fn read_big_byref(jar: &BigJar) -> u64", rs_text)
            self.assertIn("pub fn bump_big_inout(jar: &mut BigJar) -> u64", rs_text)
            self.assertIn("pub fn first_byte_byref(buf: &[u8; 4096]) -> u8", rs_text)
            self.assertNotIn("pub fn first_byte_byref(buf: [u8; 4096]) -> u8", rs_text)

            if self.rustc is not None:
                rlib = work / "libbyref_ffi_proj.rlib"
                rc = self._run(
                    [self.rustc, "--edition=2024", "--crate-type", "lib", str(rs), "-o", str(rlib)]
                )
                self.assertEqual(rc.returncode, 0, f"rustc failed:\n{rc.stderr}")

            # 3. emit-fmxi
            fmxi = work / "byref_ffi_proj.fmxi"
            fmxi_res = self._run([str(self.fermix), "emit-fmxi", str(src), "-o", str(fmxi)])
            self.assertEqual(fmxi_res.returncode, 0, fmxi_res.stderr)
            fmxi_text = fmxi.read_text(encoding="utf-8")
            self.assertIn('@export("C") pub fn read_medium_byval(m: Medium) -> u64;', fmxi_text)
            self.assertIn(
                '@export("C") pub fn read_medium_byref(@byref m: Medium) -> u64;', fmxi_text
            )
            self.assertIn(
                '@export("C") pub fn read_big_byref(@byref jar: BigJar) -> u64;', fmxi_text
            )
            self.assertIn(
                '@export("C") pub fn bump_big_inout(inout jar: BigJar) -> u64;', fmxi_text
            )
            self.assertIn(
                '@export("C") pub fn first_byte_byref(@byref buf: [u8; 4096]) -> u8;', fmxi_text
            )

            # 4. explain-abi
            exp_res = self._run([str(self.fermix), "explain-abi", str(src)])
            self.assertEqual(exp_res.returncode, 0, exp_res.stderr)
            self.assertIn(
                "param m: Medium [mode: value] -> C: Medium m",
                exp_res.stdout,
            )
            self.assertIn(
                "param m: Medium [mode: @byref (read-only borrow)] [pass: const ptr] -> C: const Medium * FMX_RESTRICT m",
                exp_res.stdout,
            )
            self.assertIn(
                "param jar: BigJar [mode: @byref (read-only borrow)] [pass: const ptr] -> C: const BigJar * FMX_RESTRICT jar",
                exp_res.stdout,
            )
            self.assertIn(
                "param jar: BigJar [mode: inout (mutable borrow)] -> C: BigJar * FMX_RESTRICT jar",
                exp_res.stdout,
            )
            self.assertIn(
                "param buf: [u8; 4096] [mode: @byref (read-only borrow)] [pass: const ptr] -> C: const uint8_t buf[4096]",
                exp_res.stdout,
            )

    def test_end_to_end_c23_lib_and_caller(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_byref_c23_") as td:
            work = Path(td)
            src = work / "byref_ffi_proj.fmx"
            src.write_text(SAMPLE_SRC, encoding="utf-8")

            prefix = work / "byref_ffi_proj"
            emit_res = self._run([str(self.fermix), "emit", "--lib", str(src), str(prefix)])
            self.assertEqual(emit_res.returncode, 0, emit_res.stderr)
            c_file = prefix.with_suffix(".c")
            h_file = prefix.with_suffix(".h")
            self.assertTrue(c_file.is_file())
            self.assertTrue(h_file.is_file())

            caller = work / "caller.c"
            caller.write_text(
                """#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "byref_ffi_proj.h"

int main(void) {
    Medium m = { .head = { .a = 10, .b = 20 }, .tag = 3 };
    if (read_medium_byval(m) != 13ULL) return 1;
    if (read_medium_byref(&m) != 33ULL) return 2;

    BigJar jar;
    memset(&jar, 0, sizeof(jar));
    jar.head.a = 100;
    jar.count = 41;
    jar.data[8191] = 9;
    if (bump_big_inout(&jar) != 42ULL) return 3;
    if (read_big_byref(&jar) != 151ULL) return 4;

    uint8_t buf[4096];
    memset(buf, 0, sizeof(buf));
    buf[0] = 77;
    if (first_byte_byref(buf) != 77U) return 5;
    return 0;
}
""",
                encoding="utf-8",
            )
            exe = work / "caller_bin"
            cc_res = self._run(
                [
                    self.cc,
                    "-pipe",
                    "-std=c23",
                    "-O2",
                    f"-I{work}",
                    f"-I{ROOT / 'runtime'}",
                    str(c_file),
                    str(caller),
                    str(ROOT / "runtime" / "fermix_std.c"),
                    "-pthread",
                    "-o",
                    str(exe),
                ]
            )
            self.assertEqual(cc_res.returncode, 0, cc_res.stderr)
            run_res = self._run([str(exe)])
            self.assertEqual(run_res.returncode, 0, run_res.stderr)


if __name__ == "__main__":
    unittest.main()
