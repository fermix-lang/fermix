"""Regression tests for P0-2 runtime/ABI UB hardening in fermix_abi.h & fermix_std.c."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
SCRATCH_DIR = Path(tempfile.gettempdir()) / "fermix_test_runtime_abi_ub"


def _resolve_tool(env_var: str, local_rel: Path, fallbacks: tuple[str, ...]) -> Path:
    if os.environ.get(env_var):
        found = shutil.which(os.environ[env_var])
        if found:
            return Path(found)
        return Path(os.environ[env_var])
    local = Path.home() / local_rel
    if local.exists():
        return local
    for name in fallbacks:
        found = shutil.which(name)
        if found:
            return Path(found)
    return local


GCC16 = _resolve_tool("CC", Path("tools/gcc16/bin/gcc"), ("gcc", "cc", "clang"))
GXX16 = _resolve_tool("CXX", Path("tools/gcc16/bin/g++"), ("g++", "c++", "clang++"))

HARNESS_SRC = r"""
#include "fermix_abi.h"

#ifdef __cplusplus
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#else
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "fermix_std.h"
#endif

static void init_hdr(unsigned char *buf, uint32_t magic, uint32_t struct_bytes) {
    FmxAbiHeader h;
    h.abi_magic = magic;
    h.abi_major = (uint16_t)FERMIX_ABI_MAJOR;
    h.abi_minor = (uint16_t)0U;
    h.struct_bytes = struct_bytes;
    h.flags = (uint32_t)0U;
    memcpy(buf, &h, sizeof(h));
}

static void test_abi_copy_and_align(void) {
    unsigned char buf[64];
    unsigned char dst[64];
    unsigned char expected[32];
    unsigned char raw_ext[sizeof(FmxExtHeader) + 16U];
    const FmxExtHeader *misaligned;
    size_t i;

    /* (a) Overlapping forward copy: dst = src + 4 */
    for (i = 0U; i < sizeof(buf); ++i) {
        buf[i] = (unsigned char)(i + 0x10U);
    }
    init_hdr(buf, FERMIX_ABI_MAGIC, (uint32_t)28U);
    memcpy(expected, buf, 28U);
    assert(fmx_abi_copy_struct(buf + 4U, 32U, buf, 28U) == FMX_ABI_OK);
    assert(memcmp(buf + 4U, expected, 28U) == 0);
    for (i = 28U; i < 32U; ++i) {
        assert(buf[4U + i] == (unsigned char)0U);
    }

    /* (b) Bad abi_magic & struct_bytes > src_bytes / < 16 */
    init_hdr(buf, (uint32_t)0xBAD0BEEFu, (uint32_t)16U);
    assert(fmx_abi_copy_struct(dst, sizeof(dst), buf, 16U) == FMX_ABI_ERR_MAGIC);

    init_hdr(buf, FERMIX_ABI_MAGIC, (uint32_t)25U);
    assert(fmx_abi_copy_struct(dst, sizeof(dst), buf, 24U) == FMX_ABI_ERR_SIZE);

    init_hdr(buf, FERMIX_ABI_MAGIC, (uint32_t)15U);
    assert(fmx_abi_copy_struct(dst, sizeof(dst), buf, 16U) == FMX_ABI_ERR_SIZE);

    /* (c) Misaligned FmxExtHeader * returns FMX_ABI_ERR_ALIGN without UB */
    memset(raw_ext, 0x55, sizeof(raw_ext));
    misaligned = (const FmxExtHeader *)(raw_ext + 1U);
    assert(fmx_abi_validate_ext_chain(misaligned, 0u) == FMX_ABI_ERR_ALIGN);
}

#ifndef __cplusplus
static void test_uninit_buf_ok(void) {
    FermixUninitBuf b = fermix_uninit_buf_alloc_uninit(32U);
    const uint8_t seed[6] = { 'f', 'e', 'r', 'm', 'i', 'x' };
    assert(fermix_uninit_buf_write_slice(&b, seed, sizeof(seed)));
    assert(fermix_uninit_buf_len_init(&b) == 6U);

    /* Self-append from initialized prefix [0, 6) into [6, 12) is UB-free */
    assert(fermix_uninit_buf_write_slice(&b, b.data, 6U));
    assert(fermix_uninit_buf_len_init(&b) == 12U);
    assert(memcmp(b.data + 6U, seed, sizeof(seed)) == 0);

    fermix_uninit_buf_free(&b);
}

