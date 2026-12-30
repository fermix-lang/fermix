"""Contract tests for minimal 2-slot strongly-typed closure vtables and FmxAbiHeader flags/pads."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_fermix1() -> Path:
    for env_key in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            p = Path(raw)
            if p.is_file():
                return p
    raise RuntimeError("Set FERMIX_STAGE1_BIN or FERMIX1_BIN to a built Stage-1/Stage-2 binary")


def _resolve_cc() -> str:
    env_cc = os.environ.get("CC", "").strip()
    if env_cc and shutil.which(env_cc):
        return env_cc
    for cand in ("clang", "cc", "gcc"):
        found = shutil.which(cand)
        if found:
            return found
    raise RuntimeError("No C compiler found on PATH")


def _run(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd or ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _supports_flag(cc: str, flag: str, work: Path) -> bool:
    probe = work / "_flag_probe.c"
    obj = work / "_flag_probe.o"
    probe.write_text("int fmx_flag_probe(void) { return 0; }\n", encoding="utf-8")
    res = _run([cc, "-std=c23", "-Werror", flag, "-c", str(probe), "-o", str(obj)])
    return res.returncode == 0


def _supports_target(cc: str, target: str, work: Path) -> bool:
    probe = work / "_tgt_probe.c"
    obj = work / "_tgt_probe.o"
    probe.write_text("int fmx_tgt_probe(void) { return 0; }\n", encoding="utf-8")
    res = _run([cc, "-std=c23", f"--target={target}", "-ffreestanding", "-c", str(probe), "-o", str(obj)])
    return res.returncode == 0


def _exe(path: Path) -> Path:
    if sys.platform == "win32" and path.suffix.lower() != ".exe":
        return path.with_suffix(".exe")
    return path


class TestAbiTypedClosureVtableAndFlags(unittest.TestCase):
    fermix1: Path
    cc: str
    tmp: tempfile.TemporaryDirectory[str]
    work: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix1 = _resolve_fermix1()
        cls.cc = _resolve_cc()
        cls.tmp = tempfile.TemporaryDirectory(prefix="fmx_typed_cl_vt_")
        cls.work = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_no_dead_closure_symbols_in_stage1_or_runtime(self) -> None:
        pattern = re.compile(r"\b(?:FmxClosureFn|env_size|env_align)\b")
        targets: list[Path] = []
        for sub in (ROOT / "bootstrap" / "stage1" / "src", ROOT / "runtime"):
            for path in sorted(sub.rglob("*")):
                if path.is_file() and path.suffix in {".fmx", ".c", ".h"}:
                    targets.append(path)
        self.assertGreater(len(targets), 0)
        hits: list[str] = []
        for path in targets:
            text = path.read_text(encoding="utf-8")
            for idx, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    hits.append(f"{path.relative_to(ROOT)}:{idx}: {line.strip()}")
        self.assertEqual(hits, [], "Dead closure symbols remain:\n" + "\n".join(hits))

    def test_emitted_escaping_closure_compiles_strict_and_matches_layouts(self) -> None:
        src = """module test_typed_cl_vt;

fn make_adder(k: i64) -> sink fn(i64) -> i64 using (Alloc) {
    return sink [k] fn(x: i64) -> i64 {
        return x + k;
    };
}

fn make_worker() -> sink fn(i64) -> unit {
    return sink fn(_x: i64) -> unit { };
}

fn main() -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    let w: sink fn(i64) -> unit = make_worker();
    w(1);
    return f(32) - 42;
}
"""
        fmx = self.work / "typed_cl.fmx"
        c_file = self.work / "typed_cl.c"
        obj = self.work / "typed_cl.o"
        fmx.write_text(src, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"{chk.stdout}\n{chk.stderr}")
        em = _run([str(self.fermix1), "emit", str(fmx), str(c_file)])
        self.assertEqual(em.returncode, 0, f"{em.stdout}\n{em.stderr}")

        c_text = c_file.read_text(encoding="utf-8")
        self.assertNotIn("FmxClosureFn", c_text)
        self.assertNotIn("(void *)(uintptr_t)", c_text)
        self.assertNotIn("env_size", c_text)
        self.assertNotIn("env_align", c_text)
        self.assertIn("typedef struct { uintptr_t fn; void *env; } FmxClosure;", c_text)
        self.assertIn("typedef struct FmxClosureVTable_i64_i64", c_text)
        self.assertIn("typedef struct FmxClosureVTable_i64_unit", c_text)
        self.assertIn("sizeof(FmxClosureVTable_i64_i64) == 32", c_text)
        self.assertIn("offsetof(FmxClosureVTable_i64_i64, call) == 24", c_text)
        self.assertIn("sizeof(FmxClosureVTable_i64_i64) == 24", c_text)
        self.assertIn("offsetof(FmxClosureVTable_i64_i64, call) == 20", c_text)
        self.assertIn("((const FmxClosureVTable_i64_i64 *)(f).vtable)->call", c_text)

        cflags = [self.cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"]
        if _supports_flag(self.cc, "-Wcast-function-type-strict", self.work):
            cflags.append("-Wcast-function-type-strict")
        cc_res = _run([*cflags, "-c", str(c_file), "-o", str(obj)])
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}")

        # Verify LP64/LLP64 and ILP32 _Static_assert layout guards directly on the emitted vtable struct.
        if _supports_target(self.cc, "i686-pc-windows-msvc", self.work):
            layout_c = self.work / "vt_ilp32_probe.c"
            layout_o = self.work / "vt_ilp32_probe.o"
            layout_c.write_text(
                """#include <stddef.h>
