#ifndef FERMIX_STD_H
#define FERMIX_STD_H

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 199901L
#include <stdbool.h>
#elif !defined(__cplusplus) && !defined(bool)
typedef unsigned char fmx_bool;
#define bool fmx_bool
#define true 1
#define false 0
#endif
#include <stddef.h>
#include <stdint.h>
#include "fermix_abi.h"

#if (defined(FMX_FREESTANDING) && FMX_FREESTANDING) || (defined(__STDC_HOSTED__) && __STDC_HOSTED__ == 0)
#define FMX_STD_IS_FREESTANDING 1
#else
#define FMX_STD_IS_FREESTANDING 0
#endif

/* Portable C99/C11/C17/C23 and MSVC shims for C11/C23-only syntax. */
#define FERMIX_STATIC_ASSERT_CAT2_(a, b) a##b
#define FERMIX_STATIC_ASSERT_CAT_(a, b) FERMIX_STATIC_ASSERT_CAT2_(a, b)
#if defined(__cplusplus)
#define FERMIX_NORETURN [[noreturn]]
#define FERMIX_CONSTEXPR constexpr
#define FERMIX_NULLPTR nullptr
#define FERMIX_STATIC_ASSERT(cond, msg) static_assert(cond, msg)
#elif defined(__STDC_VERSION__) && __STDC_VERSION__ >= 202311L
#define FERMIX_NORETURN [[noreturn]]
#if defined(__clang__)
/* Clang exposes C23 mode before implementing the constexpr keyword. */
#define FERMIX_CONSTEXPR const
#else
#define FERMIX_CONSTEXPR constexpr
#endif
#define FERMIX_NULLPTR nullptr
#define FERMIX_STATIC_ASSERT(cond, msg) static_assert(cond, msg)
#elif defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
#define FERMIX_NORETURN _Noreturn
#define FERMIX_CONSTEXPR const
#define FERMIX_NULLPTR NULL
#define FERMIX_STATIC_ASSERT(cond, msg) _Static_assert(cond, msg)
#elif defined(_MSC_VER)
#define FERMIX_NORETURN __declspec(noreturn)
#define FERMIX_CONSTEXPR const
#define FERMIX_NULLPTR NULL
#define FERMIX_STATIC_ASSERT(cond, msg) \
    typedef char FERMIX_STATIC_ASSERT_CAT_(fermix_static_assert_, __LINE__)[(cond) ? 1 : -1]
#elif defined(__GNUC__) || defined(__clang__)
#define FERMIX_NORETURN __attribute__((noreturn))
#define FERMIX_CONSTEXPR const
#define FERMIX_NULLPTR NULL
#define FERMIX_STATIC_ASSERT(cond, msg) \
    typedef char FERMIX_STATIC_ASSERT_CAT_(fermix_static_assert_, __LINE__)[(cond) ? 1 : -1]
#else
#define FERMIX_NORETURN
#define FERMIX_CONSTEXPR const
#define FERMIX_NULLPTR NULL
#define FERMIX_STATIC_ASSERT(cond, msg) \
    typedef char FERMIX_STATIC_ASSERT_CAT_(fermix_static_assert_, __LINE__)[(cond) ? 1 : -1]
#endif

#ifndef FMX_NORETURN
#define FMX_NORETURN FERMIX_NORETURN
#endif

#ifndef FMX_TRAP_OOB
#define FMX_TRAP_OOB 1
#endif
#ifndef FMX_TRAP_CONTRACT
#define FMX_TRAP_CONTRACT 2
#endif
#ifndef FMX_TRAP_UNREACHABLE
#define FMX_TRAP_UNREACHABLE 3
#endif
#ifndef FMX_TRAP_AUDIT
#define FMX_TRAP_AUDIT 4
#endif
#ifndef FMX_TRAP_ARITH
#define FMX_TRAP_ARITH 5
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* =========================================================================
 * Trap / Runtime Diagnostics
 * ========================================================================= */

/*
 * Unified Fermix trap contract:
 *   - Freestanding/library/hook builds delegate unrecoverable faults to
 *     `FMX_NORETURN void fermix_trap_code(uint32_t code);` with zero hosted
 *     libc dependencies (`<stdio.h>`, `<stdlib.h>`, `<pthread.h>`, etc.).
 *   - Hosted builds provide `fermix_trap(const char *msg)` for diagnostic
 *     messages before aborting.
 *   - Legacy `fmx_trap_handler` hooks are deprecated compatibility shims.
 */
#ifndef FMX_TRAP_DECLARED
#define FMX_TRAP_DECLARED
FMX_NORETURN void fermix_trap_code(uint32_t code);
#endif
FERMIX_NORETURN void fermix_trap(const char *msg);

