# F-Core v2 + Lane-Count-Agnostic `Simd[T, N]` Design

> **Note / 说明** *(last synced at commit `d4c7ae8` / 最后同步基线：`d4c7ae8`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

> **Status: Implemented / shipped (`#167`, `#171`–`#173`).** The F-Core v2
> four-table schema (`types`/`layouts`, `fn_sigs`/`params`, `exprs`/`loads`/
> `stores`, `globals`/`data_blob`), lane-count-agnostic `Simd[T, N]`,
> `E6002` SIMD ABI boundary guard, `using (Avx2)`, `if @cpu_has(Avx2)`, and
> `emit-core --version=2` witnesses are delivered compiler behavior in the
> zero-Rust Stage-1 compiler and are covered by `SPEC.md` and the test suite.
> F-Core v1 output remains the default for backward compatibility.

## 1. Ground Truth in the Current Stage-1 Sources

The design is anchored to the existing pure-Fermix compiler sources:

| Source | Current F-Core v1 reality |
| --- | --- |
| `bootstrap/stage1/src/core_ir.fmx` | `CoreModule` is a set of append-only `fmx_ast_*` 4-word integer arenas (`nodes`, `extras`, `links`, `fns`) plus auxiliary flat records (`intervals`, `contracts`, `ghosts`, `matches`). Nodes are `(tag, a, b, c)` tuples: 10 orthogonal primitives, with token positions (source spans) carried inside `a`/`b`/`c` or pushed into `extras`. |
| `bootstrap/stage1/src/lower_core.fmx` | `core_lower_module` desugars surface syntax (control flow, LIFO cleanups, contracts, fallible returns, effect boundaries) into those 10 primitives; `core_optimize_module` performs constant folding and tautological `CORE_ASSERT` elimination; `core_ir_dump` renders the deterministic text dump. Type/layout, signatures, memory ops, and globals are not first-class tables yet. |
| `bootstrap/stage1/src/abi_ir.fmx` | `AbiModule` is a separate flat arena projection (`types`, `enums`, `variants`, `structs`, `fields`, `fns`, `fn_rets`, `params`) with `AbiTypeKind` and flag bits (`ABI_FLAG_PUB`, `ABI_FLAG_RESILIENT`, `ABI_FLAG_FROZEN`, `ABI_FLAG_PAYLOAD_ENUM`, `ABI_FLAG_PACKED`). It drives `export-h`, `bindgen-rust`, and `emit-fmxi`. Resilient layouts are represented through `"FMX1"` `fermix_vwt_t` and monotonic-prefix `FmxPwtHeader` contracts, not through static layout constants. |
| `bootstrap/stage1/src/emit_tv.fmx` | `fmx-tv-v3` emits deterministic `cfg`, `core-ir`, `c23-refinement`, and `flatten-audit` witnesses. `c23-refinement` already tracks stack slots, alignment, wrap-defined arithmetic, and memory operation kinds; `core-ir` tracks lowering steps (`monomorph`, `match_enum`, `try_catch`, `closure_env`). |

F-Core v2 keeps the ADR-10 flat integer-handle discipline: **no heap pointer
graphs, no lifetime annotations, no hash maps in hot lookup paths**.

## 2. F-Core v2 Canonical Four-Table Schema

F-Core v2 makes four flat arena tables the semantic SSOT for both the C23
emitter and Lean proof-obligation extraction. All identifiers are dense,
0-based `i64` arena indices and all cross-table references are validated by an
`O(N)` structural pass before lowering.

### 2.1 Table 1 — Types & Layouts (`types`, `layouts`)

`types[id]` stores `(kind, elem_or_field_start, count_or_layout_id, flags)`:

| Field | Meaning |
| --- | --- |
| `kind` | `TY_PRIM`, `TY_ARRAY`, `TY_SLICE`, `TY_PTR`, `TY_ENUM`, `TY_STRUCT`, `TY_VECTOR` (v2 planned) |
| `elem_or_field_start` | Element type ID for arrays/slices/pointers, or first field record index for structs/enums |
| `count_or_layout_id` | Fixed length, slice element stride source, or `layout_id` into `layouts` |
| `flags` | `TY_FLAG_FROZEN`, `TY_FLAG_RESILIENT`, `TY_FLAG_PACKED`, `TY_FLAG_FALLIBLE_ERR` |

`layouts[layout_id]` stores `(size_bytes, align_bytes, stride_bytes, layout_op)`:

- For statically known `frozen`/primitive layouts, `size_bytes`,
  `align_bytes`, and `stride_bytes` are concrete non-negative integers with
  `align_bytes > 0`, `size_bytes <= stride_bytes < size_bytes + align_bytes`
  (except zero-sized types where all are `0`).
- For `resilient`/VWT-governed types, every layout field is the sentinel
  **`LAYOUT_OPAQUE_VWT = -1`**. Consumers must never hardcode offsets: they
  query the runtime `"FMX1"` `fermix_vwt_t` (`magic = 0x464D5831`) for
  `size`, `align`, `stride`, and lifecycle transitions, matching the existing
  `abi_ir.fmx`/`abi.md` contract.
- **O(1) constraint:** `layout_id` is a direct index; lookup is
  `layouts[type.count_or_layout_id]`, never a scan. Validation asserts
  `0 <= layout_id < n_layouts` once at construction.

### 2.2 Table 2 — Function Signatures (`fn_sigs`, `params`)

`fn_sigs[fn_id]` stores `(name_tok_or_sym, ret_type_id, param_start,
param_count, err_type_id, eff_mask, abi_flags)`:

| Field | Meaning |
| --- | --- |
| `ret_type_id` | Index into `types`; fallible Ok payload is the return type, error type is `err_type_id` |
| `param_start` / `param_count` | Contiguous slice into `params`; `O(1)` access for any parameter slot |
| `err_type_id` | `-1` for infallible functions; otherwise type ID |
| `eff_mask` | Same bitmask vocabulary as v1 (`MEM`, `ASM`, `FFI`, `IO`, `ALLOC`, `SPAWN`; v2 adds `EFF_AVX2`) |
| `abi_flags` | `FN_FLAG_EXPORT_C`, `FN_FLAG_PUB`, `FN_FLAG_EXTERN_C`, `FN_FLAG_RESILIENT_VWT` |

Each `params[i]` stores `(type_id, param_mode, name_tok)` where `param_mode`
matches SPEC `ParamMode` (`let`/`in`/`inout`/`sink`/`comptime`). Direct index
`params[sig.param_start + k]` gives `O(1)` parameter lookup without rescanning
the token stream.

### 2.3 Table 3 — Explicit Expr / Load / Store (`exprs`, `loads`, `stores`)

The v1 `CORE_VALUE expr(start_tok, end_tok)` opaque span is split into typed
nodes while preserving the 10-primitive orthogonal vocabulary of v1:

- `exprs[id]`: `(op, type_id, lhs_id, rhs_id, aux, flags)` for pure arithmetic,
  comparisons, logical ops, casts, and aggregate construction. Purely value
  nodes carry no implicit memory side effects.
- `loads[id]`: `(base_id, offset_expr_id, type_id, proof_id, flags)` for every
  scalar, aggregate, or slice memory read. `proof_id` references the BCE/interval
  proof record or `-1` when a runtime bounds check is required.
- `stores[id]`: `(base_id, offset_expr_id, value_id, type_id, proof_id, flags)`
  for every memory write, including slice bulk operations and field writes.
- `flags` carries `MEM_CHECKED`, `MEM_ELIDED_EXACT`, `MEM_VOLATILE`,
  `MEM_UNALIGNED_OK`, and `MEM_OVERLAP_SAFE`. An elided load/store is legal
  only when `proof_id >= 0` and the referenced proof record is `proven`.

**O(1) constraint:** every node ID is its arena index; cross-references are
direct IDs. No expression tree traversal searches for a node. The existing
BCE proof kinds (`CORE_BCE_*`) attach by `proof_id` instead of being matched
by source-position equality.

### 2.4 Table 4 — Global Data (`globals`, `data_blob`)

`globals[id]` stores `(type_id, init_kind, init_offset, init_len, flags,
linkage)`:

- `init_kind`: `GLOBAL_ZERO`, `GLOBAL_CONST_INT`, `GLOBAL_BYTES`,
  `GLOBAL_VWT`, `GLOBAL_PWT`.
- `GLOBAL_BYTES` and constant payloads reference a flat byte arena
  `data_blob[init_offset .. init_offset + init_len]`; no per-global pointer or
  variable-length encoding in the table itself.
- `linkage`/`flags` encode `GLOBAL_PUB`, `GLOBAL_CONST`, `GLOBAL_EXPORT`,
  `GLOBAL_TLS_FORBIDDEN` (v1-compatible: no hidden TLS state).
- **O(1) constraint:** initialization and symbol emission iterate
  `0..n_globals` once and index `data_blob` by byte offset.

### 2.5 Structural Invariants and Determinism

1. Every table is append-only during lowering; IDs are stable and dense.
2. A single `O(N)` verifier checks all ID ranges, `LAYOUT_OPAQUE_VWT` usage
   (only on resilient/VWT types), and `loads`/`stores` proof references.
3. Emission order is deterministic: tables are emitted in ID order; function
   signatures and globals preserve source declaration order with stable
   monomorphization order already used by `emit-tv --mode=core-ir`.
4. Text dump compatibility: `core_ir_dump` keeps the existing line-oriented
   header/stats style and adds deterministic table sections, so repeated runs
   remain byte-identical.

## 3. `Simd[T, N]` Minimal Positive-Integer Constant-Generic Subset

`Simd[T, N]` is a value-typed homogeneous lane vector with a **minimal
constant-generic surface**:

- `T` is a scalar numeric type (`i8`..`i64`, `u8`..`u64`, `usize`/`isize`,
  `f32`, `f64`). No nested vectors, slices, enums, or resilient structs.
- `N` is a **positive integer constant** in `1 <= N <= 64`, written as an
  integer literal or a top-level non-generic integer `const`. **Zero
  type-level arithmetic:** `N` cannot be formed from `N + 1`, `2 * N`,
  associated constants, or any expression depending on a type parameter.
  Comptime expressions are only allowed if they reduce to a single integer
  before generic instantiation, reusing the existing `--comptime-fuel` budget.
- Out-of-range or arithmetic `N` is a compile-time diagnostic; no deferred
  monomorphization-time failure.
- **Non-power-of-two lane counts are first-class** (`N = 3, 5, 9, ...`). The
  scalar golden outputs in `tests/stress/31_scalar_channel_golden_baselines.fmx`
  are the reference oracle for these lane counts.

### 3.1 Target-Lowering Rule: Power-of-Two Blocks + Scalar Tail

**Normative boundary (F-Core v2 core IR vs Target Lowering):** In F-Core v2
core IR, `TY_VECTOR(elem, N)` keeps `N` purely logical and target-independent
(`1 <= N <= 64`); the core IR never encodes a hardware lane width, chunk size,
or vector register class. Power-of-two block chunking (`VEC_BLOCK(width = B)`
for `B in {1, 2, 4, 8, 16}`) belongs **strictly to Target Lowering** for
binary vector backends (SSE2/AVX2/NEON/etc.), not to the F-Core v2 core IR.
Scalable-vector targets, FPGA/Verilog RTL backends, and ternary/other
backends consume `TY_VECTOR(elem, N)` directly without introducing
`VEC_BLOCK`. The lowering rule below is therefore a binary-backend target
lowering strategy, never a core IR requirement:

`Simd[T, N]` types are lowered deterministically without introducing
arbitrary-width vector instructions into the IR:

1. Let `B` be the largest power-of-two lane block supported by the selected
   backend whose width is `<= N` (`B = 1` for the scalar baseline; `B = 4`
   for 32-bit lanes and `B = 2` for 64-bit lanes under AVX2).
2. Split `N = q * B + r` with `q = N / B` and `r = N % B`, `0 <= r < B`.
3. Emit `q` full power-of-two vector blocks of width `B` followed by a scalar
   tail of length `r`, preserving lane order `[0 .. q*B)` then `[q*B .. N)`.
4. No masked or out-of-bounds loads/stores are generated: tail lanes use
   scalar `exprs`/`loads`/`stores` nodes. For `N = 3, 5, 9` with scalar `B = 1`,
   this degenerates to `q = N, r = 0`; with AVX2 it becomes `(B=2,q=1,r=1)`,
   `(B=4,q=1,r=1)`, `(B=8,q=1,r=1)` for scalar-like baseline demonstrations.
5. The IR never stores a non-power-of-two vector opcode. Only
   `VEC_BLOCK(width = B)` with `B in {1, 2, 4, 8, 16}` is an IR primitive;
   every other lane count is a deterministic composition of blocks plus tail.

## 4. ABI Hard Prohibition: `@export` / `resilient struct` By-Value (`E6002`)

Planned diagnostic **`E6002` (SIMD ABI Boundary)** forbids:

- exporting a `Simd[T, N]` **by value** across `@export`, `export "C"`, or
  `extern "C"` boundaries;
- passing or returning a `Simd[T, N]` by value through a `resilient struct`
  public ABI boundary (including VWT-copied handles).

Allowed alternatives are pointer/slice/`in`/`inout` passing, or an explicit
`frozen` wrapper whose layout is byte-stable. This complements the existing
stage-1 rule (`E4001`) that forbids passing or returning a `resilient struct`
by value across a C ABI boundary. `E6002` is **not yet implemented**; adding it
requires the same-batch `SPEC.md` diagnostic registry update in Wave 1/2.

## 5. Capability Disambiguation: `using (Avx2)` + `if @cpu_has(Avx2)`

Vector lowering is capability-gated, mirroring existing `using (Mem|Asm|Spawn)`
propagation:

- Any function that may lower `Simd[T, N]` using AVX2 instructions declares
  `using (Avx2)`. Callers propagate the capability transitively; omitted
  propagation is a compile-time error, not silent code generation.
- `if @cpu_has(Avx2) { fast() } else { fallback() }` is the explicit
  capability resolver:
  - Under a statically fixed target (`--cpu=avx2`/target feature), `@cpu_has`
    folds to a constant boolean in F-Core optimization, eliminating the dead
    branch.
  - Under a generic target, the condition lowers to a deterministic baseline
    CPUID/feature probe at function entry with the scalar tail path as the
    always-correct fallback. Naive unguarded execution of AVX2 instructions is
    forbidden.
- `using (Avx2)` is treated as a pure-compute capability for `@flatten`
  auditing only when all vector accesses are proven in-bounds and aligned or
  use recognized `memcpy_fixed` unaligned-safe operations; otherwise the
  existing `E6001` blockers apply.
- `c23-refinement` and `flatten-audit` witnesses must record the effective
  vector block width, alignment assumptions, and resolved capability branch so
  Lean-side validation remains mechanically checkable.

## 6. Three-Wave Landing Plan and `768 KiB` Binary Budget Impact

Policy reference: `docs/BINARY_SIZE_BUDGET.md` sets the stripped `fermix1`
cap at **768 KiB (786,432 bytes)**. The issue-tracked current baseline is
**694.36 KiB (~711,024 bytes)**, leaving about **73.64 KiB** of headroom (a
local GCC 13 measurement with the zero-speed-loss build flags measured
~698.21 KiB / 714,968 bytes, confirming the same order of magnitude).

Estimates below are engineering projections for added pure-Fermix source and
emitted code, to be re-measured with `scripts/verify-bootstrap.py` after each
wave; they are not promises of exact byte counts.

| Wave | Scope | Estimated stripped delta | Projected stripped size (low–high) | Headroom vs 768 KiB |
| --- | --- | --- | --- | --- |
| Baseline | Shipped v1 (`core_ir` + `lower_core` + `abi_ir` + TV v3) | — | 694.36 KiB | 73.64 KiB |
| Wave 1 | Four-table schema + verifier/dump + token-free layouts (`LAYOUT_OPAQUE_VWT`) + explicit Expr/Load/Store + globals; no language surface change | +18–24 KiB | 712.36–718.36 KiB | 49.64–55.64 KiB |
| Wave 2 | `Simd[T, N]` parser/checker constant-generic subset + pow2 block/scalar-tail lowering + TV schema extension + `E6002` registry/tests | +26–34 KiB | 738.36–752.36 KiB | 15.64–29.64 KiB |
| Wave 3 | `using (Avx2)` propagation + `if @cpu_has(Avx2)` resolution + C23 backend vector emission + Lean extraction hooks | +14–22 KiB | 752.36–774.36 KiB | -6.36–15.64 KiB |

Budget conclusion:

- The deterministic low path stays under `768 KiB` (~`752 KiB`), but the
  high-end cumulative estimate (`774.36 KiB`) can exceed the cap by ~`6 KiB`.
- Therefore Wave 2 must include a measured size checkpoint. If measured gated
  size plus the Wave 3 estimate exceeds `755 KiB`, request a maintainer budget
  bump per `docs/BINARY_SIZE_BUDGET.md` (candidate `832 KiB` or `1 MiB`)
  instead of code-golfing or sacrificing the flat-arena readability.

## 7. Verification Anchors and Acceptance Boundary

- Pre-flight runtime corpus: `tests/stress/26_control_flow_multibranch_bounds.fmx`
  through `tests/stress/35_export_c_abi_roundtrip.fmx`, including the
  non-power-of-two scalar golden baselines in fixture 31, compiled via Stage-1
  under ASan + UBSan.
- Offline schema checks: `tests/test_fcore_tv_schema_offline.py` covers
  `emit-core` and all `emit-tv --mode=*` schemas plus malformed-payload
  rejection; `tests/test_cli_contract_matrix.py` covers CLI/ABI contracts.
- Existing gates that must stay green: `scripts/verify-bootstrap.py`,
  `scripts/verify-abi-v1-rc.py`, `scripts/verify-governance.py`,
  `scripts/verify-stress.py`, and the full `tests/` unittest suite.

### Boundary vs. Promise

**Promise (shipped today):** F-Core v1 with 10 orthogonal primitives, flat
`fmx_ast_*` arenas, deterministic `emit-core`/`emit-tv` witnesses, ABI
`"FMX1"` resilient VWT/PWT headers, and the scalar stress/CLI test corpus.

**Boundary (later waves / not part of `#98a`):** Escaping `sink` closures and
structured `async` / `await` state machines (`#98b`) remain separate work.
The F-Core v2 four-table schema, `Simd[T, N]`, `E6002`, `using (Avx2)`, and
`@cpu_has(Avx2)` described above are shipped and contractually tested; later
language surfaces must not be documented as available until their
implementation, `SPEC.md` updates, and tests land together.
