"""Compiler-driven ABI v2 end-to-end tests (`#217`).

Unlike the hand-written C23 lowering fixtures in `test_abi_v2_c23_lowering_contracts.py`,
these tests build and invoke the real `fermix1` compiler on `.fmx` sources and
verify emitted artifacts/runtime behavior for:

1. `dyn Interface` 2-word fat-pointer dispatch + `"FMX1"` PWT header
2. escaping `sink fn` owned closures with deterministic LIFO drop
3. `async fn` state machine (`FmxFuture_<fn>` / `poll`) and `@max_future_bytes`
4. `FmxGenericBufHandle` resilient generic ABI surface (`export-h` + `bindgen-rust`)
5. `--profile=library` zero-stdio trap-hook C output
6. `--with-provenance` deterministic provenance headers
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import REPO_ROOT as ROOT, Stage1TestCase, run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT as ROOT, Stage1TestCase, run_cmd as _run

GENERIC_LIB_FMX = ROOT / "examples" / "resilient_abi_upgrade" / "generic_vec_lib.fmx"


class AbiV2CompilerE2ETests(Stage1TestCase):
    work_prefix = "fmx_abi_v2_e2e_"

    def _write_fmx(self, name: str, source: str) -> Path:
        return self.write_file(f"{name}.fmx", source)

    def _check(self, fmx: Path) -> None:
        proc = self.run_fmx("check", str(fmx))
        self.assertEqual(proc.returncode, 0, f"fermix1 check failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")

    def _emit(self, fmx: Path, name: str, extra_args: tuple[str, ...] = ()) -> Path:
        out_c = self.work / f"{name}.c"
        proc = self.run_fmx("emit", *extra_args, str(fmx), str(out_c))
        self.assertEqual(proc.returncode, 0, f"fermix1 emit failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        return out_c

    def _compile_and_run_c(self, name: str, c_path: Path, *, runtime: bool = False) -> subprocess.CompletedProcess[str]:
        extra_cflags = ("-D_CRT_SECURE_NO_WARNINGS",) if os.name == "nt" and runtime else ()
        return self.compile_and_run_c(name, c_path, link_runtime=runtime, extra_cflags=extra_cflags)

    def test_dyn_interface_compiler_driven_e2e(self) -> None:
        fmx = self._write_fmx(
            "abi_v2_dyn",
            """interface Calc {
    fn apply(self: Self, x: i64) -> i64;
}

struct Adder {
    bias: i64,
}

impl Calc for Adder {
    fn apply(self: Adder, x: i64) -> i64 {
        return x + self.bias;
    }
}

struct Scaler {
    factor: i64,
}

impl Calc for Scaler {
    fn apply(self: Scaler, x: i64) -> i64 {
        return x * self.factor;
    }
}

fn eval_dyn(c: dyn Calc, x: i64) -> i64 {
    return c.apply(x);
}

fn main() -> i32 {
    let a: Adder = Adder.{ bias: 10 };
    let s: Scaler = Scaler.{ factor: 3 };
    let r1: i64 = eval_dyn(a, 5);
    let r2: i64 = eval_dyn(s, 7);
    let da: dyn Calc = a;
    let ds: dyn Calc = s;
    let r3: i64 = da.apply(2);
    let r4: i64 = ds.apply(4);
    if r1 == 15 && r2 == 21 && r3 == 12 && r4 == 12 {
        return 0;
    }
    return 1;
}
""",
        )
        self._check(fmx)
        c_path = self._emit(fmx, "abi_v2_dyn")
        c_text = c_path.read_text(encoding="utf-8")
        self.assertIn("FmxPwtHeader", c_text)
        self.assertIn("0x464D5831", c_text)
        self.assertIn("sizeof(FmxDyn_Calc) == 2 * sizeof(void *)", c_text)
        self._compile_and_run_c("abi_v2_dyn", c_path)

    def test_sink_closure_compiler_driven_e2e(self) -> None:
        fmx = self._write_fmx(
            "abi_v2_sink",
            """module abi_v2_sink;

struct Token {
    tag: i64,
    val: i64,
}

impl Drop for Token {
    fn drop(sink self: Token) using (IO) {
        @print("drop:");
        @print(self.tag);
        @print(";");
    }
}

