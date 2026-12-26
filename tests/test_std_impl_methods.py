"""Contract and end-to-end C23 tests for core collection inherent `impl` methods (`Refs: #613`)."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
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
        RUNTIME_DIR,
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


def _strip_line_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


class StdCollectionsImplContractTests(unittest.TestCase):
    """Static source contracts runnable without a host C compiler."""

    def test_collections_impl_blocks_and_legacy_free_functions_preserved(self) -> None:
        src = (STD_DIR / "collections.fmx").read_text(encoding="utf-8")
        code = _strip_line_comments(src)

        for required in (
            "impl SafeString {",
            "fn raw_view(inout self: SafeString) -> FermixStr",
            "fn push_cstr(inout self: SafeString, suffix: str) using (FFI)",
            "fn push_i64(inout self: SafeString, val: i64) using (FFI)",
            "fn len(inout self: SafeString) -> usize",
            "fn equals(inout self: SafeString, inout other: SafeString) -> bool using (FFI)",
            "fn contains(inout self: SafeString, needle: str) -> bool using (FFI)",
            "fn as_cstr(inout self: SafeString) -> str using (FFI)",
            "impl VecI64 {",
            "fn push(inout self: VecI64, value: i64) using (FFI)",
            "fn pop(inout self: VecI64) -> i64 using (FFI)",
            "fn get(inout self: VecI64, index: usize) -> i64 using (FFI)",
            "fn set(inout self: VecI64, index: usize, value: i64) using (FFI)",
            "fn len(inout self: VecI64) -> usize",
            "fn cap(inout self: VecI64) -> usize",
            "impl VecF64 {",
            "fn push(inout self: VecF64, value: f64) using (FFI)",
            "fn pop(inout self: VecF64) -> f64 using (FFI)",
            "fn get(inout self: VecF64, index: usize) -> f64 using (FFI)",
            "fn set(inout self: VecF64, index: usize, value: f64) using (FFI)",
            "fn len(inout self: VecF64) -> usize",
            "fn cap(inout self: VecF64) -> usize",
            "impl HashMapI64 {",
            "fn insert(inout self: HashMapI64, key: i64, value: i64) -> bool using (FFI)",
            "fn get(inout self: HashMapI64, key: i64, inout out_value: i64) -> bool using (FFI)",
            "fn contains(inout self: HashMapI64, key: i64) -> bool using (FFI)",
            "fn remove(inout self: HashMapI64, key: i64) -> bool using (FFI)",
            "fn len(inout self: HashMapI64) -> usize",
            "fn cap(inout self: HashMapI64) -> usize",
            "impl FermixHandle {",
            "fn eq(self: FermixHandle, other: FermixHandle) -> bool",
            "impl ArenaCompaction {",
            "fn count(inout self: ArenaCompaction) -> usize",
            "fn old_capacity(inout self: ArenaCompaction) -> usize",
            "fn new_capacity(inout self: ArenaCompaction) -> usize",
            "fn reclaimed_slots(inout self: ArenaCompaction) -> usize",
            "fn remap(inout self: ArenaCompaction, old_h: FermixHandle, inout out_new: FermixHandle) -> bool using (Mem)",
            "impl Arena {",
            "fn alloc(inout self: Arena, value: i64) -> FermixHandle using (FFI)",
            "fn get(inout self: Arena, h: FermixHandle, inout out_value: i64) -> bool using (FFI)",
            "fn set(inout self: Arena, h: FermixHandle, value: i64) -> bool using (FFI)",
            "fn remove(inout self: Arena, h: FermixHandle) -> bool using (FFI)",
            "fn live_count(inout self: Arena) -> usize",
            "fn capacity(inout self: Arena) -> usize",
            "fn compact(inout self: Arena) -> ArenaCompaction using (FFI)",
            "impl UninitBuf {",
            "fn write_byte(inout self: UninitBuf, byte: u8) -> bool using (Mem, FFI)",
            "fn write_slice(inout self: UninitBuf, src: [u8]) -> bool using (Mem, FFI)",
            "fn len_init(inout self: UninitBuf) -> usize",
            "fn cap(inout self: UninitBuf) -> usize",
            "fn read_byte(inout self: UninitBuf, index: usize) -> u8 using (FFI)",
            "fn reset(inout self: UninitBuf) using (FFI)",
        ):
            self.assertIn(required, code, f"Missing in std/collections.fmx: {required}")

        # All existing free functions must remain intact for external callers.
        for free_fn in (
            "pub fn string_from_raw(",
            "pub fn string_raw_view(",
            "pub fn string_new(",
            "pub fn string_from_cstr(",
            "pub fn string_push_cstr(",
            "pub fn string_push_i64(",
            "pub fn string_len(",
            "pub fn string_eq(",
            "pub fn string_contains(",
            "pub fn string_as_cstr(",
            "pub fn vec_i64_new(",
            "pub fn vec_i64_with_capacity(",
            "pub fn vec_i64_push(",
            "pub fn vec_i64_pop(",
            "pub fn vec_i64_get(",
            "pub fn vec_i64_set(",
            "pub fn vec_i64_len(",
            "pub fn vec_i64_cap(",
            "pub fn vec_f64_new(",
            "pub fn vec_f64_with_capacity(",
            "pub fn vec_f64_push(",
            "pub fn vec_f64_pop(",
            "pub fn vec_f64_get(",
            "pub fn vec_f64_set(",
            "pub fn vec_f64_len(",
            "pub fn vec_f64_cap(",
            "pub fn hashmap_i64_new(",
            "pub fn hashmap_i64_insert(",
            "pub fn hashmap_i64_get(",
            "pub fn hashmap_i64_contains(",
            "pub fn hashmap_i64_remove(",
            "pub fn hashmap_i64_len(",
            "pub fn hashmap_i64_cap(",
            "pub fn arena_compaction_count(",
            "pub fn arena_compaction_old_capacity(",
            "pub fn arena_compaction_new_capacity(",
            "pub fn arena_compaction_reclaimed_slots(",
            "pub fn arena_compaction_remap(",
            "pub fn arena_new(",
            "pub fn arena_alloc(",
            "pub fn arena_get(",
            "pub fn arena_set(",
            "pub fn arena_remove(",
            "pub fn arena_live_count(",
            "pub fn arena_capacity(",
            "pub fn arena_compact(",
            "pub fn uninit_buf_alloc_uninit(",
            "pub fn uninit_buf_write_byte(",
            "pub fn uninit_buf_write_slice(",
            "pub fn uninit_buf_len_init(",
            "pub fn uninit_buf_cap(",
            "pub fn uninit_buf_read_byte(",
            "pub fn uninit_buf_reset(",
        ):
            self.assertIn(free_fn, code, f"Missing legacy free function in std/collections.fmx: {free_fn}")

        # Ensure no deprecated `in` or legacy `let` parameter modifiers were introduced.
        legacy_param = re.compile(r"(\(|,\s*)(let|in)\s+")
        self.assertIsNone(
            legacy_param.search(code),
            "Unexpected legacy `let` or `in` parameter modifier in std/collections.fmx",
        )


class StdCollectionsImplE2ETests(unittest.TestCase):
    """End-to-end strict C23 tests verifying new inherent `impl` methods match free functions."""

    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_std_impl_methods_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.fermix1 = resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _compile_and_run_c23(self, name: str, source: str) -> str:
        fmx = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        obj_path = self.work / f"{name}.o"
        bin_path = self.work / f"{name}{EXE_SUFFIX}"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", fmx.name], cwd=self.work)
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", fmx.name, c_path.name], cwd=self.work)
        self.assertEqual(emit.returncode, 0, f"emit failed for {name}:\n{emit.stdout}\n{emit.stderr}")

        # Enforce strict C23 warnings-as-errors on generated code.
        cc_obj = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-fwrapv",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(c_path),
                "-o",
                str(obj_path),
            ]
        )
        self.assertEqual(cc_obj.returncode, 0, f"C23 compile failed for {name}:\n{cc_obj.stdout}\n{cc_obj.stderr}")

        rt_flags = ["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread"]
        cc_link = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-fwrapv",
                *rt_flags,
                f"-I{RUNTIME_DIR}",
                str(obj_path),
                str(RUNTIME_C),
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(cc_link.returncode, 0, f"C23 link failed for {name}:\n{cc_link.stdout}\n{cc_link.stderr}")

        run = _run([str(bin_path)])
        self.assertEqual(run.returncode, 0, f"run failed for {name}:\n{run.stdout}\n{run.stderr}")
        return run.stdout

    def test_all_collection_impl_methods_match_free_functions(self) -> None:
        # Copy into the temp dir and import via relative ASCII path so Windows C fopen()
        # works cleanly even when the repo path contains non-ASCII characters.
        shutil.copy2(STD_DIR / "collections.fmx", self.work / "collections.fmx")
        src = """module test_collections_impl_methods;
