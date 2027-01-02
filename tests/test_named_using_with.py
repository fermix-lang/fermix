"""End-to-end Stage-2 tests for named value `using(...)` capabilities and `with(...)` scoped providers (Issue #533)."""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class NamedUsingWithTests(Stage1TestCase):
    work_prefix = "fmx_named_using_with_"

    def _compile_emit_run(self, name: str, source: str) -> tuple[str, subprocess.CompletedProcess[str]]:
        return self.check_emit_compile_run(
            name,
            source,
            link_runtime=False,
            sanitize="address,undefined",
        )

    # ---- Positive tests ----

    def test_concrete_fake_clock_and_mem_fs_trailing_c23_params(self) -> None:
        src = """struct FakeClock {
    now: i64,
}

struct MemFs {
    writes: i64,
    last_ts: i64,
}

fn read_time() -> i64 using(clock: FakeClock) {
    return clock.now;
}

fn record_event(delta: i64) -> i64 using(clock: FakeClock, inout fs: MemFs) {
    let ts: i64 = read_time();
    fs.writes = fs.writes + delta;
    fs.last_ts = ts;
    return fs.writes * 1000 + ts;
}

fn main() -> i32 {
    let fake_clock: FakeClock = FakeClock.{ now: 42 };
    var mem_fs: MemFs = MemFs.{ writes: 1, last_ts: 0 };
    var res: i64 = 0;
    with(clock = fake_clock, fs = inout mem_fs) {
        res = record_event(2);
    }
    if res != 3042 { return 1; }
    if mem_fs.writes != 3 { return 2; }
    if mem_fs.last_ts != 42 { return 3; }
    return 0;
}
"""
        c_src, run_res = self._compile_emit_run("concrete_test_doubles", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        # Verify deterministic trailing C23 parameters (by-value for read-only, pointer for inout)
        # and zero hidden TLS / globals for capabilities.
        self.assertNotIn("_Thread_local", c_src)
        self.assertNotIn("__thread", c_src)
        self.assertIn("MemFs * FMX_RESTRICT fs", c_src)
        self.assertIn("FakeClock clock", c_src)

    def test_multi_hop_transitive_threading(self) -> None:
        src = """struct FakeClock {
    t: i64,
}

struct MemFs {
    sum: i64,
}

fn leaf(v: i64) -> i64 using(clock: FakeClock, inout fs: MemFs) {
    let inc: i64 = clock.t + v;
    fs.sum = fs.sum + inc;
    return fs.sum;
}

fn mid(v: i64) -> i64 using(clock: FakeClock, inout fs: MemFs) {
    return leaf(v) + leaf(v + 1);
}

fn outer(v: i64) -> i64 using(clock: FakeClock, inout fs: MemFs) {
    return mid(v);
}

fn main() -> i32 {
    let c: FakeClock = FakeClock.{ t: 10 };
    var f: MemFs = MemFs.{ sum: 0 };
    var out: i64 = 0;
    with(clock = c, fs = inout f) {
        out = outer(5);
    }
    // First leaf(5): sum = 15, returns 15
    // Second leaf(6): sum = 15 + 16 = 31, returns 31
    // Total: 15 + 31 = 46
    if out != 46 { return 1; }
    if f.sum != 31 { return 2; }
    return 0;
}
"""
        _, run_res = self._compile_emit_run("multi_hop_threading", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)

    def test_nested_with_lexical_shadowing(self) -> None:
        src = """struct FakeClock {
    now: i64,
}

fn current_ms() -> i64 using(clock: FakeClock) {
    return clock.now;
}

fn main() -> i32 {
    let c1: FakeClock = FakeClock.{ now: 100 };
    let c2: FakeClock = FakeClock.{ now: 250 };
    var a: i64 = 0;
    var b: i64 = 0;
    var c: i64 = 0;
    with(clock = c1) {
        a = current_ms();
        with(clock = c2) {
            b = current_ms();
        }
        c = current_ms();
    }
    if a != 100 { return 1; }
    if b != 250 { return 2; }
    if c != 100 { return 3; }
    return 0;
}
"""
        _, run_res = self._compile_emit_run("nested_with_shadowing", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)

    def test_dyn_interface_named_capability(self) -> None:
        src = """interface Clock {
    fn now_ms(self: Self, offset: i64) -> i64;
}

struct FixedClock {
    base: i64,
}

impl Clock for FixedClock {
    fn now_ms(self: FixedClock, offset: i64) -> i64 {
        return self.base + offset;
    }
}

struct ScaledClock {
    base: i64,
    mult: i64,
}

impl Clock for ScaledClock {
    fn now_ms(self: ScaledClock, offset: i64) -> i64 {
        return self.base + offset * self.mult;
    }
}

fn read_offset(off: i64) -> i64 using(clock: dyn Clock) {
    return clock.now_ms(off);
}

fn main() -> i32 {
    let fc: FixedClock = FixedClock.{ base: 100 };
    let sc: ScaledClock = ScaledClock.{ base: 10, mult: 5 };
    let df: dyn Clock = fc;
    let ds: dyn Clock = sc;
    var r1: i64 = 0;
    var r2: i64 = 0;
    with(clock = df) {
        r1 = read_offset(7);
    }
    with(clock = ds) {
        r2 = read_offset(7);
    }
    if r1 != 107 { return 1; }
    if r2 != 45 { return 2; }
    return 0;
}
"""
        _, run_res = self._compile_emit_run("dyn_interface_cap", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)

    def test_mixed_named_cap_and_anonymous_permission_tag(self) -> None:
        src = """extern "C" fn labs(x: i64) -> i64;

struct FakeClock {
    now: i64,
}

fn read_checked(x: i64) -> i64 using(clock: FakeClock, FFI) {
    return clock.now + labs(x);
}

fn main() -> i32 using(FFI) {
    let c: FakeClock = FakeClock.{ now: 20 };
    var out: i64 = 0;
    with(clock = c) {
        out = read_checked(0 - 22);
    }
    if out != 42 { return 1; }
    return 0;
}
"""
        c_src, run_res = self._compile_emit_run("mixed_named_and_tag", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        self.assertIn("FakeClock clock", c_src)

    # ---- Negative tests ----

    def test_missing_required_named_capability_rejected(self) -> None:
        src = """struct FakeClock {
    now: i64,
}

fn read_time() -> i64 using(clock: FakeClock) {
    return clock.now;
}

fn main() -> i32 {
    let t: i64 = read_time();
    if t > 0 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("missing_named_cap", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E2001", proc.stderr + proc.stdout)

    def test_missing_inout_at_with_site_rejected(self) -> None:
        src = """struct MemFs {
    writes: i64,
}

fn bump() -> i64 using(inout fs: MemFs) {
    fs.writes = fs.writes + 1;
    return fs.writes;
}

fn main() -> i32 {
    var f: MemFs = MemFs.{ writes: 0 };
    var r: i64 = 0;
    with(fs = f) {
        r = bump();
    }
    if r == 1 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("missing_inout_with", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("inout", proc.stderr + proc.stdout)

    def test_e1003_explicit_and_implicit_inout_alias_rejected(self) -> None:
        src = """struct MemFs {
    writes: i64,
}

fn alias_bump(inout target: MemFs) -> i64 using(inout fs: MemFs) {
    target.writes = target.writes + 1;
    fs.writes = fs.writes + 1;
    return target.writes;
}

fn main() -> i32 {
    var f: MemFs = MemFs.{ writes: 0 };
    var r: i64 = 0;
    with(fs = inout f) {
        r = alias_bump(inout f);
    }
    if r > 0 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("e1003_explicit_implicit_alias", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E1003", proc.stderr + proc.stdout)

    def test_e1003_duplicate_inout_in_with_header_rejected(self) -> None:
        src = """struct MemFs {
    writes: i64,
}

fn touch_both() -> i64 using(inout fs1: MemFs, inout fs2: MemFs) {
    fs1.writes = fs1.writes + 1;
    fs2.writes = fs2.writes + 1;
    return fs1.writes;
}

fn main() -> i32 {
    var f: MemFs = MemFs.{ writes: 0 };
    var r: i64 = 0;
    with(fs1 = inout f, fs2 = inout f) {
        r = touch_both();
    }
    if r > 0 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("e1003_dup_inout_with", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E1003", proc.stderr + proc.stdout)

    def test_e2008_unused_named_capability_rejected(self) -> None:
        src = """struct FakeClock {
    now: i64,
}

fn ignores_clock(x: i64) -> i64 using(clock: FakeClock) {
    return x + 1;
}

fn main() -> i32 {
    let c: FakeClock = FakeClock.{ now: 7 };
    var r: i64 = 0;
    with(clock = c) {
        r = ignores_clock(5);
    }
    if r == 6 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("e2008_unused_named_cap", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E2008", proc.stderr + proc.stdout)

    def test_cross_module_named_using_with(self) -> None:
        self.write_file(
            "cap_mod.fmx",
            """module cap_mod;

pub struct Counter {
    pub val: i64,
}

pub fn bump(delta: i64) -> i64 using(inout c: Counter) {
    c.val = c.val + delta;
    return c.val;
}
""",
        )
        main_src = """module xmod_main;

import cap_mod;

fn main() -> i32 {
    var ctr: Counter = Counter.{ val: 10 };
    var out: i64 = 0;
    with(c = inout ctr) {
        out = bump(7);
    }
    if out != 17 || ctr.val != 17 { return 1; }
    return 0;
}
"""
        c_src, run_res = self._compile_emit_run("xmod_main", main_src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        self.assertIn("Counter * FMX_RESTRICT c", c_src)

    def test_stack_closure_named_using_with(self) -> None:
        src = """module cl_using_test;

struct Config {
    mul: i64,
}

fn apply(x: i64, f: fn(i64) -> i64 using(cfg: Config)) -> i64 using(cfg: Config) {
    return f(x);
}

fn main() -> i32 {
    let k: i64 = 3;
    let c: Config = Config.{ mul: 10 };
    var out: i64 = 0;
    with(cfg = c) {
        out = apply(4, fn(v: i64) -> i64 using(cfg: Config) => v * cfg.mul + k);
    }
    if out != 43 { return 1; }
    return 0;
}
"""
        c_src, run_res = self._compile_emit_run("stack_cl_named_using", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        self.assertIn("Config cfg", c_src)

    def test_e1004_with_binding_escape_rejected(self) -> None:
        src = """struct FakeClock {
    now: i64,
}

fn escape_clock() -> FakeClock {
    let c: FakeClock = FakeClock.{ now: 9 };
    with(clock = c) {
        return c;
    }
}

fn main() -> i32 {
    let x: FakeClock = escape_clock();
    if x.now == 9 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("e1004_with_escape", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E1004", proc.stderr + proc.stdout)


if __name__ == "__main__":
    unittest.main()
