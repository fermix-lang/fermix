"""ABI v2 C23 Lowering Contract Tests (`dyn Interface`, `sink fn` closures, `async`/`await`).

Mechanically validates the exact target C23 ABI and lowering patterns specified in
`docs/specs/INTERFACE_ESCAPING_CLOSURES_ASYNC_RFC.md` under GCC 15 with:
    -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined
"""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import REPO_ROOT as ROOT, Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT as ROOT, Stage1TestCase

RFC_DOC = ROOT / "docs" / "specs" / "INTERFACE_ESCAPING_CLOSURES_ASYNC_RFC.md"


class AbiV2C23LoweringContractTests(Stage1TestCase):
    work_prefix = "fmx_abi_v2_c23_"
    need_stage1 = False

    def _compile_and_run_c23(self, name: str, c_source: str) -> subprocess.CompletedProcess[str]:
        c_path = self.write_file(f"{name}.c", c_source)
        return self.compile_and_run_c(name, c_path)

    def test_dyn_interface_fat_pointer_abi_and_fallback(self) -> None:
        c_src = r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

/* 16-byte unified ABI header */
typedef struct FmxAbiHeader {
    uint32_t abi_magic;
    uint16_t abi_major;
    uint16_t abi_minor;
    uint32_t struct_bytes;
    uint32_t flags;
} FmxAbiHeader;

static_assert(sizeof(FmxAbiHeader) == 16, "FmxAbiHeader must be exactly 16 bytes");
static_assert(offsetof(FmxAbiHeader, abi_magic) == 0, "abi_magic offset");
static_assert(offsetof(FmxAbiHeader, abi_major) == 4, "abi_major offset");
static_assert(offsetof(FmxAbiHeader, abi_minor) == 6, "abi_minor offset");
static_assert(offsetof(FmxAbiHeader, struct_bytes) == 8, "struct_bytes offset");
static_assert(offsetof(FmxAbiHeader, flags) == 12, "flags offset");

/* 64-byte "FMX1" Monotonic-Prefix Protocol Witness Table Header (1 CPU cache line) */
typedef struct FmxPwtHeader {
    FmxAbiHeader header;
    uint32_t slot_count;
    uint32_t _pad;
    uint64_t interface_hash[4];
    uint64_t reserved;
} FmxPwtHeader;

static_assert(sizeof(FmxPwtHeader) == 64, "FmxPwtHeader must be exactly 64 bytes");
static_assert(offsetof(FmxPwtHeader, header) == 0, "header offset");
static_assert(offsetof(FmxPwtHeader, slot_count) == 16, "slot_count offset");
static_assert(offsetof(FmxPwtHeader, _pad) == 20, "_pad offset");
static_assert(offsetof(FmxPwtHeader, interface_hash) == 24, "interface_hash offset");
static_assert(offsetof(FmxPwtHeader, reserved) == 56, "reserved offset");

static constexpr uint32_t FMX_ABI_MAGIC = 0x464D5831U;
static constexpr uint16_t FMX_ABI_MAJOR = 1U;
static constexpr uint32_t FMX_ABI_FLAG_INCOMPAT_MASK = 0xFFFF0000U;
static constexpr uint64_t READER_IFACE_HASH[4] = {
    0x5245414445523938ULL, 0x0102030405060708ULL,
    0x1112131415161718ULL, 0x2122232425262728ULL,
};

/* v1.0 provider layout (1 method slot: read_byte) */
typedef struct FmxReaderVTableV0 {
    FmxPwtHeader header;
    void (*drop_fn)(void *self);
    int64_t (*read_byte)(void *self);
} FmxReaderVTableV0;

/* v1.1 caller/provider layout (2 method slots: read_byte, peek_byte) */
typedef struct FmxReaderVTableV1 {
    FmxPwtHeader header;
    void (*drop_fn)(void *self);
    int64_t (*read_byte)(void *self);
    int64_t (*peek_byte)(const void *self);
} FmxReaderVTableV1;

/* Exact 2-word fat pointer ABI: { void *data; const VTable *vtable; } */
typedef struct FmxDynReader {
    void *data;
    const FmxReaderVTableV1 *vtable;
} FmxDynReader;

static_assert(sizeof(FmxDynReader) == 2 * sizeof(void *), "dyn Interface must be 2 words");

