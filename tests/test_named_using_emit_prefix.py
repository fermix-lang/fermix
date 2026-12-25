"""Native Stage-1 emitter regression tests for #615 Slice 1A.

`loader.fmx`'s `desugar_named_using_with_src` currently only rewrites top-level
`fn` declarations; `subscript` declarations flow directly into Stage-1's
`emit_c23_types.fmx` (`register_param_locals`, `using_clause_has_named_params`,
`emit_named_using_params`) and `emit_expr_calls.fmx` (`emit_call_args_from`).

This test verifies that the native emitter handles:
1. Canonical prefix `inout name: T` -> `T * FMX_RESTRICT name`
2. Legacy prefix `in name: T` -> `const T * FMX_RESTRICT name`
3. Route A read-only `name: T` -> `T name` (by value)
4. Legacy postfix `name: inout T` / `name: in T`
5. Mixed permission tags + named capabilities (e.g. `using(IO, inout ring: IoRing)`)
   without turning permission tags into C23 parameters.
"""

from __future__ import annotations

import os
import re
import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class NamedUsingEmitPrefixTests(Stage1TestCase):
    work_prefix = "fmx_named_using_emit_prefix_"

    def _emit_compile_run(self, name: str, source: str) -> tuple[str, subprocess.CompletedProcess[str]]:
        return self.check_emit_compile_run(
            name,
            source,
            link_runtime=False,
            sanitize=None if os.name == "nt" else "address,undefined",
        )

    def test_prefix_inout_in_and_route_a_ro_native_emit(self) -> None:
        src = """struct IoRing {
    val: i64,
}

struct Cfg {
    base: i64,
}

subscript ring_slot(idx: i64) -> inout i64 using(inout ring: IoRing) {
    if idx == 0 {
        yield inout ring.val;
    }
    yield inout ring.val;
}

subscript cfg_base_in(idx: i64) -> i64 using(in cfg: Cfg) {
    yield cfg.base + idx;
}

subscript cfg_base_ro(idx: i64) -> i64 using(cfg: Cfg) {
    yield cfg.base + idx;
}

fn main() -> i32 {
    var ring: IoRing = IoRing.{ val: 10 };
    let cfg: Cfg = Cfg.{ base: 100 };
    ring_slot(0) = 42;
    let a: i64 = cfg_base_in(5);
    let b: i64 = cfg_base_ro(7);
    if ring.val != 42 { return 1; }
    if a != 105 { return 2; }
    if b != 107 { return 3; }
    return 0;
}
"""
        c_src, run_res = self._emit_compile_run("prefix_modes", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        self.assertIsNone(re.search(r"\binout\b", c_src), "inout leaked into C23 output")
        self.assertIn("IoRing * FMX_RESTRICT ring", c_src)
        self.assertIn("const Cfg * FMX_RESTRICT cfg", c_src)
        self.assertIn("Cfg cfg", c_src)
        self.assertIn("ring_slot(0, &ring)", c_src)
        self.assertIn("cfg_base_in(5, &cfg)", c_src)
        self.assertIn("cfg_base_ro(7, cfg)", c_src)

    def test_legacy_postfix_inout_and_in_preserved(self) -> None:
        src = """struct Counter {
    n: i64,
}

subscript cnt_mut(idx: i64) -> inout i64 using(cnt: inout Counter) {
    if idx == 0 {
        yield inout cnt.n;
    }
    yield inout cnt.n;
}

subscript cnt_in(idx: i64) -> i64 using(cnt: in Counter) {
    yield cnt.n + idx;
}

fn main() -> i32 {
    var cnt: Counter = Counter.{ n: 3 };
    cnt_mut(0) = 20;
    if cnt.n != 20 { return 1; }
    if cnt_in(2) != 22 { return 2; }
    return 0;
}
"""
        c_src, run_res = self._emit_compile_run("legacy_postfix", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        self.assertIsNone(re.search(r"\binout\b", c_src), "inout leaked into C23 output")
        self.assertIn("Counter * FMX_RESTRICT cnt", c_src)
        self.assertIn("const Counter * FMX_RESTRICT cnt", c_src)
        self.assertIn("cnt_mut(0, &cnt)", c_src)
        self.assertIn("cnt_in(2, &cnt)", c_src)

    def test_mixed_permission_tags_and_prefix_named_cap(self) -> None:
        src = """extern "C" fn abs(x: i32) -> i32;

struct IoRing {
    val: i64,
}

subscript tagged_ring(idx: i64) -> inout i64 using(FFI, inout ring: IoRing) {
    let unused_check: i32 = abs(0);
    if idx == unused_check as i64 {
        yield inout ring.val;
    }
    yield inout ring.val;
}

subscript trailing_tag_ring(idx: i64) -> i64 using(ring: IoRing, FFI) {
    let off: i32 = abs(idx as i32);
    yield ring.val + off as i64;
}

fn main() -> i32 using(FFI) {
    var ring: IoRing = IoRing.{ val: 1 };
    tagged_ring(0) = 9;
    let total: i64 = trailing_tag_ring(0 - 3);
    if ring.val != 9 { return 1; }
    if total != 12 { return 2; }
    return 0;
}
"""
        c_src, run_res = self._emit_compile_run("mixed_tags", src)
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        self.assertIn("IoRing * FMX_RESTRICT ring", c_src)
        self.assertIn("IoRing ring", c_src)
        self.assertNotRegex(c_src, r"\bFFI\b")
        self.assertIn("tagged_ring(0, &ring)", c_src)
        self.assertIn("trailing_tag_ring(", c_src)
        self.assertIn(", ring)", c_src)


if __name__ == "__main__":
    unittest.main()
