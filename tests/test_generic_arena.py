"""Contract and end-to-end tests for pure-Fermix generic Arena[T] (Refs: #612).

Covers:
1. Static source contracts on `bootstrap/stage1/stdlib_generic.fmx`:
   - Zero `raw(FFI)` and zero `extern "C"` (pure `raw(Mem)` only).
   - `ArenaHandle` (`index: u32`, `gen: u32`) and `Arena[T]` with `impl[T] Drop`.
   - Core generational arena APIs (`arena_new`, `arena_with_cap`, `arena_alloc`,
     `arena_get`, `arena_set`, `arena_remove`, `arena_is_live`, `arena_len`,
     `arena_live_count`, `arena_cap`, `arena_is_empty`, `arena_free`).
2. End-to-end `Arena[i64]` and `Arena[Point]` execution with `-Wall -Wextra`
   and ASan+UBSan (when supported by the host C compiler):
   - Allocation, get, set, remove, is_live, len, live_count, cap, is_empty.
   - Generation parity invariant (0 = invalid, odd = live, even = free).
   - ABA stale-handle rejection after slot recycling.
   - Free-list reuse without growing high-water mark `len`.
   - Growth / reallocation beyond initial capacity.
   - Explicit `arena_free` followed by deterministic `Drop` (no double-free).
3. Concrete `subscript` / `yield` read and `inout` mutation projection
   verifying zero C23 keyword leaks (`subscript`, `yield`, `inout`).
"""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        asan_env,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        asan_env,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd as _run,
    )

STDLIB_GENERIC_FMX = ROOT / "bootstrap" / "stage1" / "stdlib_generic.fmx"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def _strip_line_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


def _cc_supports_asan_ubsan(cc: str, c_std: str, work: Path) -> bool:
    probe_c = work / "asan_probe.c"
    probe_bin = work / f"asan_probe{EXE_SUFFIX}"
    probe_c.write_text("int main(void) { return 0; }\n", encoding="utf-8")
    proc = _run(
        [
            cc,
            c_std,
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            str(probe_c),
            "-o",
            str(probe_bin),
        ]
    )
    return proc.returncode == 0


class GenericArenaContractTests(unittest.TestCase):
    """Static source contracts on `bootstrap/stage1/stdlib_generic.fmx`."""

    def test_arena_pure_fermix_and_api_surface(self) -> None:
        src = STDLIB_GENERIC_FMX.read_text(encoding="utf-8")
        code = _strip_line_comments(src)

        for forbidden in ("raw(FFI)", 'extern "C"'):
            self.assertNotIn(forbidden, code, f"Forbidden token in stdlib_generic.fmx: {forbidden}")

        for required in (
            "pub struct ArenaHandle {",
            "pub index: u32,",
            "pub gen: u32,",
            "pub fn arena_handle_invalid() -> ArenaHandle",
            "pub fn arena_handle_is_valid(h: ArenaHandle) -> bool",
            "pub struct Arena[T] {",
            "impl[T] Drop for Arena[T] {",
            "pub fn arena_new[T]() -> Arena[T]",
            "pub fn arena_with_cap[T](cap: i64) -> Arena[T] using (Mem)",
            "pub fn arena_len[T](a: Arena[T]) -> i64",
            "pub fn arena_live_count[T](a: Arena[T]) -> i64",
            "pub fn arena_cap[T](a: Arena[T]) -> i64",
            "pub fn arena_is_empty[T](a: Arena[T]) -> bool",
            "pub fn arena_is_live[T](a: Arena[T], h: ArenaHandle) -> bool using (Mem)",
            "pub fn arena_alloc[T](inout a: Arena[T], item: T) -> ArenaHandle using (Mem)",
            "pub fn arena_get[T](a: Arena[T], h: ArenaHandle) -> T ! GenericStdErr using (Mem)",
            "pub fn arena_set[T](inout a: Arena[T], h: ArenaHandle, item: T) -> i64 ! GenericStdErr using (Mem)",
            "pub fn arena_remove[T](inout a: Arena[T], h: ArenaHandle) -> T ! GenericStdErr using (Mem)",
            "pub fn arena_free[T](inout a: Arena[T]) using (Mem)",
        ):
            self.assertIn(required, code, f"Missing in stdlib_generic.fmx: {required}")


