# Fermix Core IR (`F-Core`) Design

**Single Source of Truth**: Implementation lives in `bootstrap/stage1/src/core_ir.fmx` (flat integer-handle arenas, ADR-10) and `bootstrap/stage1/src/lower_core.fmx` (surface desugaring, constant-folding & tautological `CORE_ASSERT` elimination pass, deterministic `core_ir_dump`, and `fermix emit-core` CLI).

## 1. Design Goals

`F-Core` is a minimal, orthogonal intermediate representation for the Stage-1 self-hosting Fermix compiler designed to serve as the **shared Semantic Single Source of Truth (SSOT)** for both the ISO C23 backend (`emit_c23`) and the Lean 4 formal verification backend (`emit_lean`):

- **Zero Breaking Change**: Coexists cleanly alongside existing Stage-1 passes and ABI v1.0.0-beta.1 (`"FMX1"`) snapshots without modifying the frozen Rust Stage-0 (`crates/`, `Cargo.toml`, `Cargo.lock`).
- **ADR-10 Flat Integer-Handle Arenas**: Stored entirely in append-only `fmx_ast_*` 4-word integer arenas (`nodes`, `extras`, `links`, `fns`), eliminating heap pointer graphs and lifetime annotations.
- **<= 10 Orthogonal Primitives**: Normalizes Fermix's rich surface syntax into **10** orthogonal node kinds, where **9 are 100% pure** and **1 explicitly bounds the Trusted Computing Base (TCB)**.
- **Optimization IS Proof**: Constant folding and tautological `CORE_ASSERT` elimination run once on `F-Core`, so a statically discharged assertion simultaneously eliminates the runtime trap in C23 and the redundant proof obligation in Lean 4.

## 2. The 10 Orthogonal Primitives

| # | Node Kind | Category | Semantics & Surface Sources | Pure? |
| --- | --- | --- | --- | --- |
| 1 | `CORE_LET` | Control Flow | Local binding (`let` immutable, `var` mutable, `sink` move) | Yes |
| 2 | `CORE_BRANCH` | Control Flow | Flattened binary conditional `(cond, then_head, else_head)` (`if`/`else`, `match` tag tests, `catch =>` error tests) | Yes |
| 3 | `CORE_BOUNDED_LOOP` | Control Flow | Loop with explicit iteration upper bound + optional invariant (`loop(max = N)`); plain `while` is the `max = unbounded` (`-1`) special case | Yes |
| 4 | `CORE_VALUE` | Memory & Resources | Pure value, identifier, expression span, or folded constant (`const_i64` / `const_bool`) | Yes |
| 5 | `CORE_INOUT` | Memory & Resources | Exclusive mutable borrow (`inout x`) or in-place mutation (`x = rhs`, `x += rhs`) | Yes |
| 6 | `CORE_DROP` | Memory & Resources | Explicit deterministic destruction point (desugared `defer` and automatic `Drop` unwound in strict LIFO order) | Yes |
| 7 | `CORE_ASSERT` | Errors & Contracts | Unified safety/contract assertion carrying `trap_code` (`contract`, `bounds`, `overflow`, `audit`) and proof status (`unknown`, `proven`, `violated`) | Yes |
| 8 | `CORE_TAGGED_RET` | Errors & Contracts | Tagged return value (`plain`, `ok`, `err`) receiving `! ErrorType` fallible returns and `fail` | Yes |
| 9 | `CORE_EFFECT_CALL` | Effects & TCB | Explicit TCB/effect boundary (`raw(Mem|Asm|FFI)`, `@asm`, `@print`, `parallel`, capability calls) carrying an effect bitmask | **TCB** |
| 10 | `CORE_BIND` | Control Flow | Explicit payload / error binder (`CORE_BIND[payload]`, `CORE_BIND[err]`) lowered from `match` arms and `catch =>` handlers | Yes |

## 3. Surface-to-Core Desugaring Rules

