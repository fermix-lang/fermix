#!/usr/bin/env python3
"""Adversarial C/C++ and Rust/Cargo ABI verification gate for Fermix (Issue #144).

Implements two composable verification tiers:
  - CI-1 (C/C++): multi-standard freestanding header compilation (C89/C99/C23/C++23),
    shared library hidden-visibility symbol audit via `nm -D --defined-only`,
    ASan + UBSan runtime host verification (`@align(64)`, `T ! E`, `() ! E`,
    `FMX_RESTRICT` slices, opaque resilient VWT, and C <-> Fermix callbacks),
    and negative `E4001` non-frozen by-value compilation guard.
  - CI-2 (Rust/Cargo): `#![no_std]` Edition 2021/2024 binding compilation check,
    offline zero-dependency Cargo workspace (`build.rs` + `include!(OUT_DIR/bindings.rs)`)
    linked against `libabi_adversarial.a` under Edition 2021 & 2024 with `-D warnings`,
    cross-language `size_of`/`align_of`/`offset_of!` layout checks, and
    multithreaded Rust -> Fermix -> Rust callback stress (4 threads x 1000 iterations).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TIMEOUT_SEC = 120
STAGE1_BUILD_TIMEOUT_SEC = 180

ADVERSARIAL_FMX_SOURCE = """export module abi_adversarial;

pub enum AdvErr {
    DivByZero,
    InvalidCode,
}

@align(64)
pub frozen struct CacheAlignedFrame {
    pub seq: u64,
    pub flags: u32,
    pub checksum: u64,
}

pub frozen struct PairVal {
    pub a: i64,
    pub b: i64,
}

pub resilient struct OpaqueLedger {
    pub balance: i64,
    secret_nonce: u64,
}

extern "C" fn host_callback(x: i64) -> i64;

fn internal_mix_helper(x: i64, y: i64) -> i64 {
    return x * 3 + y * 5 + 7;
}

export "C" fn adv_frame_checksum(f: CacheAlignedFrame) -> u64 {
    return f.seq + (f.flags as u64) + f.checksum;
}

export "C" fn adv_pair_mix(p: PairVal) -> i64 {
    return internal_mix_helper(p.a, p.b);
}

export "C" fn adv_ledger_deposit(inout ledger: OpaqueLedger, delta: i64) -> i64 {
    ledger.balance = ledger.balance + delta;
    return ledger.balance;
}

export "C" fn adv_checked_div(a: i64, b: i64) -> i64 ! AdvErr {
    if b == 0 {
        fail AdvErr.DivByZero;
    }
    return a / b;
}

export "C" fn adv_check_code(code: u32) -> () ! AdvErr {
    if code == 0 {
        fail AdvErr.InvalidCode;
    }
    return ();
}

export "C" fn adv_slice_sum(data: [i64]) -> i64 {
    var acc: i64 = 0;
    var i: usize = 0;
    while i < data.len {
        acc = acc + data[i];
        i = i + 1;
    }
    return acc;
}

export "C" fn adv_apply_closure(x: i64, cb: fn(i64) -> i64) -> i64 {
    return cb(x) + 1;
}

export "C" fn adv_host_roundtrip(x: i64) -> i64 using (FFI) {
    return host_callback(x) + 1;
}
"""

EXPECTED_EXPORTED_SYMBOLS: tuple[str, ...] = (
    "adv_frame_checksum",
    "adv_pair_mix",
    "adv_ledger_deposit",
    "adv_checked_div",
    "adv_check_code",
    "adv_slice_sum",
    "adv_apply_closure",
    "adv_host_roundtrip",
    "fmx_vwt_abi_adversarial_OpaqueLedger",
    "fmx_get_vwt_abi_adversarial_OpaqueLedger",
)

FORBIDDEN_INTERNAL_SYMBOLS: tuple[str, ...] = (
    "internal_mix_helper",
    "fmx_copy_raw",
    "fmx_idx_check",
    "fmx_subslice_off",
    "fmx_subslice_len",
)

STANDARD_ELF_LINKER_SYMBOLS: frozenset[str] = frozenset(
    {
        "_init",
        "_fini",
        "_edata",
        "_end",
        "__bss_start",
        "__bss_start__",
        "_bss_end__",
        "__end__",
    }
)

NEGATIVE_E4001_FMX_SOURCE = """module abi_e4001_neg;

struct NonFrozenInternal {
    x: i64,
    y: i64,
}

export "C" fn reject_non_frozen_by_value(v: NonFrozenInternal) -> i64 {
    return v.x + v.y;
}
"""

C_ASAN_HOST_SOURCE = r"""#include "abi_adversarial.h"
#include <assert.h>
#include <stdalign.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#if defined(_WIN32)
#include <windows.h>
#else
#include <dlfcn.h>
#endif

_Static_assert(sizeof(FmxAbiHeader) == 16, "FmxAbiHeader sizeof must be 16");
_Static_assert(alignof(FmxAbiHeader) == 4, "FmxAbiHeader alignof must be 4");
_Static_assert(offsetof(FmxAbiHeader, abi_magic) == 0, "FmxAbiHeader abi_magic offset must be 0");
_Static_assert(offsetof(FmxAbiHeader, abi_major) == 4, "FmxAbiHeader abi_major offset must be 4");
_Static_assert(offsetof(FmxAbiHeader, abi_minor) == 6, "FmxAbiHeader abi_minor offset must be 6");
_Static_assert(offsetof(FmxAbiHeader, struct_bytes) == 8, "FmxAbiHeader struct_bytes offset must be 8");
_Static_assert(offsetof(FmxAbiHeader, flags) == 12, "FmxAbiHeader flags offset must be 12");

_Static_assert(offsetof(fermix_vwt_t, header) == 0, "fermix_vwt_t header offset must be 0");
_Static_assert(offsetof(fermix_vwt_t, proof_alg) == 16, "fermix_vwt_t proof_alg offset must be 16");
_Static_assert(offsetof(fermix_vwt_t, _pad0) == 18, "fermix_vwt_t _pad0 offset must be 18");
_Static_assert(offsetof(fermix_vwt_t, _pad1) == 20, "fermix_vwt_t _pad1 offset must be 20");
_Static_assert(offsetof(fermix_vwt_t, size) == 24, "fermix_vwt_t size offset must be 24");
_Static_assert(offsetof(fermix_vwt_t, align) == 32, "fermix_vwt_t align offset must be 32");
_Static_assert(offsetof(fermix_vwt_t, stride) == 40, "fermix_vwt_t stride offset must be 40");
_Static_assert(offsetof(fermix_vwt_t, proof_hash) == 48, "fermix_vwt_t proof_hash offset must be 48");
_Static_assert(offsetof(fermix_vwt_t, init_default) == 80, "fermix_vwt_t init_default offset must be 80");
#if defined(UINTPTR_MAX) && UINTPTR_MAX == UINT64_MAX
_Static_assert(sizeof(fermix_vwt_t) == 144, "fermix_vwt_t sizeof must be 144 on LP64/LLP64");
_Static_assert(offsetof(fermix_vwt_t, reserved) == 128, "fermix_vwt_t reserved offset must be 128 on LP64/LLP64");
#elif defined(UINTPTR_MAX) && UINTPTR_MAX == UINT32_MAX
_Static_assert(sizeof(fermix_vwt_t) == 120, "fermix_vwt_t sizeof must be 120 on ILP32/wasm32");
_Static_assert(offsetof(fermix_vwt_t, reserved) == 104, "fermix_vwt_t reserved offset must be 104 on ILP32/wasm32");
#endif

_Static_assert(sizeof(CacheAlignedFrame) == 64, "CacheAlignedFrame sizeof must be 64");
_Static_assert(alignof(CacheAlignedFrame) == 64, "CacheAlignedFrame alignof must be 64");
_Static_assert(offsetof(CacheAlignedFrame, seq) == 0, "seq offset must be 0");
_Static_assert(offsetof(CacheAlignedFrame, flags) == 8, "flags offset must be 8");
_Static_assert(offsetof(CacheAlignedFrame, checksum) == 16, "checksum offset must be 16");
_Static_assert(sizeof(PairVal) == 16, "PairVal sizeof must be 16");
_Static_assert(alignof(PairVal) == 8, "PairVal alignof must be 8");

#ifndef FERMIX_GENERIC_BUF_HANDLE_DEFINED
#define FERMIX_GENERIC_BUF_HANDLE_DEFINED
#define FERMIX_GENERIC_BUF_HANDLE_BYTES 24U
typedef struct FmxGenericBufHandle {
    void *ptr;
#if UINTPTR_MAX <= UINT32_MAX
    uint32_t _pad;
#endif
    uint64_t len;
    uint64_t cap;
} FmxGenericBufHandle;
#endif

_Static_assert(sizeof(FmxGenericBufHandle) == 24, "FmxGenericBufHandle must be 24 bytes");
_Static_assert(offsetof(FmxGenericBufHandle, ptr) == 0, "FmxGenericBufHandle ptr offset must be 0");
_Static_assert(offsetof(FmxGenericBufHandle, len) == 8, "FmxGenericBufHandle len offset must be 8");
_Static_assert(offsetof(FmxGenericBufHandle, cap) == 16, "FmxGenericBufHandle cap offset must be 16");

