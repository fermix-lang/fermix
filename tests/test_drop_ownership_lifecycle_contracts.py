"""Contract tests for ownership, Drop lifecycle, defer fallthrough, and closure captures."""

from __future__ import annotations

import os
import subprocess
import unittest

from tests._stage1_harness import Stage1TestCase, run_cmd


class TestDropOwnershipLifecycleContracts(Stage1TestCase):
    """Verify Track A P0 ownership and Drop lifecycle invariants."""

    work_prefix = "fmx_drop_life_"
    need_stage1 = True

    def _compile_and_run_c23(self, name: str, source: str, extra_check=None) -> str:
        fmx_path = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        exe_name = f"{name}.exe" if os.name == "nt" else name
        exe_path = self.work / exe_name
        fmx_path.write_text(source, encoding="utf-8")

        chk = run_cmd([str(self.stage1), "check", str(fmx_path)])
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        em = run_cmd([str(self.stage1), str(fmx_path), str(c_path)])
        self.assertEqual(em.returncode, 0, em.stdout + em.stderr)
        c_src = c_path.read_text(encoding="utf-8")
        if extra_check is not None:
            extra_check(c_src)

        cc = os.environ.get("CC", "clang")
        cc_args = [cc, "-std=c23", "-Wall", "-Wextra", "-pedantic-errors", str(c_path), "-o", str(exe_path)]
        comp = subprocess.run(cc_args, capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(comp.returncode, 0, f"C compile failed:\n{comp.stderr}\n{c_src[:2000]}")

        run = subprocess.run([str(exe_path)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(run.returncode, 0, f"runtime exit {run.returncode}: {run.stdout}{run.stderr}")
        return c_src

    def test_unit_fallible_defer_fallthrough_returns_ok(self) -> None:
        clean_src = """module unit_fallible_defer;

enum Err {
    Fail,
}

fn work(flag: bool, inout out_hit: i64) -> unit ! Err {
    defer {
        out_hit += 1;
    }
    if flag {
        fail Err.Fail;
    }
}

fn driver() -> i64 ! Err {
    var hit: i64 = 0;
    work(false, inout hit)?;
    return hit;
}

fn main() -> i32 {
    let v: i64 = driver() catch {
        return 2;
    };
    if v != 1 {
        return 1;
    }
    return 0;
}
"""
        self._compile_and_run_c23(
            "unit_fallible_defer",
            clean_src,
            extra_check=lambda c: self.assertIn("{ .is_ok = 1, .u = { ._unit = 0 } };", c),
        )

    def test_discarded_drop_return_value_is_dropped(self) -> None:
        src = """module discard_drop;

extern "C" fn puts(s: str) -> i32;

struct Res {
    v: i64,
}

impl Drop for Res {
    fn drop(self) using (FFI) {
        puts("dropped");
    }
}

fn make(v: i64) -> Res {
    return Res.{ v: v };
}

fn main() -> i32 {
    make(22);
    return 0;
}
"""
        self._compile_and_run_c23(
            "discard_drop",
            src,
            extra_check=lambda c: (
                self.assertIn("__fmx_discard = make(22);", c),
                self.assertIn("Res_drop(__fmx_discard);", c),
            ),
        )

    def test_unannotated_drop_captured_by_sink_closure(self) -> None:
        src = """module unannotated_drop_cap;

struct Spy {
    v: i64,
}

impl Drop for Spy {
    fn drop(self) {
        let _x: i64 = self.v;
    }
}

fn make_spy(v: i64) -> Spy {
    return Spy.{ v: v };
}

fn main() -> i32 using (Alloc) {
    let spy = make_spy(7);
    let cl: sink fn() -> i64 = sink [spy] fn() -> i64 {
        return spy.v;
    };
    let got: i64 = cl();
    if got != 7 {
        return 1;
    }
    return 0;
}
"""
        self._compile_and_run_c23(
            "unannotated_drop_cap",
            src,
            extra_check=lambda c: (
                self.assertIn("Spy_drop(__fmx_env->spy);", c),
                self.assertIn("(_fmx_drop_spy = false, spy)", c),
            ),
        )

    def test_reassign_owned_closure_uses_ocl_drop(self) -> None:
        src = """module reassign_ocl;

fn make_cl(x: i64) -> sink fn() -> i64 using (Alloc) {
    return sink [x] fn() -> i64 {
        return x;
    };
}

fn main() -> i32 using (Alloc) {
    var f: sink fn() -> i64 = make_cl(1);
    f = make_cl(2);
    if f() != 2 {
        return 1;
    }
    return 0;
}
"""
        self._compile_and_run_c23(
            "reassign_ocl",
            src,
            extra_check=lambda c: (
                self.assertNotIn("sink_drop(", c),
                self.assertIn("__fmx_ocl_drop(&f);", c),
            ),
        )

    def test_impl_drop_inout_self_auto_drop_takes_addr(self) -> None:
        src = """module drop_inout_self;

struct Guard {
    v: i64,
}

impl Drop for Guard {
    fn drop(inout self) {
        self.v = 0;
    }
}

fn make_guard(v: i64) -> Guard {
    return Guard.{ v: v };
}

fn main() -> i32 {
    var g: Guard = make_guard(5);
    g = make_guard(9);
    make_guard(22);
    if g.v != 9 {
        return 1;
    }
    return 0;
}
"""
        self._compile_and_run_c23(
            "drop_inout_self",
            src,
            extra_check=lambda c: (
                self.assertIn("Guard_drop(&g);", c),
                self.assertIn("Guard_drop(&__fmx_discard);", c),
                self.assertNotIn("Guard_drop(g);", c),
            ),
        )

    def test_struct_literal_with_sink_fields(self) -> None:
        src = """module struct_lit_sink;

struct Item {
    v: i64,
}

impl Drop for Item {
    fn drop(self) {
        let _x: i64 = self.v;
    }
}

struct Pair {
    first: Item,
    second: Item,
}

fn main() -> i32 {
    let a = Item.{ v: 1 };
    let b = Item.{ v: 2 };
    let p = Pair.{ first: sink a, second: sink b };
    if p.first.v + p.second.v != 3 {
        return 1;
    }
    return 0;
}
"""
        self._compile_and_run_c23("struct_lit_sink", src)


if __name__ == "__main__":
    unittest.main()