fn make_adder(scale: i64) -> sink fn(i64) -> i64 using (IO, Alloc) {
    let first: Token = Token.{ tag: 101, val: 10 };
    let second: Token = Token.{ tag: 202, val: 20 };
    return sink [first, second, scale] fn(x: i64) -> i64 {
        return (first.val + second.val + x) * scale;
    };
}

fn main() -> i64 using (IO, Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(3);
    let r1: i64 = f(5);
    let r2: i64 = f(10);
    @assert(r1 == 105 && r2 == 120);
    return 0;
}
""",
        )
        self._check(fmx)
        c_path = self._emit(fmx, "abi_v2_sink")
        c_text = c_path.read_text(encoding="utf-8")
        self.assertIn("typedef struct FmxClosureVTable", c_text)
        self.assertIn("typedef struct FmxOwnedClosure", c_text)
        self.assertIn("sizeof(FmxOwnedClosure) == 2 * sizeof(void *)", c_text)
        run_proc = self._compile_and_run_c("abi_v2_sink", c_path, runtime=True)
        flat = run_proc.stdout.replace("\n", "").replace(" ", "")
        self.assertIn("drop:202;drop:101;", flat)

    def test_async_state_machine_compiler_driven_e2e(self) -> None:
        fmx = self._write_fmx(
            "abi_v2_async",
            r"""
extern "C" fn record_ev(code: i64);

@max_future_bytes(256)
async fn transfer(amount: i64) -> i64 ! i64 using (FFI) {
    defer { record_ev(10); }
    errdefer { record_ev(20); }
    let s1: i64 = (amount + 100).await;
    errdefer { record_ev(30); }
    let s2: i64 = (s1 * 2).await;
    return s1 + s2;
}
""",
        )
        self._check(fmx)
        c_path = self._emit(fmx, "abi_v2_async")
        emitted = c_path.read_text(encoding="utf-8")
        self.assertIn("typedef struct FmxFuture_transfer", emitted)
        self.assertIn("_Static_assert(sizeof(FmxFuture_transfer) <= 256", emitted)
        self.assertNotIn("malloc(", emitted)

        harness = r"""
#include <assert.h>
#include <string.h>

static int g_ev[16];
static int g_ev_n = 0;

static void reset_ev(void) {
    g_ev_n = 0;
    memset(g_ev, 0, sizeof(g_ev));
}

void record_ev(int64_t code) {
    assert(g_ev_n < 16);
    g_ev[g_ev_n++] = (int)code;
}

