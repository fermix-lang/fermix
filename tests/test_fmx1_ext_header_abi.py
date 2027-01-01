"""Contract-scoped tests for FMX1 Tier 1 C ABI extensibility header & validators."""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
SCRATCH_DIR = Path("/tmp/wt_fmx1cabi")

HARNESS_C = r"""
#include "fermix_abi.h"

#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static FmxExtHeader make_node(
    uint32_t ext_id,
    uint32_t ext_bytes,
    const FmxExtHeader *next
) {
    FmxExtHeader h;
    h.magic = FMX_EXT_MAGIC;
    h.ext_id = ext_id;
    h.ext_bytes = ext_bytes;
    h.flags = (uint32_t)0u;
    h.next = next;
    return h;
}

static void test_constants_and_layout(void) {
    /* High-16 INCOMPAT flag bits */
    assert(FMX_ABI_INCOMPAT_REQUIRES_SIMD == ((uint32_t)1u << 16));
    assert(FMX_ABI_INCOMPAT_VEC128 == ((uint32_t)1u << 17));
    assert(FMX_ABI_INCOMPAT_TABLE64 == ((uint32_t)1u << 18));
    assert(FMX_ABI_INCOMPAT_HAS_EXT_CHAIN == ((uint32_t)1u << 19));
    assert(FMX_ABI_INCOMPAT_REQ_EXT_CHAIN == ((uint32_t)1u << 20));
    assert(FMX_ABI_INCOMPAT_MASK == (uint32_t)0xFFFF0000u);
    assert((FMX_ABI_INCOMPAT_REQUIRES_SIMD & FMX_ABI_INCOMPAT_MASK) != 0u);
    assert((FMX_ABI_INCOMPAT_VEC128 & FMX_ABI_INCOMPAT_MASK) != 0u);
    assert((FMX_ABI_INCOMPAT_TABLE64 & FMX_ABI_INCOMPAT_MASK) != 0u);
    assert((FMX_ABI_INCOMPAT_HAS_EXT_CHAIN & FMX_ABI_INCOMPAT_MASK) != 0u);
    assert((FMX_ABI_INCOMPAT_REQ_EXT_CHAIN & FMX_ABI_INCOMPAT_MASK) != 0u);

    /* Trap code partition ranges */
    assert(FMX_TRAP_RANGE_CORE_BASE == 0x0000u && FMX_TRAP_RANGE_CORE_END == 0x00FFu);
    assert(FMX_TRAP_RANGE_ABI_BASE == 0x0100u && FMX_TRAP_RANGE_ABI_END == 0x01FFu);
    assert(FMX_TRAP_RANGE_KERNEL_BASE == 0x0200u && FMX_TRAP_RANGE_KERNEL_END == 0x02FFu);
    assert(FMX_TRAP_RANGE_FPGA_BASE == 0x0300u && FMX_TRAP_RANGE_FPGA_END == 0x03FFu);
    assert(FMX_TRAP_RANGE_EXP_BASE == 0x8000u && FMX_TRAP_RANGE_EXP_END == 0xFFFFu);

    /* Extension magic, critical bit, and 8 reserved post-1.0 IDs */
    assert(FMX_EXT_MAGIC == (uint32_t)0x45584D46u);
    assert(FMX_EXT_CRITICAL_BIT == (uint32_t)0x80000000u);
    assert(FMX_EXT_MAX_NODES == 16U);
    assert(FMX_EXT_MAX_TOTAL_BYTES == (uint32_t)4096u);
    assert(FMX_EXT_ID_SIMD_DISPATCH == 1u);
    assert(FMX_EXT_ID_ASSOC_VWT == 2u);
    assert(FMX_EXT_ID_ENUM_LAYOUT == 3u);
    assert(FMX_EXT_ID_CAP_WITNESS == 4u);
    assert(FMX_EXT_ID_ALLOC_VTABLE == 5u);
    assert(FMX_EXT_ID_ASYNC_SHIM == 6u);
    assert(FMX_EXT_ID_DMA_DESC == 7u);
    assert(FMX_EXT_ID_TRAP_EX == 8u);

    /* FmxExtHeader native pointer field offsets */
    assert(sizeof(FmxAbiHeader) == 16U);
    assert(offsetof(FmxExtHeader, magic) == 0U);
    assert(offsetof(FmxExtHeader, ext_id) == 4U);
    assert(offsetof(FmxExtHeader, ext_bytes) == 8U);
    assert(offsetof(FmxExtHeader, flags) == 12U);
    assert(offsetof(FmxExtHeader, next) == 16U);
}

static void init_header(unsigned char *buf, uint32_t magic, uint32_t struct_bytes) {
    FmxAbiHeader hdr;
    hdr.abi_magic = magic;
    hdr.abi_major = (uint16_t)FERMIX_ABI_MAJOR;
    hdr.abi_minor = (uint16_t)0U;
    hdr.struct_bytes = struct_bytes;
    hdr.flags = (uint32_t)0U;
    memcpy(buf, &hdr, sizeof(hdr));
}

static void test_copy_struct(void) {
    unsigned char src[32];
    unsigned char dst[64];
    unsigned char overlap[40];
    unsigned char expected[32];
    size_t i;

    for (i = 0U; i < sizeof(src); ++i) {
        src[i] = (unsigned char)(i + 1U);
    }
    init_header(src, FERMIX_ABI_MAGIC, (uint32_t)16U);
    memset(dst, 0xAA, sizeof(dst));

    /* NULL checks */
    assert(fmx_abi_copy_struct(NULL, 16U, src, 16U) == FMX_ABI_ERR_NULL);
    assert(fmx_abi_copy_struct(dst, 16U, NULL, 16U) == FMX_ABI_ERR_NULL);

    /* Size boundary checks */
    assert(fmx_abi_copy_struct(dst, 16U, src, 15U) == FMX_ABI_ERR_SIZE);
    assert(fmx_abi_copy_struct(dst, 15U, src, 16U) == FMX_ABI_ERR_SIZE);
    assert(fmx_abi_copy_struct(dst, 16U, src, 17U) == FMX_ABI_ERR_SIZE);
    assert(fmx_abi_copy_struct(dst, 0U, src, 0U) == FMX_ABI_ERR_SIZE);

    /* Bad magic and invalid struct_bytes checks */
    init_header(src, (uint32_t)0xDEADBEEFu, (uint32_t)16U);
    assert(fmx_abi_copy_struct(dst, 16U, src, 16U) == FMX_ABI_ERR_MAGIC);
    init_header(src, FERMIX_ABI_MAGIC, (uint32_t)15U);
    assert(fmx_abi_copy_struct(dst, 16U, src, 16U) == FMX_ABI_ERR_SIZE);
    init_header(src, FERMIX_ABI_MAGIC, (uint32_t)33U);
    assert(fmx_abi_copy_struct(dst, sizeof(dst), src, sizeof(src)) == FMX_ABI_ERR_SIZE);

    /* Exact 16-byte copy */
    init_header(src, FERMIX_ABI_MAGIC, (uint32_t)16U);
    memset(dst, 0xAA, sizeof(dst));
    assert(fmx_abi_copy_struct(dst, 16U, src, 16U) == FMX_ABI_OK);
    for (i = 0U; i < 16U; ++i) {
        assert(dst[i] == src[i]);
    }
    assert(dst[16] == (unsigned char)0xAAU);

    /* Widening copy zero-fills [src_bytes, dst_bytes) */
    init_header(src, FERMIX_ABI_MAGIC, (uint32_t)sizeof(src));
    memset(dst, 0xAA, sizeof(dst));
    assert(fmx_abi_copy_struct(dst, sizeof(dst), src, sizeof(src)) == FMX_ABI_OK);
    for (i = 0U; i < sizeof(src); ++i) {
        assert(dst[i] == src[i]);
    }
    for (i = sizeof(src); i < sizeof(dst); ++i) {
        assert(dst[i] == (unsigned char)0U);
    }

    /* Overlapping forward shift copy (dst = src + 4) */
    for (i = 0U; i < sizeof(overlap); ++i) {
        overlap[i] = (unsigned char)(i + 1U);
    }
    init_header(overlap, FERMIX_ABI_MAGIC, (uint32_t)24U);
    memcpy(expected, overlap, 24U);
    assert(fmx_abi_copy_struct(overlap + 4U, 24U, overlap, 24U) == FMX_ABI_OK);
    assert(memcmp(overlap + 4U, expected, 24U) == 0);
}

static void test_ext_chain_valid_and_invalid(void) {
    FmxExtHeader n1;
    FmxExtHeader n2;
    FmxExtHeader n3;
    FmxExtHeader chain16[16];
    FmxExtHeader chain17[17];
    uint32_t mask;
    size_t i;

    /* Empty chain is valid */
    assert(fmx_abi_validate_ext_chain(NULL, 0u) == FMX_ABI_OK);

    /* Valid single non-critical extension */
    n1 = make_node(FMX_EXT_ID_SIMD_DISPATCH, (uint32_t)sizeof(FmxExtHeader), NULL);
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_OK);

    /* Valid multi-node chain with one known critical extension */
    n3 = make_node(FMX_EXT_ID_TRAP_EX, (uint32_t)sizeof(FmxExtHeader), NULL);
    n2 = make_node(
        FMX_EXT_ID_CAP_WITNESS | FMX_EXT_CRITICAL_BIT,
        (uint32_t)sizeof(FmxExtHeader) + 32u,
        &n3
    );
    n1 = make_node(FMX_EXT_ID_SIMD_DISPATCH, (uint32_t)sizeof(FmxExtHeader), &n2);
    mask = ((uint32_t)1u << FMX_EXT_ID_CAP_WITNESS);
    assert(fmx_abi_validate_ext_chain(&n1, mask) == FMX_ABI_OK);

    /* Unknown critical bit31=1 fails closed */
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_ERR_UNKNOWN_CRIT);

    /* Critical ID >= 32 fails closed without UB shift */
    n1 = make_node((uint32_t)40u | FMX_EXT_CRITICAL_BIT, (uint32_t)sizeof(FmxExtHeader), NULL);
    assert(fmx_abi_validate_ext_chain(&n1, (uint32_t)0xFFFFFFFFu) == FMX_ABI_ERR_UNKNOWN_CRIT);

    /* Bad magic */
    n1 = make_node(FMX_EXT_ID_ASSOC_VWT, (uint32_t)sizeof(FmxExtHeader), NULL);
    n1.magic = (uint32_t)0xDEADBEEFu;
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_ERR_MAGIC);

    /* Undersized node */
    n1 = make_node(FMX_EXT_ID_ASSOC_VWT, (uint32_t)sizeof(FmxExtHeader) - 1u, NULL);
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_ERR_SIZE);

    /* uint32_t overflow attack */
    n1 = make_node(FMX_EXT_ID_ASSOC_VWT, (uint32_t)0xFFFFFFFFu, NULL);
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_ERR_OVERFLOW);

    n2 = make_node(FMX_EXT_ID_ENUM_LAYOUT, (uint32_t)0xFFFFFFF0u, NULL);
    n1 = make_node(FMX_EXT_ID_ASSOC_VWT, 64u, &n2);
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_ERR_OVERFLOW);

    /* Exactly 4096 B cumulative is valid; 4097 B fails */
    n2 = make_node(FMX_EXT_ID_ENUM_LAYOUT, 2048u, NULL);
    n1 = make_node(FMX_EXT_ID_ASSOC_VWT, 2048u, &n2);
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_OK);

    n2.ext_bytes = 2049u;
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_ERR_OVERFLOW);

    /* Self-cycle */
    n1 = make_node(FMX_EXT_ID_ALLOC_VTABLE, (uint32_t)sizeof(FmxExtHeader), NULL);
    n1.next = &n1;
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_ERR_CYCLE);

    /* 3-node cycle back to middle */
    n3 = make_node(FMX_EXT_ID_DMA_DESC, (uint32_t)sizeof(FmxExtHeader), NULL);
    n2 = make_node(FMX_EXT_ID_ASYNC_SHIM, (uint32_t)sizeof(FmxExtHeader), &n3);
    n1 = make_node(FMX_EXT_ID_ALLOC_VTABLE, (uint32_t)sizeof(FmxExtHeader), &n2);
    n3.next = &n2;
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_ERR_CYCLE);

    /* Duplicate ext_id (exact and critical/non-critical dual flag) */
    n2 = make_node(FMX_EXT_ID_SIMD_DISPATCH, (uint32_t)sizeof(FmxExtHeader), NULL);
    n1 = make_node(FMX_EXT_ID_SIMD_DISPATCH, (uint32_t)sizeof(FmxExtHeader), &n2);
    assert(fmx_abi_validate_ext_chain(&n1, 0u) == FMX_ABI_ERR_DUPLICATE_ID);

    n2 = make_node(
        FMX_EXT_ID_SIMD_DISPATCH | FMX_EXT_CRITICAL_BIT,
        (uint32_t)sizeof(FmxExtHeader),
        NULL
    );
    mask = ((uint32_t)1u << FMX_EXT_ID_SIMD_DISPATCH);
    assert(fmx_abi_validate_ext_chain(&n1, mask) == FMX_ABI_ERR_DUPLICATE_ID);

    /* Exactly 16 nodes succeeds */
    for (i = 0U; i < 16U; ++i) {
        chain16[i] = make_node(
            (uint32_t)(i + 1U),
            (uint32_t)sizeof(FmxExtHeader),
            (i + 1U < 16U) ? &chain16[i + 1U] : NULL
        );
    }
    assert(fmx_abi_validate_ext_chain(&chain16[0], 0u) == FMX_ABI_OK);

    /* 17 nodes fails */
    for (i = 0U; i < 17U; ++i) {
        chain17[i] = make_node(
            (uint32_t)(i + 1U),
            (uint32_t)sizeof(FmxExtHeader),
            (i + 1U < 17U) ? &chain17[i + 1U] : NULL
        );
    }
    assert(fmx_abi_validate_ext_chain(&chain17[0], 0u) == FMX_ABI_ERR_TOO_MANY_NODES);

    /* Misaligned pointer fails closed with FMX_ABI_ERR_ALIGN */
    {
        unsigned char raw_node[sizeof(FmxExtHeader) + 8U];
        const FmxExtHeader *misaligned = (const FmxExtHeader *)(raw_node + 1U);
        memset(raw_node, 0, sizeof(raw_node));
        assert(fmx_abi_validate_ext_chain(misaligned, 0u) == FMX_ABI_ERR_ALIGN);
    }
}

int main(void) {
    test_constants_and_layout();
    test_copy_struct();
    test_ext_chain_valid_and_invalid();
    puts("fmx1_ext_header_abi_ok");
    return 0;
}
"""


