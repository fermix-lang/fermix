# Fermix Stable ABI 1.0.0 (`FMX1`) Reference Tables

> **AUTO-GENERATED** by `scripts/gen_abi_contract.py` from `schema/fmx_contract.json`. Do not edit manually.

## ABI Magic, Version & Extension Constants

| Constant | Value | C Type | Description |
| --- | --- | --- | --- |
| `FERMIX_ABI_MAGIC` | `0x464D5831` | `uint32_t` | Shared FmxAbiHeader wire protocol magic ("FMX1" little-endian) |
| `FERMIX_ABI_MAJOR` | `1` | `uint32_t` | ABI major version number for the 1.x line |
| `FMX_ABI_VER_MAJOR` | `1` | `uint32_t` | Alias for FERMIX_ABI_MAJOR |
| `FMX_ABI_VER_MINOR` | `0` | `uint32_t` | ABI minor version number for 1.0.0 |
| `FERMIX_ABI_HEADER_BYTES` | `16` | `uint32_t` | Fixed byte size of shared FmxAbiHeader prefix |
| `FERMIX_ABI_FLAG_COMPAT_MASK` | `0x0000FFFF` | `uint32_t` | Low 16 advisory/compatible flag bits (unknown ignored) |
| `FERMIX_ABI_FLAG_INCOMPAT_MASK` | `0xFFFF0000` | `uint32_t` | High 16 mandatory fail-closed flag bits (unknown rejected) |
| `FMX_EXT_MAGIC` | `0x45584D46` | `uint32_t` | FmxExtHeader node magic ("FMXE" little-endian) |
| `FMX_EXT_CRITICAL_BIT` | `0x80000000` | `uint32_t` | FmxExtHeader.ext_id bit 31: unknown critical extension fails closed |
| `FMX_EXT_MAX_NODES` | `16` | `uint32_t` | Maximum number of nodes permitted in an FmxExtHeader chain |
| `FMX_EXT_MAX_TOTAL_BYTES` | `4096` | `uint32_t` | Maximum cumulative byte size permitted across an FmxExtHeader chain |

## Reserved Post-1.0 Extension IDs (`FMX_EXT_ID_1..8`)

| Constant | Base ID (31-bit) | Intended Post-1.0 Role |
| --- | --- | --- |
| `FMX_EXT_ID_SIMD_DISPATCH` | `1` | Runtime CPU feature dispatch table for multi-ISA SIMD kernels |
| `FMX_EXT_ID_ASSOC_VWT` | `2` | Associated-type Value Witness Table sidecar links |
| `FMX_EXT_ID_ENUM_LAYOUT` | `3` | Resilient tagged-enum layout and discriminant metadata |
| `FMX_EXT_ID_CAP_WITNESS` | `4` | Cryptographic capability witness attachment |
| `FMX_EXT_ID_ALLOC_VTABLE` | `5` | Explicit opt-in allocator vtable extension |
| `FMX_EXT_ID_ASYNC_SHIM` | `6` | Cross-boundary opaque async executor shim descriptor |
| `FMX_EXT_ID_DMA_DESC` | `7` | Hardware DMA descriptor alignment and burst metadata |
| `FMX_EXT_ID_TRAP_EX` | `8` | Extended trap diagnostic metadata (non-unwinding) |

## High-16 `INCOMPAT` Compatibility Flags

| Constant | Bit | Hex Value | Polarity & Semantics |
| --- | --- | --- | --- |
| `FMX_ABI_INCOMPAT_REQUIRES_SIMD` | `16` | `0x00010000` | Requires SIMD instructions (kernel profile fails closed when set) |
| `FMX_ABI_INCOMPAT_VEC128` | `17` | `0x00020000` | Opt-in profile permitting 16-byte aligned fmx_v128_t passed by pointer |
| `FMX_ABI_INCOMPAT_TABLE64` | `18` | `0x00040000` | Requires 64-bit table/memory addressing (e.g. Wasm memory64/table64) |
| `FMX_ABI_INCOMPAT_HAS_EXT_CHAIN` | `19` | `0x00080000` | Enclosing table/header carries a trailing const FmxExtHeader* chain root |
| `FMX_ABI_INCOMPAT_REQ_EXT_CHAIN` | `20` | `0x00100000` | Consumer must validate critical nodes in the attached FmxExtHeader chain |
| `FMX_ABI_INCOMPAT_MASK` | `16..31` | `0xFFFF0000` | Bitmask covering all high-16 mandatory INCOMPAT flags (bits 21..31 reserved MBZ) |

## Value Witness Table (VWT) Flags

| Constant | Bit | Hex Value | Semantics |
| --- | --- | --- | --- |
| `FERMIX_VWT_FLAG_TRIVIAL` | `0` | `0x00000001` | Type is trivially copyable/destructible (bitwise memcpy fast-path) |
| `FERMIX_VWT_FLAG_BITWISE_TAKABLE` | `1` | `0x00000002` | Type is bitwise relocatable on move/take (no address-dependent pointers) |

## Validator Error Codes

> **Extensibility:** Error codes 0..-8 are frozen for ABI 1.x; future validator errors MUST be appended starting at -9.

