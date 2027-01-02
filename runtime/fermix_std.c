#ifndef _CRT_SECURE_NO_WARNINGS
#define _CRT_SECURE_NO_WARNINGS 1
#endif
#define _POSIX_C_SOURCE 200809L

#include "fermix_std.h"

#if FMX_STD_IS_FREESTANDING
/* Freestanding runtime slice: zero hosted libc headers (<stdio.h>, <stdlib.h>,
 * <stdatomic.h>, <pthread.h>, etc.). All traps delegate directly to the
 * unified `fermix_trap_code(uint32_t code)` C ABI hook supplied by the embedder. */
FERMIX_NORETURN void fermix_trap(const char *msg) {
    (void)msg;
    fermix_trap_code((uint32_t)FMX_TRAP_CONTRACT);
    for (;;) {
    }
}
#else

#include <inttypes.h>
#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L && !defined(__STDC_NO_ATOMICS__)
#define FMX_HAVE_C11_ATOMICS 1
#include <stdatomic.h>
#else
#define FMX_HAVE_C11_ATOMICS 0
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#if defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#else
#include <pthread.h>
#endif

/* =========================================================================
 * Internal Helpers
 * ========================================================================= */

static FERMIX_CONSTEXPR uint32_t FERMIX_FREE_NONE = UINT32_MAX;
static FERMIX_CONSTEXPR uint8_t FERMIX_SLOT_EMPTY = 0;
static FERMIX_CONSTEXPR uint8_t FERMIX_SLOT_OCCUPIED = 1;
static FERMIX_CONSTEXPR uint8_t FERMIX_SLOT_TOMBSTONE = 2;

FERMIX_NORETURN void fermix_trap(const char *msg) {
    (void)fprintf(stderr, "fermix runtime trap: %s\n", msg != FERMIX_NULLPTR ? msg : "unknown error");
    abort();
}

static size_t fermix_checked_mul(size_t a, size_t b, const char *msg) {
    if (a != 0 && b > SIZE_MAX / a) {
        fermix_trap(msg);
    }
    return a * b;
}

/* Global handle-pool lock shared by `g_fmx_str_pool` and `g_fmx_ast_pool`.
 * All pool slot lookups and mutations must happen while holding this lock so
 * concurrent `fermix_xrealloc` growth cannot invalidate live slot pointers.
 *
 * `g_fmx_multithreaded` is strictly monotonic: it is flipped to `true` with
 * release semantics immediately before the first thread is spawned and is
 * never cleared.  Standalone executables compiled with `FMX_SINGLE_THREADED`
 * can therefore skip locking until a thread is actually spawned.  Library
 * profile builds (`--profile=library`) MUST NOT define `FMX_SINGLE_THREADED`:
 * a C/Rust host may create threads directly without going through Fermix spawn
 * primitives, so library builds always take the lock. */
#if FMX_HAVE_C11_ATOMICS
static _Atomic bool g_fmx_multithreaded = false;

static void fmx_mark_multithreaded(void) {
    atomic_store_explicit(&g_fmx_multithreaded, true, memory_order_release);
}

static int fmx_pool_locking_enabled(void) {
#if defined(FMX_SINGLE_THREADED)
    return atomic_load_explicit(&g_fmx_multithreaded, memory_order_acquire) ? 1 : 0;
#else
    return 1;
#endif
}
#elif defined(__GNUC__) || defined(__clang__)
static bool g_fmx_multithreaded = false;

static void fmx_mark_multithreaded(void) {
    __atomic_store_n(&g_fmx_multithreaded, true, __ATOMIC_RELEASE);
}

static int fmx_pool_locking_enabled(void) {
#if defined(FMX_SINGLE_THREADED)
    return __atomic_load_n(&g_fmx_multithreaded, __ATOMIC_ACQUIRE) ? 1 : 0;
#else
    return 1;
#endif
}
#elif defined(_MSC_VER)
static volatile long g_fmx_multithreaded = 0;

static void fmx_mark_multithreaded(void) {
    InterlockedExchange(&g_fmx_multithreaded, 1L);
}

static int fmx_pool_locking_enabled(void) {
#if defined(FMX_SINGLE_THREADED)
    return InterlockedCompareExchange(&g_fmx_multithreaded, 0L, 0L) != 0L ? 1 : 0;
#else
    return 1;
#endif
}
#else
static volatile int g_fmx_multithreaded = 0;

static void fmx_mark_multithreaded(void) {
    g_fmx_multithreaded = 1;
}

static int fmx_pool_locking_enabled(void) {
    return 1;
}
#endif

#if defined(_WIN32)
static SRWLOCK g_fmx_pool_lock = SRWLOCK_INIT;
static int fmx_pool_lock(void) {
    if (!fmx_pool_locking_enabled()) {
        return 0;
    }
    AcquireSRWLockExclusive(&g_fmx_pool_lock);
    return 1;
}
static void fmx_pool_unlock(int locked) {
    if (locked) {
        ReleaseSRWLockExclusive(&g_fmx_pool_lock);
    }
}
#else
static pthread_mutex_t g_fmx_pool_lock = PTHREAD_MUTEX_INITIALIZER;
static int fmx_pool_lock(void) {
    if (!fmx_pool_locking_enabled()) {
        return 0;
    }
    if (pthread_mutex_lock(&g_fmx_pool_lock) != 0) {
        fermix_trap("FmxPool pthread_mutex_lock failed");
    }
    return 1;
}
static void fmx_pool_unlock(int locked) {
    if (!locked) {
        return;
    }
    if (pthread_mutex_unlock(&g_fmx_pool_lock) != 0) {
        fermix_trap("FmxPool pthread_mutex_unlock failed");
    }
}
#endif

static void *fermix_xmalloc(size_t bytes) {
    if (bytes == 0) {
        return FERMIX_NULLPTR;
    }
    void *ptr = malloc(bytes);
    if (ptr == FERMIX_NULLPTR) {
        fermix_trap("out of memory in malloc");
    }
    return ptr;
}

static void *fermix_xrealloc(void *ptr, size_t bytes) {
    if (bytes == 0) {
        free(ptr);
        return FERMIX_NULLPTR;
    }
    void *next = realloc(ptr, bytes);
    if (next == FERMIX_NULLPTR) {
        fermix_trap("out of memory in realloc");
    }
    return next;
}

static uint64_t fermix_hash_i64(int64_t key) {
    uint64_t x = (uint64_t)key;
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30U)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27U)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31U);
}

/* =========================================================================
 * FermixVecI64
 * ========================================================================= */

FermixVecI64 fermix_vec_i64_new(void) {
    return (FermixVecI64){ .data = FERMIX_NULLPTR, .len = 0, .cap = 0 };
}

FermixVecI64 fermix_vec_i64_with_capacity(size_t cap) {
    if (cap == 0) {
        return fermix_vec_i64_new();
    }
    size_t bytes = fermix_checked_mul(cap, sizeof(int64_t), "FermixVecI64 capacity overflow");
    int64_t *data = (int64_t *)fermix_xmalloc(bytes);
    return (FermixVecI64){ .data = data, .len = 0, .cap = cap };
}

static void fermix_vec_i64_grow(FermixVecI64 *v) {
    size_t next_cap = (v->cap == 0) ? 8 : fermix_checked_mul(v->cap, 2, "FermixVecI64 growth overflow");
    size_t bytes = fermix_checked_mul(next_cap, sizeof(int64_t), "FermixVecI64 byte overflow");
    v->data = (int64_t *)fermix_xrealloc(v->data, bytes);
    v->cap = next_cap;
}

void fermix_vec_i64_push(FermixVecI64 *v, int64_t value) {
    if (v == FERMIX_NULLPTR) {
        fermix_trap("null FermixVecI64 pointer");
    }
    if (v->len == v->cap) {
        fermix_vec_i64_grow(v);
    }
    v->data[v->len++] = value;
}

int64_t fermix_vec_i64_pop(FermixVecI64 *v) {
    if (v == FERMIX_NULLPTR || v->len == 0) {
        fermix_trap("FermixVecI64 pop on empty vector");
    }
    return v->data[--v->len];
}

int64_t fermix_vec_i64_get(const FermixVecI64 *v, size_t index) {
    if (v == FERMIX_NULLPTR || index >= v->len) {
        fermix_trap("FermixVecI64 index out of bounds");
    }
    return v->data[index];
}

void fermix_vec_i64_set(FermixVecI64 *v, size_t index, int64_t value) {
    if (v == FERMIX_NULLPTR || index >= v->len) {
        fermix_trap("FermixVecI64 index out of bounds");
    }
    v->data[index] = value;
}

size_t fermix_vec_i64_len(const FermixVecI64 *v) {
    return (v != FERMIX_NULLPTR) ? v->len : 0;
}

size_t fermix_vec_i64_cap(const FermixVecI64 *v) {
    return (v != FERMIX_NULLPTR) ? v->cap : 0;
}

void fermix_vec_i64_free(FermixVecI64 *v) {
    if (v == FERMIX_NULLPTR) {
        return;
    }
    free(v->data);
    v->data = FERMIX_NULLPTR;
    v->len = 0;
    v->cap = 0;
}

/* =========================================================================
 * FermixVecF64
 * ========================================================================= */

FermixVecF64 fermix_vec_f64_new(void) {
    return (FermixVecF64){ .data = FERMIX_NULLPTR, .len = 0, .cap = 0 };
}

FermixVecF64 fermix_vec_f64_with_capacity(size_t cap) {
    if (cap == 0) {
        return fermix_vec_f64_new();
    }
    size_t bytes = fermix_checked_mul(cap, sizeof(double), "FermixVecF64 capacity overflow");
    double *data = (double *)fermix_xmalloc(bytes);
    return (FermixVecF64){ .data = data, .len = 0, .cap = cap };
}

static void fermix_vec_f64_grow(FermixVecF64 *v) {
    size_t next_cap = (v->cap == 0) ? 8 : fermix_checked_mul(v->cap, 2, "FermixVecF64 growth overflow");
    size_t bytes = fermix_checked_mul(next_cap, sizeof(double), "FermixVecF64 byte overflow");
    v->data = (double *)fermix_xrealloc(v->data, bytes);
    v->cap = next_cap;
}

void fermix_vec_f64_push(FermixVecF64 *v, double value) {
    if (v == FERMIX_NULLPTR) {
        fermix_trap("null FermixVecF64 pointer");
    }
    if (v->len == v->cap) {
        fermix_vec_f64_grow(v);
    }
    v->data[v->len++] = value;
}

double fermix_vec_f64_pop(FermixVecF64 *v) {
    if (v == FERMIX_NULLPTR || v->len == 0) {
        fermix_trap("FermixVecF64 pop on empty vector");
    }
    return v->data[--v->len];
}

double fermix_vec_f64_get(const FermixVecF64 *v, size_t index) {
    if (v == FERMIX_NULLPTR || index >= v->len) {
        fermix_trap("FermixVecF64 index out of bounds");
    }
    return v->data[index];
}

void fermix_vec_f64_set(FermixVecF64 *v, size_t index, double value) {
    if (v == FERMIX_NULLPTR || index >= v->len) {
        fermix_trap("FermixVecF64 index out of bounds");
    }
    v->data[index] = value;
}

size_t fermix_vec_f64_len(const FermixVecF64 *v) {
    return (v != FERMIX_NULLPTR) ? v->len : 0;
}

size_t fermix_vec_f64_cap(const FermixVecF64 *v) {
    return (v != FERMIX_NULLPTR) ? v->cap : 0;
}

void fermix_vec_f64_free(FermixVecF64 *v) {
    if (v == FERMIX_NULLPTR) {
        return;
    }
    free(v->data);
    v->data = FERMIX_NULLPTR;
    v->len = 0;
    v->cap = 0;
}

/* =========================================================================
 * FermixStr (UTF-8 Owned String)
 * ========================================================================= */

FermixStr fermix_str_new(void) {
    return (FermixStr){ .data = FERMIX_NULLPTR, .len = 0, .cap = 0 };
}

static void fermix_str_reserve(FermixStr *s, size_t additional) {
    if (s->len >= SIZE_MAX || additional > SIZE_MAX - s->len - 1) {
        fermix_trap("FermixStr length overflow");
    }
    size_t needed = s->len + additional + 1;
    if (needed <= s->cap) {
        return;
    }
    size_t next_cap = (s->cap == 0) ? 16 : s->cap;
    while (next_cap < needed) {
        next_cap = fermix_checked_mul(next_cap, 2, "FermixStr capacity overflow");
    }
    s->data = (char *)fermix_xrealloc(s->data, next_cap);
    s->cap = next_cap;
}

FermixStr fermix_str_from_cstr(const char *src) {
    FermixStr s = fermix_str_new();
    if (src == FERMIX_NULLPTR) {
        return s;
    }
    size_t n = strlen(src);
    fermix_str_reserve(&s, n);
    if (n > 0) {
        memcpy(s.data, src, n);
    }
    s.data[n] = '\0';
    s.len = n;
    return s;
}

size_t fermix_str_len(const FermixStr *s) {
    return (s != FERMIX_NULLPTR) ? s->len : 0;
}