static inline bool fmx_pwt_slot_valid(
    const FmxPwtHeader *hdr,
    const uint64_t expected_hash[4],
    uint32_t slot_index,
    size_t slot_end_offset
) {
    return hdr != nullptr
        && hdr->header.abi_magic == FMX_ABI_MAGIC
        && hdr->header.abi_major == FMX_ABI_MAJOR
        && (hdr->header.flags & FMX_ABI_FLAG_INCOMPAT_MASK) == 0U
        && hdr->interface_hash[0] == expected_hash[0]
        && hdr->interface_hash[1] == expected_hash[1]
        && hdr->interface_hash[2] == expected_hash[2]
        && hdr->interface_hash[3] == expected_hash[3]
        && slot_index < hdr->slot_count
        && slot_end_offset <= (size_t)hdr->header.struct_bytes;
}

static inline int64_t fmx_dyn_reader_read_byte(FmxDynReader r) {
    const size_t slot_end = offsetof(FmxReaderVTableV1, read_byte) + sizeof(r.vtable->read_byte);
    if (fmx_pwt_slot_valid(&r.vtable->header, READER_IFACE_HASH, 0U, slot_end)
        && r.vtable->read_byte != nullptr) {
        return r.vtable->read_byte(r.data);
    }
    return -1;
}

/* Caller-side static default fallback thunk for v1.1 slot 1 (`peek_byte`) */
static inline int64_t fmx_dyn_reader_peek_byte(FmxDynReader r) {
    const size_t slot_end = offsetof(FmxReaderVTableV1, peek_byte) + sizeof(r.vtable->peek_byte);
    if (fmx_pwt_slot_valid(&r.vtable->header, READER_IFACE_HASH, 1U, slot_end)
        && r.vtable->peek_byte != nullptr) {
        return r.vtable->peek_byte(r.data);
    }
    /* Deterministic zero-runtime fallback when talking to a v1.0 provider */
    return -2;
}

static inline void fmx_dyn_reader_drop(FmxDynReader *r) {
    if (r->data != nullptr && r->vtable != nullptr && r->vtable->drop_fn != nullptr) {
        r->vtable->drop_fn(r->data);
    }
    r->data = nullptr;
}

/* Concrete Type A (v1.1 provider): Heap-owned MemReader */
typedef struct MemReader {
    uint8_t *buf;
    size_t len;
    size_t pos;
    int *drop_counter;
} MemReader;

static int64_t mem_reader_read_byte(void *self_ptr) {
    MemReader *self = (MemReader *)self_ptr;
    if (self->pos >= self->len) {
        return -1;
    }
    return (int64_t)self->buf[self->pos++];
}

static int64_t mem_reader_peek_byte(const void *self_ptr) {
    const MemReader *self = (const MemReader *)self_ptr;
    if (self->pos >= self->len) {
        return -1;
    }
    return (int64_t)self->buf[self->pos];
}

static void mem_reader_drop(void *self_ptr) {
    MemReader *self = (MemReader *)self_ptr;
    free(self->buf);
    self->buf = nullptr;
    if (self->drop_counter != nullptr) {
        *(self->drop_counter) += 1;
    }
    free(self);
}

static const FmxReaderVTableV1 FMX_PWT_MEM_READER = {
    .header = {
        .header = {
            .abi_magic = FMX_ABI_MAGIC,
            .abi_major = FMX_ABI_MAJOR,
            .abi_minor = 1U,
            .struct_bytes = (uint32_t)sizeof(FmxReaderVTableV1),
            .flags = 0U,
        },
        .slot_count = 2U,
        ._pad = 0U,
        .interface_hash = {
            0x5245414445523938ULL, 0x0102030405060708ULL,
            0x1112131415161718ULL, 0x2122232425262728ULL,
        },
        .reserved = 0ULL,
    },
    .drop_fn = mem_reader_drop,
    .read_byte = mem_reader_read_byte,
    .peek_byte = mem_reader_peek_byte,
};

/* Concrete Type B (older v1.0 provider): Stack-borrowed ConstReader without peek_byte */
typedef struct ConstReader {
    int64_t value;
    size_t remaining;
} ConstReader;

