"""Contract and end-to-end C23 tests for Route A orthogonality cleanup (`Refs: #613`).

Covers:
1. Automatic `const T * FMX_RESTRICT` pointer lowering for non-generic `impl` methods
   on large structs (>16B), including explicit `self: Big`, bare `self`, secondary
   large-struct parameters, forwarding from `const Big *` callers, interface PWT
   trampolines, and keeping `sink`/`var` parameters and `export "C"` boundaries by value.
2. Free-function `x: DropType` read-only borrow semantics (reusable after call without
   `E1002`, borrow-to-borrow forwarding, mixed `sink`/`borrow` signatures, `E1002` when
   attempting to move a borrowed `DropType` parameter, and `E1002` on use-after-`sink`).
3. `AtomicI64.load(self: AtomicI64)` without `in`, plus `E1007` rejection for
   `c.inout.load()` and `d.inout.read()` / `d.sink.read()` on pure `impl` methods.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from tests._stage1_harness import (
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from _stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from _stage1_harness import (
        run_cmd as _run,
    )

STD_SYNC = ROOT / "std" / "sync.fmx"


def _rel(path: Path) -> str:
    return os.path.relpath(path, ROOT).replace("\\", "/")


class OrthogonalityContractsTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(dir=ROOT, prefix=".tmp_ortho_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.fermix1 = resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check(self, name: str, source: str) -> tuple[int, str]:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        proc = _run([str(self.fermix1), "check", _rel(fmx)], cwd=ROOT)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    def _emit_compile_run(self, name: str, source: str) -> tuple[str, str]:
        fmx = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        obj_path = self.work / f"{name}.o"
        exe_path = self.work / f"{name}{EXE_SUFFIX}"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", _rel(fmx)], cwd=ROOT)
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", _rel(fmx), _rel(c_path)], cwd=ROOT)
        self.assertEqual(emit.returncode, 0, f"emit failed for {name}:\n{emit.stdout}\n{emit.stderr}")
        c_src = c_path.read_text(encoding="utf-8")

        cc_obj = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-fwrapv",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Iruntime",
                *(["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else []),
                "-c",
                _rel(c_path),
                "-o",
                _rel(obj_path),
            ],
            cwd=ROOT,
        )
        self.assertEqual(cc_obj.returncode, 0, f"C23 compile failed for {name}:\n{cc_obj.stdout}\n{cc_obj.stderr}")

        cc_link = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-fwrapv",
                "-Iruntime",
                *(["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread"]),
                _rel(obj_path),
                _rel(RUNTIME_C),
                "-o",
                _rel(exe_path),
            ],
            cwd=ROOT,
        )
        self.assertEqual(cc_link.returncode, 0, f"C23 link failed for {name}:\n{cc_link.stdout}\n{cc_link.stderr}")

        run = _run([_rel(exe_path)], cwd=ROOT)
        self.assertEqual(run.returncode, 0, f"run failed for {name}:\n{run.stdout}\n{run.stderr}")
        return c_src, run.stdout

    def test_impl_methods_auto_const_ptr_lowering_and_abi_boundaries(self) -> None:
        source = """module impl_const_ptr_contract;

interface Summable {
    fn total(self: Self) -> i64;
}

frozen struct BigVec {
    pub a: i64,
    pub b: i64,
    pub c: i64,
    pub d: i64,
}

impl Summable for BigVec {
    fn total(self: BigVec) -> i64 {
        return self.a + self.b + self.c + self.d;
    }
}

impl BigVec {
    fn sum_explicit(self: BigVec) -> i64 {
        return self.a + self.b + self.c + self.d;
    }

    fn sum_bare(self) -> i64 {
        return self.a + self.b + self.c + self.d;
    }

    fn dot_add(self: BigVec, other: BigVec) -> i64 {
        return self.a + other.a + self.b + other.b + self.c + other.c + self.d + other.d;
    }

    fn take_var(var self: BigVec) -> i64 {
        self.a += 100;
        return self.a + self.b;
    }

    fn take_sink(sink self: BigVec) -> i64 {
        return self.d;
    }
}

fn forward_ro(v: BigVec, w: BigVec) -> i64 {
    return v.sum_explicit() + v.sum_bare() + v.dot_add(w);
}

fn eval_iface(s: Summable) -> i64 {
    return s.total();
}

export "C" fn abi_big_sum(v: BigVec) -> i64 {
    return v.a + v.b + v.c + v.d;
}

