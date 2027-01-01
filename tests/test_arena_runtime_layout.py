"""Contract tests for FermixArenaSlot layout, compaction remap, and fmx_ast_get."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_C = REPO_ROOT / "runtime" / "fermix_std.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
STD_COLLECTIONS = REPO_ROOT / "std" / "collections.fmx"
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"


def _detect_cc() -> str:
    env_cc = os.environ.get("CC")
    if env_cc:
        return env_cc
    gcc16 = Path("/home/spark/tools/gcc16/bin/gcc")
    if gcc16.is_file() and os.access(gcc16, os.X_OK):
        return str(gcc16)
    for cc in ("gcc", "clang"):
        found = shutil.which(cc)
        if found:
            return found
    raise RuntimeError("No C compiler found")


def _asan_env() -> dict[str, str]:
    env = os.environ.copy()
    env["ASAN_OPTIONS"] = "detect_leaks=0:halt_on_error=1:abort_on_error=1"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def _find_fermix_compiler() -> Path | None:
    env_fmx = os.environ.get("FERMIX1")
    if env_fmx and Path(env_fmx).is_file():
        return Path(env_fmx)
    for candidate in (
        REPO_ROOT / "build" / "fermix1",
        REPO_ROOT / "bootstrap" / "build" / "fermix1",
        Path("/tmp/wt_arena_p1/fermix2"),
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


class ArenaRuntimeLayoutTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_arena_layout_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _detect_cc()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def test_c_arena_slot_16b_wraparound_and_ast_get(self) -> None:
        src = r"""
#include <assert.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "fermix_std.h"

static_assert(sizeof(FermixArenaSlot) == 16, "FermixArenaSlot must be 16 bytes");

static void test_arena_basics_and_aba(void) {
    FermixArena a = fermix_arena_new();
    int64_t val = 0;

    FermixHandle h0 = fermix_arena_alloc(&a, 100);
    FermixHandle h1 = fermix_arena_alloc(&a, 200);
    FermixHandle h2 = fermix_arena_alloc(&a, 300);
    assert((h0.gen & 1U) == 1U && h0.gen != 0U);
    assert((h1.gen & 1U) == 1U && h1.gen != 0U);
    assert((h2.gen & 1U) == 1U && h2.gen != 0U);
    assert(fermix_arena_live_count(&a) == 3);

    assert(fermix_arena_get(&a, h1, &val) && val == 200);
    assert(fermix_arena_set(&a, h1, 250));
    assert(fermix_arena_get(&a, h1, &val) && val == 250);

    /* Reject forged gen=0 and even gen handles */
    FermixHandle zero_h = { .index = h1.index, .gen = 0U };
    FermixHandle even_h = { .index = h1.index, .gen = h1.gen + 1U };
    assert(!fermix_arena_get(&a, zero_h, &val));
    assert(!fermix_arena_set(&a, zero_h, 999));
    assert(!fermix_arena_remove(&a, zero_h));
    assert(!fermix_arena_get(&a, even_h, &val));
    assert(!fermix_arena_set(&a, even_h, 999));
    assert(!fermix_arena_remove(&a, even_h));

    /* Remove and verify free-list slot becomes even & non-zero */
    assert(fermix_arena_remove(&a, h1));
    assert(fermix_arena_live_count(&a) == 2);
    assert(!fermix_arena_get(&a, h1, &val));
    assert(!fermix_arena_remove(&a, h1));
    assert((a.slots[h1.index].gen & 1U) == 0U && a.slots[h1.index].gen != 0U);

    /* Reuse slot; verify ABA rejection */
    FermixHandle h1_new = fermix_arena_alloc(&a, 299);
    assert(h1_new.index == h1.index);
    assert(h1_new.gen != h1.gen);
    assert((h1_new.gen & 1U) == 1U);
    assert(!fermix_arena_get(&a, h1, &val));
    assert(!fermix_arena_set(&a, h1, 123));
    assert(!fermix_arena_remove(&a, h1));
    assert(fermix_arena_get(&a, h1_new, &val) && val == 299);

    fermix_arena_free(&a);
}