/* Caller-owned / view-only consumer: MUST NOT free or realloc handle->ptr. */
static int64_t view_only_sum_i64_buf(const FmxGenericBufHandle *h, const fermix_vwt_t *elem_vwt) {
    assert(h != NULL && elem_vwt != NULL);
    assert(h->len <= h->cap);
    if (h->len == 0u) {
        return 0;
    }
    assert(h->ptr != NULL);
    int64_t acc = 0;
    const uint8_t *base = (const uint8_t *)h->ptr;
    for (uint64_t i = 0u; i < h->len; ++i) {
        int64_t val = 0;
        memcpy(&val, base + (size_t)(i * elem_vwt->stride), sizeof(val));
        acc += val;
    }
    return acc;
}

/* Escaping `sink fn` closure vtable carrying shared FmxAbiHeader at offset 0. */
typedef struct AdvClosureVTable {
    FmxAbiHeader header;
    void (*drop)(void *env);
    int64_t (*call)(void *env, int64_t x);
} AdvClosureVTable;

_Static_assert(offsetof(AdvClosureVTable, header) == 0, "AdvClosureVTable header offset must be 0");
_Static_assert(offsetof(AdvClosureVTable, drop) == 16, "AdvClosureVTable drop offset must be 16");
_Static_assert(offsetof(AdvClosureVTable, call) == 16U + sizeof(void (*)(void *)), "AdvClosureVTable call offset");
_Static_assert(sizeof(AdvClosureVTable) == 16U + 2U * sizeof(void (*)(void *)), "AdvClosureVTable 2-slot minimal size");

typedef struct AdvEscapingClosure {
    void *env;
    const AdvClosureVTable *vtable;
} AdvEscapingClosure;

typedef struct AdvEscapingEnv {
    int64_t bias;
    int drop_order[2];
    int drop_count;
    int alive_a;
    int alive_b;
} AdvEscapingEnv;

static int64_t adv_escaping_call(void *env, int64_t x) {
    const AdvEscapingEnv *e = (const AdvEscapingEnv *)env;
    return (x * 2) + e->bias;
}

static void adv_escaping_drop(void *env) {
    if (env == NULL) {
        return;
    }
    AdvEscapingEnv *e = (AdvEscapingEnv *)env;
    /* LIFO destruction: resource B dropped first, then resource A. */
    if (e->alive_b) {
        e->drop_order[e->drop_count++] = 2;
        e->alive_b = 0;
    }
    if (e->alive_a) {
        e->drop_order[e->drop_count++] = 1;
        e->alive_a = 0;
    }
}

static void adv_closure_drop(AdvEscapingClosure *c) {
    if (c == NULL || c->env == NULL || c->vtable == NULL || c->vtable->drop == NULL) {
        return;
    }
    c->vtable->drop(c->env);
    c->env = NULL;
}

static const AdvClosureVTable ADV_ESCAPING_VT = {
    {
        FERMIX_ABI_MAGIC,
        FERMIX_ABI_MAJOR,
        0u,
        (uint32_t)sizeof(AdvClosureVTable),
        0u
    },
    adv_escaping_drop,
    adv_escaping_call
};

static int64_t closure_trampoline(void *env, int64_t x) {
    const int64_t *bias = (const int64_t *)env;
    return (x * 2) + (*bias);
}

#if defined(_WIN32)
__declspec(dllexport) int64_t host_callback(int64_t x) {
    return (x * 10) + 3;
}
#else
__attribute__((visibility("default"))) int64_t host_callback(int64_t x) {
    return (x * 10) + 3;
}
#endif

static void *must_load_sym(void *lib, const char *name) {
#if defined(_WIN32)
    void *sym = (void *)GetProcAddress((HMODULE)lib, name);
    if (sym == NULL) {
        fprintf(stderr, "GetProcAddress(%s) failed\n", name);
        exit(1);
    }
    return sym;
#else
    void *sym = dlsym(lib, name);
    if (sym == NULL) {
        fprintf(stderr, "dlsym(%s) failed: %s\n", name, dlerror());
        exit(1);
    }
    return sym;
#endif
}

typedef const fermix_vwt_t *(*fn_get_vwt_t)(void);
typedef uint64_t (*fn_frame_checksum_t)(CacheAlignedFrame);
typedef int64_t (*fn_pair_mix_t)(PairVal);
typedef int64_t (*fn_ledger_deposit_t)(OpaqueLedger *, int64_t);
typedef int64_t (*fn_slice_sum_t)(const int64_t *, size_t);
typedef int64_t (*fn_host_roundtrip_t)(int64_t);

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s <libabi_adversarial.so|.dll>\n", argv[0]);
        return 1;
    }

#if defined(_WIN32)
    void *lib = (void *)LoadLibraryA(argv[1]);
    if (lib == NULL) {
        fprintf(stderr, "LoadLibraryA(%s) failed\n", argv[1]);
        return 1;
    }
#else
    void *lib = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (lib == NULL) {
        fprintf(stderr, "dlopen(%s) failed: %s\n", argv[1], dlerror());
        return 1;
    }
#endif

    fn_get_vwt_t get_vwt = NULL;
    fn_frame_checksum_t fn_frame_checksum = NULL;
    fn_pair_mix_t fn_pair_mix = NULL;
    fn_ledger_deposit_t fn_ledger_deposit = NULL;
    fn_slice_sum_t fn_slice_sum = NULL;
    fn_host_roundtrip_t fn_host_roundtrip = NULL;
    typeof(adv_checked_div) *fn_checked_div = NULL;
    typeof(adv_check_code) *fn_check_code = NULL;
    typeof(adv_apply_closure) *fn_apply_closure = NULL;

    void *s_get_vwt = must_load_sym(lib, "fmx_get_vwt_abi_adversarial_OpaqueLedger");
    void *s_vwt_sym = must_load_sym(lib, "fmx_vwt_abi_adversarial_OpaqueLedger");
    void *s_frame = must_load_sym(lib, "adv_frame_checksum");
    void *s_pair = must_load_sym(lib, "adv_pair_mix");
    void *s_deposit = must_load_sym(lib, "adv_ledger_deposit");
    void *s_div = must_load_sym(lib, "adv_checked_div");
    void *s_code = must_load_sym(lib, "adv_check_code");
    void *s_slice = must_load_sym(lib, "adv_slice_sum");
    void *s_closure = must_load_sym(lib, "adv_apply_closure");
    void *s_host = must_load_sym(lib, "adv_host_roundtrip");

    memcpy(&get_vwt, &s_get_vwt, sizeof(get_vwt));
    memcpy(&fn_frame_checksum, &s_frame, sizeof(fn_frame_checksum));
    memcpy(&fn_pair_mix, &s_pair, sizeof(fn_pair_mix));
    memcpy(&fn_ledger_deposit, &s_deposit, sizeof(fn_ledger_deposit));
    memcpy(&fn_checked_div, &s_div, sizeof(fn_checked_div));
    memcpy(&fn_check_code, &s_code, sizeof(fn_check_code));
    memcpy(&fn_slice_sum, &s_slice, sizeof(fn_slice_sum));
    memcpy(&fn_apply_closure, &s_closure, sizeof(fn_apply_closure));
    memcpy(&fn_host_roundtrip, &s_host, sizeof(fn_host_roundtrip));

    CacheAlignedFrame frame = { 100u, 20u, 3000u };
    assert(((uintptr_t)&frame % 64u) == 0u);
    assert(fn_frame_checksum(frame) == 3120u);

    PairVal pair = { 4, 9 };
    /* 4*3 + 9*5 + 7 = 64 */
    assert(fn_pair_mix(pair) == 64);

    /* Opaque resilient struct via FMX1 VWT (cross-library accessor + all 6 lifecycle ptrs) */
    const fermix_vwt_t *vwt = get_vwt();
    assert(vwt == (const fermix_vwt_t *)s_vwt_sym);
    assert(vwt->header.abi_magic == FERMIX_ABI_MAGIC);
    assert(vwt->header.abi_major == FERMIX_ABI_MAJOR);
    assert(vwt->header.struct_bytes >= (uint32_t)sizeof(fermix_vwt_t));
    assert(vwt->_pad0 == 0u && vwt->_pad1 == 0u);
    assert(vwt->reserved[0] == 0u && vwt->reserved[1] == 0u);
    assert(vwt->size >= sizeof(int64_t));
    assert(vwt->align > 0u && (vwt->align & (vwt->align - 1u)) == 0u);
    assert(vwt->stride >= vwt->size && (vwt->stride % vwt->align) == 0u);
    assert(vwt->init_default != NULL);
    assert(vwt->init_with_copy != NULL);
    assert(vwt->assign_with_copy != NULL);
    assert(vwt->destroy != NULL);
    assert(vwt->init_with_take != NULL);
    assert(vwt->assign_with_take != NULL);

    size_t stride_sz = (size_t)vwt->stride;
    uint8_t *buf_a = (uint8_t *)calloc(1u, stride_sz);
    uint8_t *buf_b = (uint8_t *)calloc(1u, stride_sz);
    uint8_t *buf_c = (uint8_t *)calloc(1u, stride_sz);
    assert(buf_a != NULL && buf_b != NULL && buf_c != NULL);
    vwt->init_default(buf_a);
    assert(fn_ledger_deposit((OpaqueLedger *)buf_a, 25) == 25);
    assert(fn_ledger_deposit((OpaqueLedger *)buf_a, 17) == 42);
    vwt->init_with_copy(buf_b, buf_a);
    assert(fn_ledger_deposit((OpaqueLedger *)buf_b, 8) == 50);
    vwt->assign_with_copy(buf_a, buf_b);
    assert(fn_ledger_deposit((OpaqueLedger *)buf_a, 0) == 50);
    vwt->init_with_take(buf_c, buf_b);
    assert(fn_ledger_deposit((OpaqueLedger *)buf_c, 5) == 55);
    vwt->assign_with_take(buf_a, buf_c);
    assert(fn_ledger_deposit((OpaqueLedger *)buf_a, 0) == 55);
    vwt->destroy(buf_a);
    free(buf_a);
    free(buf_b);
    free(buf_c);

    /* T ! E ok and err paths (C23 auto handles module-scoped typedef naming) */
    auto ok_div = fn_checked_div(84, 2);
    assert(ok_div.is_ok == 1u);
    assert(ok_div.u.ok == 42);
    auto err_div = fn_checked_div(84, 0);
    assert(err_div.is_ok == 0u);
    assert(err_div.u.err == AdvErr_DivByZero);

    /* () ! E ok and err paths */
    auto ok_unit = fn_check_code(1u);
    assert(ok_unit.is_ok == 1u);
    auto err_unit = fn_check_code(0u);
    assert(err_unit.is_ok == 0u);
    assert(err_unit.u.err == AdvErr_InvalidCode);

    /* FMX_RESTRICT slice sum */
    const int64_t nums[5] = { 10, -3, 7, 20, 8 };
    assert(fn_slice_sum(nums, 5u) == 42);
    assert(fn_slice_sum(nums, 0u) == 0);

    /* Caller-owned / view-only FmxGenericBufHandle (24 B) check */
    int64_t owned_arr[4] = { 1, 2, 3, 4 };
    fermix_vwt_t i64_elem_vwt;
    memset(&i64_elem_vwt, 0, sizeof(i64_elem_vwt));
    i64_elem_vwt.header.abi_magic = FERMIX_ABI_MAGIC;
    i64_elem_vwt.header.abi_major = FERMIX_ABI_MAJOR;
    i64_elem_vwt.header.struct_bytes = (uint32_t)sizeof(fermix_vwt_t);
    i64_elem_vwt.size = sizeof(int64_t);
    i64_elem_vwt.align = alignof(int64_t);
    i64_elem_vwt.stride = sizeof(int64_t);
    FmxGenericBufHandle view_h;
    memset(&view_h, 0, sizeof(view_h));
    view_h.ptr = owned_arr;
    view_h.len = 4u;
    view_h.cap = 4u;
    assert(view_only_sum_i64_buf(&view_h, &i64_elem_vwt) == 10);
    /* Caller still owns buffer and can read/write it after callee returns. */
    assert(view_h.ptr == owned_arr && owned_arr[0] == 1 && owned_arr[3] == 4);

    /* Escaping `sink fn` closure header + LIFO drop + idempotent double-drop safety */
    assert(ADV_ESCAPING_VT.header.abi_magic == FERMIX_ABI_MAGIC);
    assert(ADV_ESCAPING_VT.header.abi_major == FERMIX_ABI_MAJOR);
    assert(ADV_ESCAPING_VT.header.struct_bytes >= (uint32_t)sizeof(AdvClosureVTable));
    AdvEscapingEnv esc_env = { 5, { 0, 0 }, 0, 1, 1 };
    AdvEscapingClosure esc = { &esc_env, &ADV_ESCAPING_VT };
    assert(esc.vtable->call(esc.env, 18) == 41);
    adv_closure_drop(&esc);
    assert(esc.env == NULL);
    assert(esc_env.drop_count == 2 && esc_env.drop_order[0] == 2 && esc_env.drop_order[1] == 1);
    /* Second drop MUST be an idempotent no-op. */
    adv_closure_drop(&esc);
    assert(esc_env.drop_count == 2);

    /* C -> Fermix -> C closure callback round-trip */
    int64_t env_bias = 5;
    FmxClosure cb;
    cb.fn = (void *)(uintptr_t)closure_trampoline;
    cb.env = &env_bias;
    /* (18*2 + 5) + 1 = 42 */
    assert(fn_apply_closure(18, cb) == 42);

    /* C -> Fermix -> C extern "C" host callback round-trip */
    /* (4*10 + 3) + 1 = 44 */
    assert(fn_host_roundtrip(4) == 44);

