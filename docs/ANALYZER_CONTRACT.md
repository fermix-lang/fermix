# Out-of-Process Pure Analyzer Contract (`FMX-ENV-V1` + `fmx-tv-v3` -> Diagnostics / SARIF 2.1.0)

> **Note / 说明** *(last synced at commit `d4c7ae8` / 最后同步基线：`d4c7ae8`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

> **Status:** Normative (Fermix 1.0 Extension Seam 4, [SPEC.md](../SPEC.md) §0.1 & §10, Issue `#433`).
> **Single Source of Truth:** Wire envelope validation lives in [`backends/native/native_core.fmx`](../backends/native/native_core.fmx); CLI SARIF adaptation lives in [`bootstrap/stage1/src/cli.fmx`](../bootstrap/stage1/src/cli.fmx) (`diag_json_to_sarif`, strictly outside `checker*.fmx`); standalone out-of-core SARIF conversion lives in [`scripts/diag_to_sarif.py`](../scripts/diag_to_sarif.py).

---

## 1. Purpose & Sealed Redlines

Third-party linters, static auditors, proof checkers, and domain verifiers extend Fermix **exclusively out-of-process** over read-only, schema-versioned artifacts. External analyzers MUST NOT execute inside the compiler's address space and MUST NOT expand the Trusted Computing Base (TCB).

Every compliant analyzer obeys the **3 Sealed Redlines** ([`SPEC.md`](../SPEC.md) §0.2, enforced by [`scripts/verify-sealed-redlines.py`](../scripts/verify-sealed-redlines.py)):

1. **No lexical, token-tree, or procedural macros.** Analyzers consume lowered IR and metadata; they never rewrite token streams.
2. **No in-process dynamic plugins (`dlopen` / `dlsym` / `LoadLibrary` / `--plugin`).** Execution is isolated to a separate OS process (or, post-1.0, an optional fuel-metered pure Wasm sandbox).
3. **No `FcoreV2 -> HirCfg` bypass.** Analyzers consume IR that has already passed the canonical `FcoreV2Module -> HirCfg` lowering boundary (`hir_cfg_lowered=1`). They never accept bypass flags or unchecked raw AST streams.

---

## 2. Pipeline Overview

```text
  .fmx source
       │
       ├──► fermix emit-fcore-v2 ──► FMX-ENV-V1 envelope (FcoreV2/HirCfg) ──┐
       ├──► fermix emit-tv --mode=cfg|core-ir|c23-refinement|flatten-audit  │
       │                        ──► fmx-tv-v3 witness JSON ─────────────────┼──► External Pure Analyzer
       └──► fermix check --format=json ──► canonical diagnostics JSON ──────┘          │
                                                                                       ▼
                                                                      canonical diagnostics JSON
                                                                                       │
                                                 fermix check --format=sarif  OR  scripts/diag_to_sarif.py
                                                                                       │
                                                                                       ▼
                                                                                SARIF 2.1.0 JSON
```

---

## 3. Input Seam A: `FMX-ENV-V1` Checksummed Wire Envelope

All external IR consumers MUST validate the `FMX-ENV-V1` header starting at **byte 0** before parsing any payload bytes. Leading un-checksummed comments or whitespace are rejected.

### 3.1 Canonical Wire Format

```text
; FMX-ENV-V1 schema=fcore_v2_hir_cfg ir_ver=2 abi_hash=<hex8> hir_cfg_lowered=1 payload_len=<dec> checksum=<hex8>\n
<exact UTF-8 payload bytes of length payload_len>
```

| Field | Format | Required Value / Constraint |
| --- | --- | --- |
| Prefix | literal | `; FMX-ENV-V1 ` at byte offset `0` |
| `schema` | token | Must equal `fcore_v2_hir_cfg` |
| `ir_ver` | decimal | Must equal `2` |
| `abi_hash` | `<hex8>` | Exactly 8 **lowercase** hex digits (`[0-9a-f]{8}`) |
| `hir_cfg_lowered` | `0` \| `1` | Must equal `1` (`0` fails closed as a bypass attempt) |
| `payload_len` | `<dec>` | Non-empty ASCII decimal integer equal to exact byte length after `\n` (no trailing bytes, no truncation) |
| `checksum` | `<hex8>` | Exactly 8 **lowercase** hex digits equal to FNV-1a-32 of the exact `payload_len` payload bytes |

### 3.2 Checksum Algorithm (FNV-1a-32)

Matches `fcore_fnv1a_32_slice` in [`backends/native/native_core.fmx`](../backends/native/native_core.fmx):

- Offset basis: `0x811c9dc5`
- Prime: `0x01000193`
- For each byte `b` in payload (`0..payload_len`): `h = ((h ^ b) * 0x01000193) & 0xffffffff`
- Serialized as 8 zero-padded **lowercase** hex characters (`%08x`).

### 3.3 Mandatory Fail-Closed Rejection Rules

Compliant consumers MUST reject and exit non-zero on every case below:

| Condition | Native Backend Error Constant |
| --- | --- |
| Missing/malformed header, uppercase hex, short `abi_hash`, leading comment before envelope, or `payload_len` mismatch / trailing bytes | `NATIVE_IR_ERR_BAD_ENVELOPE` (`7`) |
| Wrong `schema` (not `fcore_v2_hir_cfg`) or wrong `ir_ver` (not `2`) | `NATIVE_IR_ERR_BAD_SCHEMA` (`5`) |
| FNV-1a-32 checksum mismatch (tampered payload or header digest) | `NATIVE_IR_ERR_BAD_CHECKSUM` (`8`) |
| `hir_cfg_lowered=0` or payload header comment containing `; hir_cfg_bypass=1` or `; lowering_boundary=bypass` (even if re-signed with a valid checksum) | `NATIVE_IR_ERR_BYPASS` (`6`) |

### 3.4 Vendor Attribute Metadata

Namespaced annotations `@vendor.attr(...)` (dot-separated per `E1005`, never `::`) are syntax-checked by the compiler frontend and carry zero runtime/ABI side effects. Security-sensitive prefixes (`security`, `unsafe`, `raw`, `abi`, `core`, `fermix`, `crypto`, `cap`, `tcb`, `kernel`) are reserved and fail closed with `E1015`. Unknown `@vendor.*` annotations are ignored by default and rejected when `--deny-unknown-attr` is set.

---

## 4. Input Seam B: `fmx-tv-v3` Translation Validation Witness JSON

External verifiers and audit tools consume deterministic JSON witnesses emitted by:

```sh
fermix emit-tv --mode=cfg|core-ir|c23-refinement|flatten-audit <in.fmx> [out.json]
```

The active schema identifier is tracked in [`ssot/manifest.json`](../ssot/manifest.json) (`tv_schema: "fmx-tv-v3"`). Consumers MUST check the witness schema version and fail closed on unknown/incompatible schema revisions.

---

## 5. Input/Output Seam C: Canonical Diagnostic JSON & SARIF 2.1.0

External analyzers emit diagnostics in either canonical form defined by [`SPEC.md`](../SPEC.md) §5:

1. **Stage-1 flat array** (emitted by `fermix check --format=json`):
   ```json
   [
     {
       "file": "app.fmx",
       "severity": "error",
       "line": 12,
       "col": 5,
       "end_col": 11,
       "code": "E1006",
       "function": "main",
       "message": "type mismatch",
       "hint": "expected i64",
       "fix_id": "none"
     }
   ]
   ```
2. **`SPEC.md` envelope object** (supported by [`scripts/diag_to_sarif.py`](../scripts/diag_to_sarif.py)):
   ```json
   {
     "file": "memory.fmx",
     "diagnostics": [
       {
         "code": "E1004",
         "severity": "error",
         "message": "conflicting borrow",
         "span": {
           "start_line": 10,
           "start_col": 5,
           "end_line": 10,
           "end_col": 12
         },
         "labels": [
           {
             "span": { "start_line": 4, "start_col": 9, "end_line": 4, "end_col": 15 },
             "message": "first borrow occurs here"
           }
         ],
         "help": "shorten first borrow",
         "fix_id": "none"
       }
     ]
   }
   ```

### 5.1 SARIF 2.1.0 Adaptation Contract

Both `fermix check --format=sarif` (in-CLI adapter strictly outside `checker*.fmx`) and `scripts/diag_to_sarif.py` (standalone stdlib-only adapter) emit SARIF 2.1.0 with identical mapping rules:

| Canonical Field | SARIF 2.1.0 Field | Rule |
| --- | --- | --- |
| *(constant)* | `$schema` | `"https://json.schemastore.org/sarif-2.1.0.json"` |
| *(constant)* | `version` | `"2.1.0"` |
| *(constant)* | `runs[0].tool.driver.name` | `"fermix"` |
| `code` (trimmed) | `runs[0].results[i].ruleId` & deduplicated `tool.driver.rules[].id` | Defaults to `"FERMIX0000"` if missing/empty |
| `severity` | `runs[0].results[i].level` | `error`/`fatal`/`critical`/`bug` → `"error"`; `warning`/`warn`/unknown → `"warning"`; `note`/`info`/`information`/`help`/`hint` → `"note"` |
| `message` | `runs[0].results[i].message.text` | Defaults to `""` if omitted |
| `file` | `locations[0].physicalLocation.artifactLocation.uri` | Falls back to envelope `file` |
| `line`/`col`/`end_line`/`end_col` (or `span.*`) | `locations[0].physicalLocation.region` | Positive 1-based integers only; booleans and inverted `end_line`/`end_col` dropped |
| `labels[]` | `relatedLocations[]` | Supported by `scripts/diag_to_sarif.py`; sequential 1-based `id`s; invalid labels/spans fail closed |
| `fix_id`, `hint`/`help`, `function` | `properties.{fix_id,hint,function}` | Omitted when empty or `fix_id == "none"`; `properties` omitted if empty |

When `--deny-unknown-attr` triggers `E1015` under `--format=json` or `--format=sarif`, the `E1015` error is written to `stderr` and the process exits non-zero while `stdout` remains valid JSON / SARIF 2.1.0.

---

## 6. Capability Discovery & Edition Gating

Before invoking optional flags or seams, external tools SHOULD query:

```sh
fermix capabilities --format=json
```

The returned `fmx-capabilities-v1` manifest advertises `editions`, `default_edition`, `commands`, `profiles`, `c_standards`, and `features` (including `"json_diagnostics"`, `"diagnostic_fix_ids"`, `"sarif_diagnostics"`, `"vendor_attr_ext"`, and `"edition_gating"`). Tools probe declared capabilities instead of parsing version banners.

---

## 7. Execution Isolation & Post-1.0 Wasm Sandbox Profile

- **Transport:** `stdin`/`stdout` pipes or explicit read-only input file paths.
- **Side Effects:** Pure analyzers perform zero writes to source trees, zero network access, and zero host FFI mutations.
- **Determinism:** Given identical `FMX-ENV-V1` and `fmx-tv-v3` inputs, output JSON/SARIF bytes MUST be deterministic across runs and platforms.
- **Exit Codes:** `0` for valid execution (diagnostics may still be reported in JSON/SARIF); non-zero for malformed envelopes, schema mismatches, checksum failures, or bypass violations.
- **Post-1.0 Optional Profile:** Future in-ecosystem distribution may wrap pure analyzers in a deterministic, fuel-metered Wasm sandbox with zero filesystem, network, or FFI host imports. No change to the wire envelope or diagnostic schema is required.

---

## 8. Conformance Verification

- Wire envelope round-trip & adversarial tests: [`backends/native/tests/test_fcore_v2_wire_envelope.py`](../backends/native/tests/test_fcore_v2_wire_envelope.py)
- SARIF 2.1.0 schema validation & external `FMX-ENV-V1` analyzer pipe E2E test: [`tests/test_sarif_adapter.py`](../tests/test_sarif_adapter.py)
- Stage-1 CLI `check --format=sarif` & `capabilities` tests: [`tests/test_stage1_dx_capabilities.py`](../tests/test_stage1_dx_capabilities.py)
- Vendor attributes & edition gating tests: [`tests/test_vendor_attr_and_edition_gating.py`](../tests/test_vendor_attr_and_edition_gating.py)
- Sealed Redlines verifier: [`scripts/verify-sealed-redlines.py`](../scripts/verify-sealed-redlines.py) & [`tests/test_sealed_redlines.py`](../tests/test_sealed_redlines.py)
- Non-bypass ratchet guard: [`tests/test_ir_non_bypass_ratchet.py`](../tests/test_ir_non_bypass_ratchet.py)
