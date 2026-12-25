"""Tests for export "C" @byref read-only borrow and >4 KiB by-value struct warning."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _find_stage1() -> Path:
    for env_name in ("FERMIX_STAGE1_BIN", "FERMIX_TEST_COMPILER", "FERMIX_COMPILER"):
        val = os.environ.get(env_name)
        if val:
            cand = Path(val)
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
    fallback = Path("/home/spark/tools/bin/fermix1")
    if fallback.is_file() and os.access(fallback, os.X_OK):
        return fallback
    raise unittest.SkipTest("No Stage-1 fermix1 binary available")


def _find_cc() -> str:
    for cand in ("/home/spark/tools/gcc16/bin/gcc", shutil.which("gcc"), shutil.which("cc")):
        if cand and Path(cand).is_file():
            return str(cand)
    raise unittest.SkipTest("No C compiler available")


class ExportCByrefAndOversizedWarnTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fermix = _find_stage1()
        self.cc = _find_cc()

    def _run(self, args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_export_h_lp64_and_ilp32_signatures_and_warning_threshold(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_byref_") as td:
            work = Path(td)
            src = work / "jar_mod.fmx"
            src.write_text(
                """module jar_mod;

frozen struct Exact4K {
    data: [u8; 4096],
}

frozen struct Over4K {
    data: [u8; 4096],
    tag: u8,
}

frozen struct CookieJar {
    count: u64,
    checksum: u64,
    data: [u8; 8192],
}

export "C" fn exact_4k_first(x: Exact4K) -> u8 {
    return x.data[0];
}

export "C" fn over_4k_byval(x: Over4K) -> u8 {
    return x.tag;
}

export "C" fn cookie_jar_count_byval(jar: CookieJar) -> u64 {
    return jar.count;
}

export "C" fn cookie_jar_count_byref(@byref jar: CookieJar) -> u64 {
    return jar.count + jar.checksum;
}

export "C" fn cookie_jar_bump_inout(inout jar: CookieJar) -> u64 {
    jar.count = jar.count + 1;
    return jar.count;
}
""",
                encoding="utf-8",
            )
            hdr = work / "jar_mod.h"
            res = self._run([str(self.fermix), "export-h", str(src), "-o", str(hdr)])
            self.assertEqual(res.returncode, 0, res.stderr)
            h_text = hdr.read_text(encoding="utf-8")

            # Non-negotiable ABI constraint: default by-value and inout remain unchanged.
            self.assertIn("FMX_EXPORT uint8_t exact_4k_first(Exact4K x);", h_text)
            self.assertIn("FMX_EXPORT uint8_t over_4k_byval(Over4K x);", h_text)
            self.assertIn("FMX_EXPORT uint64_t cookie_jar_count_byval(CookieJar jar);", h_text)
            self.assertIn(
                "FMX_EXPORT uint64_t cookie_jar_count_byref(const CookieJar * FMX_RESTRICT jar);",
                h_text,
            )
            self.assertIn(
                "FMX_EXPORT uint64_t cookie_jar_bump_inout(CookieJar * FMX_RESTRICT jar);",
                h_text,
            )

            # Warning emitted only for >4096B by-value struct params.
            self.assertNotIn("exact_4k_first", res.stderr)
            self.assertNotIn("cookie_jar_count_byref", res.stderr)
            self.assertNotIn("cookie_jar_bump_inout", res.stderr)
            self.assertIn("over_4k_byval", res.stderr)
            self.assertIn("4097 bytes > 4096", res.stderr)
            self.assertIn("@byref", res.stderr)
            self.assertIn("cookie_jar_count_byval", res.stderr)
            self.assertIn("8208 bytes > 4096", res.stderr)

            # Verify header parses cleanly under LP64 C11.
            check_c = work / "check_lp64.c"
            check_c.write_text(
                '#include "jar_mod.h"\nint dummy_sig_ok(void) { return 0; }\n',
                encoding="utf-8",
            )
            cc_res = self._run(
                [self.cc, "-std=c11", "-fsyntax-only", f"-I{work}", str(check_c)]
            )
            self.assertEqual(cc_res.returncode, 0, f"lp64 header failed:\n{cc_res.stderr}")

            # Verify ILP32 target compatibility (no pointer-size assumption in @byref signature).
            self.assertIn("FMX_RESTRICT", h_text)
            self.assertIn(
                "FMX_EXPORT uint64_t cookie_jar_count_byref(const CookieJar * FMX_RESTRICT jar);",
                h_text,
            )
            # Check ILP32 header preprocessing with -E (using host headers) only if x32 stubs exist.
            stubs_x32 = Path("/home/spark/tools/gcc16/x86_64-focal-linux-gnu/sysroot/usr/include/gnu/stubs-x32.h")
            if stubs_x32.is_file():
                check_ilp32 = work / "check_ilp32.c"
                check_ilp32.write_text(
                    '#include "jar_mod.h"\nint dummy_sig_ok(void) { return 0; }\n',
                    encoding="utf-8",
                )
                cc_ilp32 = self._run(
                    [self.cc, "-std=c11", "-fsyntax-only", "-D__ILP32__=1", f"-I{work}", str(check_ilp32)]
                )
                self.assertEqual(cc_ilp32.returncode, 0, f"ilp32 header failed:\n{cc_ilp32.stderr}")

            # Check explain-abi surfaces @byref clearly.
            exp_res = self._run([str(self.fermix), "explain-abi", str(src)])
            self.assertEqual(exp_res.returncode, 0, exp_res.stderr)
            self.assertIn("[mode: @byref (read-only borrow)]", exp_res.stdout)

    def test_end_to_end_c_caller_byref_and_oversized_byval(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_byref_e2e_") as td:
            work = Path(td)
            src = work / "cookie_lib.fmx"
            src.write_text(
                """module cookie_lib;

