"""Regression tests for Track C: type resolution, monomorphization, and symbol hygiene.

Covers:
1. Generic `impl[A, B] Pair[A, B]` method calls are monomorphized and dispatched.
2. Generic struct literal `Pair[i64].{ ... }` and paren struct literal `Point(x: 17, y: 25)`.
3. Function-local `const` and top-level `const N: usize = 8;` in `[i64; N]` (C23 `constexpr`).
4. Ordinary inherent `impl` method named `add(inout self: Acc, d: i64) -> unit` not treated as operator overload.
5. User function names colliding with C stdlib symbols (e.g. `rename` vs `<stdio.h>` `rename`).
6. `return err(E.Zero);` lowers to `.is_ok = 0, .u = { .err = ... }` (and `ok(v)` to `.is_ok = 1`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"


def _resolve_stage1() -> Path:
    for key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN", "FERMIX_STAGE1"):
        val = os.environ.get(key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    cand = ROOT / "target" / "fermix1"
    if cand.is_file():
        return cand
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


def _resolve_cc() -> str:
    env_cc = os.environ.get("CC", "").strip()
    if env_cc and shutil.which(env_cc):
        return env_cc
    for name in ("clang", "gcc"):
        if shutil.which(name):
            return name
    raise unittest.SkipTest("no C compiler (clang/gcc) found")


class TrackCTypeMonoHygieneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1()
        cls.cc = _resolve_cc()

    def _run_case(self, name: str, source: str) -> str:
        with tempfile.TemporaryDirectory(prefix=f"fmx_trc_{name}_") as td:
            fp = Path(td) / f"{name}.fmx"
            cp = Path(td) / f"{name}.c"
            exe = Path(td) / (f"{name}.exe" if sys.platform == "win32" else name)
            fp.write_text(source, encoding="utf-8")

            chk = subprocess.run([str(self.fermix), "check", str(fp)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(chk.returncode, 0, f"[{name}] check failed:\n{chk.stdout}\n{chk.stderr}")

            em = subprocess.run([str(self.fermix), str(fp), str(cp)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(em.returncode, 0, f"[{name}] emit failed:\n{em.stdout}\n{em.stderr}")
            c_text = cp.read_text(encoding="utf-8", errors="replace")

            cc_cmd = [
                self.cc,
                "-std=c23",
                "-Wall",
                "-Wextra",
                "-pedantic-errors",
                "-Werror",
                f"-I{RUNTIME_DIR}",
                str(cp),
                str(RUNTIME_C),
                "-o",
                str(exe),
            ]
            if sys.platform != "win32":
                cc_cmd.insert(-2, "-lm")
            cc = subprocess.run(cc_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(cc.returncode, 0, f"[{name}] C compile failed:\n{cc.stderr}\n--- C ---\n{c_text}")

            rn = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(rn.returncode, 0, f"[{name}] runtime failed: rc={rn.returncode}\n{rn.stderr}")
            return c_text

    def test_c1_generic_impl_method_mono(self) -> None:
        src = """
struct Pair[A, B] { first: A, second: B }
impl[A, B] Pair[A, B] {
    fn get_first(self: Pair[A, B]) -> A { return self.first; }
    fn get_second(self: Pair[A, B]) -> B { return self.second; }
}
fn main() -> i32 {
    let p = Pair[i64, bool].{ first: 42, second: true };
    if p.get_first() == 42 && p.get_second() { return 0; }
    return 1;
}
"""
        self._run_case("c1_generic_impl", src)

    def test_c2_generic_and_paren_struct_literals(self) -> None:
        src = """
struct Point { x: i64, y: i64 }
struct Pair[A] { a: A, b: A }
fn main() -> i32 {
    let p1 = Point(x: 17, y: 25);
    let p2 = Pair[i64].{ a: p1.x, b: p1.y };
    if p2.a + p2.b == 42 { return 0; }
    return 1;
}
"""
        self._run_case("c2_struct_lits", src)

    def test_c3_const_local_and_top_level_array_len(self) -> None:
        src = """
const N: usize = 8;
fn main() -> i32 {
    const M: i64 = 42;
    var arr: [i64; N] = [0; N];
    arr[0] = M;
    if arr[0] == 42 { return 0; }
    return 1;
}
"""
        c_text = self._run_case("c3_const_array", src)
        self.assertIn("#define FMX_CONSTEXPR constexpr", c_text)
        self.assertIn("FMX_CONSTEXPR size_t N = 8;", c_text)

    def test_c4_ordinary_impl_add_inout(self) -> None:
        src = """
struct Acc { val: i64 }
impl Acc {
    fn add(inout self: Acc, d: i64) -> unit {
        self.val += d;
    }
}
fn main() -> i32 {
    var a = Acc.{ val: 1 };
    a.inout.add(5);
    if a.val == 6 { return 0; }
    return 1;
}
"""
        self._run_case("c4_impl_add_inout", src)

    def test_c5_stdlib_symbol_hygiene_rename(self) -> None:
        src = """
fn rename(x: i64) -> i64 { return x + 1; }
fn main() -> i32 {
    if rename(41) == 42 { return 0; }
    return 1;
}
"""
        c_text = self._run_case("c5_stdlib_rename", src)
        self.assertIn("fmx_u_rename", c_text)

    def test_c6_return_err_and_ok(self) -> None:
        src = """
enum E { Zero }
fn f(x: i64) -> i64 ! E {
    if x == 0 { return err(E.Zero); }
    return ok(x + 1);
}
fn main() -> i32 {
    let a = f(0) catch _ => 99;
    let b = f(41) catch _ => 0;
    if a == 99 && b == 42 { return 0; }
    return 1;
}
"""
        c_text = self._run_case("c6_return_err_ok", src)
        self.assertIn(".is_ok = 0", c_text)


if __name__ == "__main__":
    unittest.main()