void fermix_str_push_cstr(FermixStr *s, const char *suffix) {
    if (s == FERMIX_NULLPTR) {
        fermix_trap("null FermixStr pointer");
    }
    if (suffix == FERMIX_NULLPTR) {
        return;
    }
    size_t n = strlen(suffix);
    if (n == 0) {
        if (s->data == FERMIX_NULLPTR) {
            fermix_str_reserve(s, 0);
            s->data[0] = '\0';
        }
        return;
    }
    int aliased = 0;
    size_t alias_off = 0;
    if (s->data != FERMIX_NULLPTR) {
        uintptr_t base = (uintptr_t)s->data;
        uintptr_t src = (uintptr_t)suffix;
        if (src >= base && (size_t)(src - base) < s->cap) {
            aliased = 1;
            alias_off = (size_t)(src - base);
        }
    }
    fermix_str_reserve(s, n);
    if (aliased) {
        suffix = s->data + alias_off;
        memmove(s->data + s->len, suffix, n);
    } else {
        memcpy(s->data + s->len, suffix, n);
    }
    s->len += n;
    s->data[s->len] = '\0';
}

void fermix_str_push_i64(FermixStr *s, int64_t val) {
    if (s == FERMIX_NULLPTR) {
        fermix_trap("null FermixStr pointer");
    }
    char buf[32];
    int n = snprintf(buf, sizeof(buf), "%" PRId64, val);
    if (n <= 0) {
        return;
    }
    size_t count = (size_t)n;
    if (count >= sizeof(buf)) {
        count = sizeof(buf) - 1;
    }
    fermix_str_reserve(s, count);
    memcpy(s->data + s->len, buf, count);
    s->len += count;
    s->data[s->len] = '\0';
}

void fermix_str_push_bytes(FermixStr *s, const uint8_t *data, size_t len) {
    if (s == FERMIX_NULLPTR) {
        fermix_trap("null FermixStr pointer");
    }
    if (len == 0) {
        if (s->data == FERMIX_NULLPTR) {
            fermix_str_reserve(s, 0);
            s->data[0] = '\0';
        }
        return;
    }
    if (data == FERMIX_NULLPTR) {
        fermix_trap("null byte slice pointer");
    }
    int aliased = 0;
    size_t alias_off = 0;
    if (s->data != FERMIX_NULLPTR) {
        uintptr_t base = (uintptr_t)s->data;
        uintptr_t src = (uintptr_t)data;
        if (src >= base && (size_t)(src - base) < s->cap) {
            aliased = 1;
            alias_off = (size_t)(src - base);
        }
    }
    fermix_str_reserve(s, len);
    if (aliased) {
        data = (const uint8_t *)(s->data + alias_off);
        memmove(s->data + s->len, data, len);
    } else {
        memcpy(s->data + s->len, data, len);
    }
    s->len += len;
    s->data[s->len] = '\0';
}

void fermix_str_push_char(FermixStr *s, uint8_t ch) {
    if (s == FERMIX_NULLPTR) {
        fermix_trap("null FermixStr pointer");
    }
    fermix_str_reserve(s, 1);
    s->data[s->len] = (char)ch;
    s->len += 1;
    s->data[s->len] = '\0';
}

void fermix_str_push_u64(FermixStr *s, uint64_t val) {
    if (s == FERMIX_NULLPTR) {
        fermix_trap("null FermixStr pointer");
    }
    char buf[32];
    int n = snprintf(buf, sizeof(buf), "%" PRIu64, val);
    if (n <= 0) {
        return;
    }
    size_t count = (size_t)n;
    if (count >= sizeof(buf)) {
        count = sizeof(buf) - 1;
    }
    fermix_str_reserve(s, count);
    memcpy(s->data + s->len, buf, count);
    s->len += count;
    s->data[s->len] = '\0';
}

void fermix_str_push_f64(FermixStr *s, double val) {
    if (s == FERMIX_NULLPTR) {
        fermix_trap("null FermixStr pointer");
    }
    char buf[64];
    int n = snprintf(buf, sizeof(buf), "%.17g", val);
    if (n <= 0) {
        return;
    }
    size_t count = (size_t)n;
    if (count >= sizeof(buf)) {
        count = sizeof(buf) - 1;
    }
    fermix_str_reserve(s, count);
    memcpy(s->data + s->len, buf, count);
    s->len += count;
    s->data[s->len] = '\0';
}

void fermix_str_push_f64_fixed(FermixStr *s, double val, uint32_t precision) {
    if (s == FERMIX_NULLPTR) {
        fermix_trap("null FermixStr pointer");
    }
    int prec = (precision > 18U) ? 18 : (int)precision;
    char buf[96];
    int n = snprintf(buf, sizeof(buf), "%.*f", prec, val);
    if (n <= 0) {
        return;
    }
    size_t count = (size_t)n;
    if (count < sizeof(buf)) {
        fermix_str_reserve(s, count);
        memcpy(s->data + s->len, buf, count);
        s->len += count;
        s->data[s->len] = '\0';
        return;
    }
    /* Very large magnitude floats may exceed stack buffer; allocate exact size. */
    char *heap_buf = (char *)fermix_xmalloc(count + 1);
    int n2 = snprintf(heap_buf, count + 1, "%.*f", prec, val);
    if (n2 > 0) {
        size_t actual = (size_t)n2;
        if (actual > count) {
            actual = count;
        }
        fermix_str_reserve(s, actual);
        memcpy(s->data + s->len, heap_buf, actual);
        s->len += actual;
        s->data[s->len] = '\0';
    }
    free(heap_buf);
}

void fermix_str_push_bool(FermixStr *s, bool val) {
    fermix_str_push_cstr(s, val ? "true" : "false");
}

void fermix_str_clear(FermixStr *s) {
    if (s == FERMIX_NULLPTR) {
        return;
    }
    s->len = 0;
    if (s->data != FERMIX_NULLPTR) {
        s->data[0] = '\0';
    }
}

bool fermix_str_eq(const FermixStr *a, const FermixStr *b) {
    size_t len_a = (a != FERMIX_NULLPTR) ? a->len : 0;
    size_t len_b = (b != FERMIX_NULLPTR) ? b->len : 0;
    if (len_a != len_b) {
        return false;
    }
    if (len_a == 0) {
        return true;
    }
    return memcmp(a->data, b->data, len_a) == 0;
}

bool fermix_str_contains(const FermixStr *haystack, const char *needle) {
    if (needle == FERMIX_NULLPTR || needle[0] == '\0') {
        return true;
    }
    if (haystack == FERMIX_NULLPTR || haystack->data == FERMIX_NULLPTR) {
        return false;
    }
    size_t needle_len = strlen(needle);
    if (needle_len > haystack->len) {
        return false;
    }
    size_t limit = haystack->len - needle_len;
    for (size_t i = 0; i <= limit; ++i) {
        if (memcmp(haystack->data + i, needle, needle_len) == 0) {
            return true;
        }
    }
    return false;
}

const char *fermix_str_as_cstr(const FermixStr *s) {
    if (s == FERMIX_NULLPTR || s->data == FERMIX_NULLPTR) {
        return "";
    }
    return s->data;
}

void fermix_str_free(FermixStr *s) {
    if (s == FERMIX_NULLPTR) {
        return;
    }
    free(s->data);
    s->data = FERMIX_NULLPTR;
    s->len = 0;
    s->cap = 0;
}

/* =========================================================================
 * FermixHashMapI64 (Open Addressing with Linear Probing)
 * ========================================================================= */

FermixHashMapI64 fermix_hashmap_i64_new(void) {
    return (FermixHashMapI64){ .entries = FERMIX_NULLPTR, .len = 0, .tombstones = 0, .cap = 0 };
}

static void fermix_hashmap_i64_rehash(FermixHashMapI64 *m, size_t new_cap) {
    size_t bytes = fermix_checked_mul(new_cap, sizeof(FermixHashMapI64Entry), "FermixHashMapI64 overflow");
    FermixHashMapI64Entry *next = (FermixHashMapI64Entry *)fermix_xmalloc(bytes);
    for (size_t i = 0; i < new_cap; ++i) {
        next[i].key = 0;
        next[i].value = 0;
        next[i].state = FERMIX_SLOT_EMPTY;
    }

    size_t mask = new_cap - 1;
    for (size_t i = 0; i < m->cap; ++i) {
        if (m->entries[i].state != FERMIX_SLOT_OCCUPIED) {
            continue;
        }
        size_t idx = (size_t)(fermix_hash_i64(m->entries[i].key) & mask);
        while (next[idx].state == FERMIX_SLOT_OCCUPIED) {
            idx = (idx + 1) & mask;
        }
        next[idx] = m->entries[i];
    }

    free(m->entries);
    m->entries = next;
    m->cap = new_cap;
    m->tombstones = 0;
}

static bool fermix_hashmap_should_grow(size_t len, size_t tombstones, size_t cap) {
    if (cap == 0 || len > SIZE_MAX - tombstones) {
        return true;
    }
    size_t used = len + tombstones;
    size_t threshold = (cap / 10) * 7 + ((cap % 10) * 7 + 9) / 10;
    return used >= threshold - 1;
}

bool fermix_hashmap_i64_insert(FermixHashMapI64 *m, int64_t key, int64_t value) {
    if (m == FERMIX_NULLPTR) {
        fermix_trap("null FermixHashMapI64 pointer");
    }
    if (m->cap == 0) {
        fermix_hashmap_i64_rehash(m, 16);
    } else if (fermix_hashmap_should_grow(m->len, m->tombstones, m->cap)) {
        size_t next_cap = (m->len >= m->cap / 2 + (m->cap & 1))
            ? fermix_checked_mul(m->cap, 2, "FermixHashMapI64 growth overflow")
            : m->cap;
        fermix_hashmap_i64_rehash(m, next_cap);
    }

    size_t mask = m->cap - 1;
    size_t idx = (size_t)(fermix_hash_i64(key) & mask);
    size_t first_tombstone = SIZE_MAX;

    for (size_t probe = 0; probe < m->cap; ++probe) {
        FermixHashMapI64Entry *entry = &m->entries[idx];
        if (entry->state == FERMIX_SLOT_EMPTY) {
            size_t target = (first_tombstone != SIZE_MAX) ? first_tombstone : idx;
            if (m->entries[target].state == FERMIX_SLOT_TOMBSTONE) {
                m->tombstones--;
            }
            m->entries[target].key = key;
            m->entries[target].value = value;
            m->entries[target].state = FERMIX_SLOT_OCCUPIED;
            m->len++;
            return true;
        }
        if (entry->state == FERMIX_SLOT_TOMBSTONE) {
            if (first_tombstone == SIZE_MAX) {
                first_tombstone = idx;
            }
        } else if (entry->key == key) {
            entry->value = value;
            return false;
        }
        idx = (idx + 1) & mask;
    }

    if (first_tombstone != SIZE_MAX) {
        m->tombstones--;
        m->entries[first_tombstone].key = key;
        m->entries[first_tombstone].value = value;
        m->entries[first_tombstone].state = FERMIX_SLOT_OCCUPIED;
        m->len++;
        return true;
    }
    fermix_trap("FermixHashMapI64 full during insert");
}

bool fermix_hashmap_i64_get(const FermixHashMapI64 *m, int64_t key, int64_t *out_value) {
    if (m == FERMIX_NULLPTR || m->cap == 0 || m->len == 0) {
        return false;
    }
    size_t mask = m->cap - 1;
    size_t idx = (size_t)(fermix_hash_i64(key) & mask);

    for (size_t probe = 0; probe < m->cap; ++probe) {
        const FermixHashMapI64Entry *entry = &m->entries[idx];
        if (entry->state == FERMIX_SLOT_EMPTY) {
            return false;
        }
        if (entry->state == FERMIX_SLOT_OCCUPIED && entry->key == key) {
            if (out_value != FERMIX_NULLPTR) {
                *out_value = entry->value;
            }
            return true;
        }
        idx = (idx + 1) & mask;
    }
    return false;
}

bool fermix_hashmap_i64_remove(FermixHashMapI64 *m, int64_t key) {
    if (m == FERMIX_NULLPTR || m->cap == 0 || m->len == 0) {
        return false;
    }
    size_t mask = m->cap - 1;
    size_t idx = (size_t)(fermix_hash_i64(key) & mask);

    for (size_t probe = 0; probe < m->cap; ++probe) {
        FermixHashMapI64Entry *entry = &m->entries[idx];
        if (entry->state == FERMIX_SLOT_EMPTY) {
            return false;
        }
        if (entry->state == FERMIX_SLOT_OCCUPIED && entry->key == key) {
            entry->state = FERMIX_SLOT_TOMBSTONE;
            m->len--;
            m->tombstones++;
            return true;
        }
        idx = (idx + 1) & mask;
    }
    return false;
}

size_t fermix_hashmap_i64_len(const FermixHashMapI64 *m) {
    return (m != FERMIX_NULLPTR) ? m->len : 0;
}

size_t fermix_hashmap_i64_cap(const FermixHashMapI64 *m) {
    return (m != FERMIX_NULLPTR) ? m->cap : 0;
}

void fermix_hashmap_i64_free(FermixHashMapI64 *m) {
    if (m == FERMIX_NULLPTR) {
        return;
    }
    free(m->entries);
    m->entries = FERMIX_NULLPTR;
    m->len = 0;
    m->tombstones = 0;
    m->cap = 0;
}

/* =========================================================================
 * FermixArena (Generational Arena with Compaction)
 * ========================================================================= */

static bool fermix_slot_occupied(const FermixArenaSlot *slot) {
    return (slot->gen & 1U) != 0U;
}

static uint32_t fermix_next_active_gen(uint32_t g) {
    uint32_t odd = g | 1U;
    return (odd == UINT32_MAX) ? 1U : (odd + 2U);
}

static uint32_t fermix_next_free_gen(uint32_t g) {
    return (g == UINT32_MAX) ? 2U : (g + 1U);
}

FermixArena fermix_arena_new(void) {
    return (FermixArena){
        .slots = FERMIX_NULLPTR,
        .len = 0,
        .cap = 0,
        .live_count = 0,
        .free_head = FERMIX_FREE_NONE,
        .max_gen = 1U,
    };
}

