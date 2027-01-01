#ifndef FERMIX_ABI_H
#define FERMIX_ABI_H

/*
 * FMX1 Tier 1 C ABI Extensibility Header & Runtime Validators.
 *
 * Strictly portable across C89 (-std=c89 -pedantic -Wall -Wextra),
 * C99, C11, C17, C23, and C++ on GCC, Clang, and MSVC.
 * Zero hosted libc dependencies (freestanding-safe).
 */

#include <stddef.h>
#include <stdint.h>

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 199901L
#define FMX_ABI_INLINE static inline
#elif defined(__cplusplus)
#define FMX_ABI_INLINE static inline
#elif defined(__GNUC__) || defined(__clang__)
#define FMX_ABI_INLINE static __inline__
#elif defined(_MSC_VER)
#define FMX_ABI_INLINE static __inline
#else
#define FMX_ABI_INLINE static
#endif

#if defined(__cplusplus)
extern "C" {
#endif

/* =========================================================================
 * FMX1 ABI Header & Compatibility / Incompatibility Flag Bits
 * ========================================================================= */

#ifndef FERMIX_ABI_HEADER_DEFINED
#define FERMIX_ABI_HEADER_DEFINED
#define FERMIX_ABI_MAGIC ((uint32_t)0x464D5831u)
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
#define FERMIX_ABI_FLAG_COMPAT_MASK ((uint32_t)0x0000FFFFu)
#endif
#ifndef FERMIX_ABI_FLAG_INCOMPAT_MASK
#define FERMIX_ABI_FLAG_INCOMPAT_MASK ((uint32_t)0xFFFF0000u)
#endif

/* High-16 FmxAbiHeader.flags INCOMPAT bit constants (fail-closed polarity). */
#define FMX_ABI_INCOMPAT_REQUIRES_SIMD ((uint32_t)(1u << 16))
#define FMX_ABI_INCOMPAT_VEC128        ((uint32_t)(1u << 17))
#define FMX_ABI_INCOMPAT_TABLE64       ((uint32_t)(1u << 18))
#define FMX_ABI_INCOMPAT_HAS_EXT_CHAIN ((uint32_t)(1u << 19))
#define FMX_ABI_INCOMPAT_REQ_EXT_CHAIN ((uint32_t)(1u << 20))
#define FMX_ABI_INCOMPAT_MASK          ((uint32_t)0xFFFF0000u)

/* =========================================================================
 * fermix_trap_code Partition Ranges
 * ========================================================================= */

#define FMX_TRAP_RANGE_CORE_BASE   ((uint32_t)0x0000u)
#define FMX_TRAP_RANGE_CORE_END    ((uint32_t)0x00FFu)
#define FMX_TRAP_RANGE_ABI_BASE    ((uint32_t)0x0100u)
#define FMX_TRAP_RANGE_ABI_END     ((uint32_t)0x01FFu)
#define FMX_TRAP_RANGE_KERNEL_BASE ((uint32_t)0x0200u)
#define FMX_TRAP_RANGE_KERNEL_END  ((uint32_t)0x02FFu)
#define FMX_TRAP_RANGE_FPGA_BASE   ((uint32_t)0x0300u)
#define FMX_TRAP_RANGE_FPGA_END    ((uint32_t)0x03FFu)
#define FMX_TRAP_RANGE_EXP_BASE    ((uint32_t)0x8000u)
#define FMX_TRAP_RANGE_EXP_END     ((uint32_t)0xFFFFu)

/* =========================================================================
 * Provenance-Safe Extension Chain (FmxExtHeader)
 * ========================================================================= */

/* 'F','M','X','E' in little-endian. */
#define FMX_EXT_MAGIC           ((uint32_t)0x45584D46u)
#define FMX_EXT_CRITICAL_BIT    ((uint32_t)0x80000000u)
#define FMX_EXT_MAX_NODES       16U
#define FMX_EXT_MAX_TOTAL_BYTES ((uint32_t)4096u)

/* 8 reserved post-1.0 extension IDs (IDs only; no premature struct bodies). */
#define FMX_EXT_ID_SIMD_DISPATCH ((uint32_t)1u)
#define FMX_EXT_ID_ASSOC_VWT     ((uint32_t)2u)
#define FMX_EXT_ID_ENUM_LAYOUT   ((uint32_t)3u)
#define FMX_EXT_ID_CAP_WITNESS   ((uint32_t)4u)
#define FMX_EXT_ID_ALLOC_VTABLE  ((uint32_t)5u)
#define FMX_EXT_ID_ASYNC_SHIM    ((uint32_t)6u)
#define FMX_EXT_ID_DMA_DESC      ((uint32_t)7u)
#define FMX_EXT_ID_TRAP_EX       ((uint32_t)8u)

/*
 * Extension header linked via native pointer for CHERI / MTE / Strict
 * Provenance compatibility (must NOT be stored as uint64_t).
 */
typedef struct FmxExtHeader {
    uint32_t magic;
    uint32_t ext_id;
    uint32_t ext_bytes;
    uint32_t flags;
    const struct FmxExtHeader *next;
} FmxExtHeader;

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(FmxAbiHeader) == 16U, "FmxAbiHeader must be 16 bytes");
_Static_assert(offsetof(FmxExtHeader, magic) == 0U, "FmxExtHeader magic offset");
_Static_assert(offsetof(FmxExtHeader, ext_id) == 4U, "FmxExtHeader ext_id offset");
_Static_assert(offsetof(FmxExtHeader, ext_bytes) == 8U, "FmxExtHeader ext_bytes offset");
_Static_assert(offsetof(FmxExtHeader, flags) == 12U, "FmxExtHeader flags offset");
_Static_assert(offsetof(FmxExtHeader, next) == 16U, "FmxExtHeader next offset");
_Static_assert(
    sizeof(FmxExtHeader) == (sizeof(void *) == 8U ? 24U : 20U),
    "FmxExtHeader size must be 24 (LP64) or 20 (ILP32)"
);
_Static_assert(
    offsetof(FmxExtHeader, next) + sizeof(const struct FmxExtHeader *) == sizeof(FmxExtHeader),
    "FmxExtHeader must have no trailing padding"
);
_Static_assert(
    _Alignof(FmxExtHeader) == _Alignof(const struct FmxExtHeader *) &&
        _Alignof(FmxExtHeader) >= _Alignof(uint32_t),
    "FmxExtHeader alignment must match native pointer"
);
#elif defined(__cplusplus) && __cplusplus >= 201103L
static_assert(sizeof(FmxAbiHeader) == 16U, "FmxAbiHeader must be 16 bytes");
static_assert(offsetof(FmxExtHeader, magic) == 0U, "FmxExtHeader magic offset");
static_assert(offsetof(FmxExtHeader, ext_id) == 4U, "FmxExtHeader ext_id offset");
static_assert(offsetof(FmxExtHeader, ext_bytes) == 8U, "FmxExtHeader ext_bytes offset");
static_assert(offsetof(FmxExtHeader, flags) == 12U, "FmxExtHeader flags offset");
static_assert(offsetof(FmxExtHeader, next) == 16U, "FmxExtHeader next offset");
static_assert(
    sizeof(FmxExtHeader) == (sizeof(void *) == 8U ? 24U : 20U),
    "FmxExtHeader size must be 24 (LP64) or 20 (ILP32)"
);
static_assert(
    offsetof(FmxExtHeader, next) + sizeof(const struct FmxExtHeader *) == sizeof(FmxExtHeader),
    "FmxExtHeader must have no trailing padding"
);
static_assert(
    alignof(FmxExtHeader) == alignof(const struct FmxExtHeader *) &&
        alignof(FmxExtHeader) >= alignof(uint32_t),
    "FmxExtHeader alignment must match native pointer"
);
#endif