int main(void) {
    FmxContext cx = { .poll_count = 0, .step_ready_on_poll = {2, 4}, .step_err = {0, 0} };
    FmxFuture_transfer f0 = fmx_future_transfer_init(5);
    assert(fmx_future_transfer_poll(&f0, &cx).tag == FMX_POLL_PENDING);
    assert(fmx_future_transfer_poll(&f0, &cx).tag == FMX_POLL_PENDING);
    FmxFuture_transfer f1 = {0};
    memcpy(&f1, &f0, sizeof(FmxFuture_transfer));
    memset(&f0, 0xA5, sizeof(FmxFuture_transfer));
    assert(fmx_future_transfer_poll(&f1, &cx).tag == FMX_POLL_PENDING);
    FmxPollI64 res = fmx_future_transfer_poll(&f1, &cx);
    assert(res.tag == FMX_POLL_READY_OK && res.value == 315);
    assert(g_ev_n == 1 && g_ev[0] == 10);
    fmx_future_transfer_cancel(&f1);
    assert(g_ev_n == 1);

    reset_ev();
    FmxContext cx_err = { .poll_count = 0, .step_ready_on_poll = {1, 2}, .step_err = {0, 55} };
    FmxFuture_transfer fe = fmx_future_transfer_init(10);
    assert(fmx_future_transfer_poll(&fe, &cx_err).tag == FMX_POLL_PENDING);
    FmxPollI64 er = fmx_future_transfer_poll(&fe, &cx_err);
    assert(er.tag == FMX_POLL_READY_ERR && er.err == 55);
    assert(g_ev_n == 3 && g_ev[0] == 30 && g_ev[1] == 20 && g_ev[2] == 10);
    return 0;
}
"""
        host_c = self.work / "abi_v2_async_host.c"
        host_c.write_text(emitted + "\n" + harness, encoding="utf-8")
        self._compile_and_run_c("abi_v2_async", host_c, runtime=True)

    def test_generic_buf_handle_compiler_driven_e2e(self) -> None:
        self._check(GENERIC_LIB_FMX)
        header = self.work / "generic_vec_lib.h"
        rust_bindings = self.work / "generic_vec_lib.rs"
        emitted_c = self._emit(GENERIC_LIB_FMX, "generic_vec_lib", ("--profile=freestanding",))
        for cmd in (
            [str(self.fermix1), "export-h", "--profile=freestanding", str(GENERIC_LIB_FMX), "-o", str(header)],
            [str(self.fermix1), "bindgen-rust", str(GENERIC_LIB_FMX), "-o", str(rust_bindings)],
        ):
            proc = _run(cmd)
            self.assertEqual(proc.returncode, 0, f"command failed: {cmd}\n{proc.stdout}\n{proc.stderr}")

        h_text = header.read_text(encoding="utf-8")
        for token in (
            "FERMIX_GENERIC_BUF_HANDLE_DEFINED",
            "typedef struct FmxGenericBufHandle",
            "sizeof(FmxGenericBufHandle) == 24",
            "offsetof(FmxGenericBufHandle, ptr) == 0",
            "offsetof(FmxGenericBufHandle, len) == 8",
            "offsetof(FmxGenericBufHandle, cap) == 16",
            "offsetof(FmxGenericBufHandle, _pad) == 4",
            "uint32_t _pad; /* ILP32 pad: initialize to 0U */",
            "typedef struct FmxGenericBufHandle { void *ptr; uint64_t len; uint64_t cap; } FmxGenericBufHandle;",
            "typedef FmxGenericBufHandle fermix_generic_buf_t;",
            "const fermix_vwt_t *T_vwt",
            "fmx_gbuf_elem_offset",
        ):
            self.assertIn(token, h_text)
        rs_text = rust_bindings.read_text(encoding="utf-8")
        self.assertIn("pub struct FmxGenericBufHandle", rs_text)
        self.assertIn('#[cfg(target_pointer_width = "32")] pub _pad: u32', rs_text)
        self.assertIn("pub len: u64", rs_text)
        self.assertIn("T_vwt", rs_text)

        probe_c = self.work / "generic_vec_probe.c"
        probe_c.write_text(
            '#include "generic_vec_lib.h"\n'
            'int gen_probe(void) { return (int)sizeof(FmxGenericBufHandle); }\n',
            encoding="utf-8",
        )
        for src_path in (probe_c, emitted_c):
            proc = _run(
                [
                    self.cc,
                    "-std=c23",
                    "-ffreestanding",
                    "-fno-builtin",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    f"-I{self.work}",
                    "-c",
                    str(src_path),
                    "-o",
                    str(self.work / f"{src_path.stem}.o"),
                ]
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"generic C compile failed for {src_path.name}:\n{proc.stdout}\n{proc.stderr}",
            )

    def test_library_profile_and_provenance_compiler_driven_e2e(self) -> None:
        fmx = self._write_fmx(
            "abi_v2_lib",
            """pub fn get_elem(arr: [i64; 3], idx: i64) -> i64 {
    return arr[idx];
}

