# Fermix ABI 1.0.0-beta.2 Specification (Wire-Compatible `"FMX1"` Header)

> **Note / 说明** *(last synced at commit `d4c7ae8` / 最后同步基线：`d4c7ae8`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

> **Status: Frozen Specification (`1.0.0-beta.2`)** — The **Fermix ABI `1.0.0-beta.2` (`"FMX1"`)** specification and cryptographic registry (`0x0002–0x0009`, `0x0101–0x0103`) are formally frozen and anchored by `fermix-formal` `v1.0.0-beta.2`. The Stage-1 compiler `v1.0.0-beta.2` release remains upcoming on `main` while planned high-level syntax features are completed; the wire protocol remains `"FMX1"` (`0x464D5831`, `abi_major = 1`).
>
> **Normative vs. Informative (RFC 2119 / RFC 8174):** The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT", "SHOULD", "SHOULD NOT", "RECOMMENDED", "NOT RECOMMENDED", "MAY", and "OPTIONAL" in this document are to be interpreted as described in RFC 2119 and RFC 8174 when, and only when, they appear in all capitals. Sections specifying binary layouts, calling conventions, registries, and compatibility rules are **Normative**; rationale, examples, and roadmap notes are **Informative**.
>
> **Freeze Policy:** The `1.0.0-beta.x` frozen surface (Core B1–B26, 40-byte `"FMX1"` VWT/PWT headers, `FmxGenericBufHandle`, `.fmxi` grammar, and registry IDs) MUST NOT change incompatibly within the `1.x` line; breaking changes require a new major ABI line. Additive evolution MUST follow the monotonic-prefix and append-only rules below.

**Versioning & Compatibility (Normative):**

| Surface | Value / Rule |
| --- | --- |
| Compiler release | `1.0.0-beta.2` (upcoming on `main`; `1.0.0-beta.<N>` before GA) |
| ABI version string | `1.0.0-beta.2` (**frozen**; wire-compatible with `1.0.0-beta.1`, formally anchored by `fermix-formal` `v1.0.0-beta.2`) |
| Wire protocol magic | `"FMX1"` (`0x464D5831`), `abi_major = 1` on both `fermix_vwt_t` and `FmxPwtHeader` |
| `.fmxi` header | `// fermix-module-interface v1.0`, `abi_version = "FMX1";` |
| `meta/manifest.json` `abi_version` | ABI line string `"1.0"` (major.minor; pre-GA beta suffix is not encoded). Pre-link consumers MUST compare it for exact equality against the accepted ABI line `A` and reject mismatches. |

**Proven Boundary vs. Planned Roadmap (Informative):**

| Capability | Status |
| --- | --- |
| Stage-1 ABI projections (`export-h`, `bindgen-rust`, `emit-fmxi`, `import-h`, `--with-provenance`, `capabilities`, `explain-abi`) and golden/adversarial gates | **Delivered** in `bootstrap/stage1/` and verified by `scripts/verify-abi-v1.py` and `scripts/verify-abi-adversarial.py`. |
| `FMXPKG1` `.fmxlib` pack/inspect/verify/extract-obj, `fermix.toml`/`fermix.lock` validation, and crypto registry policy/transcript helpers | **Reference implementation delivered** in pure Python under `tools/fermix-pkg/`; it validates container structure, manifests, and algorithm policy but does **not** ship cryptographic signing or signature-verification primitives. |
| Compiler-native `.fmxlib` linking, native signature verification, kernel/loader enforcement, and binding the module's `"FMX1"` ABI hash / declared `using(...)` capability set into signed transcripts | **Planned** (specified contract; not yet emitted or enforced by the Stage-1 compiler or `fermix-pkg`). |

This document specifies the authoritative **Fermix ABI 1.0.0-beta.2** C/FFI, binary container, and capability contract implemented by the zero-Rust Stage-1 self-hosting compiler (`fermix`, `AbiModule` SSOT) and verified by `scripts/verify-abi-v1.py`, `scripts/verify-abi-adversarial.py`, and `tests/test_abi_v2_c23_lowering_contracts.py`.

**Wire-Compatibility Guarantee:** Fermix ABI 1.0.0-beta.2 retains the canonical 40-byte `"FMX1"` (`0x464D5831`) binary header for both Value Witness Tables (`fermix_vwt_t`) and Protocol Witness Tables (`FmxPwtHeader`), keeping all Core B1–B26, VWT, PWT, and `FmxGenericBufHandle` binary layouts 100% wire-compatible with `1.0.0-beta.1` producers and consumers while consolidating the pillars shipped in the `1.0.0-beta.2` line: dynamic polymorphism (`dyn Interface`), escaping `sink fn` closures, non-binding `async fn`/`.await` state machines and `Simd[T, N]` boundaries, `--profile=library` / `--trap=hook` zero-`stdio` host contracts, provenance/drift tooling, `FMXPKG1` `.fmxlib` containers with crypto-agile inline signing envelopes, and L1–L5 monotonic capability attenuation.

## Platform & Representation Guarantees (B3, B9–B10, B15, B20–B21)

- **Byte Order & Integer Arithmetic (B20)**: Little-Endian, Two's Complement signed integers (`int8_t`..`int64_t`, `uint8_t`..`uint64_t`, `ptrdiff_t`, `size_t`).
- **Boolean Representation (B10)**: 1-byte `bool` restricted to `{0, 1}` (`_Static_assert(sizeof(bool) == 1)`).
- **Fixed Enum Width (B3)**: All public unit enums use explicit `typedef uint32_t <Name>;` with an accompanying anonymous `enum { ... };` (and `#[repr(u32)]` in Rust bindings) to eliminate compiler-dependent `enum` widths (`-fshort-enums` safe).
- **Strings (`fmx_str_t` vs `CStr`, B9, B20)**:
  - `fmx_str_t`: `typedef struct fmx_str_t { const uint8_t *ptr; size_t len; } fmx_str_t;` — non-NUL-terminated UTF-8 byte slice view.
  - `CStr`: `const char *` — NUL-terminated C string pointer for legacy libc/POSIX interop.
- **Closures (B15)**: `FmxClosure` is a 16-byte (LP64) / 8-byte (ILP32) fat pair `{ FmxClosureFn fn; void *env; }`. `bindgen-rust` projects the identical 16-byte layout as `#[repr(C)] pub struct FmxClosure { pub fn_ptr: Option<unsafe extern "C" fn()>, pub env: *mut c_void }` instead of an 8-byte pointer.
- **No-Unwind Contract (B21)**: Fermix never unwinds stacks across FFI boundaries (no C++ exceptions, no DWARF unwinding). Recoverable errors return a `T ! E` result struct (returned in two registers when `sizeof(result) <= 16`, otherwise via the platform's hidden `sret` pointer); unrecoverable faults call `FMX_NORETURN void fermix_trap_code(uint32_t trap_code);`.

## Calling Convention, Parameters & Tagged Types (B1–B2, B5, B7–B8, B19, B22)

- **Fallible Return `T ! E` (B1)**: Lowered to a compact union struct returned in two registers on SysV AMD64 / AAPCS64 when `sizeof(struct) <= 16`; larger result structs are returned through the standard hidden `sret` pointer:
  ```c
  typedef struct __fmx_res_T_E {
      uint8_t is_ok;
      union {
          C_T ok;      /* uint8_t _unit; when T is () or void */
          C_E err;
      } u;
  } __fmx_res_T_E;
  ```
- **Read-Only Parameters `x: T` — Route A (B2)**: Plain `x: T` is a semantic read-only borrow (legacy `in T` parameter syntax is deprecated and retiring pre-1.0). For internal Fermix functions, the compiler transparently chooses pass-by-value vs. `const C_T * FMX_RESTRICT` for large aggregates. At `export "C"` / `extern "C"` FFI boundaries, explicit C ABI rules apply with **no hidden compiler-invented pointer indirection**: scalar and C-compatible types pass by value by default, and pointer semantics require explicit `*T` (`const T *` / `*const T` in Rust), `*var T` (`T *` / `*mut T` in Rust), `@byref x: T` (`const C_T * FMX_RESTRICT x`, read-only struct pointer borrow with `x.field` -> `x->field` inside the callee and `E1008` mutation rejection), or `inout T` (`C_T * FMX_RESTRICT`). Passing a non-`inout`, non-`@byref` struct exceeding `4096` bytes (`4 KiB`) by value across `export "C"` emits a non-fatal warning to `stderr` recommending `@byref` or an opaque handle without changing the ABI. Fixed-array parameters `[T; N]` decay under the C ABI to `const T *` (and `T *` for `inout`) in `unsafe extern "C"` Rust declarations, with safe wrappers accepting `[T; N]` / `&mut [T; N]` and passing `.as_ptr()` / `.as_mut_ptr()`.
- **Tagged `frozen enum` (B8)**: Deterministic C layout with explicit 32-bit tag and `payload` union (no implicit Extra Inhabitants):
  ```c
  typedef struct MyEnum {
      uint32_t tag;
      union { ... } payload;
  } MyEnum;
  ```
  `bindgen-rust` emits the matching `#[repr(C)]` outer tag struct, `#[repr(C)]` `_payload` union, per-variant payload structs, and `Enum_Tag_<Variant>: u32` constants.
- **ZST & Capability Erasure (B19)**: Zero-sized types (`()`, `void`, empty unit structs) and stateless capability tokens (`FsCap`, `NetCap`, `Alloc`) are erased completely from exported C ABI parameter lists. Empty `frozen struct` definitions still occupy 1 byte in both C (`uint8_t _empty;`) and Rust (`pub _empty: u8`) so embedded layouts never diverge. *(Note: unifying surface `unit` with `()` / `void` and full `@print_kv` `using(IO)` enforcement in Stage-1 are tracked under `#549`.)*
- **Root Capability Injection at Entry Point (B5)**: Capabilities declared on `fn main(...) using(...)` are supplied via **Root Capability Injection** by the host/runtime and attenuated/delegated down the call graph (`main` still never receives `Mem`, `Asm`, or `Spawn` implicitly; see `SPEC.md` §3.5).
- **Symbol Visibility & Generics (B22)**: Exported C ABI symbols carry `FMX_EXPORT` (`__attribute__((visibility("default")))` / `__declspec(dllexport)`), while non-exported internal functions and generic monomorphs remain `static` / `FMX_HIDDEN` and are never exported as stable ABI symbols.

## Header Hygiene & Profiles (B6–B7, B16, B20)

- **Unique C89-Safe Header Guards (B6)**: Every generated header emits `#ifndef FERMIX_ABI_<MODULE_UPPER>_H` / `#define FERMIX_ABI_<MODULE_UPPER>_H` (plus `#pragma once` on C99/C23) and compiles cleanly under `gcc -std=c89 -pedantic -ffreestanding`. Each fallible result typedef is additionally guarded by `#ifndef __FMX_RES_<T>_<E>_DEFINED` so headers from multiple modules can share a translation unit.
- **Portable Header Macros & Endian Guard (B20)**: Generated headers reject big-endian targets at compile time via `__ORDER_BIG_ENDIAN__` `#error`, split Windows `FMX_EXPORT` into `dllexport`/`dllimport` consumer switches, and define `FMX_PACKED`, `FMX_WEAK`, and `FMX_NORETURN` for MSVC (`_MSC_VER`) in addition to GCC/Clang. `--profile=library` headers declare the trap codes and the `fmx_trap_handler_t` / `fmx_set_trap_handler` / `fmx_trap_handler` hook contract.
- **Lock-Free Atomics Guard (B16)**: `<stdatomic.h>` and `_Static_assert(ATOMIC_POINTER_LOCK_FREE == 2, ...)` are guarded by `#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L && !defined(__STDC_NO_ATOMICS__)` so C89/C99 consumers never fail. Under `_MSC_VER`, the assertion checks `ATOMIC_POINTER_LOCK_FREE >= 1` (MSVC's `<stdatomic.h>` defines it as `1`), while GCC/Clang targets retain `== 2`.
- **Windows Toolchain Boundary (C23 `auto` vs. MSVC)**: Compiling emitted Fermix C23 `.c` implementation files (which use C23 `auto`) requires `clang`, `gcc` 14+, or `zig cc`. MSVC (`cl.exe`) is supported for **consuming** exported C89/C99/C11 `.h` headers against libraries compiled with `clang`/`gcc`/`zig cc`, not for compiling emitted C23 `.c` sources directly.
- **Noreturn Trap Contract (B7)**: `fermix_trap_code(uint32_t trap_code)` is annotated with `FMX_NORETURN` (`[[noreturn]]` in C23, `_Noreturn` in C11, `__attribute__((noreturn))` on GCC/Clang, empty in portable C89).
- **Kernel Profile (`--profile=kernel` / `--profile=fmx-kernel`, B20)**: Enables freestanding codegen with zero hosted libc dependencies and documents the required x86_64 kernel C flags (`-ffreestanding -fno-builtin -mno-red-zone -mno-sse -mno-avx`).

## Resilient ABI & Value Witness Table `"FMX1"` (B4, B13–B14, B17–B18, B24)

- **Canonical `"FMX1"` VWT (B4, B13–B14, B17–B18)**:
  - Stored in `.rodata` / `.data.rel.ro` via the module-namespaced symbol `FMX_EXPORT extern const fermix_vwt_t fmx_vwt_<module>_<Type>;` (auto-emitted by Stage-1 C23 codegen along with 6 static lifecycle witness trampolines) with zero hidden global or TLS state.
  - **Cross-DLL-Safe Accessor**: Every exported VWT is accompanied by `FMX_EXPORT const fermix_vwt_t *fmx_get_vwt_<module>_<Type>(void);`, which returns `&fmx_vwt_<module>_<Type>` from inside the defining module so DLL/shared-library consumers avoid cross-DLL `const` data imports and `.data.rel.ro` relocation pitfalls while keeping the existing data symbol for backwards compatibility.
  - Fields (zero implicit padding between `flags` and `size`): `uint32_t magic` (`0x464D5831`, offset 0), `uint32_t vwt_size` (offset 4), `uint32_t flags` (offset 8), `uint16_t abi_minor` (offset 12, module ABI minor revision, `0` for `1.0`), `uint16_t proof_alg` (offset 14, `FERMIX_PROOF_ALG_NONE = 0U`, `FERMIX_PROOF_ALG_SHA256 = 1U`, `FERMIX_PROOF_ALG_BLAKE3 = 2U`), `uint64_t size` (offset 16), `uint64_t align`, `uint64_t stride` (`align_up(size, align)`), `uint8_t proof_hash[32]` (algorithm-agnostic), six lifecycle function pointers (`init_default`, `init_with_copy`, `assign_with_copy`, `destroy`, `init_with_take`, `assign_with_take`), and `uint64_t reserved[2]`.
  - **Pointer-Dependent Table Size (`LP64` vs. `ILP32`/`wasm32`) — In-Memory Table vs. Fixed Wire Header:** Unlike fixed-width wire headers (such as the 40-byte `FmxPwtHeader` and 24-byte `FmxGenericBufHandle`), `fermix_vwt_t` is an **in-memory pointer table** containing 6 native function pointers (`offset 72..`): its total size is therefore `72 + 6 * sizeof(void *) + 16`, i.e., **`136 B` on `LP64`/`LLP64`** (`8`-byte pointers, `reserved` at offset `120`) and **`112 B` on `ILP32`/`wasm32`** (`4`-byte pointers, `reserved` at offset `96`, zero implicit padding on both). Producers MUST populate `vwt_size` with `sizeof(fermix_vwt_t)` for the target ABI, and consumers MUST validate `vwt_size` against the target's `sizeof(fermix_vwt_t)` rather than assuming a single cross-architecture constant.
  - **`reserved[2]` Contract**: v1.0 producers MUST zero-initialize `reserved[0] = 0; reserved[1] = 0;` and consumers MUST NOT read `reserved[0..1]` unless the corresponding feature flag is set.
  - Feature flags: low 16-bit `FERMIX_VWT_FLAG_COMPAT_MASK` (`0x0000FFFF`, including `FERMIX_VWT_FLAG_TRIVIAL = 1u << 0` and `FERMIX_VWT_FLAG_BITWISE_TAKABLE = 1u << 1`), high 16-bit `FERMIX_VWT_FLAG_INCOMPAT_MASK` (`0xFFFF0000`).
  - **Complete C `struct` Definition (as emitted by `export-h`)**:
    ```c
    #ifndef FERMIX_VWT_T_DEFINED
    #define FERMIX_VWT_T_DEFINED
    #define FERMIX_VWT_MAGIC UINT32_C(0x464D5831)
    #define FERMIX_VWT_FLAG_TRIVIAL (1u << 0)
    #define FERMIX_VWT_FLAG_BITWISE_TAKABLE (1u << 1)
    #define FERMIX_VWT_FLAG_COMPAT_MASK UINT32_C(0x0000FFFF)
    #define FERMIX_VWT_FLAG_INCOMPAT_MASK UINT32_C(0xFFFF0000)
    #define FERMIX_PROOF_ALG_NONE 0U
    #define FERMIX_PROOF_ALG_SHA256 1U
    #define FERMIX_PROOF_ALG_BLAKE3 2U
    typedef struct fermix_vwt_t {
        uint32_t magic;
        uint32_t vwt_size;
        uint32_t flags;
        uint16_t abi_minor;
        uint16_t proof_alg;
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
    #if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
    _Static_assert(offsetof(fermix_vwt_t, magic) == 0, "fermix_vwt_t magic offset");
    _Static_assert(offsetof(fermix_vwt_t, vwt_size) == 4, "fermix_vwt_t vwt_size offset");
    _Static_assert(offsetof(fermix_vwt_t, flags) == 8, "fermix_vwt_t flags offset");
    _Static_assert(offsetof(fermix_vwt_t, abi_minor) == 12, "fermix_vwt_t abi_minor offset");
    _Static_assert(offsetof(fermix_vwt_t, proof_alg) == 14, "fermix_vwt_t proof_alg offset");
    _Static_assert(offsetof(fermix_vwt_t, size) == 16, "fermix_vwt_t size offset");
    _Static_assert(offsetof(fermix_vwt_t, align) == 24, "fermix_vwt_t align offset");
    _Static_assert(offsetof(fermix_vwt_t, stride) == 32, "fermix_vwt_t stride offset");
    _Static_assert(offsetof(fermix_vwt_t, proof_hash) == 40, "fermix_vwt_t proof_hash offset");
    _Static_assert(offsetof(fermix_vwt_t, init_default) == 72, "fermix_vwt_t init_default offset");
    _Static_assert(offsetof(fermix_vwt_t, reserved) == 72 + 6 * sizeof(void (*)(void)), "fermix_vwt_t reserved offset");
    _Static_assert(sizeof(fermix_vwt_t) == 72 + 6 * sizeof(void (*)(void)) + 2 * sizeof(uint64_t), "fermix_vwt_t size");
    _Static_assert(_Alignof(fermix_vwt_t) == _Alignof(uint64_t), "fermix_vwt_t align");
    #if defined(UINTPTR_MAX) && UINTPTR_MAX == UINT64_MAX
    _Static_assert(sizeof(fermix_vwt_t) == 136, "fermix_vwt_t must be 136 bytes on LP64/LLP64");
    _Static_assert(offsetof(fermix_vwt_t, reserved) == 120, "fermix_vwt_t reserved offset on LP64/LLP64");
    #elif defined(UINTPTR_MAX) && UINTPTR_MAX == UINT32_MAX
    _Static_assert(sizeof(fermix_vwt_t) == 112, "fermix_vwt_t must be 112 bytes on ILP32/wasm32");
    _Static_assert(offsetof(fermix_vwt_t, reserved) == 96, "fermix_vwt_t reserved offset on ILP32/wasm32");
    #endif
    #endif
    #endif
    ```
  - **Minimal Copy-Paste C Caller** (against a header emitted by `fermix export-h`, e.g. the `resilient_export` golden example):
    ```c
    #include "resilient_export.h"

    int main(void) {
        Money a = { .cents = 1050, .currency_code = 840 };
        Money b = { .cents = 250, .currency_code = 840 };
        Money sum = money_add(a, b);
        const fermix_vwt_t *vwt = &fmx_vwt_resilient_export_Account;
        return (sum.cents == 1300 && vwt->magic == FERMIX_VWT_MAGIC) ? 0 : 1;
    }
    ```
- **"Born Frozen" Compatibility Rule (B24)**: Switching an existing public type between `frozen` (transparent layout) and `resilient` (opaque handle + VWT) is a breaking ABI change and is rejected by `verify_born_frozen_compat()` in `scripts/verify-abi-v1.py`.
- **Stable Plain-Text Module Interface `.fmxi` (B26)**:
  - Emitted deterministically from the canonical `AbiModule` SSOT via `fermix emit-fmxi <input.fmx> [out.fmxi | -o <out.fmxi>]`.
  - Contains the header `// fermix-module-interface v1.0`, `abi_version = "FMX1";`, `endian = "little";`, public `enum`, `@frozen`, and opaque `@resilient` type declarations, `@export("C") pub fn` signatures preserving canonical read-only (`x: T`), `inout`, and `sink` parameter modes and `T ! E` fallible returns (with ZST/capability erasure), and a `vwt fmx_vwt_<module>_<Type>` contract summary for resilient types.
  - Strictly excludes private implementation bodies, private resilient fields, and generic monomorphizations, and is golden-snapshot verified by `scripts/verify-abi-v1.py`.

## Monotonic-Prefix Protocol Witness Table (`FmxPwtHeader` / `fermix_pwt_t`, `"FMX1"`, `v1.0.0-beta.2` / `#138`)

For dynamically dispatched resilient interfaces across shared-library boundaries, Fermix defines a static, immutable **Monotonic-Prefix Protocol Witness Table (PWT)** stored in `.rodata` with zero heap allocation, zero global metadata cache, and full `--profile=freestanding` / `--profile=kernel` compatibility. Intra-module, static, and `@flatten` calls remain 100% monomorphized with zero PWT indirection.

- **Canonical C23/C99/C89-Compatible `FmxPwtHeader` (`fermix_pwt_t`) Layout (40 bytes, 0 bytes implicit padding on `LP64` & `ILP32`)**:
  ```c
  #ifndef FERMIX_PWT_T_DEFINED
  #define FERMIX_PWT_T_DEFINED
  #define FERMIX_PWT_MAGIC        UINT32_C(0x464D5831) /* "FMX1" */
  #define FERMIX_PWT_ABI_MAJOR    1U
  #define FERMIX_PWT_HEADER_BYTES 40U

  typedef struct FmxPwtHeader {
      uint32_t abi_magic;       /* offset  0..4  ( 4 B): 0x464D5831 ("FMX1") */
      uint16_t abi_major;       /* offset  4..6  ( 2 B): 1U for the ABI 1.x line ("FMX1") */
      uint16_t abi_minor;       /* offset  6..8  ( 2 B): 0U for v1.0, monotonic minor revision */
      uint32_t table_bytes;     /* offset  8..12 ( 4 B): 40 + (1 + slot_count) * sizeof(void (*)(void)) */
      uint32_t slot_count;      /* offset 12..16 ( 4 B): populated trailing method witness slots */
      uint64_t interface_hash;  /* offset 16..24 ( 8 B): first 64 bits of SHA-256(module::Interface) */
      uint64_t reserved[2];     /* offset 24..40 (16 B): MUST be zero-initialized by producers */
  } FmxPwtHeader;
  typedef FmxPwtHeader fermix_pwt_t;
  #endif
  ```
  - **Zero Implicit Padding Guarantee**: Every field sits at its natural alignment boundary (`0, 4, 6, 8, 12, 16, 24`) and `sizeof(FmxPwtHeader) == 40` (`40 % 8 == 0` and `40 % 4 == 0`), guaranteeing zero internal or tail padding on both `LP64` and `ILP32` and natural pointer alignment (`8` B on `LP64`, `4` B on `ILP32`) for the immediately following function-pointer slot table at offset `40`.
  - **`reserved[2]` Zero-Initialization Contract**: Producers MUST zero-initialize `reserved[0] = 0; reserved[1] = 0;`; consumers MUST NOT read `reserved[0..1]` unless a future compatible feature contract explicitly enables it.
  - **Concrete Table & Namespaced `.rodata` / `.data.rel.ro` Symbol**: Each resilient interface conformance emits an immutable `.rodata` / `.data.rel.ro` table `typedef struct FmxPwt_<module>_<Interface> { FmxPwtHeader header; void (*drop_fn)(void *); <slot_fn_ptrs...>; } FmxPwt_<module>_<Interface>;` exported under `FMX_EXPORT extern const FmxPwt_<module>_<Interface> fmx_pwt_<module>_<Interface>_for_<Type>;` to prevent ELF global symbol collisions across loaded `.so` libraries, accompanied by the cross-DLL-safe accessor `FMX_EXPORT const FmxPwt_<module>_<Interface> *fmx_get_pwt_<module>_<Interface>_for_<Type>(void);` returning `&fmx_pwt_<module>_<Interface>_for_<Type>` (intra-module flat `dyn Interface` fat pointers remain untouched). The nullable `drop_fn` slot is fixed at offset `40` for every PWT (matching `dyn Interface` owning vtables), so monotonic-prefix method slot `i` always lives at offset `40 + (1 + i) * sizeof(void (*)(void))`.
- **Monotonic-Prefix Evolution Constitution**:
  - **Append-Only Slots**: Minor interface upgrades (`v1.x -> v1.(x+1)`) may ONLY append new method witness slots at the tail (`index >= old_slot_count`), and every appended method MUST provide a static default-implementation fallback thunk so newer callers remain binary-compatible with older providers.
  - **Forbidden Mutations (Hard ABI Break)**: Reordering existing slots, deleting or truncating any existing slot, changing an existing slot's parameter/return ABI signature or calling convention, or changing `interface_hash` / `abi_major` within the same major ABI line is a hard ABI break.
  - **Prefix Subtyping**: Provider table `P_new` is a monotonic-prefix subtype of `P_old` iff `abi_magic == 0x464D5831`, `abi_major` and `interface_hash` match, `P_new.slot_count >= P_old.slot_count`, `P_new.table_bytes == 40 + (1 + P_new.slot_count) * sizeof(void (*)(void))`, and every prefix slot `i < P_old.slot_count` preserves its exact index and ABI signature.
  - **Interface Hash**: `interface_hash` is the first 64 bits (16 lowercase hex digits, big-endian) of `SHA-256(<module>::<Interface>)` over the canonical interface identity, keeping v1.0/v1.1 monotonic-prefix tables hash-compatible.
- **PWT Validation Split — Load/Bind-Time Full Header Check vs. Hot Call-Site `i < slot_count` Check**:
  - **Load/Bind-Time One-Time Validation (Cold Path)**: When resolving or binding a provider PWT (`const FmxPwtHeader *pwt`, e.g., coercing to `dyn Interface` or loading a shared-library provider), the caller MUST validate the complete `FmxPwtHeader` once: `pwt->abi_magic == FERMIX_PWT_MAGIC` (`0x464D5831`), `pwt->abi_major == FERMIX_PWT_ABI_MAJOR`, `pwt->interface_hash == EXPECTED_HASH`, and `pwt->table_bytes == FERMIX_PWT_HEADER_BYTES + ((size_t)pwt->slot_count + 1U) * sizeof(void (*)(void))` (the 40-byte header plus the fixed `drop_fn` slot and all `slot_count` method slots). An invalid header MUST fail binding/load closed before any witness call is dispatched.
  - **High-Frequency Call Site (Hot Path)**: Once a PWT has passed load/bind-time validation, every dispatch to slot `i` (`0`-indexed) through `const FmxPwtHeader *pwt` MUST perform only the lightweight slot-bounds check `i < pwt->slot_count`; it MUST NOT repeat per-call `abi_magic` / `abi_major` / `interface_hash` / `table_bytes` header checks. If `i < pwt->slot_count` and the slot pointer at byte offset `40 + (1 + i) * sizeof(void (*)(void))` is non-NULL, the caller invokes the provider's witness slot directly.
  - **Empty/Out-of-Range Slot Fallback**: Otherwise (including a NULL slot pointer or an out-of-range `i >= pwt->slot_count`, e.g., a `v1.1` caller invoking a newly appended slot against an un-recompiled `v1.0` provider), the caller invokes its own statically linked default-implementation fallback thunk `fmx_pwt_default_<module>_<Interface>_<method>(...)` — never reading out of bounds, never allocating on the heap, and never consulting a global runtime cache.
- **`.fmxi`, `export-h`, and `bindgen-rust` Emission Rules**:
  - **`.fmxi`**: Emits `pwt fmx_pwt_<module>_<Interface> abi_minor=<N> slots=<K> hash=0x<16-hex>` followed by ordered `slot[i]: <method>(<params>) -> <ret> [default];` entries so mechanical ABI checks verify monotonic-prefix compatibility and reject slot reordering, deletion, or signature drift.
  - **`export-h` (C23/C99/C89)**: Emits the `FERMIX_PWT_T_DEFINED` guard, `FmxPwtHeader` / `fermix_pwt_t`, C11/C23-guarded `_Static_assert(sizeof(FmxPwtHeader) == 40, ...)`, concrete `FmxPwt_<module>_<Interface>` structs, `FMX_EXPORT extern const` witness declarations, a one-time load/bind header validator covering `abi_magic` / `abi_major` / `interface_hash` / `table_bytes`, and `static FMX_INLINE` hot-path dispatch helpers performing only the `i < slot_count` check plus the static default fallback thunk.
  - **`bindgen-rust`**: Emits `#[repr(C)] pub struct FmxPwtHeader` (40 bytes, matching field order and types), `#[repr(C)]` concrete PWT structs with `Option<unsafe extern "C" fn(...)>` slot pointers, a one-time load/bind header validator, and inline Rust dispatch helpers (`pub unsafe fn fmx_pwt_call_<module>_<Interface>_<method>` for raw witness-slot dispatch plus `pub fn fmx_pwt_default_<module>_<Interface>_<method>` fallbacks) enforcing the identical hot-path `i < slot_count` check and default fallback contract.

### `interface subscript` PWT Slot ABI (ABI 1.0)

Exported `interface` declarations containing `subscript` members lower directly into function-pointer slots inside `FmxPwt_<module>_<Interface>` under the canonical 40-byte `FmxPwtHeader` (`abi_magic`, `abi_major`, `abi_minor`, `table_bytes`, `slot_count`, `interface_hash`, `reserved[2]`) and fixed offset-`40` `drop_fn` slot:

- **Slot Naming & Signatures**:
  - Read-only `subscript(in self, ...) -> T` lowers to slot **`__subscript`** with signature `C_T (*__subscript)(const void *, ...);` (or `void *` when the receiver is `inout`/`sink`).
  - Mutable `subscript(inout self, ...) -> inout T` lowers to slot **`__subscript_mut`** with signature `C_T *(*__subscript_mut)(void *, ...);`.
  - Default fallback thunks (`fmx_pwt_default_<module>_<Interface>_<slot>`) and hot-path dispatch helpers (`fmx_pwt_call_<module>_<Interface>_<slot>`) use the identical `__subscript` / `__subscript_mut` slot name, byte offset `40 + (1 + i) * sizeof(void (*)(void))`, and `i < pwt->slot_count` bounds check across `export-h`, `bindgen-rust`, and `emit-fmxi` (with `slot[i]: __subscript(...)` / `slot[i]: __subscript_mut(...)` emitted in interface declaration order).
  - `slot_count` counts both `fn` and `subscript` declarations in interface declaration order (`table_bytes == 40 + (1 + slot_count) * sizeof(void (*)(void))`).
- **Monotonic-Prefix Compatibility**: Appending new trailing slots (including read-only or `inout` `subscript` slots) to an existing exported interface strictly preserves `ABI 1.0` monotonic-prefix compatibility and `interface_hash` stability without requiring a major ABI bump. Reordering, deleting, or altering the signature of any existing `fn` or `subscript` prefix slot remains a hard ABI break.

## `BitSet[E, U]` FFI & Layout Contract (ABI 1.0)

`BitSet[E, U]` is a zero-cost, type-safe bit-flag set parameterized by a unit-only enum `E` and an unsigned backing integer `U` (`u8`, `u16`, `u32`, or `u64`):

- **Representation, Size & Alignment**:
  - Lowered directly to the backing unsigned integer `U` with **zero runtime overhead**: exact `sizeof` and `alignof` equal to `U`.
  - Backing-type mapping: `u8` -> C `uint8_t` / Rust `u8` (1 B), `u16` -> C `uint16_t` / Rust `u16` (2 B), `u32` -> C `uint32_t` / Rust `u32` (4 B), `u64` -> C `uint64_t` / Rust `u64` (8 B).
- **Compile-Time Constraints** (enforced in `bootstrap/stage1/src/checker_lowlevel.fmx`):
  - `U` MUST be one of `u8`, `u16`, `u32`, or `u64` (otherwise `E1006`).
  - `E` MUST be a declared unit-only (fieldless) `enum`; tuple/struct payload enums and non-enum types are rejected (`E1006`).
  - The number of variants in `E` and all explicit discriminants MUST fit within the bit width of `U` (`u8`: 8, `u16`: 16, `u32`: 32, `u64`: 64; otherwise `E3003`).
- **Deterministic Bit-Flag Constants**:
  - **`export-h` (C)**: Emits `#define <Enum>_BIT_<Variant> ((<C_U>)1u << <discriminant>)` for `u8`/`u16`/`u32` (i.e., `uint8_t`, `uint16_t`, `uint32_t`) and `((uint64_t)1ULL << <discriminant>)` for `u64`, honoring explicit enum discriminants.
  - **`bindgen-rust` (Rust)**: Emits `pub const <Enum>_BIT_<Variant>: <U> = 1<U> << <discriminant>;` (e.g., `1u32 << <discriminant>` or `1u64 << <discriminant>`).
- **`.fmxi` & `explain-abi` Reporting**:
  - Canonical `.fmxi` signatures preserve the surface type `BitSet[E, U]`.
  - `explain-abi` reports a `[BitSets]` section listing exact `size`, `align`, backing C/Rust type, and per-bit `<Variant>` mapping.

## Explicit `@export` Resilient Generics via VWT Dictionaries (`FmxGenericBufHandle`, `"FMX1"`, `v1.0.0-beta.2` / `#138`)

For cross-library generic APIs whose type parameters may be instantiated with `resilient struct` types across shared-library (`.so` / `.dylib` / `.dll`) boundaries, Fermix defines an **explicit opt-in ABI-erased generic calling convention** driven by static `"FMX1"` Value Witness Table (`fermix_vwt_t`) dictionaries — with zero global metadata cache, zero runtime type registry, and full `--profile=freestanding` / `--profile=kernel` compatibility.

- **Unified 24-Byte Fixed Handle Layout (`FmxGenericBufHandle` on `LP64` / `LLP64` / `ILP32`, 0 bytes implicit padding)**:
  ```c
  #ifndef FERMIX_GENERIC_BUF_HANDLE_DEFINED
  #define FERMIX_GENERIC_BUF_HANDLE_DEFINED
  #define FERMIX_GENERIC_BUF_HANDLE_BYTES 24U
  #define FERMIX_GENERIC_BUF_HANDLE_LP64_BYTES 24U

  typedef struct FmxGenericBufHandle {
      void *ptr;        /* offset  0: backing element buffer (NULL when cap == 0) */
  #if UINTPTR_MAX <= UINT32_MAX
      uint32_t _pad;    /* offset  4..8 on ILP32: explicit padding, MUST be zero-initialized (0U) */
  #endif
      uint64_t len;     /* offset  8: initialized element count (len <= cap) */
      uint64_t cap;     /* offset 16: allocated element capacity */
  } FmxGenericBufHandle;
  #endif
  ```
  - **All-Platform Layout Contract**: `FmxGenericBufHandle` is uniformly **24 bytes** across `LP64` (Linux/macOS x86-64, AArch64, RISC-V 64), `LLP64` (Windows x64), and `ILP32` (ARM32 EABI, RISC-V 32, x86-32 SysV, Win32), with `offsetof(ptr) == 0`, `offsetof(len) == 8`, and `offsetof(cap) == 16`. On `LP64`/`LLP64` the layout is the unchanged 3-word `{ void *ptr; uint64_t len; uint64_t cap; }` (24 bytes, `alignof == 8`). On `ILP32` (4-byte pointers), producers/consumers MUST insert the explicit `uint32_t _pad` after `ptr` and MUST zero-initialize it (`_pad = 0U`) at construction; consumers MUST NOT interpret `_pad` as data.
  - **Layout Invariance Across `ResilientT` Evolution**: Its size and field offsets are **strictly invariant** when an underlying resilient element type `ResilientT` grows or changes alignment across minor ABI upgrades (e.g., `v1.0`: `size = 12, align = 4 -> stride = 12` to `v1.1`: `size = 20, align = 8 -> stride = 24`), so compiled callers and generic container libraries remain binary-compatible without recompilation.
- **Implicit VWT Dictionary Passing**:
  - Every explicit `@export` resilient generic function receives one implicit `const fermix_vwt_t *T_vwt` dictionary parameter per resilient type parameter `T` (in declaration order, paired with any `const FmxPwtHeader *` interface witness pointers for `where T: Interface` bounds).
  - **Stride & Element Addressing**: The callee reads `size = T_vwt->size`, `align = T_vwt->align`, and `stride = T_vwt->stride` (`((size + align - 1) / align) * align`, satisfying `align | stride` and `size <= stride < size + align`). Element `i` (`0 <= i < len <= cap`) resides at byte offset `i * stride` from `(uint8_t *)handle->ptr`, guaranteeing natural `align`-byte alignment (`align | (i * stride)`), pairwise disjoint element slots `[i * stride, i * stride + size)` for `i != j`, and capacity-bounded allocation safety (`i * stride + size <= cap * stride`).
  - **Lifecycle Dispatch (Zero Global Cache, 100% Freestanding)**: Element default-initialization, copy, move/take, and destruction dispatch directly through `T_vwt->init_default`, `T_vwt->init_with_copy`, `T_vwt->assign_with_copy`, `T_vwt->init_with_take`, `T_vwt->assign_with_take`, and `T_vwt->destroy` (or bitwise `memcpy`/`memmove` fast-paths when `FERMIX_VWT_FLAG_TRIVIAL` / `FERMIX_VWT_FLAG_BITWISE_TAKABLE` is set). For non-trivial `Drop` types (`has_drop == true`), `init_with_copy` and `assign_with_copy` are `NULL` and the generic buffer helpers must not fall back to a silent bitwise copy (they return `0` unless `FERMIX_VWT_FLAG_TRIVIAL` is set), preventing double destruction. No global metadata cache, TLS, or hosted libc runtime is required.
- **Dual-Path Compilation & `@flatten` Prohibition (`E6001`)**:
  - **Monomorphized Fast Path (Default)**: All intra-module generic calls, static-link generic calls, and `@flatten` functions remain **100% monomorphized** at compile time with zero indirection, zero `FmxGenericBufHandle` erasure, and zero VWT dictionary lookups.
  - **Compile-Time Prohibition (`E6001`)**: Mixing `@flatten` with cross-boundary ABI-erased resilient generics (annotating an `@export` ABI-erased generic function with `@flatten`, or calling an ABI-erased VWT-dictionary generic from inside a `@flatten` function) is a hard compile-time error (`E6001`), because dynamic VWT function-pointer dispatch violates `@flatten`'s zero-indirect-call and zero-overhead flattening contract.
- **`.fmxi`, `export-h`, and `bindgen-rust` Emission Rules**:
  - **`.fmxi`**: Records explicit `@export` resilient generic declarations with their type parameters and `vwt_dict(T: const fermix_vwt_t *)` contract while continuing to exclude all internal monomorphizations.
  - **`export-h` (C23/C99/C89)**: Emits the `FERMIX_GENERIC_BUF_HANDLE_DEFINED` guard, the `FmxGenericBufHandle` struct with the ILP32 `uint32_t _pad` member, C11/C23-guarded `_Static_assert(sizeof(FmxGenericBufHandle) == 24, ...)` and `offsetof(ptr) == 0` / `offsetof(len) == 8` / `offsetof(cap) == 16` assertions on all platforms (`LP64`, `LLP64`, and `ILP32`), and `const fermix_vwt_t *T_vwt` parameters on exported resilient generic prototypes.
  - **`bindgen-rust`**: Emits `#[repr(C)] pub struct FmxGenericBufHandle` matching the same 24-byte layout on all platforms (including the zero-initialized `_pad: u32` on 32-bit targets) and matching `extern "C"` prototypes passing `*const fermix_vwt_t`.

## Dynamic Polymorphism (`dyn Interface`), Escaping `sink fn` Closures, Async Non-Binding & SIMD Boundary (`#98`, `#197`, `#203`, `#206`)

Fermix ABI 1.0.0-beta.2 consolidates the shipped Stage-1 lowering contracts for `#98` (see `docs/specs/INTERFACE_ESCAPING_CLOSURES_ASYNC_RFC.md` for full grammar and F-Core v2 details):

- **`dyn Interface` 2-Word Fat Pointer (`#197`)**:
  - Every `dyn Interface` value lowers to an exact 2-word fat pointer (`16` bytes on `LP64`, `8` bytes on `ILP32`): `{ void *data; const FmxPwtHeader *vtable; }` anchored directly to the 40-byte `"FMX1"` `FmxPwtHeader` (followed by an optional `drop_fn` and monotonic-prefix method slots).
  - Non-dyn-compatible interfaces (missing explicit receiver, method-level generics, or bare `Self` in non-receiver positions) are rejected with `E1011`.
  - Effect subtyping is strictly **contravariant**: a concrete `impl` may require at most the `using(...)` capabilities declared by the interface method (and `dyn Interface using(...)`), rejecting capability escalation at coercion time (`E2001`/`E3006`).
- **Escaping Owned Closures (`sink fn`, `#203`)**:
  - Coexists with non-escaping stack closures (`FmxClosure`, `E1004`). An escaping `sink fn` lowers to a concrete value-owned capture environment `FmxEnv_<id>` paired with a 2-word fat pointer `{ void *env; const FmxClosureVTable *vtable; }` carrying `{ call, drop, env_size, env_align }`.
  - Captures transfer by `sink` ownership move (use-after-`sink` emits `E1002`; capturing `inout` or non-escaping slices is forbidden with `E1004` — zero `'a` lifetime annotations). Auto-`Send` is derived from captured fields (`E5001` on cross-thread escape of non-`Send` captures).
  - `vtable->drop(env)` runs destructors of captured `Drop` fields in strict LIFO order and zeroes `env = NULL` for idempotent double-drop safety, with zero implicit heap allocation unless explicitly boxed under `using(Alloc)`.
- **Explicit Non-Binding of `async fn` / `.await` State Machines (`#206`)**:
  - `async fn` lowers to a module-internal, zero-hidden-alloc `enum`-tagged state machine struct (`FmxFuture_<fn>`) plus a `poll` function (`fmx_future_<fn>_poll`) and deterministic LIFO `errdefer`/`defer` cancellation unwind (`fmx_future_<fn>_cancel`).
  - Enforces three static safety invariants: **No-Self-Referential Future Rule (`E5003`)** (trivially relocatable by value, eliminating `Pin`), static frame ceiling **`@max_future_bytes(N)` (`E5004`)** (mirrored by C23 `_Static_assert`), and **`NoAwait` guard (`E5005`)** (forbidding `.await` while holding spinlocks or in-flight DMA handles).
  - **ABI Non-Binding Contract**: Synthesized `async fn` state machine layouts (`FmxFuture_<fn>`) are intentionally **NOT** bound to the `export "C"` stable ABI. Cross-boundary async APIs MUST expose explicit synchronous or opaque-handle / callback-driven `export "C"` shims so internal state-machine evolution never breaks binary compatibility.
- **`Simd[T, N]` Cross-Boundary Prohibition (`E6002`)**:
  - Portable `Simd[T, N]` vector types are **prohibited by value** across `export "C"` function signatures and inside `resilient struct` definitions (`E6002`), avoiding target-dependent vector register ABI divergence (SSE/AVX/NEON/RVV). Callers pass aligned scalar slices/buffers (`[T]` / `const T *`) across the ABI boundary.

## Library Profile & Zero-`stdio` Freestanding Trap Contract (`#200`, `#208`, `#199`)

- **Library Profile (`--profile=library`) & Pluggable Trap Hook (`--trap=hook`)**:
  - `--profile=library` emits embeddable C library artifacts with zero `main()`, zero `<stdio.h>` I/O, and zero implicit `abort()`/`exit()` calls, safe for linking into host apps, mobile SDKs, browsers, and kernels.
  - **Unified 1.0 Freestanding Trap Target Contract:** For Fermix 1.0, the single canonical freestanding/host trap entry point is:
    ```c
    FMX_NORETURN void fermix_trap_code(uint32_t code);
    ```
    (overridable at compile time via `FMX_TRAP(code)`; the parameter name is non-normative in C), replacing divergent legacy names (`fmx_trap_handler`, `fermix_os_trap`) across `--profile=freestanding`, `--profile=library`, and `--trap=hook` targets. Legacy `--profile=library` hook helpers (`fmx_trap_handler_t` / `fmx_set_trap_handler` / `fmx_trap_handler`) remain deprecated transitional compatibility shims pending 1.0 unification and MUST delegate to `fermix_trap_code`.
  - Under `--trap=hook` (and `--profile=freestanding` / `--profile=library`), unrecoverable faults invoke the host-supplied C ABI callback `FMX_NORETURN void fermix_trap_code(uint32_t code);`, guaranteeing zero `stdio` / `abort` linkage in the emitted object file.
- **Android API < 29 Runtime Compatibility (`#199`)**:
  - `runtime/fermix_std.c` (`fermix_os_time_ns`) uses POSIX `clock_gettime(CLOCK_MONOTONIC, ...)` on non-Windows targets and only calls C11 `timespec_get(&ts, TIME_UTC)` when `__ANDROID__` is undefined or `__ANDROID_API__ >= 29`, avoiding the Android API 29 `timespec_get` symbol on older NDK targets.

## Provenance, Drift Detection & Bidirectional C/Rust Interop (`#201`, `#202`, `#205`, `#84`, `#210`)

- **Opt-In Header Provenance (`--with-provenance`)**:
  - `fermix emit` / `export-h` / `bindgen-rust` with `--with-provenance` prepend one deterministic provenance comment line recording the source `.fmx` SHA-256, ABI version string, active compilation profile, and compiler version: `/* fermix-provenance: source_sha256=<64-hex> abi=<abi-version> profile=<hosted|freestanding|library|audit|verify> compiler=fermix-<compiler-version> */` for C outputs, or the same fields as a `// fermix-provenance: ...` line for Rust bindings. Provenance remains off by default so golden outputs stay byte-minimal.
- **Zero-Dependency ABI Diff & Semantic `.fmxi` Checker (`scripts/abi_diff.py`, `#264`)**:
  - Standalone Python 3 stdlib tool (`scripts/abi_diff.py`) compares single ABI files or directories (C headers, Rust bindings, `.fmxi`) across revisions, optionally stripping leading `fermix-provenance` comment headers, and also supports `--semantic <old.fmxi> <new.fmxi>` (and `--json-out`) for semantic `.fmxi` monotonic-prefix breaking-change detection.
  - Semantic `.fmxi` checking allows trailing PWT slot additions (`slot[K]` appended after an unchanged prefix `slot[0..K-1]`) and additive new exports/types, while rejecting existing PWT slot signature changes, slot removal, slot reordering, `@frozen` <-> `@resilient` layout switches, `@frozen` struct field changes, and `abi_magic` / `abi_version` / `abi_major` / `interface_hash` regressions.
- **Machine-Readable Introspection & Actionable Diagnostics**:
  - `fermix capabilities --format=json` emits the machine-readable `fmx-capabilities-v1` manifest advertising supported ABI profiles, CLI subcommands, and schema versions.
  - `fermix explain-abi` / `fermix export-h --explain-abi` outputs deterministic layout, calling-convention, and lowering explanations, and `--format=json` diagnostics emit stable `fix_id` tokens for automated refactoring and IDE/agent repair loops.
- **Bidirectional C/Rust Interop (`import-h`, `export-h`, `bindgen-rust`)**:
  - Alongside `export-h` and zero-unsafe `#![no_std]` `bindgen-rust`, Stage-1 ships `fermix import-h <header.h> [out.fmx]` (via host `clang -Xclang -ast-dump=json`) to import deterministic C header declarations (`struct`, `enum`, `typedef`, `extern` prototypes) directly into Fermix `extern "C"` modules.

## Package Container, Inline Signing Envelope & Capability Attenuation (Split Specification)

The `FMXPKG1` `.fmxlib` deterministic container format, the 16-byte inline post-quantum / Chinese-cryptography (`SM3`/`SM2`) crypto-agile signing envelope and registry, and the L1–L5 monotonic capability attenuation lattice have been moved to the standalone normative companion **[docs/package-security-spec.md](package-security-spec.md)** (aligned with `#209` and [`docs/specs/FMXLIB_AND_MANIFEST_RFC.md`](specs/FMXLIB_AND_MANIFEST_RFC.md) §3.2–§3.6):

- **`FMXPKG1` `.fmxlib` Container**: deterministic little-endian 40-byte header (`magic = "FMXPKG1\0"` + IEEE CRC-32), pre-sorted 40-byte TOC (`O(log N)` binary search), NUL-terminated UTF-8 string table, and 8-byte aligned `0x00`-padded payloads (`abi/public.h`, `meta/manifest.json`, `obj/{target}.o`) with zero timestamps/ownership metadata.
- **16-Byte Inline Signing Envelope**: zero-ASN.1, zero-heap, no-FPU `struct <HHBBH8s` header (`alg_id`, `sig_len`, `hash_id`, `flags = 0`, `reserved = 0`, `key_id[8]`) followed by `sig_bytes`, binding the package payload digest, `"FMX1"` ABI hash, `has_untrusted_asm` bit, and canonically sorted `declared_caps` into the canonical `FMXSIG1\0` transcript. The `hash_id` / `alg_id` registry SSOT (Core Mandatory PQ/Hybrid `0x0002–0x0009`, legacy Ring 3-only `0x0100–0x01FF`, fail-closed policy, and SM2 `Z_A`) is RFC §3.2–§3.6.
- **L1–L5 Monotonic Capability Attenuation**: universal strict `using(...)` with no global `--relaxed` flag, `[security].allow_caps` manifest whitelists, and the `O(1)` zero-heap lattice $\mathrm{attenuate}(p, ev, r) = p \cap \mathrm{Ceiling}(ev) \cap r$ with the cross-guest isolation invariant mechanically proven in `fermix-formal/FermixFormal/CapAttenuation.lean`.

See [docs/package-security-spec.md](package-security-spec.md) for the full normative specification.