static int64_t const_reader_read_byte(void *self_ptr) {
    ConstReader *self = (ConstReader *)self_ptr;
    if (self->remaining == 0) {
        return -1;
    }
    self->remaining -= 1;
    return self->value;
}

static const FmxReaderVTableV0 FMX_PWT_CONST_READER_V0 = {
    .header = {
        .header = {
            .abi_magic = FMX_ABI_MAGIC,
            .abi_major = FMX_ABI_MAJOR,
            .abi_minor = 0U,
            .struct_bytes = (uint32_t)sizeof(FmxReaderVTableV0),
            .flags = 0U,
        },
        .slot_count = 1U,
        ._pad = 0U,
        .interface_hash = {
            0x5245414445523938ULL, 0x0102030405060708ULL,
            0x1112131415161718ULL, 0x2122232425262728ULL,
        },
        .reserved = 0ULL,
    },
    .drop_fn = nullptr,
    .read_byte = const_reader_read_byte,
};

int main(void) {
    int drops = 0;
    MemReader *mr = (MemReader *)malloc(sizeof(MemReader));
    assert(mr != nullptr);
    mr->buf = (uint8_t *)malloc(2);
    assert(mr->buf != nullptr);
    mr->buf[0] = 42;
    mr->buf[1] = 99;
    mr->len = 2;
    mr->pos = 0;
    mr->drop_counter = &drops;

    FmxDynReader dyn_mem = { .data = mr, .vtable = &FMX_PWT_MEM_READER };
    assert(fmx_dyn_reader_peek_byte(dyn_mem) == 42);
    assert(fmx_dyn_reader_read_byte(dyn_mem) == 42);
    assert(fmx_dyn_reader_peek_byte(dyn_mem) == 99);
    assert(fmx_dyn_reader_read_byte(dyn_mem) == 99);
    assert(fmx_dyn_reader_read_byte(dyn_mem) == -1);

    /* sink dyn deterministic drop + idempotent double-drop guard */
    fmx_dyn_reader_drop(&dyn_mem);
    fmx_dyn_reader_drop(&dyn_mem);
    assert(drops == 1);

    /* v1.0 provider dispatched through v1.1 caller: slot 0 succeeds, slot 1 falls back safely */
    ConstReader cr = { .value = 7, .remaining = 1 };
    FmxDynReader dyn_const = {
        .data = &cr,
        .vtable = (const FmxReaderVTableV1 *)&FMX_PWT_CONST_READER_V0,
    };
    assert(fmx_dyn_reader_peek_byte(dyn_const) == -2);
    assert(fmx_dyn_reader_read_byte(dyn_const) == 7);
    assert(fmx_dyn_reader_read_byte(dyn_const) == -1);
    fmx_dyn_reader_drop(&dyn_const);

    puts("dyn_interface_ok");
    return 0;
}
"""
        res = self._compile_and_run_c23("rfc98_dyn_interface", c_src)
        self.assertIn("dyn_interface_ok", res.stdout)

    def test_escaping_sink_closure_owned_env_and_deterministic_drop(self) -> None:
        c_src = r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct DropLog {
    int events[8];
    size_t count;
} DropLog;

static void log_drop(DropLog *log, int tag) {
    assert(log->count < 8);
    log->events[log->count++] = tag;
}

typedef struct OwnedBuf {
    int64_t *items;
    size_t len;
    int tag;
    DropLog *log;
} OwnedBuf;

static void owned_buf_drop(OwnedBuf *b) {
    if (b->items != nullptr) {
        free(b->items);
        b->items = nullptr;
    }
    if (b->log != nullptr) {
        log_drop(b->log, b->tag);
        b->log = nullptr;
    }
}

/* 2-word owned escaping closure ABI: { void *env; const FmxClosureVTable *vtable; } */
typedef struct FmxClosureVTableI64 {
    int64_t (*call)(void *env, int64_t x);
    void (*drop)(void *env);
    size_t env_size;
    size_t env_align;
} FmxClosureVTableI64;

typedef struct FmxOwnedClosureI64 {
    void *env;
    const FmxClosureVTableI64 *vtable;
} FmxOwnedClosureI64;

static_assert(sizeof(FmxOwnedClosureI64) == 2 * sizeof(void *), "Owned closure must be 2 words");

static inline int64_t fmx_closure_call(FmxOwnedClosureI64 c, int64_t x) {
    assert(c.env != nullptr && c.vtable != nullptr && c.vtable->call != nullptr);
    return c.vtable->call(c.env, x);
}

static inline void fmx_closure_drop(FmxOwnedClosureI64 *c) {
    if (c->env != nullptr && c->vtable != nullptr && c->vtable->drop != nullptr) {
        c->vtable->drop(c->env);
    }
    c->env = nullptr;
}

/* Synthesized env for `sink [first, second, scale] fn(x: i64) -> i64` */
typedef struct ClosureEnv1 {
    OwnedBuf first;   /* captured 1st -> dropped 2nd (LIFO) */
    OwnedBuf second;  /* captured 2nd -> dropped 1st (LIFO) */
    int64_t scale;
    bool heap_backed;
} ClosureEnv1;

static int64_t closure_env1_call(void *env_ptr, int64_t x) {
    ClosureEnv1 *env = (ClosureEnv1 *)env_ptr;
    int64_t sum = 0;
    for (size_t i = 0; i < env->first.len; ++i) {
        sum += env->first.items[i];
    }
    for (size_t i = 0; i < env->second.len; ++i) {
        sum += env->second.items[i];
    }
    return (sum + x) * env->scale;
}

static void closure_env1_drop(void *env_ptr) {
    ClosureEnv1 *env = (ClosureEnv1 *)env_ptr;
    /* Strict LIFO drop order: second before first */
    owned_buf_drop(&env->second);
    owned_buf_drop(&env->first);
    if (env->heap_backed) {
        free(env);
    }
}

static const FmxClosureVTableI64 CLOSURE_ENV1_VTABLE = {
    .call = closure_env1_call,
    .drop = closure_env1_drop,
    .env_size = sizeof(ClosureEnv1),
    .env_align = alignof(ClosureEnv1),
};

/* Factory returning an escaping closure after its own stack frame exits */
static FmxOwnedClosureI64 make_heap_escaping_closure(DropLog *log, int64_t scale) {
    OwnedBuf a = { .items = (int64_t *)malloc(2 * sizeof(int64_t)), .len = 2, .tag = 101, .log = log };
    OwnedBuf b = { .items = (int64_t *)malloc(2 * sizeof(int64_t)), .len = 2, .tag = 202, .log = log };
    assert(a.items != nullptr && b.items != nullptr);
    a.items[0] = 1; a.items[1] = 2;
    b.items[0] = 3; b.items[1] = 4;

    ClosureEnv1 *env = (ClosureEnv1 *)malloc(sizeof(ClosureEnv1));
    assert(env != nullptr);
    /* sink move of a and b into closure env */
    env->first = a;
    env->second = b;
    env->scale = scale;
    env->heap_backed = true;

    return (FmxOwnedClosureI64){ .env = env, .vtable = &CLOSURE_ENV1_VTABLE };
}

/* Freestanding / zero-malloc arena-backed escaping closure */
static FmxOwnedClosureI64 make_arena_escaping_closure(
    ClosureEnv1 *arena_slot,
    DropLog *log,
    int64_t scale
) {
    arena_slot->first = (OwnedBuf){ .items = nullptr, .len = 0, .tag = 301, .log = log };
    arena_slot->second = (OwnedBuf){ .items = nullptr, .len = 0, .tag = 302, .log = log };
    arena_slot->scale = scale;
    arena_slot->heap_backed = false;
    return (FmxOwnedClosureI64){ .env = arena_slot, .vtable = &CLOSURE_ENV1_VTABLE };
}

int main(void) {
    DropLog log = { .events = {0}, .count = 0 };

    /* 1. Escaping heap-boxed closure outliving factory stack frame */
    FmxOwnedClosureI64 c1 = make_heap_escaping_closure(&log, 3);
    assert(fmx_closure_call(c1, 5) == (1 + 2 + 3 + 4 + 5) * 3);
    assert(fmx_closure_call(c1, 10) == (1 + 2 + 3 + 4 + 10) * 3);
    assert(log.count == 0);

    /* Deterministic LIFO drop + idempotent double-drop */
    fmx_closure_drop(&c1);
    fmx_closure_drop(&c1);
    assert(log.count == 2);
    assert(log.events[0] == 202);
    assert(log.events[1] == 101);

    /* 2. Freestanding zero-malloc arena-backed closure */
    ClosureEnv1 arena_slot = {0};
    FmxOwnedClosureI64 c2 = make_arena_escaping_closure(&arena_slot, &log, 7);
    assert(fmx_closure_call(c2, 6) == 42);
    fmx_closure_drop(&c2);
    fmx_closure_drop(&c2);
    assert(log.count == 4);
    assert(log.events[2] == 302);
    assert(log.events[3] == 301);

    puts("escaping_closure_ok");
    return 0;
}
"""
        res = self._compile_and_run_c23("rfc98_escaping_closure", c_src)
        self.assertIn("escaping_closure_ok", res.stdout)

    def test_async_state_machine_resumable_poll_and_errdefer_cancellation(self) -> None:
        c_src = r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct EventLog {
    int codes[16];
    size_t len;
} EventLog;

