"""ASan/UBSan tests for overflow-safe arithmetic in runtime/fermix_std.c."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
TMP_ROOT = Path("/tmp/wt_fermix_rt_arith")

HARNESS = r"""
#include "fermix_std.c"

#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static void test_hashmap_should_grow_small_exact(void) {
    const size_t caps[] = { 0, 8, 16, 32, 64 };
    for (size_t ci = 0; ci < sizeof(caps) / sizeof(caps[0]); ++ci) {
        size_t cap = caps[ci];
        for (size_t used = 0; used <= cap; ++used) {
            bool expected = (used + 1) * 10 >= cap * 7;
            bool actual_len = fermix_hashmap_should_grow(used, 0, cap);
            bool actual_split = fermix_hashmap_should_grow(used / 2, used - used / 2, cap);
            assert(actual_len == expected);
            assert(actual_split == expected);
        }
    }
}

static void test_hashmap_should_grow_large_no_wrap(void) {
    /* Overflowing len + tombstones must trigger growth. */
    assert(fermix_hashmap_should_grow(SIZE_MAX, 1, SIZE_MAX));
    assert(fermix_hashmap_should_grow(SIZE_MAX / 2 + 1, SIZE_MAX / 2 + 1, SIZE_MAX));
    assert(fermix_hashmap_should_grow(SIZE_MAX, 0, SIZE_MAX));

    /* Huge capacities near SIZE_MAX must match exact ceil(0.7 * cap) - 1 boundary. */
    const size_t large_caps[] = {
        SIZE_MAX,
        SIZE_MAX - 1,
        SIZE_MAX - 9,
        SIZE_MAX / 2 + 1,
        SIZE_MAX / 7 + 1,
        SIZE_MAX / 10 + 1,
    };
    for (size_t ci = 0; ci < sizeof(large_caps) / sizeof(large_caps[0]); ++ci) {
        size_t cap = large_caps[ci];
        size_t threshold = (cap / 10) * 7 + ((cap % 10) * 7 + 9) / 10;
        assert(threshold > 1);
        assert(!fermix_hashmap_should_grow(0, 0, cap));
        assert(!fermix_hashmap_should_grow(threshold - 2, 0, cap));
        assert(fermix_hashmap_should_grow(threshold - 1, 0, cap));
        assert(fermix_hashmap_should_grow(threshold, 0, cap));
        assert(fermix_hashmap_should_grow(cap - 1, 0, cap));
        assert(fermix_hashmap_should_grow((threshold - 2) / 2, (threshold - 2) - (threshold - 2) / 2, cap) == false);
        assert(fermix_hashmap_should_grow((threshold - 1) / 2, (threshold - 1) - (threshold - 1) / 2, cap) == true);
    }
}

static void test_hashmap_insert_growth_thresholds(void) {
    FermixHashMapI64 m = fermix_hashmap_i64_new();
    assert(m.cap == 0);

    /* 1st insert initializes cap to 16. */
    assert(fermix_hashmap_i64_insert(&m, 0, 0));
    assert(m.cap == 16);

    /* cap=16: (10+1)*10 = 110 < 112 (no grow); (11+1)*10 = 120 >= 112 (grow to 32). */
    for (int64_t k = 1; k < 11; ++k) {
        assert(fermix_hashmap_i64_insert(&m, k, k));
        assert(m.cap == 16);
    }
    assert(fermix_hashmap_i64_insert(&m, 11, 11));
    assert(m.cap == 32);

    /* cap=32: (21+1)*10 = 220 < 224 (no grow); (22+1)*10 = 230 >= 224 (grow to 64). */
    for (int64_t k = 12; k < 22; ++k) {
        assert(fermix_hashmap_i64_insert(&m, k, k));
        assert(m.cap == 32);
    }
    assert(fermix_hashmap_i64_insert(&m, 22, 22));
    assert(m.cap == 64);

    /* cap=64: (43+1)*10 = 440 < 448 (no grow); (44+1)*10 = 450 >= 448 (grow to 128). */
    for (int64_t k = 23; k < 44; ++k) {
        assert(fermix_hashmap_i64_insert(&m, k, k));
        assert(m.cap == 64);
    }
    assert(fermix_hashmap_i64_insert(&m, 44, 44));
    assert(m.cap == 128);

    fermix_hashmap_i64_free(&m);
}