pub fn check_pos(x: i64) -> i64 {
    @assert(x > 0, "must be positive");
    return x;
}
""",
        )
        self._check(fmx)
        src_sha = hashlib.sha256(fmx.read_bytes()).hexdigest()
        prov_re = re.compile(
            rf"^/\* fermix-provenance: source_sha256={src_sha} "
            r"abi=1\.0\.0-beta\.\d+ profile=library compiler=fermix-1\.0\.0-beta\.\d+ \*/$"
        )

        # Single-TU emit under --profile=library: zero stdio / abort, trap hook only
        lib_c = self._emit(fmx, "abi_v2_lib_single", ("--profile=library", "--with-provenance"))
        c_text = lib_c.read_text(encoding="utf-8")
        self.assertRegex(c_text.splitlines()[0], prov_re)
        self.assertNotIn("#include <stdio.h>", c_text)
        self.assertNotIn("#include <stdlib.h>", c_text)
        self.assertNotIn("#include <string.h>", c_text)
        self.assertNotIn("abort();", c_text)
        self.assertNotIn("g_fmx_trap_handler", c_text)
        self.assertIn("FMX_NORETURN void fermix_trap_code(uint32_t trap_code);", c_text)
        self.assertIn("#define FMX_TRAP(code) do { fermix_trap_code((uint32_t)(code)); for (;;) {} } while (0)", c_text)
        proc = _run(
            [
                self.cc,
                "-std=c23",
                "-ffreestanding",
                "-fno-builtin",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(lib_c),
                "-o",
                str(self.work / "abi_v2_lib_single.o"),
            ]
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"library-profile single C compile failed:\n{proc.stdout}\n{proc.stderr}",
        )

        # Library-pair emit with provenance headers compiles under freestanding C23
        lib_prefix = self.work / "abi_v2_lib_artifact"
        proc = _run(
            [
                str(self.fermix1),
                "emit",
                "--lib",
                "--profile=library",
                "--with-provenance",
                str(fmx),
                str(lib_prefix),
            ]
        )
        self.assertEqual(proc.returncode, 0, f"emit --lib failed:\n{proc.stdout}\n{proc.stderr}")
        h_path = Path(f"{lib_prefix}.h")
        c_path = Path(f"{lib_prefix}.c")
        self.assertRegex(h_path.read_text(encoding="utf-8").splitlines()[0], prov_re)
        self.assertRegex(c_path.read_text(encoding="utf-8").splitlines()[0], prov_re)
        self.assertIn("fermix_trap_code", c_path.read_text(encoding="utf-8"))
        self.assertNotIn("g_fmx_trap_handler", c_path.read_text(encoding="utf-8"))
        h_text = h_path.read_text(encoding="utf-8")
        self.assertIn("get_elem(", h_text)
        self.assertIn("check_pos(", h_text)

        proc = _run(
            [
                self.cc,
                "-std=c23",
                "-ffreestanding",
                "-fno-builtin",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(c_path),
                "-o",
                str(self.work / "abi_v2_lib_artifact.o"),
            ]
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"library-profile C compile failed:\n{proc.stdout}\n{proc.stderr}",
        )

        header_path = self.work / "abi_v2_lib_prov.h"
        proc = _run(
            [
                str(self.fermix1),
                "export-h",
                "--with-provenance",
                "--profile=library",
                str(fmx),
                "-o",
                str(header_path),
            ]
        )
        self.assertEqual(proc.returncode, 0, f"export-h --with-provenance failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertRegex(header_path.read_text(encoding="utf-8").splitlines()[0], prov_re)

    def test_pwt_load_vs_call_split_c_and_rust_e2e(self) -> None:
        import shutil

        fmx = ROOT / "examples" / "resilient_abi_upgrade" / "meter_pwt_v1_1.fmx"
        h_path = self.work / "pwt_split_v1_1.h"
        rs_path = self.work / "pwt_split_v1_1.rs"

        proc = _run([str(self.fermix1), "export-h", "--profile=freestanding", str(fmx), "-o", str(h_path)])
        self.assertEqual(proc.returncode, 0, f"export-h failed:\n{proc.stdout}\n{proc.stderr}")
        proc = _run([str(self.fermix1), "bindgen-rust", str(fmx), "-o", str(rs_path)])
        self.assertEqual(proc.returncode, 0, f"bindgen-rust failed:\n{proc.stdout}\n{proc.stderr}")

        h_text = h_path.read_text(encoding="utf-8")
        rs_text = rs_path.read_text(encoding="utf-8")

        # Structural check: C cold validators hold header checks; hot call sites only check i < slot_count
        for sym in ("fmx_pwt_header_is_valid", "fmx_pwt_validate_meter_Meter", "fmx_pwt_bind_meter_Meter"):
            self.assertIn(sym, h_text)
            self.assertIn(sym, rs_text)

        c_calls = re.findall(r"static FMX_INLINE [^\n]* fmx_pwt_call_meter_Meter_\w+\([^)]*\)\s*\{.*?\n\}", h_text, re.S)
        self.assertGreaterEqual(len(c_calls), 3)
        for body in c_calls:
            self.assertIn("< pwt->slot_count", body)
            for forbidden in ("abi_magic", "abi_major", "interface_hash", "struct_bytes"):
                self.assertNotIn(forbidden, body, f"unexpected {forbidden} check on C hot call path:\n{body}")

        rs_calls = re.findall(r"pub unsafe fn fmx_pwt_call_meter_Meter_\w+\([^)]*\)[^{]*\{.*?\n\}", rs_text, re.S)
        self.assertGreaterEqual(len(rs_calls), 3)
        for body in rs_calls:
            self.assertIn("< slot_count", body)
            for forbidden in ("abi_magic", "abi_major", "interface_hash", "struct_bytes"):
                self.assertNotIn(forbidden, body, f"unexpected {forbidden} check on Rust hot call path:\n{body}")

        # Runtime C test under C89/C99/C23 compile-strict and ASan+UBSan execution
        c_test = self.work / "test_pwt_split.c"
        c_test.write_text(
            r"""#include <stdint.h>
