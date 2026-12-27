#!/usr/bin/env python3
"""Unit tests for Issue #547 Phase 1: VWT hot-path, TRIVIAL fast path, comment hygiene, and PWT fail-closed trap."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GCC = os.environ.get("CC", "/home/spark/tools/gcc15/bin/gcc")
COMPILER = os.environ.get("FERMIX_STAGE1", str(ROOT / "target" / "fermix1"))


def _resolve_compiler() -> str:
    for candidate in (
        os.environ.get("FERMIX_COMPILER"),
        os.environ.get("FERMIX_STAGE1"),
        "/tmp/wt_547_p1/fermix1",
        "/home/spark/tools/bin/fermix1",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return COMPILER


def _extract_fn(header: str, name: str) -> str:
    m = re.search(rf"\b{re.escape(name)}\s*\([^)]*\)\s*\{{", header)
    if not m:
        raise AssertionError(f"Function {name!r} not found in generated header")
    start = m.start()
    idx = m.end() - 1
    depth = 0
    while idx < len(header):
        ch = header[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return header[start : idx + 1]
        idx += 1
    raise AssertionError(f"Unclosed brace in function {name!r}")


class AbiVwtHotpathPolishTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.compiler = _resolve_compiler()
        cls.gcc = GCC
        if not Path(cls.compiler).is_file():
            raise unittest.SkipTest(f"fermix1 compiler not found: {cls.compiler}")
        if not Path(cls.gcc).is_file():
            raise unittest.SkipTest(f"gcc compiler not found: {cls.gcc}")

    def _export_header(self, src_text: str, td: Path, stem: str) -> str:
        src = td / f"{stem}.fmx"
        hdr = td / f"{stem}.h"
        src.write_text(src_text, encoding="utf-8")
        proc = subprocess.run(
            [self.compiler, "export-h", str(src), "-o", str(hdr)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"export-h failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        return hdr.read_text(encoding="utf-8")

    def test_vwt_hotpath_and_trivial_fastpath(self) -> None:
        src = """export module vwt_hotpath_test abi("1.0");