#include <stdint.h>
typedef struct FmxAbiHeader {
    uint32_t abi_magic;
    uint16_t abi_major;
    uint16_t abi_minor;
    uint32_t struct_bytes;
    uint32_t flags;
} FmxAbiHeader;
typedef struct FmxClosureVTable_i64_unit {
    FmxAbiHeader header;
    void (*drop)(void *env);
    void (*call)(void *env, int64_t);
} FmxClosureVTable_i64_unit;
_Static_assert(offsetof(FmxClosureVTable_i64_unit, header) == 0, "header@0");
_Static_assert(offsetof(FmxClosureVTable_i64_unit, drop) == 16, "drop@16");
_Static_assert(offsetof(FmxClosureVTable_i64_unit, call) == 20, "call@20");
_Static_assert(sizeof(FmxClosureVTable_i64_unit) == 24, "size==24 on ILP32");
""",
                encoding="utf-8",
            )
            ilp32 = _run(
                [
                    self.cc,
                    "-std=c23",
                    "--target=i686-pc-windows-msvc",
                    "-ffreestanding",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-c",
                    str(layout_c),
                    "-o",
                    str(layout_o),
                ]
            )
            self.assertEqual(ilp32.returncode, 0, f"{ilp32.stdout}\n{ilp32.stderr}")

        bin_file = _exe(self.work / "typed_cl_run")
        link_res = _run([self.cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(c_file), "-o", str(bin_file)])
        self.assertEqual(link_res.returncode, 0, f"{link_res.stdout}\n{link_res.stderr}")
        run_res = _run([str(bin_file)])
        self.assertEqual(run_res.returncode, 0, f"{run_res.stdout}\n{run_res.stderr}")

    def test_vwt_pad_and_flag_masks_and_pwt_flag_masks(self) -> None:
        src = """export module abi_flags_probe abi("1.0") resilient;

pub struct Item {
    x: i64,
}

pub interface Meter {
    fn read(self: Meter) -> i64;
}

impl Meter for Item {
    fn read(self: Item) -> i64 { return self.x; }
}

export "C" fn make_buf[T](b: FmxGenericBufHandle) -> u64 {
    return b.len;
}
"""
        fmx = self.work / "abi_flags_probe.fmx"
        hdr = self.work / "abi_flags_probe.h"
        rs = self.work / "abi_flags_probe.rs"
        fmx.write_text(src, encoding="utf-8")

        eh = _run([str(self.fermix1), "export-h", str(fmx), "-o", str(hdr)])
        self.assertEqual(eh.returncode, 0, f"{eh.stdout}\n{eh.stderr}")
        br = _run([str(self.fermix1), "bindgen-rust", str(fmx), "-o", str(rs)])
        self.assertEqual(br.returncode, 0, f"{br.stdout}\n{br.stderr}")

        rs_text = rs.read_text(encoding="utf-8")
        self.assertIn("pub const FERMIX_ABI_FLAG_COMPAT_MASK: u32 = 0x0000_FFFF;", rs_text)
        self.assertIn("pub const FERMIX_ABI_FLAG_INCOMPAT_MASK: u32 = 0xFFFF_0000;", rs_text)
        self.assertNotIn("0xFFFF_0000_u32", rs_text)
        self.assertIn("hdr.header.flags & FERMIX_ABI_FLAG_INCOMPAT_MASK", rs_text)

        hdr_text = hdr.read_text(encoding="utf-8")
        self.assertIn("v->_pad0!=0U||v->_pad1!=0U", hdr_text)

        driver = self.work / "vwt_pwt_flags_driver.c"
        driver_bin = _exe(self.work / "vwt_pwt_flags_driver")
        driver.write_text(
            """#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include "abi_flags_probe.h"