#include "pwt_split_v1_1.h"

static int64_t impl_value(const void *self) {
    (void)self;
    return 42;
}
static int64_t impl_scaled(const void *self, int64_t factor) {
    (void)self;
    return factor * 10;
}
static int64_t impl_bonus(const void *self, int64_t extra) {
    (void)self;
    return extra + 500;
}

typedef struct PrefixV1Table {
    FmxPwtHeader header;
    void (*drop_fn)(void *);
    int64_t (*value)(const void *);
    int64_t (*scaled)(const void *, int64_t);
} PrefixV1Table;

int main(void) {
    static const uint64_t expected_hash[4] = FMX_PWT_HASH_meter_Meter;
    int dummy = 0;
    size_t i;
    FmxPwt_meter_Meter full_tbl;
    PrefixV1Table v1_tbl;
    FmxPwtHeader bad;
    const FmxPwtHeader *bound;

    full_tbl.header.header.abi_magic = FERMIX_PWT_MAGIC;
    full_tbl.header.header.abi_major = FERMIX_PWT_ABI_MAJOR;
    full_tbl.header.header.abi_minor = 1U;
    full_tbl.header.header.struct_bytes = (uint32_t)(FERMIX_PWT_HEADER_BYTES + 4U * sizeof(void (*)(void)));
    full_tbl.header.header.flags = 0U;
    full_tbl.header.slot_count = 3U;
    full_tbl.header._pad = 0U;
    for (i = 0U; i < 4U; ++i) full_tbl.header.interface_hash[i] = expected_hash[i];
    full_tbl.header.reserved = 0U;
    full_tbl.drop_fn = NULL;
    full_tbl.value = impl_value;
    full_tbl.scaled = NULL;
    full_tbl.bonus = impl_bonus;

    v1_tbl.header.header.abi_magic = FERMIX_PWT_MAGIC;
    v1_tbl.header.header.abi_major = FERMIX_PWT_ABI_MAJOR;
    v1_tbl.header.header.abi_minor = 0U;
    v1_tbl.header.header.struct_bytes = (uint32_t)(FERMIX_PWT_HEADER_BYTES + 3U * sizeof(void (*)(void)));
    v1_tbl.header.header.flags = 0U;
    v1_tbl.header.slot_count = 2U;
    v1_tbl.header._pad = 0U;
    for (i = 0U; i < 4U; ++i) v1_tbl.header.interface_hash[i] = expected_hash[i];
    v1_tbl.header.reserved = 0U;
    v1_tbl.drop_fn = NULL;
    v1_tbl.value = impl_value;
    v1_tbl.scaled = impl_scaled;

    if (fmx_pwt_validate_meter_Meter(NULL) != 0) return 1;
    if (fmx_pwt_bind_meter_Meter(NULL) != NULL) return 2;
    if (fmx_pwt_validate_meter_Meter(&full_tbl.header) != 1) return 3;
    bound = fmx_pwt_bind_meter_Meter(&full_tbl.header);
    if (bound != &full_tbl.header) return 4;

    /* Bad magic */
    bad = full_tbl.header;
    bad.header.abi_magic = 0xDEADBEEFU;
    if (fmx_pwt_validate_meter_Meter(&bad) != 0 || fmx_pwt_bind_meter_Meter(&bad) != NULL) return 5;
    /* Bad major */
    bad = full_tbl.header;
    bad.header.abi_major = 2U;
    if (fmx_pwt_validate_meter_Meter(&bad) != 0) return 6;
    /* Bad interface_hash */
    bad = full_tbl.header;
    bad.interface_hash[0] ^= UINT64_C(1);
    if (fmx_pwt_validate_meter_Meter(&bad) != 0) return 7;
    /* Truncated struct_bytes */
    bad = full_tbl.header;
    bad.header.struct_bytes -= 1U;
    if (fmx_pwt_validate_meter_Meter(&bad) != 0) return 8;
    /* Oversized struct_bytes (monotonic tail-append MUST be accepted) */
    bad = full_tbl.header;
    bad.header.struct_bytes += 8U;
    if (fmx_pwt_validate_meter_Meter(&bad) != 1) return 9;
    /* Incompatible high flag bit MUST be rejected */
    bad = full_tbl.header;
    bad.header.flags = UINT32_C(0x00010000);
    if (fmx_pwt_validate_meter_Meter(&bad) != 0) return 12;
    /* Overflow slot_count */
    bad = full_tbl.header;
    bad.slot_count = UINT32_MAX;
    if (fmx_pwt_validate_meter_Meter(&bad) != 0) return 10;

    /* Hot call-site dispatch on full table (valid slots) */
    if (fmx_pwt_call_meter_Meter_value(bound, &dummy) != 42) return 11;
    if (fmx_pwt_call_meter_Meter_bonus(bound, &dummy, 7) != 507) return 13;

    /* Hot call-site dispatch on v1.0 prefix table (slot 2 out of bounds -> default thunk: extra + 100) */
    bound = fmx_pwt_bind_meter_Meter(&v1_tbl.header);
    if (bound != &v1_tbl.header) return 14;
    if (fmx_pwt_call_meter_Meter_value(bound, &dummy) != 42) return 15;
    if (fmx_pwt_call_meter_Meter_scaled(bound, &dummy, 3) != 30) return 16;
    if (fmx_pwt_call_meter_Meter_bonus(bound, &dummy, 7) != 107) return 17;

    /* NULL pwt fallback */
    if (fmx_pwt_call_meter_Meter_bonus(NULL, &dummy, 7) != 107) return 18;
    return 0;
}
""",
            encoding="utf-8",
        )
        for std_flag in ("-std=c89", "-std=c99", "-std=c23"):
            obj = self.work / f"test_pwt_split_{std_flag[5:]}.o"
            proc = _run([self.cc, std_flag, "-Wall", "-Wextra", "-Werror", f"-I{self.work}", "-c", str(c_test), "-o", str(obj)])
            self.assertEqual(proc.returncode, 0, f"C compile ({std_flag}) failed:\n{proc.stdout}\n{proc.stderr}")

        c_bin = self.work / "test_pwt_split_asan"
        proc = _run(
            [self.cc, "-std=c23", "-O1", "-g", "-fsanitize=address,undefined", "-Wall", "-Wextra", "-Werror", f"-I{self.work}", str(c_test), "-o", str(c_bin)]
        )
        self.assertEqual(proc.returncode, 0, f"C ASan build failed:\n{proc.stdout}\n{proc.stderr}")
        proc = _run([str(c_bin)])
        self.assertEqual(proc.returncode, 0, f"C PWT split test failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}")

        # Verify NULL required slot triggers FMX_PWT_MISSING_SLOT_TRAP() (no fermix_std.c linkage)
        c_trap_test = self.work / "test_pwt_split_trap.c"
        c_trap_test.write_text(
            r"""#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_trap_env;
