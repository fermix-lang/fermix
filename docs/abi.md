# Fermix ABI 1.0 Pre-Freeze Specification (Shared 16-Byte `"FMX1"` `FmxAbiHeader`)

> **Note / 说明** *(last synced at commit `e6b38ce` / 最后同步基线：`e6b38ce`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

> **Status: Fermix ABI `1.0.0` Specification** — This specification locks the updated **Fermix ABI 1.0 (`"FMX1"`)** binary contract prior to the final `1.0` freeze: a shared 16-byte **`FmxAbiHeader`** prefix at offset `0` of `fermix_vwt_t` (`144 B` LP64 / `120 B` ILP32, pointer-only), `FmxPwtHeader` (`64 B`, exact 1 CPU cache line, full 256-bit `interface_hash[4]`, `reserved = 0` MBZ, `drop_fn` at offset `64`), and minimal 2-slot **`FmxClosureVTable_<sig>`** (`32 B` LP64 / `24 B` ILP32, no `env_size`/`env_align`/`FmxClosureFn`); caller-owned/view-only `FmxGenericBufHandle` (`24 B`, no `alloc_vtable`); per-signature strongly-typed closure structs; module/hash-scoped `FMX_RES_*` result guards with padding zeroing; `BitSet[E, U]` entry `VALID_MASK` validation; paired `FMX_PACKED_BEGIN`/`FMX_PACKED_END`; and the 24-byte inline signing envelope (`<HBBI16s`).
>
> **Normative vs. Informative (RFC 2119 / RFC 8174):** The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT", "SHOULD", "SHOULD NOT", "RECOMMENDED", "NOT RECOMMENDED", "MAY", and "OPTIONAL" in this document are to be interpreted as described in RFC 2119 and RFC 8174 when, and only when, they appear in all capitals. Sections specifying binary layouts, calling conventions, registries, and compatibility rules are **Normative**; rationale, examples, and roadmap notes are **Informative**.
>
> **Freeze Policy:** Once frozen, the `1.0` surface (Core B1–B26, 16-byte `FmxAbiHeader`, `fermix_vwt_t`, 64-byte `FmxPwtHeader`, `FmxClosureVTable`, `FmxGenericBufHandle`, `.fmxi` grammar, and registry IDs) MUST NOT change incompatibly within the `1.x` line; breaking changes require a new major ABI line. Additive evolution MUST follow the monotonic-prefix, `struct_bytes >= MIN_BYTES`, and append-only rules below. `FmxAbiHeader` fields and `flags` are immutable post-release.

**Versioning & Compatibility (Normative):**

| Surface | Value / Rule |
| --- | --- |
| Compiler release | `2026.12.29-abi1` (CalVer `vYYYY.MM.DD-<compat>`) |
| ABI version string | `1.0.0` (shared 16-byte `"FMX1"` `FmxAbiHeader`) |
| Wire protocol magic | `"FMX1"` (`0x464D5831`), `abi_major = 1` via shared 16-byte `FmxAbiHeader` at offset `0` of `fermix_vwt_t`, `FmxPwtHeader`, and `FmxClosureVTable` |
| `.fmxi` header | `// fermix-module-interface v1.0`, `abi_version = "FMX1";` |
| `meta/manifest.json` `abi_version` | ABI line string `"1.0"` (major.minor; pre-GA beta suffix is not encoded). Pre-link consumers MUST compare it for exact equality against the accepted ABI line `A` and reject mismatches. |

**Proven Boundary vs. Planned Roadmap (Informative):**

| Capability | Status |
| --- | --- |
| Stage-1 ABI projections (`export-h`, `bindgen-rust`, `emit-fmxi`, `import-h`, `--with-provenance`, `capabilities`, `explain-abi`) and golden/adversarial gates | **Delivered** in `bootstrap/stage1/` and verified by `scripts/verify-abi-v1.py` and `scripts/verify-abi-adversarial.py`. |
| `FMXPKG1` `.fmxlib` pack/inspect/verify/extract-obj, `fermix.toml`/`fermix.lock` validation, and crypto registry policy/transcript helpers | **Reference implementation delivered** in pure Python under `tools/fermix-pkg/`; it validates container structure, manifests, and algorithm policy but does **not** ship cryptographic signing or signature-verification primitives. |
| Compiler-native `.fmxlib` linking, native signature verification, kernel/loader enforcement, and binding the module's `"FMX1"` ABI hash / declared `using(...)` capability set into signed transcripts | **Planned** (specified contract; not yet emitted or enforced by the Stage-1 compiler or `fermix-pkg`). |

**ABI 1.0 Closure Wave Status (`#786`–`#790`, Informative):**

| Surface | Delivered behavior (locked by) | Remaining tracked gap |
| --- | --- | --- |
| `export "C"` `fmx_str_t` lowering (`#786`) | `--lib` / `--profile=library` exported `str` parameters keep the by-value `fmx_str_t` ABI; string-literal arguments lower to `(fmx_str_t){ (const uint8_t *)"...", sizeof("...") - 1 }` compound literals (never bare `char *`), `s as usize` / integer casts unwrap the marked `str` parameter instead of emitting an invalid struct-to-integer cast, and `let copy: str = s;` / inferred local re-bindings retain `fmx_str_t`. Locked by `tests/test_abi_export_str_literal.py` with `KNOWN_FMX_STR_EXPORT_FAILURES = frozenset()`. | Lowering is scoped to exported `--lib` body sites above; standalone non-`--lib` `export "C"` emission, `str` inside aggregate/fallible return types, and `extern "C"` imported `fmx_str_t` boundaries are not covered by dedicated lowering tests yet. |
| `BitSet[E, U]` `VALID_MASK` entry guard (`#787`) | Direct `BitSet[E, U]` value and pointer (`*T` / `@byref` / `inout`) parameters of `export "C"` and `emit --lib` functions emit `if (FMX_UNLIKELY((p & ~(Enum_VALID_MASK)) != 0))` followed by `FMX_TRAP_MSG(FMX_TRAP_AUDIT, "invalid BitSet bits")` at function entry (standalone exports emit the flag `#define`s once per function; `--lib` reuses header macros). Locked by `tests/test_abi_bitset_export.py` with `KNOWN_MISSING_BITSET_GUARDS = frozenset()`. | `BitSet` fields nested inside exported aggregate parameters and values received from imported `extern "C"` boundaries are not individually guarded at call sites yet. |
| `FmxPwtHeader._pad` cold-path rejection (`#788`) | Generated C headers (`fmx_pwt_header_is_valid`) and `bindgen-rust` bind validator now reject `pwt->_pad != 0U` / `hdr._pad != 0` together with `abi_magic`, `abi_major`, `interface_hash[4]`, and monotonic `struct_bytes` checks; hot-path dispatch remains the lightweight `i < pwt->slot_count` check only. `scripts/verify-abi-adversarial.py` locks this with `PWT_PAD_NONZERO_RATCHET_EXPECT_VALID = 0`. | None tracked for the cold-path header contract. |
| `frozen enum` `.payload` union (`#789`) | `export-h`, `emit --lib` / `--profile=library`, and standalone C emission all spell the payload union `} payload;` (enum constructors and match/field access use `.payload.<Variant>`), matching `bindgen-rust`'s `_payload` union. `tests/test_abi_three_way_layout.py` locks three-way parity with `known_mismatch = False`. | None tracked. |
| `interface subscript` cross-DLL verification | `scripts/verify-abi-adversarial.py` validates `__subscript` / `__subscript_mut` monotonic-prefix dispatch across a real shared-library boundary on Linux ELF `.so` (C23 host with ASan+UBSan), plus C++23 hosts and Rust `#![no_std]` bindings. | Native Win64 `.dll` runtime execution of `CI-1f` is host-gated (`os.name == "nt"`) and is not exercised in the Linux CI lane. |

This document specifies the authoritative **Fermix ABI 1.0.0** C/FFI, binary container, and capability contract implemented by the zero-Rust Stage-1 self-hosting compiler (`fermix`, `AbiModule` SSOT) and verified by `scripts/verify-abi-v1.py`, `scripts/verify-abi-adversarial.py`, and `tests/test_abi_v2_c23_lowering_contracts.py`.

**Header & Table Contract:** Fermix ABI 1.0 unifies all witness table headers under the canonical **16-byte `FmxAbiHeader`** (`"FMX1"`, `0x464D5831`, `abi_major = 1U`, `struct_bytes`, `flags`) placed at offset `0` of Value Witness Tables (`fermix_vwt_t`: `144 B` LP64 / `120 B` ILP32), Protocol Witness Tables (`FmxPwtHeader`: `64 B`, exact 1 CPU cache line, full 256-bit `interface_hash[4]`), and escaping closure vtables (`FmxClosureVTable`), consolidating dynamic polymorphism (`dyn Interface`), escaping `sink fn` closures, non-binding `async fn`/`.await` state machines and `Simd[T, N]` boundaries, `--profile=library` / `--trap=hook` zero-`stdio` host contracts, provenance/drift tooling, `FMXPKG1` `.fmxlib` containers with 24-byte crypto-agile inline signing envelopes, and L1–L5 monotonic capability attenuation.

## Shared 16-Byte `FmxAbiHeader` Prefix (Normative)

Every ABI 1.0 witness table (`fermix_vwt_t`, `FmxPwtHeader`, and `FmxClosureVTable`) MUST place the identical **16-byte, 4-byte-aligned `FmxAbiHeader`** at offset `0` with **zero implicit padding**:

```c
#ifndef FERMIX_ABI_HEADER_DEFINED
#define FERMIX_ABI_HEADER_DEFINED
#define FERMIX_ABI_MAGIC            UINT32_C(0x464D5831) /* "FMX1" */
#define FERMIX_ABI_MAJOR            1U
#define FERMIX_ABI_HEADER_BYTES     16U
#define FERMIX_ABI_FLAG_COMPAT_MASK   UINT32_C(0x0000FFFF) /* low 16 bits: advisory/hints, unknown ignored */
#define FERMIX_ABI_FLAG_INCOMPAT_MASK UINT32_C(0xFFFF0000) /* high 16 bits: mandatory, unknown fail-closed */

typedef struct FmxAbiHeader {
    uint32_t abi_magic;     /* offset  0..4  (4 B): 0x464D5831 ("FMX1") */
    uint16_t abi_major;     /* offset  4..6  (2 B): 1U for the ABI 1.x line */
    uint16_t abi_minor;     /* offset  6..8  (2 B): 0U for v1.0, monotonic minor revision */
    uint32_t struct_bytes;  /* offset  8..12 (4 B): total byte size of enclosing table struct */
    uint32_t flags;         /* offset 12..16 (4 B): table-specific immutable feature flags */
} FmxAbiHeader;
#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(FmxAbiHeader) == FERMIX_ABI_HEADER_BYTES, "FmxAbiHeader must be 16 bytes");
_Static_assert(_Alignof(FmxAbiHeader) == 4, "FmxAbiHeader must be 4-byte aligned");
_Static_assert(offsetof(FmxAbiHeader, abi_magic) == 0, "FmxAbiHeader abi_magic offset");
_Static_assert(offsetof(FmxAbiHeader, abi_major) == 4, "FmxAbiHeader abi_major offset");
_Static_assert(offsetof(FmxAbiHeader, abi_minor) == 6, "FmxAbiHeader abi_minor offset");
_Static_assert(offsetof(FmxAbiHeader, struct_bytes) == 8, "FmxAbiHeader struct_bytes offset");
_Static_assert(offsetof(FmxAbiHeader, flags) == 12, "FmxAbiHeader flags offset");
#endif
#endif
```

- **Shared `flags` Mask Discipline**: All ABI 1.0 witness tables (`fermix_vwt_t`, `FmxPwtHeader`, and `FmxClosureVTable`) share the disjoint, exhaustive 32-bit flag split:
  - Low 16 bits (`FERMIX_ABI_FLAG_COMPAT_MASK = 0x0000FFFF`): advisory/compatible hints; unknown bits MUST be ignored on read and pass validation monotonically.
  - High 16 bits (`FERMIX_ABI_FLAG_INCOMPAT_MASK = 0xFFFF0000`): mandatory/breaking feature bits; any unknown or unsupported bit MUST fail closed at load/bind validation.
  - In `bindgen-rust`, both constants are exported explicitly (`FERMIX_ABI_FLAG_COMPAT_MASK: u32 = 0x0000_FFFF`, `FERMIX_ABI_FLAG_INCOMPAT_MASK: u32 = 0xFFFF_0000`).
- **Monotonic Size Validation (`struct_bytes >= MIN_BYTES`)**: All table header validation checks MUST test `header.struct_bytes >= MIN_BYTES` (NOT strict `==`) so future minor revisions can append trailing fields monotonically without breaking existing consumers.
- **Immutability Contract**: `FmxAbiHeader` and its `flags` field are immutable post-release; producers MUST initialize them once in `.rodata` / `.data.rel.ro`, and consumers MUST NOT mutate them.

## Platform & Representation Guarantees (B3, B9–B10, B15, B20–B21)

- **Byte Order & Integer Arithmetic (B20)**: Little-Endian, Two's Complement signed integers (`int8_t`..`int64_t`, `uint8_t`..`uint64_t`, `ptrdiff_t`, `size_t`).
- **Boolean Representation (B10)**: 1-byte `bool` restricted to `{0, 1}` (`_Static_assert(sizeof(bool) == 1)`).
- **Fixed Enum Width (B3)**: All public unit enums use explicit `typedef uint32_t <Name>;` with an accompanying anonymous `enum { ... };` (and `#[repr(u32)]` in Rust bindings) to eliminate compiler-dependent `enum` widths (`-fshort-enums` safe).
- **Strings (`fmx_str_t` vs `CStr`, B9, B20)**:
  - `fmx_str_t`: `typedef struct fmx_str_t { const uint8_t *ptr; size_t len; } fmx_str_t;` — non-NUL-terminated UTF-8 byte slice view.
  - `CStr`: `const char *` — NUL-terminated C string pointer for legacy libc/POSIX interop.
- **Closures (B15)**: Zero-argument `typedef void (*FmxClosureFn)(void);` is **removed in ABI 1.0.0** because casting mismatched function signatures through `void (*)(void)` causes undefined behavior under C23, Clang CFI, and `wasm32` indirect-call signature checking. Non-escaping stack closures MUST use per-signature strongly-typed closure structs carrying the exact 2-word fat-pair layout (`16` bytes LP64 / `8` bytes ILP32):
  ```c
  /* Example for fn(i64) -> i64 */
  typedef struct FmxClosure_i64_to_i64 {
      int64_t (*fn)(void *env, int64_t arg0);
      void *env;
  } FmxClosure_i64_to_i64;
  ```
  `bindgen-rust` projects the identical 16-byte (LP64) / 8-byte (ILP32) layout as `#[repr(C)] pub struct FmxClosure_<sig> { pub fn_ptr: Option<unsafe extern "C" fn(*mut c_void, ...) -> ...>, pub env: *mut c_void }`. Escaping owned `sink fn` closures use `FmxClosureVTable` with the 16-byte `FmxAbiHeader` at offset `0` (see below).
- **No-Unwind Contract (B21)**: Fermix never unwinds stacks across FFI boundaries (no C++ exceptions, no DWARF unwinding). Recoverable errors return a `T ! E` result struct following the target platform's standard C ABI aggregate return classification (e.g., up to two registers per field class on SysV AMD64 / AAPCS64 when `sizeof(result) <= 16`, or `{1, 2, 4, 8}`-byte scalar registers on Win64 MSVC with all other sizes via hidden `sret` pointer; authoritative rules in `AbiClassifier.lean`); unrecoverable faults call `FMX_NORETURN void fermix_trap_code(uint32_t trap_code);`.

## Calling Convention, Parameters & Tagged Types (B1–B2, B5, B7–B8, B19, B22)

- **Fallible Return `T ! E` (B1)**: Lowered to a compact C `struct` returned strictly according to the target platform's standard C ABI aggregate return classification (`AbiClassifier.lean`: e.g., on SysV AMD64 / AAPCS64 structs `<= 16` bytes follow per-eightbyte INTEGER/SSE register classification, while on Win64 MSVC only `{1, 2, 4, 8}`-byte aggregates return by register and all other sizes use the hidden `sret` pointer). Producers MUST zero-initialize the entire result struct (e.g., `memset(&res, 0, sizeof(res))` or C designated-initializer zero-fill) before writing `is_ok` and the active union member so **all padding bytes are deterministically zeroed** across FFI boundaries (preventing uninitialized-memory leakage and ensuring deterministic comparison/hashing):
  ```c
  typedef struct fmx_res_<mod>_T_E {
      uint8_t is_ok;
      union {
          C_T ok;      /* uint8_t _unit; when T is () or void */
          C_E err;
      } u;
  } fmx_res_<mod>_T_E;
  ```
- **Read-Only Parameters `x: T` — Route A (B2)**: Plain `x: T` is a semantic read-only borrow (legacy `in T` parameter syntax is retired and hard-rejected). For internal Fermix functions, the compiler transparently chooses pass-by-value vs. `const C_T * FMX_RESTRICT` for large aggregates. At `export "C"` / `extern "C"` FFI boundaries, explicit C ABI rules apply with **no hidden compiler-invented pointer indirection**: scalar and C-compatible types pass by value by default, and pointer semantics require explicit `*T` (`const T *` / `*const T` in Rust), `*var T` (`T *` / `*mut T` in Rust), `@byref x: T` (`const C_T * FMX_RESTRICT x`, read-only struct pointer borrow with `x.field` -> `x->field` inside the callee and `E1008` mutation rejection), or `inout T` (`C_T * FMX_RESTRICT`). Passing a non-`inout`, non-`@byref` struct exceeding `4096` bytes (`4 KiB`) by value across `export "C"` emits a non-fatal warning to `stderr` recommending `@byref` or an opaque handle without changing the ABI. Fixed-array parameters `[T; N]` decay under the C ABI to `const T *` (and `T *` for `inout`) in `unsafe extern "C"` Rust declarations, with safe wrappers accepting `[T; N]` / `&mut [T; N]` and passing `.as_ptr()` / `.as_mut_ptr()`.
- **Tagged `frozen enum` (B8)**: Deterministic C layout with explicit 32-bit tag and `payload` union (no implicit Extra Inhabitants):
  ```c
  typedef struct MyEnum {
      uint32_t tag;
      union { ... } payload;
  } MyEnum;
  ```
  `bindgen-rust` emits the matching `#[repr(C)]` outer tag struct, `#[repr(C)]` `_payload` union, per-variant payload structs, and `Enum_Tag_<Variant>: u32` constants.
  All C projections (`export-h`, `emit --lib` / `--profile=library`, and standalone emission) use the canonical `} payload;` member name and `.payload.<Variant>` accessors; `.data` is never emitted for payload enums (`#789`).
- **ZST & Capability Erasure (B19)**: Zero-sized types (`()`, `void`, empty unit structs) and stateless capability tokens (`FsCap`, `NetCap`, `Alloc`) are erased completely from exported C ABI parameter lists. Empty `frozen struct` definitions still occupy 1 byte in both C (`uint8_t _empty;`) and Rust (`pub _empty: u8`) so embedded layouts never diverge. *(Note: unifying surface `unit` with `()` / `void` and full `@print_kv` `using(IO)` enforcement in Stage-1 are tracked under `#549`.)*
- **Root Capability Injection at Entry Point (B5)**: Capabilities declared on `fn main(...) using(...)` are supplied via **Root Capability Injection** by the host/runtime and attenuated/delegated down the call graph (`main` still never receives `Mem`, `Asm`, or `Spawn` implicitly; see `SPEC.md` §3.5).
- **Symbol Visibility & Generics (B22)**: Exported C ABI symbols carry `FMX_EXPORT` (`__attribute__((visibility("default")))` / `__declspec(dllexport)`), while non-exported internal functions and generic monomorphs remain `static` / `FMX_HIDDEN` and are never exported as stable ABI symbols.

## Header Hygiene & Profiles (B6–B7, B16, B20)

- **Unique C89-Safe Header Guards (B6)**: Every generated header emits `#ifndef FERMIX_ABI_<MODULE_UPPER>_H` / `#define FERMIX_ABI_<MODULE_UPPER>_H` (plus `#pragma once` on C99/C23) and compiles cleanly under `gcc -std=c89 -pedantic -ffreestanding`. Each fallible result typedef MUST avoid reserved double-underscore macro prefixes (`__FMX_RES_*` is retired) and use a module/hash-scoped guard `#ifndef FMX_RES_<MOD>_<T>_<E>_DEFINED` / `#define FMX_RES_<MOD>_<T>_<E>_DEFINED` so headers from multiple modules can share a translation unit without colliding or violating ISO C reserved-identifier rules.
- **Portable Header Macros & Endian Guard (B20)**: Generated headers reject big-endian targets at compile time via `__ORDER_BIG_ENDIAN__` `#error`, use a Windows tri-state `FMX_EXPORT` macro (`dllexport` under `FMX_BUILD_DLL` / `FMX_BUILDING_DLL` / `FMX_DLL_EXPORT` / `FMX_EXPORTS`, `dllimport` under `FMX_DLL_IMPORT` / `FMX_IMPORT_DLL` / `FMX_IMPORT` / `FMX_USING_DLL` / `FMX_USE_DLL`, and empty for static builds when neither is defined), and define `FMX_WEAK` and `FMX_NORETURN` for MSVC (`_MSC_VER`) in addition to GCC/Clang. Packed structs MUST use the paired macros **`FMX_PACKED_BEGIN`** / **`FMX_PACKED_END`** (`#pragma pack(push, 1)` / `#pragma pack(pop)` under `_MSC_VER`; empty on GCC/Clang where the struct carries `__attribute__((packed))`) instead of a single unpaired `FMX_PACKED` macro. `--profile=library` headers declare the trap codes and the `fmx_trap_handler_t` / `fmx_set_trap_handler` / `fmx_trap_handler` hook contract.
- **Lock-Free Atomics Guard (B16)**: `<stdatomic.h>` and `_Static_assert(ATOMIC_POINTER_LOCK_FREE == 2, ...)` are guarded by `#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L && !defined(__STDC_NO_ATOMICS__)` so C89/C99 consumers never fail. Under `_MSC_VER`, the assertion checks `ATOMIC_POINTER_LOCK_FREE >= 1` (MSVC's `<stdatomic.h>` defines it as `1`), while GCC/Clang targets retain `== 2`.
- **Windows Toolchain Boundary (C23 `auto` vs. MSVC)**: Compiling emitted Fermix C23 `.c` implementation files (which use C23 `auto`) requires `clang`, `gcc` 14+, or `zig cc`. MSVC (`cl.exe`) is supported for **consuming** exported C89/C99/C11 `.h` headers against libraries compiled with `clang`/`gcc`/`zig cc`, not for compiling emitted C23 `.c` sources directly.
- **Noreturn Trap Contract (B7)**: `fermix_trap_code(uint32_t trap_code)` is annotated with `FMX_NORETURN` (`[[noreturn]]` in C23, `_Noreturn` in C11, `__attribute__((noreturn))` on GCC/Clang, empty in portable C89).
- **Kernel Profile (`--profile=kernel` / `--profile=fmx-kernel`, B20)**: Enables freestanding codegen with zero hosted libc dependencies and documents the required x86_64 kernel C flags (`-ffreestanding -fno-builtin -mno-red-zone -mno-sse -mno-avx`).

## Resilient ABI & Value Witness Table `"FMX1"` (B4, B13–B14, B17–B18, B24)

- **Canonical `"FMX1"` VWT (B4, B13–B14, B17–B18)**:
  - Stored in `.rodata` / `.data.rel.ro` via the module-namespaced symbol `FMX_EXPORT extern const fermix_vwt_t fmx_vwt_<module>_<Type>;` (auto-emitted by Stage-1 C23 codegen along with 6 static lifecycle witness trampolines) with zero hidden global or TLS state.
  - **Cross-DLL-Safe Accessor**: Every exported VWT is accompanied by `FMX_EXPORT const fermix_vwt_t *fmx_get_vwt_<module>_<Type>(void);`, which returns `&fmx_vwt_<module>_<Type>` from inside the defining module so DLL/shared-library consumers avoid cross-DLL `const` data imports and `.data.rel.ro` relocation pitfalls while keeping the existing data symbol for backwards compatibility.
  - Fields (shared 16-byte `FmxAbiHeader` at offset `0`, zero implicit padding): `FmxAbiHeader header` (offset `0..16`, containing `abi_magic = FERMIX_ABI_MAGIC`, `abi_major = FERMIX_ABI_MAJOR`, `abi_minor`, `struct_bytes = sizeof(fermix_vwt_t)`, `flags`), `uint16_t proof_alg` (offset `16..18`, `FERMIX_PROOF_ALG_NONE = 0U`, `FERMIX_PROOF_ALG_SHA256 = 1U`, `FERMIX_PROOF_ALG_BLAKE3 = 2U`), `uint16_t _pad0` (offset `18..20`, MUST be `0`), `uint32_t _pad1` (offset `20..24`, MUST be `0`), `uint64_t size` (offset `24..32`), `uint64_t align` (offset `32..40`), `uint64_t stride` (offset `40..48`, `align_up(size, align)`), `uint8_t proof_hash[32]` (offset `48..80`, algorithm-agnostic), six lifecycle function pointers (offset `80..80 + 6 * sizeof(void (*)(void))`: `init_default`, `init_with_copy`, `assign_with_copy`, `destroy`, `init_with_take`, `assign_with_take`), and `uint64_t reserved[2]`.
  - **Pointer-Dependent Table Size (`LP64` vs. `ILP32`/`wasm32`) — In-Memory Table vs. Fixed Wire Header:** Unlike fixed-width wire headers (such as the 64-byte `FmxPwtHeader` and 24-byte `FmxGenericBufHandle`), `fermix_vwt_t` is an **in-memory pointer table** containing 6 native function pointers (`offset 80..`): its total size is therefore `80 + 6 * sizeof(void *) + 16`, i.e., **`144 B` on `LP64`/`LLP64`** (`8`-byte pointers, `reserved` at offset `128`) and **`120 B` on `ILP32`/`wasm32`** (`4`-byte pointers, `reserved` at offset `104`, zero implicit padding on both). Producers MUST populate `header.struct_bytes` with `sizeof(fermix_vwt_t)` for the target ABI, and consumers MUST validate `header.struct_bytes >= sizeof(fermix_vwt_t)` (monotonic tail-append evolution).
  - **Pointer-Only Passing Contract (No By-Value Copy)**: `fermix_vwt_t` MUST always be passed and referenced strictly by pointer (`const fermix_vwt_t *`); callers and consumers MUST NOT copy `fermix_vwt_t` by value (doing so truncates future minor-version tail extensions). In `bindgen-rust`, `pub struct fermix_vwt_t` intentionally does **not** derive `Copy` or `Clone`.
  - **`reserved[2]` and `_pad` Contract**: v1.0 producers MUST zero-initialize `_pad0 = 0; _pad1 = 0; reserved[0] = 0; reserved[1] = 0;`. Cold validation (`fmx_vwt_valid`) rejects non-zero `_pad0` / `_pad1`, and consumers MUST NOT read `reserved[0..1]` unless the corresponding feature flag is set.
  - Feature flags (stored in `header.flags`, immutable post-release; inherits the shared `FmxAbiHeader` mask discipline): `FERMIX_VWT_FLAG_COMPAT_MASK` aliases `FERMIX_ABI_FLAG_COMPAT_MASK` (low 16 bits, including `FERMIX_VWT_FLAG_TRIVIAL = 1u << 0` and `FERMIX_VWT_FLAG_BITWISE_TAKABLE = 1u << 1`), and `FERMIX_VWT_FLAG_INCOMPAT_MASK` aliases `FERMIX_ABI_FLAG_INCOMPAT_MASK` (high 16 bits, unknown fail-closed).
  - **Complete C `struct` Definition (as emitted by `export-h`)**:
    ```c
    #ifndef FERMIX_VWT_T_DEFINED
    #define FERMIX_VWT_T_DEFINED
    #define FERMIX_VWT_MAGIC FERMIX_ABI_MAGIC
    #define FERMIX_VWT_FLAG_TRIVIAL (1u << 0)
    #define FERMIX_VWT_FLAG_BITWISE_TAKABLE (1u << 1)
    #define FERMIX_VWT_FLAG_COMPAT_MASK UINT32_C(0x0000FFFF)
    #define FERMIX_VWT_FLAG_INCOMPAT_MASK UINT32_C(0xFFFF0000)
    #define FERMIX_PROOF_ALG_NONE 0U
    #define FERMIX_PROOF_ALG_SHA256 1U
    #define FERMIX_PROOF_ALG_BLAKE3 2U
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
    #if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
    _Static_assert(offsetof(fermix_vwt_t, header) == 0, "fermix_vwt_t header offset");
    _Static_assert(offsetof(fermix_vwt_t, proof_alg) == 16, "fermix_vwt_t proof_alg offset");
    _Static_assert(offsetof(fermix_vwt_t, _pad0) == 18, "fermix_vwt_t _pad0 offset");
    _Static_assert(offsetof(fermix_vwt_t, _pad1) == 20, "fermix_vwt_t _pad1 offset");
    _Static_assert(offsetof(fermix_vwt_t, size) == 24, "fermix_vwt_t size offset");
    _Static_assert(offsetof(fermix_vwt_t, align) == 32, "fermix_vwt_t align offset");
    _Static_assert(offsetof(fermix_vwt_t, stride) == 40, "fermix_vwt_t stride offset");
    _Static_assert(offsetof(fermix_vwt_t, proof_hash) == 48, "fermix_vwt_t proof_hash offset");
    _Static_assert(offsetof(fermix_vwt_t, init_default) == 80, "fermix_vwt_t init_default offset");
    _Static_assert(offsetof(fermix_vwt_t, reserved) == 80 + 6 * sizeof(void (*)(void)), "fermix_vwt_t reserved offset");
    _Static_assert(sizeof(fermix_vwt_t) == 80 + 6 * sizeof(void (*)(void)) + 2 * sizeof(uint64_t), "fermix_vwt_t size");
    _Static_assert(_Alignof(fermix_vwt_t) == _Alignof(uint64_t), "fermix_vwt_t align");
    #if defined(UINTPTR_MAX) && UINTPTR_MAX == UINT64_MAX
    _Static_assert(sizeof(fermix_vwt_t) == 144, "fermix_vwt_t must be 144 bytes on LP64/LLP64");
    _Static_assert(offsetof(fermix_vwt_t, reserved) == 128, "fermix_vwt_t reserved offset on LP64/LLP64");
    #elif defined(UINTPTR_MAX) && UINTPTR_MAX == UINT32_MAX
    _Static_assert(sizeof(fermix_vwt_t) == 120, "fermix_vwt_t must be 120 bytes on ILP32/wasm32");
    _Static_assert(offsetof(fermix_vwt_t, reserved) == 104, "fermix_vwt_t reserved offset on ILP32/wasm32");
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
        const fermix_vwt_t *vwt = fmx_get_vwt_resilient_export_Account();
        return (sum.cents == 1300 &&
                vwt->header.abi_magic == FERMIX_ABI_MAGIC &&
                vwt->header.abi_major == FERMIX_ABI_MAJOR &&
                vwt->header.struct_bytes >= sizeof(fermix_vwt_t)) ? 0 : 1;
    }
    ```
- **"Born Frozen" Compatibility Rule (B24)**: Switching an existing public type between `frozen` (transparent layout) and `resilient` (opaque handle + VWT) is a breaking ABI change and is rejected by `verify_born_frozen_compat()` in `scripts/verify-abi-v1.py`.
- **Stable Plain-Text Module Interface `.fmxi` (B26)**:
  - Emitted deterministically from the canonical `AbiModule` SSOT via `fermix emit-fmxi <input.fmx> [out.fmxi | -o <out.fmxi>]`.
  - Contains the header `// fermix-module-interface v1.0`, `abi_version = "FMX1";`, `endian = "little";`, public `enum`, `@frozen`, and opaque `@resilient` type declarations, `@export("C") pub fn` signatures preserving canonical read-only (`x: T`), `inout`, and `sink` parameter modes and `T ! E` fallible returns (with ZST/capability erasure), and a `vwt fmx_vwt_<module>_<Type>` contract summary for resilient types.
  - Strictly excludes private implementation bodies, private resilient fields, and generic monomorphizations, and is golden-snapshot verified by `scripts/verify-abi-v1.py`.

## Monotonic-Prefix Protocol Witness Table (`FmxPwtHeader` / `fermix_pwt_t`, `"FMX1"`, `v1.0.0` / `#138`)

For dynamically dispatched resilient interfaces across shared-library boundaries, Fermix defines a static, immutable **Monotonic-Prefix Protocol Witness Table (PWT)** stored in `.rodata` with zero heap allocation, zero global metadata cache, and full `--profile=freestanding` / `--profile=kernel` compatibility. Intra-module, static, and `@flatten` calls remain 100% monomorphized with zero PWT indirection.

- **Canonical C23/C99/C89-Compatible `FmxPwtHeader` (`fermix_pwt_t`) Layout (64 bytes — exact 1 CPU cache line, 0 bytes implicit padding on `LP64` & `ILP32`)**:
  ```c
  #ifndef FERMIX_PWT_T_DEFINED
  #define FERMIX_PWT_T_DEFINED
  #define FERMIX_PWT_MAGIC        FERMIX_ABI_MAGIC /* 0x464D5831 ("FMX1") */
  #define FERMIX_PWT_ABI_MAJOR    FERMIX_ABI_MAJOR /* 1U */
  #define FERMIX_PWT_HEADER_BYTES 64U

  typedef struct FmxPwtHeader {
      FmxAbiHeader header;        /* offset  0..16 (16 B): shared "FMX1" prefix (struct_bytes >= 64 + (1 + slot_count) * sizeof(void (*)(void))) */
      uint32_t slot_count;        /* offset 16..20 ( 4 B): populated trailing method witness slots */
      uint32_t _pad;              /* offset 20..24 ( 4 B): MUST be zero-initialized (0U) */
      uint64_t interface_hash[4]; /* offset 24..56 (32 B): full 256-bit SHA-256(<module>::<Interface> + required non-default slot signatures) */
      uint64_t reserved;          /* offset 56..64 ( 8 B): MUST be zero-initialized (UINT64_C(0)) */
  } FmxPwtHeader;
  typedef FmxPwtHeader fermix_pwt_t;
  #if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
  _Static_assert(sizeof(FmxPwtHeader) == FERMIX_PWT_HEADER_BYTES, "FmxPwtHeader must be 64 bytes (1 cache line)");
  _Static_assert(offsetof(FmxPwtHeader, header) == 0, "FmxPwtHeader header offset");
  _Static_assert(offsetof(FmxPwtHeader, slot_count) == 16, "FmxPwtHeader slot_count offset");
  _Static_assert(offsetof(FmxPwtHeader, _pad) == 20, "FmxPwtHeader _pad offset");
  _Static_assert(offsetof(FmxPwtHeader, interface_hash) == 24, "FmxPwtHeader interface_hash offset");
  _Static_assert(offsetof(FmxPwtHeader, reserved) == 56, "FmxPwtHeader reserved offset");
  #endif
  #endif
  ```
  - **Zero Implicit Padding Guarantee**: Every field sits at its natural alignment boundary (`0, 16, 20, 24, 56`) and `sizeof(FmxPwtHeader) == 64` (exact 1 CPU cache line, `64 % 8 == 0` and `64 % 4 == 0`), guaranteeing zero internal or tail padding on both `LP64` and `ILP32` and natural pointer alignment (`8` B on `LP64`, `4` B on `ILP32`) for the immediately following function-pointer slot table at offset `64`.
  - **`_pad` and `reserved` Zero-Initialization Contract (MBZ-on-write, ignore-unless-flagged-on-read)**: Producers MUST zero-initialize `_pad = 0U; reserved = UINT64_C(0);`. Cold validation rejects non-zero `_pad`. Consumers MUST ignore `reserved` on read unless a future compatible feature flag explicitly enables it. ABI 1.0 deliberately does **not** add a `slot_sig_hashes` pointer or recursive chain hash into `FmxPwtHeader`, preserving the zero-relocation 64-byte single-cache-line header and ILP32 alignment.
  - **Concrete Table & Namespaced `.rodata` / `.data.rel.ro` Symbol**: Each resilient interface conformance emits an immutable `.rodata` / `.data.rel.ro` table `typedef struct FmxPwt_<module>_<Interface> { FmxPwtHeader header; void (*drop_fn)(void *); <slot_fn_ptrs...>; } FmxPwt_<module>_<Interface>;` exported under `FMX_EXPORT extern const FmxPwt_<module>_<Interface> fmx_pwt_<module>_<Interface>_for_<Type>;` to prevent ELF global symbol collisions across loaded `.so` libraries, accompanied by the cross-DLL-safe accessor `FMX_EXPORT const FmxPwt_<module>_<Interface> *fmx_get_pwt_<module>_<Interface>_for_<Type>(void);` returning `&fmx_pwt_<module>_<Interface>_for_<Type>` (intra-module flat `dyn Interface` fat pointers remain untouched). The nullable `drop_fn` slot is fixed at offset `64` for every PWT (matching `dyn Interface` owning vtables), so monotonic-prefix method slot `i` always lives at offset `64 + (1 + i) * sizeof(void (*)(void))`.
- **Monotonic-Prefix Evolution Constitution**:
  - **Append-Only Slots**: Minor interface upgrades (`v1.x -> v1.(x+1)`) may ONLY append new method witness slots at the tail (`index >= old_slot_count`), and every appended method MUST provide a static default-implementation fallback thunk so newer callers remain binary-compatible with older providers.
  - **Forbidden Mutations (Hard ABI Break)**: Reordering existing slots, deleting or truncating any existing slot, changing an existing slot's parameter/return ABI signature or calling convention, or changing `interface_hash` / `abi_major` within the same major ABI line is a hard ABI break.
  - **Prefix Subtyping**: Provider table `P_new` is a monotonic-prefix subtype of `P_old` iff `header.abi_magic == 0x464D5831`, `header.abi_major` and all four limbs of `interface_hash[4]` match, `P_new.slot_count >= P_old.slot_count`, `P_new.header.struct_bytes >= 64 + (1 + P_new.slot_count) * sizeof(void (*)(void))`, and every prefix slot `i < P_old.slot_count` preserves its exact index and ABI signature.
  - **256-Bit Root-Prefix Interface Hash**: `interface_hash[4]` (Rust `[u64; 4]`, `.fmxi` `0x<64-hex>`) is the full 256-bit `SHA-256(<module>::<Interface> + required non-default canonical slot signatures)` digest encoded as four `uint64_t` limbs in canonical big-endian digest order (implemented by `abi_pwt_emit_iface_hash_hex` and `abi_pwt_count_slots_and_sig` in `bootstrap/stage1/src/abi_ir.fmx`, hashing every required slot without a default body as `|<slot_idx>:<tokens> ` in declaration order — including any required slot declared after a default method — while skipping default-implementation slots; package-name prefixing is not yet emitted by the single-module Stage-1 compiler). Because default-implementation slots are excluded from the hash, additive trailing default slot appends in `v1.1+` (`index >= v1.0 base_slot_count`) keep `interface_hash[4]` unchanged; any change to a required slot's index or signature is a hard ABI break. For ABI 1.0, `v1.1+` trailing-slot evolution is guarded strictly by (1) root-prefix `interface_hash[4]`, (2) the `scripts/abi_diff.py` CI gate over `.fmxi` monotonic-prefix declarations, and (3) runtime `slot_count` / `struct_bytes` bounds checks during dispatch (`reserved` stays `0` MBZ-on-write, ignore-unless-flagged-on-read).
- **PWT Validation Split — Load/Bind-Time Full Header Check vs. Hot Call-Site `i < slot_count` Check**:
  - **Load/Bind-Time One-Time Validation (Cold Path)**: When resolving or binding a provider PWT (`const FmxPwtHeader *pwt`, e.g., coercing to `dyn Interface` or loading a shared-library provider), the caller MUST validate the complete `FmxPwtHeader` once: `pwt->header.abi_magic == FERMIX_ABI_MAGIC` (`0x464D5831`), `pwt->header.abi_major == FERMIX_ABI_MAJOR`, all four limbs `pwt->interface_hash[0..3] == EXPECTED_HASH[0..3]`, `pwt->_pad == 0U`, and `pwt->header.struct_bytes >= FERMIX_PWT_HEADER_BYTES + ((size_t)pwt->slot_count + 1U) * sizeof(void (*)(void))` (the 64-byte header plus the fixed `drop_fn` slot and all `slot_count` method slots). An invalid header MUST fail binding/load closed before any witness call is dispatched.
  - **High-Frequency Call Site (Hot Path)**: Once a PWT has passed load/bind-time validation, every dispatch to slot `i` (`0`-indexed) through `const FmxPwtHeader *pwt` MUST perform only the lightweight slot-bounds check `i < pwt->slot_count`; it MUST NOT repeat per-call `abi_magic` / `abi_major` / `interface_hash` / `struct_bytes` header checks. If `i < pwt->slot_count` and the slot pointer at byte offset `64 + (1 + i) * sizeof(void (*)(void))` is non-NULL, the caller invokes the provider's witness slot directly.
  - **Empty/Out-of-Range Slot Fallback**: Otherwise (including a NULL slot pointer or an out-of-range `i >= pwt->slot_count`, e.g., a `v1.1` caller invoking a newly appended slot against an un-recompiled `v1.0` provider), the caller invokes its own statically linked default-implementation fallback thunk `fmx_pwt_default_<module>_<Interface>_<method>(...)` — never reading out of bounds, never allocating on the heap, and never consulting a global runtime cache.
- **`.fmxi`, `export-h`, and `bindgen-rust` Emission Rules**:
  - **`.fmxi`**: Emits `pwt fmx_pwt_<module>_<Interface> abi_minor=<N> slots=<K> hash=0x<64-hex>` followed by ordered `slot[i]: <method>(<params>) -> <ret> [default];` entries so mechanical ABI checks verify monotonic-prefix compatibility and reject slot reordering, deletion, duplicate slot overrides, `slots=<K>` count mismatches, `interface_hash` drift, or signature drift.
  - **`export-h` (C23/C99/C89)**: Emits the `FERMIX_PWT_T_DEFINED` guard, `FmxPwtHeader` / `fermix_pwt_t`, C11/C23-guarded `_Static_assert(sizeof(FmxPwtHeader) == 64, ...)`, concrete `FmxPwt_<module>_<Interface>` structs, `FMX_EXPORT extern const` witness declarations, a one-time load/bind header validator covering `header.abi_magic` / `header.abi_major` / `interface_hash[4]` / `_pad == 0U` / `header.struct_bytes >= ...`, and `static FMX_INLINE` hot-path dispatch helpers performing only the `i < slot_count` check plus the static default fallback thunk.
  - **`bindgen-rust`**: Emits `#[repr(C)] pub struct FmxPwtHeader` (64 bytes, `interface_hash: [u64; 4]`, matching field order and types), `#[repr(C)]` concrete PWT structs with `Option<unsafe extern "C" fn(...)>` slot pointers, a one-time load/bind header validator (including `_pad == 0`), and inline Rust dispatch helpers (`pub unsafe fn fmx_pwt_call_<module>_<Interface>_<method>` for raw witness-slot dispatch plus `pub fn fmx_pwt_default_<module>_<Interface>_<method>` fallbacks) enforcing the identical hot-path `i < slot_count` check and default fallback contract.
  - **Delivery Status (Informative)**: The `pwt->_pad != 0U` / `hdr._pad != 0` rejection is emitted by both validators and locked by `scripts/verify-abi-adversarial.py` (`PWT_PAD_NONZERO_RATCHET_EXPECT_VALID = 0`, `#788`); hot-path dispatch macros remain unchanged.

### `interface subscript` PWT Slot ABI (ABI 1.0)

Exported `interface` declarations containing `subscript` members lower directly into function-pointer slots inside `FmxPwt_<module>_<Interface>` under the canonical 64-byte `FmxPwtHeader` (`header` (`FmxAbiHeader`), `slot_count`, `_pad`, `interface_hash[4]`, `reserved`) and fixed offset-`64` `drop_fn` slot:

- **Slot Naming & Signatures**:
  - Read-only `subscript(in self, ...) -> T` lowers to slot **`__subscript`** with signature `C_T (*__subscript)(const void *, ...);` (or `void *` when the receiver is `inout`/`sink`).
  - Mutable `subscript(inout self, ...) -> inout T` lowers to slot **`__subscript_mut`** with signature `C_T *(*__subscript_mut)(void *, ...);`.
  - Default fallback thunks (`fmx_pwt_default_<module>_<Interface>_<slot>`) and hot-path dispatch helpers (`fmx_pwt_call_<module>_<Interface>_<slot>`) use the identical `__subscript` / `__subscript_mut` slot name, byte offset `64 + (1 + i) * sizeof(void (*)(void))`, and `i < pwt->slot_count` bounds check across `export-h`, `bindgen-rust`, and `emit-fmxi` (with `slot[i]: __subscript(...)` / `slot[i]: __subscript_mut(...)` emitted in interface declaration order).
  - `slot_count` counts both `fn` and `subscript` declarations in interface declaration order (`header.struct_bytes >= 64 + (1 + slot_count) * sizeof(void (*)(void))`).
- **Monotonic-Prefix Compatibility**: Appending new trailing slots (including read-only or `inout` `subscript` slots) to an existing exported interface strictly preserves `ABI 1.0` monotonic-prefix compatibility and `interface_hash[4]` stability without requiring a major ABI bump. Reordering, deleting, or altering the signature of any existing `fn` or `subscript` prefix slot remains a hard ABI break.
- **Verification Status (Informative)**: `scripts/verify-abi-adversarial.py` exercises cross-DLL `__subscript` / `__subscript_mut` monotonic-prefix dispatch through a Linux ELF `.so` with a C23 host under ASan+UBSan, plus C++23 hosts and Rust `#![no_std]` bindings. The native Win64 `.dll` runtime branch (`CI-1f`) only executes on a Windows host (`os.name == "nt"`) and remains host-gated in the Linux CI lane.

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
  - **`export-h` (C)**: Emits `#define <Enum>_BIT_<Variant> ((<C_U>)1u << <discriminant>)` for `u8`/`u16`/`u32` (i.e., `uint8_t`, `uint16_t`, `uint32_t`) and `((uint64_t)UINT64_C(1) << <discriminant>)` for `u64` (using `UINT64_C(1)` instead of `1ULL` for C89 safety), honoring explicit enum discriminants, plus `#define <Enum>_VALID_MASK (...)` covering the union of all declared variant bits.
  - **`bindgen-rust` (Rust)**: Emits `pub const <Enum>_BIT_<Variant>: <U> = 1<U> << <discriminant>;` (e.g., `1u32 << <discriminant>` or `1u64 << <discriminant>`) and `pub const <Enum>_VALID_MASK: <U> = ...;`.
- **Cross-FFI Entry `VALID_MASK` Validation**:
  - At every `export "C"` function entry accepting a `BitSet[E, U]` parameter (or reading one from an imported `extern "C"` boundary), generated code MUST validate that no undefined high bits are set (`(bits & ~(<Enum>_VALID_MASK)) == 0`); if unknown bits are present, the callee MUST reject/trap deterministically via `fermix_trap_code(...)` (or return an error for fallible signatures) before inspecting flags.
  - **Delivery Status (Informative)**: Direct `BitSet[E, U]` value and pointer (`*T` / `@byref` / `inout`) parameters of `export "C"` / `emit --lib` functions emit `if (FMX_UNLIKELY((p & ~(<Enum>_VALID_MASK)) != 0))` + `FMX_TRAP_MSG(FMX_TRAP_AUDIT, "invalid BitSet bits")` at entry (standalone exports emit the flag `#define`s once per function; `--lib` reuses header macros), locked by `tests/test_abi_bitset_export.py` with `KNOWN_MISSING_BITSET_GUARDS = frozenset()` (`#787`). Remaining tracked gap: `BitSet` fields nested inside exported aggregate parameters and values received from imported `extern "C"` boundaries are not individually guarded at call sites yet.
- **`.fmxi` & `explain-abi` Reporting**:
  - Canonical `.fmxi` signatures preserve the surface type `BitSet[E, U]`.
  - `explain-abi` reports a `[BitSets]` section listing exact `size`, `align`, backing C/Rust type, and per-bit `<Variant>` mapping.

## Explicit `@export` Resilient Generics via VWT Dictionaries (`FmxGenericBufHandle`, `"FMX1"`, `v1.0.0` / `#138`)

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
  - **Caller-Owned / View-Only Contract**: `FmxGenericBufHandle` is strictly a **24-byte cross-platform pure view** across FFI boundaries and carries **no** embedded `alloc_vtable`. Callees MUST NOT call `free`, `realloc`, or release `handle->ptr`; ownership and backing-buffer deallocation always remain with the caller that allocated `ptr`. To return newly allocated variable-length data across a DLL/shared-library boundary, APIs MUST use either (a) a caller-preallocated buffer passed in by view, or (b) an owning-module paired `create`/`destroy` API with an explicit backing-memory lifetime contract.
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

Fermix ABI 1.0.0 consolidates the shipped Stage-1 lowering contracts for `#98` (see `docs/specs/INTERFACE_ESCAPING_CLOSURES_ASYNC_RFC.md` for full grammar and F-Core v2 details):

- **`dyn Interface` 2-Word Fat Pointer (`#197`)**:
  - Every `dyn Interface` value lowers to an exact 2-word fat pointer (`16` bytes on `LP64`, `8` bytes on `ILP32`): `{ void *data; const FmxPwtHeader *vtable; }` anchored directly to the 64-byte `"FMX1"` `FmxPwtHeader` (followed by an optional `drop_fn` at offset `64` and monotonic-prefix method slots at `64 + (1 + i) * sizeof(void (*)(void))`).
  - Non-dyn-compatible interfaces (missing explicit receiver, method-level generics, or bare `Self` in non-receiver positions) are rejected with `E1011`.
  - Effect subtyping is strictly **contravariant**: a concrete `impl` may require at most the `using(...)` capabilities declared by the interface method (and `dyn Interface using(...)`), rejecting capability escalation at coercion time (`E2001`/`E3006`).
- **Escaping Owned Closures (`sink fn`, `#203`)**:
  - Coexists with non-escaping stack closures (per-signature strongly-typed closure structs, `E1004`). An escaping `sink fn` lowers to a concrete value-owned capture environment `FmxEnv_<id>` paired with a 2-word fat pointer `{ void *env; const FmxClosureVTable *vtable; }`.
  - **Minimal 2-Slot Strongly-Typed `FmxClosureVTable` (Option b)**: Base `FmxClosureVTable` carries only the shared 16-byte **`FmxAbiHeader`** at offset `0` (`header.abi_magic == FERMIX_ABI_MAGIC`, `header.abi_major == FERMIX_ABI_MAJOR`, `(header.flags & FERMIX_ABI_FLAG_INCOMPAT_MASK) == 0U`, `header.struct_bytes >= sizeof(FmxClosureVTable_<sig>)`) and `drop` (`24 B` LP64 / `20 B` ILP32; dead `FmxClosureFn`, `env_size`, and `env_align` are removed). Every concrete `FmxClosureVTable_<sig>` appends a single strongly-typed `call` slot directly at offset `24` (`LP64`/`LLP64`, total **`32 B`**) or offset `20` (`ILP32`/`wasm32`, total **`24 B`**), with zero implicit padding and zero `void (*)(void)` function-pointer casts (clean under Clang `-Wcast-function-type-strict` and `-fsanitize=cfi-icall`):
    ```c
    typedef struct FmxClosureVTable {
        FmxAbiHeader header;       /* offset  0..16 (16 B): shared "FMX1" prefix */
        void (*drop)(void *env);   /* offset 16..24 (LP64) / 16..20 (ILP32): typed capture-env destructor */
    } FmxClosureVTable;

    typedef struct FmxClosureVTable_<sig> {
        FmxAbiHeader header;              /* offset  0..16 (16 B): shared "FMX1" prefix */
        void (*drop)(void *env);          /* offset 16..24 (LP64) / 16..20 (ILP32) */
        <Ret> (*call)(void *env, ...);    /* offset 24..32 (LP64) / 20..24 (ILP32) */
    } FmxClosureVTable_<sig>;
    #if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
    _Static_assert(sizeof(FmxClosureVTable_<sig>) == 16U + 2U * sizeof(void (*)(void *)), "FmxClosureVTable_<sig> size");
    _Static_assert(offsetof(FmxClosureVTable_<sig>, header) == 0, "FmxClosureVTable_<sig> header offset");
    _Static_assert(offsetof(FmxClosureVTable_<sig>, drop) == 16, "FmxClosureVTable_<sig> drop offset");
    _Static_assert(offsetof(FmxClosureVTable_<sig>, call) == 16U + sizeof(void (*)(void *)), "FmxClosureVTable_<sig> call offset");
    #endif
    ```
  - Captures transfer by `sink` ownership move (use-after-`sink` emits `E1002`; capturing `inout` or non-escaping slices is forbidden with `E1004` — zero `'a` lifetime annotations). Auto-`Send` is derived from captured fields (`E5001` on cross-thread escape of non-`Send` captures).
  - `vtable->drop(env)` runs destructors of captured `Drop` fields in strict LIFO order and zeroes `env = NULL` for idempotent double-drop safety, with zero implicit heap allocation unless explicitly boxed under `using(Alloc)`.
- **Explicit Non-Binding of `async fn` / `.await` State Machines (`#206`)**:
  - `async fn` lowers to a module-internal, zero-hidden-alloc `enum`-tagged state machine struct (`FmxFuture_<fn>`) plus a `poll` function (`fmx_future_<fn>_poll`) and deterministic LIFO `errdefer`/`defer` cancellation unwind (`fmx_future_<fn>_cancel`).
  - Enforces three static safety invariants: **No-Self-Referential Future Rule (`E5003`)** (trivially relocatable by value, eliminating `Pin`), static frame ceiling **`@max_future_bytes(N)` (`E5004`)** (mirrored by C23 `_Static_assert`), and **`NoAwait` guard (`E5005`)** (forbidding `.await` while holding spinlocks or in-flight DMA handles).
  - **ABI Non-Binding Contract**: Synthesized `async fn` state machine layouts (`FmxFuture_<fn>`) are intentionally **NOT** bound to the `export "C"` stable ABI. Cross-boundary async APIs MUST expose explicit synchronous or opaque-handle / callback-driven `export "C"` shims so internal state-machine evolution never breaks binary compatibility.
- **SIMD 1.0 Boundary — `vvec[T]` / `Simd[T, N]` By-Value Prohibition (`E6002`) & `fmx_v128_t` Profile**:
  - Both variable-length/scalable vector types (`vvec[T]`) and portable fixed-lane `Simd[T, N]` vector types are **prohibited by value** across `export "C"` function signatures and inside `resilient struct` definitions (`E6002`), avoiding target-dependent vector register ABI divergence (SSE/AVX/NEON/RVV).
  - Register-passed `v128` vector values are **rejected** in the default ABI v1.0 profile.
  - Default scalar/buffer interop passes aligned scalar slices/buffers (`[T]` / `const T *`). Fixed 128-bit SIMD interop requires passing a **16-byte aligned `fmx_v128_t` strictly by pointer** (`const fmx_v128_t *` / `fmx_v128_t *`) under the explicit opt-in `FMX_ABI_INCOMPAT_VEC128` profile flag (see below).

## FMX1 Pre-Freeze Extensibility Normative Contract (Normative)

The following five contracts lock the pre-freeze additive extensibility, strict-provenance extension chaining, capability gating, trap-code partitioning, and post-1.0 extension ID namespace for Fermix ABI `1.0` (`"FMX1"`):

### 1. Symmetric Zero-Tail Extensibility (`fmx_abi_copy_struct`)

For future minor-version trailing fields appended to ABI structs (`v1.x -> v1.(x+1)`) whose semantic default is all-bits-zero, consumers MUST copy producer structs into consumer-owned memory using a **single-pass snapshot copy** (`fmx_abi_copy_struct`) rather than reading fields piecemeal across a shared-memory or cross-DLL boundary (preventing TOCTOU reads):

```c
#ifndef FERMIX_ABI_COPY_STRUCT_DEFINED
#define FERMIX_ABI_COPY_STRUCT_DEFINED
static FMX_INLINE int fmx_abi_copy_struct(
    void *dst, size_t caller_buf_bytes,
    const void *src, size_t src_bytes)
{
    if (dst == NULL || src == NULL) return 0;
    if (src_bytes < FERMIX_ABI_HEADER_BYTES || src_bytes > caller_buf_bytes) return 0;
    if (caller_buf_bytes > src_bytes) {
        memset((uint8_t *)dst + src_bytes, 0, caller_buf_bytes - src_bytes);
    }
    memcpy(dst, src, src_bytes);
    return 1;
}
#endif
```

- **Bounds Invariant**: Consumers MUST enforce `16 <= src_bytes <= caller_buf_bytes` (rejecting truncated headers smaller than `FERMIX_ABI_HEADER_BYTES = 16` or buffers exceeding caller capacity).
- **Mandatory Zero-Init**: Producers MUST `memset` / zero-initialize all struct padding and reserved bytes before publishing across FFI boundaries.
- **Scope**: Zero-tail extensibility applies **only** to additive minor-version fields whose absent/default meaning is all-bits-zero. Non-zero defaults or breaking semantics require a high-16 `INCOMPAT` flag or a new major ABI version.

### 2. Provenance-Safe Sparse Extension Chain (`FmxExtHeader`)

When an ABI table or header carries rare post-1.0 metadata without bloating the hot path, it uses a singly linked, provenance-safe sparse extension chain rooted in `.rodata` / `.data.rel.ro`. Baseline `FmxClosureVTable_<sig>` remains **unchanged** on the hot path (`32 B` LP64 / `24 B` ILP32).

```c
#ifndef FERMIX_EXT_HEADER_DEFINED
#define FERMIX_EXT_HEADER_DEFINED
#define FERMIX_EXT_MAGIC         UINT32_C(0x45584D46) /* "FMXE" little-endian */
#define FERMIX_EXT_ID_CRITICAL   UINT32_C(0x80000000) /* bit 31: unknown MUST fail closed */
#define FERMIX_EXT_MAX_NODES     16U
#define FERMIX_EXT_MAX_TOTAL_BYTES UINT32_C(4096)

typedef struct FmxExtHeader {
    uint32_t magic;                  /* offset  0..4  (4 B): 0x45584D46 ("FMXE") */
    uint32_t ext_id;                 /* offset  4..8  (4 B): extension ID; bit 31 = critical */
    uint32_t payload_bytes;          /* offset  8..12 (4 B): byte size of trailing payload */
    uint32_t ext_flags;              /* offset 12..16 (4 B): extension-specific flags (0 in v1.0) */
    const struct FmxExtHeader *next; /* offset 16..24 (LP64) / 16..20 (ILP32): native pointer (strict provenance & CHERI safe) */
#if defined(UINTPTR_MAX) && UINTPTR_MAX == UINT32_MAX
    uint32_t _pad;                   /* offset 20..24 (ILP32 only): explicit pad, MUST be 0U */
#endif
} FmxExtHeader;
#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(FmxExtHeader) == 24, "FmxExtHeader must be 24 bytes (LP64 & padded ILP32)");
_Static_assert(offsetof(FmxExtHeader, magic) == 0, "FmxExtHeader magic offset");
_Static_assert(offsetof(FmxExtHeader, ext_id) == 4, "FmxExtHeader ext_id offset");
_Static_assert(offsetof(FmxExtHeader, payload_bytes) == 8, "FmxExtHeader payload_bytes offset");
_Static_assert(offsetof(FmxExtHeader, ext_flags) == 12, "FmxExtHeader ext_flags offset");
_Static_assert(offsetof(FmxExtHeader, next) == 16, "FmxExtHeader next offset");
#endif
#endif
```

- **Strict Provenance & CHERI Guarantee**: `next` MUST be typed as native `const struct FmxExtHeader *` (never `uint64_t` integer-cast), preserving C23 strict pointer provenance and CHERI capability tags.
- **Size Layout**: `24 B` on LP64/LLP64 (`next` at offset `16..24`), and `24 B` on ILP32/wasm32 with explicit zero-initialized `uint32_t _pad` at offset `20..24` (raw unpadded ILP32 payload header is `20 B`).
- **Chain Traversal Hardening (Cold Path)**: Validators walking an `FmxExtHeader` chain MUST enforce:
  1. `node->magic == FERMIX_EXT_MAGIC` (`0x45584D46`, `"FMXE"`).
  2. Maximum chain length `<= 16` nodes (`FERMIX_EXT_MAX_NODES`).
  3. Cumulative `payload_bytes <= 4096U` (`FERMIX_EXT_MAX_TOTAL_BYTES`) with explicit `uint32_t` overflow checking (`node->payload_bytes > FERMIX_EXT_MAX_TOTAL_BYTES - total_bytes`).
  4. Stack-allocated visited-pointer cycle detection (`visited[16]`) and duplicate-`ext_id` rejection (`seen_ids[16]`).
  5. Critical bit (`ext_id & FERMIX_EXT_ID_CRITICAL`, bit 31): unknown critical extensions MUST fail closed; unknown non-critical extensions (`bit31 == 0`) are safely skipped.
- **Attestation Requirement in `.fmxlib`**: In packaged `.fmxlib` artifacts, any extension node with `bit31 == 1` (`FERMIX_EXT_ID_CRITICAL`) residing in `.rodata` / `.data.rel.ro` MUST be covered by the package's `FMXSIG1\0` signed transcript (see [docs/package-security-spec.md](package-security-spec.md)).

### 3. `FmxAbiHeader.flags` High-16 `INCOMPAT` Bit Allocations

Bits `16..31` (`FERMIX_ABI_FLAG_INCOMPAT_MASK = 0xFFFF0000`) are mandatory fail-closed feature bits. Any consumer that does not recognize or support a set bit MUST reject load/bind:

| Bit / Constant | Value | Polarity & Semantics |
| --- | --- | --- |
| `FMX_ABI_INCOMPAT_REQUIRES_SIMD` | `UINT32_C(1) << 16` | **Requires SIMD instructions.** Corrected polarity (NOT `NO_FLOAT_SIMD`): `--profile=kernel` (`-mno-sse -mno-avx`) fails closed on modules setting this bit, while normal hosts accept scalar/kernel modules with this bit clear. |
| `FMX_ABI_INCOMPAT_VEC128` | `UINT32_C(1) << 17` | Opt-in profile permitting 16-byte aligned `fmx_v128_t` passed by pointer across the ABI boundary. |
| `FMX_ABI_INCOMPAT_TABLE64` | `UINT32_C(1) << 18` | Module requires 64-bit table/memory addressing (e.g., Wasm `memory64` / `table64`). |
| `FMX_ABI_INCOMPAT_HAS_EXT_CHAIN` | `UINT32_C(1) << 19` | Enclosing table/header carries a trailing `const FmxExtHeader *` sparse extension chain root. |
| `FMX_ABI_INCOMPAT_REQ_EXT_CHAIN` | `UINT32_C(1) << 20` | Consumer MUST validate and process critical (`bit31 = 1`) nodes in the attached `FmxExtHeader` chain; fails closed if the consumer lacks extension-chain support. |

Bits `21..31` remain reserved (`0` MBZ) and MUST fail closed if set by an unrecognized future producer.

### 4. `fermix_trap_code` Numeric Partition

The unified `FMX_NORETURN void fermix_trap_code(uint32_t code);` trap-code space is partitioned into disjoint 32-bit ranges:

| Range | Domain | Assigned / Notes |
| --- | --- | --- |
| `0x0000..0x00FF` | **Core** | Existing canonical codes: `FMX_TRAP_OOB = 1`, `FMX_TRAP_CONTRACT = 2`, `FMX_TRAP_UNREACHABLE = 3`, `FMX_TRAP_AUDIT = 4`, `FMX_TRAP_ARITH = 5`. |
| `0x0100..0x01FF` | **ABI / Wasm** | ABI header/extension validation failures, indirect-call/CFI traps, Wasm boundary traps. |
| `0x0200..0x02FF` | **Kernel / Cap** | Capability attenuation violations, Ring 0 / Bridge policy traps, isolation faults. |
| `0x0300..0x03FF` | **FPGA / DMA** | DMA descriptor bounds/alignment traps, MMIO access violations, HLS contract traps. |
| `0x8000..0xFFFF` | **Experimental** | Vendor/prototype trap codes; MUST NOT be relied upon for stable 1.x cross-module recovery. |

### 5. Reserved Post-1.0 `ext_id` Registry (IDs Only; Struct Bodies Deferred to 1.1+)

These identifiers are permanently reserved for `FmxExtHeader.ext_id` (low 31 bits; bit 31 = critical flag applied per-node). Their payload struct definitions are intentionally **deferred to ABI 1.1+**:

| Reserved Name | Base ID (31-bit) | Intended Post-1.0 Role |
| --- | --- | --- |
| `SIMD_DISPATCH` | `0x00000001` | Runtime CPU feature dispatch table for multi-ISA SIMD kernels |
| `ASSOC_VWT` | `0x00000002` | Associated-type Value Witness Table sidecar links |
| `ENUM_LAYOUT` | `0x00000003` | Resilient tagged-enum layout/discriminant metadata |
| `CAP_WITNESS` | `0x00000004` | Cryptographic capability witness attachment |
| `ALLOC_VTABLE` | `0x00000005` | Explicit opt-in allocator vtable extension |
| `ASYNC_SHIM` | `0x00000006` | Cross-boundary opaque async executor shim descriptor |
| `DMA_DESC` | `0x00000007` | Hardware DMA descriptor alignment & burst metadata |
| `TRAP_EX` | `0x00000008` | Extended trap diagnostic metadata (non-unwinding) |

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

The `FMXPKG1` `.fmxlib` deterministic container format, the **24-byte** inline post-quantum / Chinese-cryptography (`SM3`/`SM2`) crypto-agile signing envelope and registry, and the L1–L5 monotonic capability attenuation lattice have been moved to the standalone normative companion **[docs/package-security-spec.md](package-security-spec.md)** (aligned with `#209` and [`docs/specs/FMXLIB_AND_MANIFEST_RFC.md`](specs/FMXLIB_AND_MANIFEST_RFC.md) §3.2–§3.6):

- **`FMXPKG1` `.fmxlib` Container**: deterministic little-endian 40-byte header (`magic = "FMXPKG1\0"` + IEEE CRC-32), pre-sorted 40-byte TOC (`O(log N)` binary search), NUL-terminated UTF-8 string table, and 8-byte aligned `0x00`-padded payloads (`abi/public.h`, `meta/manifest.json`, `obj/{target}.o`) with zero timestamps/ownership metadata.
- **24-Byte Inline Signing Envelope**: zero-ASN.1, zero-heap, no-FPU `struct <HBBI16s` header (`alg_id: u16`, `hash_id: u8`, `flags: u8 = 0`, `sig_len: u32`, `key_id: [u8; 16]`) followed by `sig_bytes[sig_len]`, binding the package payload digest, `"FMX1"` ABI hash, `has_untrusted_asm` bit, and canonically sorted `declared_caps` into the canonical `FMXSIG1\0` transcript. The `hash_id` / `alg_id` registry SSOT (Core Mandatory PQ/Hybrid `0x0002–0x0009`, legacy Ring 3-only `0x0100–0x01FF`, fail-closed policy, and SM2 `Z_A`) is RFC §3.2–§3.6.
- **L1–L5 Monotonic Capability Attenuation**: universal strict `using(...)` with no global `--relaxed` flag, `[security].allow_caps` manifest whitelists, and the `O(1)` zero-heap lattice $\mathrm{attenuate}(p, ev, r) = p \cap \mathrm{Ceiling}(ev) \cap r$ with the cross-guest isolation invariant mechanically proven in `fermix-formal/FermixFormal/CapAttenuation.lean`.

See [docs/package-security-spec.md](package-security-spec.md) for the full normative specification.

## Formal Proof Coverage Scope (`fermix-formal`, ABI 1.0)

In `fermix-lang/fermix-formal` (`fermix-formal#138`), ABI 1.0 formal verification is split cleanly into an ISA-agnostic core plus the two ABI 1.0 target classifiers:

- **ISA-agnostic core (`FermixFormal/AbiLayoutCore.lean`)**: `LinkageKind`, `alignUp` / `alignedStride` / `stackSlotSize`, `TypeLayout`, `LayoutEquiv` (`refl` / `symm` / `trans`), and abstract `PhysLoc` / `AbstractRetLoc` / `AbstractCallPlan` / `AbiContract`.
- **Target classifier coverage (`FermixFormal/AbiClassifier.lean`)**: ABI 1.0 proofs formally cover **`sysvAmd64`** and **`win64Msvc`**, including branch-completeness/totality for ZST (`size = 0`), empty arrays (`[T; 0]`), packed fields crossing 8-byte boundaries, `i128`/`u128`, and `LayoutEquiv` classification preservation. Future architectures (`AbiAapcs64.lean`, `AbiRv64.lean`, `AbiWasm32.lean`) will land as independent modules over `AbiLayoutCore` without expanding `AbiClassifier.lean`.
- **Table & Header Contracts (`FermixFormal/ResilientABI.lean`, `FermixFormal/PwtMonotonicPrefix.lean`)**: `FmxAbiHeader.flags` mask algebra (`COMPAT_MASK` / `INCOMPAT_MASK` disjointness, completeness, fail-closed rejection, monotonic acceptance), 64-byte `FmxPwtHeader` monotonic-prefix compatibility (`reserved = 0` MBZ), and Option (b) minimal 2-slot `FmxClosureVTable` layout (`LP64: 32 B`, `ILP32/wasm32: 24 B`, zero implicit padding).