export "C" fn gen_len[T](in buf: FmxGenericBufHandle) -> u64 {
    return buf.len;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_547_vwt_") as td_s:
            td = Path(td_s)
            hdr = self._export_header(src, td, "vwt_hotpath_test")

            # Comment hygiene checks
            self.assertIn("(.rodata / .data.rel.ro const)", hdr)
            self.assertIn("reserved[0..1]", hdr)
            self.assertNotIn("consumers MUST NOT read reserved[2]", hdr)

            # Structural hot-path checks
            vwt_valid = _extract_fn(hdr, "fmx_vwt_valid")
            stride_unchecked = _extract_fn(hdr, "fmx_vwt_stride_unchecked")
            stride_fn = _extract_fn(hdr, "fmx_vwt_stride")
            elem_offset = _extract_fn(hdr, "fmx_gbuf_elem_offset")
            gbuf_ok = _extract_fn(hdr, "fmx_gbuf_ok")
            push_take = _extract_fn(hdr, "fmx_gbuf_push_take")
            push_copy = _extract_fn(hdr, "fmx_gbuf_push_copy")
            drop_all = _extract_fn(hdr, "fmx_gbuf_drop_all")

            self.assertNotIn("/", vwt_valid)
            self.assertNotIn("/", stride_unchecked)
            self.assertIn("&~(a-1U)", stride_unchecked)

            self.assertEqual(stride_fn.count("fmx_vwt_valid("), 1)
            self.assertIn("fmx_vwt_stride_unchecked(", stride_fn)

            self.assertEqual(elem_offset.count("fmx_vwt_valid("), 1)
            self.assertIn("fmx_vwt_stride_unchecked(", elem_offset)
            self.assertNotIn("fmx_vwt_stride(", elem_offset)

            self.assertEqual(gbuf_ok.count("fmx_vwt_valid("), 1)
            self.assertIn("fmx_vwt_stride_unchecked(", gbuf_ok)
            self.assertNotIn("fmx_vwt_stride(", gbuf_ok)

            # drop_all must validate once before the loop, never calling fmx_gbuf_ok inside the loop
            self.assertEqual(drop_all.count("fmx_vwt_valid("), 1)
            self.assertNotIn("fmx_gbuf_ok(", drop_all)
            self.assertLess(
                drop_all.index("FERMIX_VWT_FLAG_TRIVIAL"),
                drop_all.index("v->destroy("),
            )

            # TRIVIAL/BITWISE_TAKABLE fast path must be checked before indirect dispatch
            self.assertLess(
                push_take.index("FERMIX_VWT_FLAG_BITWISE_TAKABLE"),
                push_take.index("v->init_with_take("),
            )
            self.assertLess(
                push_copy.index("FERMIX_VWT_FLAG_TRIVIAL"),
                push_copy.index("v->init_with_copy("),
            )

            # Runtime test compiled with -std=c23 -O2 -Wall -Wextra -Werror
            harness = td / "test_vwt.c"
            exe = td / "test_vwt"
            harness.write_text(
                """#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "vwt_hotpath_test.h"

static int g_unexpected_cb = 0;
static int g_drops = 0;
static int g_drop_ids[8];

static void poison_copy(uint8_t *d, const uint8_t *s) { (void)d; (void)s; g_unexpected_cb++; }
static void poison_take(uint8_t *d, uint8_t *s) { (void)d; (void)s; g_unexpected_cb++; }
static void poison_destroy(uint8_t *p) { (void)p; g_unexpected_cb++; }
static void track_destroy(uint8_t *p) {
    int32_t v = 0;
    memcpy(&v, p, sizeof(v));
    if (g_drops < 8) g_drop_ids[g_drops] = v;
    g_drops++;
}

int main(void) {
    fermix_vwt_t triv = {0};
    triv.header.abi_magic = FERMIX_VWT_MAGIC;
    triv.header.abi_major = FERMIX_ABI_MAJOR;
    triv.header.struct_bytes = (uint32_t)sizeof(fermix_vwt_t);
    triv.header.flags = FERMIX_VWT_FLAG_TRIVIAL | FERMIX_VWT_FLAG_BITWISE_TAKABLE;
    triv.size = 12U;
    triv.align = 8U;
    triv.stride = 0U;
    triv.init_with_copy = poison_copy;
    triv.init_with_take = poison_take;
    triv.destroy = poison_destroy;

    if (fmx_vwt_stride(&triv) != 16U) return 1;
    if (fmx_gbuf_elem_offset(&triv, 3U) != 48U) return 2;

    _Alignas(16) uint8_t storage[64];
    memset(storage, 0, sizeof(storage));
    FmxGenericBufHandle buf = { storage, 0U, 4U };
    uint8_t src1[12] = {1,2,3,4,5,6,7,8,9,10,11,12};
    uint8_t src2[12] = {21,22,23,24,25,26,27,28,29,30,31,32};
    if (!fmx_gbuf_push_copy(&buf, &triv, src1)) return 3;
    if (!fmx_gbuf_push_take(&buf, &triv, src2)) return 4;
    if (memcmp(fmx_gbuf_get(&buf, &triv, 0U), src1, 12) != 0) return 5;
    if (memcmp(fmx_gbuf_get(&buf, &triv, 1U), src2, 12) != 0) return 6;
    fmx_gbuf_drop_all(&buf, &triv);
    if (buf.len != 0U) return 7;
    if (g_unexpected_cb != 0) return 8;

    /* Non-trivial BITWISE_TAKABLE type must reject push_copy without init_with_copy and run destroy in reverse */
    fermix_vwt_t nt = {0};
    nt.header.abi_magic = FERMIX_VWT_MAGIC;
    nt.header.abi_major = FERMIX_ABI_MAJOR;
    nt.header.struct_bytes = (uint32_t)sizeof(fermix_vwt_t);
    nt.header.flags = FERMIX_VWT_FLAG_BITWISE_TAKABLE;
    nt.size = 4U;
    nt.align = 4U;
    nt.stride = 4U;
    nt.init_with_copy = NULL;
    nt.init_with_take = NULL;
    nt.destroy = track_destroy;

    buf.len = 0U;
    int32_t a = 10, b = 20, c = 30;
    if (fmx_gbuf_push_copy(&buf, &nt, &a) != 0) return 9;
    if (!fmx_gbuf_push_take(&buf, &nt, &a)) return 10;
    if (!fmx_gbuf_push_take(&buf, &nt, &b)) return 11;
    if (!fmx_gbuf_push_take(&buf, &nt, &c)) return 12;
    fmx_gbuf_drop_all(&buf, &nt);
    if (buf.len != 0U || g_drops != 3) return 13;
    if (g_drop_ids[0] != 30 || g_drop_ids[1] != 20 || g_drop_ids[2] != 10) return 14;
    return 0;
}
""",
                encoding="utf-8",
            )
            cproc = subprocess.run(
                [self.gcc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(td), str(harness), "-o", str(exe)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cproc.returncode, 0, f"C compile failed:\n{cproc.stderr}")
            rproc = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
            self.assertEqual(rproc.returncode, 0, f"Runtime test failed with rc={rproc.returncode}")

    def test_pwt_missing_required_slot_traps_fail_closed(self) -> None:
        src = """export module pwt_trap_test abi("1.0");

@resilient
export interface Greeter {
    fn required_val(in self) -> i64;
    fn default_val(in self) -> i64 {
        return 42;
    }
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_547_pwt_") as td_s:
            td = Path(td_s)
            hdr = self._export_header(src, td, "pwt_trap_test")

            self.assertIn("interface_hash is the full 256-bit SHA-256", hdr)
            self.assertIn("FMX_PWT_MISSING_SLOT_TRAP", hdr)

            req_thunk = _extract_fn(hdr, "fmx_pwt_default_pwt_trap_test_Greeter_required_val")
            def_thunk = _extract_fn(hdr, "fmx_pwt_default_pwt_trap_test_Greeter_default_val")

            self.assertIn("FMX_PWT_MISSING_SLOT_TRAP();", req_thunk)
            self.assertNotIn("return (int64_t)0", req_thunk)
            self.assertIn("return 42", def_thunk)

            # Verify clean compilation under C89, C99, and C23 with -Wall -Wextra -Werror
            harness = td / "test_pwt.c"
            harness.write_text(
                """#include "pwt_trap_test.h"

int main(int argc, char **argv) {
    static const uint64_t expected_hash[4] = FMX_PWT_HASH_pwt_trap_test_Greeter;
    size_t i;
    FmxPwt_pwt_trap_test_Greeter tbl;
    tbl.header.header.abi_magic = FERMIX_PWT_MAGIC;
    tbl.header.header.abi_major = FERMIX_PWT_ABI_MAJOR;
    tbl.header.header.abi_minor = 0U;
    tbl.header.header.struct_bytes = (uint32_t)(FERMIX_PWT_HEADER_BYTES + 3U * sizeof(void (*)(void)));
    tbl.header.header.flags = 0U;
    tbl.header.slot_count = 2U;
    tbl.header._pad = 0U;
    for (i = 0U; i < 4U; ++i) tbl.header.interface_hash[i] = expected_hash[i];
    tbl.header.reserved = 0U;
    tbl.drop_fn = NULL;
    tbl.required_val = NULL;
    tbl.default_val = NULL;

    if (argc > 1 && argv[1][0] == 'r') {
        return (int)fmx_pwt_call_pwt_trap_test_Greeter_required_val(&tbl.header, &tbl);
    }
    return fmx_pwt_call_pwt_trap_test_Greeter_default_val(&tbl.header, &tbl) == 42 ? 0 : 1;
}
""",
                encoding="utf-8",
            )
            for std in ("c89", "c99", "c23"):
                exe = td / f"test_pwt_{std}"
                cproc = subprocess.run(
                    [
                        self.gcc,
                        f"-std={std}",
                        "-O2",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        "-I",
                        str(td),
                        str(harness),
                        "-o",
                        str(exe),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(cproc.returncode, 0, f"{std} compile failed:\n{cproc.stderr}")

            # Default method fallback succeeds and returns 42
            ok_proc = subprocess.run([str(td / "test_pwt_c23")], capture_output=True, check=False)
            self.assertEqual(ok_proc.returncode, 0)

            # Missing required slot MUST trap fail-closed (killed by signal, e.g. SIGILL)
            trap_proc = subprocess.run([str(td / "test_pwt_c23"), "r"], capture_output=True, check=False)
            if os.name == "nt":
                self.assertIn(
                    trap_proc.returncode,
                    (0xC000001D, 0xC0000005, 0x80000003),
                    f"Expected Windows trap exception on missing required slot, got rc={trap_proc.returncode}",
                )
            else:
                self.assertLess(
                    trap_proc.returncode,
                    0,
                    f"Expected signal trap on missing required slot, got rc={trap_proc.returncode}",
                )
                self.assertIn(
                    abs(trap_proc.returncode),
                    (signal.SIGILL, signal.SIGTRAP, signal.SIGABRT, signal.SIGSEGV),
                )


if __name__ == "__main__":
    unittest.main()