static void test_arena_gen_wraparound(void) {
    FermixArena a = fermix_arena_new();
    int64_t val = 0;

    a.max_gen = UINT32_MAX;
    FermixHandle h = fermix_arena_alloc(&a, 42);
    assert(h.gen == UINT32_MAX);
    assert(fermix_arena_get(&a, h, &val) && val == 42);

    /* Remove at UINT32_MAX must wrap to even non-zero (2U) */
    assert(fermix_arena_remove(&a, h));
    assert(a.slots[h.index].gen == 2U);
    assert(!fermix_arena_get(&a, h, &val));

    /* Reuse must advance from 2U to odd non-zero (3U) */
    FermixHandle h_new = fermix_arena_alloc(&a, 77);
    assert(h_new.index == h.index);
    assert(h_new.gen == 3U);
    assert(!fermix_arena_get(&a, h, &val));
    assert(fermix_arena_get(&a, h_new, &val) && val == 77);

    /* Compact at max_gen=UINT32_MAX must wrap to odd non-zero (1U) */
    a.max_gen = UINT32_MAX;
    FermixArenaCompaction c = fermix_arena_compact(&a);
    assert(c.count == 1);
    assert(c.remaps[0].new_handle.gen == 1U);
    assert((c.remaps[0].new_handle.gen & 1U) == 1U);
    assert(fermix_arena_get(&a, c.remaps[0].new_handle, &val) && val == 77);
    assert(!fermix_arena_get(&a, h_new, &val));

    fermix_arena_compaction_free(&c);
    fermix_arena_free(&a);
}

static void test_arena_compact_sorted_remaps(void) {
    /* Empty compaction */
    FermixArena empty = fermix_arena_new();
    FermixArenaCompaction ce = fermix_arena_compact(&empty);
    assert(ce.count == 0);
    fermix_arena_compaction_free(&ce);
    fermix_arena_free(&empty);

    /* 1-element compaction */
    FermixArena one = fermix_arena_new();
    FermixHandle ho = fermix_arena_alloc(&one, 9);
    FermixArenaCompaction co = fermix_arena_compact(&one);
    assert(co.count == 1);
    assert(co.remaps[0].old_handle.index == ho.index);
    assert(co.remaps[0].old_handle.gen == ho.gen);
    fermix_arena_compaction_free(&co);
    fermix_arena_free(&one);

    /* Large N=10000 sparse compaction */
    const size_t N = 10000;
    FermixArena a = fermix_arena_new();
    FermixHandle *handles = (FermixHandle *)malloc(N * sizeof(FermixHandle));
    assert(handles != nullptr);
    for (size_t i = 0; i < N; ++i) {
        handles[i] = fermix_arena_alloc(&a, (int64_t)(i * 3 + 1));
    }
    for (size_t i = 0; i < N; i += 2) {
        assert(fermix_arena_remove(&a, handles[i]));
    }
    FermixArenaCompaction c = fermix_arena_compact(&a);
    assert(c.count == N / 2);
    for (size_t i = 1; i < c.count; ++i) {
        assert(c.remaps[i - 1].old_handle.index < c.remaps[i].old_handle.index);
    }
    for (size_t i = 0; i < c.count; ++i) {
        int64_t v = 0;
        assert(fermix_arena_get(&a, c.remaps[i].new_handle, &v));
        assert(v == (int64_t)((c.remaps[i].old_handle.index) * 3 + 1));
    }
    fermix_arena_compaction_free(&c);
    free(handles);
    fermix_arena_free(&a);
}

