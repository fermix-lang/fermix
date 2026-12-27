"""End-to-end Stage-1 tests for `sink fn` escaping owned closures and LIFO drop."""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase, asan_env as _asan_env, run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, asan_env as _asan_env, run_cmd as _run


class Stage1EscapingClosuresTests(Stage1TestCase):
    work_prefix = "fmx_stage1_owned_cl_"

    def _check(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        return self.check_fmx(name, source)

    def _compile_emit_run(
        self, name: str, source: str, extra_c_harness: str | None = None
    ) -> tuple[str, subprocess.CompletedProcess[str]]:
        return self.check_emit_compile_run(
            name,
            source,
            link_runtime=False,
            sanitize="address,undefined",
            extra_c_harness=extra_c_harness,
        )

    def test_escaping_owned_closure_factory_and_lifo_drop(self) -> None:
        src = """module test_owned_cl;

struct Token {
    tag: i64,
    val: i64,
}

impl Drop for Token {
    fn drop(sink self: Token) using (IO) {
        @print("drop:");
        @print(self.tag);
        @print(";");
    }
}

fn make_adder(scale: i64) -> sink fn(i64) -> i64 using (IO, Alloc) {
    let first: Token = Token.{ tag: 101, val: 10 };
    let second: Token = Token.{ tag: 202, val: 20 };
    return sink [first, second, scale] fn(x: i64) -> i64 {
        return (first.val + second.val + x) * scale;
    };
}

fn run_once() -> i64 using (IO, Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(3);
    let r1: i64 = f(5);
    let r2: i64 = f(10);
    return r1 + r2;
}

fn main() -> i64 using (IO, Alloc) {
    let total: i64 = run_once();
    @assert(total == (35 * 3 + 40 * 3));
    @print("total:");
    @print(total);
    return 0;
}
"""
        c_text, run_res = self._compile_emit_run("owned_cl_lifo", src)
        self.assertIn("typedef struct FmxClosureVTable", c_text)
        self.assertIn("typedef struct FmxOwnedClosure", c_text)
        self.assertIn("sizeof(FmxOwnedClosure) == 2 * sizeof(void *)", c_text)
        self.assertIn("__fmx_ocl_drop(&f);", c_text)
        self.assertIn("__fmx_cl_drop_", c_text)
        self.assertIn("_fmx_heap_backed", c_text)
        # Strict LIFO order: second (202) MUST be dropped before first (101)
        self.assertIn("drop:202;drop:101;", run_res.stdout.replace("\n", "").replace(" ", ""))
        self.assertIn("total:225", run_res.stdout.replace("\n", "").replace(" ", ""))

    def test_escaping_closure_double_drop_idempotent_under_asan(self) -> None:
        src = """module test_double_drop;

struct Item {
    id: i64,
}

impl Drop for Item {
    fn drop(sink self: Item) using (IO) {
        @print("D");
        @print(self.id);
    }
}

fn make_cl(a: i64) -> sink fn(i64) -> i64 using (IO, Alloc) {
    let item: Item = Item.{ id: a };
    return sink [item] fn(x: i64) -> i64 {
        return item.id + x;
    };
}

fn main() -> i64 {
    return 0;
}
"""
        # Verify generated __fmx_ocl_drop is idempotent when invoked twice directly
        fmx = self.work / "double_drop.fmx"
        c_file = self.work / "double_drop.c"
        bin_file = self.work / "double_drop"
        fmx.write_text(src, encoding="utf-8")
        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"{chk.stdout}\n{chk.stderr}")
        em = _run([str(self.fermix1), "emit", str(fmx), str(c_file)])
        self.assertEqual(em.returncode, 0, f"{em.stdout}\n{em.stderr}")
        c_text = c_file.read_text(encoding="utf-8")
        # Append a C driver calling make_cl, invoking twice, and calling __fmx_ocl_drop twice
        harness = """
int fmx_double_drop_check(void) {
    FmxOwnedClosure c = make_cl(42);
    int64_t v = ((const FmxClosureVTable_i64_i64 *)c.vtable)->call(c.env, 8);
    if (v != 50) return 1;
    __fmx_ocl_drop(&c);
    __fmx_ocl_drop(&c);
    if (c.env != NULL) return 2;
    return 0;
}
"""
        c_text = c_text.replace("return 0;\n}", "return fmx_double_drop_check();\n}", 1)
        c_text = c_text.replace("int main(int argc, char **argv)", harness + "\nint main(int argc, char **argv)", 1)
        c_file.write_text(c_text, encoding="utf-8")
        cc_res = _run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                str(c_file),
                "-o",
                str(bin_file),
            ]
        )
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}")
        run_res = _run([str(bin_file)], env=_asan_env())
        self.assertEqual(run_res.returncode, 0, f"{run_res.stdout}\n{run_res.stderr}")
        # Dropped exactly ONCE even though __fmx_ocl_drop was called twice
        self.assertEqual(run_res.stdout.replace("\n", "").replace(" ", ""), "D42")

    def test_zero_capture_escaping_closure_no_malloc(self) -> None:
        src = """module test_zero_cap;

fn make_inc() -> sink fn(i64) -> i64 {
    return sink fn(x: i64) -> i64 {
        return x + 1;
    };
}

fn main() -> i64 {
    let f: sink fn(i64) -> i64 = make_inc();
    @assert(f(41) == 42);
    @assert(f(99) == 100);
    return 0;
}
"""
        c_text, _ = self._compile_emit_run("zero_cap_owned_cl", src)
        self.assertIn("FmxOwnedClosure", c_text)
        self.assertNotIn("malloc(", c_text)

    def test_e1002_use_after_sink_capture_rejected(self) -> None:
        src = """module test_e1002_cl;

struct Res {
    v: i64,
}

fn bad() -> i64 using (Alloc) {
    let r: Res = Res.{ v: 7 };
    let f: sink fn(i64) -> i64 = sink [r] fn(x: i64) -> i64 {
        return r.v + x;
    };
    return r.v + f(1);
}
"""
        res = self._check("neg_e1002_cl", src)
        self.assertNotEqual(res.returncode, 0, "Expected E1002 rejection for use-after-sink capture")
        self.assertIn("E1002", res.stdout + res.stderr)

    def test_e1004_escaping_stack_closure_rejected(self) -> None:
        src = """module test_e1004_cl;

fn bad(k: i64) -> fn(i64) -> i64 {
    return fn(x: i64) -> i64 => x + k;
}
"""
        res = self._check("neg_e1004_cl", src)
        self.assertNotEqual(res.returncode, 0, "Expected E1004 rejection for escaping stack closure")
        self.assertIn("E1004", res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