static int g_trap_hits = 0;

#if defined(__STDC_VERSION__) && (__STDC_VERSION__ >= 202311L)
[[noreturn]]
#elif defined(__STDC_VERSION__) && (__STDC_VERSION__ >= 201112L)
_Noreturn
#elif defined(__GNUC__) || defined(__clang__)
__attribute__((noreturn))
#endif
static void test_missing_slot_trap(void) {
    g_trap_hits += 1;
    longjmp(g_trap_env, 1);
}

#define FMX_PWT_MISSING_SLOT_TRAP() test_missing_slot_trap()
#include "pwt_split_v1_1.h"

static int64_t impl_value(const void *self) {
    (void)self;
    return 42;
}
static int64_t impl_bonus(const void *self, int64_t extra) {
    (void)self;
    return extra + 500;
}

int main(void) {
    static const uint64_t expected_hash[4] = FMX_PWT_HASH_meter_Meter;
    int dummy = 0;
    size_t i;
    FmxPwt_meter_Meter tbl;
    const FmxPwtHeader *bound;

    tbl.header.header.abi_magic = FERMIX_PWT_MAGIC;
    tbl.header.header.abi_major = FERMIX_PWT_ABI_MAJOR;
    tbl.header.header.abi_minor = 1U;
    tbl.header.header.struct_bytes = (uint32_t)(FERMIX_PWT_HEADER_BYTES + 4U * sizeof(void (*)(void)));
    tbl.header.header.flags = 0U;
    tbl.header.slot_count = 3U;
    tbl.header._pad = 0U;
    for (i = 0U; i < 4U; ++i) tbl.header.interface_hash[i] = expected_hash[i];
    tbl.header.reserved = 0U;
    tbl.drop_fn = NULL;
    tbl.value = impl_value;
    tbl.scaled = NULL;
    tbl.bonus = impl_bonus;

    bound = fmx_pwt_bind_meter_Meter(&tbl.header);
    if (bound == NULL) return 1;
    if (setjmp(g_trap_env) == 0) {
        (void)fmx_pwt_call_meter_Meter_scaled(bound, &dummy, 3);
        return 2;
    }
    if (g_trap_hits != 1) return 3;
    return 0;
}
""",
            encoding="utf-8",
        )
        c_trap_bin = self.work / "test_pwt_split_trap_asan"
        proc = _run(
            [self.cc, "-std=c23", "-O1", "-g", "-fsanitize=address,undefined", "-Wall", "-Wextra", "-Werror", f"-I{self.work}", str(c_trap_test), "-o", str(c_trap_bin)]
        )
        self.assertEqual(proc.returncode, 0, f"C trap hook ASan build failed:\n{proc.stdout}\n{proc.stderr}")
        proc = _run([str(c_trap_bin)])
        self.assertEqual(proc.returncode, 0, f"C trap hook test failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}")

        # Runtime Rust test if rustc is available
        rustc_bin = shutil.which("rustc")
        if rustc_bin:
            rs_driver = self.work / "test_pwt_split_driver.rs"
            rs_driver.write_text(
                r"""mod pwt_split_v1_1;