class Fmx1ExtHeaderAbiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
        cls.harness_c = SCRATCH_DIR / "test_fmx1_ext_header_abi.c"
        cls.harness_c.write_text(HARNESS_C, encoding="utf-8")

    def _run_matrix(self, compiler: str, std: str) -> None:
        cc = shutil.which(compiler)
        if not cc:
            self.skipTest(f"{compiler} not found in PATH")
        exe = SCRATCH_DIR / f"fmx1_ext_{compiler}_{std}"
        cmd = [
            cc,
            "-pipe",
            f"-std={std}",
            "-pedantic",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{RUNTIME_DIR}",
            str(self.harness_c),
            "-o",
            str(exe),
        ]
        try:
            comp = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(
                comp.returncode,
                0,
                f"{compiler} -std={std} compile failed:\n{comp.stderr}",
            )
            run = subprocess.run([str(exe)], cwd=SCRATCH_DIR, capture_output=True, text=True, check=False)
            self.assertEqual(
                run.returncode,
                0,
                f"{compiler} -std={std} run failed:\n{run.stderr}",
            )
            self.assertEqual(run.stdout.strip(), "fmx1_ext_header_abi_ok")
        finally:
            if exe.exists():
                exe.unlink()

    def test_gcc_c89_pedantic(self) -> None:
        self._run_matrix("gcc", "c89")

    def test_gcc_c99_pedantic(self) -> None:
        self._run_matrix("gcc", "c99")

    def test_gcc_c11_pedantic(self) -> None:
        self._run_matrix("gcc", "c11")

    def test_gcc_c23_pedantic(self) -> None:
        self._run_matrix("gcc", "c23")

    def test_clang_c89_pedantic(self) -> None:
        self._run_matrix("clang", "c89")

    def test_clang_c11_pedantic(self) -> None:
        self._run_matrix("clang", "c11")

    def test_clang_c23_pedantic(self) -> None:
        self._run_matrix("clang", "c23")


if __name__ == "__main__":
    unittest.main()