#if defined(_WIN32)
    FreeLibrary((HMODULE)lib);
#else
    dlclose(lib);
#endif
    return 0;
}
"""


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run Fermix C/C++ and Rust/Cargo adversarial ABI stress gates (Issue #144)."
    )
    parser.add_argument(
        "--stage1",
        type=Path,
        default=None,
        help="Path to prebuilt Stage-1 compiler binary (builds from bootstrap/seed/fermix1.c if omitted).",
    )
    parser.add_argument(
        "--cc",
        default=None,
        help="C compiler executable (default: $CC or gcc/clang on PATH).",
    )
    parser.add_argument(
        "--cxx",
        default=None,
        help="C++ compiler executable (default: $CXX or g++/clang++ on PATH).",
    )
    parser.add_argument(
        "--require-cxx",
        action="store_true",
        help="Fail instead of skipping if no C++ compiler is available.",
    )
    parser.add_argument(
        "--require-rust",
        action="store_true",
        help="Fail instead of skipping if rustc or cargo is unavailable.",
    )
    parser.add_argument(
        "--mode",
        choices=("all", "c", "rust"),
        default="all",
        help="Which adversarial gate tier to run (default: all).",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    return build_arg_parser().parse_args(argv)


def resolve_tool(explicit: str | None, env_var: str, candidates: tuple[str, ...]) -> str | None:
    search_list: list[str] = []
    if explicit:
        search_list.append(explicit)
    env_val = os.environ.get(env_var)
    if env_val:
        search_list.append(env_val)
    search_list.extend(candidates)

    for candidate in search_list:
        found = shutil.which(candidate)
        if found:
            return found
        if os.sep in candidate and Path(candidate).is_file():
            return candidate
    return None


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path,
    timeout: int = DEFAULT_TIMEOUT_SEC,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if check and proc.returncode != 0:
        cmd_str = " ".join(cmd)
        raise RuntimeError(
            f"Command failed (rc={proc.returncode}): {cmd_str}\n"
            f"--- stdout ---\n{proc.stdout}\n"
            f"--- stderr ---\n{proc.stderr}"
        )
    return proc


def parse_nm_defined_symbols(nm_output: str) -> set[str]:
    """Parse `nm -D --defined-only` output into a set of defined exported symbol names."""
    defined: set[str] = set()
    for raw_line in nm_output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        sym_type = parts[-2]
        sym_name = parts[-1]
        if sym_type in {"U", "u", "w"}:
            continue
        sym_name = sym_name.split("@", 1)[0]
        if sym_name:
            defined.add(sym_name)
    return defined


def audit_exported_symbols(
    defined_symbols: set[str],
    expected_exports: Iterable[str],
    forbidden_internals: Iterable[str],
) -> list[str]:
    """Verify exported `.so` symbols contain all expected APIs/VWTs and leak zero internals."""
    errors: list[str] = []
    expected_set = set(expected_exports)
    forbidden_set = set(forbidden_internals)

    for sym in sorted(expected_set):
        if sym not in defined_symbols:
            errors.append(f"missing expected exported symbol: `{sym}`")

    for sym in sorted(forbidden_set):
        if sym in defined_symbols:
            errors.append(f"leaked internal helper symbol in shared library: `{sym}`")

    for sym in sorted(defined_symbols):
        if sym in expected_set or sym in forbidden_set or sym in STANDARD_ELF_LINKER_SYMBOLS:
            continue
        if sym.startswith("_") and not sym.startswith("__fmx"):
            continue
        errors.append(f"unexpected leaked dynamic symbol: `{sym}`")

    return errors


def build_stage1_compiler(cc: str, work_dir: Path) -> Path:
    seed = ROOT / "bootstrap" / "seed" / "fermix1.c"
    std_c = ROOT / "runtime" / "fermix_std.c"
    std_inc = ROOT / "runtime"
    exe = ".exe" if os.name == "nt" else ""
    out_bin = work_dir / f"fermix1_abi{exe}"
    run_cmd(
        [
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{std_inc}",
            str(seed),
            str(std_c),
            "-o",
            str(out_bin),
        ],
        cwd=ROOT,
        timeout=STAGE1_BUILD_TIMEOUT_SEC,
    )
    return out_bin


def emit_adversarial_module(stage1: Path, work_dir: Path) -> tuple[Path, Path]:
    fmx_path = work_dir / "abi_adversarial.fmx"
    fmx_path.write_text(ADVERSARIAL_FMX_SOURCE, encoding="utf-8")
    run_cmd([str(stage1), "check", str(fmx_path)], cwd=work_dir)
    lib_prefix = work_dir / "abi_adversarial"
    run_cmd([str(stage1), "emit", "--lib", str(fmx_path), str(lib_prefix)], cwd=work_dir)
    return fmx_path, lib_prefix


def run_c_adversarial_gate(
    stage1: Path,
    cc: str,
    cxx: str | None,
    require_cxx: bool,
    fmx_path: Path,
    lib_prefix: Path,
    work_dir: Path,
) -> None:
    # 1. Multi-standard header compilation (C89, C99, C23 freestanding + C++23).
    for c_std in ("c89", "c99", "c23"):
        hdr_path = work_dir / f"abi_adversarial_{c_std}.h"
        run_cmd(
            [
                str(stage1),
                "export-h",
                "--profile=freestanding",
                f"--c-std={c_std}",
                str(fmx_path),
                "-o",
                str(hdr_path),
            ],
            cwd=work_dir,
        )
        probe_c = work_dir / f"probe_{c_std}.c"
        probe_c.write_text(
            f'#include "{hdr_path.name}"\nint fmx_probe_{c_std}(void) {{ return 0; }}\n',
            encoding="utf-8",
        )
        run_cmd(
            [
                cc,
                f"-std={c_std}",
                "-pedantic",
                "-Werror",
                "-Wall",
                "-Wextra",
                "-ffreestanding",
                "-c",
                str(probe_c),
                f"-I{work_dir}",
                "-o",
                str(work_dir / f"probe_{c_std}.o"),
            ],
            cwd=work_dir,
        )
    print("[PASS] CI-1a: freestanding header compilation (c89/c99/c23 -pedantic -Werror -ffreestanding)")

    if cxx is None:
        if require_cxx:
            raise RuntimeError("C++ compiler required (--require-cxx) but not found on PATH or $CXX")
        print("[SKIP] CI-1b: C++23 header compilation (no g++/clang++ found)")
    else:
        probe_cpp = work_dir / "probe_cpp23.cpp"
        probe_cpp.write_text(
            '#include "abi_adversarial_c23.h"\n'
            "static_assert(sizeof(CacheAlignedFrame) == 64);\n"
            "static_assert(alignof(CacheAlignedFrame) == 64);\n"
            "static_assert(sizeof(PairVal) == 16);\n"
            "int fmx_probe_cpp23() { return 0; }\n",
            encoding="utf-8",
        )
        run_cmd(
            [
                cxx,
                "-std=c++23",
                "-pedantic",
                "-Werror",
                "-c",
                str(probe_cpp),
                f"-I{work_dir}",
                "-o",
                str(work_dir / "probe_cpp23.o"),
            ],
            cwd=work_dir,
        )
        print("[PASS] CI-1b: C++23 header compilation (-std=c++23 -pedantic -Werror)")

    # 2. Shared library symbol visibility audit (`-fvisibility=hidden -shared -fPIC` + `nm -D --defined-only`).
    nm_bin = resolve_tool(None, "NM", ("nm",))
    if nm_bin is None:
        raise RuntimeError("`nm` binary not found on PATH; required for symbol visibility audit")
    so_path = work_dir / "libabi_adversarial.so"
    run_cmd(
        [
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fvisibility=hidden",
            "-shared",
            "-fPIC",
            f"-I{work_dir}",
            f"{lib_prefix}.c",
            "-o",
            str(so_path),
        ],
        cwd=work_dir,
    )
    nm_proc = run_cmd([nm_bin, "-D", "--defined-only", str(so_path)], cwd=work_dir)
    defined_syms = parse_nm_defined_symbols(nm_proc.stdout)
    sym_errors = audit_exported_symbols(
        defined_syms,
        EXPECTED_EXPORTED_SYMBOLS,
        FORBIDDEN_INTERNAL_SYMBOLS,
    )
    if sym_errors:
        raise RuntimeError("Shared library symbol visibility audit FAILED:\n  - " + "\n  - ".join(sym_errors))
    print(f"[PASS] CI-1c: shared library visibility audit ({len(EXPECTED_EXPORTED_SYMBOLS)} expected exports, 0 leaks)")

    # 3. ASan + UBSan dynamic-load runtime host test (`dlopen`/`dlsym` on POSIX, `LoadLibraryA` on Windows).
    host_c = work_dir / "asan_host.c"
    host_c.write_text(C_ASAN_HOST_SOURCE, encoding="utf-8")
    if os.name == "nt":
        host_bin = work_dir / "asan_host.exe"
        run_cmd(
            [
                cc,
                "-std=c23",
                "-O1",
                "-g",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{work_dir}",
                str(host_c),
                "-o",
                str(host_bin),
            ],
            cwd=work_dir,
        )
        run_cmd([str(host_bin), str(so_path)], cwd=work_dir)
    else:
        host_bin = work_dir / "asan_host"
        dl_flags = ["-ldl"] if sys.platform.startswith("linux") else []
        rdyn_flags = ["-rdynamic"] if sys.platform.startswith("linux") else []
        run_cmd(
            [
                cc,
                "-std=c23",
                "-O1",
                "-g",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{work_dir}",
                str(host_c),
                *rdyn_flags,
                *dl_flags,
                "-o",
                str(host_bin),
            ],
            cwd=work_dir,
        )
        asan_env = {**os.environ, "ASAN_OPTIONS": "detect_leaks=0", "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1"}
        run_cmd([str(host_bin), str(so_path)], cwd=work_dir, env=asan_env)
    print("[PASS] CI-1d: ASan+UBSan dynamic-load C host runtime (VWT 6-ptr, 24B buf view, escaping closure LIFO, T!E, ()!E, slices, callbacks)")

    # 4. Negative compilation gate: non-frozen internal struct by value across export "C" must fail with E4001.
    neg_fmx = work_dir / "abi_e4001_neg.fmx"
    neg_fmx.write_text(NEGATIVE_E4001_FMX_SOURCE, encoding="utf-8")
    neg_proc = run_cmd([str(stage1), "check", str(neg_fmx)], cwd=work_dir, check=False)
    combined = neg_proc.stdout + neg_proc.stderr
    if neg_proc.returncode == 0 or "E4001" not in combined:
        raise RuntimeError(
            f'Expected E4001 rejection for non-frozen struct by value across export "C", '
            f"got rc={neg_proc.returncode}:\n{combined}"
        )
    print("[PASS] CI-1e: negative E4001 non-frozen by-value export guard")


def run_rust_adversarial_gate(
    stage1: Path,
    cc: str,
    require_rust: bool,
    fmx_path: Path,
    lib_prefix: Path,
    work_dir: Path,
) -> None:
    rustc = resolve_tool(None, "RUSTC", ("rustc",))
    cargo = resolve_tool(None, "CARGO", ("cargo",))
    ar_bin = resolve_tool(None, "AR", ("ar",))
    if rustc is None or cargo is None:
        if require_rust:
            raise RuntimeError(
                f"Rust toolchain required (--require-rust) but missing (rustc={rustc!r}, cargo={cargo!r})"
            )
        print("[SKIP] CI-2: Rust/Cargo ABI interop gate (rustc/cargo not found)")
        return
    if ar_bin is None:
        raise RuntimeError("`ar` archiver not found on PATH; required to build static library for Cargo")

    # 1. Generate Rust bindings and verify `#![no_std]` hygiene tokens.
    bindings_rs = work_dir / "abi_adversarial_bindings.rs"
    run_cmd([str(stage1), "bindgen-rust", str(fmx_path), "-o", str(bindings_rs)], cwd=work_dir)
    bindings_text = bindings_rs.read_text(encoding="utf-8")
    if "core::ffi" not in bindings_text or "core::result::Result" not in bindings_text:
        raise RuntimeError("Generated Rust bindings missing `core::ffi` or `core::result::Result`")
    if "std::" in bindings_text or "#![" in bindings_text:
        raise RuntimeError("Generated Rust bindings leaked `std::` or inner `#![` attribute")

    # 2. `#![no_std]` crate compilation check under Edition 2021 and Edition 2024 with `-D warnings`.
    nostd_rs = work_dir / "nostd_probe.rs"
    nostd_rs.write_text(
        f"""#![no_std]