import "./collections.fmx";

fn write_slice_via_method(inout b: UninitBuf, s: [u8]) -> bool using (Mem, FFI) {
    return b.inout.write_slice(s);
}

fn test_safe_string_methods() -> i64 using (FFI) {
    var s1: SafeString = string_new();
    s1.inout.push_cstr("fermix-");
    s1.inout.push_i64(613);
    var s2: SafeString = string_from_cstr("fermix-613");
    var s3: SafeString = string_from_cstr("other");

    if s1.inout.len() != string_len(inout s1) || s1.inout.len() != 10 {
        return 1;
    }
    if !s1.inout.equals(inout s2) || !string_eq(inout s1, inout s2) {
        return 2;
    }
    if s1.inout.equals(inout s3) || string_eq(inout s1, inout s3) {
        return 3;
    }
    if !s1.inout.contains("613") || !string_contains(inout s1, "613") {
        return 4;
    }
    if s1.inout.contains("xyz") {
        return 5;
    }
    let rv: FermixStr = s1.inout.raw_view();
    if rv.len != 10 {
        return 6;
    }
    let _cstr: str = s1.inout.as_cstr();
    return 0;
}

fn test_vec_i64_methods() -> i64 using (FFI) {
    var v: VecI64 = vec_i64_with_capacity(4);
    if v.inout.len() != 0 || v.inout.cap() != vec_i64_cap(inout v) {
        return 10;
    }
    v.inout.push(10);
    v.inout.push(20);
    vec_i64_push(inout v, 30);
    if v.inout.len() != 3 || v.inout.len() != vec_i64_len(inout v) {
        return 11;
    }
    if v.inout.get(1) != vec_i64_get(inout v, 1) || v.inout.get(1) != 20 {
        return 12;
    }
    v.inout.set(1, 222);
    if vec_i64_get(inout v, 1) != 222 {
        return 13;
    }
    if v.inout.pop() != 30 || v.inout.len() != 2 {
        return 14;
    }
    return 0;
}