static void record(EventLog *log, int code) {
    assert(log->len < 16);
    log->codes[log->len++] = code;
}

typedef enum FmxPollTag : uint8_t {
    FMX_POLL_PENDING = 0,
    FMX_POLL_READY_OK = 1,
    FMX_POLL_READY_ERR = 2,
} FmxPollTag;

typedef struct FmxPollI64 {
    FmxPollTag tag;
    int64_t value;
    int32_t err;
} FmxPollI64;

/* Simulated async I/O context driving deterministic poll outcomes */
typedef struct FmxContext {
    int step1_ready_on_poll;
    int step1_err;
    int step2_ready_on_poll;
    int step2_err;
    int poll_count;
} FmxContext;

typedef enum TransferState : uint32_t {
    TR_STATE_START     = 0U,
    TR_STATE_AWAIT_1   = 1U,
    TR_STATE_AWAIT_2   = 2U,
    TR_STATE_DONE      = 0xFFFFFFFEU,
    TR_STATE_CANCELLED = 0xFFFFFFFFU,
} TransferState;

/* Cleanup bitmask bits (strictly unwound in reverse bit / LIFO registration order):
 * bit 0: defer   -> release channel handle (code 10)
 * bit 1: errdefer -> rollback reservation  (code 20)
 * bit 2: owned   -> free scratch buffer    (code 30)
 * bit 3: errdefer -> abort partial commit  (code 40)
 */