static void test_uninit_buf_tail_overlap_trap(void) {
    FermixUninitBuf b = fermix_uninit_buf_alloc_uninit(32U);
    const uint8_t seed[4] = { 1, 2, 3, 4 };
    assert(fermix_uninit_buf_write_slice(&b, seed, sizeof(seed)));
    /* Overlapping uninitialized tail [4, 32) must trap */
    (void)fermix_uninit_buf_write_slice(&b, b.data + 2U, 4U);
    fermix_uninit_buf_free(&b);
}
#endif

int main(int argc, char **argv) {
    test_abi_copy_and_align();
#ifndef __cplusplus
    if (argc > 1 && strcmp(argv[1], "--trap-tail") == 0) {
        test_uninit_buf_tail_overlap_trap();
        return 0;
    }
    test_uninit_buf_ok();
#else
    (void)argc;
    (void)argv;
#endif
    puts("runtime_abi_ub_hardening_ok");
    return 0;
}
"""


class RuntimeAbiUbHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
        cls.harness_c = SCRATCH_DIR / "test_runtime_abi_ub_hardening.c"
        cls.harness_cpp = SCRATCH_DIR / "test_runtime_abi_ub_hardening.cpp"
        cls.harness_c.write_text(HARNESS_SRC, encoding="utf-8")
        cls.harness_cpp.write_text(HARNESS_SRC, encoding="utf-8")

    def _run_c(self, std_flag: str, san_flag: str) -> None:
        exe = SCRATCH_DIR / f"rt_abi_ub_{std_flag}_{san_flag.replace(',', '_')}"
        cmd = [
            str(GCC16),
            "-pipe",
            f"-std={std_flag}",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-fsanitize={san_flag}",
            "-fno-omit-frame-pointer",
            f"-I{RUNTIME_DIR}",
            str(self.harness_c),
            str(RUNTIME_DIR / "fermix_std.c"),
            "-pthread",
            "-o",
            str(exe),
        ]
        comp = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(comp.returncode, 0, f"compile failed ({std_flag}):\n{comp.stderr}")

        env = os.environ.copy()
        env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
        run = subprocess.run(
            [str(exe)], cwd=SCRATCH_DIR, env=env, capture_output=True, text=True, check=False
        )
        self.assertEqual(run.returncode, 0, f"run failed ({std_flag}):\n{run.stderr}")
        self.assertEqual(run.stdout.strip(), "runtime_abi_ub_hardening_ok")
        self.assertEqual(run.stderr.strip(), "")

        trap_run = subprocess.run(
            [str(exe), "--trap-tail"],
            cwd=SCRATCH_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(trap_run.returncode, 0)
        self.assertIn("overlaps uninitialized tail", trap_run.stderr)

    def test_gcc16_c23_asan_ubsan(self) -> None:
        self._run_c("c23", "address,undefined")

    def test_gcc16_c11_ubsan(self) -> None:
        self._run_c("c11", "undefined")

    def test_gxx16_cpp17_ubsan(self) -> None:
        exe = SCRATCH_DIR / "rt_abi_ub_cpp17_ubsan"
        cmd = [
            str(GXX16),
            "-pipe",
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=undefined",
            "-fno-omit-frame-pointer",
            f"-I{RUNTIME_DIR}",
            str(self.harness_cpp),
            "-o",
            str(exe),
        ]
        comp = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(comp.returncode, 0, f"g++ compile failed:\n{comp.stderr}")

        env = os.environ.copy()
        env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
        run = subprocess.run(
            [str(exe)], cwd=SCRATCH_DIR, env=env, capture_output=True, text=True, check=False
        )
        self.assertEqual(run.returncode, 0, f"g++ run failed:\n{run.stderr}")
        self.assertEqual(run.stdout.strip(), "runtime_abi_ub_hardening_ok")
        self.assertEqual(run.stderr.strip(), "")


if __name__ == "__main__":
    unittest.main()
