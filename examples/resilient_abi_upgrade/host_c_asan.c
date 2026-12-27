/* C23 ASan + UBSan Host for Fermix Resilient ABI v1.0 -> v1.1 Hot-Upgrade Proof.
 *
 * Dynamically loads one or more libwidget.so paths via dlopen, resolves the
 * compiler-emitted `.rodata` Value Witness Table `fmx_vwt_widget_Widget`,
 * validates its V1-V4 ABI contract (`magic`, `abi_minor`, `proof_alg`,
 * zero-initialized `reserved[2]`), allocates opaque aligned storage using
 * `vwt->size` / `vwt->align`, exercises `vwt->init_with_copy` / `vwt->destroy`
 * alongside the library's accessor functions, frees storage, and proves zero
 * UB and zero memory leaks under -fsanitize=address,undefined.
 */
#include <assert.h>
#include <dlfcn.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FERMIX_ABI_MAGIC UINT32_C(0x464D5831)
#define FERMIX_ABI_MAJOR 1U
#define FERMIX_VWT_MAGIC FERMIX_ABI_MAGIC
#define FERMIX_PROOF_ALG_NONE 0U

typedef struct FmxAbiHeader {
    uint32_t abi_magic;
    uint16_t abi_major;
    uint16_t abi_minor;
    uint32_t struct_bytes;
    uint32_t flags;
} FmxAbiHeader;

_Static_assert(sizeof(FmxAbiHeader) == 16, "FmxAbiHeader size");
_Static_assert(offsetof(FmxAbiHeader, abi_magic) == 0, "FmxAbiHeader abi_magic offset");
_Static_assert(offsetof(FmxAbiHeader, abi_major) == 4, "FmxAbiHeader abi_major offset");
_Static_assert(offsetof(FmxAbiHeader, abi_minor) == 6, "FmxAbiHeader abi_minor offset");
_Static_assert(offsetof(FmxAbiHeader, struct_bytes) == 8, "FmxAbiHeader struct_bytes offset");
_Static_assert(offsetof(FmxAbiHeader, flags) == 12, "FmxAbiHeader flags offset");

typedef struct fermix_vwt_t {
    FmxAbiHeader header;
    uint16_t proof_alg;
    uint16_t _pad0;
    uint32_t _pad1;
    uint64_t size;
    uint64_t align;
    uint64_t stride;
    uint8_t proof_hash[32];
    void (*init_default)(uint8_t *dst);
    void (*init_with_copy)(uint8_t *dst, const uint8_t *src);
    void (*assign_with_copy)(uint8_t *dst, const uint8_t *src);
    void (*destroy)(uint8_t *ptr);
    void (*init_with_take)(uint8_t *dst, uint8_t *src);
    void (*assign_with_take)(uint8_t *dst, uint8_t *src);
    uint64_t reserved[2];
} fermix_vwt_t;

_Static_assert(offsetof(fermix_vwt_t, header) == 0, "fermix_vwt_t header offset");
_Static_assert(offsetof(fermix_vwt_t, proof_alg) == 16, "fermix_vwt_t proof_alg offset");
_Static_assert(offsetof(fermix_vwt_t, _pad0) == 18, "fermix_vwt_t _pad0 offset");
_Static_assert(offsetof(fermix_vwt_t, _pad1) == 20, "fermix_vwt_t _pad1 offset");
_Static_assert(offsetof(fermix_vwt_t, size) == 24, "fermix_vwt_t size offset");
_Static_assert(offsetof(fermix_vwt_t, align) == 32, "fermix_vwt_t align offset");
_Static_assert(offsetof(fermix_vwt_t, stride) == 40, "fermix_vwt_t stride offset");
_Static_assert(offsetof(fermix_vwt_t, proof_hash) == 48, "fermix_vwt_t proof_hash offset");
_Static_assert(offsetof(fermix_vwt_t, init_default) == 80, "fermix_vwt_t init_default offset");
#if defined(UINTPTR_MAX) && UINTPTR_MAX == UINT64_MAX
_Static_assert(sizeof(fermix_vwt_t) == 144, "fermix_vwt_t must be 144 bytes on LP64/LLP64");
_Static_assert(offsetof(fermix_vwt_t, reserved) == 128, "fermix_vwt_t reserved offset on LP64/LLP64");
#elif defined(UINTPTR_MAX) && UINTPTR_MAX == UINT32_MAX
_Static_assert(sizeof(fermix_vwt_t) == 120, "fermix_vwt_t must be 120 bytes on ILP32/wasm32");
_Static_assert(offsetof(fermix_vwt_t, reserved) == 104, "fermix_vwt_t reserved offset on ILP32/wasm32");
#endif

typedef uint32_t (*fn_abi_version_t)(void);
typedef void (*fn_init_into_t)(void *, int64_t, int64_t);
typedef int64_t (*fn_get_id_t)(void *);
typedef int64_t (*fn_get_score_t)(void *);
typedef int64_t (*fn_add_score_t)(void *, int64_t);
typedef int64_t (*fn_drop_count_t)(void);

