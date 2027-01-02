"""End-to-end tests for recursive field Drop after manual impl Drop and auto-Drop for payload enums."""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import EXE_SUFFIX, Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import EXE_SUFFIX, Stage1TestCase
    from _stage1_harness import run_cmd as _run


class DropCompositeAndEnumTests(Stage1TestCase):
    work_prefix = "fmx_drop_composite_enum_"

    def _emit_compile_run(self, name: str, source: str, *, use_sanitizers: bool = True) -> subprocess.CompletedProcess[str]:
        fmx = self.write_file(f"{name}.fmx", source)
        c_file = self.work / f"{name}.c"
        chk = self.run_fmx("check", str(fmx))
        self.assertEqual(chk.returncode, 0, f"{chk.stdout}\n{chk.stderr}")
        em = self.run_fmx("emit", str(fmx), str(c_file))
        self.assertEqual(em.returncode, 0, f"{em.stdout}\n{em.stderr}")
        c_text = c_file.read_text(encoding="utf-8")

        bin_file = self.work / f"{name}{EXE_SUFFIX}"
        flags = [
            self.cc,
            self.c_std,
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-pipe",
        ]
        if use_sanitizers:
            flags.append("-fsanitize=address,undefined")
        flags.extend([str(c_file), "-o", str(bin_file)])

        cc_res = _run(flags)
        if cc_res.returncode != 0 and use_sanitizers and "sanitizer" in (cc_res.stderr or "").lower():
            # Fallback when sanitizer runtime libraries are unavailable in the host toolchain.
            return self._emit_compile_run(name, source, use_sanitizers=False)
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}\n{c_text}")

        run_res = _run([str(bin_file)])
        self.assertEqual(run_res.returncode, 0, f"exit={run_res.returncode}\n{run_res.stdout}\n{run_res.stderr}")
        return run_res

    def test_manual_drop_then_fields_lifo_and_early_return(self) -> None:
        src = """module test_manual_drop_fields;

static var g_log: [i64; 16] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
static var g_len: usize = 0;

fn push_log(v: i64) using (Mem) {
    raw(Mem) {
        if g_len < 16 {
            g_log[g_len] = v;
            g_len += 1;
        }
    }
}

struct Tracked {
    id: i64,
}

impl Drop for Tracked {
    fn drop(sink self: Tracked) using (Mem) {
        push_log(self.id);
    }
}

struct Outer {
    id: i64,
    skip: bool,
    a: Tracked,
    b: Tracked,
}

impl Drop for Outer {
    fn drop(sink s: Outer) using (Mem) {
        if s.skip {
            return;
        }
        push_log(s.id);
    }
}

fn run_normal() using (Mem) {
    let o: Outer = Outer.{
        id: 100,
        skip: false,
        a: Tracked.{ id: 1 },
        b: Tracked.{ id: 2 },
    };
}

fn run_early_return() using (Mem) {
    let o: Outer = Outer.{
        id: 200,
        skip: true,
        a: Tracked.{ id: 3 },
        b: Tracked.{ id: 4 },
    };
}

fn main() -> i32 using (Mem) {
    raw(Mem) {
        g_len = 0;
    }
    run_normal();
    var ok1: bool = false;
    raw(Mem) {
        ok1 = g_len == 3 && g_log[0] == 100 && g_log[1] == 2 && g_log[2] == 1;
        g_len = 0;
    }
    if !ok1 {
        return 1;
    }

    run_early_return();
    var ok2: bool = false;
    raw(Mem) {
        ok2 = g_len == 2 && g_log[0] == 4 && g_log[1] == 3;
    }
    if !ok2 {
        return 2;
    }
    return 0;
}
"""
        self._emit_compile_run("manual_drop_fields", src)

    def test_enum_auto_drop_and_nested_composites(self) -> None:
        src = """module test_enum_auto_drop;

static var g_log: [i64; 16] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
static var g_len: usize = 0;

fn push_log(v: i64) using (Mem) {
    raw(Mem) {
        if g_len < 16 {
            g_log[g_len] = v;
            g_len += 1;
        }
    }
}

struct Tracked {
    id: i64,
}

impl Drop for Tracked {
    fn drop(sink self: Tracked) using (Mem) {
        push_log(self.id);
    }
}

enum Holder {
    Empty,
    Num(i64),
    One(Tracked),
    Two(Tracked, Tracked),
    Named { first: Tracked, tag: i64, second: Tracked },
}

struct BoxedHolder {
    inner: Holder,
    tail: Tracked,
}

enum OuterChoice {
    None,
    Wrap(BoxedHolder),
}

fn scope_empty() {
    let e: Holder = Holder.Empty;
}

fn scope_num() {
    let e: Holder = Holder.Num(99);
}

fn scope_one() {
    let e: Holder = Holder.One(Tracked.{ id: 10 });
}

fn scope_two() {
    let e: Holder = Holder.Two(Tracked.{ id: 20 }, Tracked.{ id: 21 });
}

fn scope_named() {
    let e: Holder = Holder.Named.{ first: Tracked.{ id: 30 }, tag: 7, second: Tracked.{ id: 31 } };
}

fn scope_nested() {
    let o: OuterChoice = OuterChoice.Wrap(BoxedHolder.{
        inner: Holder.One(Tracked.{ id: 40 }),
        tail: Tracked.{ id: 41 },
    });
}

fn main() -> i32 using (Mem) {
    raw(Mem) { g_len = 0; }
    scope_empty();
    scope_num();
    var ok0: bool = false;
    raw(Mem) { ok0 = g_len == 0; }
    if !ok0 { return 1; }

    scope_one();
    var ok1: bool = false;
    raw(Mem) { ok1 = g_len == 1 && g_log[0] == 10; g_len = 0; }
    if !ok1 { return 2; }

    scope_two();
    var ok2: bool = false;
    raw(Mem) { ok2 = g_len == 2 && g_log[0] == 21 && g_log[1] == 20; g_len = 0; }
    if !ok2 { return 3; }

    scope_named();
    var ok3: bool = false;
    raw(Mem) { ok3 = g_len == 2 && g_log[0] == 31 && g_log[1] == 30; g_len = 0; }
    if !ok3 { return 4; }

    scope_nested();
    var ok4: bool = false;
    raw(Mem) { ok4 = g_len == 2 && g_log[0] == 41 && g_log[1] == 40; }
    if !ok4 { return 5; }

    return 0;
}
"""
        self._emit_compile_run("enum_auto_drop", src)

    def test_enum_raw_pointer_variant_not_auto_dropped(self) -> None:
        src = """module test_enum_ptr_variant;

static var g_drops: i64 = 0;

struct Tracked {
    id: i64,
}

impl Drop for Tracked {
    fn drop(sink self: Tracked) using (Mem) {
        raw(Mem) {
            g_drops += 1;
        }
    }
}

enum RefOrNone {
    None,
    Ptr(*var Tracked),
}

fn use_ptr(p: *var Tracked) -> bool {
    let r: RefOrNone = RefOrNone.Ptr(p);
    match r {
        RefOrNone.None => { return false; }
        RefOrNone.Ptr(_q) => { return true; }
    }
}

fn main() -> i32 using (Mem) {
    var used: bool = false;
    raw(Mem) {
        used = use_ptr(NULL);
    }
    var ok: bool = false;
    raw(Mem) {
        ok = used && g_drops == 0;
    }
    if !ok {
        return 1;
    }
    return 0;
}
"""
        self._emit_compile_run("enum_ptr_variant", src)


if __name__ == "__main__":
    unittest.main()