/* =========================================================================
 * Dynamic Vectors: FermixVecI64 & FermixVecF64
 * ========================================================================= */

typedef struct FermixVecI64 {
    int64_t *data;
    size_t len;
    size_t cap;
} FermixVecI64;

FermixVecI64 fermix_vec_i64_new(void);
FermixVecI64 fermix_vec_i64_with_capacity(size_t cap);
void fermix_vec_i64_push(FermixVecI64 *v, int64_t value);
int64_t fermix_vec_i64_pop(FermixVecI64 *v);
int64_t fermix_vec_i64_get(const FermixVecI64 *v, size_t index);
void fermix_vec_i64_set(FermixVecI64 *v, size_t index, int64_t value);
size_t fermix_vec_i64_len(const FermixVecI64 *v);
size_t fermix_vec_i64_cap(const FermixVecI64 *v);
void fermix_vec_i64_free(FermixVecI64 *v);

typedef struct FermixVecF64 {
    double *data;
    size_t len;
    size_t cap;
} FermixVecF64;

FermixVecF64 fermix_vec_f64_new(void);
FermixVecF64 fermix_vec_f64_with_capacity(size_t cap);
void fermix_vec_f64_push(FermixVecF64 *v, double value);
double fermix_vec_f64_pop(FermixVecF64 *v);
double fermix_vec_f64_get(const FermixVecF64 *v, size_t index);
void fermix_vec_f64_set(FermixVecF64 *v, size_t index, double value);
size_t fermix_vec_f64_len(const FermixVecF64 *v);
size_t fermix_vec_f64_cap(const FermixVecF64 *v);
void fermix_vec_f64_free(FermixVecF64 *v);

/* =========================================================================
 * UTF-8 Owned String: FermixStr
 * ========================================================================= */

typedef struct FermixStr {
    char *data;
    size_t len;
    size_t cap;
} FermixStr;

FermixStr fermix_str_new(void);
FermixStr fermix_str_from_cstr(const char *s);
size_t fermix_str_len(const FermixStr *s);
void fermix_str_push_cstr(FermixStr *s, const char *suffix);
void fermix_str_push_bytes(FermixStr *s, const uint8_t *data, size_t len);
void fermix_str_push_char(FermixStr *s, uint8_t ch);
void fermix_str_push_i64(FermixStr *s, int64_t val);
void fermix_str_push_u64(FermixStr *s, uint64_t val);
void fermix_str_push_f64(FermixStr *s, double val);
void fermix_str_push_f64_fixed(FermixStr *s, double val, uint32_t precision);
void fermix_str_push_bool(FermixStr *s, bool val);
void fermix_str_clear(FermixStr *s);
bool fermix_str_eq(const FermixStr *a, const FermixStr *b);
bool fermix_str_contains(const FermixStr *haystack, const char *needle);
const char *fermix_str_as_cstr(const FermixStr *s);
void fermix_str_free(FermixStr *s);

/* =========================================================================
 * Open-Addressing Hash Map: FermixHashMapI64 (i64 -> i64)
 * ========================================================================= */

typedef struct FermixHashMapI64Entry {
    int64_t key;
    int64_t value;
    uint8_t state;
} FermixHashMapI64Entry;

typedef struct FermixHashMapI64 {
    FermixHashMapI64Entry *entries;
    size_t len;
    size_t tombstones;
    size_t cap;
} FermixHashMapI64;

FermixHashMapI64 fermix_hashmap_i64_new(void);
bool fermix_hashmap_i64_insert(FermixHashMapI64 *m, int64_t key, int64_t value);
bool fermix_hashmap_i64_get(const FermixHashMapI64 *m, int64_t key, int64_t *out_value);
bool fermix_hashmap_i64_remove(FermixHashMapI64 *m, int64_t key);
size_t fermix_hashmap_i64_len(const FermixHashMapI64 *m);
size_t fermix_hashmap_i64_cap(const FermixHashMapI64 *m);
void fermix_hashmap_i64_free(FermixHashMapI64 *m);

/* =========================================================================
 * Generational Arena with Compaction: FermixArena & FermixHandle
 * ========================================================================= */

typedef struct FermixHandle {
    uint32_t index;
    uint32_t gen;
} FermixHandle;

/* gen == 0 is invalid; odd gen = occupied/active, even gen (>= 2) = free. */
typedef struct FermixArenaSlot {
#if (defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L) || defined(__cplusplus)
    union {
        int64_t value;
        uint32_t next_free;
    };
#else
    union {
        int64_t value;
        uint32_t next_free;
    } fmx_data;
#endif
    uint32_t gen;
} FermixArenaSlot;

FERMIX_STATIC_ASSERT(sizeof(FermixArenaSlot) == 16, "FermixArenaSlot must be 16 bytes");

