# RFC #84 / #209: `FMXPKG1` `.fmxlib` Binary Container, Crypto-Agile Inline Signing Envelope & `fermix.toml` / `fermix.lock` Manifest Specification

> **Note / 说明** *(last synced at commit `d4c7ae8` / 最后同步基线：`d4c7ae8`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

> **Status: Design Specification & Zero-Dependency Reference Implementation (`Refs: #84, #209`, 2026-12-17).**
>
> **Boundary vs. Shipped Ground Truth:**
> - **Shipped today (`#84`, `#209` companion tooling & ABI foundation):** Stage-1 supports `export-h`, `import-h`, `--with-provenance`, `capabilities`, and the `"FMX1"` (`0x464D5831`) Fermix ABI 1.0.0 contract (`docs/abi.md`; wire-compatible with `1.0.0-beta.1`). Strict `using(...)` capability contracts are universal across all compilation modes; there is **no** global `--relaxed` flag. ADR-07 standardized the manifest filename as `fermix.toml`.
> - **Delivered in `tools/fermix-pkg/`:** Canonical `FMXPKG1` container format specification, crypto-agile inline signing envelope, `hash_id` & `alg_id` registry policy (`crypto_registry.py`), lightweight `fermix.toml` (`[security]` / `allow_caps`) & `fermix.lock` (`sig_alg` / `alg_id` / `key_id`) schema, and pure Python 3 stdlib reference CLI (`pack`, `inspect`, `verify`, `extract-obj`, `check-manifest`, `lock`). Native compiler-integrated `.fmxlib` linking and full cryptographic signature verification remain follow-up Stage-1/kernel work under `#84` and `#209`.

---

## 简体中文摘要

本 RFC 为 Fermix 议题 `fermix-lang/fermix#84` 与 `fermix-lang/fermix#209` 定义零外部依赖的多目标预编译包容器格式 **`.fmxlib`（`FMXPKG1`）**、**密码敏捷内联签名信封（Crypto-Agile Inline Signing Envelope）** 以及轻量级包清单格式 **`fermix.toml` / `fermix.lock`**，与仓库 ADR-05（零外部依赖）及 ADR-07（`fermix.toml` 与 `"FMX1"` ABI 魔数）保持一致：

1. **全局严格 `using(...)` 能力契约（无 `--relaxed`）**：Fermix 在所有编译与打包模式下统一执行严格的 `using(...)` 能力契约，不存在任何全局 `--relaxed` 降级开关。
2. **`FMXPKG1` 二进制容器格式**：小端序（Little-Endian）、固定 40 字节文件头（魔数 `FMXPKG1\0` + IEEE CRC-32 校验）、预排序固定步长（40 字节）TOC 目录表（支持 `O(log N)` 二分查找）、NUL 结尾字符串表，以及严格 **8 字节对齐**、零填充的载荷区。相同输入打包结果逐字节确定（Bit-for-bit Deterministic），不包含时间戳、UID/GID 或文件权限等非确定性元数据。
3. **密码敏捷内联哈希与签名信封注册表（`#209`）**：
   - 固定 24 字节（8 字节对齐）内联签名信封头（`alg_id: u16`、`hash_id: u8`、`flags: u8`、`sig_len: u32`、`key_id: [u8; 16]`，紧接 `sig_bytes`），签名摘要覆盖包载荷、`FMX1` ABI 哈希、`has_untrusted_asm` 与 `declared_caps`。
   - 内联哈希注册表（`hash_id: u8`：`0x01` `SHA-256` 默认、`0x02` `SM3`）与签名算法注册表（`alg_id: u16`）的**唯一真源**为 §3.2–§3.6：核心强制区间 `0x0001–0x00FF`（已分配 `0x0002–0x0009`，仅纯后量子或 AND 混合，具备 Ring 0 与 Bridge 背书资格）、传统经典低权限互通区间 `0x0100–0x01FF`（已分配 `0x0101` `ecdsa-p256-raw`、`0x0102` `rsa-pss-3072`、`0x0103` `sm2-sm3-raw`，封顶至 Ring 3 用户态，严禁背书 `RING0_EXEC` 或 `BRIDGE_CTL`）。
   - 核心排除 / 禁用算法（独立经典 Ed25519、非确定性 ECDSA / ASN.1 DER、有状态 LMS/XMSS、FN-DSA/Falcon）、扩展区间（`0x0200–0x7FFF` 未来标准、`0x8000–0xFFFF` 组织/私有插件）以及 Fail-Closed 策略（任何未知或策略禁止的 `alg_id` / `hash_id` 必须拒绝且禁止静默降级）均以 §3.5–§3.6 为准。
4. **标准 `.fmxlib` 目录布局**：
   - `abi/public.h`：导出的 C ABI 头文件；
   - `meta/manifest.json`：包含 `name`、`version`、`abi_version`、`targets`、`capabilities`（对应 `using(...)`）以及除清单自身外全部条目的 `sha256` 映射；
   - `obj/{target}.o`：按目标三元组存放的多目标预编译对象文件。
5. **轻量级 `fermix.toml` 与 `fermix.lock`**：采用标准 TOML 子集（`[package]`、`[targets]`、`[security]`、`[dependencies]`），支持 `[security].allow_caps` 能力白名单与签名/哈希算法约束；`fermix.lock` 按依赖名称字典序确定性生成，固定精确 SHA-256 摘要及可选签名元数据（`sig_alg`、`alg_id`、`key_id`）并支持漂移检测。
6. **预链接安全校验**：在链接前强制校验魔数与头校验和、TOC 严格递增、路径穿越防护（拒绝 `..`、绝对路径、反斜杠与空段）、条目级 IEEE CRC-32、清单级 SHA-256、`abi_version` 兼容性、目标架构 `{target}` 存在性以及签名策略与 `allow_caps` 白名单约束。

---

## English Executive Summary

This RFC defines the **`.fmxlib` (`FMXPKG1`)** multi-target binary package container, the **crypto-agile inline signing envelope**, and the lightweight **`fermix.toml` / `fermix.lock`** manifest format for `fermix-lang/fermix#84` and `fermix-lang/fermix#209`, adhering to ADR-05 (zero external dependencies) and ADR-07 (`fermix.toml` and `"FMX1"` ABI identity):

1. **Universal Strict `using(...)` Contracts (No `--relaxed`)**: Strict `using(...)` capability contracts apply universally across all compilation and packaging modes. There is **no** global `--relaxed` flag or bypass mode.
2. **`FMXPKG1` Binary Container**: Little-endian, 40-byte fixed header (`FMXPKG1\0` magic + IEEE CRC-32), fixed-stride (40-byte) pre-sorted TOC for true **`O(log N)` binary search**, NUL-terminated string table, and strictly **8-byte aligned**, zero-padded entry payloads. Output is bit-for-bit deterministic with no timestamps, ownership, or mode metadata.
3. **Crypto-Agile Inline Hash & Signing Envelope Registry (`#209`)**:
   - Fixed 24-byte (8-byte aligned) inline header (`alg_id: u16`, `hash_id: u8`, `flags: u8`, `sig_len: u32`, `key_id: [u8; 16]`, followed by `sig_bytes`) signing the package payload, `FMX1` ABI hash, `has_untrusted_asm`, and `declared_caps`.
   - The **single source of truth** for the inline hash registry (`hash_id: u8`: `0x01` `SHA-256` default, `0x02` `SM3`) and signing algorithm registry (`alg_id: u16`) is §3.2–§3.6: the Core Mandatory range `0x0001–0x00FF` (assigned `0x0002–0x0009`, PQ or Hybrid AND only, eligible for Ring 0 and Bridge endorsement) and the Legacy Classical Low-Privilege Interop band `0x0100–0x01FF` (assigned `0x0101` `ecdsa-p256-raw`, `0x0102` `rsa-pss-3072`, `0x0103` `sm2-sm3-raw`; capped at Ring 3 user-space and **NEVER eligible for `RING0_EXEC` or `BRIDGE_CTL`**).
   - Excluded/banned algorithms (standalone classical Ed25519, non-deterministic ECDSA / ASN.1 DER, stateful LMS/XMSS, FN-DSA/Falcon), extension ranges (`0x0200–0x7FFF` future standards, `0x8000–0xFFFF` org/private plugins), and the Fail-Closed rule (unknown or policy-disallowed `alg_id` / `hash_id` MUST be rejected with no silent downgrade) are normatively defined in §3.5–§3.6.
4. **Standard `.fmxlib` Layout**:
   - `abi/public.h`: exported C ABI header;
   - `meta/manifest.json`: package metadata (`name`, `version`, `abi_version`, `targets`, `capabilities` for `using(...)`, and per-entry `sha256` digests for every non-manifest entry);
   - `obj/{target}.o`: per-target precompiled object files.
5. **Lightweight `fermix.toml` & `fermix.lock`**: Cargo/Zig-inspired pure TOML subset (`[package]`, `[targets]`, `[security]`, `[dependencies]`) supporting `[security].allow_caps` capability whitelists, local path dependencies, `.fmxlib` artifacts, and `fermix-wheels` packages. `fermix.lock` is generated deterministically in sorted dependency order, pinning exact SHA-256 digests plus optional signature algorithm (`sig_alg`, `alg_id`) and `key_id` metadata while detecting drift.
6. **Pre-link Validation Gates**: Rejects bad magic/header CRC-32, unsorted or duplicate TOC entries, path traversal (`..`, leading `/`, `\`, empty segments, NUL bytes), entry CRC-32 corruption, manifest SHA-256 tampering, missing target objects, `abi_version` mismatches, disallowed capabilities, and unknown/excluded signature or hash algorithms.

---

## 1. `FMXPKG1` Binary Container Format

All multi-byte integers are **little-endian unsigned integers**. All alignment padding bytes **MUST** be `0x00`. Consumers **MUST** reject files whose size is not a multiple of 8 bytes or whose reserved/flag fields are non-zero in format version `1`.

### 1.1 File Layout

```text
+-----------------------------------+  offset 0
| Header (40 bytes)                 |
+-----------------------------------+  offset 40 (toc_offset)
| TOC Entries (entry_count * 40 B)  |  sorted by UTF-8 byte order
+-----------------------------------+  offset 40 + entry_count * 40
| String Table (NUL-terminated)     |  padded with 0x00 to 8-byte boundary
+-----------------------------------+  8-byte aligned
| Entry Payload 0                   |  padded with 0x00 to 8-byte boundary
| Entry Payload 1                   |  padded with 0x00 to 8-byte boundary
| ...                               |
| Entry Payload N-1                 |  padded with 0x00 to 8-byte boundary
+-----------------------------------+  EOF (multiple of 8 bytes)
```

### 1.2 Header (40 bytes, struct `<8sIIIIQII`)

Note: `FMXPKG1` uses a 40-byte fixed header (distinct from the canonical 64-byte `"FMX1"` `FmxPwtHeader` in `docs/abi.md`):

| Offset | Size | Type | Field | Value / Constraint |
| --- | --- | --- | --- | --- |
| `0` | `8` | `char[8]` | `magic` | Exact bytes `FMXPKG1\0` (`46 4D 58 50 4B 47 31 00`) |
| `8` | `4` | `uint32` | `format_version` | `1` |
| `12` | `4` | `uint32` | `flags` | `0` (reserved; MUST be `0` in v1) |
| `16` | `4` | `uint32` | `entry_count` | Number of entries in the TOC |
| `20` | `4` | `uint32` | `reserved` | `0` (MUST be `0` in v1) |
| `24` | `8` | `uint64` | `toc_offset` | `40` in v1 (MUST be 8-byte aligned) |
| `32` | `4` | `uint32` | `strtab_size` | Unpadded byte length of the string table |
| `36` | `4` | `uint32` | `header_crc32` | IEEE CRC-32 (`zlib.crc32`) of bytes `0..36` |

### 1.3 TOC Entry (40 bytes, struct `<IIIIQQQ`)

Every TOC entry has fixed size `40` bytes, enabling `O(log N)` binary search directly over indices `0 .. entry_count - 1`:

| Offset | Size | Type | Field | Value / Constraint |
| --- | --- | --- | --- | --- |
| `0` | `4` | `uint32` | `name_offset` | Byte offset from start of string table |
| `4` | `4` | `uint32` | `name_len` | UTF-8 byte length of entry name (excluding trailing NUL) |
| `8` | `4` | `uint32` | `crc32` | IEEE CRC-32 of the unpadded payload bytes |
| `12` | `4` | `uint32` | `entry_flags` | `0` (reserved; MUST be `0` in v1) |
| `16` | `8` | `uint64` | `payload_offset` | Absolute file offset of payload (MUST satisfy `% 8 == 0`) |
| `24` | `8` | `uint64` | `payload_size` | Exact unpadded byte length of payload |
| `32` | `8` | `uint64` | `reserved` | `0` (MUST be `0` in v1) |

### 1.4 String Table & Ordering Rules

- Entry names are UTF-8 encoded, concatenated in the string table, each terminated by a single `0x00` byte for zero-copy C interoperability.
- `name_offset + name_len + 1 <= strtab_size`, and the byte at `name_offset + name_len` **MUST** be `0x00`.
- TOC entries **MUST** be strictly increasing by raw UTF-8 bytes (`prev_name_bytes < curr_name_bytes`). Duplicates and out-of-order entries are invalid.
- **Path Safety**: Every entry name MUST be a normalized relative POSIX path:
  - Non-empty, no leading `/`, no trailing `/`, no `\\`, no `\0`, no `:`.
  - Split on `/`: no empty segment (`//`), no `.` segment, no `..` segment.

### 1.5 Determinism & Alignment

- Producers sort entries by `name.encode("utf-8")` before writing TOC, string table, and payloads.
- The string table is padded with `0x00` to an 8-byte boundary before the first payload.
- Each payload starts at an 8-byte aligned offset (`payload_offset % 8 == 0`) and is followed by `(8 - (payload_size % 8)) % 8` zero bytes.
- Re-packing identical inputs (regardless of insertion order) **MUST** yield byte-for-byte identical output and identical SHA-256.

---

## 2. Standard `.fmxlib` Layout

A conforming `.fmxlib` archive contains:

| Entry Path | Required | Description |
| --- | --- | --- |
| `abi/public.h` | Yes | Exported C ABI header compatible with `docs/abi.md`. |
| `meta/manifest.json` | Yes | Canonical JSON metadata (sorted keys, UTF-8, trailing `\n`). |
| `obj/{target}.o` | Yes (1+) | Precompiled object file for each target triple declared in `targets`. |

### 2.1 `meta/manifest.json` Schema

```json
{
  "abi_version": "1.0",
  "capabilities": ["Alloc", "Mem"],
  "entries": {
    "abi/public.h": {
      "sha256": "<64 lowercase hex chars>"
    },
    "obj/x86_64-unknown-linux-gnu.o": {
      "sha256": "<64 lowercase hex chars>"
    }
  },
  "name": "example_pkg",
  "targets": ["x86_64-unknown-linux-gnu"],
  "version": "0.1.0"
}
```

Field invariants:
- `name`: non-empty string matching `^[A-Za-z0-9][A-Za-z0-9._-]*$`.
- `version`: non-empty semantic version string (`X.Y.Z` with optional pre-release/build suffix).
- `abi_version`: string matching the Fermix ABI version (e.g. `"1.0"`).
- `targets`: non-empty sorted list of target triples; for every `t` in `targets`, `obj/{t}.o` **MUST** exist in the container and in `entries`.
- `capabilities`: sorted list of explicit Fermix capability names required by `using(...)` (e.g. `"Alloc"`, `"FsCap"`, `"Mem"`, `"NetCap"`, `"Spawn"`). Strict `using(...)` contracts are universal with **no** global `--relaxed` flag.
- `entries`: map from every non-manifest entry path in the container to `{ "sha256": "<64 hex>" }`. `meta/manifest.json` does not self-hash inside `entries`.

### 2.2 Pre-Link Verification Rules

Before linking a `.fmxlib` for target `T` and compiler ABI version `A`, the consumer MUST verify:
1. Container header magic, version, flags, `toc_offset`, and `header_crc32`.
2. TOC sort order, path safety, string table bounds, 8-byte payload alignment, and zeroed padding.
3. Per-entry IEEE CRC-32 against the TOC.
4. `meta/manifest.json` presence, schema validity, exact entry-set bijection (excluding `meta/manifest.json`), and per-entry SHA-256 match.
5. `manifest["abi_version"] == A` (reject on ABI version mismatch).
6. `T in manifest["targets"]` and `obj/{T}.o` exists in the container (reject on target mismatch).
7. When `[security].allow_caps` is configured in the consuming `fermix.toml`, every capability in `manifest["capabilities"]` MUST be present in `allow_caps`.
8. When an inline signing envelope is present or required by policy, the envelope `alg_id` and `hash_id` MUST satisfy the Crypto-Agile Registry and `Ceiling(ev)` privilege-capping rules in Section 3 (fail closed on unknown or disallowed IDs).

---

## 3. Crypto-Agile Inline Signing Envelope & Algorithm Registry (`#209`)

> **SSOT Notice:** Sections 3.2–3.6 below are the single normative source of truth for all `hash_id` / `alg_id` assignments, privilege tiers, fail-closed policy, and SM2 `Z_A` preprocessing. The bilingual executive summaries and `docs/abi.md` reference this section instead of duplicating the tables; `tools/fermix-pkg/crypto_registry.py` is the executable mirror.

To guarantee long-term post-quantum resilience across `.fmxlib` packages and `fermix-os` boot/kernel artifacts without ASN.1 parsers, dynamic heap allocation, or FPU state, Fermix defines a fixed-header **inline signing envelope**, an **inline hash registry (`hash_id: u8`)**, and a strict privilege-tiered **`alg_id: u16`** registry.

### 3.1 Inline Signing Envelope Header Format (24 bytes, struct `<HBBI16s`)

All integer fields are **little-endian unsigned integers**. There is no ASN.1 / DER wrapping.

| Offset | Size | Type | Field | Value / Constraint |
| --- | --- | --- | --- | --- |
| `0` | `2` | `u16` | `alg_id` | Signing algorithm identifier from Section 3.3–3.6 (MUST NOT be `0x0000`). |
| `2` | `1` | `u8` | `hash_id` | Inline transcript hash identifier from Section 3.2 (`0x01` SHA-256 default, `0x02` SM3). |
| `3` | `1` | `u8` | `flags` | `0` (reserved; MUST be `0` in v1). |
| `4` | `4` | `u32` | `sig_len` | Exact byte length of `sig_bytes` (MUST be `> 0`; supports PQ signatures > 64 KiB). |
| `8` | `16` | `[u8; 16]` | `key_id` | 128-bit key identifier (`32` lowercase hex chars in text/lockfiles). |
| `24` | `sig_len` | `u8[sig_len]` | `sig_bytes` | Raw algorithm-specific signature bytes. |

**Signed Payload Coverage:** The cryptographic signature in `sig_bytes` **MUST** cover a canonical domain-separated transcript binding all four of the following inputs:
1. **Package payload**: digest of the canonical `.fmxlib` payload (or kernel image payload).
2. **`FMX1` ABI hash**: digest of the exported `"FMX1"` ABI surface / `abi/public.h`.
3. **`has_untrusted_asm`**: explicit boolean provenance bit (`0` or `1`) recording whether the artifact contains untrusted inline/external assembly.
4. **`declared_caps`**: canonical sorted list of declared `using(...)` capabilities.

### 3.2 Inline Hash Registry (`hash_id: u8`)

| `hash_id` | Canonical Name | Standard | Properties |
| --- | --- | --- | --- |
| `0x01` | `sha-256` | NIST FIPS 180-4 (`SHA-256`) | **Default** transcript & package hash; integer-only, zero-heap. |
| `0x02` | `sm3` | GB/T 32905 / ISO/IEC 10118-3 (`SM3`) | Public, auditable 256-bit hash; integer-only, zero-heap. |

Any unknown or reserved `hash_id` (`0x00`, `0x03–0xFF`) **MUST fail closed**.

### 3.3 Core Mandatory Signing Registry (`0x0001–0x00FF`)

All algorithms in the Core Mandatory Registry are **PQ or Hybrid AND only**, **integer-only**, **zero-heap**, **no-FPU**, and **no-ASN.1**, and are eligible for **Ring 0 (`RING0_EXEC`) and Bridge (`BRIDGE_CTL`)** endorsement:

| `alg_id` | Canonical Name | Algorithm & Standard | Role & Scope |
| --- | --- | --- | --- |
| `0x0003` | `ed25519+ml-dsa-65` | **Ed25519 + ML-DSA-65** (AND hybrid) | **Default baseline** for `.fmxlib` and package distribution; both Ed25519 and ML-DSA-65 MUST verify (logical AND). |
| `0x0002` | `ml-dsa-65` | **ML-DSA-65** (NIST FIPS 204) | Pure post-quantum baseline with zero classical ECC dependency. |
| `0x0004` | `slh-dsa-sha2-128s` | **SLH-DSA-SHA2-128s** (NIST FIPS 205) | Stateless SHA-256 hash-based PQ root/kernel anchor for `fermix-os` images and L4/L5 trust anchors. |
| `0x0005` | `sm2(sm3)+ml-dsa-65` | **SM2(SM3) + ML-DSA-65** (AND hybrid) | Auditable Chinese SM3/SM2 + ML-DSA-65 hybrid; both halves MUST verify (logical AND). |
| `0x0006` | `slh-dsa-sm3-128s` | **SLH-DSA-SM3-128s** | Stateless SM3 hash-based PQ root/kernel anchor. |
| `0x0007` | `ml-dsa-87` | **ML-DSA-87** (NIST FIPS 204, Level 5 / CNSA 2.0) | Pure Level-5 post-quantum signature (`4627` bytes) with zero classical ECC dependency. |
| `0x0008` | `ecdsa-p384+ml-dsa-87` | **ECDSA-P384 + ML-DSA-87** (AND hybrid) | Level-5 classical + PQ hybrid: RFC 6979 deterministic raw 96-byte `r\|\|s` ECDSA-P384 + 4627-byte ML-DSA-87 (`4723` bytes total, no ASN.1); both halves MUST verify (logical AND). |
| `0x0009` | `ed448+ml-dsa-87` | **Ed448 + ML-DSA-87** (AND hybrid) | Level-5 Edwards + PQ hybrid: RFC 8032 raw 114-byte Ed448 + 4627-byte ML-DSA-87 (`4741` bytes total); both halves MUST verify (logical AND). |

### 3.4 Legacy Classical Low-Privilege Interop Band (`0x0100–0x01FF`)

Algorithms in `0x0100–0x01FF` are **plain classical** algorithms retained strictly for interoperability with legacy HSM/TPM/Keystore/enterprise PKI systems that cannot yet produce ML-DSA-65 signatures. Rather than pretending classical hardware has PQ security, the capability attenuation lattice **strictly caps their privilege** to **Ring 3 user-space only**:

| `alg_id` | Canonical Name | Algorithm & Standard | Role & Scope |
| --- | --- | --- | --- |
| `0x0101` | `ecdsa-p256-raw` | **ECDSA-P256-Raw** *(Deprecated, disabled by default)* | RFC 6979 deterministic 64-byte raw `r\|\|s` (no ASN.1) for legacy HSM/TPM/Keystore. **Deprecated and rejected by default** (fail closed unless explicitly opted in via `allow_deprecated_legacy = true`); even when opted in, strictly capped at Ring 3 user-space and **NEVER eligible for `RING0_EXEC` or `BRIDGE_CTL`**. |
| `0x0102` | `rsa-pss-3072` | **RSA-PSS-3072** | Plain RSA-PSS-3072 for legacy enterprise PKI/HSM. Capped at Ring 3 user-space; **NEVER eligible for `RING0_EXEC` or `BRIDGE_CTL`**. |
| `0x0103` | `sm2-sm3-raw` | **SM2-SM3-Raw** | Plain 64-byte raw `r\|\|s` SM2 with SM3 (no ASN.1) for legacy Chinese SM2 HSM/UKey hardware. Capped at Ring 3 user-space; **NEVER eligible for `RING0_EXEC` or `BRIDGE_CTL`**. |

**Normative SM2 `Z_A` Preprocessing (`0x0005` & `0x0103`, GB/T 32918.2 / GM/T 0009):**
For both `0x0005` (`SM2(SM3) + ML-DSA-65`) and `0x0103` (`SM2-SM3-Raw`), the SM2 `Z_A` preprocessing user identifier is normatively locked to the GB/T 32918.2 / GM/T 0009 default so all legacy Chinese UKeys, HSMs, OpenSSL, and GmSSL implementations interoperate deterministically without `Z_A` mismatch:
- `ID_A = "1234567812345678"` (16 bytes ASCII: `0x31 0x32 0x33 0x34 0x35 0x36 0x37 0x38 0x31 0x32 0x33 0x34 0x35 0x36 0x37 0x38`)
- `ENTL_A = 0x0080` (2-byte big-endian bit length, 128 bits)
- `Z_A = SM3(ENTL_A || ID_A || a || b || x_G || y_G || x_A || y_A)` (GB/T 32918.2 §5.5), and `e = SM3(Z_A || M)`.

### 3.5 Excluded from Core / Banned Algorithms

The following algorithms are **excluded from core** and rejected by core/kernel verifiers:

- **Standalone classical Ed25519** — lacks post-quantum protection without ML-DSA-65 (use `0x0003` `Ed25519 + ML-DSA-65`).
- **ASN.1 DER / unqualified SM2** — excluded from core; legacy SM2 HSM/UKey interop MUST use `0x0103` (`SM2-SM3-Raw`, 64B raw `r||s`, capped at Ring 3), and Ring 0/Bridge MUST use `0x0005` (`SM2(SM3) + ML-DSA-65`).
- **Non-deterministic ECDSA / ASN.1 DER** — nonce-reuse key-recovery risk and ASN.1 parser attack surface (legacy P-256 interop MUST use `0x0101` RFC 6979 raw 64B `r||s`).
- **Stateful LMS / XMSS** — catastrophic state-reuse risk in distributed/offline signing workflows.
- **FN-DSA (Falcon)** — requires floating-point arithmetic (violates the no-FPU freestanding kernel constraint).

### 3.6 Extension Ranges, Fail-Closed Policy & `Ceiling(ev)` Privilege Attenuation

| Range | Purpose | Policy & `Ceiling(ev)` Cap |
| --- | --- | --- |
| `0x0000` | Reserved / Invalid | MUST always be rejected. |
| `0x0001–0x00FF` | Core Mandatory Registry | Only assigned core IDs (`0x0002`–`0x0009`) are valid; unassigned IDs fail closed. Eligible for Core, `RING0_EXEC`, and `BRIDGE_CTL`. |
| `0x0100–0x01FF` | Legacy Classical Low-Privilege Interop | Only assigned IDs (`0x0101`, `0x0102`, `0x0103`) are valid; unassigned IDs fail closed. Capped to **Ring 3 user-space only**; **NEVER eligible for `RING0_EXEC` or `BRIDGE_CTL`**. |
| `0x0200–0x7FFF` | Future Standards | Reserved for future standardized algorithms; rejected unless explicitly enabled by policy; **NEVER eligible for `RING0_EXEC` or `BRIDGE_CTL`**. |
| `0x8000–0xFFFF` | Org / Private Extension Plugins | Reserved for organization-private plugins; unknown/disallowed IDs fail closed; **NEVER eligible for `RING0_EXEC` or `BRIDGE_CTL`**. |

Mandatory enforcement invariants:
1. **Fail-Closed (No Silent Downgrade)**: Any unknown, unassigned, banned, or policy-disallowed `alg_id` or `hash_id` **MUST** fail closed immediately. Verifiers MUST NEVER silently downgrade to an unsigned check or a single half of a hybrid signature.
2. **Strict `Ceiling(ev)` Privilege Attenuation**: Only assigned Core Mandatory PQ/Hybrid algorithms (`0x0002`–`0x0009`) may endorse `RING0_EXEC` or `BRIDGE_CTL`. Legacy classical interop (`0x0101`, `0x0102`, `0x0103`), future standards (`0x0200–0x7FFF`), and org/private plugins (`0x8000–0xFFFF`) are **strictly ineligible** for `RING0_EXEC` and `BRIDGE_CTL` (capped to Ring 3 user-space only).
   - *Terminology note*: `Ring 0 / Bridge` vs. `Ring 3` is the cryptographic privilege ceiling (`Ceiling(ev)`). It is orthogonal to the `fermix-os` runtime compatibility tiers (`L0` native capability mode, `L1` source-level POSIX ELF64 in Ring 3, `L2` Linux ABI personality in Ring 3, and `L3a` Linux / `L3b` Windows microhypervisor guests). Fine-grained user-space isolation within Ring 3 is enforced by per-process `CapTable` handles and CR3 page tables.

---

## 4. `fermix.toml` & `fermix.lock` Manifest Format

### 4.1 `fermix.toml` (Pure TOML Subset)

```toml
[package]
name = "hello_app"
version = "0.1.0"
abi_version = "1.0"
edition = "2026"
capabilities = ["Alloc"]

[targets]
default = "x86_64-unknown-linux-gnu"
supported = ["x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu"]

[security]
allow_caps = ["Alloc", "Mem"]
hash_alg = "sha-256"
sig_alg = "ed25519+ml-dsa-65"
key_id = "0123456789abcdef"

[dependencies]
local_util = { path = "../local_util" }
codec = { fmxlib = "vendor/codec.fmxlib", abi_version = "1.0", sig_alg = "ed25519+ml-dsa-65", key_id = "0123456789abcdef" }
wheel_math = { wheel = "fermix-math", version = "0.2.0", sha256 = "0123...abcd" }
```

Validation rules:
- `[package]` is required with `name` and `version`. `abi_version` defaults to `"1.0"`. `edition` defaults to `default_edition` (`"2026"`) when omitted in legacy `fermix.toml` / `fmxpkg.toml` / `wheel.toml` manifests, and is validated fail-closed against `supported_editions` in `ssot/manifest.json` (`UNSUPPORTED_EDITION` in `fermix-pkg`, `E1016` on CLI `--edition`). `fermix capabilities` advertises `editions` and `default_edition`. Strict `using(...)` contracts are universal with no global `--relaxed` flag.
- **Namespaced Vendor Attributes (`@<vendor>.<attr>(...)`)**: Dot-separated vendor attributes are preserved through parsing and stripped with zero runtime/ABI side effects across `FcoreV2` → C23/Lean emission. `::` remains forbidden (`E1005`). Security-sensitive vendor prefixes (`security`, `unsafe`, `raw`, `abi`, `core`, `fermix`, `crypto`, `cap`, `tcb`, `kernel`) fail closed unconditionally (`E1015`); other unknown `@vendor.*` attributes are ignored by default and fail closed (`E1015`) under `--deny-unknown-attr`.
- `[targets]` is optional; if `default` and `supported` are both present, `default` MUST be in `supported`.
- `[security]` is optional and supports:
  - `allow_caps`: explicit capability whitelist (list of non-empty capability names, e.g. `["Alloc", "Mem"]`; `[]` explicitly permits zero capabilities). When present, every capability declared by `[package].capabilities` and by resolved dependencies MUST be a subset of `allow_caps`.
  - `hash_alg` / `hash_id`: optional inline hash algorithm (`"sha-256"` / `0x01` default, or `"sm3"` / `0x02`), validated fail-closed against Section 3.2.
  - `sig_alg`: optional canonical signature algorithm name (core `0x0002`–`0x0009` or legacy Ring 3 interop `"rsa-pss-3072"` / `"sm2-sm3-raw"`, plus deprecated `"ecdsa-p256-raw"` only when `allow_deprecated_legacy = true`), validated against Section 3 (fail closed on unknown/excluded/deprecated algorithms and `RING0_EXEC`/`BRIDGE_CTL` violations).
  - `allow_deprecated_legacy`: optional boolean (default `false`); MUST be `true` to opt in to deprecated Ring 3 legacy algorithms such as `0x0101` (`ecdsa-p256-raw`).
  - `alg_id`: optional unsigned 16-bit integer algorithm ID; if both `sig_alg` and `alg_id` are specified, they MUST resolve to the same algorithm.
  - `key_id`: optional 32 lowercase hex characters representing the 16-byte `key_id: [u8; 16]` (legacy `fermix.toml`/`fermix.lock` examples above show historical 16-hex snippets).
- Each `[dependencies.<name>]` entry MUST be a table specifying **exactly one** source kind:
  - `path`: relative POSIX path to a local Fermix package directory (sibling relative paths like `../local_util` are valid in manifests when resolved against the project directory, while `.fmxlib` *internal* entry paths strictly forbid `..`).
  - `fmxlib`: path to a local `.fmxlib` archive file.
  - `wheel`: package name from `fermix-wheels` (requires `version`; accepts optional `sha256` or `path`).
  - Optional per-dependency signature pins: `sig_alg`, `alg_id`, and `key_id` (validated with the same fail-closed registry and `Ceiling(ev)` rules as `[security]`).

**Manifest Resolution Order (`fermix-wheels` Compatibility):** When resolving a `path` dependency (or invoking `check-manifest` / `lock` on a package directory), `fermix-pkg` searches for a manifest in strict priority order: `fermix.toml` (canonical strict schema) -> `fmxpkg.toml` (`FMXPKG/1` schema with `[package]`, optional `[entrypoints]`, `[capabilities]` with `using = [...]`, and optional `[security]`) -> `wheel.toml` (legacy `[wheel]` schema; `version` defaults to `"0.0.0"` when omitted). Whichever file matches first has its exact bytes hashed into `fermix.lock`.

### 4.2 `fermix.lock` (Deterministic Lockfile)

`fermix.lock` is generated deterministically in sorted dependency order (`name` ascending) and records exact SHA-256 digests plus optional signature algorithm and `key_id` metadata when declared:

```toml
lock_version = 1
package_name = "hello_app"
package_version = "0.1.0"

[[dependency]]
abi_version = "1.0"
alg_id = 3
key_id = "0123456789abcdef"
kind = "fmxlib"
name = "codec"
sha256 = "<64 hex>"
sig_alg = "ed25519+ml-dsa-65"
source = "vendor/codec.fmxlib"
version = "0.1.0"
```

SHA-256 & signature metadata rules:
- `fmxlib`: exact SHA-256 of the `.fmxlib` archive bytes (also validated as a valid `FMXPKG1` container).
- `path`: SHA-256 of the resolved manifest file bytes (using the fallback resolution order above).
- `wheel`: declared `sha256` (validated as 64 lowercase hex chars), or SHA-256 of a local `path` archive if provided.
- `sig_alg`, `alg_id`, `key_id`: emitted deterministically in sorted field order whenever pinned on the dependency (omitted when unsigned/unpinned for backwards compatibility).

Drift detection (`lock --check`) recomputes the expected lockfile from `fermix.toml` and fails if the on-disk `fermix.lock` differs in any byte.

---

## 5. Reference CLI (`tools/fermix-pkg/`)

Pure Python 3 stdlib (zero external dependencies):

- `pack`: pack `abi/public.h`, `obj/{target}.o` files, and generated `meta/manifest.json` into a deterministic `.fmxlib`.
- `inspect`: display header metadata, manifest fields, and TOC entries.
- `verify`: run full `FMXPKG1` structural, CRC-32, SHA-256, optional `--target`, and optional `--abi-version` pre-link checks.
- `extract-obj`: verify and extract `obj/{target}.o` to an output path.
- `check-manifest`: parse and validate `fermix.toml` (including `[security]` / `allow_caps` and `hash_alg`/`sig_alg`/`alg_id` policy checks, plus optional `--check-lock`).
- `lock`: generate or `--check` `fermix.lock` (enforcing `[security].allow_caps` and `Ceiling(ev)` endorsement policy against resolved dependencies and pinning signature metadata when declared).

Runnable CLI example (from the repository root, using the pure Python stdlib reference CLI):

```bash
# 1. Pack a deterministic multi-target .fmxlib archive
python3 tools/fermix-pkg/fermix_pkg.py pack \
  --name demo --version 0.1.0 --abi-version 1.0 \
  --header abi/public.h \
  --obj x86_64-unknown-linux-gnu=build/x86_64.o \
  --obj aarch64-unknown-linux-gnu=build/aarch64.o \
  --capability Alloc \
  -o dist/demo.fmxlib

# 2. Inspect and verify the archive against pre-link constraints
python3 tools/fermix-pkg/fermix_pkg.py inspect dist/demo.fmxlib
python3 tools/fermix-pkg/fermix_pkg.py verify dist/demo.fmxlib \
  --target x86_64-unknown-linux-gnu --abi-version 1.0

# 3. Extract one target object after verification
python3 tools/fermix-pkg/fermix_pkg.py extract-obj dist/demo.fmxlib \
  --target x86_64-unknown-linux-gnu -o out/demo.o

# 4. Validate fermix.toml and generate/check the deterministic lockfile
python3 tools/fermix-pkg/fermix_pkg.py check-manifest fermix.toml
python3 tools/fermix-pkg/fermix_pkg.py lock fermix.toml -o fermix.lock
python3 tools/fermix-pkg/fermix_pkg.py lock fermix.toml --check
```