pub mod fmx {{
    include!("{bindings_rs.as_posix()}");
}}

const _: () = {{
    assert!(core::mem::size_of::<fmx::CacheAlignedFrame>() == 64);
    assert!(core::mem::align_of::<fmx::CacheAlignedFrame>() == 64);
    assert!(core::mem::offset_of!(fmx::CacheAlignedFrame, seq) == 0);
    assert!(core::mem::offset_of!(fmx::CacheAlignedFrame, flags) == 8);
    assert!(core::mem::offset_of!(fmx::CacheAlignedFrame, checksum) == 16);
    assert!(core::mem::size_of::<fmx::PairVal>() == 16);
    assert!(core::mem::align_of::<fmx::PairVal>() == 8);
    assert!(core::mem::offset_of!(fmx::PairVal, a) == 0);
    assert!(core::mem::offset_of!(fmx::PairVal, b) == 8);
}};

pub fn check_div(a: i64, b: i64) -> core::result::Result<i64, fmx::AdvErr> {{
    fmx::adv_checked_div(a, b)
}}
""",
        encoding="utf-8",
    )
    for edition in ("2021", "2024"):
        run_cmd(
            [
                rustc,
                "--edition",
                edition,
                "-D",
                "warnings",
                "--crate-type",
                "lib",
                str(nostd_rs),
                "-o",
                str(work_dir / f"libnostd_ed{edition}.rlib"),
            ],
            cwd=work_dir,
        )
    print("[PASS] CI-2a: `#![no_std]` Rust bindings compilation (Edition 2021 & 2024, -D warnings)")

    # 3. Compile Fermix C library into static archive `libabi_adversarial.a`.
    native_dir = work_dir / "native_lib"
    native_dir.mkdir(exist_ok=True)
    lib_obj = native_dir / "abi_adversarial.o"
    lib_archive = native_dir / "libabi_adversarial.a"
    run_cmd(
        [
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fPIC",
            f"-I{work_dir}",
            "-c",
            f"{lib_prefix}.c",
            "-o",
            str(lib_obj),
        ],
        cwd=work_dir,
    )
    run_cmd([ar_bin, "rcs", str(lib_archive), str(lib_obj)], cwd=work_dir)

    # 4. Offline Cargo workspace (zero crates.io deps) tested under Edition 2021 & 2024 with `-D warnings`.
    for edition in ("2021", "2024"):
        crate_dir = work_dir / f"cargo_ed{edition}"
        src_dir = crate_dir / "src"
        src_dir.mkdir(parents=True, exist_ok=True)

        no_mangle_attr = "#[unsafe(no_mangle)]" if edition == "2024" else "#[no_mangle]"
        (crate_dir / "Cargo.toml").write_text(
            f"""[package]