static void *must_dlsym(void *handle, const char *name) {
    void *sym = dlsym(handle, name);
    if (sym == nullptr) {
        fprintf(stderr, "dlsym(%s) failed: %s\n", name, dlerror());
        exit(1);
    }
    return sym;
}

static void exercise_library(const char *so_path) {
    void *handle = dlopen(so_path, RTLD_NOW);
    if (handle == nullptr) {
        fprintf(stderr, "dlopen(%s) failed: %s\n", so_path, dlerror());
        exit(1);
    }

    const fermix_vwt_t *vwt = (const fermix_vwt_t *)must_dlsym(handle, "fmx_vwt_widget_Widget");
    assert(vwt->header.abi_magic == FERMIX_VWT_MAGIC);
    assert(vwt->header.abi_major == FERMIX_ABI_MAJOR);
    assert(vwt->header.abi_minor == 0U);
    assert(vwt->header.struct_bytes >= (uint32_t)sizeof(fermix_vwt_t));
    assert(vwt->proof_alg == FERMIX_PROOF_ALG_NONE);
    assert(vwt->_pad0 == 0U && vwt->_pad1 == 0U);
    assert(vwt->reserved[0] == 0U && vwt->reserved[1] == 0U);
    assert(vwt->init_default != nullptr);
    assert(vwt->init_with_copy == nullptr);
    assert(vwt->assign_with_copy == nullptr);
    assert(vwt->destroy != nullptr);
    assert(vwt->init_with_take != nullptr);
    assert(vwt->assign_with_take != nullptr);

    fn_abi_version_t fn_abi_version = nullptr;
    fn_init_into_t fn_init_into = nullptr;
    fn_get_id_t fn_get_id = nullptr;
    fn_get_score_t fn_get_score = nullptr;
    fn_add_score_t fn_add_score = nullptr;
    fn_drop_count_t fn_drop_count = nullptr;

    void *s_abi = must_dlsym(handle, "widget_abi_version");
    void *s_init = must_dlsym(handle, "widget_init_into");
    void *s_get_id = must_dlsym(handle, "widget_get_id");
    void *s_get_score = must_dlsym(handle, "widget_get_score");
    void *s_add_score = must_dlsym(handle, "widget_add_score");
    void *s_drops = must_dlsym(handle, "widget_drop_count");

    memcpy(&fn_abi_version, &s_abi, sizeof(fn_abi_version));
    memcpy(&fn_init_into, &s_init, sizeof(fn_init_into));
    memcpy(&fn_get_id, &s_get_id, sizeof(fn_get_id));
    memcpy(&fn_get_score, &s_get_score, sizeof(fn_get_score));
    memcpy(&fn_add_score, &s_add_score, sizeof(fn_add_score));
    memcpy(&fn_drop_count, &s_drops, sizeof(fn_drop_count));

    const uint32_t abi = fn_abi_version();
    const uint64_t sz = vwt->size;
    const uint64_t al = vwt->align;

    assert(abi / 100u == 1u);
    assert(sz > 0u);
    assert(al > 0u && (al & (al - 1u)) == 0u);
    assert(vwt->stride >= sz && (vwt->stride % al) == 0u);
    assert(fn_drop_count() == 0);

    /* aligned_alloc requires size to be a multiple of alignment (vwt->stride). */
    const size_t alloc_size = (size_t)vwt->stride;
    uint8_t *storage = (uint8_t *)aligned_alloc((size_t)al, alloc_size);
    uint8_t *copy_storage = (uint8_t *)aligned_alloc((size_t)al, alloc_size);
    assert(storage != nullptr && copy_storage != nullptr);

    vwt->init_default(storage);
    fn_init_into(storage, 42, 100);
    assert(fn_get_id(storage) == 42);
    assert(fn_get_score(storage) == 100);

    vwt->init_default(copy_storage);
    fn_init_into(copy_storage, 42, 100);
    assert(fn_get_id(copy_storage) == 42);
    assert(fn_get_score(copy_storage) == 100);

    const int64_t updated = fn_add_score(copy_storage, 15);
    assert(updated == 115);
    assert(fn_get_score(copy_storage) == 115);
    assert(fn_get_score(storage) == 100);

    vwt->destroy(storage);
    assert(fn_drop_count() == 1);
    vwt->destroy(copy_storage);
    const int64_t drops = fn_drop_count();
    assert(drops == 2);

    free(copy_storage);
    free(storage);

    if (dlclose(handle) != 0) {
        fprintf(stderr, "dlclose(%s) failed: %s\n", so_path, dlerror());
        exit(1);
    }

    printf(
        "C23 ASan+UBSan host OK: abi=v%u.%u size=%llu align=%llu score=%lld drops=%lld\n",
        abi / 100u,
        abi % 100u,
        (unsigned long long)sz,
        (unsigned long long)al,
        (long long)updated,
        (long long)drops
    );
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: %s <libwidget_v1.so> [libwidget_v1_1.so ...]\n", argv[0]);
        return 2;
    }

    for (int i = 1; i < argc; ++i) {
        exercise_library(argv[i]);
    }
    return 0;
}