fn test_vec_f64_methods() -> i64 using (FFI) {
    var v: VecF64 = vec_f64_with_capacity(2);
    if v.inout.len() != 0 || v.inout.cap() != vec_f64_cap(inout v) {
        return 20;
    }
    v.inout.push(1.5);
    v.inout.push(2.5);
    vec_f64_push(inout v, 3.5);
    if v.inout.len() != 3 || v.inout.len() != vec_f64_len(inout v) {
        return 21;
    }
    if v.inout.get(1) != vec_f64_get(inout v, 1) || v.inout.get(1) != 2.5 {
        return 22;
    }
    v.inout.set(1, 9.25);
    if vec_f64_get(inout v, 1) != 9.25 {
        return 23;
    }
    if v.inout.pop() != 3.5 || v.inout.len() != 2 {
        return 24;
    }
    return 0;
}

fn test_hashmap_i64_methods() -> i64 using (FFI) {
    var m: HashMapI64 = hashmap_i64_new();
    if m.inout.len() != 0 || m.inout.cap() != hashmap_i64_cap(inout m) {
        return 30;
    }
    if !m.inout.insert(1, 100) || !m.inout.insert(2, 200) {
        return 31;
    }
    if m.inout.insert(1, 111) {
        return 32;
    }
    var out_m: i64 = 0;
    var out_f: i64 = 0;
    if !m.inout.get(1, inout out_m) || !hashmap_i64_get(inout m, 1, inout out_f) || out_m != out_f || out_m != 111 {
        return 33;
    }
    if !m.inout.contains(2) || m.inout.contains(99) {
        return 34;
    }
    if !m.inout.remove(1) || m.inout.remove(1) || m.inout.len() != 1 {
        return 35;
    }
    return 0;
}