frozen struct CookieJar {
    count: u64,
    checksum: u64,
    data: [u8; 8192],
}

export "C" fn cookie_jar_total(@byref jar: CookieJar) -> u64 {
    return jar.count + jar.checksum + (jar.data[8191] as u64);
}

export "C" fn cookie_jar_byval_count(jar: CookieJar) -> u64 {
    return jar.count;
}
""",
                encoding="utf-8",
            )
            prefix = work / "cookie_lib"
            emit_res = self._run([str(self.fermix), "emit", "--lib", str(src), str(prefix)])
            self.assertEqual(emit_res.returncode, 0, emit_res.stderr)
            self.assertIn("warning:", emit_res.stderr)
            self.assertIn("cookie_jar_byval_count", emit_res.stderr)
            self.assertNotIn("cookie_jar_total", emit_res.stderr)

            c_file = prefix.with_suffix(".c")
            h_file = prefix.with_suffix(".h")
            self.assertTrue(c_file.is_file())
            self.assertTrue(h_file.is_file())
            c_text = c_file.read_text(encoding="utf-8")
            self.assertIn("cookie_jar_total(const CookieJar * FMX_RESTRICT jar)", c_text)
            self.assertIn("jar->count", c_text)
            self.assertIn("jar->checksum", c_text)
            self.assertIn("jar->data", c_text)
            self.assertIn("cookie_jar_byval_count(CookieJar jar)", c_text)

            main_c = work / "main.c"
            main_c.write_text(
                """#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "cookie_lib.h"

int main(void) {
    CookieJar jar;
    memset(&jar, 0, sizeof(jar));
    jar.count = 1234;
    jar.checksum = 56;
    jar.data[8191] = 7;

    uint64_t total = cookie_jar_total(&jar);
    uint64_t byval = cookie_jar_byval_count(jar);
    if (total != 1297ULL) {
        fprintf(stderr, "unexpected total: %llu\\n", (unsigned long long)total);
        return 1;
    }
    if (byval != 1234ULL) {
        fprintf(stderr, "unexpected byval: %llu\\n", (unsigned long long)byval);
        return 2;
    }
    return 0;
}
""",
                encoding="utf-8",
            )
            exe = work / "main_bin"
            cc_res = self._run(
                [
                    self.cc,
                    "-pipe",
                    "-std=c11",
                    "-O1",
                    f"-I{work}",
                    f"-I{ROOT / 'runtime'}",
                    str(c_file),
                    str(main_c),
                    str(ROOT / "runtime" / "fermix_std.c"),
                    "-pthread",
                    "-o",
                    str(exe),
                ]
            )
            self.assertEqual(cc_res.returncode, 0, cc_res.stderr)
            run_res = self._run([str(exe)])
            self.assertEqual(run_res.returncode, 0, run_res.stderr)

    def test_byref_mutation_rejected_by_checker(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_byref_mut_") as td:
            src = Path(td) / "bad_mut.fmx"
            src.write_text(
                """module bad_mut;

frozen struct CookieJar {
    count: u64,
    data: [u8; 8192],
}

export "C" fn mutate_byref(@byref jar: CookieJar) -> u64 {
    jar.count = 99;
    return jar.count;
}
""",
                encoding="utf-8",
            )
            res = self._run([str(self.fermix), "check", str(src)])
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("E1008", res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