1. **Conditionals & Pattern Matching**:
   - `if cond { A } else { B }` -> `CORE_BRANCH(cond, A, B)`.
   - `match s { P1(v) => B1, P2 => B2 }` -> nested `CORE_BRANCH(tag_eq(s, P1), [CORE_BIND[payload] v = s; B1], CORE_BRANCH(tag_eq(s, P2), B2, -1))`.
2. **Loops**:
   - `loop(max = N) [invariant(I)] { B }` -> `CORE_BOUNDED_LOOP[max=N, inv=I](B)`.
   - `while C [invariant(I)] { B }` -> `CORE_BOUNDED_LOOP[max=unbounded, cond=C, inv=I](B)`.
3. **Deterministic Resource Cleanup (LIFO)**:
   - `defer stmt;` pushes a `CORE_DROP[defer]` entry onto the lexical cleanup stack; non-primitive owned locals register `CORE_DROP[auto]`.
   - At block exit and before every `return` / `fail`, active entries unwind in strict LIFO order as explicit `CORE_DROP` nodes.
4. **Contracts, Bounds & Overflow Assertions**:
   - Function `where [static] requires C` clauses lower to leading `CORE_ASSERT[contract]` nodes at function entry.
   - Indexing `arr[i]` lowers a guarding `CORE_ASSERT[bounds]` node prior to evaluation.
   - Checked arithmetic (`checked_add`, `checked_sub`, `checked_mul`) lowers a guarding `CORE_ASSERT[overflow]` node.
5. **Fallible Errors (`! ErrorType` + `catch =>`)**:
   - `fail e;` / `return err(e);` -> LIFO `CORE_DROP` + `CORE_TAGGED_RET[err](e)`.
   - `return v;` in a fallible function -> LIFO `CORE_DROP` + `CORE_TAGGED_RET[ok](v)`.
   - `let x = fallible() catch e => H;` -> `CORE_LET x = fallible()` followed by `CORE_BRANCH(is_err(x), [CORE_BIND[err] e = x; H], -1)`.
6. **Effect & TCB Boundary Isolation**:
   - `raw(Mem|Asm|FFI) { B }`, `@asm(...)`, `@print(...)`, and `parallel { B }` lower strictly into `CORE_EFFECT_CALL[mask]`.
   - All remaining 8 primitives are guaranteed side-effect free (`core_node_is_pure(tag) == true`).
7. **Top-Level `const` Calling `comptime fn` (Constant Evaluation Boundary)**:
   - Surface `const NAME: T = comptime_fn(args...);` lowers in `FcoreV2Module` to a `globals` entry initialized by a **folded literal/constant record** in `data_blob` (`const_i64` / `const_bool` / constant aggregate), **never** an unevaluated call node.
   - Compile-time evaluation runs in the middle-end with bounded step/recursion limits and must be pure (zero `CORE_EFFECT_CALL` / TCB effects).
   - **Fail-closed rule**: If a top-level `const` initializer cannot be folded to a target-independent constant expression during lowering, the middle-end MUST emit a compile-time diagnostic and reject compilation rather than forwarding a function call expression to ISO C23 or Lean 4.
8. **`subscript` Accessors & `yield inout` Projections**:
   - Surface `subscript[params] -> T { get { ... } set { ... } }` or `subscript[params] { yield inout place; }` lowers in `FcoreV2Module` to ordinary functions in `fn_sigs` returning a projected value (for reads) or an exclusive mutable projection/handle (`ParamMode::Inout` / `CORE_INOUT` target) for `yield inout`, with bounds assertions attached as `CORE_ASSERT[bounds]` before the projection.
   - At call sites, `let v = container[i];` lowers to a read-accessor call (`load` / value return), while `container[i] = rhs;` or `modify(inout container[i]);` lowers to the mutable projection (`CORE_INOUT` / setter call) with strict MVS exclusivity checks performed in `HirCfg`.
   - **Fail-closed rule**: The surface keywords `subscript`, `yield`, and `inout` MUST NOT leak as raw types, identifiers, or return tokens into `emit_c23` or `emit_lean` outputs.