#if (defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L) || defined(__cplusplus)
#define FMX_SLOT_VAL(s) ((s).value)
#define FMX_SLOT_NEXT_FREE(s) ((s).next_free)
#define FMX_SLOT_INIT_VAL(v, g) ((FermixArenaSlot){ .value = (v), .gen = (g) })
#else
#define FMX_SLOT_VAL(s) ((s).fmx_data.value)
#define FMX_SLOT_NEXT_FREE(s) ((s).fmx_data.next_free)
#define FMX_SLOT_INIT_VAL(v, g) ((FermixArenaSlot){ .fmx_data = { .value = (v) }, .gen = (g) })
#endif

FermixHandle fermix_arena_alloc(FermixArena *a, int64_t value) {
    if (a == FERMIX_NULLPTR) {
        fermix_trap("null FermixArena pointer");
    }
    if (a->free_head != FERMIX_FREE_NONE) {
        uint32_t idx = a->free_head;
        FermixArenaSlot *slot = &a->slots[idx];
        a->free_head = FMX_SLOT_NEXT_FREE(*slot);
        uint32_t gen = (slot->gen == 0U || (slot->gen & 1U) != 0U)
            ? 1U
            : (slot->gen + 1U);
        if (gen > a->max_gen) {
            a->max_gen = gen;
        }
        FMX_SLOT_VAL(*slot) = value;
        slot->gen = gen;
        a->live_count++;
        return (FermixHandle){ .index = idx, .gen = gen };
    }

    if (a->len == a->cap) {
        size_t next_cap = (a->cap == 0) ? 16 : fermix_checked_mul(a->cap, 2, "FermixArena growth overflow");
        if (next_cap >= (size_t)FERMIX_FREE_NONE) {
            fermix_trap("FermixArena index space exhausted");
        }
        size_t bytes = fermix_checked_mul(next_cap, sizeof(FermixArenaSlot), "FermixArena byte overflow");
        a->slots = (FermixArenaSlot *)fermix_xrealloc(a->slots, bytes);
        a->cap = next_cap;
    }

    uint32_t idx = (uint32_t)a->len;
    a->len++;
    uint32_t gen = (a->max_gen | 1U);
    a->max_gen = gen;
    a->slots[idx] = FMX_SLOT_INIT_VAL(value, gen);
    a->live_count++;
    return (FermixHandle){ .index = idx, .gen = gen };
}

bool fermix_arena_get(const FermixArena *a, FermixHandle h, int64_t *out_value) {
    if (a == FERMIX_NULLPTR || (size_t)h.index >= a->len) {
        return false;
    }
    const FermixArenaSlot *slot = &a->slots[h.index];
    if (!fermix_slot_occupied(slot) || slot->gen != h.gen) {
        return false;
    }
    if (out_value != FERMIX_NULLPTR) {
        *out_value = FMX_SLOT_VAL(*slot);
    }
    return true;
}

bool fermix_arena_set(FermixArena *a, FermixHandle h, int64_t value) {
    if (a == FERMIX_NULLPTR || (size_t)h.index >= a->len) {
        return false;
    }
    FermixArenaSlot *slot = &a->slots[h.index];
    if (!fermix_slot_occupied(slot) || slot->gen != h.gen) {
        return false;
    }
    FMX_SLOT_VAL(*slot) = value;
    return true;
}

bool fermix_arena_remove(FermixArena *a, FermixHandle h) {
    if (a == FERMIX_NULLPTR || (size_t)h.index >= a->len) {
        return false;
    }
    FermixArenaSlot *slot = &a->slots[h.index];
    if (!fermix_slot_occupied(slot) || slot->gen != h.gen) {
        return false;
    }
    slot->gen = fermix_next_free_gen(slot->gen);
    FMX_SLOT_NEXT_FREE(*slot) = a->free_head;
    a->free_head = h.index;
    a->live_count--;
    return true;
}

size_t fermix_arena_live_count(const FermixArena *a) {
    return (a != FERMIX_NULLPTR) ? a->live_count : 0;
}

size_t fermix_arena_capacity(const FermixArena *a) {
    return (a != FERMIX_NULLPTR) ? a->cap : 0;
}

FermixArenaCompaction fermix_arena_compact(FermixArena *a) {
    if (a == FERMIX_NULLPTR) {
        fermix_trap("null FermixArena pointer");
    }

    size_t old_cap = a->cap;
    size_t live = a->live_count;

    /* Advance generation epoch past all previously issued generations so every
     * pre-compaction handle is guaranteed stale unless updated via remaps. */
    uint32_t compact_gen = fermix_next_active_gen(a->max_gen);
    a->max_gen = compact_gen;

    if (live == 0) {
        free(a->slots);
        a->slots = FERMIX_NULLPTR;
        a->len = 0;
        a->cap = 0;
        a->free_head = FERMIX_FREE_NONE;
        return (FermixArenaCompaction){
            .remaps = FERMIX_NULLPTR,
            .count = 0,
            .old_capacity = old_cap,
            .new_capacity = 0,
            .reclaimed_slots = old_cap,
        };
    }

    size_t slot_bytes = fermix_checked_mul(live, sizeof(FermixArenaSlot), "FermixArena compact overflow");
    size_t remap_bytes = fermix_checked_mul(live, sizeof(FermixHandleRemap), "FermixArena remap overflow");
    FermixArenaSlot *new_slots = (FermixArenaSlot *)fermix_xmalloc(slot_bytes);
    FermixHandleRemap *remaps = (FermixHandleRemap *)fermix_xmalloc(remap_bytes);

    size_t dst = 0;
    for (size_t i = 0; i < a->len; ++i) {
        if (!fermix_slot_occupied(&a->slots[i])) {
            continue;
        }
        FermixHandle old_h = { .index = (uint32_t)i, .gen = a->slots[i].gen };
        FermixHandle new_h = { .index = (uint32_t)dst, .gen = compact_gen };
        new_slots[dst] = FMX_SLOT_INIT_VAL(FMX_SLOT_VAL(a->slots[i]), compact_gen);
        remaps[dst] = (FermixHandleRemap){
            .old_handle = old_h,
            .new_handle = new_h,
        };
        dst++;
    }

    free(a->slots);
    a->slots = new_slots;
    a->len = dst;
    a->cap = dst;
    a->live_count = dst;
    a->free_head = FERMIX_FREE_NONE;

    size_t reclaimed = (old_cap > dst) ? (old_cap - dst) : 0;
    return (FermixArenaCompaction){
        .remaps = remaps,
        .count = dst,
        .old_capacity = old_cap,
        .new_capacity = dst,
        .reclaimed_slots = reclaimed,
    };
}

void fermix_arena_compaction_free(FermixArenaCompaction *c) {
    if (c == FERMIX_NULLPTR) {
        return;
    }
    free(c->remaps);
    c->remaps = FERMIX_NULLPTR;
    c->count = 0;
    c->old_capacity = 0;
    c->new_capacity = 0;
    c->reclaimed_slots = 0;
}

void fermix_arena_free(FermixArena *a) {
    if (a == FERMIX_NULLPTR) {
        return;
    }
    free(a->slots);
    a->slots = FERMIX_NULLPTR;
    a->len = 0;
    a->cap = 0;
    a->live_count = 0;
    a->free_head = FERMIX_FREE_NONE;
    a->max_gen = 1U;
}

/* =========================================================================
 * FermixUninitBuf (Zero-Fill-Free Byte Buffer)
 * ========================================================================= */

FermixUninitBuf fermix_uninit_buf_alloc_uninit(size_t cap) {
    /* Intentionally uses raw malloc without zero-filling (no calloc / memset). */
    uint8_t *data = (cap > 0) ? (uint8_t *)fermix_xmalloc(cap) : FERMIX_NULLPTR;
    return (FermixUninitBuf){ .data = data, .len_init = 0, .cap = cap };
}

bool fermix_uninit_buf_write_slice(FermixUninitBuf *b, const uint8_t *src, size_t len) {
    if (b == FERMIX_NULLPTR) {
        fermix_trap("null FermixUninitBuf pointer");
    }
    if (len == 0) {
        return true;
    }
    if (src == FERMIX_NULLPTR || len > b->cap - b->len_init) {
        return false;
    }
    if (b->data != FERMIX_NULLPTR && b->len_init < b->cap) {
        uintptr_t src_addr = (uintptr_t)src;
        uintptr_t tail_addr = (uintptr_t)(b->data + b->len_init);
        uintptr_t tail_end = (uintptr_t)(b->data + b->cap);
        if (src_addr < tail_end && (tail_addr <= src_addr || len > tail_addr - src_addr)) {
            fermix_trap("FermixUninitBuf write source overlaps uninitialized tail");
        }
    }
    memmove(b->data + b->len_init, src, len);
    b->len_init += len;
    return true;
}

size_t fermix_uninit_buf_len_init(const FermixUninitBuf *b) {
    return (b != FERMIX_NULLPTR) ? b->len_init : 0;
}

size_t fermix_uninit_buf_cap(const FermixUninitBuf *b) {
    return (b != FERMIX_NULLPTR) ? b->cap : 0;
}

uint8_t fermix_uninit_buf_read_byte(const FermixUninitBuf *b, size_t index) {
    if (b == FERMIX_NULLPTR || index >= b->len_init) {
        fermix_trap("FermixUninitBuf read out of initialized bounds");
    }
    return b->data[index];
}

void fermix_uninit_buf_reset(FermixUninitBuf *b) {
    if (b == FERMIX_NULLPTR) {
        return;
    }
    /* Intentionally avoids zero-filling; resets initialized watermark only. */
    b->len_init = 0;
}

void fermix_uninit_buf_free(FermixUninitBuf *b) {
    if (b == FERMIX_NULLPTR) {
        return;
    }
    free(b->data);
    b->data = FERMIX_NULLPTR;
    b->len_init = 0;
    b->cap = 0;
}

/* =========================================================================
 * Minimal IO & OS Primitives
 * ========================================================================= */

bool fermix_io_write_file(const char *path, const char *data, size_t len) {
    if (path == FERMIX_NULLPTR || (data == FERMIX_NULLPTR && len > 0)) {
        return false;
    }
    FILE *fp = fopen(path, "wb");
    if (fp == FERMIX_NULLPTR) {
        return false;
    }
    size_t written = (len > 0) ? fwrite(data, 1, len, fp) : 0;
    bool ok = (written == len);
    if (fclose(fp) != 0) {
        ok = false;
    }
    return ok;
}

FermixStr fermix_io_read_file(const char *path, bool *out_ok) {
    if (out_ok != FERMIX_NULLPTR) {
        *out_ok = false;
    }
    if (path == FERMIX_NULLPTR) {
        return fermix_str_new();
    }
    FILE *fp = fopen(path, "rb");
    if (fp == FERMIX_NULLPTR) {
        return fermix_str_new();
    }

    FermixStr out = fermix_str_new();
    char chunk[4096];
    for (;;) {
        size_t n = fread(chunk, 1, sizeof(chunk), fp);
        if (n > 0) {
            fermix_str_reserve(&out, n);
            memcpy(out.data + out.len, chunk, n);
            out.len += n;
            out.data[out.len] = '\0';
        }
        if (n < sizeof(chunk)) {
            if (ferror(fp) != 0) {
                fermix_str_free(&out);
                (void)fclose(fp);
                return fermix_str_new();
            }
            break;
        }
    }

    if (out.data == FERMIX_NULLPTR) {
        fermix_str_reserve(&out, 0);
        out.data[0] = '\0';
    }

    if (fclose(fp) != 0) {
        fermix_str_free(&out);
        return fermix_str_new();
    }

    if (out_ok != FERMIX_NULLPTR) {
        *out_ok = true;
    }
    return out;
}

void fermix_io_println_str(const FermixStr *s) {
    const char *cstr = fermix_str_as_cstr(s);
    (void)puts(cstr);
}

void fermix_io_println_i64(int64_t value) {
    (void)printf("%" PRId64 "\n", value);
}

void fermix_io_println_f64(double value) {
    (void)printf("%.17g\n", value);
}

bool fermix_io_write_stdout(const char *data, size_t len) {
    if (len == 0) {
        return true;
    }
    if (data == FERMIX_NULLPTR) {
        return false;
    }
    size_t written = fwrite(data, 1, len, stdout);
    return written == len && ferror(stdout) == 0;
}

bool fermix_io_flush_stdout(void) {
    return fflush(stdout) == 0;
}

bool fermix_io_write_stderr(const char *data, size_t len) {
    if (len == 0) {
        return true;
    }
    if (data == FERMIX_NULLPTR) {
        return false;
    }
    size_t written = fwrite(data, 1, len, stderr);
    return written == len && ferror(stderr) == 0;
}

bool fermix_io_flush_stderr(void) {
    return fflush(stderr) == 0;
}

int32_t fermix_io_append_file(const char *path, const char *data, size_t len) {
    if (path == FERMIX_NULLPTR || path[0] == '\0') {
        return 1; /* InvalidPath */
    }
    if (data == FERMIX_NULLPTR && len > 0) {
        return 3; /* WriteFailed */
    }
    FILE *fp = fopen(path, "ab");
    if (fp == FERMIX_NULLPTR) {
        return 2; /* OpenFailed */
    }
    size_t written = (len > 0) ? fwrite(data, 1, len, fp) : 0;
    int32_t err = (written == len && ferror(fp) == 0) ? 0 : 3;
    if (fclose(fp) != 0 && err == 0) {
        err = 5; /* CloseFailed */
    }
    return err;
}

