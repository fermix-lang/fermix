"""Regression tests for Stage-1 UFCS and `impl` method `in`-borrow receiver emission (`Refs: #549`)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        RUNTIME_C,
        RUNTIME_DIR,
        asan_env,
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
        RUNTIME_C,
        RUNTIME_DIR,
        asan_env,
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

STD_DIR = ROOT / "std"


class UfcsInBorrowReceiverTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_ufcs_in_borrow_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.fermix1 = resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _compile_and_run_sanitized(self, name: str, source: str) -> str:
        fmx = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        bin_path = self.work / f"{name}_asan"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", str(fmx), str(c_path)])
        self.assertEqual(emit.returncode, 0, f"emit failed for {name}:\n{emit.stdout}\n{emit.stderr}")

        cc = _run(
            [
                self.cc,
                self.c_std,
                "-pipe",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                str(c_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_DIR}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(cc.returncode, 0, f"C23 compile failed for {name}:\n{cc.stdout}\n{cc.stderr}")

        run = _run([str(bin_path)], env=asan_env(halt_on_error=True))
        self.assertEqual(run.returncode, 0, f"run failed for {name}:\n{run.stdout}\n{run.stderr}")
        return run.stdout

    def test_small_and_large_struct_in_borrow_impl_ufcs_and_forwarding(self) -> None:
        src = """module test_ufcs_in_borrow;
import "__SYNC_PATH__";

// Small 8-byte custom Drop struct
struct SmallBox {
    val: i64,
}

impl Drop for SmallBox {
    fn drop(sink self: SmallBox) {
        let _x: i64 = self.val;
    }
}

impl SmallBox {
    fn get(in self: SmallBox) -> i64 {
        return self.val;
    }
}

fn small_extra(in s: SmallBox) -> i64 {
    return s.val + 100;
}

// Already-pointer receiver forwarding for small struct
fn small_helper(in s: SmallBox) -> i64 {
    return s.get() + s.extra();
}

// Large >16-byte struct
struct BigVec {
    a: i64,
    b: i64,
    c: i64,
    d: i64,
}

impl BigVec {
    fn sum(in self: BigVec) -> i64 {
        return self.a + self.b + self.c + self.d;
    }
}

fn big_bonus(in v: BigVec) -> i64 {
    return v.a + v.b + v.c + v.d + 10;
}

// Already-pointer receiver forwarding for large struct
fn big_helper(in v: BigVec) -> i64 {
    return v.sum() + v.bonus();
}

// Already-pointer receiver forwarding for AtomicI64
fn atomic_helper(in a: AtomicI64) -> i64 using (FFI) {
    return a.load();
}

fn main() -> i32 using (FFI, IO) {
    // 1. AtomicI64 immutable let binding + forwarding
    let c_ro: AtomicI64 = atomic_new(7);
    if c_ro.load() != 7 { return 1; }
    if atomic_helper(in c_ro) != 7 { return 2; }
    // Still usable (not moved by in-borrow method call)
    if c_ro.load() != 7 { return 3; }

    // 2. Small custom Drop struct (immutable let, impl method, UFCS, forwarding)
    let sb: SmallBox = SmallBox.{ val: 5 };
    if sb.get() != 5 { return 4; }
    if sb.extra() != 105 { return 5; }
    if small_helper(in sb) != 110 { return 6; }
    // Still usable (not moved)
    if sb.get() != 5 { return 7; }

    // 3. Large >16-byte struct (immutable let, impl method, UFCS, forwarding)
    let bv: BigVec = BigVec.{ a: 1, b: 2, c: 3, d: 4 };
    if bv.sum() != 10 { return 8; }
    if bv.bonus() != 20 { return 9; }
    if big_helper(in bv) != 30 { return 10; }
    if bv.sum() != 10 { return 11; }

    @print("UFCS_IN_BORROW_OK");
    return 0;
}
""".replace("__SYNC_PATH__", str(STD_DIR / "sync.fmx"))

        stdout = self._compile_and_run_sanitized("test_ufcs_in_borrow", src)
        self.assertIn("UFCS_IN_BORROW_OK", stdout)

    def test_inout_call_on_in_self_method_rejected_e1007(self) -> None:
        src = """module test_ufcs_in_borrow_neg;
import "__SYNC_PATH__";

fn main() -> i32 using (FFI) {
    var c: AtomicI64 = atomic_new(1);
    let _v: i64 = c.inout.load();
    return 0;
}
""".replace("__SYNC_PATH__", str(STD_DIR / "sync.fmx"))

        fmx = self.work / "test_ufcs_in_borrow_neg.fmx"
        fmx.write_text(src, encoding="utf-8")
        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertNotEqual(chk.returncode, 0, "Expected E1007 rejection for c.inout.load()")
        combined = chk.stdout + chk.stderr
        self.assertIn("E1007", combined, f"Expected E1007 diagnostic, got:\n{combined}")


if __name__ == "__main__":
    unittest.main()