static constexpr uint32_t CLEAN_DEFER_CHAN   = 1U << 0;
static constexpr uint32_t CLEAN_ERR_RESERVE  = 1U << 1;
static constexpr uint32_t CLEAN_OWNED_BUF    = 1U << 2;
static constexpr uint32_t CLEAN_ERR_COMMIT   = 1U << 3;

typedef struct FmxTransferFuture {
    TransferState state;
    uint32_t cleanup_mask;
    int64_t amount;
    int64_t step1_val;
    uint8_t *scratch_buf;
    EventLog *log;
} FmxTransferFuture;

/* @max_future_bytes(256) compile-time ceiling for kernel stack safety */
static_assert(sizeof(FmxTransferFuture) <= 256, "Future exceeds @max_future_bytes(256)");

static FmxTransferFuture fmx_transfer_init(int64_t amount, EventLog *log) {
    return (FmxTransferFuture){
        .state = TR_STATE_START,
        .cleanup_mask = 0U,
        .amount = amount,
        .step1_val = 0,
        .scratch_buf = nullptr,
        .log = log,
    };
}

static void fmx_transfer_unwind(FmxTransferFuture *self, bool is_error_or_cancel) {
    /* Strict LIFO unwind: bit 3 -> bit 2 -> bit 1 -> bit 0 */
    if ((self->cleanup_mask & CLEAN_ERR_COMMIT) != 0U) {
        if (is_error_or_cancel) {
            record(self->log, 40);
        }
        self->cleanup_mask &= ~CLEAN_ERR_COMMIT;
    }
    if ((self->cleanup_mask & CLEAN_OWNED_BUF) != 0U) {
        free(self->scratch_buf);
        self->scratch_buf = nullptr;
        record(self->log, 30);
        self->cleanup_mask &= ~CLEAN_OWNED_BUF;
    }
    if ((self->cleanup_mask & CLEAN_ERR_RESERVE) != 0U) {
        if (is_error_or_cancel) {
            record(self->log, 20);
        }
        self->cleanup_mask &= ~CLEAN_ERR_RESERVE;
    }
    if ((self->cleanup_mask & CLEAN_DEFER_CHAN) != 0U) {
        record(self->log, 10);
        self->cleanup_mask &= ~CLEAN_DEFER_CHAN;
    }
}

