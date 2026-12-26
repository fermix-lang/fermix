"""End-to-end Stage-1 tests for anonymous type-based `with(...)` bindings,
nested `with(...)` shadowing/restoration, and generic `fn` named `using(...)`
forwarding (Issue #615).
"""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class NamedUsingGenericAndAnonWithTests(Stage1TestCase):
    work_prefix = "fmx_named_using_gen_anon_"

    def _compile_emit_run(self, name: str, source: str) -> tuple[str, subprocess.CompletedProcess[str]]:
        return self.check_emit_compile_run(
            name,
            source,
            link_runtime=False,
            sanitize="address,undefined",
        )

    # ---- Positive tests ----

    def test_anonymous_type_based_with_binding(self) -> None:
        src = """struct Counter {
    val: i64,
}

struct Config {
    mul: i64,
}

fn add_mul(x: i64) -> i64 using(c: Config, inout ctr: Counter) {
    ctr.val = ctr.val + x * c.mul;
    return ctr.val;
}

fn main() -> i32 {
    let cfg: Config = Config.{ mul: 3 };
    var ctr: Counter = Counter.{ val: 10 };
    var out: i64 = 0;
    with(cfg, inout ctr) {
        out = add_mul(4);
    }
    if out != 22 { return 1; }
    if ctr.val != 22 { return 2; }
    return 0;
}
"""
        c_src, run_res = self._compile_emit_run("anon_type_based_with", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        self.assertNotIn("_Thread_local", c_src)
        self.assertNotIn("__thread", c_src)
        self.assertIn("Counter * FMX_RESTRICT ctr", c_src)
        self.assertIn("Config c", c_src)

    def test_nested_anonymous_with_shadowing_and_restore(self) -> None:
        src = """struct Counter {
    val: i64,
}

fn inc(d: i64) -> i64 using(inout c: Counter) {
    c.val = c.val + d;
    return c.val;
}

fn main() -> i32 {
    var outer: Counter = Counter.{ val: 1 };
    var inner: Counter = Counter.{ val: 100 };
    var a: i64 = 0;
    var b: i64 = 0;
    var c_out: i64 = 0;
    with(inout outer) {
        a = inc(2);
        with(inout inner) {
            b = inc(5);
        }
        c_out = inc(10);
    }
    if a != 3 { return 1; }
    if b != 105 { return 2; }
    if c_out != 13 { return 3; }
    if outer.val != 13 { return 4; }
    if inner.val != 105 { return 5; }
    return 0;
}
"""
        _, run_res = self._compile_emit_run("nested_anon_with_shadow", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)

    def test_nested_named_inout_with_shadowing_and_restore(self) -> None:
        src = """struct Counter {
    val: i64,
}

fn inc(d: i64) -> i64 using(inout c: Counter) {
    c.val = c.val + d;
    return c.val;
}

fn main() -> i32 {
    var outer: Counter = Counter.{ val: 1 };
    var inner: Counter = Counter.{ val: 100 };
    var a: i64 = 0;
    var b: i64 = 0;
    var c_out: i64 = 0;
    with(c = inout outer) {
        a = inc(2);
        with(c = inout inner) {
            b = inc(5);
        }
        c_out = inc(10);
    }
    if a != 3 { return 1; }
    if b != 105 { return 2; }
    if c_out != 13 { return 3; }
    if outer.val != 13 { return 4; }
    if inner.val != 105 { return 5; }
    return 0;
}
"""
        _, run_res = self._compile_emit_run("nested_named_inout_shadow", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)

    def test_mixed_named_outer_and_anonymous_inner_shadowing(self) -> None:
        src = """struct Counter {
    val: i64,
}

fn inc(d: i64) -> i64 using(inout c: Counter) {
    c.val = c.val + d;
    return c.val;
}

fn main() -> i32 {
    var outer: Counter = Counter.{ val: 20 };
    var inner: Counter = Counter.{ val: 200 };
    var r1: i64 = 0;
    var r2: i64 = 0;
    var r3: i64 = 0;
    with(c = inout outer) {
        r1 = inc(1);
        with(inout inner) {
            r2 = inc(7);
        }
        r3 = inc(3);
    }
    if r1 != 21 { return 1; }
    if r2 != 207 { return 2; }
    if r3 != 24 { return 3; }
    if outer.val != 24 { return 4; }
    if inner.val != 207 { return 5; }
    return 0;
}
"""
        _, run_res = self._compile_emit_run("mixed_named_anon_shadow", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)

    def test_generic_fn_named_using_forwarding_named_and_anon_with(self) -> None:
        src = """struct Counter {
    val: i64,
}

fn bump[T](x: T, d: i64) -> i64 using(inout c: Counter) {
    let _ignore: T = x;
    c.val = c.val + d;
    return c.val;
}

fn main() -> i32 {
    var ctr1: Counter = Counter.{ val: 10 };
    var ctr2: Counter = Counter.{ val: 50 };
    let a: i64 = 1;
    let b: bool = true;
    var r1: i64 = 0;
    var r2: i64 = 0;
    var r3: i64 = 0;
    var r4: i64 = 0;
    with(c = inout ctr1) {
        r1 = bump(a, 5);
        with(inout ctr2) {
            r2 = bump(b, 7);
        }
        r3 = bump(b, 3);
    }
    with(inout ctr2) {
        r4 = bump(a, 11);
    }
    if r1 != 15 { return 1; }
    if r2 != 57 { return 2; }
    if r3 != 18 { return 3; }
    if r4 != 68 { return 4; }
    if ctr1.val != 18 { return 5; }
    if ctr2.val != 68 { return 6; }
    return 0;
}
"""
        c_src, run_res = self._compile_emit_run("generic_named_using_fwd", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        self.assertIn("bump__i64(", c_src)
        self.assertIn("bump__bool(", c_src)

    # ---- Negative tests ----

    def test_anon_with_missing_inout_rejected(self) -> None:
        src = """struct Counter {
    val: i64,
}

fn inc(d: i64) -> i64 using(inout c: Counter) {
    c.val = c.val + d;
    return c.val;
}

fn main() -> i32 {
    var ctr: Counter = Counter.{ val: 0 };
    var r: i64 = 0;
    with(ctr) {
        r = inc(1);
    }
    if r == 1 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("anon_missing_inout", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("inout", proc.stderr + proc.stdout)

    def test_anon_with_duplicate_inout_alias_rejected(self) -> None:
        src = """struct Counter {
    val: i64,
}

fn inc(d: i64) -> i64 using(inout c: Counter) {
    c.val = c.val + d;
    return c.val;
}

fn main() -> i32 {
    var ctr: Counter = Counter.{ val: 0 };
    var r: i64 = 0;
    with(inout ctr, inout ctr) {
        r = inc(1);
    }
    if r == 1 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("anon_dup_inout", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E1003", proc.stderr + proc.stdout)

    def test_anon_with_explicit_and_implicit_inout_alias_rejected(self) -> None:
        src = """struct Counter {
    val: i64,
}

fn alias_inc(inout target: Counter) -> i64 using(inout c: Counter) {
    target.val = target.val + 1;
    c.val = c.val + 1;
    return target.val;
}

fn main() -> i32 {
    var ctr: Counter = Counter.{ val: 0 };
    var r: i64 = 0;
    with(inout ctr) {
        r = alias_inc(inout ctr);
    }
    if r > 0 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("anon_explicit_implicit_alias", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E1003", proc.stderr + proc.stdout)

    def test_anon_with_wrong_type_rejected(self) -> None:
        src = """struct Counter {
    val: i64,
}

struct Config {
    mul: i64,
}

fn inc(d: i64) -> i64 using(inout c: Counter) {
    c.val = c.val + d;
    return c.val;
}

fn main() -> i32 {
    var cfg: Config = Config.{ mul: 2 };
    var r: i64 = 0;
    with(inout cfg) {
        r = inc(1);
    }
    if r > 0 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("anon_wrong_type", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E2001", proc.stderr + proc.stdout)

    def test_anon_with_escape_rejected(self) -> None:
        src = """struct Config {
    mul: i64,
}

fn escape_cfg() -> Config {
    let cfg: Config = Config.{ mul: 9 };
    with(cfg) {
        return cfg;
    }
}

fn main() -> i32 {
    let x: Config = escape_cfg();
    if x.mul == 9 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("anon_with_escape", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E1004", proc.stderr + proc.stdout)


if __name__ == "__main__":
    unittest.main()