static void test_ast_get(void) {
    int64_t arena = fmx_ast_new();
    assert(arena > 0);
    int64_t n0 = fmx_ast_push(arena, 11, -1, 33, 44);
    int64_t n1 = fmx_ast_push(arena, 0, INT64_MIN, INT64_MAX, -7);
    assert(n0 == 0 && n1 == 1);

    int64_t tag = 0, a = 0, b = 0, c = 0;
    assert(fmx_ast_get(arena, n0, &tag, &a, &b, &c));
    assert(tag == 11 && a == -1 && b == 33 && c == 44);

    /* Backward compatibility with individual getters */
    assert(fmx_ast_tag(arena, n0) == 11);
    assert(fmx_ast_a(arena, n0) == -1);
    assert(fmx_ast_b(arena, n0) == 33);
    assert(fmx_ast_c(arena, n0) == 44);

    /* Partial NULL out pointers */
    tag = 999; b = 999;
    assert(fmx_ast_get(arena, n1, &tag, nullptr, &b, nullptr));
    assert(tag == 0 && b == INT64_MAX);

    /* Invalid arena / node_id */
    assert(!fmx_ast_get(0, 0, &tag, &a, &b, &c));
    assert(!fmx_ast_get(-1, 0, &tag, &a, &b, &c));
    assert(!fmx_ast_get(arena + 99, 0, &tag, &a, &b, &c));
    assert(!fmx_ast_get(arena, -1, &tag, &a, &b, &c));
    assert(!fmx_ast_get(arena, 2, &tag, &a, &b, &c));

    fmx_ast_free(arena);
    assert(!fmx_ast_get(arena, n0, &tag, &a, &b, &c));
}

static void test_ast_len(void) {
    /* Invalid handles fail closed to -1 */
    assert(fmx_ast_len(0) == -1);
    assert(fmx_ast_len(-1) == -1);
    assert(fmx_ast_len(999999) == -1);

    /* Empty arena returns 0 */
    int64_t arena = fmx_ast_new();
    assert(arena > 0);
    assert(fmx_ast_len(arena) == 0);

    /* Pushing N nodes returns N */
    const int64_t N = 5;
    for (int64_t i = 0; i < N; ++i) {
        int64_t nid = fmx_ast_push(arena, i + 1, i, i * 2, i * 3);
        assert(nid == i);
        assert(fmx_ast_len(arena) == i + 1);
    }
    assert(fmx_ast_len(arena) == N);
    assert(fmx_ast_len(arena + 99) == -1);

    /* Freed arena fails closed to -1 */
    fmx_ast_free(arena);
    assert(fmx_ast_len(arena) == -1);
}

int main(void) {
    test_arena_basics_and_aba();
    test_arena_gen_wraparound();
    test_arena_compact_sorted_remaps();
    test_ast_get();
    test_ast_len();
    printf("OK\n");
    return 0;
}
"""
        c_path = self.work / "arena_layout_test.c"
        bin_path = self.work / "arena_layout_test"
        c_path.write_text(src, encoding="utf-8")
        subprocess.run(
            [
                self.cc,
                "-std=c23",
                "-pipe",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                f"-I{RUNTIME_DIR}",
                str(c_path),
                str(RUNTIME_C),
                "-lpthread",
                "-o",
                str(bin_path),
            ],
            check=True,
        )
        res = subprocess.run(
            [str(bin_path)],
            env=_asan_env(),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(res.stdout.strip(), "OK")

    def test_fermix_binary_search_compaction_remap(self) -> None:
        fermix_bin = _find_fermix_compiler()
        if fermix_bin is None:
            self.skipTest("No fermix compiler binary available")

        prog = """module test_arena_remap;
import "__COLLECTIONS_PATH__";