FermixFile fermix_io_file_open_write(const char *path, bool append, int32_t *out_err) {
    FermixFile out = { .handle = FERMIX_NULLPTR };
    if (out_err != FERMIX_NULLPTR) {
        *out_err = 0;
    }
    if (path == FERMIX_NULLPTR || path[0] == '\0') {
        if (out_err != FERMIX_NULLPTR) {
            *out_err = 1; /* InvalidPath */
        }
        return out;
    }
    FILE *fp = fopen(path, append ? "ab" : "wb");
    if (fp == FERMIX_NULLPTR) {
        if (out_err != FERMIX_NULLPTR) {
            *out_err = 2; /* OpenFailed */
        }
        return out;
    }
    out.handle = (void *)fp;
    return out;
}

int32_t fermix_io_file_write(FermixFile *f, const char *data, size_t len) {
    if (f == FERMIX_NULLPTR || f->handle == FERMIX_NULLPTR) {
        return 6; /* AlreadyClosed */
    }
    if (len == 0) {
        return 0;
    }
    if (data == FERMIX_NULLPTR) {
        return 3; /* WriteFailed */
    }
    FILE *fp = (FILE *)f->handle;
    size_t written = fwrite(data, 1, len, fp);
    if (written != len || ferror(fp) != 0) {
        return 3; /* WriteFailed */
    }
    return 0;
}

int32_t fermix_io_file_flush(FermixFile *f) {
    if (f == FERMIX_NULLPTR || f->handle == FERMIX_NULLPTR) {
        return 6; /* AlreadyClosed */
    }
    FILE *fp = (FILE *)f->handle;
    if (fflush(fp) != 0) {
        return 4; /* FlushFailed */
    }
    return 0;
}

int32_t fermix_io_file_close(FermixFile *f) {
    if (f == FERMIX_NULLPTR || f->handle == FERMIX_NULLPTR) {
        return 0; /* Idempotent close for Drop safety */
    }
    FILE *fp = (FILE *)f->handle;
    f->handle = FERMIX_NULLPTR;
    if (fclose(fp) != 0) {
        return 5; /* CloseFailed */
    }
    return 0;
}

uint64_t fermix_os_time_ns(void) {
    struct timespec ts = { 0, 0 };
#if defined(_WIN32)
    /* TIME_UTC shares the Unix epoch across Windows and POSIX. */
    if (timespec_get(&ts, TIME_UTC) != 0) {
        return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
    }
#else
    /* CLOCK_REALTIME is available on POSIX and Android API < 29 and uses Unix epoch. */
    if (clock_gettime(CLOCK_REALTIME, &ts) == 0) {
        return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
    }
#endif
    return 0ULL;
}

FermixStr fermix_os_env_get(const char *name, bool *out_found) {
    if (out_found != FERMIX_NULLPTR) {
        *out_found = false;
    }
    if (name == FERMIX_NULLPTR) {
        return fermix_str_new();
    }
    const char *val = getenv(name);
    if (val == FERMIX_NULLPTR) {
        return fermix_str_new();
    }
    if (out_found != FERMIX_NULLPTR) {
        *out_found = true;
    }
    return fermix_str_from_cstr(val);
}

/* =========================================================================
 * FileReader, Stdin & Extended OS Primitives (Stage-1 Stdlib)
 * ========================================================================= */

#if !defined(_WIN32) && (defined(__unix__) || defined(__APPLE__))
#include <errno.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

static FermixStr fermix_read_line_from_fp(FILE *fp, int32_t *out_err, bool *out_eof) {
    if (out_err != FERMIX_NULLPTR) {
        *out_err = 0;
    }
    if (out_eof != FERMIX_NULLPTR) {
        *out_eof = false;
    }
    FermixStr out = fermix_str_new();
    if (fp == FERMIX_NULLPTR) {
        if (out_err != FERMIX_NULLPTR) {
            *out_err = 6; /* AlreadyClosed */
        }
        return out;
    }
    int ch = 0;
    bool got_any = false;
    while ((ch = fgetc(fp)) != EOF) {
        got_any = true;
        if (ch == '\n') {
            break;
        }
        fermix_str_push_char(&out, (uint8_t)ch);
    }
    if (ferror(fp) != 0) {
        fermix_str_free(&out);
        if (out_err != FERMIX_NULLPTR) {
            *out_err = 7; /* ReadFailed */
        }
        return fermix_str_new();
    }
    if (!got_any && feof(fp) != 0) {
        if (out_eof != FERMIX_NULLPTR) {
            *out_eof = true;
        }
        return out;
    }
    /* Ensure NUL-terminated buffer even for empty lines. */
    if (out.data == FERMIX_NULLPTR) {
        fermix_str_reserve(&out, 0);
        out.data[0] = '\0';
    }
    return out;
}

FermixFile fermix_io_file_open_read(const char *path, int32_t *out_err) {
    FermixFile out = { .handle = FERMIX_NULLPTR };
    if (out_err != FERMIX_NULLPTR) {
        *out_err = 0;
    }
    if (path == FERMIX_NULLPTR || path[0] == '\0') {
        if (out_err != FERMIX_NULLPTR) {
            *out_err = 1; /* InvalidPath */
        }
        return out;
    }
    FILE *fp = fopen(path, "rb");
    if (fp == FERMIX_NULLPTR) {
        if (out_err != FERMIX_NULLPTR) {
            *out_err = 2; /* OpenFailed */
        }
        return out;
    }
    out.handle = (void *)fp;
    return out;
}

FermixStr fermix_io_file_read_line(FermixFile *f, int32_t *out_err, bool *out_eof) {
    if (f == FERMIX_NULLPTR || f->handle == FERMIX_NULLPTR) {
        if (out_err != FERMIX_NULLPTR) {
            *out_err = 6; /* AlreadyClosed */
        }
        if (out_eof != FERMIX_NULLPTR) {
            *out_eof = false;
        }
        return fermix_str_new();
    }
    return fermix_read_line_from_fp((FILE *)f->handle, out_err, out_eof);
}

FermixStr fermix_io_read_stdin_line(bool *out_eof) {
    int32_t err = 0;
    return fermix_read_line_from_fp(stdin, &err, out_eof);
}

FERMIX_NORETURN void fermix_os_exit(int32_t code) {
    exit((int)code);
}

bool fermix_os_file_exists(const char *path) {
    if (path == FERMIX_NULLPTR || path[0] == '\0') {
        return false;
    }
#if defined(_WIN32)
    DWORD attrs = GetFileAttributesA(path);
    return attrs != INVALID_FILE_ATTRIBUTES;
#elif defined(__unix__) || defined(__APPLE__)
    struct stat st;
    return stat(path, &st) == 0;
#else
    FILE *fp = fopen(path, "rb");
    if (fp == FERMIX_NULLPTR) {
        return false;
    }
    (void)fclose(fp);
    return true;
#endif
}

bool fermix_os_remove_file(const char *path) {
    if (path == FERMIX_NULLPTR || path[0] == '\0') {
        return false;
    }
    return remove(path) == 0;
}

bool fermix_os_mkdir(const char *path) {
    if (path == FERMIX_NULLPTR || path[0] == '\0') {
        return false;
    }
#if defined(_WIN32)
    return CreateDirectoryA(path, FERMIX_NULLPTR) != 0;
#elif defined(__unix__) || defined(__APPLE__)
    return mkdir(path, 0755) == 0;
#else
    (void)path;
    return false;
#endif
}

FermixStr fermix_os_cwd(bool *out_ok) {
    if (out_ok != FERMIX_NULLPTR) {
        *out_ok = false;
    }
#if defined(_WIN32)
    char buf[4096];
    DWORD n = GetCurrentDirectoryA((DWORD)sizeof(buf), buf);
    if (n == 0 || n >= (DWORD)sizeof(buf)) {
        return fermix_str_new();
    }
    if (out_ok != FERMIX_NULLPTR) {
        *out_ok = true;
    }
    return fermix_str_from_cstr(buf);
#elif defined(__unix__) || defined(__APPLE__)
    size_t cap = 512;
    for (;;) {
        char *buf = (char *)fermix_xmalloc(cap);
        if (getcwd(buf, cap) != FERMIX_NULLPTR) {
            FermixStr out = fermix_str_from_cstr(buf);
            free(buf);
            if (out_ok != FERMIX_NULLPTR) {
                *out_ok = true;
            }
            return out;
        }
        int err = errno;
        free(buf);
        if (err != ERANGE || cap >= (1U << 20)) {
            return fermix_str_new();
        }
        cap *= 2;
    }
#else
    return fermix_str_new();
#endif
}

void fermix_os_sleep_ms(uint64_t ms) {
#if defined(_WIN32)
    Sleep((DWORD)(ms > UINT32_MAX ? UINT32_MAX : ms));
#elif defined(__unix__) || defined(__APPLE__)
    struct timespec req;
    struct timespec rem;
    req.tv_sec = (time_t)(ms / 1000ULL);
    req.tv_nsec = (long)((ms % 1000ULL) * 1000000ULL);
    while (nanosleep(&req, &rem) == -1 && errno == EINTR) {
        req = rem;
    }
#else
    (void)ms;
#endif
}

/* =========================================================================
 * CLI Args & Subprocess Execution (Stage-1 Self-Hosting)
 * ========================================================================= */

static int g_fermix_argc = 0;
static char **g_fermix_argv = FERMIX_NULLPTR;

void fermix_os_init_args(int argc, char **argv) {
    if (argc <= 0 || argv == FERMIX_NULLPTR) {
        g_fermix_argc = 0;
        g_fermix_argv = FERMIX_NULLPTR;
        return;
    }
    g_fermix_argc = argc;
    g_fermix_argv = argv;
}

int64_t fermix_os_argc(void) {
    return (int64_t)g_fermix_argc;
}

const char *fermix_os_argv(int64_t idx) {
    if (idx < 0 || idx >= (int64_t)g_fermix_argc || g_fermix_argv == FERMIX_NULLPTR) {
        return "";
    }
    const char *arg = g_fermix_argv[(size_t)idx];
    return (arg != FERMIX_NULLPTR) ? arg : "";
}

int32_t fermix_os_exec(const char *cmd) {
    if (cmd == FERMIX_NULLPTR) {
        return -1;
    }
    int rc = system(cmd);
    if (rc == -1) {
        return -1;
    }
#if !defined(_WIN32) && (defined(__unix__) || defined(__APPLE__))
    if (WIFEXITED(rc)) {
        return (int32_t)WEXITSTATUS(rc);
    }
    if (WIFSIGNALED(rc)) {
        return (int32_t)(128 + WTERMSIG(rc));
    }
#endif
    return (int32_t)rc;
}

const char *fermix_os_getenv(const char *name) {
    if (name == FERMIX_NULLPTR) {
        return "";
    }
    const char *val = getenv(name);
    return (val != FERMIX_NULLPTR) ? val : "";
}

/* =========================================================================
 * Integer-Handle Byte-String Pool & Handle File I/O
 * ========================================================================= */

typedef struct FmxStrSlot {
    FermixStr str;
    bool alive;
    int64_t next_free;
} FmxStrSlot;

typedef struct FmxStrPool {
    FmxStrSlot *slots;
    size_t len;
    size_t cap;
    int64_t free_head;
} FmxStrPool;

static FmxStrPool g_fmx_str_pool = {
    .slots = FERMIX_NULLPTR,
    .len = 0,
    .cap = 0,
    .free_head = -1,
};

static int64_t fmx_str_pool_alloc_locked(FermixStr initial) {
    if (g_fmx_str_pool.free_head >= 0) {
        size_t idx = (size_t)g_fmx_str_pool.free_head;
        g_fmx_str_pool.free_head = g_fmx_str_pool.slots[idx].next_free;
        g_fmx_str_pool.slots[idx].str = initial;
        g_fmx_str_pool.slots[idx].alive = true;
        g_fmx_str_pool.slots[idx].next_free = -1;
        return (int64_t)(idx + 1);
    }
    if (g_fmx_str_pool.len == g_fmx_str_pool.cap) {
        size_t next_cap = (g_fmx_str_pool.cap == 0)
            ? 32
            : fermix_checked_mul(g_fmx_str_pool.cap, 2, "FmxStrPool growth overflow");
        size_t bytes = fermix_checked_mul(next_cap, sizeof(FmxStrSlot), "FmxStrPool byte overflow");
        g_fmx_str_pool.slots = (FmxStrSlot *)fermix_xrealloc(g_fmx_str_pool.slots, bytes);
        g_fmx_str_pool.cap = next_cap;
    }
    size_t idx = g_fmx_str_pool.len++;
    g_fmx_str_pool.slots[idx] = (FmxStrSlot){
        .str = initial,
        .alive = true,
        .next_free = -1,
    };
    return (int64_t)(idx + 1);
}

static FermixStr *fmx_str_pool_get_locked(int64_t h) {
    if (h == 0) {
        return FERMIX_NULLPTR;
    }
    uint64_t raw = (uint64_t)h;
    if (raw > (uint64_t)g_fmx_str_pool.len) {
        return FERMIX_NULLPTR;
    }
    size_t idx = (size_t)(raw - 1U);
    if (!g_fmx_str_pool.slots[idx].alive) {
        return FERMIX_NULLPTR;
    }
    return &g_fmx_str_pool.slots[idx].str;
}

int64_t fmx_str_new(void) {
    int locked = fmx_pool_lock();
    int64_t h = fmx_str_pool_alloc_locked(fermix_str_new());
    fmx_pool_unlock(locked);
    return h;
}

int64_t fmx_str_from_cstr(const char *s) {
    int locked = fmx_pool_lock();
    int64_t h = fmx_str_pool_alloc_locked(fermix_str_from_cstr(s));
    fmx_pool_unlock(locked);
    return h;
}