name = "fermix_abi_adversarial_ed{edition}"
version = "0.1.0"
edition = "{edition}"

[workspace]
""",
            encoding="utf-8",
        )
        (crate_dir / "build.rs").write_text(
            f"""use std::env;
use std::fs;
use std::path::PathBuf;

fn main() {{
    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR"));
    fs::copy(r"{bindings_rs.as_posix()}", out_dir.join("bindings.rs"))
        .expect("copy generated bindings.rs into OUT_DIR");
    println!("cargo:rustc-link-search=native={native_dir.as_posix()}");
    println!("cargo:rustc-link-lib=static=abi_adversarial");
}}
""",
            encoding="utf-8",
        )
        (src_dir / "lib.rs").write_text(
            f"""pub mod fmx {{
    include!(concat!(env!("OUT_DIR"), "/bindings.rs"));
}}

use core::sync::atomic::{{AtomicU64, Ordering}};

static CALLBACK_HITS: AtomicU64 = AtomicU64::new(0);

{no_mangle_attr}
pub extern "C" fn host_callback(x: i64) -> i64 {{
    CALLBACK_HITS.fetch_add(1, Ordering::Relaxed);
    (x * 10) + 3
}}

#[cfg(test)]
mod tests {{
    use super::*;
    use std::thread;

    #[test]
    fn cross_language_layout_invariants() {{
        assert_eq!(core::mem::size_of::<fmx::CacheAlignedFrame>(), 64);
        assert_eq!(core::mem::align_of::<fmx::CacheAlignedFrame>(), 64);
        assert_eq!(core::mem::offset_of!(fmx::CacheAlignedFrame, seq), 0);
        assert_eq!(core::mem::offset_of!(fmx::CacheAlignedFrame, flags), 8);
        assert_eq!(core::mem::offset_of!(fmx::CacheAlignedFrame, checksum), 16);

        assert_eq!(core::mem::size_of::<fmx::PairVal>(), 16);
        assert_eq!(core::mem::align_of::<fmx::PairVal>(), 8);
        assert_eq!(core::mem::offset_of!(fmx::PairVal, a), 0);
        assert_eq!(core::mem::offset_of!(fmx::PairVal, b), 8);
    }}

    #[test]
    fn end_to_end_ffi_and_fallible_contracts() {{
        let frame = fmx::CacheAlignedFrame {{ seq: 100, flags: 20, checksum: 3000 }};
        assert_eq!(fmx::adv_frame_checksum(frame), 3120);
        assert_eq!(fmx::adv_pair_mix(fmx::PairVal {{ a: 4, b: 9 }}), 64);
        assert_eq!(fmx::adv_checked_div(84, 2), Ok(42));
        assert_eq!(fmx::adv_checked_div(84, 0), Err(fmx::AdvErr::DivByZero));
        assert_eq!(fmx::adv_check_code(1), Ok(()));
        assert_eq!(fmx::adv_check_code(0), Err(fmx::AdvErr::InvalidCode));
        assert_eq!(fmx::adv_slice_sum(&[10, -3, 7, 20, 8]), 42);
        assert_eq!(fmx::adv_slice_sum(&[]), 0);
    }}

    #[test]
    fn multithreaded_bidirectional_callback_stress() {{
        let before = CALLBACK_HITS.load(Ordering::Relaxed);
        let threads: Vec<_> = (0..4_i64)
            .map(|tid| {{
                thread::spawn(move || {{
                    for iter in 0..1000_i64 {{
                        let input = tid * 10_000 + iter;
                        let expected = (input * 10 + 3) + 1;
                        assert_eq!(fmx::adv_host_roundtrip(input), expected);
                    }}
                }})
            }})
            .collect();
        for handle in threads {{
            handle.join().expect("worker thread panicked");
        }}
        let after = CALLBACK_HITS.load(Ordering::Relaxed);
        assert!(after - before >= 4000);
    }}
}}
""",
            encoding="utf-8",
        )
        cargo_env = {
            **os.environ,
            "RUSTFLAGS": "-D warnings",
            "CARGO_TARGET_DIR": str(work_dir / f"cargo_target_ed{edition}"),
        }
        run_cmd(
            [cargo, "test", "--offline"],
            cwd=crate_dir,
            env=cargo_env,
            timeout=STAGE1_BUILD_TIMEOUT_SEC,
        )
    print("[PASS] CI-2b: offline Cargo workspace (Edition 2021 & 2024, -D warnings, layout + 4x1000 MT callback stress)")


def main(argv: list[str] | None = None) -> int:
    t0 = time.monotonic()
    args = parse_args(argv)
    cc = resolve_tool(args.cc, "CC", ("gcc", "clang"))
    if cc is None:
        print("ERROR: No C compiler found (pass --cc or set $CC).", file=sys.stderr)
        return 1
    cxx = resolve_tool(args.cxx, "CXX", ("g++", "clang++"))

    with tempfile.TemporaryDirectory(prefix="fermix_abi_adv_") as tmp_str:
        work_dir = Path(tmp_str)
        if args.stage1 is not None:
            stage1 = args.stage1.resolve()
            if not stage1.is_file():
                print(f"ERROR: --stage1 binary not found: {stage1}", file=sys.stderr)
                return 1
        else:
            stage1 = build_stage1_compiler(cc, work_dir)

        fmx_path, lib_prefix = emit_adversarial_module(stage1, work_dir)

        if args.mode in ("all", "c"):
            run_c_adversarial_gate(
                stage1=stage1,
                cc=cc,
                cxx=cxx,
                require_cxx=args.require_cxx,
                fmx_path=fmx_path,
                lib_prefix=lib_prefix,
                work_dir=work_dir,
            )

        if args.mode in ("all", "rust"):
            run_rust_adversarial_gate(
                stage1=stage1,
                cc=cc,
                require_rust=args.require_rust,
                fmx_path=fmx_path,
                lib_prefix=lib_prefix,
                work_dir=work_dir,
            )

        run_interface_subscript_pwt_adversarial_gate(
            stage1=stage1,
            cc=cc,
            cxx=cxx,
            require_cxx=args.require_cxx,
            require_rust=args.require_rust,
            mode=args.mode,
            work_dir=work_dir,
        )

    elapsed = time.monotonic() - t0
    print(f"ABI adversarial gate PASSED (mode={args.mode}, {elapsed:.2f}s).")
    return 0


SUBSCRIPT_PWT_V1_FMX_SOURCE = """export module sub_pwt_adv;

pub interface IndexStore {
    subscript(in self, idx: usize) -> i64;
    subscript(inout self, idx: usize) -> inout i64;
}
"""

SUBSCRIPT_PWT_V2_FMX_SOURCE = """export module sub_pwt_adv;

pub interface IndexStore {
    subscript(in self, idx: usize) -> i64;
    subscript(inout self, idx: usize) -> inout i64;
    fn len(in self) -> usize {
        return 0;
    }
}
"""

SUBSCRIPT_PWT_PROVIDER_C = r"""#include "sub_pwt_v2.h"
#include <stddef.h>
#include <stdint.h>

typedef struct SubBuf {
    int64_t data[4];
} SubBuf;

static int64_t sub_buf_get(const void *self, size_t idx) {
    const SubBuf *b = (const SubBuf *)self;
    if (idx >= 4u) {
        return -1;
    }
    return b->data[idx];
}

static int64_t *sub_buf_get_mut(void *self, size_t idx) {
    SubBuf *b = (SubBuf *)self;
    if (idx >= 4u) {
        return NULL;
    }
    return &b->data[idx];
}

static size_t sub_buf_len(const void *self) {
    (void)self;
    return 4u;
}

typedef struct FmxPwt_sub_pwt_adv_IndexStore_v1_layout {
    FmxPwtHeader header;
    void (*drop_fn)(void *);
    int64_t (*__subscript)(const void *, size_t);
    int64_t *(*__subscript_mut)(void *, size_t);
} FmxPwt_sub_pwt_adv_IndexStore_v1_layout;

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(FmxPwtHeader) == 64, "FmxPwtHeader must be 64 bytes (1 cache line)");
_Static_assert(offsetof(FmxPwtHeader, header) == 0, "FmxPwtHeader header offset must be 0");
_Static_assert(offsetof(FmxPwtHeader, slot_count) == 16, "FmxPwtHeader slot_count offset must be 16");
_Static_assert(offsetof(FmxPwtHeader, _pad) == 20, "FmxPwtHeader _pad offset must be 20");
_Static_assert(offsetof(FmxPwtHeader, interface_hash) == 24, "FmxPwtHeader interface_hash offset must be 24");
_Static_assert(offsetof(FmxPwtHeader, reserved) == 56, "FmxPwtHeader reserved offset must be 56");
_Static_assert(
    offsetof(FmxPwt_sub_pwt_adv_IndexStore, header) == offsetof(FmxPwt_sub_pwt_adv_IndexStore_v1_layout, header),
    "header offset mismatch"
);
_Static_assert(
    offsetof(FmxPwt_sub_pwt_adv_IndexStore, drop_fn) == 64,
    "drop_fn offset must be 64"
);
_Static_assert(
    offsetof(FmxPwt_sub_pwt_adv_IndexStore, drop_fn) == offsetof(FmxPwt_sub_pwt_adv_IndexStore_v1_layout, drop_fn),
    "drop_fn offset mismatch"
);
_Static_assert(
    offsetof(FmxPwt_sub_pwt_adv_IndexStore, __subscript) == offsetof(FmxPwt_sub_pwt_adv_IndexStore_v1_layout, __subscript),
    "__subscript offset mismatch"
);
_Static_assert(
    offsetof(FmxPwt_sub_pwt_adv_IndexStore, __subscript_mut) == offsetof(FmxPwt_sub_pwt_adv_IndexStore_v1_layout, __subscript_mut),
    "__subscript_mut offset mismatch"
);
_Static_assert(
    offsetof(FmxPwt_sub_pwt_adv_IndexStore, len) == sizeof(FmxPwt_sub_pwt_adv_IndexStore_v1_layout),
    "v2 trailing slot must follow v1 prefix"
);
#endif