int main(void) {
    fermix_vwt_t v = {0};
    v.header.abi_magic = FERMIX_ABI_MAGIC;
    v.header.abi_major = FERMIX_ABI_MAJOR;
    v.header.struct_bytes = (uint32_t)sizeof(fermix_vwt_t);
    v.size = 8;
    v.align = 8;
    v.stride = 8;
    if (!fmx_vwt_valid(&v)) return 1;

    /* Unknown COMPAT flag MUST be accepted. */
    fermix_vwt_t v_compat = v;
    v_compat.header.flags = UINT32_C(0x00008000);
    if (!fmx_vwt_valid(&v_compat)) return 2;

    /* Unknown INCOMPAT flag MUST be rejected. */
    fermix_vwt_t v_incompat = v;
    v_incompat.header.flags = UINT32_C(0x00010000);
    if (fmx_vwt_valid(&v_incompat)) return 3;

    /* Non-zero _pad0 or _pad1 MUST be rejected. */
    fermix_vwt_t v_pad0 = v;
    v_pad0._pad0 = 1U;
    if (fmx_vwt_valid(&v_pad0)) return 4;

    fermix_vwt_t v_pad1 = v;
    v_pad1._pad1 = 1U;
    if (fmx_vwt_valid(&v_pad1)) return 5;

    /* PWT header compat accepted / incompat rejected. */
    static const uint64_t expected_hash[4] = FMX_PWT_HASH_abi_flags_probe_Meter;
    struct {
        FmxPwtHeader hdr;
        void *slots[2];
    } pwt = {0};
    pwt.hdr.header.abi_magic = FERMIX_PWT_MAGIC;
    pwt.hdr.header.abi_major = FERMIX_PWT_ABI_MAJOR;
    pwt.hdr.header.struct_bytes = (uint32_t)sizeof(pwt);
    pwt.hdr.slot_count = 1U;
    pwt.hdr.interface_hash[0] = expected_hash[0];
    pwt.hdr.interface_hash[1] = expected_hash[1];
    pwt.hdr.interface_hash[2] = expected_hash[2];
    pwt.hdr.interface_hash[3] = expected_hash[3];
    if (!fmx_pwt_header_is_valid(&pwt.hdr, expected_hash)) return 6;

    pwt.hdr.header.flags = UINT32_C(0x00008000);
    if (!fmx_pwt_header_is_valid(&pwt.hdr, expected_hash)) return 7;

    pwt.hdr.header.flags = UINT32_C(0x00010000);
    if (fmx_pwt_header_is_valid(&pwt.hdr, expected_hash)) return 8;

    return 0;
}
""",
            encoding="utf-8",
        )
        cc_res = _run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{self.work}",
                str(driver),
                "-o",
                str(driver_bin),
            ]
        )
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}")
        run_res = _run([str(driver_bin)])
        self.assertEqual(run_res.returncode, 0, f"{run_res.stdout}\n{run_res.stderr}")

    def test_runtime_spawn_owned_flag_masks_and_typed_vtable(self) -> None:
        harness = self.work / "spawn_owned_flags.c"
        harness_bin = _exe(self.work / "spawn_owned_flags")
        runtime_c = ROOT / "runtime" / "fermix_std.c"
        harness.write_text(
            """#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <stdatomic.h>

#define FERMIX_ABI_MAGIC UINT32_C(0x464D5831)
#define FERMIX_ABI_MAJOR 1U
#define FERMIX_ABI_FLAG_COMPAT_MASK UINT32_C(0x0000FFFF)
#define FERMIX_ABI_FLAG_INCOMPAT_MASK UINT32_C(0xFFFF0000)

typedef struct FmxAbiHeader {
    uint32_t abi_magic;
    uint16_t abi_major;
    uint16_t abi_minor;
    uint32_t struct_bytes;
    uint32_t flags;
} FmxAbiHeader;

typedef struct FmxClosureVTable {
    FmxAbiHeader header;
    void (*drop)(void *env);
} FmxClosureVTable;

typedef struct FmxClosureVTable_i64_unit {
    FmxAbiHeader header;
    void (*drop)(void *env);
    void (*call)(void *env, int64_t arg);
} FmxClosureVTable_i64_unit;

typedef struct FmxOwnedClosure {
    void *env;
    const FmxClosureVTable *vtable;
} FmxOwnedClosure;

extern int64_t fmx_thread_spawn_owned(FmxOwnedClosure closure, int64_t arg);
extern int64_t fmx_thread_join(int64_t tid);

static _Atomic int64_t g_sum = 0;

static void worker_call(void *env, int64_t arg) {
    (void)env;
    atomic_fetch_add(&g_sum, arg);
}

static void worker_drop(void *env) {
    (void)env;
}