9. **`with (name = expr)` & Named `using (name: Cap)` Bindings**:
   - Surface named capability requirements `fn f(...) using (log: Logger)` lower in `FcoreV2Module` `fn_sigs` / `params` to an explicit synthetic capability parameter carrying the resolved `type_id`, `ParamMode`, and capability bit in `eff_mask`.
   - Surface `with (log = logger) { body }` lowers to a lexical `CORE_LET` binding for `log` spanning `body` (with LIFO `CORE_DROP` if the bound capability handle owns resources) and passes that binding explicitly as the corresponding synthetic argument at every downstream callee requiring `using (log: Logger)`.
   - **Fail-closed rule**: Unlowered `with(...)` call-like forms or unbound named capability identifiers MUST be rejected in the middle-end before emission.

## 4. Constant Folding & Tautological `CORE_ASSERT` Elimination

`core_optimize_module(raw_mod, toks, src)` runs a functional IR-to-IR pass over immutable `fmx_ast_*` arenas:

- **Lexical Constant Propagation & Folding**: Evaluates integer (`+`, `-`, `*`, `/`, `%`, unary `-`, parens) and boolean/comparison (`<`, `<=`, `>`, `>=`, `==`, `!=`, `&&`, `||`, `!`) expressions using immutable `CORE_LET` bindings, rewriting `CORE_VALUE[expr]` into `CORE_VALUE[const_i64]` / `CORE_VALUE[const_bool]` and incrementing `folded_consts`.
- **Tautological `CORE_ASSERT` Elimination**: Evaluates each `CORE_ASSERT` condition in the current constant environment. If statically proven `true` (`CORE_PROOF_PROVEN`), the `CORE_ASSERT` node is **erased** from the optimized function body and `eliminated_asserts` is incremented.
- **Constant Branch Simplification**: Constant `CORE_BRANCH` conditions (`true` / `false`) collapse to the taken branch.
- **Strict TCB Preservation**: `CORE_EFFECT_CALL` boundaries are never removed, reordered, or hoisted across pure nodes.

## 5. Reserved Module-Level `abi_mode` Compatibility Slot

`CoreModule` reserves an explicit `abi_mode: i64` field (`CORE_ABI_STATIC = 0`, `CORE_ABI_RESILIENT = 1`, emitted as `abi_mode=static|resilient` in `core_ir_dump`):

- **`CORE_ABI_STATIC` (default)**: Standard `module foo;` compilation — static fixed layout and zero-cost monomorphization, where only explicit `resilient struct` declarations use `"FMX1"` Value Witness Tables (VWT).
- **`CORE_ABI_RESILIENT` (reserved)**: Forward-compatible slot for upcoming explicit resilient module headers (`export module pkg.path abi("1.0") resilient;`), where exported structs default to `"FMX1"` resilient ABI and only explicit `frozen struct` declarations lock layout.

## 6. Deterministic Dump & CLI Usage

```sh
# Emit optimized F-Core IR (with constant folding & tautological CORE_ASSERT elimination)
fermix emit-core path/to/input.fmx path/to/output.fcore

# Emit raw pre-optimization F-Core IR for pass diffing / golden comparison
fermix emit-core --no-opt path/to/input.fmx path/to/output.fcore
```

## 7. Progressive Migration Roadmap (C23 & Lean 4 Semantic SSOT)