typedef struct FermixArena {
    FermixArenaSlot *slots;
    size_t len;
    size_t cap;
    size_t live_count;
    uint32_t free_head;
    uint32_t max_gen;
} FermixArena;

typedef struct FermixHandleRemap {
    FermixHandle old_handle;
    FermixHandle new_handle;
} FermixHandleRemap;

typedef struct FermixArenaCompaction {
    FermixHandleRemap *remaps;
    size_t count;
    size_t old_capacity;
    size_t new_capacity;
    size_t reclaimed_slots;
} FermixArenaCompaction;

FermixArena fermix_arena_new(void);
FermixHandle fermix_arena_alloc(FermixArena *a, int64_t value);
bool fermix_arena_get(const FermixArena *a, FermixHandle h, int64_t *out_value);
bool fermix_arena_set(FermixArena *a, FermixHandle h, int64_t value);
bool fermix_arena_remove(FermixArena *a, FermixHandle h);
size_t fermix_arena_live_count(const FermixArena *a);
size_t fermix_arena_capacity(const FermixArena *a);
FermixArenaCompaction fermix_arena_compact(FermixArena *a);
void fermix_arena_compaction_free(FermixArenaCompaction *c);
void fermix_arena_free(FermixArena *a);

/* =========================================================================
 * Zero-Fill-Free Byte Buffer: FermixUninitBuf
 * ========================================================================= */

typedef struct FermixUninitBuf {
    uint8_t *data;
    size_t len_init;
    size_t cap;
} FermixUninitBuf;

FermixUninitBuf fermix_uninit_buf_alloc_uninit(size_t cap);
bool fermix_uninit_buf_write_slice(FermixUninitBuf *b, const uint8_t *src, size_t len);
size_t fermix_uninit_buf_len_init(const FermixUninitBuf *b);
size_t fermix_uninit_buf_cap(const FermixUninitBuf *b);
uint8_t fermix_uninit_buf_read_byte(const FermixUninitBuf *b, size_t index);
void fermix_uninit_buf_reset(FermixUninitBuf *b);
void fermix_uninit_buf_free(FermixUninitBuf *b);

/* =========================================================================
 * Minimal IO & OS Primitives (using (IO))
 * ========================================================================= */

bool fermix_io_write_file(const char *path, const char *data, size_t len);
FermixStr fermix_io_read_file(const char *path, bool *out_ok);
void fermix_io_println_str(const FermixStr *s);
void fermix_io_println_i64(int64_t value);
void fermix_io_println_f64(double value);
bool fermix_io_write_stdout(const char *data, size_t len);
bool fermix_io_flush_stdout(void);
bool fermix_io_write_stderr(const char *data, size_t len);
bool fermix_io_flush_stderr(void);
int32_t fermix_io_append_file(const char *path, const char *data, size_t len);

typedef struct FermixFile {
    void *handle;
} FermixFile;

FermixFile fermix_io_file_open_write(const char *path, bool append, int32_t *out_err);
FermixFile fermix_io_file_open_read(const char *path, int32_t *out_err);
int32_t fermix_io_file_write(FermixFile *f, const char *data, size_t len);
FermixStr fermix_io_file_read_line(FermixFile *f, int32_t *out_err, bool *out_eof);
FermixStr fermix_io_read_stdin_line(bool *out_eof);
int32_t fermix_io_file_flush(FermixFile *f);
int32_t fermix_io_file_close(FermixFile *f);

uint64_t fermix_os_time_ns(void);
FermixStr fermix_os_env_get(const char *name, bool *out_found);
FERMIX_NORETURN void fermix_os_exit(int32_t code);
bool fermix_os_file_exists(const char *path);
bool fermix_os_remove_file(const char *path);
bool fermix_os_mkdir(const char *path);
FermixStr fermix_os_cwd(bool *out_ok);
void fermix_os_sleep_ms(uint64_t ms);

/* =========================================================================
 * CLI Args & Subprocess Execution (Stage-1 Self-Hosting)
 * ========================================================================= */

void fermix_os_init_args(int argc, char **argv);
int64_t fermix_os_argc(void);
const char *fermix_os_argv(int64_t idx);
int32_t fermix_os_exec(const char *cmd);
const char *fermix_os_getenv(const char *name);

/* =========================================================================
 * Integer-Handle Byte-String Pool & Handle File I/O
 * ========================================================================= */