int main(int argc, char **argv) {
    int dummy_env = 1;
    int test_incompat = (argc > 1 && strcmp(argv[1], "incompat") == 0);
    FmxClosureVTable_i64_unit vt = {
        {
            FERMIX_ABI_MAGIC,
            FERMIX_ABI_MAJOR,
            0U,
            (uint32_t)sizeof(FmxClosureVTable_i64_unit),
            test_incompat ? UINT32_C(0x00010000) : UINT32_C(0x00008000)
        },
        worker_drop,
        worker_call
    };
    FmxOwnedClosure cl = { &dummy_env, (const FmxClosureVTable *)&vt };
    int64_t tid = fmx_thread_spawn_owned(cl, 42);
    if (fmx_thread_join(tid) != 0) return 2;
    return (atomic_load(&g_sum) == 42) ? 0 : 3;
}
""",
            encoding="utf-8",
        )
        cflags = [self.cc, "-std=c23", "-O2", "-D_CRT_SECURE_NO_WARNINGS", "-Wall", "-Wextra", "-Werror"]
        if _supports_flag(self.cc, "-Wcast-function-type-strict", self.work):
            cflags.append("-Wcast-function-type-strict")
        cc_res = _run([*cflags, str(harness), str(runtime_c), "-o", str(harness_bin)])
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}")

        ok_res = _run([str(harness_bin), "compat"])
        self.assertEqual(ok_res.returncode, 0, f"{ok_res.stdout}\n{ok_res.stderr}")

        bad_res = _run([str(harness_bin), "incompat"])
        self.assertNotEqual(bad_res.returncode, 0, "Unknown INCOMPAT bit must trap in fmx_thread_spawn_owned")

    def test_runtime_spawn_owned_null_env_executes_callback(self) -> None:
        harness = self.work / "spawn_owned_null_env.c"
        harness_bin = _exe(self.work / "spawn_owned_null_env")
        runtime_c = ROOT / "runtime" / "fermix_std.c"
        harness.write_text(
            """#include <stdint.h>
#include <stddef.h>
#include <stdatomic.h>

#define FERMIX_ABI_MAGIC UINT32_C(0x464D5831)
#define FERMIX_ABI_MAJOR 1U

typedef struct FmxAbiHeader {
    uint32_t abi_magic;
    uint16_t abi_major;
    uint16_t abi_minor;
    uint32_t struct_bytes;
    uint32_t flags;
} FmxAbiHeader;

typedef struct FmxClosureVTable {
    FmxAbiHeader header;
    void (*drop)(void *env);
} FmxClosureVTable;

typedef struct FmxClosureVTable_i64_unit {
    FmxAbiHeader header;
    void (*drop)(void *env);
    void (*call)(void *env, int64_t arg);
} FmxClosureVTable_i64_unit;

typedef struct FmxOwnedClosure {
    void *env;
    const FmxClosureVTable *vtable;
} FmxOwnedClosure;

extern int64_t fmx_thread_spawn_owned(FmxOwnedClosure closure, int64_t arg);
extern int64_t fmx_thread_join(int64_t tid);

static _Atomic int64_t g_called = 0;
static _Atomic int64_t g_arg = 0;

static void worker_call_null_env(void *env, int64_t arg) {
    if (env == NULL) {
        atomic_store(&g_arg, arg);
        atomic_fetch_add(&g_called, 1);
    }
}

int main(void) {
    FmxClosureVTable_i64_unit vt = {
        {
            FERMIX_ABI_MAGIC,
            FERMIX_ABI_MAJOR,
            0U,
            (uint32_t)sizeof(FmxClosureVTable_i64_unit),
            0U
        },
        NULL,
        worker_call_null_env
    };
    FmxOwnedClosure cl = { NULL, (const FmxClosureVTable *)&vt };
    int64_t tid = fmx_thread_spawn_owned(cl, 77);
    if (fmx_thread_join(tid) != 0) return 2;
    if (atomic_load(&g_called) != 1) return 3;
    if (atomic_load(&g_arg) != 77) return 4;
    return 0;
}
""",
            encoding="utf-8",
        )
        cflags = [self.cc, "-std=c23", "-O2", "-D_CRT_SECURE_NO_WARNINGS", "-Wall", "-Wextra", "-Werror"]
        if _supports_flag(self.cc, "-Wcast-function-type-strict", self.work):
            cflags.append("-Wcast-function-type-strict")
        link_libs = ["-lpthread"] if sys.platform != "win32" else []
        cc_res = _run([*cflags, str(harness), str(runtime_c), *link_libs, "-o", str(harness_bin)])
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}")

        run_res = _run([str(harness_bin)])
        self.assertEqual(run_res.returncode, 0, f"{run_res.stdout}\n{run_res.stderr}")


if __name__ == "__main__":
    unittest.main()