fn main() -> i32 using (IO) {
    let x: BigVec = BigVec.{ a: 1, b: 2, c: 3, d: 4 };
    let y: BigVec = BigVec.{ a: 10, b: 20, c: 30, d: 40 };
    if x.sum_explicit() != 10 { return 1; }
    if x.sum_bare() != 10 { return 2; }
    if x.dot_add(y) != 110 { return 3; }
    if x.dot_add(BigVec.{ a: 2, b: 2, c: 2, d: 2 }) != 18 { return 4; }
    if forward_ro(x, y) != 130 { return 5; }
    if eval_iface(x) != 10 { return 6; }
    if x.take_var() != 103 { return 7; }
    if x.a != 1 { return 8; }
    if x.sink.take_sink() != 4 { return 9; }
    if abi_big_sum(x) != 10 { return 10; }
    @print("IMPL_CONST_PTR_OK");
    return 0;
}
"""
        c_src, stdout = self._emit_compile_run("impl_const_ptr_contract", source)
        self.assertIn("IMPL_CONST_PTR_OK", stdout)
        self.assertIn("BigVec_sum_explicit(FMX_MAYBE_UNUSED const BigVec * FMX_RESTRICT self)", c_src)
        self.assertIn("BigVec_sum_bare(FMX_MAYBE_UNUSED const BigVec * FMX_RESTRICT self)", c_src)
        self.assertIn(
            "BigVec_dot_add(FMX_MAYBE_UNUSED const BigVec * FMX_RESTRICT self, const BigVec * FMX_RESTRICT other)",
            c_src,
        )
        self.assertIn("BigVec_take_var(FMX_MAYBE_UNUSED BigVec self)", c_src)
        self.assertIn("BigVec_take_sink(FMX_MAYBE_UNUSED BigVec self)", c_src)
        self.assertIn("FMX_EXPORT int64_t abi_big_sum(BigVec v)", c_src)

    def test_drop_free_fn_param_is_readonly_borrow_not_move(self) -> None:
        pos_src = """module drop_borrow_pos;

struct Handle {
    pub id: i64,
}

impl Drop for Handle {
    fn drop(sink self: Handle) using (IO) {
        @print_kv("drop", self.id);
    }
}

fn inspect(h: Handle) -> i64 {
    return h.id + 10;
}

fn forward_inspect(h: Handle) -> i64 {
    return inspect(h) + inspect(h);
}

fn mix_sink_borrow(sink a: Handle, b: Handle) -> i64 using (IO) {
    return a.id * 10 + b.id;
}

fn consume(sink h: Handle) -> i64 using (IO) {
    return h.id;
}

fn main() -> i32 using (IO) {
    {
        let h1: Handle = Handle.{ id: 3 };
        let h2: Handle = Handle.{ id: 5 };
        if inspect(h1) != 13 { return 1; }
        if inspect(h1) != 13 { return 2; }
        if forward_inspect(h1) != 26 { return 3; }
        if mix_sink_borrow(h1, h2) != 35 { return 4; }
        // h2 was borrowed (not moved), so it is still usable and can be consumed.
        if inspect(h2) != 15 { return 5; }
        if consume(sink h2) != 5 { return 6; }
    }
    @print("DROP_BORROW_OK");
    return 0;
}
"""
        _, stdout = self._emit_compile_run("drop_borrow_pos", pos_src)
        self.assertIn("DROP_BORROW_OK", stdout)
        self.assertEqual(stdout.count("drop = 3"), 1, stdout)
        self.assertEqual(stdout.count("drop = 5"), 1, stdout)

        neg_cases = [
            (
                "drop_use_after_sink_into_borrow",
                """module neg1;
struct Handle { pub id: i64 }
impl Drop for Handle { fn drop(sink self: Handle) { let _x: i64 = self.id; } }
fn inspect(h: Handle) -> i64 { return h.id; }
fn consume(sink h: Handle) -> i64 { return h.id; }
fn main() -> i32 {
    let h: Handle = Handle.{ id: 1 };
    let _a: i64 = consume(sink h);
    let _b: i64 = inspect(h);
    return 0;
}
""",
                "use of moved value",
            ),
            (
                "drop_double_sink_without_keyword",
                """module neg2;