int64_t fmx_str_new(void);
int64_t fmx_str_from_cstr(const char *s);
int64_t fmx_str_len(int64_t h);
int64_t fmx_str_byte_at(int64_t h, int64_t idx);
void fmx_str_push_byte(int64_t h, int64_t byte_val);
void fmx_str_push_cstr(int64_t h, const char *s);
void fmx_str_push_i64(int64_t h, int64_t val);
void fmx_str_push_handle(int64_t dst_h, int64_t src_h);
int64_t fmx_str_eq_cstr(int64_t h, const char *s);
int64_t fmx_str_eq(int64_t a, int64_t b);
int64_t fmx_str_slice(int64_t h, int64_t start, int64_t end);
int64_t fmx_str_slice_eq_cstr(int64_t h, int64_t off, int64_t len, const char *kw);
/* Borrowed pointer into the runtime string-pool slot for `h`.
 *
 * Lifetime contract (single-owner borrow): the returned pointer is owned by the
 * string handle and is valid only while that handle remains unchanged and live.
 * Any operation that mutates or releases the same handle (`fmx_str_push_*`,
 * `fmx_str_push_handle`, `fmx_str_clear`, `fmx_str_free`) may reallocate or free
 * the backing buffer and immediately invalidate the pointer. Do not retain the
 * pointer across calls or use it concurrently with another thread mutating or
 * freeing the same handle. Multithreaded C consumers must use
 * `fmx_str_copy_cstr` to copy a locked snapshot into caller-owned storage. */
const char *fmx_str_as_cstr(int64_t h);

/* Safely copy the byte string `h` into caller-owned `buf` while holding the
 * runtime string-pool lock, producing a NUL-terminated snapshot.
 *
 * - Returns the full string length in bytes (excluding the trailing NUL) on
 *   success, or -1 if `h` is invalid/freed or `buf == NULL` with `cap > 0`.
 * - When `cap > 0`, always writes a trailing NUL; if the string does not fit,
 *   copies the first `cap - 1` bytes (truncation), still returns full length.
 * - When `cap == 0`, writes nothing (`buf` may be NULL) and returns full length
 *   so callers can size a buffer before a second copy.
 * - On an invalid handle with `cap > 0`, writes an empty string when possible. */
int64_t fmx_str_copy_cstr(int64_t h, char *buf, size_t cap);
void fmx_str_free(int64_t h);

int64_t fmx_file_read(const char *path);
int64_t fmx_file_write(const char *path, int64_t str_h);

/* =========================================================================
 * Recursive AST Node Arena (4-Word Integer-Handle Node Pool)
 * ========================================================================= */

int64_t fmx_ast_new(void);
int64_t fmx_ast_push(int64_t arena_h, int64_t tag, int64_t a, int64_t b, int64_t c);
int64_t fmx_ast_len(int64_t arena_h);
int64_t fmx_ast_tag(int64_t arena_h, int64_t node_id);
int64_t fmx_ast_a(int64_t arena_h, int64_t node_id);
int64_t fmx_ast_b(int64_t arena_h, int64_t node_id);
int64_t fmx_ast_c(int64_t arena_h, int64_t node_id);
bool fmx_ast_get(int64_t arena_h, int64_t node_id, int64_t *out_tag, int64_t *out_a, int64_t *out_b, int64_t *out_c);
void fmx_ast_free(int64_t arena_h);

/* =========================================================================
 * ADR-12 Concurrency Primitives: AtomicI64, MutexI64, ChannelI64, OS Threads
 * ========================================================================= */

int64_t fmx_atomic_new(int64_t init);
int64_t fmx_atomic_load(int64_t h);
void fmx_atomic_store(int64_t h, int64_t val);
int64_t fmx_atomic_fetch_add(int64_t h, int64_t delta);
int64_t fmx_atomic_fetch_sub(int64_t h, int64_t delta);
int64_t fmx_atomic_cas(int64_t h, int64_t expected, int64_t desired);
void fmx_atomic_free(int64_t h);

int64_t fmx_mutex_new(int64_t init);
int64_t fmx_mutex_lock_get(int64_t h);
void fmx_mutex_set_unlock(int64_t h, int64_t val);
int64_t fmx_mutex_with_add(int64_t h, int64_t delta);
void fmx_mutex_free(int64_t h);

int64_t fmx_chan_new(int64_t capacity);
int64_t fmx_chan_send(int64_t h, int64_t val);
int64_t fmx_chan_recv(int64_t h);
/* Receives the next value into *out_val (returning 1, including for payload 0),
 * or writes 0 and returns 0 when the channel is closed and empty. */
int64_t fmx_chan_recv_opt(int64_t h, int64_t *out_val);
void fmx_chan_close(int64_t h);
void fmx_chan_free(int64_t h);

int64_t fmx_thread_spawn_i64(void (*fn)(int64_t), int64_t arg);
int64_t fmx_thread_join(int64_t tid);

#ifdef __cplusplus
}
#endif

#endif /* FERMIX_STD_H */
