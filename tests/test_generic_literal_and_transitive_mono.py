"""Contract and end-to-end tests for bare literal generic type inference
and transitive generic monomorphization (Refs: #549).

Covers:
1. Bare literal argument inference for generic calls:
   - `i64` (`id(42)`), `bool` (`pick(true, false)`), `f64` (`scale(3.5)`),
     and `str` (`id("ok")`).
   - Deduplication when both a bare literal (`id(42)`) and a typed variable
     (`let x: i64 = 7; id(x)`) instantiate the same specialization.
2. Transitive generic monomorphization:
   - Implicit callee type-param collision (`outer[T]` calling `inner[T](x)`).
   - Multi-type specializations (`i64` + `bool`) across a 3-level chain
     (`a[T]` -> `b[T]` -> `c[T]`) including `using(...)` clauses.
   - Recursive generic function termination (no infinite expansion).
"""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        RUNTIME_C,
        RUNTIME_DIR,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        RUNTIME_C,
        RUNTIME_DIR,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd as _run,
    )

EXE_SUFFIX = ".exe" if os.name == "nt" else ""


class GenericLiteralAndTransitiveMonoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cc = find_cc()
        if cls.cc is None:
            raise unittest.SkipTest("No C compiler available")
        cls._td = tempfile.TemporaryDirectory(prefix="fmx_gen_mono_stage1_")
        work = Path(cls._td.name)
        cls.c_std = detect_c_std_flag(cls.cc, work)
        cls.fermix1 = resolve_stage1_compiler(work, cc=cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "_td"):
            cls._td.cleanup()

    def _emit_compile_run(
        self, name: str, source: str, extra_c_flags: tuple[str, ...] = ()
    ) -> tuple[str, int, str]:
        with tempfile.TemporaryDirectory(prefix=f"fmx_gen_mono_{name}_") as td:
            work = Path(td)
            fmx_path = work / f"{name}.fmx"
            c_path = work / f"{name}.c"
            bin_path = work / f"{name}{EXE_SUFFIX}"
            fmx_path.write_text(source, encoding="utf-8")

            emit_proc = _run([str(self.fermix1), "emit", str(fmx_path), str(c_path)])
            self.assertEqual(
                emit_proc.returncode,
                0,
                f"emit failed for {name}:\nstdout={emit_proc.stdout}\nstderr={emit_proc.stderr}",
            )
            emitted_c = c_path.read_text(encoding="utf-8")

            cc_cmd = [
                self.cc,
                "-pipe",
                self.c_std,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                *extra_c_flags,
                f"-I{RUNTIME_DIR}",
                str(c_path),
                str(RUNTIME_C),
                "-lm",
                "-pthread",
                "-o",
                str(bin_path),
            ]
            cc_proc = _run(cc_cmd)
            self.assertEqual(
                cc_proc.returncode,
                0,
                f"gcc failed for {name}:\nstdout={cc_proc.stdout}\nstderr={cc_proc.stderr}\n--- C ---\n{emitted_c}",
            )

            run_proc = _run([str(bin_path)])
            return emitted_c, run_proc.returncode, run_proc.stdout

    def test_bare_literal_i64(self) -> None:
        src = """module lit_i64;
fn id[T](x: T) -> T { return x; }
fn main() -> i64 {
    return id(42);
}
"""
        emitted_c, rc, _ = self._emit_compile_run("lit_i64", src)
        self.assertIn("id__i64", emitted_c)
        self.assertEqual(rc, 42)

    def test_bare_literal_bool(self) -> None:
        src = """module lit_bool;
fn pick[T](a: T, b: T) -> T {
    if true { return a; }
    return b;
}
fn main() -> i64 {
    if pick(true, false) { return 0; }
    return 1;
}
"""
        emitted_c, rc, _ = self._emit_compile_run("lit_bool", src)
        self.assertIn("pick__bool", emitted_c)
        self.assertEqual(rc, 0)

    def test_bare_literal_f64(self) -> None:
        src = """module lit_f64;
fn scale[T](x: T) -> T { return x; }
fn main() -> i64 {
    let v: f64 = scale(3.5);
    if v > 3.0 && v < 4.0 { return 0; }
    return 1;
}
"""
        emitted_c, rc, _ = self._emit_compile_run("lit_f64", src)
        self.assertIn("scale__f64", emitted_c)
        self.assertEqual(rc, 0)

    def test_bare_literal_str(self) -> None:
        src = """module lit_str;
extern "C" {
    fn puts(s: str) -> i32;
}
fn id[T](x: T) -> T { return x; }
fn main() -> i64 using (FFI) {
    let s: str = id("ok");
    raw(FFI) {
        let _r: i32 = puts(s);
    }
    return 0;
}
"""
        emitted_c, rc, stdout = self._emit_compile_run("lit_str", src)
        self.assertIn("id__str", emitted_c)
        self.assertEqual(rc, 0)
        self.assertEqual(stdout.strip(), "ok")

    def test_bare_literal_dedup_with_typed_var(self) -> None:
        src = """module lit_dedup;
fn id[T](x: T) -> T { return x; }
fn main() -> i64 {
    let a: i64 = id(40);
    let x: i64 = 2;
    let b: i64 = id(x);
    return a + b;
}
"""
        emitted_c, rc, _ = self._emit_compile_run("lit_dedup", src)
        defs = re.findall(r"\bint64_t\s+id__i64\s*\([^)]*\)\s*\{", emitted_c)
        self.assertEqual(len(defs), 1, f"expected 1 id__i64 definition, got {len(defs)}")
        self.assertEqual(rc, 42)

    def test_transitive_outer_inner_implicit(self) -> None:
        src = """module trans_imp;
fn inner[T](x: T) -> T { return x; }
fn outer[T](x: T) -> T { return inner(x); }
fn main() -> i64 {
    let a: i64 = outer(42);
    let b: bool = outer(true);
    if b { return a; }
    return 1;
}
"""
        emitted_c, rc, _ = self._emit_compile_run("trans_imp", src)
        self.assertIn("outer__i64", emitted_c)
        self.assertIn("inner__i64", emitted_c)
        self.assertIn("outer__bool", emitted_c)
        self.assertIn("inner__bool", emitted_c)
        self.assertEqual(rc, 42)

    def test_transitive_three_level_chain_with_using(self) -> None:
        src = """module trans_chain;
fn leaf[T](x: T) -> T using (IO) { return x; }
fn mid[T](x: T) -> T using (IO) { return leaf(x); }
fn top[T](x: T) -> T using (IO) { return mid.[T](x); }
fn main() -> i64 using (IO) {
    let v: i64 = top(21);
    let ok: bool = top(true);
    if ok {
        return v + v;
    }
    return 1;
}
"""
        emitted_c, rc, _ = self._emit_compile_run("trans_chain", src)
        self.assertIn("top__i64", emitted_c)
        self.assertIn("mid__i64", emitted_c)
        self.assertIn("leaf__i64", emitted_c)
        self.assertIn("top__bool", emitted_c)
        self.assertIn("mid__bool", emitted_c)
        self.assertIn("leaf__bool", emitted_c)
        self.assertEqual(rc, 42)

    def test_recursive_generic_terminates(self) -> None:
        src = """module trans_rec;
fn bounce[T](x: T, n: i64) -> T {
    if n <= 0 { return x; }
    return bounce(x, n - 1);
}
fn main() -> i64 {
    return bounce(42, 5);
}
"""
        emitted_c, rc, _ = self._emit_compile_run("trans_rec", src)
        defs = re.findall(r"\bint64_t\s+bounce__i64\s*\([^)]*\)\s*\{", emitted_c)
        self.assertEqual(len(defs), 1)
        self.assertEqual(rc, 42)


if __name__ == "__main__":
    unittest.main()