int main(int argc, char **argv) {
    if (argc == 2) {
        if (strcmp(argv[1], "trap_str_len_max_0") == 0) {
            FermixStr s = { .data = NULL, .len = SIZE_MAX, .cap = SIZE_MAX };
            fermix_str_reserve(&s, 0);
            return 0;
        }
        if (strcmp(argv[1], "trap_str_len_max_1") == 0) {
            FermixStr s = { .data = NULL, .len = SIZE_MAX, .cap = SIZE_MAX };
            fermix_str_reserve(&s, 1);
            return 0;
        }
        if (strcmp(argv[1], "trap_str_len_near_max") == 0) {
            FermixStr s = { .data = NULL, .len = SIZE_MAX - 1, .cap = SIZE_MAX };
            fermix_str_reserve(&s, 1);
            return 0;
        }
        return 2;
    }

    test_hashmap_should_grow_small_exact();
    test_hashmap_should_grow_large_no_wrap();
    test_hashmap_insert_growth_thresholds();
    puts("ok");
    return 0;
}
"""


def _compiler_candidates() -> list[str]:
    candidates: list[str] = []
    gcc16 = Path("/home/spark/tools/gcc16/bin/gcc")
    raw_list: list[str | None] = [
        os.environ.get("CC"),
        str(gcc16) if gcc16.is_file() else None,
        "gcc",
        "clang",
        "cc",
    ]
    for raw in raw_list:
        if not raw:
            continue
        resolved = raw if os.path.isabs(raw) and os.path.isfile(raw) else shutil.which(raw)
        if resolved and resolved not in candidates:
            candidates.append(resolved)
    return candidates


class RuntimeCheckedArithTests(unittest.TestCase):
    def test_checked_arith_asan_ubsan(self) -> None:
        candidates = _compiler_candidates()
        self.assertTrue(candidates, "no C compiler found")
        link_flags = [] if os.name == "nt" else ["-pthread"]
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="fmx_arith_", dir=TMP_ROOT) as td:
            work = Path(td)
            harness_c = work / "harness.c"
            harness_c.write_text(HARNESS, encoding="utf-8")
            exe = work / "harness"
            last_error = ""
            for cc in candidates:
                cmd = [
                    cc,
                    "-pipe",
                    "-std=c11",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-pedantic",
                    "-fsanitize=address,undefined",
                    "-fno-omit-frame-pointer",
                    "-g",
                    *link_flags,
                    f"-I{RUNTIME_DIR}",
                    str(harness_c),
                    "-o",
                    str(exe),
                ]
                res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
                if res.returncode == 0:
                    env = dict(os.environ)
                    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
                    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1"

                    run = subprocess.run(
                        [str(exe)],
                        cwd=work,
                        env=env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(
                        run.returncode,
                        0,
                        f"sanitizer run failed ({cc}): stdout={run.stdout!r} stderr={run.stderr!r}",
                    )
                    self.assertEqual(run.stdout.strip(), "ok")
                    self.assertEqual(run.stderr.strip(), "")

                    for case in ("trap_str_len_max_0", "trap_str_len_max_1", "trap_str_len_near_max"):
                        trap_run = subprocess.run(
                            [str(exe), case],
                            cwd=work,
                            env=env,
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertNotEqual(
                            trap_run.returncode,
                            0,
                            f"{case} did not trap: stdout={trap_run.stdout!r} stderr={trap_run.stderr!r}",
                        )
                        self.assertIn(
                            "FermixStr length overflow",
                            trap_run.stderr,
                            f"{case} unexpected stderr: {trap_run.stderr!r}",
                        )
                    return
                last_error = f"{cc}: {res.stderr}"
            self.fail(f"failed to compile ASan/UBSan harness: {last_error}")


if __name__ == "__main__":
    unittest.main()