static void fmx_transfer_cancel(FmxTransferFuture *self) {
    if (self->state == TR_STATE_DONE || self->state == TR_STATE_CANCELLED) {
        return;
    }
    fmx_transfer_unwind(self, true);
    self->state = TR_STATE_CANCELLED;
}

static FmxPollI64 fmx_transfer_poll(FmxTransferFuture *self, FmxContext *cx) {
    cx->poll_count += 1;
    switch (self->state) {
    case TR_STATE_START:
        /* Register defer (channel) + errdefer (reservation) */
        self->cleanup_mask |= CLEAN_DEFER_CHAN;
        self->cleanup_mask |= CLEAN_ERR_RESERVE;
        self->state = TR_STATE_AWAIT_1;
        [[fallthrough]];

    case TR_STATE_AWAIT_1:
        if (cx->poll_count < cx->step1_ready_on_poll) {
            return (FmxPollI64){ .tag = FMX_POLL_PENDING, .value = 0, .err = 0 };
        }
        if (cx->step1_err != 0) {
            fmx_transfer_unwind(self, true);
            self->state = TR_STATE_DONE;
            return (FmxPollI64){ .tag = FMX_POLL_READY_ERR, .value = 0, .err = cx->step1_err };
        }
        self->step1_val = self->amount + 100;
        self->scratch_buf = (uint8_t *)malloc(16);
        assert(self->scratch_buf != nullptr);
        self->scratch_buf[0] = (uint8_t)(self->step1_val & 0xFF);
        self->cleanup_mask |= CLEAN_OWNED_BUF;
        self->cleanup_mask |= CLEAN_ERR_COMMIT;
        self->state = TR_STATE_AWAIT_2;
        [[fallthrough]];

    case TR_STATE_AWAIT_2:
        if (cx->poll_count < cx->step2_ready_on_poll) {
            return (FmxPollI64){ .tag = FMX_POLL_PENDING, .value = 0, .err = 0 };
        }
        if (cx->step2_err != 0) {
            fmx_transfer_unwind(self, true);
            self->state = TR_STATE_DONE;
            return (FmxPollI64){ .tag = FMX_POLL_READY_ERR, .value = 0, .err = cx->step2_err };
        }
        {
            int64_t final_val = self->step1_val + (int64_t)self->scratch_buf[0];
            /* Normal completion: defer + owned Drop run in LIFO; errdefer skipped */
            fmx_transfer_unwind(self, false);
            self->state = TR_STATE_DONE;
            return (FmxPollI64){ .tag = FMX_POLL_READY_OK, .value = final_val, .err = 0 };
        }

    case TR_STATE_DONE:
    case TR_STATE_CANCELLED:
    default:
        return (FmxPollI64){ .tag = FMX_POLL_READY_ERR, .value = 0, .err = -99 };
    }
}