int64_t fmx_str_len(int64_t h) {
    int locked = fmx_pool_lock();
    const FermixStr *s = fmx_str_pool_get_locked(h);
    int64_t len = (s != FERMIX_NULLPTR) ? (int64_t)s->len : 0;
    fmx_pool_unlock(locked);
    return len;
}

int64_t fmx_str_byte_at(int64_t h, int64_t idx) {
    int locked = fmx_pool_lock();
    const FermixStr *s = fmx_str_pool_get_locked(h);
    int64_t result = -1;
    if (s != FERMIX_NULLPTR && idx >= 0 && (size_t)idx < s->len) {
        result = (int64_t)(unsigned char)s->data[(size_t)idx];
    }
    fmx_pool_unlock(locked);
    return result;
}

void fmx_str_push_byte(int64_t h, int64_t byte_val) {
    int locked = fmx_pool_lock();
    FermixStr *s = fmx_str_pool_get_locked(h);
    if (s != FERMIX_NULLPTR) {
        fermix_str_reserve(s, 1);
        s->data[s->len++] = (char)(unsigned char)(byte_val & 0xFF);
        s->data[s->len] = '\0';
    }
    fmx_pool_unlock(locked);
}

void fmx_str_push_cstr(int64_t h, const char *s) {
    int locked = fmx_pool_lock();
    FermixStr *dst = fmx_str_pool_get_locked(h);
    if (dst != FERMIX_NULLPTR && s != FERMIX_NULLPTR) {
        fermix_str_push_cstr(dst, s);
    }
    fmx_pool_unlock(locked);
}

void fmx_str_push_i64(int64_t h, int64_t val) {
    int locked = fmx_pool_lock();
    FermixStr *dst = fmx_str_pool_get_locked(h);
    if (dst != FERMIX_NULLPTR) {
        char buf[32];
        int n = snprintf(buf, sizeof(buf), "%" PRId64, val);
        if (n > 0) {
            size_t count = (size_t)n;
            if (count >= sizeof(buf)) {
                count = sizeof(buf) - 1;
            }
            fermix_str_reserve(dst, count);
            memcpy(dst->data + dst->len, buf, count);
            dst->len += count;
            dst->data[dst->len] = '\0';
        }
    }
    fmx_pool_unlock(locked);
}

void fmx_str_push_handle(int64_t dst_h, int64_t src_h) {
    int locked = fmx_pool_lock();
    FermixStr *dst = fmx_str_pool_get_locked(dst_h);
    const FermixStr *src = fmx_str_pool_get_locked(src_h);
    if (dst != FERMIX_NULLPTR && src != FERMIX_NULLPTR && src->len != 0) {
        size_t src_len = src->len;
        if (dst_h == src_h) {
            fermix_str_reserve(dst, src_len);
            memcpy(dst->data + dst->len, dst->data, src_len);
            dst->len += src_len;
            dst->data[dst->len] = '\0';
        } else {
            fermix_str_reserve(dst, src_len);
            memcpy(dst->data + dst->len, src->data, src_len);
            dst->len += src_len;
            dst->data[dst->len] = '\0';
        }
    }
    fmx_pool_unlock(locked);
}

int64_t fmx_str_eq_cstr(int64_t h, const char *s) {
    int locked = fmx_pool_lock();
    const FermixStr *a = fmx_str_pool_get_locked(h);
    int64_t result = 0;
    if (a != FERMIX_NULLPTR && s != FERMIX_NULLPTR) {
        size_t slen = strlen(s);
        if (a->len == slen) {
            result = (slen == 0 || memcmp(a->data, s, slen) == 0) ? 1 : 0;
        }
    }
    fmx_pool_unlock(locked);
    return result;
}

int64_t fmx_str_eq(int64_t a, int64_t b) {
    int locked = fmx_pool_lock();
    const FermixStr *sa = fmx_str_pool_get_locked(a);
    const FermixStr *sb = fmx_str_pool_get_locked(b);
    int64_t result = (sa != FERMIX_NULLPTR && sb != FERMIX_NULLPTR && fermix_str_eq(sa, sb)) ? 1 : 0;
    fmx_pool_unlock(locked);
    return result;
}

int64_t fmx_str_slice(int64_t h, int64_t start, int64_t end) {
    int locked = fmx_pool_lock();
    const FermixStr *src = fmx_str_pool_get_locked(h);
    FermixStr out = fermix_str_new();
    if (src != FERMIX_NULLPTR) {
        int64_t len = (int64_t)src->len;
        if (start < 0) {
            start = 0;
        }
        if (end > len) {
            end = len;
        }
        if (start < end) {
            size_t slice_len = (size_t)(end - start);
            fermix_str_reserve(&out, slice_len);
            memcpy(out.data, src->data + (size_t)start, slice_len);
            out.len = slice_len;
            out.data[out.len] = '\0';
        }
    }
    int64_t out_h = fmx_str_pool_alloc_locked(out);
    fmx_pool_unlock(locked);
    return out_h;
}

int64_t fmx_str_slice_eq_cstr(int64_t h, int64_t off, int64_t len, const char *kw) {
    if (kw == FERMIX_NULLPTR || off < 0 || len < 0) {
        return 0;
    }
    size_t kw_len = strlen(kw);
    if ((uint64_t)len != (uint64_t)kw_len) {
        return 0;
    }
    int locked = fmx_pool_lock();
    const FermixStr *src = fmx_str_pool_get_locked(h);
    int64_t result = 0;
    if (src != FERMIX_NULLPTR) {
        uint64_t uoff = (uint64_t)off;
        uint64_t ulen = (uint64_t)len;
        if (uoff <= (uint64_t)src->len && ulen <= (uint64_t)src->len - uoff) {
            if (ulen == 0 || (src->data != FERMIX_NULLPTR && memcmp(src->data + (size_t)uoff, kw, (size_t)ulen) == 0)) {
                result = 1;
            }
        }
    }
    fmx_pool_unlock(locked);
    return result;
}

const char *fmx_str_as_cstr(int64_t h) {
    int locked = fmx_pool_lock();
    const FermixStr *s = fmx_str_pool_get_locked(h);
    const char *result = fermix_str_as_cstr(s);
    fmx_pool_unlock(locked);
    return result;
}

int64_t fmx_str_copy_cstr(int64_t h, char *buf, size_t cap) {
    int locked = fmx_pool_lock();
    const FermixStr *s = fmx_str_pool_get_locked(h);
    if (s == FERMIX_NULLPTR || (buf == FERMIX_NULLPTR && cap > 0)) {
        if (buf != FERMIX_NULLPTR && cap > 0) {
            buf[0] = '\0';
        }
        fmx_pool_unlock(locked);
        return -1;
    }
    if ((uint64_t)s->len > (uint64_t)INT64_MAX) {
        if (buf != FERMIX_NULLPTR && cap > 0) {
            buf[0] = '\0';
        }
        fmx_pool_unlock(locked);
        return -1;
    }
    int64_t required = (int64_t)s->len;
    if (buf != FERMIX_NULLPTR && cap > 0) {
        size_t copy_len = s->len;
        if (copy_len >= cap) {
            copy_len = cap - 1;
        }
        if (copy_len > 0 && s->data != FERMIX_NULLPTR) {
            memcpy(buf, s->data, copy_len);
        }
        buf[copy_len] = '\0';
    }
    fmx_pool_unlock(locked);
    return required;
}

void fmx_str_free(int64_t h) {
    if (h == 0) {
        return;
    }
    uint64_t raw = (uint64_t)h;
    int locked = fmx_pool_lock();
    if (raw <= (uint64_t)g_fmx_str_pool.len) {
        size_t idx = (size_t)(raw - 1U);
        if (g_fmx_str_pool.slots[idx].alive) {
            fermix_str_free(&g_fmx_str_pool.slots[idx].str);
            g_fmx_str_pool.slots[idx].alive = false;
            g_fmx_str_pool.slots[idx].next_free = g_fmx_str_pool.free_head;
            g_fmx_str_pool.free_head = (int64_t)idx;
        }
    }
    fmx_pool_unlock(locked);
}

int64_t fmx_file_read(const char *path) {
    bool ok = false;
    FermixStr content = fermix_io_read_file(path, &ok);
    if (!ok) {
        fermix_str_free(&content);
        return -1;
    }
    int locked = fmx_pool_lock();
    int64_t h = fmx_str_pool_alloc_locked(content);
    fmx_pool_unlock(locked);
    return h;
}

int64_t fmx_file_write(const char *path, int64_t str_h) {
    int locked = fmx_pool_lock();
    const FermixStr *s = fmx_str_pool_get_locked(str_h);
    int64_t result = -1;
    if (path != FERMIX_NULLPTR && s != FERMIX_NULLPTR) {
        const char *data = (s->data != FERMIX_NULLPTR) ? s->data : "";
        result = fermix_io_write_file(path, data, s->len) ? 0 : -1;
    }
    fmx_pool_unlock(locked);
    return result;
}

/* =========================================================================
 * Recursive AST Node Arena (4-Word Integer-Handle Node Pool)
 * ========================================================================= */

typedef struct FmxAstNode {
    int64_t tag;
    int64_t a;
    int64_t b;
    int64_t c;
} FmxAstNode;

typedef struct FmxAstArena {
    FmxAstNode *nodes;
    size_t len;
    size_t cap;
    bool alive;
    int64_t next_free;
} FmxAstArena;

typedef struct FmxAstPool {
    FmxAstArena *arenas;
    size_t len;
    size_t cap;
    int64_t free_head;
} FmxAstPool;

static FmxAstPool g_fmx_ast_pool = {
    .arenas = FERMIX_NULLPTR,
    .len = 0,
    .cap = 0,
    .free_head = -1,
};

static FmxAstArena *fmx_ast_pool_get_locked(int64_t arena_h) {
    if (arena_h == 0) {
        return FERMIX_NULLPTR;
    }
    uint64_t raw = (uint64_t)arena_h;
    if (raw > (uint64_t)g_fmx_ast_pool.len) {
        return FERMIX_NULLPTR;
    }
    size_t idx = (size_t)(raw - 1U);
    if (!g_fmx_ast_pool.arenas[idx].alive) {
        return FERMIX_NULLPTR;
    }
    return &g_fmx_ast_pool.arenas[idx];
}

static const FmxAstNode *fmx_ast_get_node_locked(int64_t arena_h, int64_t node_id) {
    const FmxAstArena *arena = fmx_ast_pool_get_locked(arena_h);
    if (arena == FERMIX_NULLPTR || node_id < 0 || (size_t)node_id >= arena->len) {
        return FERMIX_NULLPTR;
    }
    return &arena->nodes[(size_t)node_id];
}

int64_t fmx_ast_new(void) {
    int locked = fmx_pool_lock();
    int64_t result = -1;
    if (g_fmx_ast_pool.free_head >= 0) {
        size_t idx = (size_t)g_fmx_ast_pool.free_head;
        g_fmx_ast_pool.free_head = g_fmx_ast_pool.arenas[idx].next_free;
        g_fmx_ast_pool.arenas[idx] = (FmxAstArena){
            .nodes = FERMIX_NULLPTR,
            .len = 0,
            .cap = 0,
            .alive = true,
            .next_free = -1,
        };
        result = (int64_t)(idx + 1);
    } else {
        if (g_fmx_ast_pool.len == g_fmx_ast_pool.cap) {
            size_t next_cap = (g_fmx_ast_pool.cap == 0)
                ? 16
                : fermix_checked_mul(g_fmx_ast_pool.cap, 2, "FmxAstPool growth overflow");
            size_t bytes = fermix_checked_mul(next_cap, sizeof(FmxAstArena), "FmxAstPool byte overflow");
            g_fmx_ast_pool.arenas = (FmxAstArena *)fermix_xrealloc(g_fmx_ast_pool.arenas, bytes);
            g_fmx_ast_pool.cap = next_cap;
        }
        size_t idx = g_fmx_ast_pool.len++;
        g_fmx_ast_pool.arenas[idx] = (FmxAstArena){
            .nodes = FERMIX_NULLPTR,
            .len = 0,
            .cap = 0,
            .alive = true,
            .next_free = -1,
        };
        result = (int64_t)(idx + 1);
    }
    fmx_pool_unlock(locked);
    return result;
}

int64_t fmx_ast_push(int64_t arena_h, int64_t tag, int64_t a, int64_t b, int64_t c) {
    int locked = fmx_pool_lock();
    FmxAstArena *arena = fmx_ast_pool_get_locked(arena_h);
    if (arena == FERMIX_NULLPTR) {
        fmx_pool_unlock(locked);
        return -1;
    }
    if (arena->len == arena->cap) {
        size_t next_cap = (arena->cap == 0)
            ? 32
            : fermix_checked_mul(arena->cap, 2, "FmxAstArena growth overflow");
        size_t bytes = fermix_checked_mul(next_cap, sizeof(FmxAstNode), "FmxAstArena byte overflow");
        arena->nodes = (FmxAstNode *)fermix_xrealloc(arena->nodes, bytes);
        arena->cap = next_cap;
    }
    size_t node_idx = arena->len++;
    arena->nodes[node_idx] = (FmxAstNode){
        .tag = tag,
        .a = a,
        .b = b,
        .c = c,
    };
    fmx_pool_unlock(locked);
    return (int64_t)node_idx;
}

int64_t fmx_ast_len(int64_t arena_h) {
    int locked = fmx_pool_lock();
    const FmxAstArena *arena = fmx_ast_pool_get_locked(arena_h);
    int64_t result = -1;
    if (arena != FERMIX_NULLPTR && arena->len <= (size_t)INT64_MAX) {
        result = (int64_t)arena->len;
    }
    fmx_pool_unlock(locked);
    return result;
}