fn main() -> i32 using (FFI, Mem) {
    // Empty compaction
    var empty_a: Arena = arena_new();
    var empty_c: ArenaCompaction = arena_compact(inout empty_a);
    var out: FermixHandle = FermixHandle.{ index: 0, gen: 0 };
    if arena_compaction_remap(inout empty_c, FermixHandle.{ index: 0, gen: 1 }, inout out) {
        return 1;
    }

    // 1-element compaction
    var one_a: Arena = arena_new();
    let ho: FermixHandle = arena_alloc(inout one_a, 777);
    var one_c: ArenaCompaction = arena_compact(inout one_a);
    if !arena_compaction_remap(inout one_c, ho, inout out) {
        return 2;
    }
    var val: i64 = 0;
    if !arena_get(inout one_a, out, inout val) || val != 777 {
        return 3;
    }
    // Stale gen at valid index
    if arena_compaction_remap(inout one_c, FermixHandle.{ index: ho.index, gen: ho.gen + 2 }, inout out) {
        return 4;
    }

    // Large N = 10,000 compaction remap (remove even indices, keep odd indices)
    var a: Arena = arena_new();
    let n: usize = 10000;
    var hs: VecI64 = vec_i64_new();
    var gs: VecI64 = vec_i64_new();
    var i: usize = 0;
    while i < n {
        let h: FermixHandle = arena_alloc(inout a, (i as i64) * 5 + 3);
        vec_i64_push(inout hs, h.index as i64);
        vec_i64_push(inout gs, h.gen as i64);
        i += 1;
    }
    i = 0;
    while i < n {
        let h: FermixHandle = FermixHandle.{
            index: vec_i64_get(inout hs, i) as u32,
            gen: vec_i64_get(inout gs, i) as u32,
        };
        if !arena_remove(inout a, h) {
            return 5;
        }
        i += 2;
    }
    var c: ArenaCompaction = arena_compact(inout a);
    if arena_compaction_count(inout c) != 5000 {
        return 6;
    }

    // Missing (removed) index checks: first (0), middle (5000), last (9998)
    let miss0: FermixHandle = FermixHandle.{ index: vec_i64_get(inout hs, 0) as u32, gen: vec_i64_get(inout gs, 0) as u32 };
    let miss_m: FermixHandle = FermixHandle.{ index: vec_i64_get(inout hs, 5000) as u32, gen: vec_i64_get(inout gs, 5000) as u32 };
    let miss_l: FermixHandle = FermixHandle.{ index: vec_i64_get(inout hs, 9998) as u32, gen: vec_i64_get(inout gs, 9998) as u32 };
    if arena_compaction_remap(inout c, miss0, inout out) { return 7; }
    if arena_compaction_remap(inout c, miss_m, inout out) { return 8; }
    if arena_compaction_remap(inout c, miss_l, inout out) { return 9; }

    // First (1), middle (5001), last (9999) + full sweep
    i = 1;
    while i < n {
        let old_h: FermixHandle = FermixHandle.{
            index: vec_i64_get(inout hs, i) as u32,
            gen: vec_i64_get(inout gs, i) as u32,
        };
        var nh: FermixHandle = FermixHandle.{ index: 0, gen: 0 };
        if !arena_compaction_remap(inout c, old_h, inout nh) {
            return 10;
        }
        var v: i64 = 0;
        if !arena_get(inout a, nh, inout v) || v != (i as i64) * 5 + 3 {
            return 11;
        }
        i += 2;
    }

    return 0;
}
"""
        fmx_path = self.work / "test_remap.fmx"
        c_out = self.work / "test_remap.c"
        bin_out = self.work / "test_remap"
        fmx_path.write_text(prog.replace("__COLLECTIONS_PATH__", str(STD_COLLECTIONS)), encoding="utf-8")
        subprocess.run(
            [str(fermix_bin), "emit", str(fmx_path), str(c_out)],
            cwd=REPO_ROOT,
            check=True,
        )
        subprocess.run(
            [
                self.cc,
                "-std=c23",
                "-pipe",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                f"-I{RUNTIME_DIR}",
                str(c_out),
                str(RUNTIME_C),
                "-lpthread",
                "-o",
                str(bin_out),
            ],
            check=True,
        )
        subprocess.run([str(bin_out)], env=_asan_env(), check=True)


if __name__ == "__main__":
    unittest.main()
