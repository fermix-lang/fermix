"""C99/C11/C17/C23 portability and handle-free regression tests for runtime/fermix_std.{h,c}."""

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

int main(void) {
    fmx_str_free(0);
    fmx_str_free(-1);
    fmx_ast_free(0);
    fmx_ast_free(-1);
    fmx_atomic_free(0);
    fmx_mutex_free(0);
    fmx_chan_free(0);

    int64_t s = fmx_str_from_cstr("fermix");
    assert(s > 0);
    assert(fmx_str_len(s) == 6);
    assert(fmx_str_slice_eq_cstr(s, 0, 6, "fermix") == 1);
    assert(fmx_str_slice_eq_cstr(s, 1, 3, "erm") == 1);
    assert(fmx_str_slice_eq_cstr(s, 0, 5, "fermix") == 0);
    assert(fmx_str_slice_eq_cstr(s, 0, 6, "fermi") == 0);
    assert(fmx_str_slice_eq_cstr(s, -1, 1, "f") == 0);
    assert(fmx_str_slice_eq_cstr(s, 0, -1, "f") == 0);
    assert(fmx_str_slice_eq_cstr(s, 6, 1, "x") == 0);
    assert(fmx_str_slice_eq_cstr(s, INT64_MAX, 1, "x") == 0);
    assert(fmx_str_slice_eq_cstr(s, 0, INT64_MAX, "x") == 0);
    assert(fmx_str_slice_eq_cstr(s, 0, 0, "") == 1);
    assert(fmx_str_slice_eq_cstr(s, 6, 0, "") == 1);
    assert(fmx_str_slice_eq_cstr(s, 7, 0, "") == 0);
    assert(fmx_str_slice_eq_cstr(s, 0, 6, NULL) == 0);
    assert(fmx_str_slice_eq_cstr(0, 0, 0, "") == 0);
    assert(strcmp(fmx_str_as_cstr(s), "fermix") == 0);

    char copy_buf[16];
    assert(fmx_str_copy_cstr(s, copy_buf, sizeof(copy_buf)) == 6);
    assert(strcmp(copy_buf, "fermix") == 0);

    char trunc_buf[4] = "xxx";
    assert(fmx_str_copy_cstr(s, trunc_buf, sizeof(trunc_buf)) == 6);
    assert(strcmp(trunc_buf, "fer") == 0);

    char one_buf[1] = {'x'};
    assert(fmx_str_copy_cstr(s, one_buf, sizeof(one_buf)) == 6);
    assert(one_buf[0] == '\0');

    assert(fmx_str_copy_cstr(s, NULL, 0) == 6);
    assert(fmx_str_copy_cstr(s, NULL, 4) == -1);
    assert(fmx_str_copy_cstr(0, copy_buf, sizeof(copy_buf)) == -1);
    assert(copy_buf[0] == '\0');

    int64_t empty = fmx_str_new();
    char empty_buf[4] = "xxx";
    assert(fmx_str_copy_cstr(empty, empty_buf, sizeof(empty_buf)) == 0);
    assert(empty_buf[0] == '\0');
    assert(fmx_str_copy_cstr(empty, NULL, 0) == 0);
    fmx_str_free(empty);

    fmx_str_free(s);
    fmx_str_free(s);

    int64_t a = fmx_atomic_new(7);
    assert(a != 0);
    assert(fmx_atomic_load(a) == 7);
    fmx_atomic_free(a);

    uint64_t now = fermix_os_time_ns();
    assert(now > 1000000000000000000ULL);
    puts("ok");
    return 0;
}
"""


def _compiler_candidates() -> list[str]:
    candidates: list[str] = []
    for raw in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if not raw:
            continue
        resolved = shutil.which(raw)
        if resolved and resolved not in candidates:
            candidates.append(resolved)
    return candidates


def _compile_and_run(std: str, work: Path, extra_flags: list[str] | None = None) -> tuple[bool, str]:
    harness_c = work / f"harness_{std}.c"
    harness_c.write_text(HARNESS, encoding="utf-8")
    exe = work / f"harness_{std}{'.exe' if os.name == 'nt' else ''}"
    link_flags = [] if os.name == "nt" else ["-pthread"]
    unsupported = True
    last_error = ""
    for cc in _compiler_candidates():
        cmd = [
            cc,
            f"-std={std}",
            *(extra_flags or []),
            "-Wall",
            "-Wextra",
            "-Werror",
            *link_flags,
            f"-I{RUNTIME_DIR}",
            str(harness_c),
            str(RUNTIME_C),
            "-o",
            str(exe),
        ]
        res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
        if res.returncode == 0:
            run = subprocess.run([str(exe)], cwd=work, capture_output=True, text=True, check=False)
            return run.returncode == 0 and run.stdout.strip() == "ok", f"{cc}: {run.stderr}"
        last_error = f"{cc}: {res.stderr}"
        if "unrecognized command-line option" not in res.stderr and "unknown argument" not in res.stderr:
            unsupported = False
    return False, ("SKIP" if unsupported else last_error)


class RuntimePortabilityTests(unittest.TestCase):
    def test_runtime_has_no_negative_handle_early_returns(self) -> None:
        source = RUNTIME_C.read_text(encoding="utf-8")
        self.assertNotIn("if (h <= 0)", source)
        self.assertNotIn("if (arena_h <= 0)", source)
        self.assertNotIn("if (tid <= 0)", source)

    def test_runtime_uses_single_unix_epoch_clock(self) -> None:
        source = RUNTIME_C.read_text(encoding="utf-8")
        self.assertNotIn("CLOCK_MONOTONIC", source)
        self.assertIn("CLOCK_REALTIME", source)

    def _assert_standard(self, std: str, extra_flags: list[str] | None = None) -> None:
        with tempfile.TemporaryDirectory(prefix=f"fmx_runtime_{std}_") as td:
            ok, detail = _compile_and_run(std, Path(td), extra_flags=extra_flags)
            if detail == "SKIP":
                self.skipTest(f"no available C compiler accepts -std={std}")
            self.assertTrue(ok, f"-std={std} compile/run failed:\n{detail}")

    def test_runtime_compiles_and_runs_under_c99_pedantic(self) -> None:
        self._assert_standard("c99", extra_flags=["-pedantic-errors"])

    def test_runtime_compiles_and_runs_under_c11(self) -> None:
        self._assert_standard("c11")

    def test_runtime_compiles_and_runs_under_c23(self) -> None:
        self._assert_standard("c23")


if __name__ == "__main__":
    unittest.main()
