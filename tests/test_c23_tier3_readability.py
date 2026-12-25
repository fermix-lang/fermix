"""Tests for Tier-3 C23 readability (#530):
- granular (op, type) arithmetic helper emission (replacing FMX_DEF_*_ARITH bundles),
- redundant parenthesis elimination on atomic operands and top-level conditions/returns,
- zero -Wparentheses warnings and clean ASan/UBSan execution under GCC C23.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"

NARROW_U64_FMX = """\
module tier3_u64;

fn calc(a: u64, b: u64) -> u64 {
    let cost: u64 = @sat_add(a, @sat_mul(b, 3));
    if cost == 0 {
        return 1;
    }
    return cost;
}

fn main() -> i32 {
    if calc(0, 0) != 1 { return 1; }
    if calc(2, 4) != 14 { return 2; }
    if calc(1000000000000, 1000000000000) != 4000000000000 { return 3; }
    return 0;
}
"""

SIGNED_TRANSITIVE_FMX = """\
module tier3_i32_sat_mul;

fn mul_sat(a: i32, b: i32) -> i32 {
    return @sat_mul.[i32](a, b);
}

fn main() -> i32 {
    if mul_sat(6, 7) != 42 { return 1; }
    if mul_sat(2147483647, 2) != 2147483647 { return 2; }
    if mul_sat(-2147483648, -1) != 2147483647 { return 3; }
    return 0;
}
"""

MIXED_PRECEDENCE_FMX = """\
module tier3_parens;

fn mix(x: u32, y: u32, flag: bool) -> u32 {
    var acc: u32 = (x & y) | (x ^ y);
    while acc < 16 {
        if !flag {
            return acc;
        }
        acc = (acc << 1) | 1;
    }
    return acc;
}

fn main() -> i32 {
    if mix(5, 3, true) != 31 { return 1; }
    if mix(5, 3, false) != 7 { return 2; }
    if mix(16, 4, true) != 20 { return 3; }
    return 0;
}
"""

UNUSED_ARITH_TYPES = ("u8", "u16", "u32", "i8", "i16", "i32", "i64", "isize")


def _find_fermix1() -> str:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key)
        if val and Path(val).is_file():
            return val
    found = shutil.which("fermix1")
    if found:
        return found
    raise unittest.SkipTest("fermix1 binary not found (set FERMIX1_BIN)")


def _find_cc() -> str:
    cc = os.environ.get("CC")
    if cc:
        return cc
    for cand in ("/home/spark/tools/gcc15/bin/gcc", "gcc", "cc"):
        if Path(cand).is_file():
            return cand
        found = shutil.which(cand)
        if found:
            return found
    raise unittest.SkipTest("C compiler not found (set CC)")


class TestC23Tier3Readability(unittest.TestCase):
    def setUp(self) -> None:
        self.fermix1 = _find_fermix1()
        self.cc = _find_cc()
        self.tmpdir = Path(tempfile.mkdtemp(prefix="fmx_tier3_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _emit_compile_run(self, name: str, source: str, extra_args: list[str] | None = None) -> str:
        fmx_path = self.tmpdir / f"{name}.fmx"
        c_path = self.tmpdir / f"{name}.c"
        bin_path = self.tmpdir / f"{name}.out"
        fmx_path.write_text(source, encoding="utf-8")

        cmd = [self.fermix1, *(extra_args or []), str(fmx_path), str(c_path)]
        res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, f"emit failed:\n{res.stdout}\n{res.stderr}")
        c_text = c_path.read_text(encoding="utf-8")

        cc_cmd = [
            self.cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-Wparentheses",
            "-fsanitize=address,undefined",
            f"-I{RUNTIME_DIR}",
            str(c_path),
            str(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(bin_path),
        ]
        cres = subprocess.run(cc_cmd, cwd=str(ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(cres.returncode, 0, f"gcc failed:\n{cres.stderr}\n--- C ---\n{c_text}")

        rres = subprocess.run([str(bin_path)], cwd=str(ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(rres.returncode, 0, f"run failed ({rres.returncode}):\n{rres.stdout}\n{rres.stderr}")
        return c_text

    def test_u64_sat_only_emits_exact_helpers_and_flattens_parens(self) -> None:
        c_text = self._emit_compile_run("narrow_u64", NARROW_U64_FMX)

        # Macro bundles are gone.
        self.assertNotIn("FMX_DEF_U_ARITH", c_text)
        self.assertNotIn("FMX_DEF_I_ARITH", c_text)

        # Only the exact two referenced helpers are emitted.
        self.assertIn("fmx_sat_add_u64(", c_text)
        self.assertIn("fmx_sat_mul_u64(", c_text)
        self.assertNotIn("fmx_arith_trap", c_text)
        self.assertNotIn("fmx_wrap_add_u64", c_text)
        self.assertNotIn("fmx_checked_add_u64", c_text)
        self.assertNotIn("fmx_sat_sub_u64", c_text)
        self.assertNotIn("fmx_sat_clamp_u64", c_text)

        for ty in UNUSED_ARITH_TYPES:
            for prefix in ("fmx_sat_", "fmx_wrap_", "fmx_checked_", "fmx_from_u_"):
                self.assertNotIn(f"{prefix}add_{ty}", c_text)
                self.assertNotIn(f"{prefix}mul_{ty}", c_text)
                self.assertNotIn(f"fmx_from_u_{ty}", c_text)

        # Redundant nested parentheses are eliminated.
        self.assertIn("if (cost == (uint64_t)0)", c_text)
        self.assertNotIn("if (((cost) == (((uint64_t)0))))", c_text)
        self.assertNotIn("((uint64_t)0)", c_text)

        # Unused stdio/stdlib/string headers are also transitively pruned.
        for hdr in ("<stdio.h>", "<stdlib.h>", "<string.h>"):
            self.assertNotIn(hdr, c_text)

    def test_signed_sat_mul_emits_transitive_deps_in_order(self) -> None:
        c_text = self._emit_compile_run("signed_i32_sat_mul", SIGNED_TRANSITIVE_FMX)

        self.assertNotIn("FMX_DEF_U_ARITH", c_text)
        self.assertNotIn("FMX_DEF_I_ARITH", c_text)

        # Definition order: from_u -> wrap_mul -> checked_mul -> sat_mul.
        idx_from_u = c_text.index("int32_t fmx_from_u_i32(")
        idx_wrap_mul = c_text.index("int32_t fmx_wrap_mul_i32(")
        idx_checked_mul = c_text.index("bool fmx_checked_mul_i32(")
        idx_sat_mul = c_text.index("int32_t fmx_sat_mul_i32(")
        self.assertLess(idx_from_u, idx_wrap_mul)
        self.assertLess(idx_wrap_mul, idx_checked_mul)
        self.assertLess(idx_checked_mul, idx_sat_mul)

        # Unrelated types/ops stay absent.
        for unused in ("fmx_sat_add_i32", "fmx_wrap_add_i32", "fmx_sat_mul_i64", "fmx_sat_mul_i8", "fmx_sat_mul_u64"):
            self.assertNotIn(unused, c_text)

    def test_mixed_bitwise_shift_and_unary_compile_zero_wparentheses(self) -> None:
        c_text = self._emit_compile_run("mixed_prec", MIXED_PRECEDENCE_FMX)
        self.assertNotIn("FMX_DEF_U_ARITH", c_text)
        self.assertNotIn("FMX_DEF_I_ARITH", c_text)
        self.assertIn("while (acc < (uint32_t)16)", c_text)
        self.assertNotIn("while (((acc) < (((uint32_t)16))))", c_text)


if __name__ == "__main__":
    unittest.main()