fn test_arena_and_compaction_methods() -> i64 using (Mem, FFI) {
    var a: Arena = arena_new();
    let h0: FermixHandle = a.inout.alloc(10);
    let h1: FermixHandle = a.inout.alloc(20);
    let h2: FermixHandle = a.inout.alloc(30);
    if a.inout.live_count() != arena_live_count(inout a) || a.inout.live_count() != 3 {
        return 40;
    }
    if a.inout.capacity() != arena_capacity(inout a) {
        return 41;
    }
    var val: i64 = 0;
    if !a.inout.get(h1, inout val) || val != 20 {
        return 42;
    }
    if !a.inout.set(h1, 222) || !arena_get(inout a, h1, inout val) || val != 222 {
        return 43;
    }
    if !a.inout.remove(h0) || !a.inout.remove(h2) || a.inout.live_count() != 1 {
        return 44;
    }
    var comp: ArenaCompaction = a.inout.compact();
    if comp.inout.count() != arena_compaction_count(inout comp) || comp.inout.count() != 1 {
        return 45;
    }
    if comp.inout.old_capacity() != arena_compaction_old_capacity(inout comp) {
        return 46;
    }
    if comp.inout.new_capacity() != arena_compaction_new_capacity(inout comp) {
        return 47;
    }
    if comp.inout.reclaimed_slots() != arena_compaction_reclaimed_slots(inout comp) {
        return 48;
    }
    var rm: FermixHandle = FermixHandle.{ index: 0, gen: 0 };
    var rf: FermixHandle = FermixHandle.{ index: 0, gen: 0 };
    if !comp.inout.remap(h1, inout rm) || !arena_compaction_remap(inout comp, h1, inout rf) {
        return 49;
    }
    if !handle_eq(rm, rf) || !rm.eq(rf) {
        return 50;
    }
    if !a.inout.get(rm, inout val) || val != 222 {
        return 51;
    }
    return 0;
}

fn test_uninit_buf_methods() -> i64 using (Mem, FFI) {
    var b: UninitBuf = uninit_buf_alloc_uninit(6);
    if b.inout.cap() != uninit_buf_cap(inout b) || b.inout.len_init() != 0 {
        return 60;
    }
    if !b.inout.write_byte(65) {
        return 61;
    }
    var payload: [u8; 3] = [66, 67, 68];
    if !write_slice_via_method(inout b, payload[0..3]) {
        return 62;
    }
    if b.inout.len_init() != uninit_buf_len_init(inout b) || b.inout.len_init() != 4 {
        return 63;
    }
    if b.inout.read_byte(0) != 65 || b.inout.read_byte(3) != uninit_buf_read_byte(inout b, 3) {
        return 64;
    }
    b.inout.reset();
    if b.inout.len_init() != 0 || b.inout.cap() != 6 {
        return 65;
    }
    return 0;
}

fn main() -> i32 using (Mem, FFI, IO) {
    let r1: i64 = test_safe_string_methods();
    let r2: i64 = test_vec_i64_methods();
    let r3: i64 = test_vec_f64_methods();
    let r4: i64 = test_hashmap_i64_methods();
    let r5: i64 = test_arena_and_compaction_methods();
    let r6: i64 = test_uninit_buf_methods();
    if r1 != 0 || r2 != 0 || r3 != 0 || r4 != 0 || r5 != 0 || r6 != 0 {
        @print("FAIL");
        @print(r1);
        @print(r2);
        @print(r3);
        @print(r4);
        @print(r5);
        @print(r6);
        return 1;
    }
    @print("COLLECTIONS_IMPL_METHODS_OK");
    return 0;
}
"""
        stdout = self._compile_and_run_c23("test_collections_impl_methods", src)
        self.assertIn("COLLECTIONS_IMPL_METHODS_OK", stdout)


if __name__ == "__main__":
    unittest.main()