static const FmxPwt_sub_pwt_adv_IndexStore_v1_layout SUB_BUF_PWT_V1 = {
    {
        {
            FERMIX_ABI_MAGIC,
            FERMIX_ABI_MAJOR,
            0u,
            (uint32_t)(FERMIX_PWT_HEADER_BYTES + (2u + 1u) * sizeof(void (*)(void))),
            0u
        },
        2u,
        0u,
        FMX_PWT_HASH_sub_pwt_adv_IndexStore,
        UINT64_C(0)
    },
    NULL,
    sub_buf_get,
    sub_buf_get_mut
};

static const FmxPwt_sub_pwt_adv_IndexStore SUB_BUF_PWT_V2 = {
    {
        {
            FERMIX_ABI_MAGIC,
            FERMIX_ABI_MAJOR,
            1u,
            (uint32_t)(FERMIX_PWT_HEADER_BYTES + (3u + 1u) * sizeof(void (*)(void))),
            0u
        },
        3u,
        0u,
        FMX_PWT_HASH_sub_pwt_adv_IndexStore,
        UINT64_C(0)
    },
    NULL,
    sub_buf_get,
    sub_buf_get_mut,
    sub_buf_len
};

#if defined(_WIN32)
#define SUB_PWT_EXPORT __declspec(dllexport)
#elif defined(__GNUC__) || defined(__clang__)
#define SUB_PWT_EXPORT __attribute__((visibility("default")))
#else
#define SUB_PWT_EXPORT
#endif

SUB_PWT_EXPORT const FmxPwtHeader *sub_pwt_get_v1(void) {
    return &SUB_BUF_PWT_V1.header;
}

SUB_PWT_EXPORT const FmxPwtHeader *sub_pwt_get_v2(void) {
    return &SUB_BUF_PWT_V2.header;
}
"""

SUBSCRIPT_PWT_C_HOST = r"""#include "sub_pwt_v2.h"
#include <assert.h>
#include <stddef.h>
#include <stdint.h>

_Static_assert(sizeof(FmxPwtHeader) == 64, "FmxPwtHeader must be 64 bytes");
_Static_assert(offsetof(FmxPwtHeader, header) == 0, "FmxPwtHeader.header offset");
_Static_assert(offsetof(FmxPwtHeader, slot_count) == 16, "FmxPwtHeader.slot_count offset");
_Static_assert(offsetof(FmxPwtHeader, _pad) == 20, "FmxPwtHeader._pad offset");
_Static_assert(offsetof(FmxPwtHeader, interface_hash) == 24, "FmxPwtHeader.interface_hash offset");
_Static_assert(offsetof(FmxPwtHeader, reserved) == 56, "FmxPwtHeader.reserved offset");
_Static_assert(offsetof(FmxPwt_sub_pwt_adv_IndexStore, drop_fn) == 64, "drop_fn offset");
_Static_assert(offsetof(FmxPwt_sub_pwt_adv_IndexStore, __subscript) == 64 + sizeof(void (*)(void)), "__subscript offset");
_Static_assert(offsetof(FmxPwt_sub_pwt_adv_IndexStore, __subscript_mut) == 64 + 2 * sizeof(void (*)(void)), "__subscript_mut offset");
_Static_assert(offsetof(FmxPwt_sub_pwt_adv_IndexStore, len) == 64 + 3 * sizeof(void (*)(void)), "len offset");

#if defined(_WIN32)
#define SUB_PWT_IMPORT __declspec(dllimport)
#else
#define SUB_PWT_IMPORT
#endif

extern SUB_PWT_IMPORT const FmxPwtHeader *sub_pwt_get_v1(void);
extern SUB_PWT_IMPORT const FmxPwtHeader *sub_pwt_get_v2(void);

typedef struct SubBuf {
    int64_t data[4];
} SubBuf;

int main(void) {
    const FmxPwtHeader *pwt_v1 = sub_pwt_get_v1();
    const FmxPwtHeader *pwt_v2 = sub_pwt_get_v2();

    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(pwt_v1) == 1);
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(pwt_v2) == 1);
    assert(fmx_pwt_bind_sub_pwt_adv_IndexStore(pwt_v1) == pwt_v1);
    assert(fmx_pwt_bind_sub_pwt_adv_IndexStore(pwt_v2) == pwt_v2);
    assert(pwt_v1->slot_count == 2u);
    assert(pwt_v2->slot_count == 3u);
    assert(pwt_v1->_pad == 0u && pwt_v2->_pad == 0u);
    assert(pwt_v1->reserved == UINT64_C(0) && pwt_v2->reserved == UINT64_C(0));
    static const uint64_t expected_hash[4] = FMX_PWT_HASH_sub_pwt_adv_IndexStore;
    assert(pwt_v1->interface_hash[0] == expected_hash[0]);
    assert(pwt_v1->interface_hash[1] == expected_hash[1]);
    assert(pwt_v1->interface_hash[2] == expected_hash[2]);
    assert(pwt_v1->interface_hash[3] == expected_hash[3]);
    assert(pwt_v2->interface_hash[0] == expected_hash[0]);
    assert(pwt_v2->interface_hash[1] == expected_hash[1]);
    assert(pwt_v2->interface_hash[2] == expected_hash[2]);
    assert(pwt_v2->interface_hash[3] == expected_hash[3]);

    /* Reject malformed headers; accept monotonically enlarged struct_bytes. */
    FmxPwtHeader bad_magic = *pwt_v1;
    bad_magic.header.abi_magic ^= 1u;
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(&bad_magic) == 0);
    FmxPwtHeader bad_major = *pwt_v1;
    bad_major.header.abi_major = 2u;
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(&bad_major) == 0);
    FmxPwtHeader bad_flags = *pwt_v1;
    bad_flags.header.flags |= FERMIX_ABI_FLAG_INCOMPAT_MASK;
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(&bad_flags) == 0);
    FmxPwtHeader bad_hash = *pwt_v1;
    bad_hash.interface_hash[3] ^= 1u;
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(&bad_hash) == 0);
    FmxPwtHeader too_small = *pwt_v1;
    too_small.header.struct_bytes -= (uint32_t)sizeof(void (*)(void));
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(&too_small) == 0);
    FmxPwtHeader larger_ok = *pwt_v1;
    larger_ok.header.struct_bytes += (uint32_t)sizeof(void (*)(void));
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(&larger_ok) == 1);
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(NULL) == 0);
    /* Monotonic ratchet: docs/abi.md requires rejecting non-zero _pad in cold validation. */
    FmxPwtHeader bad_pad = *pwt_v1;
    bad_pad._pad = 1u;
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(&bad_pad) == FMX_PWT_EXPECT_PAD_VALID);

    SubBuf buf = { { 10, 20, 30, 40 } };

    /* Dispatch __subscript and __subscript_mut through v1 PWT. */
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore___subscript(pwt_v1, &buf, 2u) == 30);
    int64_t *slot_v1 = fmx_pwt_call_sub_pwt_adv_IndexStore___subscript_mut(pwt_v1, &buf, 2u);
    assert(slot_v1 != NULL);
    *slot_v1 = 42;
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore___subscript(pwt_v1, &buf, 2u) == 42);

    /* Monotonic-prefix compat: v2 PWT dispatched on __subscript / __subscript_mut slots. */
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore___subscript(pwt_v2, &buf, 2u) == 42);
    int64_t *slot_v2 = fmx_pwt_call_sub_pwt_adv_IndexStore___subscript_mut(pwt_v2, &buf, 1u);
    assert(slot_v2 != NULL);
    *slot_v2 = 99;
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore___subscript(pwt_v1, &buf, 1u) == 99);

    /* Trailing slot fallback: v1 PWT falls back to default (0), v2 PWT returns 4. */
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore_len(pwt_v1, &buf) == 0u);
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore_len(pwt_v2, &buf) == 4u);
    return 0;
}
"""

SUBSCRIPT_PWT_CPP_HOST = r"""#include "sub_pwt_v2.h"
#include <cassert>
#include <cstddef>
#include <cstdint>

#if defined(_WIN32)
#define SUB_PWT_IMPORT __declspec(dllimport)
#else
#define SUB_PWT_IMPORT
#endif

extern "C" SUB_PWT_IMPORT const FmxPwtHeader *sub_pwt_get_v1(void);
extern "C" SUB_PWT_IMPORT const FmxPwtHeader *sub_pwt_get_v2(void);

struct SubBuf {
    int64_t data[4];
};

static_assert(sizeof(FmxPwtHeader) == 64);
static_assert(FMX_PWT_SLOTS_sub_pwt_adv_IndexStore == 3U);