1. **Phase 1 (Current PR — 0 Breaking Change)**: Land `core_ir.fmx`, `lower_core.fmx`, constant-folding + tautological `CORE_ASSERT` elimination, deterministic `core_ir_dump`, `emit-core` CLI, and unit/integration test suite without altering existing `emit_c23` / `emit_lean` output.
2. **Phase 2 (Shared Proof & Optimization Passes)**: Extend `lower_core.fmx` with interval/windowed BCE and MVS exclusivity checks operating directly on `CoreModule`, recording discharged `CORE_ASSERT` proofs once for both backends.
3. **Phase 3 (Dual Backend Cutover)**: Progressively route `emit_lean` proof-obligation generation and `emit_c23` statement lowering through `CoreModule`, achieving a single verified semantic lowering pipeline while keeping ABI v1.0.0-beta.1 (`"FMX1"`) snapshots byte-identical.

## 8. F-Core v1 Default vs. F-Core v2 Shipped Table (`#167`, `#171`–`#173`)

> **Status note:** F-Core v2 is **implemented / shipped** (`#167`, `#171`–`#173`)
> in the zero-Rust Stage-1 compiler and covered by `SPEC.md` and the test suite.
> F-Core v1 remains the default output for backward compatibility; pass
> `emit-core --version=2` for F-Core v2 witnesses. See
> [docs/specs/FCORE_V2_SIMD_DESIGN_DRAFT.md](specs/FCORE_V2_SIMD_DESIGN_DRAFT.md)
> for the schema details and [docs/BINARY_SIZE_BUDGET.md](BINARY_SIZE_BUDGET.md)
> for the current stripped core binary size budget (`<= 8 MiB`).

| Contract Area | F-Core v1 (Shipped, Default) | F-Core v2 (Shipped, `--version=2`) |
| --- | --- | --- |
| Storage model | Append-only 4-word `fmx_ast_*` arenas: `CoreModule.nodes`, `extras`, `links`, `fns`, plus `intervals`, `contracts`, `ghosts`, `matches`. | Four canonical flat arena tables: Types & Layouts, Function Signatures, explicit Expr/Load/Store, and Globals/Data blob, all indexed by dense 0-based IDs. |
| Type & layout representation | No typed layout table; opaque token spans and `CORE_ASSERT[bounds]` nodes; resilient layout lives in `AbiModule`/`"FMX1"` VWT contracts. | `types` + `layouts` tables with `O(1)` `layout_id` lookup and `LAYOUT_OPAQUE_VWT = -1` sentinel for resilient/VWT layouts. |
| Function signature model | `fns` entry `(name_pos, body_head, fn_extra(is_fallible, err_type_pos), eff_mask)`; parameter types remain token spans. | `fn_sigs` + contiguous `params` table with typed `ret_type_id`, `err_type_id`, `ParamMode`, ABI flags, and effect mask. |
| Memory operations & BCE | Reads/writes are embedded inside opaque `CORE_VALUE expr` spans; BCE/interval proofs recorded as separate `intervals` records keyed by source tokens. | First-class `exprs`, `loads`, and `stores` tables with typed offset expressions and direct `proof_id` references to proven BCE/interval records. |
| Globals & constant data | No dedicated globals table; module `const`/`static` facts are recovered from tokens during emission. | `globals` table plus flat `data_blob` byte arena covering zero/const/bytes/VWT/PWT initializers. |
| Generic surface & vectors | Function/struct generics monomorphized from token templates; no vector type or constant generic parameters. | Minimal positive-integer constant-generic `Simd[T, N]` (`1 <= N <= 64`, zero type-level arithmetic) lowered to power-of-two blocks plus scalar tails. |
| ABI boundary rules | Passing/returning a `resilient struct` by value across C ABI is rejected (`E4001`); `@flatten` + ABI-erased resilient generics is rejected (`E6001`). | Enforces `E6002` prohibiting by-value export of `Simd[T, N]` across `@export` / `"C"` / `resilient struct` boundaries. |
| Capability / CPU dispatch | Capability effects are `Mem`, `Asm`, `FFI`, `IO`, `Alloc`, `Spawn` declared via `using (...)` and tracked in `eff_mask`. | Enforces `using (Avx2)` propagation and `if @cpu_has(Avx2)` resolution with always-correct scalar fallback. |
| Translation-validation witnesses | `fmx-tv-v3` modes `cfg`, `core-ir`, `c23-refinement`, `flatten-audit`; deterministic JSON, schema-locked offline tests. | Extended v3/new schema revision recording type/layout IDs, vector block widths, tail splits, and resolved CPU capability branches. |
| Implementation status | **Delivered** (v1 primitives, optimizer, dump, `emit-core`, TV v3; default output). | **Delivered / shipped (`#167`, `#171`–`#173`)** — covered by `SPEC.md` and tests via `emit-core --version=2`; governed by the current `<= 8 MiB` (`8,388,608` bytes) stripped core binary budget in `docs/BINARY_SIZE_BUDGET.md` (v4). |