use core::ffi::c_void;
use pwt_split_v1_1::*;

unsafe extern "C" fn impl_value(_self: *const c_void) -> i64 { 42 }
unsafe extern "C" fn impl_scaled(_self: *const c_void, factor: i64) -> i64 { factor * 10 }
unsafe extern "C" fn impl_bonus(_self: *const c_void, extra: i64) -> i64 { extra + 500 }

#[repr(C)]
struct PrefixV1Table {
    header: FmxPwtHeader,
    drop_fn: Option<unsafe extern "C" fn(*mut c_void)>,
    value: Option<unsafe extern "C" fn(*const c_void) -> i64>,
    scaled: Option<unsafe extern "C" fn(*const c_void, i64) -> i64>,
}

fn main() {
    let slot_sz = core::mem::size_of::<usize>();
    let full_tbl = FmxPwt_meter_Meter {
        header: FmxPwtHeader {
            header: FmxAbiHeader {
                abi_magic: FERMIX_PWT_MAGIC,
                abi_major: FERMIX_PWT_ABI_MAJOR,
                abi_minor: 1,
                struct_bytes: (FERMIX_PWT_HEADER_BYTES + 4 * slot_sz) as u32,
                flags: 0,
            },
            slot_count: 3,
            _pad: 0,
            interface_hash: FMX_PWT_HASH_meter_Meter,
            reserved: 0,
        },
        drop_fn: None,
        value: Some(impl_value),
        scaled: None,
        bonus: Some(impl_bonus),
    };
    let v1_tbl = PrefixV1Table {
        header: FmxPwtHeader {
            header: FmxAbiHeader {
                abi_magic: FERMIX_PWT_MAGIC,
                abi_major: FERMIX_PWT_ABI_MAJOR,
                abi_minor: 0,
                struct_bytes: (FERMIX_PWT_HEADER_BYTES + 3 * slot_sz) as u32,
                flags: 0,
            },
            slot_count: 2,
            _pad: 0,
            interface_hash: FMX_PWT_HASH_meter_Meter,
            reserved: 0,
        },
        drop_fn: None,
        value: Some(impl_value),
        scaled: Some(impl_scaled),
    };
    let dummy: u8 = 0;
    let self_ptr = (&dummy as *const u8) as *const c_void;
    unsafe {
        assert!(!fmx_pwt_validate_meter_Meter(core::ptr::null()));
        assert!(fmx_pwt_bind_meter_Meter(core::ptr::null()).is_none());
        assert!(fmx_pwt_validate_meter_Meter(&full_tbl.header));
        let bound = fmx_pwt_bind_meter_Meter(&full_tbl.header).expect("valid full table");

        let mut bad = full_tbl.header;
        bad.header.abi_magic = 0xDEAD_BEEF;
        assert!(!fmx_pwt_validate_meter_Meter(&bad));
        assert!(fmx_pwt_bind_meter_Meter(&bad).is_none());

        let mut bad = full_tbl.header;
        bad.header.abi_major = 2;
        assert!(!fmx_pwt_validate_meter_Meter(&bad));

        let mut bad = full_tbl.header;
        bad.interface_hash[0] ^= 1;
        assert!(!fmx_pwt_validate_meter_Meter(&bad));

        let mut bad = full_tbl.header;
        bad.header.struct_bytes -= 1;
        assert!(!fmx_pwt_validate_meter_Meter(&bad));

        // Oversized struct_bytes (monotonic tail-append MUST be accepted)
        let mut bad = full_tbl.header;
        bad.header.struct_bytes += 8;
        assert!(fmx_pwt_validate_meter_Meter(&bad));

        // Incompatible high flag bit MUST be rejected
        let mut bad = full_tbl.header;
        bad.header.flags = 0x0001_0000;
        assert!(!fmx_pwt_validate_meter_Meter(&bad));

        let mut bad = full_tbl.header;
        bad.slot_count = u32::MAX;
        assert!(!fmx_pwt_validate_meter_Meter(&bad));

        assert_eq!(fmx_pwt_call_meter_Meter_value(bound, self_ptr), 42);
        assert_eq!(fmx_pwt_call_meter_Meter_scaled(bound, self_ptr, 3), 0);
        assert_eq!(fmx_pwt_call_meter_Meter_bonus(bound, self_ptr, 7), 507);

        let v1_bound = fmx_pwt_bind_meter_Meter(&v1_tbl.header).expect("valid v1 prefix");
        assert_eq!(fmx_pwt_call_meter_Meter_value(v1_bound, self_ptr), 42);
        assert_eq!(fmx_pwt_call_meter_Meter_scaled(v1_bound, self_ptr, 3), 30);
        assert_eq!(fmx_pwt_call_meter_Meter_bonus(v1_bound, self_ptr, 7), 107);
        assert_eq!(fmx_pwt_call_meter_Meter_bonus(core::ptr::null(), self_ptr, 7), 107);
    }
}
""",
                encoding="utf-8",
            )
            rs_bin = self.work / "test_pwt_split_rust"
            proc = _run([rustc_bin, "--edition", "2024", "-D", "warnings", str(rs_driver), "-o", str(rs_bin)])
            self.assertEqual(proc.returncode, 0, f"Rust compile failed:\n{proc.stdout}\n{proc.stderr}")
            proc = _run([str(rs_bin)])
            self.assertEqual(proc.returncode, 0, f"Rust PWT split test failed:\n{proc.stdout}\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