int main() {
    const FmxPwtHeader *pwt_v1 = sub_pwt_get_v1();
    const FmxPwtHeader *pwt_v2 = sub_pwt_get_v2();
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(pwt_v1) == 1);
    assert(fmx_pwt_validate_sub_pwt_adv_IndexStore(pwt_v2) == 1);

    SubBuf buf{{5, 10, 15, 20}};
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore___subscript(pwt_v1, &buf, 3u) == 20);
    int64_t *p = fmx_pwt_call_sub_pwt_adv_IndexStore___subscript_mut(pwt_v2, &buf, 3u);
    assert(p != nullptr);
    *p = 77;
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore___subscript(pwt_v2, &buf, 3u) == 77);
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore_len(pwt_v1, &buf) == 0u);
    assert(fmx_pwt_call_sub_pwt_adv_IndexStore_len(pwt_v2, &buf) == 4u);
    return 0;
}
"""


# Monotonic ratchet: `fmx_pwt_header_is_valid` enforces `pwt->_pad == 0U` (docs/abi.md).
PWT_PAD_NONZERO_RATCHET_EXPECT_VALID = 0


def _strip_u64_suffix(token: str) -> str:
    low = token.lower()
    for suffix in ("_u64", "u64"):
        if low.endswith(suffix):
            return low[: -len(suffix)]
    return low


def _extract_pwt_hash(text: str, marker: str) -> str:
    for line in text.splitlines():
        if marker in line:
            for token in line.replace("(", " ").replace(")", " ").replace(";", " ").split():
                if token.startswith(("0x", "0X")):
                    return _strip_u64_suffix(token)
    raise RuntimeError(f"Could not find hex hash after marker {marker!r}")


def _extract_pwt_hash_256(text: str, prefix: str) -> str:
    try:
        limbs: list[str] = []
        for i in range(4):
            raw = _extract_pwt_hash(text, f"{prefix}_{i}")
            limbs.append(raw[2:].zfill(16))
        return "0x" + "".join(limbs)
    except RuntimeError:
        pass
    for line in text.splitlines():
        if prefix in line:
            cleaned = line
            for ch in ("(", ")", ";", "[", "]", "{", "}", ","):
                cleaned = cleaned.replace(ch, " ")
            hex_tokens = [
                _strip_u64_suffix(tok)[2:].zfill(16)
                for tok in cleaned.split()
                if tok.startswith(("0x", "0X"))
            ]
            if len(hex_tokens) == 4:
                return "0x" + "".join(hex_tokens)
    raise RuntimeError(f"Could not find 4x64-bit hex hash limbs for marker {prefix!r}")


def run_interface_subscript_pwt_adversarial_gate(
    stage1: Path,
    cc: str,
    cxx: str | None,
    require_cxx: bool,
    require_rust: bool,
    mode: str,
    work_dir: Path,
) -> None:
    sub_dir = work_dir / "subscript_pwt"
    sub_dir.mkdir(parents=True, exist_ok=True)
    v1_fmx = sub_dir / "sub_pwt_v1.fmx"
    v2_fmx = sub_dir / "sub_pwt_v2.fmx"
    v1_fmx.write_text(SUBSCRIPT_PWT_V1_FMX_SOURCE, encoding="utf-8")
    v2_fmx.write_text(SUBSCRIPT_PWT_V2_FMX_SOURCE, encoding="utf-8")

    for src in (v1_fmx, v2_fmx):
        run_cmd([str(stage1), "check", str(src)], cwd=sub_dir)

    # 1. C header + .fmxi + Rust bindgen emission checks for v1 and v2.
    v1_h = sub_dir / "sub_pwt_v1.h"
    v2_h = sub_dir / "sub_pwt_v2.h"
    run_cmd([str(stage1), "export-h", "--profile=freestanding", "--c-std=c23", str(v1_fmx), "-o", str(v1_h)], cwd=sub_dir)
    run_cmd([str(stage1), "export-h", "--profile=freestanding", "--c-std=c23", str(v2_fmx), "-o", str(v2_h)], cwd=sub_dir)
    v1_h_text = v1_h.read_text(encoding="utf-8")
    v2_h_text = v2_h.read_text(encoding="utf-8")
    for needle in (
        "FMX_PWT_SLOTS_sub_pwt_adv_IndexStore 2U",
        "int64_t (*__subscript)(const void *, size_t);",
        "int64_t * (*__subscript_mut)(void *, size_t);",
        "fmx_pwt_call_sub_pwt_adv_IndexStore___subscript(",
        "fmx_pwt_call_sub_pwt_adv_IndexStore___subscript_mut(",
        "if (pwt->_pad != 0U)",
    ):
        if needle not in v1_h_text:
            raise RuntimeError(f"sub_pwt_v1.h missing expected declaration: {needle!r}")
    for needle in (
        "FMX_PWT_SLOTS_sub_pwt_adv_IndexStore 3U",
        "int64_t (*__subscript)(const void *, size_t);",
        "int64_t * (*__subscript_mut)(void *, size_t);",
        "size_t (*len)(const void *);",
        "fmx_pwt_call_sub_pwt_adv_IndexStore_len(",
    ):
        if needle not in v2_h_text:
            raise RuntimeError(f"sub_pwt_v2.h missing expected declaration: {needle!r}")
    h_hash_v1 = _extract_pwt_hash_256(v1_h_text, "FMX_PWT_HASH_sub_pwt_adv_IndexStore")
    h_hash_v2 = _extract_pwt_hash_256(v2_h_text, "FMX_PWT_HASH_sub_pwt_adv_IndexStore")
    if h_hash_v1 != h_hash_v2:
        raise RuntimeError(f"PWT interface_hash drifted across additive slot v1={h_hash_v1} v2={h_hash_v2}")

    v1_fmxi = sub_dir / "sub_pwt_v1.fmxi"
    v2_fmxi = sub_dir / "sub_pwt_v2.fmxi"
    run_cmd([str(stage1), "emit-fmxi", str(v1_fmx), "-o", str(v1_fmxi)], cwd=sub_dir)
    run_cmd([str(stage1), "emit-fmxi", str(v2_fmx), "-o", str(v2_fmxi)], cwd=sub_dir)
    v1_fmxi_text = v1_fmxi.read_text(encoding="utf-8")
    v2_fmxi_text = v2_fmxi.read_text(encoding="utf-8")
    if f"pwt fmx_pwt_sub_pwt_adv_IndexStore abi_minor=0 slots=2 hash={h_hash_v1}" not in v1_fmxi_text:
        raise RuntimeError(f"Unexpected v1 .fmxi PWT summary:\n{v1_fmxi_text}")
    for needle in ("slot[0]: __subscript(", "slot[1]: __subscript_mut("):
        if needle not in v1_fmxi_text:
            raise RuntimeError(f"v1 .fmxi missing subscript slot {needle!r}:\n{v1_fmxi_text}")
    if f"pwt fmx_pwt_sub_pwt_adv_IndexStore abi_minor=0 slots=3 hash={h_hash_v2}" not in v2_fmxi_text:
        raise RuntimeError(f"Unexpected v2 .fmxi PWT summary:\n{v2_fmxi_text}")
    for needle in ("slot[0]: __subscript(", "slot[1]: __subscript_mut(", "slot[2]: len("):
        if needle not in v2_fmxi_text:
            raise RuntimeError(f"v2 .fmxi missing ordered slot {needle!r}:\n{v2_fmxi_text}")

    # 2. Cross-DLL C/C++ runtime dispatch and monotonic-prefix check.
    if mode in ("all", "c"):
        for c_std in ("c89", "c99", "c23"):
            hdr_std = sub_dir / f"sub_pwt_v1_{c_std}.h"
            run_cmd(
                [str(stage1), "export-h", "--profile=freestanding", f"--c-std={c_std}", str(v1_fmx), "-o", str(hdr_std)],
                cwd=sub_dir,
            )
            probe_c = sub_dir / f"sub_pwt_probe_{c_std}.c"
            probe_c.write_text(f'#include "{hdr_std.name}"\nint fmx_sub_probe_{c_std}(void) {{ return 0; }}\n', encoding="utf-8")
            probe_flags = [
                cc,
                f"-std={c_std}",
                "-pedantic",
                "-Werror",
                "-Wall",
                "-Wextra",
                "-ffreestanding",
            ]
            if os.name == "nt" and c_std == "c89":
                # Windows UCRT/clang stdint.h expands UINT64_C(...) to ...ULL.
                probe_flags.append("-Wno-long-long")
            run_cmd(
                [*probe_flags, "-c", str(probe_c), f"-I{sub_dir}", "-o", str(sub_dir / f"sub_pwt_probe_{c_std}.o")],
                cwd=sub_dir,
            )

        provider_c = sub_dir / "sub_pwt_provider.c"
        provider_c.write_text(SUBSCRIPT_PWT_PROVIDER_C, encoding="utf-8")
        host_c = sub_dir / "sub_pwt_host.c"
        host_c.write_text(
            SUBSCRIPT_PWT_C_HOST.replace(
                "FMX_PWT_EXPECT_PAD_VALID",
                str(PWT_PAD_NONZERO_RATCHET_EXPECT_VALID),
            ),
            encoding="utf-8",
        )

        if os.name == "nt":
            provider_dll = sub_dir / "sub_pwt_provider.dll"
            provider_lib = sub_dir / "sub_pwt_provider.lib"
            run_cmd(
                [
                    cc,
                    "-std=c23",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-DFMX_BUILD_DLL",
                    "-shared",
                    f"-Wl,/implib:{provider_lib}",
                    f"-I{sub_dir}",
                    str(provider_c),
                    "-o",
                    str(provider_dll),
                ],
                cwd=sub_dir,
            )
            host_bin = sub_dir / "sub_pwt_host.exe"
            run_cmd(
                [
                    cc,
                    "-std=c23",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-DFMX_DLL_IMPORT",
                    f"-I{sub_dir}",
                    str(host_c),
                    str(provider_lib),
                    "-o",
                    str(host_bin),
                ],
                cwd=sub_dir,
            )
            win_env = {**os.environ, "PATH": f"{sub_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
            run_cmd([str(host_bin)], cwd=sub_dir, env=win_env)
            print("[PASS] CI-1f (Win64): interface subscript (__subscript/__subscript_mut) cross-DLL C PWT monotonic-prefix")
        else:
            provider_so = sub_dir / "libsub_pwt_provider.so"
            run_cmd(
                [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-fvisibility=hidden", "-shared", "-fPIC", f"-I{sub_dir}", str(provider_c), "-o", str(provider_so)],
                cwd=sub_dir,
            )
            host_bin = sub_dir / "sub_pwt_host"
            run_cmd(
                [
                    cc,
                    "-std=c23",
                    "-O1",
                    "-g",
                    "-fsanitize=address,undefined",
                    "-fno-omit-frame-pointer",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    f"-I{sub_dir}",
                    str(host_c),
                    f"-L{sub_dir}",
                    "-lsub_pwt_provider",
                    f"-Wl,-rpath,{sub_dir}",
                    "-o",
                    str(host_bin),
                ],
                cwd=sub_dir,
            )
            asan_env = {**os.environ, "ASAN_OPTIONS": "detect_leaks=0", "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1"}
            run_cmd([str(host_bin)], cwd=sub_dir, env=asan_env)
            print("[PASS] CI-1f: interface subscript (__subscript/__subscript_mut) cross-DLL C PWT monotonic-prefix ASan+UBSan")

        if cxx is None:
            if require_cxx:
                raise RuntimeError("C++ compiler required (--require-cxx) but not found on PATH or $CXX")
            print("[SKIP] CI-1g: interface subscript cross-DLL C++23 PWT host (no g++/clang++ found)")
        else:
            host_cpp = sub_dir / "sub_pwt_host.cpp"
            host_cpp.write_text(SUBSCRIPT_PWT_CPP_HOST, encoding="utf-8")
            if os.name == "nt":
                host_cpp_bin = sub_dir / "sub_pwt_host_cpp.exe"
                run_cmd(
                    [cxx, "-std=c++23", "-pedantic", "-Werror", "-DFMX_DLL_IMPORT", f"-I{sub_dir}", str(host_cpp), str(sub_dir / "sub_pwt_provider.lib"), "-o", str(host_cpp_bin)],
                    cwd=sub_dir,
                )
                win_env = {**os.environ, "PATH": f"{sub_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
                run_cmd([str(host_cpp_bin)], cwd=sub_dir, env=win_env)
            else:
                host_cpp_bin = sub_dir / "sub_pwt_host_cpp"
                run_cmd(
                    [
                        cxx,
                        "-std=c++23",
                        "-pedantic",
                        "-Werror",
                        f"-I{sub_dir}",
                        str(host_cpp),
                        f"-L{sub_dir}",
                        "-lsub_pwt_provider",
                        f"-Wl,-rpath,{sub_dir}",
                        "-o",
                        str(host_cpp_bin),
                    ],
                    cwd=sub_dir,
                )
                run_cmd([str(host_cpp_bin)], cwd=sub_dir)
            print("[PASS] CI-1g: interface subscript (__subscript/__subscript_mut) cross-DLL C++23 PWT dispatch")

    # 3. Rust bindgen `#![no_std]` PWT header/hash/slot_count/offset check for v1 and v2.
    if mode in ("all", "rust"):
        rustc = resolve_tool(None, "RUSTC", ("rustc",))
        if rustc is None:
            if require_rust:
                raise RuntimeError("rustc required (--require-rust) but not found on PATH or $RUSTC")
            print("[SKIP] CI-2c: interface subscript Rust bindgen PWT check (rustc not found)")
        else:
            v1_rs = sub_dir / "sub_pwt_v1.rs"
            v2_rs = sub_dir / "sub_pwt_v2.rs"
            run_cmd([str(stage1), "bindgen-rust", str(v1_fmx), "-o", str(v1_rs)], cwd=sub_dir)
            run_cmd([str(stage1), "bindgen-rust", str(v2_fmx), "-o", str(v2_rs)], cwd=sub_dir)
            v1_rs_text = v1_rs.read_text(encoding="utf-8")
            v2_rs_text = v2_rs.read_text(encoding="utf-8")
            if "FMX_PWT_SLOTS_sub_pwt_adv_IndexStore: u32 = 2;" not in v1_rs_text:
                raise RuntimeError("v1 Rust bindings missing slot_count = 2")
            if "FMX_PWT_SLOTS_sub_pwt_adv_IndexStore: u32 = 3;" not in v2_rs_text:
                raise RuntimeError("v2 Rust bindings missing slot_count = 3")
            for needle in (
                "pub __subscript: Option<unsafe extern \"C\" fn(*const c_void, usize) -> i64>,",
                "pub __subscript_mut: Option<unsafe extern \"C\" fn(*mut c_void, usize) -> *mut i64>,",
                "pub unsafe fn fmx_pwt_call_sub_pwt_adv_IndexStore___subscript(",
                "pub unsafe fn fmx_pwt_call_sub_pwt_adv_IndexStore___subscript_mut(",
                "if hdr._pad != 0 {",
            ):
                if needle not in v1_rs_text:
                    raise RuntimeError(f"v1 Rust bindings missing subscript contract: {needle!r}")
                if needle not in v2_rs_text:
                    raise RuntimeError(f"v2 Rust bindings missing subscript contract: {needle!r}")
            if "pub len: Option<unsafe extern \"C\" fn(*const c_void) -> usize>," not in v2_rs_text:
                raise RuntimeError("v2 Rust bindings missing trailing len slot")
            rs_hash_v1 = _extract_pwt_hash_256(v1_rs_text, "FMX_PWT_HASH_sub_pwt_adv_IndexStore")
            rs_hash_v2 = _extract_pwt_hash_256(v2_rs_text, "FMX_PWT_HASH_sub_pwt_adv_IndexStore")
            if rs_hash_v1 != h_hash_v1 or rs_hash_v2 != h_hash_v2:
                raise RuntimeError(f"Rust bindgen PWT hash mismatch: c={h_hash_v1} rs_v1={rs_hash_v1} rs_v2={rs_hash_v2}")
            probe_rs = sub_dir / "sub_pwt_nostd.rs"
            probe_rs.write_text(
                f"""#![no_std]