#if defined(__cplusplus) && __cplusplus >= 201103L
#define FMX_ABI_EXT_ALIGN alignof(FmxExtHeader)
#elif defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
#define FMX_ABI_EXT_ALIGN _Alignof(FmxExtHeader)
#else
typedef struct FmxExtHeaderAlignProbe_ {
    char c;
    FmxExtHeader h;
} FmxExtHeaderAlignProbe_;
#define FMX_ABI_EXT_ALIGN offsetof(FmxExtHeaderAlignProbe_, h)
#endif

/* =========================================================================
 * Validator Status Codes
 * ========================================================================= */

#define FMX_ABI_OK                   0
#define FMX_ABI_ERR_NULL            (-1)
#define FMX_ABI_ERR_SIZE            (-2)
#define FMX_ABI_ERR_MAGIC           (-3)
#define FMX_ABI_ERR_OVERFLOW        (-4)
#define FMX_ABI_ERR_TOO_MANY_NODES  (-5)
#define FMX_ABI_ERR_CYCLE           (-6)
#define FMX_ABI_ERR_DUPLICATE_ID    (-7)
#define FMX_ABI_ERR_UNKNOWN_CRIT    (-8)
#define FMX_ABI_ERR_ALIGN           (-9)

/* =========================================================================
 * Runtime Validators (freestanding, C89-C23 clean)
 * ========================================================================= */

/*
 * Single-pass snapshot copy for versioned ABI structs.
 *
 * Rejects NULL dst/src, rejects src_bytes < 16 or dst_bytes < 16 or
 * src_bytes > dst_bytes, validates FmxAbiHeader magic and struct_bytes
 * alignment-safely, performs an overlap-safe byte copy from src to dst,
 * and zero-fills the trailing [src_bytes, dst_bytes) region.
 *
 * Returns FMX_ABI_OK (0) on success, or a negative FMX_ABI_ERR_* code.
 */