int64_t fmx_ast_tag(int64_t arena_h, int64_t node_id) {
    int locked = fmx_pool_lock();
    const FmxAstNode *node = fmx_ast_get_node_locked(arena_h, node_id);
    int64_t result = (node != FERMIX_NULLPTR) ? node->tag : -1;
    fmx_pool_unlock(locked);
    return result;
}

int64_t fmx_ast_a(int64_t arena_h, int64_t node_id) {
    int locked = fmx_pool_lock();
    const FmxAstNode *node = fmx_ast_get_node_locked(arena_h, node_id);
    int64_t result = (node != FERMIX_NULLPTR) ? node->a : -1;
    fmx_pool_unlock(locked);
    return result;
}

int64_t fmx_ast_b(int64_t arena_h, int64_t node_id) {
    int locked = fmx_pool_lock();
    const FmxAstNode *node = fmx_ast_get_node_locked(arena_h, node_id);
    int64_t result = (node != FERMIX_NULLPTR) ? node->b : -1;
    fmx_pool_unlock(locked);
    return result;
}

int64_t fmx_ast_c(int64_t arena_h, int64_t node_id) {
    int locked = fmx_pool_lock();
    const FmxAstNode *node = fmx_ast_get_node_locked(arena_h, node_id);
    int64_t result = (node != FERMIX_NULLPTR) ? node->c : -1;
    fmx_pool_unlock(locked);
    return result;
}

bool fmx_ast_get(int64_t arena_h, int64_t node_id, int64_t *out_tag, int64_t *out_a, int64_t *out_b, int64_t *out_c) {
    int locked = fmx_pool_lock();
    const FmxAstNode *node = fmx_ast_get_node_locked(arena_h, node_id);
    if (node == FERMIX_NULLPTR) {
        fmx_pool_unlock(locked);
        return false;
    }
    if (out_tag != FERMIX_NULLPTR) {
        *out_tag = node->tag;
    }
    if (out_a != FERMIX_NULLPTR) {
        *out_a = node->a;
    }
    if (out_b != FERMIX_NULLPTR) {
        *out_b = node->b;
    }
    if (out_c != FERMIX_NULLPTR) {
        *out_c = node->c;
    }
    fmx_pool_unlock(locked);
    return true;
}

void fmx_ast_free(int64_t arena_h) {
    if (arena_h == 0) {
        return;
    }
    uint64_t raw = (uint64_t)arena_h;
    int locked = fmx_pool_lock();
    if (raw <= (uint64_t)g_fmx_ast_pool.len) {
        size_t idx = (size_t)(raw - 1U);
        if (g_fmx_ast_pool.arenas[idx].alive) {
            free(g_fmx_ast_pool.arenas[idx].nodes);
            g_fmx_ast_pool.arenas[idx].nodes = FERMIX_NULLPTR;
            g_fmx_ast_pool.arenas[idx].len = 0;
            g_fmx_ast_pool.arenas[idx].cap = 0;
            g_fmx_ast_pool.arenas[idx].alive = false;
            g_fmx_ast_pool.arenas[idx].next_free = g_fmx_ast_pool.free_head;
            g_fmx_ast_pool.free_head = (int64_t)idx;
        }
    }
    fmx_pool_unlock(locked);
}

/* =========================================================================
 * ADR-12 Concurrency Primitives: AtomicI64, MutexI64, ChannelI64, OS Threads
 * ========================================================================= */

FERMIX_STATIC_ASSERT(
    sizeof(int64_t) >= sizeof(void *),
    "Fermix concurrency handles require sizeof(int64_t) >= sizeof(void *)"
);

typedef enum FmxConcHandleKind {
    FMX_HANDLE_ATOMIC = 1,
    FMX_HANDLE_MUTEX = 2,
    FMX_HANDLE_CHANNEL = 3,
    FMX_HANDLE_THREAD = 4,
} FmxConcHandleKind;

typedef enum FmxConcSlotState {
    FMX_CONC_SLOT_VACANT = 0,
    FMX_CONC_SLOT_LIVE = 1,
    FMX_CONC_SLOT_CLOSING = 2,
} FmxConcSlotState;

typedef struct FmxConcSlot {
    void *ptr;
    FmxConcHandleKind kind;
    uint32_t generation;
    uint32_t in_flight;
    FmxConcSlotState state;
} FmxConcSlot;

typedef struct FmxConcHandleRegistry {
    FmxConcSlot *slots;
    size_t len;
    size_t cap;
} FmxConcHandleRegistry;

static FmxConcHandleRegistry g_fmx_conc_registry = {
    .slots = FERMIX_NULLPTR,
    .len = 0,
    .cap = 0,
};

static void fmx_conc_destroy_payload(FmxConcHandleKind kind, void *ptr);

#if defined(FMX_CONC_TEST_HOOK)
/* Test-only synchronization seam; never compiled into the production runtime. */
extern void fmx_conc_test_hook(int kind);
#endif

static uint32_t fmx_conc_next_generation(uint32_t generation) {
    uint32_t next = generation + 1U;
    if (next == 0U || next >= UINT32_C(0x80000000)) {
        next = 1U;
    }
    return next;
}

static int64_t fmx_conc_make_handle(uint32_t index, uint32_t generation) {
    return (int64_t)(((uint64_t)generation << 32U) | (uint64_t)(index + 1U));
}

static bool fmx_conc_decode_handle(int64_t h, uint32_t *out_index, uint32_t *out_gen) {
    if (h < 1) {
        return false;
    }
    uint64_t raw = (uint64_t)h;
    uint32_t gen = (uint32_t)(raw >> 32U);
    uint32_t raw_index = (uint32_t)(raw & UINT64_C(0xFFFFFFFF));
    if (gen == 0U || gen >= UINT32_C(0x80000000) || raw_index == 0U) {
        return false;
    }
    *out_index = raw_index - 1U;
    *out_gen = gen;
    return true;
}

static int64_t fmx_conc_register(void *ptr, FmxConcHandleKind kind) {
    if (ptr == FERMIX_NULLPTR) {
        fermix_trap("attempt to register null concurrency handle");
    }
    int locked = fmx_pool_lock();
    size_t index = SIZE_MAX;
    for (size_t i = 0; i < g_fmx_conc_registry.len; ++i) {
        if (g_fmx_conc_registry.slots[i].state == FMX_CONC_SLOT_VACANT) {
            index = i;
            break;
        }
    }
    if (index == SIZE_MAX) {
        if (g_fmx_conc_registry.len == g_fmx_conc_registry.cap) {
            size_t next_cap = (g_fmx_conc_registry.cap == 0)
                ? 32
                : fermix_checked_mul(g_fmx_conc_registry.cap, 2, "FmxConcHandleRegistry overflow");
            size_t bytes = fermix_checked_mul(
                next_cap,
                sizeof(FmxConcSlot),
                "FmxConcHandleRegistry byte overflow"
            );
            g_fmx_conc_registry.slots = (FmxConcSlot *)fermix_xrealloc(
                g_fmx_conc_registry.slots,
                bytes
            );
            g_fmx_conc_registry.cap = next_cap;
        }
        if (g_fmx_conc_registry.len >= UINT32_MAX) {
            fmx_pool_unlock(locked);
            fermix_trap("FmxConcHandleRegistry slot index overflow");
        }
        index = g_fmx_conc_registry.len++;
        g_fmx_conc_registry.slots[index] = (FmxConcSlot){
            .ptr = FERMIX_NULLPTR,
            .kind = kind,
            .generation = 0U,
            .in_flight = 0U,
            .state = FMX_CONC_SLOT_VACANT,
        };
    }
    FmxConcSlot *slot = &g_fmx_conc_registry.slots[index];
    uint32_t generation = fmx_conc_next_generation(slot->generation);
    slot->ptr = ptr;
    slot->kind = kind;
    slot->generation = generation;
    slot->in_flight = 0U;
    slot->state = FMX_CONC_SLOT_LIVE;
    int64_t handle = fmx_conc_make_handle((uint32_t)index, generation);
    fmx_pool_unlock(locked);
    return handle;
}

static bool fmx_conc_slot_matches(
    const FmxConcSlot *slot,
    uint32_t index,
    uint32_t generation,
    FmxConcHandleKind kind
) {
    return (uint32_t)index < g_fmx_conc_registry.len
        && slot->generation == generation
        && slot->kind == kind;
}

static void *fmx_conc_acquire(int64_t h, FmxConcHandleKind kind, const char *invalid_msg) {
    uint32_t index = 0U;
    uint32_t generation = 0U;
    int locked = fmx_pool_lock();
    if (!fmx_conc_decode_handle(h, &index, &generation)
        || index >= (uint32_t)g_fmx_conc_registry.len) {
        fmx_pool_unlock(locked);
        fermix_trap(invalid_msg);
    }
    FmxConcSlot *slot = &g_fmx_conc_registry.slots[index];
    if (!fmx_conc_slot_matches(slot, index, generation, kind)
        || slot->state != FMX_CONC_SLOT_LIVE) {
        fmx_pool_unlock(locked);
        fermix_trap(invalid_msg);
    }
    slot->in_flight++;
    void *ptr = slot->ptr;
    fmx_pool_unlock(locked);
#if defined(FMX_CONC_TEST_HOOK)
    fmx_conc_test_hook((int)kind);
#endif
    return ptr;
}

static void fmx_conc_release_borrow(int64_t h, FmxConcHandleKind kind) {
    uint32_t index = 0U;
    uint32_t generation = 0U;
    FmxConcHandleKind destroy_kind = kind;
    void *destroy_ptr = FERMIX_NULLPTR;
    int locked = fmx_pool_lock();
    if (fmx_conc_decode_handle(h, &index, &generation)
        && index < (uint32_t)g_fmx_conc_registry.len) {
        FmxConcSlot *slot = &g_fmx_conc_registry.slots[index];
        if (fmx_conc_slot_matches(slot, index, generation, kind)) {
            if (slot->in_flight > 0U) {
                slot->in_flight--;
            }
            if (slot->state == FMX_CONC_SLOT_CLOSING && slot->in_flight == 0U) {
                destroy_ptr = slot->ptr;
                destroy_kind = slot->kind;
                slot->ptr = FERMIX_NULLPTR;
                slot->kind = (FmxConcHandleKind)0;
                slot->state = FMX_CONC_SLOT_VACANT;
            }
        }
    }
    fmx_pool_unlock(locked);
    if (destroy_ptr != FERMIX_NULLPTR) {
        fmx_conc_destroy_payload(destroy_kind, destroy_ptr);
    }
}

static void *fmx_conc_lookup_held(int64_t h, FmxConcHandleKind kind, const char *invalid_msg) {
    uint32_t index = 0U;
    uint32_t generation = 0U;
    int locked = fmx_pool_lock();
    if (!fmx_conc_decode_handle(h, &index, &generation)
        || index >= (uint32_t)g_fmx_conc_registry.len) {
        fmx_pool_unlock(locked);
        fermix_trap(invalid_msg);
    }
    FmxConcSlot *slot = &g_fmx_conc_registry.slots[index];
    if (!fmx_conc_slot_matches(slot, index, generation, kind)
        || slot->state == FMX_CONC_SLOT_VACANT
        || slot->in_flight == 0U
        || slot->ptr == FERMIX_NULLPTR) {
        fmx_pool_unlock(locked);
        fermix_trap(invalid_msg);
    }
    void *ptr = slot->ptr;
    fmx_pool_unlock(locked);
    return ptr;
}

static void fmx_conc_free_handle(
    int64_t h,
    FmxConcHandleKind kind,
    const char *double_free_msg,
    void (*wake_inflight)(void *)
) {
    if (h == 0) {
        return;
    }
    uint32_t index = 0U;
    uint32_t generation = 0U;
    int locked = fmx_pool_lock();
    if (!fmx_conc_decode_handle(h, &index, &generation)
        || index >= (uint32_t)g_fmx_conc_registry.len) {
        fmx_pool_unlock(locked);
        fermix_trap(double_free_msg);
    }
    FmxConcSlot *slot = &g_fmx_conc_registry.slots[index];
    if (!fmx_conc_slot_matches(slot, index, generation, kind)
        || slot->state != FMX_CONC_SLOT_LIVE) {
        fmx_pool_unlock(locked);
        fermix_trap(double_free_msg);
    }
    slot->state = FMX_CONC_SLOT_CLOSING;
    void *destroy_ptr = FERMIX_NULLPTR;
    void *wake_ptr = FERMIX_NULLPTR;
    if (slot->in_flight == 0U) {
        destroy_ptr = slot->ptr;
        slot->ptr = FERMIX_NULLPTR;
        slot->kind = (FmxConcHandleKind)0;
        slot->state = FMX_CONC_SLOT_VACANT;
    } else if (wake_inflight != FERMIX_NULLPTR) {
        slot->in_flight++;
        wake_ptr = slot->ptr;
    }
    fmx_pool_unlock(locked);
    if (destroy_ptr != FERMIX_NULLPTR) {
        fmx_conc_destroy_payload(kind, destroy_ptr);
    } else if (wake_ptr != FERMIX_NULLPTR) {
        wake_inflight(wake_ptr);
        fmx_conc_release_borrow(h, kind);
    }
}

