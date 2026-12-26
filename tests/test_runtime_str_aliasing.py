"""ASan/UBSan tests for self-aliasing safety in runtime/fermix_std.{h,c} string push helpers."""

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

HARNESS = r"""
#include "fermix_std.h"

#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static void test_push_cstr_self_alias(void) {
    FermixStr s = fermix_str_from_cstr("ab");
    /* Repeatedly double the string to force multiple realloc doublings. */
    for (int i = 0; i < 10; ++i) {
        size_t prev_len = s.len;
        const char *self_cstr = fermix_str_as_cstr(&s);
        fermix_str_push_cstr(&s, self_cstr);
        assert(s.len == prev_len * 2);
        assert(s.data[s.len] == '\0');
    }
    assert(s.len == 2048);
    for (size_t i = 0; i < s.len; i += 2) {
        assert(s.data[i] == 'a');
        assert(s.data[i + 1] == 'b');
    }
    fermix_str_free(&s);
}

static void test_push_cstr_interior_alias(void) {
    FermixStr s = fermix_str_from_cstr("0123456789abcdef");
    /* Push interior suffixes repeatedly to force reallocs while aliasing s.data + off. */
    size_t off = 4;
    const char *expected_tail = "456789abcdef";
    size_t tail_len = strlen(expected_tail);
    assert(tail_len == 12);

    size_t prev_len = s.len;
    fermix_str_push_cstr(&s, fermix_str_as_cstr(&s) + off);
    assert(s.len == prev_len + tail_len);
    assert(memcmp(s.data, "0123456789abcdef456789abcdef", s.len) == 0);
    assert(s.data[s.len] == '\0');

    /* Force several more growths from an interior offset. */
    for (int i = 0; i < 8; ++i) {
        size_t cur_len = s.len;
        size_t slice_off = 3;
        size_t expected_add = cur_len - slice_off;
        fermix_str_push_cstr(&s, fermix_str_as_cstr(&s) + slice_off);
        assert(s.len == cur_len + expected_add);
        assert(s.data[s.len] == '\0');
        assert(memcmp(s.data + cur_len, s.data + slice_off, expected_add) == 0);
    }
    fermix_str_free(&s);
}

static void test_push_bytes_self_and_interior_alias(void) {
    FermixStr s = fermix_str_from_cstr("xy");
    /* Full self-alias across multiple realloc doublings. */
    for (int i = 0; i < 9; ++i) {
        size_t prev_len = s.len;
        fermix_str_push_bytes(&s, (const uint8_t *)s.data, s.len);
        assert(s.len == prev_len * 2);
        assert(s.data[s.len] == '\0');
    }
    assert(s.len == 1024);
    for (size_t i = 0; i < s.len; i += 2) {
        assert(s.data[i] == 'x');
        assert(s.data[i + 1] == 'y');
    }
    fermix_str_free(&s);

    /* Interior byte-slice alias across growth. */
    FermixStr t = fermix_str_from_cstr("ABCDEFGH");
    size_t orig_len = t.len;
    assert(orig_len == 8);
    /* Grow until capacity is tight, then push interior slices to trigger realloc. */
    for (int i = 0; i < 8; ++i) {
        size_t cur_len = t.len;
        size_t slice_off = 2;
        size_t slice_len = cur_len - slice_off;
        fermix_str_push_bytes(&t, (const uint8_t *)t.data + slice_off, slice_len);
        assert(t.len == cur_len + slice_len);
        assert(t.data[t.len] == '\0');
        /* The newly appended region must match the bytes starting at slice_off. */
        assert(memcmp(t.data + cur_len, t.data + slice_off, slice_len) == 0);
    }
    assert(memcmp(t.data, "ABCDEFGH", 8) == 0);
    assert(memcmp(t.data + 8, "CDEFGH", 6) == 0);

    /* Verify empty/null early-return paths remain intact. */
    size_t len_before = t.len;
    fermix_str_push_cstr(&t, NULL);
    fermix_str_push_cstr(&t, "");
    fermix_str_push_bytes(&t, NULL, 0);
    assert(t.len == len_before);
    assert(t.data[t.len] == '\0');

    fermix_str_free(&t);
}

int main(void) {
    test_push_cstr_self_alias();
    test_push_cstr_interior_alias();
    test_push_bytes_self_and_interior_alias();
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


class RuntimeStrAliasingTests(unittest.TestCase):
    def test_str_push_self_aliasing_asan_ubsan(self) -> None:
        candidates = _compiler_candidates()
        self.assertTrue(candidates, "no C compiler found")
        link_flags = [] if os.name == "nt" else ["-pthread"]
        with tempfile.TemporaryDirectory(prefix="fmx_str_alias_") as td:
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
                    str(RUNTIME_C),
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
                    return
                last_error = f"{cc}: {res.stderr}"
            self.fail(f"failed to compile ASan/UBSan harness: {last_error}")


if __name__ == "__main__":
    unittest.main()