FMX_ABI_INLINE int fmx_abi_copy_struct(
    void *dst,
    size_t dst_bytes,
    const void *src,
    size_t src_bytes
) {
    unsigned char *d;
    const unsigned char *s;
    unsigned char *hb;
    FmxAbiHeader hdr;
    size_t i;

    if (dst == NULL || src == NULL) {
        return FMX_ABI_ERR_NULL;
    }
    if (src_bytes < (size_t)FERMIX_ABI_HEADER_BYTES ||
        dst_bytes < (size_t)FERMIX_ABI_HEADER_BYTES ||
        src_bytes > dst_bytes) {
        return FMX_ABI_ERR_SIZE;
    }

    d = (unsigned char *)dst;
    s = (const unsigned char *)src;
    hb = (unsigned char *)&hdr;
    for (i = 0U; i < sizeof(hdr); ++i) {
        hb[i] = s[i];
    }
    if (hdr.abi_magic != FERMIX_ABI_MAGIC) {
        return FMX_ABI_ERR_MAGIC;
    }
    if (hdr.struct_bytes < (uint32_t)FERMIX_ABI_HEADER_BYTES ||
        (size_t)hdr.struct_bytes > src_bytes) {
        return FMX_ABI_ERR_SIZE;
    }

    if ((uintptr_t)d > (uintptr_t)s &&
        (uintptr_t)d < (uintptr_t)s + src_bytes) {
        for (i = src_bytes; i > 0U; --i) {
            d[i - 1U] = s[i - 1U];
        }
    } else {
        for (i = 0U; i < src_bytes; ++i) {
            d[i] = s[i];
        }
    }
    for (i = src_bytes; i < dst_bytes; ++i) {
        d[i] = (unsigned char)0U;
    }
    return FMX_ABI_OK;
}

/*
 * Validates a linked chain of FmxExtHeader nodes with fail-closed security:
 *   - Empty chain (head == NULL) is valid.
 *   - Max FMX_EXT_MAX_NODES (16) nodes.
 *   - Max FMX_EXT_MAX_TOTAL_BYTES (4096) cumulative bytes, overflow-checked.
 *   - Each node pointer must satisfy FmxExtHeader alignment before dereference.
 *   - Each node must have magic == FMX_EXT_MAGIC and
 *     ext_bytes >= sizeof(FmxExtHeader).
 *   - Cycle detection via a 16-entry visited-pointer stack array.
 *   - Duplicate base ext_id rejection (ignoring FMX_EXT_CRITICAL_BIT).
 *   - Fail-closed rejection when (ext_id & FMX_EXT_CRITICAL_BIT) is set
 *     and the base ID is >= 32 or not present in known_critical_mask.
 *
 * Returns FMX_ABI_OK (0) on success, or a negative FMX_ABI_ERR_* code.
 */
FMX_ABI_INLINE int fmx_abi_validate_ext_chain(
    const FmxExtHeader *head,
    uint32_t known_critical_mask
) {
    const FmxExtHeader *visited[FMX_EXT_MAX_NODES];
    uint32_t visited_ids[FMX_EXT_MAX_NODES];
    const FmxExtHeader *cur;
    uint32_t total_bytes;
    size_t count;
    size_t i;
    uint32_t base_id;

    cur = head;
    total_bytes = (uint32_t)0u;
    count = 0U;

    while (cur != NULL) {
        if (count >= (size_t)FMX_EXT_MAX_NODES) {
            return FMX_ABI_ERR_TOO_MANY_NODES;
        }
        if (((uintptr_t)cur % (uintptr_t)FMX_ABI_EXT_ALIGN) != (uintptr_t)0u) {
            return FMX_ABI_ERR_ALIGN;
        }
        for (i = 0U; i < count; ++i) {
            if (visited[i] == cur) {
                return FMX_ABI_ERR_CYCLE;
            }
        }
        if (cur->magic != FMX_EXT_MAGIC) {
            return FMX_ABI_ERR_MAGIC;
        }
        if (cur->ext_bytes < (uint32_t)sizeof(FmxExtHeader)) {
            return FMX_ABI_ERR_SIZE;
        }
        if (cur->ext_bytes > FMX_EXT_MAX_TOTAL_BYTES - total_bytes) {
            return FMX_ABI_ERR_OVERFLOW;
        }

        base_id = cur->ext_id & ~FMX_EXT_CRITICAL_BIT;
        for (i = 0U; i < count; ++i) {
            if (visited_ids[i] == base_id) {
                return FMX_ABI_ERR_DUPLICATE_ID;
            }
        }

        if ((cur->ext_id & FMX_EXT_CRITICAL_BIT) != (uint32_t)0u) {
            if (base_id >= (uint32_t)32u ||
                (known_critical_mask & ((uint32_t)1u << base_id)) == (uint32_t)0u) {
                return FMX_ABI_ERR_UNKNOWN_CRIT;
            }
        }

        visited[count] = cur;
        visited_ids[count] = base_id;
        count += 1U;
        total_bytes += cur->ext_bytes;
        cur = cur->next;
    }

    return FMX_ABI_OK;
}

#if defined(__cplusplus)
}
#endif

#endif /* FERMIX_ABI_H */