static void *fmx_conc_take_closing(int64_t h, FmxConcHandleKind kind) {
    if (h == 0) {
        return FERMIX_NULLPTR;
    }
    uint32_t index = 0U;
    uint32_t generation = 0U;
    int locked = fmx_pool_lock();
    if (!fmx_conc_decode_handle(h, &index, &generation)
        || index >= (uint32_t)g_fmx_conc_registry.len) {
        fmx_pool_unlock(locked);
        return FERMIX_NULLPTR;
    }
    FmxConcSlot *slot = &g_fmx_conc_registry.slots[index];
    if (!fmx_conc_slot_matches(slot, index, generation, kind)
        || slot->state != FMX_CONC_SLOT_LIVE) {
        fmx_pool_unlock(locked);
        return FERMIX_NULLPTR;
    }
    slot->state = FMX_CONC_SLOT_CLOSING;
    slot->in_flight++;
    void *ptr = slot->ptr;
    fmx_pool_unlock(locked);
    return ptr;
}

/* --- AtomicI64 --- */

#if FMX_HAVE_C11_ATOMICS
typedef struct FmxAtomicI64 {
    _Atomic int64_t value;
} FmxAtomicI64;

static FmxAtomicI64 *fmx_atomic_acquire(int64_t h) {
    return (FmxAtomicI64 *)fmx_conc_acquire(
        h,
        FMX_HANDLE_ATOMIC,
        "invalid or freed AtomicI64 handle"
    );
}

int64_t fmx_atomic_new(int64_t init) {
    FmxAtomicI64 *a = (FmxAtomicI64 *)fermix_xmalloc(sizeof(FmxAtomicI64));
    atomic_init(&a->value, init);
    return fmx_conc_register(a, FMX_HANDLE_ATOMIC);
}

int64_t fmx_atomic_load(int64_t h) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    int64_t result = atomic_load_explicit(&a->value, memory_order_seq_cst);
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
    return result;
}

void fmx_atomic_store(int64_t h, int64_t val) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    atomic_store_explicit(&a->value, val, memory_order_seq_cst);
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
}

int64_t fmx_atomic_fetch_add(int64_t h, int64_t delta) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    int64_t result = atomic_fetch_add_explicit(&a->value, delta, memory_order_seq_cst);
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
    return result;
}

int64_t fmx_atomic_fetch_sub(int64_t h, int64_t delta) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    int64_t result = atomic_fetch_sub_explicit(&a->value, delta, memory_order_seq_cst);
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
    return result;
}

int64_t fmx_atomic_cas(int64_t h, int64_t expected, int64_t desired) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    int64_t exp = expected;
    bool swapped = atomic_compare_exchange_strong_explicit(
        &a->value,
        &exp,
        desired,
        memory_order_seq_cst,
        memory_order_seq_cst
    );
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
    return swapped ? 1 : 0;
}
#elif defined(__GNUC__) || defined(__clang__)
typedef struct FmxAtomicI64 {
    int64_t value;
} FmxAtomicI64;

static FmxAtomicI64 *fmx_atomic_acquire(int64_t h) {
    return (FmxAtomicI64 *)fmx_conc_acquire(
        h,
        FMX_HANDLE_ATOMIC,
        "invalid or freed AtomicI64 handle"
    );
}

int64_t fmx_atomic_new(int64_t init) {
    FmxAtomicI64 *a = (FmxAtomicI64 *)fermix_xmalloc(sizeof(FmxAtomicI64));
    __atomic_store_n(&a->value, init, __ATOMIC_RELAXED);
    return fmx_conc_register(a, FMX_HANDLE_ATOMIC);
}

int64_t fmx_atomic_load(int64_t h) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    int64_t result = __atomic_load_n(&a->value, __ATOMIC_SEQ_CST);
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
    return result;
}

void fmx_atomic_store(int64_t h, int64_t val) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    __atomic_store_n(&a->value, val, __ATOMIC_SEQ_CST);
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
}

int64_t fmx_atomic_fetch_add(int64_t h, int64_t delta) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    int64_t result = __atomic_fetch_add(&a->value, delta, __ATOMIC_SEQ_CST);
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
    return result;
}

int64_t fmx_atomic_fetch_sub(int64_t h, int64_t delta) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    int64_t result = __atomic_fetch_sub(&a->value, delta, __ATOMIC_SEQ_CST);
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
    return result;
}

int64_t fmx_atomic_cas(int64_t h, int64_t expected, int64_t desired) {
    FmxAtomicI64 *a = fmx_atomic_acquire(h);
    int64_t exp = expected;
    bool swapped = __atomic_compare_exchange_n(
        &a->value,
        &exp,
        desired,
        false,
        __ATOMIC_SEQ_CST,
        __ATOMIC_SEQ_CST
    );
    fmx_conc_release_borrow(h, FMX_HANDLE_ATOMIC);
    return swapped ? 1 : 0;
}
#else
#error "FmxAtomicI64 requires C11 atomics or GCC/Clang __atomic builtins"
#endif

void fmx_atomic_free(int64_t h) {
    fmx_conc_free_handle(
        h,
        FMX_HANDLE_ATOMIC,
        "invalid or double-freed AtomicI64 handle",
        FERMIX_NULLPTR
    );
}

/* --- MutexI64 --- */

typedef struct FmxMutexI64 {
#if defined(_WIN32)
    CRITICAL_SECTION lock;
#else
    pthread_mutex_t lock;
#endif
    int64_t value;
} FmxMutexI64;

static FmxMutexI64 *fmx_mutex_acquire(int64_t h) {
    return (FmxMutexI64 *)fmx_conc_acquire(
        h,
        FMX_HANDLE_MUTEX,
        "invalid or freed MutexI64 handle"
    );
}

int64_t fmx_mutex_new(int64_t init) {
    FmxMutexI64 *m = (FmxMutexI64 *)fermix_xmalloc(sizeof(FmxMutexI64));
#if defined(_WIN32)
    InitializeCriticalSection(&m->lock);
#else
    if (pthread_mutex_init(&m->lock, FERMIX_NULLPTR) != 0) {
        free(m);
        fermix_trap("pthread_mutex_init failed");
    }
#endif
    m->value = init;
    return fmx_conc_register(m, FMX_HANDLE_MUTEX);
}

int64_t fmx_mutex_lock_get(int64_t h) {
    FmxMutexI64 *m = fmx_mutex_acquire(h);
#if defined(_WIN32)
    EnterCriticalSection(&m->lock);
#else
    if (pthread_mutex_lock(&m->lock) != 0) {
        fmx_conc_release_borrow(h, FMX_HANDLE_MUTEX);
        fermix_trap("pthread_mutex_lock failed");
    }
#endif
    return m->value;
}

void fmx_mutex_set_unlock(int64_t h, int64_t val) {
    FmxMutexI64 *m = (FmxMutexI64 *)fmx_conc_lookup_held(
        h,
        FMX_HANDLE_MUTEX,
        "invalid or freed MutexI64 handle"
    );
    m->value = val;
    int unlock_failed = 0;
#if defined(_WIN32)
    LeaveCriticalSection(&m->lock);
#else
    unlock_failed = pthread_mutex_unlock(&m->lock) != 0;
#endif
    fmx_conc_release_borrow(h, FMX_HANDLE_MUTEX);
    if (unlock_failed) {
        fermix_trap("pthread_mutex_unlock failed");
    }
}

int64_t fmx_mutex_with_add(int64_t h, int64_t delta) {
    FmxMutexI64 *m = fmx_mutex_acquire(h);
#if defined(_WIN32)
    EnterCriticalSection(&m->lock);
#else
    if (pthread_mutex_lock(&m->lock) != 0) {
        fmx_conc_release_borrow(h, FMX_HANDLE_MUTEX);
        fermix_trap("pthread_mutex_lock failed");
    }
#endif
    int64_t next = (int64_t)((uint64_t)m->value + (uint64_t)delta);
    m->value = next;
    int unlock_failed = 0;
#if defined(_WIN32)
    LeaveCriticalSection(&m->lock);
#else
    unlock_failed = pthread_mutex_unlock(&m->lock) != 0;
#endif
    fmx_conc_release_borrow(h, FMX_HANDLE_MUTEX);
    if (unlock_failed) {
        fermix_trap("pthread_mutex_unlock failed");
    }
    return next;
}

void fmx_mutex_free(int64_t h) {
    fmx_conc_free_handle(
        h,
        FMX_HANDLE_MUTEX,
        "invalid or double-freed MutexI64 handle",
        FERMIX_NULLPTR
    );
}

/* --- ChannelI64 --- */

typedef struct FmxChannelI64 {
#if defined(_WIN32)
    CRITICAL_SECTION lock;
    CONDITION_VARIABLE not_full;
    CONDITION_VARIABLE not_empty;
#else
    pthread_mutex_t lock;
    pthread_cond_t not_full;
    pthread_cond_t not_empty;
#endif
    int64_t *buf;
    size_t cap;
    size_t head;
    size_t tail;
    size_t count;
    bool closed;
} FmxChannelI64;

static FmxChannelI64 *fmx_chan_acquire(int64_t h) {
    return (FmxChannelI64 *)fmx_conc_acquire(
        h,
        FMX_HANDLE_CHANNEL,
        "invalid or freed ChannelI64 handle"
    );
}

int64_t fmx_chan_new(int64_t capacity) {
    size_t cap = (capacity < 1) ? 1 : (size_t)capacity;
    size_t bytes = fermix_checked_mul(cap, sizeof(int64_t), "ChannelI64 buffer overflow");

    FmxChannelI64 *ch = (FmxChannelI64 *)fermix_xmalloc(sizeof(FmxChannelI64));
    int64_t *buf = (int64_t *)fermix_xmalloc(bytes);

#if defined(_WIN32)
    InitializeCriticalSection(&ch->lock);
    InitializeConditionVariable(&ch->not_full);
    InitializeConditionVariable(&ch->not_empty);
#else
    if (pthread_mutex_init(&ch->lock, FERMIX_NULLPTR) != 0) {
        free(buf);
        free(ch);
        fermix_trap("ChannelI64 pthread_mutex_init failed");
    }
    if (pthread_cond_init(&ch->not_full, FERMIX_NULLPTR) != 0) {
        (void)pthread_mutex_destroy(&ch->lock);
        free(buf);
        free(ch);
        fermix_trap("ChannelI64 pthread_cond_init(not_full) failed");
    }
    if (pthread_cond_init(&ch->not_empty, FERMIX_NULLPTR) != 0) {
        (void)pthread_cond_destroy(&ch->not_full);
        (void)pthread_mutex_destroy(&ch->lock);
        free(buf);
        free(ch);
        fermix_trap("ChannelI64 pthread_cond_init(not_empty) failed");
    }
#endif

    ch->buf = buf;
    ch->cap = cap;
    ch->head = 0;
    ch->tail = 0;
    ch->count = 0;
    ch->closed = false;
    return fmx_conc_register(ch, FMX_HANDLE_CHANNEL);
}

int64_t fmx_chan_send(int64_t h, int64_t val) {
    FmxChannelI64 *ch = fmx_chan_acquire(h);
    int64_t result = 1;
#if defined(_WIN32)
    EnterCriticalSection(&ch->lock);
    while (ch->count == ch->cap && !ch->closed) {
        (void)SleepConditionVariableCS(&ch->not_full, &ch->lock, INFINITE);
    }
    if (ch->closed) {
        result = 0;
    } else {
        ch->buf[ch->tail] = val;
        ch->tail = (ch->tail + 1) % ch->cap;
        ch->count++;
        WakeConditionVariable(&ch->not_empty);
    }
    LeaveCriticalSection(&ch->lock);
#else
    if (pthread_mutex_lock(&ch->lock) != 0) {
        fmx_conc_release_borrow(h, FMX_HANDLE_CHANNEL);
        fermix_trap("ChannelI64 pthread_mutex_lock failed");
    }
    while (ch->count == ch->cap && !ch->closed) {
        if (pthread_cond_wait(&ch->not_full, &ch->lock) != 0) {
            (void)pthread_mutex_unlock(&ch->lock);
            fmx_conc_release_borrow(h, FMX_HANDLE_CHANNEL);
            fermix_trap("ChannelI64 pthread_cond_wait(not_full) failed");
        }
    }
    if (ch->closed) {
        result = 0;
    } else {
        ch->buf[ch->tail] = val;
        ch->tail = (ch->tail + 1) % ch->cap;
        ch->count++;
        (void)pthread_cond_signal(&ch->not_empty);
    }
    (void)pthread_mutex_unlock(&ch->lock);
#endif
    fmx_conc_release_borrow(h, FMX_HANDLE_CHANNEL);
    return result;
}

int64_t fmx_chan_recv_opt(int64_t h, int64_t *out_val) {
    FmxChannelI64 *ch = fmx_chan_acquire(h);
    int64_t result = 1;
    int64_t val = 0;
#if defined(_WIN32)
    EnterCriticalSection(&ch->lock);
    while (ch->count == 0 && !ch->closed) {
        (void)SleepConditionVariableCS(&ch->not_empty, &ch->lock, INFINITE);
    }
    if (ch->count == 0 && ch->closed) {
        result = 0;
    } else {
        val = ch->buf[ch->head];
        ch->head = (ch->head + 1) % ch->cap;
        ch->count--;
        WakeConditionVariable(&ch->not_full);
    }
    LeaveCriticalSection(&ch->lock);
#else
    if (pthread_mutex_lock(&ch->lock) != 0) {
        fmx_conc_release_borrow(h, FMX_HANDLE_CHANNEL);
        fermix_trap("ChannelI64 pthread_mutex_lock failed");
    }
    while (ch->count == 0 && !ch->closed) {
        if (pthread_cond_wait(&ch->not_empty, &ch->lock) != 0) {
            (void)pthread_mutex_unlock(&ch->lock);
            fmx_conc_release_borrow(h, FMX_HANDLE_CHANNEL);
            fermix_trap("ChannelI64 pthread_cond_wait(not_empty) failed");
        }
    }
    if (ch->count == 0 && ch->closed) {
        result = 0;
    } else {
        val = ch->buf[ch->head];
        ch->head = (ch->head + 1) % ch->cap;
        ch->count--;
        (void)pthread_cond_signal(&ch->not_full);
    }
    (void)pthread_mutex_unlock(&ch->lock);
#endif
    if (out_val != FERMIX_NULLPTR) {
        *out_val = (result == 0) ? 0 : val;
    }
    fmx_conc_release_borrow(h, FMX_HANDLE_CHANNEL);
    return result;
}