pub mod v1 {{
    include!("{v1_rs.as_posix()}");
}}
pub mod v2 {{
    include!("{v2_rs.as_posix()}");
}}
const _: () = {{
    let ptr_sz = core::mem::size_of::<usize>();
    assert!(core::mem::size_of::<v1::FmxPwtHeader>() == 64);
    assert!(core::mem::size_of::<v2::FmxPwtHeader>() == 64);
    assert!(v1::FMX_PWT_HASH_sub_pwt_adv_IndexStore[0] == v2::FMX_PWT_HASH_sub_pwt_adv_IndexStore[0]);
    assert!(v1::FMX_PWT_HASH_sub_pwt_adv_IndexStore[1] == v2::FMX_PWT_HASH_sub_pwt_adv_IndexStore[1]);
    assert!(v1::FMX_PWT_HASH_sub_pwt_adv_IndexStore[2] == v2::FMX_PWT_HASH_sub_pwt_adv_IndexStore[2]);
    assert!(v1::FMX_PWT_HASH_sub_pwt_adv_IndexStore[3] == v2::FMX_PWT_HASH_sub_pwt_adv_IndexStore[3]);
    assert!(v1::FMX_PWT_SLOTS_sub_pwt_adv_IndexStore == 2);
    assert!(v2::FMX_PWT_SLOTS_sub_pwt_adv_IndexStore == 3);
    assert!(core::mem::offset_of!(v1::FmxPwt_sub_pwt_adv_IndexStore, drop_fn) == 64);
    assert!(core::mem::offset_of!(v1::FmxPwt_sub_pwt_adv_IndexStore, __subscript) == 64 + ptr_sz);
    assert!(core::mem::offset_of!(v1::FmxPwt_sub_pwt_adv_IndexStore, __subscript_mut) == 64 + 2 * ptr_sz);
    assert!(core::mem::offset_of!(v2::FmxPwt_sub_pwt_adv_IndexStore, __subscript) == 64 + ptr_sz);
    assert!(core::mem::offset_of!(v2::FmxPwt_sub_pwt_adv_IndexStore, __subscript_mut) == 64 + 2 * ptr_sz);
    assert!(core::mem::offset_of!(v2::FmxPwt_sub_pwt_adv_IndexStore, len) == 64 + 3 * ptr_sz);
    assert!(core::mem::size_of::<v2::FmxPwt_sub_pwt_adv_IndexStore>() == 64 + 4 * ptr_sz);
}};
""",
                encoding="utf-8",
            )
            for edition in ("2021", "2024"):
                run_cmd(
                    [rustc, "--edition", edition, "-D", "warnings", "--crate-type", "lib", str(probe_rs), "-o", str(sub_dir / f"libsub_pwt_ed{edition}.rlib")],
                    cwd=sub_dir,
                )
            print("[PASS] CI-2c: interface subscript Rust bindgen `#![no_std]` PWT header/hash/slot_count/offset (Edition 2021 & 2024)")



if __name__ == "__main__":
    raise SystemExit(main())