## 9. Two-Tier Core IR Contract: `FcoreV2Module` -> `HirCfg` ([ADR-15](DECISIONS.md#adr-15), `#366`, `#121`)

Fermix ratifies an explicit **two-tier Core IR contract** separating structured semantic representation from flow-sensitive control-flow/dataflow representation:

| Dimension | Tier 1 — Structured `FcoreV2Module` | Tier 2 — Flow-Sensitive SSA/CFG `HirCfg` |
| --- | --- | --- |
| Primary module | `bootstrap/stage1/src/fcore_v2.fmx` | `bootstrap/stage1/src/hir_cfg.fmx` |
| Role | Canonical mid-end Semantic Single Source of Truth (SSOT) | Canonical control-flow and dataflow IR |
| Representation & handles | Four flat arena tables (`types`/`layouts`, `fn_sigs`/`params`, `exprs`/`loads`/`stores`, `globals`/`data_blob`), converging from dense 0-based `i64` IDs to compile-time strongly-typed newtype handles (`TypeId`, `FnId`, `ExprId`, `DeclId`, `SymId`, etc., `#395`) | Basic blocks (`CfgBlock`), directed edges, explicit terminators, lexical symbol tables, and SSA/dataflow fixpoint lattices lowered strictly from `FcoreV2Module` |
| Primary consumers | Readable ISO C23 emission (`bootstrap/stage1/src/emit_c23.fmx`) and Lean 4 formal proof export (`bootstrap/stage1/src/emit_lean.fmx`) | Deep flow-sensitive static analysis (alias/`inout`, `sink` move, `Drop`, `UninitBuf`, escape, `Send`/`Spawn`) and `backends/native/` optimization & register allocation (`#121`) |
| Tracking issues | `#366`, `#395` | `#366`, `#121` |

### Non-Bypass Invariant

New static analysis or backend passes **MUST NOT** bypass `FcoreV2Module` to independently re-scan raw token streams or introduce duplicate CFG representations. All control-flow/dataflow consumers must enter through the single canonical `FcoreV2Module -> HirCfg` lowering seam.

### Staged Migration Plan & Current Enforcement Status (`#447`, `origin/main` @ `d774441`)

1. **Step 1 (`FcoreV2Module -> HirCfg` lowering seam) — Converged (`ADR-15` implemented)**: Locked the single canonical lowering seam from `FcoreV2Module` into `HirCfg` (`bootstrap/stage1/src/fcore_v2.fmx`, `bootstrap/stage1/src/hir_cfg.fmx`), eliminating ad-hoc token-stream re-scanning during CFG construction.
2. **Step 2 (`checker.fmx` convergence) — Converged (`ADR-15` implemented)**: Migrated alias, move, and escape checking passes in `bootstrap/stage1/src/checker.fmx` onto `FcoreV2Module` + `HirCfg`.
3. **Step 3 (`backends/native/` convergence) — Converged (`ADR-15` implemented)**: Formalized and enforced the single canonical `FcoreV2Module -> HirCfg -> backends/native/` lowering boundary via `lower_fcore_v2_via_hir_cfg` and `native_ir_validate_header_contract` in `backends/native/native_core.fmx`, consumed by both `backends/native/fermix_native.fmx` and `backends/native/fcore_to_x86_64.fmx` with fail-closed schema version and non-bypass guards (`#121`).
4. **Step 4 (`emit_c23*.fmx` & `emit_lean.fmx` `toks` elimination) — Ratchet-Tracked (`#447`, Pending)**: While `emit_c23.fmx` and `emit_c23_types.fmx` already consume `FcoreV2Module` auxiliary tables, both the C23 and Lean 4 emitters still scan raw `toks` streams directly. `tests/test_ir_non_bypass_ratchet.py` enforces a monotonically non-increasing `\btoks\b` ceiling across the five primary emitter files until all counts reach `0`:

| Emitter File | Current `\btoks\b` Ceiling | `FcoreV2` Refs | `CoreModule` (v1) Refs | Status |
| --- | ---: | ---: | ---: | --- |
| `bootstrap/stage1/src/emit_c23.fmx` | `206` | `12` | `0` | Ratchet-locked |
| `bootstrap/stage1/src/emit_c23_stmt.fmx` | `791` | `0` | `0` | Ratchet-locked |
| `bootstrap/stage1/src/emit_c23_types.fmx` | `491` | `5` | `0` | Ratchet-locked |
| `bootstrap/stage1/src/emit_c23_bounds.fmx` | `440` | `0` | `0` | Ratchet-locked |
| `bootstrap/stage1/src/emit_lean.fmx` | `583` | `1` | `0` | Ratchet-locked (v2-migrated) |
| **Total** | **`2,511`** | **`18`** | **`0`** | **Target: `0` raw `toks`** |

5. **Step 5 (F-Core v1 retirement) — Inventoried & Ratchet-Locked (`#447`, In Progress)**:
   - F-Core v1 consists of `core_ir.fmx` plus 5 `lower_core*.fmx` files (`lower_core.fmx`, `lower_core_closures.fmx`, `lower_core_const.fmx`, `lower_core_facts.fmx`, `lower_core_intervals.fmx`).
   - Across `bootstrap/stage1/src/` (excluding the 6 v1 files themselves), **19** `.fmx` modules currently reference `core_ir` / `lower_core` (down from **21** after Wave 2A migrated `emit_lean.fmx` to `FcoreV2Module` and pruned unused v1 imports from `checker_caps.fmx`):
     - **Active `CoreModule` / lowering callers (4)**: `checker.fmx` (`core_lower_module`), `cli.fmx` (`core_lower_module`, `core_optimize_module`, `core_ir_dump`), `emit_tv.fmx` (`core_lower_module`), and `fcore_v2.fmx` (`core_lower_module`, `core_optimize_module`, `core_ir_dump`).
     - **Import-only / helper callers (15)**: `checker_effects.fmx`, `checker_lowlevel.fmx`, `checker_syntax.fmx`, `checker_types.fmx`, `emit_c23.fmx`, `emit_c23_bounds.fmx` (3 `lower_core` refs), `emit_c23_stmt.fmx`, `emit_c23_types.fmx`, `emit_expr.fmx`, `emit_expr_calls.fmx`, `emit_expr_contracts.fmx`, `emit_expr_infer.fmx`, `emit_expr_types.fmx`, `flatten_audit.fmx`, `hir_cfg.fmx`.
   - **Retirement sequence**: (i) ~~migrate `emit_lean.fmx` interval/contract reads from `CoreModule` to `FcoreV2Module`~~ (done, Wave 2A); (ii) migrate `checker.fmx`, `emit_tv.fmx`, and `fcore_v2.fmx` wrappers; (iii) switch default `emit-core` in `cli.fmx` to F-Core v2; (iv) prune the remaining 15 import-only/helper references and delete `core_ir.fmx` + `lower_core*.fmx`.
