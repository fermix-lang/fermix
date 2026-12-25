"""Regression tests for #549 Phase 1: IO capability enforcement on built-in I/O
intrinsics and read-only `in` borrow mode for `atomic_load` / `arc_atomic_load`.
"""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd as _run,
    )


class IoCapsAndAtomicLoadTests(Stage1TestCase):
    work_prefix = "fmx_io_atomic_"
    detect_c_std = True

    def test_print_kv_without_io_cap_rejected(self) -> None:
        src = """module t_print_kv_no_io;
fn main() -> i32 {
    @print_kv("x", 1);
    return 0;
}
"""
        res = self.check_fmx("t_print_kv_no_io", src)
        self.assertNotEqual(res.returncode, 0, "expected E2007 without using (IO)")
        combined = res.stdout + res.stderr
        self.assertIn("E2007", combined)
        self.assertIn("using (IO)", combined)
        self.assertIn("@print_kv", combined)

    def test_print_without_io_cap_rejected(self) -> None:
        src = """module t_print_no_io;
fn helper() {
    @print(42);
}
fn main() -> i32 {
    helper();
    return 0;
}
"""
        res = self.check_fmx("t_print_no_io", src)
        self.assertNotEqual(res.returncode, 0, "expected E2007 without using (IO)")
        combined = res.stdout + res.stderr
        self.assertIn("E2007", combined)
        self.assertIn("using (IO)", combined)
        self.assertIn("@print", combined)

    def test_println_without_io_cap_rejected(self) -> None:
        src = """module t_println_no_io;
fn main() -> i32 {
    @println("hello");
    return 0;
}
"""
        res = self.check_fmx("t_println_no_io", src)
        self.assertNotEqual(res.returncode, 0, "expected E2007 without using (IO)")
        combined = res.stdout + res.stderr
        self.assertIn("E2007", combined)
        self.assertIn("using (IO)", combined)
        self.assertIn("@println", combined)

    def test_drop_impl_unannotated_print_kv_rejected(self) -> None:
        src = """module t_drop_no_io;
frozen struct Guard {
    pub id: i64,
}
impl Drop for Guard {
    fn drop(sink self: Guard) {
        @print_kv("drop", self.id);
    }
}
fn main() -> i32 {
    let g: Guard = Guard.{ id: 1 };
    return g.id as i32;
}
"""
        res = self.check_fmx("t_drop_no_io", src)
        self.assertNotEqual(res.returncode, 0, "expected E2007 inside Drop::drop")
        combined = res.stdout + res.stderr
        self.assertIn("E2007", combined)
        self.assertIn("using (IO)", combined)

    def test_print_intrinsics_with_io_cap_pass_and_run(self) -> None:
        src = """module t_print_with_io;
fn emit_summary(v: i64) using (IO) {
    @print_kv("val", v);
    @print("ok");
}
fn main() -> i32 using (IO) {
    emit_summary(42);
    return 0;
}
"""
        fmx_path = self.work / "t_print_with_io.fmx"
        fmx_path.write_text(src, encoding="utf-8")
        chk = self.run_fmx("check", str(fmx_path))
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")
        c_path = self.work / "t_print_with_io.c"
        bin_path = self.work / "t_print_with_io"
        emit = self.run_fmx("emit", str(fmx_path), str(c_path))
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")
        cc = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(c_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_DIR}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(cc.returncode, 0, f"cc failed:\n{cc.stderr}")
        run = _run([str(bin_path)])
        self.assertEqual(run.returncode, 0, f"run failed:\n{run.stderr}")
        self.assertIn("val = 42", run.stdout)
        self.assertIn("ok", run.stdout)

    def test_atomic_load_and_arc_atomic_load_accept_in_borrow(self) -> None:
        sync_text = (ROOT / "std" / "sync.fmx").read_text(encoding="utf-8")
        self.assertIn("pub fn atomic_load(in a: AtomicI64) -> i64 using (FFI)", sync_text)
        self.assertIn(
            "pub fn arc_atomic_load(in a: Arc[AtomicI64]) -> i64 using (Mem, FFI)",
            sync_text,
        )
        sync_path = (ROOT / "std" / "sync.fmx").resolve().as_posix()
        src = f"""module t_atomic_load_in;
import "{sync_path}";

fn read_both(in a: AtomicI64, in arc_a: Arc[AtomicI64]) -> i64 using (Mem, FFI) {{
    let v1: i64 = atomic_load(in a);
    let v2: i64 = arc_atomic_load(in arc_a);
    return v1 + v2;
}}

fn main() -> i32 using (Mem, FFI, Alloc) {{
    let a: AtomicI64 = atomic_new(7);
    let arc_a: Arc[AtomicI64] = arc_new.[AtomicI64](atomic_new(13));
    let total: i64 = read_both(in a, in arc_a);
    if total != 20 {{
        return 1;
    }}
    return 0;
}}
"""
        fmx_path = self.work / "t_atomic_load_in.fmx"
        fmx_path.write_text(src, encoding="utf-8")
        chk = self.run_fmx("check", str(fmx_path))
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")
        c_path = self.work / "t_atomic_load_in.c"
        bin_path = self.work / "t_atomic_load_in"
        emit = self.run_fmx("emit", str(fmx_path), str(c_path))
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")
        cc = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(c_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_DIR}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(cc.returncode, 0, f"cc failed:\n{cc.stderr}")
        run = _run([str(bin_path)])
        self.assertEqual(run.returncode, 0, f"run failed:\n{run.stderr}")

    def test_drop_raii_example_uses_in_memory_log(self) -> None:
        drop_path = ROOT / "examples" / "drop_raii.fmx"
        chk = self.run_fmx("check", str(drop_path))
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")
        text = drop_path.read_text(encoding="utf-8")
        drop_idx = text.index("impl Drop for Guard")
        drop_block = text[drop_idx : drop_idx + 200]
        self.assertNotIn("@print", drop_block)


if __name__ == "__main__":
    unittest.main()