struct Handle { pub id: i64 }
impl Drop for Handle { fn drop(sink self: Handle) { let _x: i64 = self.id; } }
fn consume(sink h: Handle) -> i64 { return h.id; }
fn main() -> i32 {
    let h: Handle = Handle.{ id: 1 };
    let _a: i64 = consume(h);
    let _b: i64 = consume(h);
    return 0;
}
""",
                "use of moved value",
            ),
            (
                "drop_move_borrowed_param_explicit",
                """module neg3;
struct Handle { pub id: i64 }
impl Drop for Handle { fn drop(sink self: Handle) { let _x: i64 = self.id; } }
fn consume(sink h: Handle) -> i64 { return h.id; }
fn bad(h: Handle) -> i64 {
    return consume(sink h);
}
fn main() -> i32 { return 0; }
""",
                "cannot move borrowed `Drop` parameter",
            ),
            (
                "drop_move_borrowed_param_implicit_sink",
                """module neg4;
struct Handle { pub id: i64 }
impl Drop for Handle { fn drop(sink self: Handle) { let _x: i64 = self.id; } }
fn consume(sink h: Handle) -> i64 { return h.id; }
fn bad(h: Handle) -> i64 {
    return consume(h);
}
fn main() -> i32 { return 0; }
""",
                "cannot move borrowed `Drop` parameter",
            ),
        ]
        for name, src, expected_substr in neg_cases:
            with self.subTest(case=name):
                rc, diag = self._check(name, src)
                self.assertNotEqual(rc, 0, f"{name} should fail with E1002:\n{diag}")
                self.assertIn("E1002", diag, f"{name} missing E1002:\n{diag}")
                self.assertIn(expected_substr, diag, f"{name} unexpected diag:\n{diag}")

    def test_atomic_load_self_signature_and_pure_impl_e1007(self) -> None:
        sync_text = STD_SYNC.read_text(encoding="utf-8")
        self.assertIn("fn load(self: AtomicI64) -> i64 using (FFI)", sync_text)
        self.assertNotIn("fn load(in self: AtomicI64)", sync_text)

        sync_rel = os.path.relpath(STD_SYNC, self.work).replace("\\", "/")
        pos_src = f"""module atomic_load_self_pos;
import "{sync_rel}";

fn read_via_in(in a: AtomicI64) -> i64 using (FFI) {{
    return a.load();
}}

fn main() -> i32 using (FFI, IO) {{
    let c: AtomicI64 = atomic_new(42);
    if c.load() != 42 {{ return 1; }}
    if read_via_in(in c) != 42 {{ return 2; }}
    if c.load() != 42 {{ return 3; }}
    @print("ATOMIC_LOAD_SELF_OK");
    return 0;
}}
"""
        _, stdout = self._emit_compile_run("atomic_load_self_pos", pos_src)
        self.assertIn("ATOMIC_LOAD_SELF_OK", stdout)

        neg_atomic = f"""module atomic_inout_load_neg;
import "{sync_rel}";

fn main() -> i32 using (FFI) {{
    var c: AtomicI64 = atomic_new(1);
    let _v: i64 = c.inout.load();
    return 0;
}}
"""
        rc, diag = self._check("atomic_inout_load_neg", neg_atomic)
        self.assertNotEqual(rc, 0, f"Expected E1007 for c.inout.load():\n{diag}")
        self.assertIn("E1007", diag, diag)

        neg_pure_impl_inout = """module pure_impl_inout_neg;
struct Counter { pub val: i64 }
impl Counter {
    fn read(self: Counter) -> i64 { return self.val; }
}
fn main() -> i32 {
    var d: Counter = Counter.{ val: 7 };
    let _v: i64 = d.inout.read();
    return 0;
}
"""
        rc, diag = self._check("pure_impl_inout_neg", neg_pure_impl_inout)
        self.assertNotEqual(rc, 0, f"Expected E1007 for d.inout.read():\n{diag}")
        self.assertIn("E1007", diag, diag)

        neg_pure_impl_sink = """module pure_impl_sink_neg;
struct Counter { pub val: i64 }
impl Counter {
    fn read(self: Counter) -> i64 { return self.val; }
}
fn main() -> i32 {
    let d: Counter = Counter.{ val: 7 };
    let _v: i64 = d.sink.read();
    return 0;
}
"""
        rc, diag = self._check("pure_impl_sink_neg", neg_pure_impl_sink)
        self.assertNotEqual(rc, 0, f"Expected E1007 for d.sink.read():\n{diag}")
        self.assertIn("E1007", diag, diag)


if __name__ == "__main__":
    unittest.main()
