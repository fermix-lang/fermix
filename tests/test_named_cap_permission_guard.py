"""Regression tests for #615 Slice 2A: named `using(...)` params must never
collide with anonymous permission tags (`IO`, `FFI`, `Mem`, `Alloc`, etc.).

`loader.fmx` rewrites top-level `fn` declarations before `checker_caps.fmx`
and `emit_c23.fmx` run, whereas `subscript`, `impl` methods, and
`type Alias = using(...)` reach Stage-1 capability parsing directly.
"""

from __future__ import annotations

import os
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class NamedCapPermissionGuardTests(Stage1TestCase):
    work_prefix = "fmx_named_cap_perm_guard_"

    def test_named_io_cap_does_not_grant_io_permission(self) -> None:
        src = """struct FakeIo {
    tag: i64,
}

subscript bad_io(idx: i64) -> i64 using(IO: FakeIo) {
    @println("should fail");
    yield IO.tag + idx;
}

fn main() -> i32 {
    let IO: FakeIo = FakeIo.{ tag: 1 };
    let v: i64 = bad_io(0);
    if v == 1 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("named_io_denied", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E2007", proc.stderr + proc.stdout)

    def test_named_prefix_inout_mem_cap_does_not_grant_mem_permission(self) -> None:
        src = """struct Arena {
    size: i64,
}

fn needs_mem(x: i64) -> i64 using(Mem) {
    let _p: *const i64 = @ptr_of(x);
    return x + 1;
}

subscript bad_mem(idx: i64) -> i64 using(inout Mem: Arena) {
    let n: i64 = needs_mem(idx);
    Mem.size = n;
    yield n;
}

fn main() -> i32 {
    var Mem: Arena = Arena.{ size: 0 };
    let v: i64 = bad_mem(1);
    if v == 2 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("named_prefix_inout_mem_denied", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E2007", proc.stderr + proc.stdout)

    def test_named_legacy_postfix_mem_cap_does_not_grant_mem_permission(self) -> None:
        src = """struct Arena {
    size: i64,
}

fn needs_mem(x: i64) -> i64 using(Mem) {
    let _p: *const i64 = @ptr_of(x);
    return x + 1;
}

subscript bad_mem_post(idx: i64) -> i64 using(Mem: inout Arena) {
    let n: i64 = needs_mem(idx);
    Mem.size = n;
    yield n;
}

fn main() -> i32 {
    var Mem: Arena = Arena.{ size: 0 };
    let v: i64 = bad_mem_post(1);
    if v == 2 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("named_postfix_mem_denied", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E2007", proc.stderr + proc.stdout)

    def test_named_ffi_cap_does_not_grant_ffi_permission(self) -> None:
        src = """extern "C" fn abs(x: i32) -> i32;

struct FakeFfi {
    offset: i64,
}

subscript bad_ffi(idx: i64) -> i64 using(FFI: FakeFfi) {
    let a: i32 = abs(idx as i32);
    yield FFI.offset + a as i64;
}

fn main() -> i32 {
    let FFI: FakeFfi = FakeFfi.{ offset: 1 };
    let v: i64 = bad_ffi(0 - 2);
    if v == 3 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("named_ffi_denied", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E2004", proc.stderr + proc.stdout)

    def test_named_cap_whose_type_is_permission_tag_does_not_grant_permission(self) -> None:
        src = """struct IO {
    tag: i64,
}

subscript bad_io_type(idx: i64) -> i64 using(fake: IO) {
    @println("should fail");
    yield fake.tag + idx;
}

fn main() -> i32 {
    let fake: IO = IO.{ tag: 5 };
    let v: i64 = bad_io_type(0);
    if v == 5 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("named_io_type_denied", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E2007", proc.stderr + proc.stdout)

    def test_named_ffi_cap_without_ffi_ops_triggers_no_false_e2008(self) -> None:
        src = """struct FakeFfi {
    offset: i64,
}

subscript pure_ffi_named(idx: i64) -> i64 using(FFI: FakeFfi) {
    yield FFI.offset + idx;
}

fn main() -> i32 {
    let FFI: FakeFfi = FakeFfi.{ offset: 40 };
    let v: i64 = pure_ffi_named(2);
    if v == 42 { return 0; }
    return 1;
}
"""
        _, run_res = self.check_emit_compile_run(
            "named_ffi_no_false_e2008",
            src,
            link_runtime=False,
            sanitize=None if os.name == "nt" else "address,undefined",
        )
        self.assertEqual(run_res.returncode, 0, run_res.stderr)

    def test_bare_io_tag_with_named_io_cap_succeeds(self) -> None:
        src = """struct FakeIo {
    tag: i64,
}

subscript ok_io(idx: i64) -> i64 using(IO, IO: FakeIo) {
    @println("ok");
    yield IO.tag + idx;
}

fn main() -> i32 using(IO) {
    let IO: FakeIo = FakeIo.{ tag: 10 };
    let v: i64 = ok_io(5);
    if v == 15 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("bare_and_named_io_ok", src)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)

    def test_type_alias_with_named_io_cap_does_not_grant_io(self) -> None:
        src = """struct FakeIo {
    tag: i64,
}

type FakeBundle = using(IO: FakeIo);

fn bad_alias() -> i64 using(FakeBundle) {
    @println("should fail");
    return 1;
}

fn main() -> i32 {
    let v: i64 = bad_alias();
    if v == 1 { return 0; }
    return 1;
}
"""
        proc = self.check_fmx("alias_named_io_denied", src)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("E2007", proc.stderr + proc.stdout)

    def test_emit_using_clause_named_alloc_does_not_satisfy_escaping_closure(self) -> None:
        src = """struct FakeAlloc {
    cap: i64,
}

struct Holder {
    x: i64,
}

impl Holder {
    fn make_cb(self: Holder, k: i64) -> sink fn() -> i64 using(Alloc: FakeAlloc) {
        let base: i64 = self.x + Alloc.cap;
        return sink fn() -> i64 { return base + k; };
    }
}

fn main() -> i32 {
    return 0;
}
"""
        fmx = self.write_file("emit_named_alloc_denied.fmx", src)
        c_path = self.work / "emit_named_alloc_denied.c"
        emit_res = self.run_fmx("emit", str(fmx), str(c_path))
        self.assertEqual(emit_res.returncode, 0, emit_res.stderr + emit_res.stdout)
        emitted_c = c_path.read_text(encoding="utf-8")
        self.assertIn(
            '#error "fermix: escaping sink fn closure with captures requires using(Alloc)"',
            emitted_c,
        )


if __name__ == "__main__":
    unittest.main()
