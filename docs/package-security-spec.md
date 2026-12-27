# Fermix Package & Security Specification (`FMXPKG1` `.fmxlib`, Inline Signing Envelope & L1–L5 Capability Attenuation)

> **Status: Normative Companion to [docs/abi.md](abi.md) (`1.0.0-beta.2` / `"FMX1"`).** This document carries the precompiled package container, crypto-agile inline signing envelope, and monotonic capability attenuation contracts split out of [docs/abi.md](abi.md) (`Refs: #84, #198, #209, #211, #262, #264`). The core ABI document remains the normative home of Core B1–B26, `fermix_vwt_t`, `FmxPwtHeader`, `FmxGenericBufHandle`, and `.fmxi`.
>
> **Normative vs. Informative (RFC 2119 / RFC 8174):** The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT", "SHOULD", "SHOULD NOT", "RECOMMENDED", "NOT RECOMMENDED", "MAY", and "OPTIONAL" in this document are to be interpreted as described in RFC 2119 and RFC 8174 when, and only when, they appear in all capitals.
>
> **Registry SSOT:** [`docs/specs/FMXLIB_AND_MANIFEST_RFC.md`](specs/FMXLIB_AND_MANIFEST_RFC.md) §3.2–§3.6 is the single normative source of truth for all `hash_id` / `alg_id` assignments, privilege tiers (`RING0_EXEC` / `BRIDGE_CTL`), excluded algorithms, extension ranges, fail-closed policy, and the normative SM2 `Z_A` preprocessing. This document summarizes those contracts and links to the RFC instead of duplicating the full tables; `tools/fermix-pkg/crypto_registry.py` is the executable mirror of RFC §3.

## `FMXPKG1` `.fmxlib` Container Format (`#84`, `#198`, `#209`, `#211`)

For multi-target precompiled distribution (`tools/fermix-pkg/`, full bit-level specification in [`docs/specs/FMXLIB_AND_MANIFEST_RFC.md`](specs/FMXLIB_AND_MANIFEST_RFC.md) §1–§2), Fermix defines the bit-for-bit deterministic **`FMXPKG1`** `.fmxlib` binary container:

- **Deterministic `FMXPKG1` Container Layout**:
  - Little-endian **40-byte fixed header** (`magic = "FMXPKG1\0"`, `format_version = 1`, `flags = 0`, `entry_count`, `reserved = 0`, `toc_offset = 40`, `strtab_size`, IEEE `header_crc32`), pre-sorted fixed-stride **40-byte TOC** enabling `O(log N)` binary search, NUL-terminated UTF-8 string table, and **8-byte aligned**, `0x00`-padded payloads (`abi/public.h`, `meta/manifest.json`, `obj/{target}.o`). Zero timestamps, UID/GID, or permission metadata.
  - TOC entries are strictly increasing by raw UTF-8 name bytes; entry names MUST be normalized relative POSIX paths (no leading `/`, no `..`, no `\`, no empty segments), and all alignment padding bytes MUST be `0x00`. Re-packing identical inputs MUST yield byte-for-byte identical output and identical SHA-256.
  - Standard layout: `abi/public.h` (required exported C ABI header compatible with [docs/abi.md](abi.md)), `meta/manifest.json` (required canonical JSON metadata with `abi_version`, `capabilities`, `entries` SHA-256 map, `name`, `targets`, `version`), and one `obj/{target}.o` per declared target triple.
  - Pre-link verification MUST validate the container header and CRC-32, TOC ordering and path safety, per-entry IEEE CRC-32, manifest schema and per-entry SHA-256, exact `abi_version` line match, target object presence, `[security].allow_caps` capability whitelists, and signing-envelope policy (fail closed on unknown or disallowed IDs).

## 24-Byte Inline Crypto-Agile Signing Envelope & Registry (`#84`, `#198`, `#209`, `#211`)

Fermix defines a zero-ASN.1, zero-heap, no-FPU **inline crypto-agile signing envelope** for `.fmxlib` packages and `fermix-os` boot/kernel artifacts:

- **24-Byte Inline Signing Envelope Header (`struct <HBBI16s`, 8-byte aligned, no ASN.1)**:
  - Layout: `alg_id: u16` (offset 0..2), `hash_id: u8` (offset 2..3), `flags: u8` (offset 3..4, MUST be `0`), `sig_len: u32` (offset 4..8), `key_id: [u8; 16]` (offset 8..24, 128-bit), immediately followed by `sig_bytes[sig_len]`.
  - **Signed Payload Coverage**: `sig_bytes` MUST cover a canonical domain-separated transcript binding all four of: the package payload digest, the `"FMX1"` ABI hash, the `has_untrusted_asm` provenance bit, and the canonically sorted `declared_caps` list.
  - **Transcript Coverage & Pure-Fermix `fermix-pkg` Engine (`#264`)**: implemented end-to-end in the standalone zero-dependency pure-Fermix sibling tool `tools/fermix-pkg/` (`fermix_pkg_core.fmx` freestanding core + `fermix_pkg.fmx` CLI, keeping core `fermix1` untouched and `< 1 MiB`). Supports deterministic `pack`/`inspect`/`verify`/`extract-obj` plus pure-Fermix `SHA-256` + `Ed25519` (`alg_id = 0x8001`, Ring 3 local signing/verification) binding package payload digest, `"FMX1"` ABI hash, `has_untrusted_asm` bit, and canonically sorted `declared_caps` into the canonical `FMXSIG1\0` transcript. Core PQ/Hybrid algorithms (`0x0002–0x0009`) and disabled legacy `0x0101` fail-closed (never fake-pass or downgrade).
- **Algorithm Registry SSOT (`hash_id: u8` / `alg_id: u16`)**:
  - The single source of truth for all inline hash IDs, signing algorithm IDs, privilege tiers (`RING0_EXEC` / `BRIDGE_CTL` caps), excluded algorithms, extension ranges, fail-closed policy, and the normative SM2 `Z_A` preprocessing is [`docs/specs/FMXLIB_AND_MANIFEST_RFC.md`](specs/FMXLIB_AND_MANIFEST_RFC.md) §3.2–§3.6.
  - Registry ranges (normative summary; see RFC §3.2–§3.6 for the exact ID tables):
    - Inline hash registry (`hash_id: u8`): `0x01` `sha-256` (default), `0x02` `sm3`; any other value MUST fail closed.
    - Core Mandatory signing range `0x0001–0x00FF`: assigned `0x0002–0x0009` (pure PQ or AND hybrid only, integer-only, zero-heap, no-FPU, no-ASN.1), eligible for `RING0_EXEC` and `BRIDGE_CTL` endorsement.
    - Legacy Classical Low-Privilege Interop band `0x0100–0x01FF`: assigned `0x0101` `ecdsa-p256-raw` (deprecated, disabled by default), `0x0102` `rsa-pss-3072`, `0x0103` `sm2-sm3-raw`; capped at Ring 3 user-space and NEVER eligible for `RING0_EXEC` or `BRIDGE_CTL`.
    - Extension ranges `0x0200–0x7FFF` (future standards) and `0x8000–0xFFFF` (org/private plugins, including local pure-Fermix `0x8001` Ed25519) are rejected unless explicitly enabled by policy and are NEVER eligible for `RING0_EXEC` or `BRIDGE_CTL`.
    - Excluded/banned from core: standalone classical Ed25519, ASN.1 DER / unqualified SM2, non-deterministic ECDSA, stateful LMS/XMSS, and FN-DSA/Falcon.
  - **Fail-Closed Policy**: Any unknown, unassigned, banned, or policy-disallowed `alg_id` or `hash_id` MUST fail closed immediately; verifiers MUST NEVER silently downgrade to an unsigned check or to a single half of a hybrid signature.
  - This document does not duplicate the registry tables; `tools/fermix-pkg/crypto_registry.py` is the executable mirror of RFC §3.

## L1–L5 Monotonic Capability Attenuation & Formal Anchor (`#209`, `#210`, `#211`)

- **Universal Strict `using(...)` Contract (No `--relaxed`)**:
  - Strict `using(...)` capability checking applies universally across all compilation, export, and packaging modes. There is **no** global `--relaxed` bypass flag (`#210`).
  - Consuming `fermix.toml` manifests enforce `[security].allow_caps` whitelists during manifest/lockfile validation in `tools/fermix-pkg/`. The standalone pure-Fermix `fermix-pkg` CLI (`tools/fermix-pkg/`, `#264`) binds the package payload digest, `"FMX1"` ABI hash, `has_untrusted_asm` bit, and canonically sorted `declared_caps` into signed `.fmxlib` envelopes (`sign` / `verify-sig`), while keeping core `fermix1` untouched (`track:no-seed`).
- **O(1) Zero-Heap Attenuation Lattice (`fermix-formal/FermixFormal/CapAttenuation.lean`)**:
  - Across trust rings L1–L5, effective authority is computed in `O(1)` time with zero heap allocation over the product lattice `Perm × Scope` via:
    $$\mathrm{attenuate}(p, ev, r) = p \cap \mathrm{Ceiling}(ev) \cap r$$
    where `p` is the caller's held capability, `Ceiling(ev)` is the maximum privilege ceiling endorsed by cryptographic evidence `ev` (e.g., capping `0x0100–0x01FF` legacy classical signatures to Ring 3 and permitting `RING0_EXEC` / `BRIDGE_CTL` only for Core Mandatory PQ/Hybrid `0x0002–0x0009`), and `r` is the requested scope/permission mask.
  - **Cross-Guest Isolation Invariant**: Distinct guest scopes satisfy $\mathrm{Guest}(a) \cap \mathrm{Guest}(b) = \mathrm{None}$ for $a \neq b$, and monotonicity ($\mathrm{attenuate}(p, ev, r) \le p$) is mechanically proven in `fermix-formal/FermixFormal/CapAttenuation.lean`.