| Constant | Value | Meaning |
| --- | --- | --- |
| `FMX_ABI_OK` | `0` | Success |
| `FMX_ABI_ERR_NULL` | `-1` | Required pointer argument is NULL |
| `FMX_ABI_ERR_SIZE` | `-2` | Struct or buffer byte size violates minimum or capacity bounds |
| `FMX_ABI_ERR_MAGIC` | `-3` | Unexpected header or extension magic value |
| `FMX_ABI_ERR_OVERFLOW` | `-4` | Cumulative byte size overflowed or exceeded FMX_EXT_MAX_TOTAL_BYTES |
| `FMX_ABI_ERR_TOO_MANY_NODES` | `-5` | Extension chain length exceeded FMX_EXT_MAX_NODES |
| `FMX_ABI_ERR_CYCLE` | `-6` | Cycle detected in FmxExtHeader linked chain |
| `FMX_ABI_ERR_DUPLICATE_ID` | `-7` | Duplicate base ext_id encountered in FmxExtHeader chain |
| `FMX_ABI_ERR_UNKNOWN_CRIT` | `-8` | Unknown critical extension node (bit 31 set and not in known_critical_mask) |

## `fermix_trap_code` Numeric Partition Ranges

| Domain | Base Constant | Base | End Constant | End | Description |
| --- | --- | --- | --- | --- | --- |
| `CORE` | `FMX_TRAP_RANGE_CORE_BASE` | `0x0000` | `FMX_TRAP_RANGE_CORE_END` | `0x00FF` | Core runtime traps (OOB, CONTRACT, UNREACHABLE, AUDIT, ARITH) |
| `ABI` | `FMX_TRAP_RANGE_ABI_BASE` | `0x0100` | `FMX_TRAP_RANGE_ABI_END` | `0x01FF` | ABI header/extension validation, indirect-call/CFI, and Wasm boundary traps |
| `KERNEL` | `FMX_TRAP_RANGE_KERNEL_BASE` | `0x0200` | `FMX_TRAP_RANGE_KERNEL_END` | `0x02FF` | Capability attenuation violations, Ring 0 / Bridge policy traps |
| `FPGA` | `FMX_TRAP_RANGE_FPGA_BASE` | `0x0300` | `FMX_TRAP_RANGE_FPGA_END` | `0x03FF` | DMA descriptor bounds/alignment, MMIO violations, HLS contract traps |
| `EXP` | `FMX_TRAP_RANGE_EXP_BASE` | `0x8000` | `FMX_TRAP_RANGE_EXP_END` | `0xFFFF` | Experimental/vendor prototype trap codes (non-stable) |

## Stable Header Layouts

### `FmxAbiHeader`

Shared 16-byte wire prefix at offset 0 of ABI 1.0 witness tables.

- LP64 size: **16 B** (align **4 B**)
- ILP32 size: **16 B** (align **4 B**)

| Field | C Type | Offset (B) | LP64 Size (B) | ILP32 Size (B) | Description |
| --- | --- | --- | --- | --- | --- |
| `abi_magic` | `uint32_t` | `0` | `4` | `4` | 0x464D5831 ("FMX1") |
| `abi_major` | `uint16_t` | `4` | `2` | `2` | 1U for ABI 1.x line |
| `abi_minor` | `uint16_t` | `6` | `2` | `2` | 0U for v1.0, monotonic minor revision |
| `struct_bytes` | `uint32_t` | `8` | `4` | `4` | Total byte size of enclosing table struct |
| `flags` | `uint32_t` | `12` | `4` | `4` | Low 16 compat advisory bits, high 16 incompat fail-closed bits |

### `FmxPwtHeader`

64-byte single-cache-line Monotonic-Prefix Protocol Witness Table header.

- LP64 size: **64 B** (align **8 B**)
- ILP32 size: **64 B** (align **8 B**)

| Field | C Type | Offset (B) | LP64 Size (B) | ILP32 Size (B) | Description |
| --- | --- | --- | --- | --- | --- |
| `header` | `FmxAbiHeader` | `0` | `16` | `16` | Shared 16-byte FMX1 prefix |
| `slot_count` | `uint32_t` | `16` | `4` | `4` | Number of populated trailing method witness slots |
| `_pad` | `uint32_t` | `20` | `4` | `4` | Explicit padding, MUST be zero-initialized (0U) |
| `interface_hash` | `uint64_t[4]` | `24` | `32` | `32` | Full 256-bit SHA-256 root-prefix interface digest |
| `reserved` | `uint64_t` | `56` | `8` | `8` | Reserved, MUST be zero-initialized (0) |

### `FmxExtHeader`

Provenance-safe sparse extension chain node header (native pointer link).

- LP64 size: **24 B** (align **8 B**)
- ILP32 size: **20 B** (align **4 B**)

| Field | C Type | Offset (B) | LP64 Size (B) | ILP32 Size (B) | Description |
| --- | --- | --- | --- | --- | --- |
| `magic` | `uint32_t` | `0` | `4` | `4` | 0x45584D46 ("FMXE") |
| `ext_id` | `uint32_t` | `4` | `4` | `4` | Extension ID (low 31 bits); bit 31 = critical |
| `ext_bytes` | `uint32_t` | `8` | `4` | `4` | Total node byte size including header (>= sizeof(FmxExtHeader)) |
| `flags` | `uint32_t` | `12` | `4` | `4` | Extension-specific flags (0 in v1.0) |
| `next` | `const struct FmxExtHeader *` | `16` | `8` | `4` | Native pointer to next extension node (CHERI/strict-provenance safe) |