int main(void) {
    /* Scenario A: Normal completion + mid-flight memcpy relocation (proves no Pin needed) */
    {
        EventLog log = { .codes = {0}, .len = 0 };
        FmxContext cx = {
            .step1_ready_on_poll = 2, .step1_err = 0,
            .step2_ready_on_poll = 4, .step2_err = 0,
            .poll_count = 0,
        };
        FmxTransferFuture fut_a = fmx_transfer_init(5, &log);
        assert(fmx_transfer_poll(&fut_a, &cx).tag == FMX_POLL_PENDING); /* poll 1: AWAIT_1 */
        assert(fmx_transfer_poll(&fut_a, &cx).tag == FMX_POLL_PENDING); /* poll 2: AWAIT_1->AWAIT_2 */

        /* Relocate suspended future by value to a new stack slot and poison old slot */
        FmxTransferFuture fut_relocated = {0};
        memcpy(&fut_relocated, &fut_a, sizeof(FmxTransferFuture));
        memset(&fut_a, 0xA5, sizeof(FmxTransferFuture));

        assert(fmx_transfer_poll(&fut_relocated, &cx).tag == FMX_POLL_PENDING); /* poll 3 */
        FmxPollI64 done = fmx_transfer_poll(&fut_relocated, &cx);               /* poll 4 */
        assert(done.tag == FMX_POLL_READY_OK);
        assert(done.value == 210);
        /* Only owned buf (30) and defer (10) ran; errdefer (40, 20) skipped */
        assert(log.len == 2);
        assert(log.codes[0] == 30);
        assert(log.codes[1] == 10);
        /* Cancel after DONE is a no-op */
        fmx_transfer_cancel(&fut_relocated);
        assert(log.len == 2);
    }

    /* Scenario B: Error exit at AWAIT_2 triggers full LIFO errdefer + defer + Drop */
    {
        EventLog log = { .codes = {0}, .len = 0 };
        FmxContext cx = {
            .step1_ready_on_poll = 1, .step1_err = 0,
            .step2_ready_on_poll = 2, .step2_err = 55,
            .poll_count = 0,
        };
        FmxTransferFuture fut = fmx_transfer_init(10, &log);
        assert(fmx_transfer_poll(&fut, &cx).tag == FMX_POLL_PENDING);
        FmxPollI64 err_res = fmx_transfer_poll(&fut, &cx);
        assert(err_res.tag == FMX_POLL_READY_ERR);
        assert(err_res.err == 55);
        assert(log.len == 4);
        assert(log.codes[0] == 40);
        assert(log.codes[1] == 30);
        assert(log.codes[2] == 20);
        assert(log.codes[3] == 10);
    }

    /* Scenario C: Mid-flight cancellation at AWAIT_1 unwinds only registered cleanups */
    {
        EventLog log = { .codes = {0}, .len = 0 };
        FmxContext cx = {
            .step1_ready_on_poll = 5, .step1_err = 0,
            .step2_ready_on_poll = 6, .step2_err = 0,
            .poll_count = 0,
        };
        FmxTransferFuture fut = fmx_transfer_init(1, &log);
        assert(fmx_transfer_poll(&fut, &cx).tag == FMX_POLL_PENDING);
        fmx_transfer_cancel(&fut);
        fmx_transfer_cancel(&fut); /* idempotent double-cancel */
        assert(fut.state == TR_STATE_CANCELLED);
        assert(log.len == 2);
        assert(log.codes[0] == 20);
        assert(log.codes[1] == 10);
    }

    /* Scenario D: Mid-flight cancellation at AWAIT_2 frees owned buf + all LIFO errdefers */
    {
        EventLog log = { .codes = {0}, .len = 0 };
        FmxContext cx = {
            .step1_ready_on_poll = 1, .step1_err = 0,
            .step2_ready_on_poll = 5, .step2_err = 0,
            .poll_count = 0,
        };
        FmxTransferFuture fut = fmx_transfer_init(2, &log);
        assert(fmx_transfer_poll(&fut, &cx).tag == FMX_POLL_PENDING);
        assert(fut.state == TR_STATE_AWAIT_2);
        fmx_transfer_cancel(&fut);
        fmx_transfer_cancel(&fut);
        assert(log.len == 4);
        assert(log.codes[0] == 40);
        assert(log.codes[1] == 30);
        assert(log.codes[2] == 20);
        assert(log.codes[3] == 10);
    }

    puts("async_state_machine_ok");
    return 0;
}
"""
        res = self._compile_and_run_c23("rfc98_async_state_machine", c_src)
        self.assertIn("async_state_machine_ok", res.stdout)

    def test_rfc_document_covers_required_sections_and_invariants(self) -> None:
        self.assertTrue(RFC_DOC.is_file(), f"Missing RFC document: {RFC_DOC}")
        text = RFC_DOC.read_text(encoding="utf-8")
        for marker in (
            "## 简体中文摘要",
            "## English Executive Summary",
            "FmxPwtHeader",
            "dyn Interface",
            "sink fn",
            "@max_future_bytes(N)",
            "NoAwait",
            "No-Self-Referential Future Rule",
            "errdefer",
            "using(Spawn)",
        ):
            self.assertIn(marker, text, f"RFC missing required marker: {marker}")


if __name__ == "__main__":
    unittest.main()