int64_t fmx_chan_recv(int64_t h) {
    int64_t val = 0;
    if (fmx_chan_recv_opt(h, &val) == 0) {
        return 0;
    }
    return val;
}

static void fmx_chan_close_locked(FmxChannelI64 *ch, const char *lock_failed_msg) {
#if defined(_WIN32)
    (void)lock_failed_msg;
    EnterCriticalSection(&ch->lock);
    ch->closed = true;
    WakeAllConditionVariable(&ch->not_empty);
    WakeAllConditionVariable(&ch->not_full);
    LeaveCriticalSection(&ch->lock);
#else
    if (pthread_mutex_lock(&ch->lock) != 0) {
        fermix_trap(lock_failed_msg);
    }
    ch->closed = true;
    (void)pthread_cond_broadcast(&ch->not_empty);
    (void)pthread_cond_broadcast(&ch->not_full);
    (void)pthread_mutex_unlock(&ch->lock);
#endif
}

static void fmx_chan_wake_for_free(void *ptr) {
    fmx_chan_close_locked((FmxChannelI64 *)ptr, "ChannelI64 pthread_mutex_lock failed");
}

void fmx_chan_close(int64_t h) {
    FmxChannelI64 *ch = fmx_chan_acquire(h);
    fmx_chan_close_locked(ch, "ChannelI64 pthread_mutex_lock failed");
    fmx_conc_release_borrow(h, FMX_HANDLE_CHANNEL);
}

void fmx_chan_free(int64_t h) {
    fmx_conc_free_handle(
        h,
        FMX_HANDLE_CHANNEL,
        "invalid or double-freed ChannelI64 handle",
        fmx_chan_wake_for_free
    );
}

/* --- OS Threads (Spawn) --- */

#ifndef FERMIX_ABI_HEADER_DEFINED
#define FERMIX_ABI_HEADER_DEFINED
#define FERMIX_ABI_MAGIC UINT32_C(0x464D5831)
#define FERMIX_ABI_MAJOR 1U
#define FERMIX_ABI_HEADER_BYTES 16U
typedef struct FmxAbiHeader {
    uint32_t abi_magic;
    uint16_t abi_major;
    uint16_t abi_minor;
    uint32_t struct_bytes;
    uint32_t flags;
} FmxAbiHeader;
#endif
#ifndef FERMIX_ABI_FLAG_COMPAT_MASK
#define FERMIX_ABI_FLAG_COMPAT_MASK UINT32_C(0x0000FFFF)
#endif
#ifndef FERMIX_ABI_FLAG_INCOMPAT_MASK
#define FERMIX_ABI_FLAG_INCOMPAT_MASK UINT32_C(0xFFFF0000)
#endif

typedef struct FmxClosureVTable {
    FmxAbiHeader header;
    void (*drop)(void *env);
} FmxClosureVTable;

typedef struct FmxClosureVTable_i64_unit {
    FmxAbiHeader header;
    void (*drop)(void *env);
    void (*call)(void *env, int64_t arg);
} FmxClosureVTable_i64_unit;

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(offsetof(FmxClosureVTable_i64_unit, header) == 0, "FmxClosureVTable_i64_unit header offset");
_Static_assert(offsetof(FmxClosureVTable_i64_unit, drop) == 16, "FmxClosureVTable_i64_unit drop offset");
_Static_assert(offsetof(FmxClosureVTable_i64_unit, call) == 16U + sizeof(void (*)(void *)), "FmxClosureVTable_i64_unit call offset");
_Static_assert(sizeof(FmxClosureVTable_i64_unit) == 16U + 2U * sizeof(void (*)(void *)), "FmxClosureVTable_i64_unit size");
#endif

typedef struct FmxOwnedClosure {
    void *env;
    const FmxClosureVTable *vtable;
} FmxOwnedClosure;

typedef struct FmxThreadTask {
    void (*fn)(int64_t);
    int64_t arg;
} FmxThreadTask;

typedef struct FmxThreadHandle {
#if defined(_WIN32)
    HANDLE handle;
#else
    pthread_t thread;
#endif
} FmxThreadHandle;

static void fmx_conc_destroy_payload(FmxConcHandleKind kind, void *ptr) {
    switch (kind) {
        case FMX_HANDLE_ATOMIC:
            free(ptr);
            break;
        case FMX_HANDLE_MUTEX: {
            FmxMutexI64 *m = (FmxMutexI64 *)ptr;
#if defined(_WIN32)
            DeleteCriticalSection(&m->lock);
#else
            (void)pthread_mutex_destroy(&m->lock);
#endif
            free(m);
            break;
        }
        case FMX_HANDLE_CHANNEL: {
            FmxChannelI64 *ch = (FmxChannelI64 *)ptr;
#if defined(_WIN32)
            DeleteCriticalSection(&ch->lock);
#else
            (void)pthread_cond_destroy(&ch->not_empty);
            (void)pthread_cond_destroy(&ch->not_full);
            (void)pthread_mutex_destroy(&ch->lock);
#endif
            free(ch->buf);
            free(ch);
            break;
        }
        case FMX_HANDLE_THREAD:
            free(ptr);
            break;
    }
}

#if defined(_WIN32)
static DWORD WINAPI fmx_thread_trampoline(LPVOID raw) {
    FmxThreadTask *task = (FmxThreadTask *)raw;
    void (*fn)(int64_t) = task->fn;
    int64_t arg = task->arg;
    free(task);
    if (fn != FERMIX_NULLPTR) {
        fn(arg);
    }
    return 0;
}
#else
static void *fmx_thread_trampoline(void *raw) {
    FmxThreadTask *task = (FmxThreadTask *)raw;
    void (*fn)(int64_t) = task->fn;
    int64_t arg = task->arg;
    free(task);
    if (fn != FERMIX_NULLPTR) {
        fn(arg);
    }
    return FERMIX_NULLPTR;
}
#endif

int64_t fmx_thread_spawn_i64(void (*fn)(int64_t), int64_t arg) {
    if (fn == FERMIX_NULLPTR) {
        fermix_trap("null thread entry function");
    }
    FmxThreadTask *task = (FmxThreadTask *)fermix_xmalloc(sizeof(FmxThreadTask));
    task->fn = fn;
    task->arg = arg;

    FmxThreadHandle *th = (FmxThreadHandle *)fermix_xmalloc(sizeof(FmxThreadHandle));
    fmx_mark_multithreaded();
#if defined(_WIN32)
    th->handle = CreateThread(FERMIX_NULLPTR, 0, fmx_thread_trampoline, task, 0, FERMIX_NULLPTR);
    if (th->handle == FERMIX_NULLPTR) {
        free(task);
        free(th);
        fermix_trap("CreateThread failed");
    }
#else
    if (pthread_create(&th->thread, FERMIX_NULLPTR, fmx_thread_trampoline, task) != 0) {
        free(task);
        free(th);
        fermix_trap("pthread_create failed");
    }
#endif
    return fmx_conc_register(th, FMX_HANDLE_THREAD);
}

int64_t fmx_thread_join(int64_t tid) {
    FmxThreadHandle *th = (FmxThreadHandle *)fmx_conc_take_closing(tid, FMX_HANDLE_THREAD);
    if (th == FERMIX_NULLPTR) {
        return -1;
    }
#if defined(_WIN32)
    DWORD rc = WaitForSingleObject(th->handle, INFINITE);
    (void)CloseHandle(th->handle);
    fmx_conc_release_borrow(tid, FMX_HANDLE_THREAD);
    return (rc == WAIT_OBJECT_0) ? 0 : -1;
#else
    int rc = pthread_join(th->thread, FERMIX_NULLPTR);
    fmx_conc_release_borrow(tid, FMX_HANDLE_THREAD);
    return (rc == 0) ? 0 : -1;
#endif
}

typedef struct FmxOwnedThreadTask {
    FmxOwnedClosure closure;
    int64_t arg;
} FmxOwnedThreadTask;

#if defined(_WIN32)
static DWORD WINAPI fmx_thread_owned_trampoline(LPVOID raw) {
    FmxOwnedThreadTask *task = (FmxOwnedThreadTask *)raw;
    if (task->closure.vtable != FERMIX_NULLPTR) {
        const FmxClosureVTable_i64_unit *vt = (const FmxClosureVTable_i64_unit *)task->closure.vtable;
        if (vt->header.abi_magic != FERMIX_ABI_MAGIC ||
            vt->header.abi_major != FERMIX_ABI_MAJOR ||
            (vt->header.flags & FERMIX_ABI_FLAG_INCOMPAT_MASK) != 0U ||
            vt->header.struct_bytes < (uint32_t)sizeof(FmxClosureVTable_i64_unit)) {
            fermix_trap("invalid owned closure vtable header");
        }
        if (vt->call != FERMIX_NULLPTR) {
            vt->call(task->closure.env, task->arg);
        }
        if (task->closure.env != FERMIX_NULLPTR && vt->drop != FERMIX_NULLPTR) {
            vt->drop(task->closure.env);
        }
    }
    free(task);
    return 0;
}
#else
static void *fmx_thread_owned_trampoline(void *raw) {
    FmxOwnedThreadTask *task = (FmxOwnedThreadTask *)raw;
    if (task->closure.vtable != FERMIX_NULLPTR) {
        const FmxClosureVTable_i64_unit *vt = (const FmxClosureVTable_i64_unit *)task->closure.vtable;
        if (vt->header.abi_magic != FERMIX_ABI_MAGIC ||
            vt->header.abi_major != FERMIX_ABI_MAJOR ||
            (vt->header.flags & FERMIX_ABI_FLAG_INCOMPAT_MASK) != 0U ||
            vt->header.struct_bytes < (uint32_t)sizeof(FmxClosureVTable_i64_unit)) {
            fermix_trap("invalid owned closure vtable header");
        }
        if (vt->call != FERMIX_NULLPTR) {
            vt->call(task->closure.env, task->arg);
        }
        if (task->closure.env != FERMIX_NULLPTR && vt->drop != FERMIX_NULLPTR) {
            vt->drop(task->closure.env);
        }
    }
    free(task);
    return FERMIX_NULLPTR;
}
#endif

int64_t fmx_thread_spawn_owned(FmxOwnedClosure closure, int64_t arg) {
    const FmxClosureVTable_i64_unit *vt = (const FmxClosureVTable_i64_unit *)closure.vtable;
    if (vt == FERMIX_NULLPTR ||
        vt->header.abi_magic != FERMIX_ABI_MAGIC ||
        vt->header.abi_major != FERMIX_ABI_MAJOR ||
        (vt->header.flags & FERMIX_ABI_FLAG_INCOMPAT_MASK) != 0U ||
        vt->header.struct_bytes < (uint32_t)sizeof(FmxClosureVTable_i64_unit) ||
        vt->call == FERMIX_NULLPTR) {
        fermix_trap("invalid owned closure thread entry");
    }
    FmxOwnedThreadTask *task = (FmxOwnedThreadTask *)fermix_xmalloc(sizeof(FmxOwnedThreadTask));
    task->closure = closure;
    task->arg = arg;

    FmxThreadHandle *th = (FmxThreadHandle *)fermix_xmalloc(sizeof(FmxThreadHandle));
    fmx_mark_multithreaded();
#if defined(_WIN32)
    th->handle = CreateThread(FERMIX_NULLPTR, 0, fmx_thread_owned_trampoline, task, 0, FERMIX_NULLPTR);
    if (th->handle == FERMIX_NULLPTR) {
        free(task);
        free(th);
        fermix_trap("CreateThread failed");
    }
#else
    if (pthread_create(&th->thread, FERMIX_NULLPTR, fmx_thread_owned_trampoline, task) != 0) {
        free(task);
        free(th);
        fermix_trap("pthread_create failed");
    }
#endif
    return fmx_conc_register(th, FMX_HANDLE_THREAD);
}

#if !FMX_HAVE_C11_ATOMICS
typedef struct FmxI64AlignProbe_ {
    char c;
    int64_t v;
} FmxI64AlignProbe_;
#endif

int64_t fmx_arc_ref_add(int64_t ref_addr, int64_t delta) {
#if FMX_HAVE_C11_ATOMICS
    if (ref_addr == 0 || ((uintptr_t)ref_addr % _Alignof(_Atomic int64_t)) != 0) {
        fermix_trap("invalid Arc refcount address");
    }
    _Atomic int64_t *refs = (_Atomic int64_t *)(uintptr_t)ref_addr;
    return atomic_fetch_add_explicit(refs, delta, memory_order_acq_rel);
#elif defined(__GNUC__) || defined(__clang__)
    if (ref_addr == 0 || ((uintptr_t)ref_addr % offsetof(FmxI64AlignProbe_, v)) != 0) {
        fermix_trap("invalid Arc refcount address");
    }
    int64_t *refs = (int64_t *)(uintptr_t)ref_addr;
    return __atomic_fetch_add(refs, delta, __ATOMIC_ACQ_REL);
#else
#error "fmx_arc_ref_add requires C11 atomics or GCC/Clang __atomic builtins"
#endif
}
#endif /* !FMX_STD_IS_FREESTANDING */
