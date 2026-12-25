"""Contract tests for the standalone pure-Fermix `fermix-fmt` tool."""

from __future__ import annotations

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent


def _load_build_module():
    spec = importlib.util.spec_from_file_location("fermix_fmt_build", TOOL_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_tool = _load_build_module().build_tool


class FermixFmtContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_fmt_test_")
        cls.work = Path(cls._tmp.name)
        cls.binary = build_tool(cls.work / "fermix-fmt", cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_fmt(self, args: list[str], text: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.binary), *args],
            input=text,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_formats_compact_source_canonically(self) -> None:
        source = (
            "module demo;\n"
            "fn main()->i32{let x:i64=1;if x>0{return x;}else{return -1;}}\n"
        )
        proc = self.run_fmt([], source)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        expected = (
            "module demo;\n"
            "fn main() -> i32 {\n"
            "    let x: i64 = 1;\n"
            "    if x > 0 {\n"
            "        return x;\n"
            "    } else {\n"
            "        return -1;\n"
            "    }\n"
            "}\n"
        )
        self.assertEqual(proc.stdout, expected)

    def test_preserves_comments_blank_lines_and_trivia(self) -> None:
        source = (
            "module trivia;\n"
            "\n"
            "// leading comment\n"
            "/* block comment */\n"
            "fn main()->i32{\n"
            "    let x:i64=1;// trailing comment\n"
            "\n"
            "    /* inline */ return x; // tail\n"
            "}\n"
        )
        proc = self.run_fmt([], source)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        for needle in (
            "// leading comment",
            "/* block comment */",
            "// trailing comment",
            "/* inline */",
            "// tail",
        ):
            self.assertIn(needle, out)
        self.assertIn("    let x: i64 = 1; // trailing comment\n", out)
        self.assertIn("\n\n", out)

    def test_idempotent_on_representative_language_constructs(self) -> None:
        source = (
            'module tricky;\n'
            'import "stdlib_generic.fmx";\n'
            "\n"
            "@packed\n"
            "pub frozen struct S{pub data:*var u8,pub n:usize,}\n"
            "\n"
            "fn f[T](inout v:Vec[T],a:Vec[T])->i64 ! i32 using (Mem) where T: Foo,requires(a.len>=0){\n"
            "var b:Vec[T]=vec_new.[T]();\n"
            "b.inout.push(a[0]);\n"
            "let m:Match=Match.{x:1,y:2};\n"
            "for i in 0..10{if i%2==0{continue;}}\n"
            "let p:*u8=@null_ptr.[u8]();\n"
            "return -1;}\n"
        )
        first = self.run_fmt([], source)
        self.assertEqual(first.returncode, 0, first.stderr)
        out = first.stdout
        self.assertIn("@packed\npub frozen struct S {\n", out)
        self.assertIn("pub data: *var u8,", out)
        self.assertIn("fn f[T](inout v: Vec[T], a: Vec[T]) -> i64 ! i32 using (Mem)", out)
        self.assertIn("vec_new.[T]()", out)
        self.assertIn("b.inout.push(a[0]);", out)
        self.assertIn("Match.{ x: 1, y: 2 }", out)
        self.assertIn("for i in 0..10 {", out)
        self.assertIn("return -1;", out)
        second = self.run_fmt([], out)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout, out)

    def test_check_and_write_modes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fermix_fmt_modes_") as tmp:
            path = Path(tmp) / "sample.fmx"
            raw = "module m;\nfn main()->i32{return 0;}\n"
            path.write_text(raw, encoding="utf-8")

            check_bad = self.run_fmt(["--check", str(path)])
            self.assertEqual(check_bad.returncode, 1)

            write_proc = self.run_fmt(["--write", str(path)])
            self.assertEqual(write_proc.returncode, 0, write_proc.stderr)
            formatted = path.read_text(encoding="utf-8")
            self.assertIn("fn main() -> i32 {\n", formatted)

            check_ok = self.run_fmt(["--check", str(path)])
            self.assertEqual(check_ok.returncode, 0, check_ok.stderr)

            stdout_proc = self.run_fmt([str(path)])
            self.assertEqual(stdout_proc.returncode, 0)
            self.assertEqual(stdout_proc.stdout, formatted)

    def test_empty_input_and_cli_errors(self) -> None:
        empty = self.run_fmt([], "")
        self.assertEqual(empty.returncode, 0)
        self.assertEqual(empty.stdout, "")

        missing = self.run_fmt(["/definitely/not/a/file.fmx"])
        self.assertEqual(missing.returncode, 2)

        write_stdin = self.run_fmt(["--write"], "module m;\n")
        self.assertEqual(write_stdin.returncode, 2)

        help_proc = self.run_fmt(["--help"])
        self.assertEqual(help_proc.returncode, 0)
        self.assertIn("fermix-fmt", help_proc.stdout)
        version_proc = self.run_fmt(["--version"])
        self.assertEqual(version_proc.returncode, 0)
        self.assertIn("fermix-fmt", version_proc.stdout)



    def test_canonicalizes_where_contract_parentheses(self) -> None:
        source = (
            "module contracts;\n"
            "subscript at(self: RingBuf, idx: usize) -> i64\n"
            "    where requires idx < self.len\n"
            "{\n"
            "    yield self.data[idx];\n"
            "}\n"
            "fn clamp(x: i64, y: i64) -> i64\n"
            "    where static requires (x + y) > 0,\n"
            "    ensures result >= 0 // non-negative\n"
            "{\n"
            "    var i: i64 = 0;\n"
            "    while i < x invariant i <= x && i >= 0 {\n"
            "        i += 1;\n"
            "    }\n"
            "    return i;\n"
            "}\n"
            "fn proto(p: Point) -> i64 where requires p == Point.{ x: 1, y: 2 };\n"
            "fn already(x: i64) -> i64 where requires(x > 0), ensures(((result & 2) == 0) || (result > 4)) {\n"
            "    return x;\n"
            "}\n"
        )
        first = self.run_fmt([], source)
        self.assertEqual(first.returncode, 0, first.stderr)
        out = first.stdout
        self.assertIn("where requires(idx < self.len)\n", out)
        self.assertIn("where static requires((x + y) > 0),\n", out)
        self.assertIn("ensures(result >= 0) // non-negative\n", out)
        self.assertIn("while i < x invariant(i <= x && i >= 0) {\n", out)
        self.assertIn("fn proto(p: Point) -> i64 where requires(p == Point.{ x: 1, y: 2 });\n", out)
        self.assertIn(
            "fn already(x: i64) -> i64 where requires(x > 0), ensures(((result & 2) == 0) || (result > 4)) {\n",
            out,
        )
        # Idempotency check
        second = self.run_fmt([], out)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout, out)

    def test_canonicalizes_strips_redundant_let_param_modifiers(self) -> None:
        source = (
            "module params;\n"
            "fn atomic_worker(let counter: AtomicI64) {\n"
            "    let local_val: i64 = 1;\n"
            "    return;\n"
            "}\n"
            "fn multi[T](\n"
            "    let a: T,\n"
            "    in ref_v: BigStruct,\n"
            "    inout b: i64,\n"
            "    sink c: Buf,\n"
            "    /* keep comment */ let d: fn(let k: i64) -> i64,\n"
            ") -> i64 using (let alloc: Allocator, inout ring: IoRing) {\n"
            "    let f = fn(let x: i64) -> i64 => x + 1;\n"
            "    return f(b);\n"
            "}\n"
            "subscript get(let self: Vec[i64], let idx: usize) -> i64 where requires idx < self.len {\n"
            "    yield self.data[idx];\n"
            "}\n"
        )
        first = self.run_fmt([], source)
        self.assertEqual(first.returncode, 0, first.stderr)
        out = first.stdout
        self.assertIn("fn atomic_worker(counter: AtomicI64) {\n", out)
        self.assertIn("    let local_val: i64 = 1;\n", out)
        self.assertIn("    a: T,\n", out)
        self.assertIn("    ref_v: BigStruct,\n", out)
        self.assertIn("    inout b: i64,\n", out)
        self.assertIn("    sink c: Buf,\n", out)
        self.assertIn("/* keep comment */ d: fn(k: i64) -> i64,\n", out)
        self.assertIn(") -> i64 using (alloc: Allocator, inout ring: IoRing) {\n", out)
        self.assertIn("    let f = fn(x: i64) -> i64 => x + 1;\n", out)
        self.assertIn(
            "subscript get(self: Vec[i64], idx: usize) -> i64 where requires(idx < self.len) {\n",
            out,
        )
        # Idempotency check
        second = self.run_fmt([], out)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout, out)

    def test_multi_file_check_and_write(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fermix_fmt_multi_") as tmp:
            first = Path(tmp) / "first.fmx"
            second = Path(tmp) / "second.fmx"
            first.write_text("module a;\nfn a()->i32{return 0;}\n", encoding="utf-8")
            second.write_text("module b;\nfn b()->i32{return 1;}\n", encoding="utf-8")

            check_bad = self.run_fmt(["--check", str(first), str(second)])
            self.assertEqual(check_bad.returncode, 1)
            self.assertIn(str(first), check_bad.stdout)
            self.assertIn(str(second), check_bad.stdout)

            write_proc = self.run_fmt(["-w", str(first), str(second)])
            self.assertEqual(write_proc.returncode, 0, write_proc.stderr)
            self.assertIn("fn a() -> i32 {\n", first.read_text(encoding="utf-8"))
            self.assertIn("fn b() -> i32 {\n", second.read_text(encoding="utf-8"))

            check_ok = self.run_fmt(["--check", str(first), str(second)])
            self.assertEqual(check_ok.returncode, 0, check_ok.stderr)
            self.assertEqual(check_ok.stdout, "")

    def test_diff_mode_prints_line_diff_and_exits_one(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fermix_fmt_diff_") as tmp:
            path = Path(tmp) / "sample.fmx"
            raw = "module m;\nfn main()->i32{return 0;}\n"
            path.write_text(raw, encoding="utf-8")

            diff_proc = self.run_fmt(["--diff", str(path)])
            self.assertEqual(diff_proc.returncode, 1)
            self.assertIn("-fn main()->i32{return 0;}", diff_proc.stdout)
            self.assertIn("+fn main() -> i32 {", diff_proc.stdout)
            self.assertEqual(path.read_text(encoding="utf-8"), raw)

            write_proc = self.run_fmt(["-w", str(path)])
            self.assertEqual(write_proc.returncode, 0, write_proc.stderr)
            clean_diff = self.run_fmt(["--diff", str(path)])
            self.assertEqual(clean_diff.returncode, 0, clean_diff.stderr)
            self.assertEqual(clean_diff.stdout, "")

    def test_idempotent_on_examples_and_std(self) -> None:
        repo_root = TOOL_DIR.parent.parent
        targets = sorted(
            p for p in (repo_root / "examples").rglob("*.fmx")
        ) + sorted((repo_root / "std").rglob("*.fmx"))
        self.assertTrue(targets, "expected .fmx files under examples/ and std/")
        for path in targets:
            source = path.read_text(encoding="utf-8")
            first = self.run_fmt([], source)
            self.assertEqual(first.returncode, 0, f"{path}: {first.stderr}")
            second = self.run_fmt([], first.stdout)
            self.assertEqual(second.returncode, 0, f"{path}: {second.stderr}")
            self.assertEqual(second.stdout, first.stdout, f"{path} is not idempotent")

    def test_check_rejects_non_canonical_e3_syntax_and_write_fixes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fermix_fmt_e3_") as tmp:
            path = Path(tmp) / "legacy.fmx"
            raw = (
                "module legacy;\n"
                "fn f(let x: i64) -> i64 where requires x > 0 {\n"
                "    return x;\n"
                "}\n"
            )
            path.write_text(raw, encoding="utf-8")

            check_bad = self.run_fmt(["--check", str(path)])
            self.assertEqual(check_bad.returncode, 1)

            write_proc = self.run_fmt(["--write", str(path)])
            self.assertEqual(write_proc.returncode, 0, write_proc.stderr)
            formatted = path.read_text(encoding="utf-8")
            self.assertIn("fn f(x: i64) -> i64 where requires(x > 0) {\n", formatted)

            check_ok = self.run_fmt(["--check", str(path)])
            self.assertEqual(check_ok.returncode, 0, check_ok.stderr)

    def test_canonicalizes_strips_deprecated_in_param_and_call_mode(self) -> None:
        source = (
            "module route_a;\n"
            "type Cb = fn(in a: i64, in b: i64) -> i64;\n"
            "struct S { v: i64 }\n"
            "impl S {\n"
            "    fn get(in self: S, in idx: usize, inout acc: i64, sink tag: i64) -> i64 {\n"
            "        return self.v + acc + tag;\n"
            "    }\n"
            "}\n"
            "subscript at(in self: S, in idx: usize) -> i64 where requires(idx < 10) {\n"
            "    yield self.v;\n"
            "}\n"
            "fn helper(in x: i64, in_val: i64) -> i64 using (in alloc: Allocator, inout ring: IoRing) {\n"
            "    let f = fn(in y: i64) -> i64 => y + 1;\n"
            "    for i in 0..10 {\n"
            "        if (i == 0) {\n"
            "            continue;\n"
            "        }\n"
            "    }\n"
            "    let r1 = foo(in x, in_val);\n"
            "    let r2 = foo.[i64](in x);\n"
            "    let r3 = s.bar(in x, inout acc, sink tag);\n"
            "    let r4 = get_fn()(in x);\n"
            "    let r5 = outer(in x, in inner(in x));\n"
            "    let r6 = foo(/* c1 */ in /* c2 */ x);\n"
            "    return f(in x) + r1 + r2 + r3 + r4 + r5 + r6;\n"
            "}\n"
        )
        first = self.run_fmt([], source)
        self.assertEqual(first.returncode, 0, first.stderr)
        out = first.stdout
        self.assertIn("type Cb = fn(a: i64, b: i64) -> i64;\n", out)
        self.assertIn("    fn get(self: S, idx: usize, inout acc: i64, sink tag: i64) -> i64 {\n", out)
        self.assertIn("subscript at(self: S, idx: usize) -> i64 where requires(idx < 10) {\n", out)
        self.assertIn("fn helper(x: i64, in_val: i64) -> i64 using (alloc: Allocator, inout ring: IoRing) {\n", out)
        self.assertIn("    let f = fn(y: i64) -> i64 => y + 1;\n", out)
        self.assertIn("    for i in 0..10 {\n", out)
        self.assertIn("    let r1 = foo(x, in_val);\n", out)
        self.assertIn("    let r2 = foo.[i64](x);\n", out)
        self.assertIn("    let r3 = s.bar(x, inout acc, sink tag);\n", out)
        self.assertIn("    let r4 = get_fn()(x);\n", out)
        self.assertIn("    let r5 = outer(x, inner(x));\n", out)
        self.assertIn("    let r6 = foo( /* c1 */ /* c2 */ x);\n", out)
        self.assertIn("    return f(x) + r1 + r2 + r3 + r4 + r5 + r6;\n", out)
        # Idempotency check
        second = self.run_fmt([], out)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout, out)

    def test_check_rejects_deprecated_in_and_write_normalizes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fermix_fmt_route_a_") as tmp:
            path = Path(tmp) / "legacy_in.fmx"
            raw = (
                "module legacy_in;\n"
                "fn f(in x: i64) -> i64 {\n"
                "    return g(in x);\n"
                "}\n"
            )
            path.write_text(raw, encoding="utf-8")

            check_bad = self.run_fmt(["--check", str(path)])
            self.assertEqual(check_bad.returncode, 1)

            write_proc = self.run_fmt(["--write", str(path)])
            self.assertEqual(write_proc.returncode, 0, write_proc.stderr)
            formatted = path.read_text(encoding="utf-8")
            self.assertEqual(
                formatted,
                "module legacy_in;\nfn f(x: i64) -> i64 {\n    return g(x);\n}\n",
            )

            check_ok = self.run_fmt(["--check", str(path)])
            self.assertEqual(check_ok.returncode, 0, check_ok.stderr)

    def test_formats_multiline_where_clause_per_spec(self) -> None:
        source = (
            "module ml_where;\n"
            "fn copy_window[T](\n"
            "    src: [T],\n"
            "    inout dst: [T],\n"
            "    n: usize,\n"
            ") -> unit\n"
            "where\n"
            "T: Copy,\n"
            "requires n <= src.len, // bound 1\n"
            "requires(n <= dst.len),\n"
            "ensures(dst.len >= n),\n"
            "{\n"
            "    return;\n"
            "}\n"
            "impl Box {\n"
            "    fn ok[T](x: T) -> T\n"
            "        where\n"
            "        T: Copy,\n"
            "        requires(true),\n"
            "    {\n"
            "        return x;\n"
            "    }\n"
            "}\n"
            "fn single(x: i64) -> i64 where requires(x > 0), ensures(result > 0) {\n"
            "    return x;\n"
            "}\n"
        )
        first = self.run_fmt([], source)
        self.assertEqual(first.returncode, 0, first.stderr)
        expected = (
            "module ml_where;\n"
            "fn copy_window[T](\n"
            "    src: [T],\n"
            "    inout dst: [T],\n"
            "    n: usize,\n"
            "    ) -> unit\n"
            "    where\n"
            "        T: Copy,\n"
            "        requires(n <= src.len), // bound 1\n"
            "        requires(n <= dst.len),\n"
            "        ensures(dst.len >= n),\n"
            "{\n"
            "    return;\n"
            "}\n"
            "impl Box {\n"
            "    fn ok[T](x: T) -> T\n"
            "        where\n"
            "            T: Copy,\n"
            "            requires(true),\n"
            "    {\n"
            "        return x;\n"
            "    }\n"
            "}\n"
            "fn single(x: i64) -> i64 where requires(x > 0), ensures(result > 0) {\n"
            "    return x;\n"
            "}\n"
        )
        self.assertEqual(first.stdout, expected)
        # Idempotency check
        second = self.run_fmt([], first.stdout)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout, first.stdout)


if __name__ == "__main__":
    unittest.main()