class GenericArenaEndToEndTests(unittest.TestCase):
    """End-to-end compilation, C23 hygiene, and ASan+UBSan execution tests."""

    cc: str
    c_std: str
    stage1_bin: Path
    has_san: bool
    _tmp: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_generic_arena_")
        work = Path(cls._tmp.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, work)
        cls.stage1_bin = resolve_stage1_compiler(work, cls.cc)
        cls.has_san = _cc_supports_asan_ubsan(cls.cc, cls.c_std, work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _emit_compile_run(self, name: str, source: str) -> str:
        work = Path(self._tmp.name)
        fmx_path = work / f"{name}.fmx"
        c_path = work / f"{name}.c"
        bin_path = work / f"{name}{EXE_SUFFIX}"
        fmx_path.write_text(source, encoding="utf-8")

        chk = _run([str(self.stage1_bin), "check", str(fmx_path)])
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        em = _run([str(self.stage1_bin), "emit", str(fmx_path), str(c_path)])
        self.assertEqual(em.returncode, 0, f"emit failed for {name}:\n{em.stdout}\n{em.stderr}")

        c_src = c_path.read_text(encoding="utf-8")
        cc_args = [
            self.cc,
            self.c_std,
            "-O1",
            "-g",
            "-Wall",
            "-Wextra",
            "-fwrapv",
            f"-I{RUNTIME_DIR}",
        ]
        if self.has_san:
            cc_args.extend(["-fsanitize=address,undefined", "-fno-omit-frame-pointer"])
        cc_args.extend([str(c_path), str(RUNTIME_C)])
        if os.name != "nt":
            cc_args.extend(["-lm", "-pthread"])
        cc_args.extend(["-o", str(bin_path)])

        gcc = _run(cc_args)
        self.assertEqual(gcc.returncode, 0, f"gcc failed for {name}:\n{gcc.stderr}\n{c_src[-2000:]}")

        env = asan_env() if self.has_san else os.environ.copy()
        run = _run([str(bin_path)], env=env)
        self.assertEqual(
            run.returncode,
            0,
            f"runtime failed for {name} (rc={run.returncode}):\n{run.stdout}\n{run.stderr}",
        )
        return c_src

    def test_arena_i64_lifecycle_aba_reuse_and_growth(self) -> None:
        stdlib_path = STDLIB_GENERIC_FMX.as_posix()
        src = f"""module test_arena_i64;

import "{stdlib_path}";

pub fn main() -> i32 using (Mem) {{
    var a: Arena[i64] = arena_new.[i64]();
    if !arena_is_empty(a) || arena_len(a) != 0 || arena_live_count(a) != 0 {{
        return 1;
    }}

    // Invalid handle rejected
    let inv: ArenaHandle = arena_handle_invalid();
    if arena_handle_is_valid(inv) || arena_is_live(a, inv) {{
        return 2;
    }}
    let inv_get: i64 = arena_get(a, inv) catch _e => -1;
    if inv_get != -1 {{
        return 3;
    }}

    // Basic alloc / get / set
    let h0: ArenaHandle = arena_alloc.[i64](inout a, 100);
    let h1: ArenaHandle = arena_alloc.[i64](inout a, 200);
    let h2: ArenaHandle = arena_alloc.[i64](inout a, 300);
    if !arena_handle_is_valid(h0) || !arena_handle_is_valid(h1) || !arena_handle_is_valid(h2) {{
        return 4;
    }}
    if h0.gen != 1 || h1.gen != 1 || h2.gen != 1 {{
        return 5;
    }}
    if arena_len(a) != 3 || arena_live_count(a) != 3 {{
        return 6;
    }}
    let v1: i64 = arena_get(a, h1) catch _e => -1;
    if v1 != 200 {{
        return 7;
    }}
    let s1: i64 = arena_set.[i64](inout a, h1, 250) catch _e => -1;
    let v1b: i64 = arena_get(a, h1) catch _e => -1;
    if s1 != 0 || v1b != 250 {{
        return 8;
    }}

    // Remove and verify ABA stale-handle rejection + free-list reuse
    let rem: i64 = arena_remove.[i64](inout a, h1) catch _e => -1;
    if rem != 250 || arena_is_live(a, h1) || arena_live_count(a) != 2 {{
        return 9;
    }}
    let stale_get: i64 = arena_get(a, h1) catch _e => -999;
    let stale_set: i64 = arena_set.[i64](inout a, h1, 777) catch _e => -999;
    let stale_rem: i64 = arena_remove.[i64](inout a, h1) catch _e => -999;
    if stale_get != -999 || stale_set != -999 || stale_rem != -999 {{
        return 10;
    }}

    // Realloc should reuse h1.index with bumped odd gen (3) without increasing len
    let h1_new: ArenaHandle = arena_alloc.[i64](inout a, 999);
    if h1_new.index != h1.index || h1_new.gen != 3 {{
        return 11;
    }}
    if arena_len(a) != 3 || arena_live_count(a) != 3 {{
        return 12;
    }}
    // Old handle h1 is STILL rejected even though slot is live again (ABA safety)
    if arena_is_live(a, h1) || !arena_is_live(a, h1_new) {{
        return 13;
    }}
    let aba_get: i64 = arena_get(a, h1) catch _e => -888;
    let new_get: i64 = arena_get(a, h1_new) catch _e => -888;
    if aba_get != -888 || new_get != 999 {{
        return 14;
    }}

    // Even generation handle rejected
    let even_h: ArenaHandle = ArenaHandle.{{ index: h1_new.index, gen: 2 }};
    if arena_handle_is_valid(even_h) || arena_is_live(a, even_h) {{
        return 15;
    }}

    // Out-of-bounds index handle rejected
    let oob_h: ArenaHandle = ArenaHandle.{{ index: 99, gen: 1 }};
    let oob_get: i64 = arena_get(a, oob_h) catch _e => -777;
    if arena_is_live(a, oob_h) || oob_get != -777 {{
        return 16;
    }}

    // Growth / reallocation across initial capacity (8 -> 16 -> 32 -> 64)
    var i: i64 = 0;
    var last_h: ArenaHandle = arena_handle_invalid();
    while i < 40 {{
        last_h = arena_alloc.[i64](inout a, 1000 + i);
        i += 1;
    }}
    if arena_live_count(a) != 43 || arena_cap(a) < 43 {{
        return 17;
    }}
    let last_v: i64 = arena_get(a, last_h) catch _e => -1;
    let h0_v: i64 = arena_get(a, h0) catch _e => -1;
    if last_v != 1039 || h0_v != 100 {{
        return 18;
    }}

    // Explicit free followed by scope-exit Drop must not double-free
    arena_free.[i64](inout a);
    if !arena_is_empty(a) || arena_len(a) != 0 || arena_cap(a) != 0 {{
        return 19;
    }}
    return 0;
}}
"""
        c_src = self._emit_compile_run("test_arena_i64", src)
        self.assertIn("Arena__i64", c_src)

    def test_arena_custom_struct_and_drop(self) -> None:
        stdlib_path = STDLIB_GENERIC_FMX.as_posix()
        src = f"""module test_arena_struct;

import "{stdlib_path}";

pub struct Item {{
    pub x: i64,
    pub y: i64,
    pub tag: u32,
}}

pub fn main() -> i32 using (Mem) {{
    var a: Arena[Item] = arena_with_cap.[Item](4);
    let h0: ArenaHandle = arena_alloc.[Item](inout a, Item.{{ x: 10, y: 20, tag: 1 }});
    let h1: ArenaHandle = arena_alloc.[Item](inout a, Item.{{ x: 30, y: 40, tag: 2 }});

    let p0: Item = arena_get(a, h0) catch _e => Item.{{ x: -1, y: -1, tag: 0 }};
    if p0.x != 10 || p0.y != 20 || p0.tag != 1 {{
        return 1;
    }}

    let rc: i64 = arena_set.[Item](inout a, h1, Item.{{ x: 35, y: 45, tag: 3 }}) catch _e => -1;
    if rc != 0 {{
        return 2;
    }}
    let p1: Item = arena_get(a, h1) catch _e => Item.{{ x: -1, y: -1, tag: 0 }};
    if p1.x != 35 || p1.y != 45 || p1.tag != 3 {{
        return 3;
    }}

    let removed: Item = arena_remove.[Item](inout a, h0) catch _e => Item.{{ x: -1, y: -1, tag: 0 }};
    if removed.x != 10 || removed.y != 20 {{
        return 4;
    }}

    // Realloc reuses slot 0 with gen 3
    let h0_new: ArenaHandle = arena_alloc.[Item](inout a, Item.{{ x: 99, y: 100, tag: 9 }});
    if h0_new.index != h0.index || h0_new.gen != 3 {{
        return 5;
    }}
    if arena_is_live(a, h0) {{
        return 6;
    }}

    // Grow beyond initial cap 4
    var k: i64 = 0;
    while k < 12 {{
        let hk: ArenaHandle = arena_alloc.[Item](inout a, Item.{{ x: k, y: k * 2, tag: k as u32 }});
        if !arena_is_live(a, hk) {{
            return 7;
        }}
        k += 1;
    }}
    if arena_live_count(a) != 14 || arena_cap(a) < 14 {{
        return 8;
    }}

    let p0_new: Item = arena_get(a, h0_new) catch _e => Item.{{ x: -1, y: -1, tag: 0 }};
    if p0_new.x != 99 || p0_new.y != 100 || p0_new.tag != 9 {{
        return 9;
    }}
    // Rely on implicit Drop at scope exit (verified leak-free under ASan)
    return 0;
}}
"""
        c_src = self._emit_compile_run("test_arena_struct", src)
        self.assertIn("Arena__Item", c_src)

    def test_concrete_arena_subscript_yield_projection(self) -> None:
        src = """module test_arena_subscript;

struct ArenaHandle {
    index: u32,
    gen: u32,
}

struct ArenaSlotI64 {
    values: [i64; 4],
    gens: [u32; 4],
}

impl ArenaSlotI64 {
    subscript at(self, h: ArenaHandle) -> i64 {
        let i: i64 = h.index as i64;
        if i == 0 && self.gens[0] == h.gen {
            yield self.values[0];
        } else if i == 1 && self.gens[1] == h.gen {
            yield self.values[1];
        } else if i == 2 && self.gens[2] == h.gen {
            yield self.values[2];
        } else {
            yield self.values[3];
        }
    }

    subscript at_mut(inout self, h: ArenaHandle) -> inout i64 {
        let i: i64 = h.index as i64;
        if i == 0 && self.gens[0] == h.gen {
            yield inout self.values[0];
        } else if i == 1 && self.gens[1] == h.gen {
            yield inout self.values[1];
        } else if i == 2 && self.gens[2] == h.gen {
            yield inout self.values[2];
        } else {
            yield inout self.values[3];
        }
    }
}

fn bump(inout x: i64) {
    x += 5;
}

fn main() -> i32 {
    var a: ArenaSlotI64 = ArenaSlotI64.{
        values: [10, 20, 30, 40],
        gens: [1, 1, 1, 1],
    };
    let h1: ArenaHandle = ArenaHandle.{ index: 1, gen: 1 };
    let v: i64 = a[h1];
    a[h1] = 25;
    bump(inout a[h1]);
    if v != 20 || a[h1] != 30 {
        return 1;
    }
    return 0;
}
"""
        c_src = self._emit_compile_run("test_arena_subscript", src)
        self.assertIsNone(re.search(r"\binout\b", c_src), "inout leaked into C23 output")
        self.assertIsNone(re.search(r"\bsubscript\b", c_src), "subscript leaked into C23 output")
        self.assertIsNone(re.search(r"\byield\b", c_src), "yield leaked into C23 output")


if __name__ == "__main__":
    unittest.main()
