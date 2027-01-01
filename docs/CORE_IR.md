# Fermix Core IR (`F-Core`) Design

> **Note / 说明** *(last synced at commit `b3bff7a` / 最后同步基线：`b3bff7a`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

**Single Source of Truth**: Canonical single-track Core IR lives in `bootstrap/stage1/src/fcore_v2.fmx` (`FcoreV2Module`), `bootstrap/stage1/src/fcore_v2_stmt.fmx` (`Fc2StmtArena`), and `bootstrap/stage1/src/hir_cfg.fmx` (`HirCfg`), backed by v1-free shared IR helper modules (`ir_defs.fmx`, `ir_const.fmx`, `ir_closures.fmx`, `ir_facts.fmx`, `ir_intervals.fmx`). Legacy F-Core v1 (`core_ir.fmx`, `lower_core*.fmx`) has been **completely retired and deleted** under `#447`.

## 1. Design Goals

`F-Core` is the intermediate representation for the Stage-1 self-hosting Fermix compiler designed to serve as the **shared Semantic Single Source of Truth (SSOT)** for the ISO C23 backend (`emit_c23`, `emit_c23_ir`), the Lean 4 formal verification backend (`emit_lean`), and the native backend (`backends/native/`). While historical F-Core v1 aimed for `<= 10` orthogonal primitives, the live Stage-1 IR (`FcoreV2Module` + `Fc2StmtArena`) is explicitly a **Typed HIR** layer that preserves source-level constructs; a lower-level orthogonal target IR remains a Phase 2 roadmap item (`#1227`).

- **Zero Breaking Change**: Coexists cleanly alongside existing Stage-1 passes and ABI v1.0.0 (`"FMX1"`) snapshots without modifying the archived Rust Stage-0 (`fermix-lang/fermix-stage0-archive`).
- **ADR-10 Flat Integer-Handle Arenas**: Stored entirely in append-only `fmx_ast_*` 4-word integer arenas and `fmx_str_*` byte blobs (`types`/`type_flags`, `layouts`/`field_layouts`, `fn_sigs`/`fn_sig_aux`/`fn_params`/`fn_spans`, `exprs`/`expr_aux`, `loads`/`load_aux`, `stores`/`store_aux`, `globals`/`global_aux`/`data_blob`, `decls`, `matches`, `intervals`/`interval_extras`/`interval_fns`, `contracts`), eliminating heap pointer graphs and lifetime annotations.
- **Typed HIR Layer (`FcoreV2Module`) & Typed Handle Newtypes (`#552`)**: Normalizes Fermix's surface syntax into a flat **Typed HIR** (not a `<=10`-primitive low-level IR) in `bootstrap/stage1/src/fcore_v2.fmx` with **31** `FC2_EXPR_*` expression kinds (`1..=31`), **8** `FC2_TY_*` type kinds (`0..=7`, plus **5** `FC2_TY_FLAG_*` flags), **8** `FC2_PAT_*` pattern kinds (`1..=8`, plus **2** `FC2_PAT_FLAG_*` flags), and **26** `FC2_STMT_*` structured statement kinds (`1..=26`, plus `FC2_STMT_NONE = 0`) in `fcore_v2_stmt.fmx`. Nine zero-cost newtype wrappers (`TypeId`, `LayoutId`, `FnId`, `GlobalId`, `ExprId`, `LoadId`, `StoreId`, `DeclId`, `SymId`) carry a single `idx: i64` field and are enforced on Table 1/Table 3 builder APIs and `FcoreV2Module.default_i64_tid` / `default_bool_tid`. **Current reality**: Phase-1 semantic `type` aliases in `ir_defs.fmx` (`IrTableHandle`, `IrByteArena`, `IrCount`, `IrBitmask`, `TokIdx`, `Fc2NodeId`, `Fc2TypeId`, `Fc2DeclId`, `Fc2ExprId`, `Fc2SpanIdx`, `AbiTypeId`, `AbiFieldId`, `AbiFnId`, `AbiParamId`, `AbiStructId`, `AbiEnumId`, `AbiVariantId`) replace all **120** raw `i64` fields on `FcoreV2Module` (**0** raw `i64` fields remaining across its **127** fields: `70` `IrTableHandle`, `1` `IrByteArena`, `48` `IrCount`, `1` `IrBitmask`, `2` `TypeId`, `3` `bool`, `1` `Fc2Body`, `1` `Fc2StmtArena`) as well as arena/ID/span/count/flag fields on `Fc2Body`, `AbiModule`, `Fc2*View`, and `Abi*View`; promoting these zero-cost C23 `typedef` aliases to distinct nominal newtype structs is tracked under `#552`.
- **Optimization IS Proof**: Constant folding and tautological `CORE_ASSERT` elimination run once on the `F-Core` body lowering (`Fc2Body`), so a statically discharged assertion simultaneously eliminates the runtime trap in C23 and the redundant proof obligation in Lean 4.

## 1.1 Current 31-Variant `FC2_EXPR_*` Typed HIR (`FcoreV2Module`)

Table 3 of `FcoreV2Module` stores typed expressions in `exprs[eid] = (op, type_id, lhs_id, rhs_or_count)` and `expr_aux[eid] = (aux, flags, fn_idx, 0)`, paired with explicit `loads` and `stores` tables carrying BCE proof references (`proof_id`) and memory flags (`FC2_MEM_CHECKED`, `FC2_MEM_ELIDED_EXACT`, `FC2_MEM_VOLATILE`, `FC2_MEM_UNALIGNED_OK`, `FC2_MEM_OVERLAP_SAFE`). All **31** `FC2_EXPR_*` node kinds (`1..=31`, verified against `bootstrap/stage1/src/fcore_v2.fmx`) are:

| Category | Constant | ID | `lhs` / `rhs` / `aux` Encoding |
| --- | --- | ---: | --- |
| Literals & Identity | `FC2_EXPR_CONST_INT` | `1` | `aux` = integer value |
| Literals & Identity | `FC2_EXPR_CONST_BOOL` | `2` | `aux` = `0` / `1` |
| Literals & Identity | `FC2_EXPR_IDENT` | `3` | `aux` = identifier token position |
| Literals & Identity | `FC2_EXPR_CONST_STR` | `10` | `aux` = string token position |
| Literals & Identity | `FC2_EXPR_CONST_FLOAT` | `11` | `aux` = float token position |
| Literals & Identity | `FC2_EXPR_CONST_CHAR` | `12` | `aux` = char code point |
| Scalar & Bitwise Ops | `FC2_EXPR_UNOP` | `4` | `lhs` = `ExprId`, `aux` = operator token kind |
| Scalar & Bitwise Ops | `FC2_EXPR_BINOP` | `5` | `lhs` = `ExprId`, `rhs` = `ExprId`, `aux` = operator token kind |
| Scalar & Bitwise Ops | `FC2_EXPR_CAST` | `16` | `lhs` = `ExprId`, `aux` = target type token position |
| Calls, Memory & Vectors | `FC2_EXPR_CALL` | `6` | `lhs` = first arg `ExprId` (or `-1`), `rhs` = `argc`, `aux` = callee token position |
| Calls, Memory & Vectors | `FC2_EXPR_LOAD_REF` | `7` | `aux` = `LoadId` into `loads` table |
| Calls, Memory & Vectors | `FC2_EXPR_CPU_HAS` | `8` | `aux` = capability token position (target-specialized, e.g. `Avx2`; decoupled under `#639` to target specialization only) |
| Calls, Memory & Vectors | `FC2_EXPR_SIMD_CTOR` | `9` | `aux` = lane count (`1 <= N <= 64` for target-specialized `Simd[T, N]`; canonical portable model is VLA under `#639`) |
| Calls, Memory & Vectors | `FC2_EXPR_FIELD` | `13` | `lhs` = `ExprId`, `aux` = field token position |
| Calls, Memory & Vectors | `FC2_EXPR_INDEX` | `14` | `lhs` = base `ExprId`, `rhs` = index `ExprId` |
| Calls, Memory & Vectors | `FC2_EXPR_SLICE` | `15` | `lhs` = base `ExprId`, `rhs` = `lo` `ExprId` (or `-1`), `aux` = `hi` `ExprId` (or `-1`) |
| Calls, Memory & Vectors | `FC2_EXPR_METHOD_CALL` | `23` | `lhs` = receiver `ExprId`, `rhs` = `argc`, `aux` = method token position |
| Calls, Memory & Vectors | `FC2_EXPR_VSETVL` | `26` | `lhs` = `rem` `ExprId` (defaults to `FC2_EXPR_CONST_INT(0)` when omitted), `rhs` = `-1`, `aux` = `vsetvl` token position |
| Calls, Memory & Vectors | `FC2_EXPR_AT_INTRINSIC` | `28` | `lhs` = `expr_args` start index (wrapped as `ExprId`), `rhs` = `argc`, `aux` = intrinsic name token position (`fc2_expr_at_intrinsic_kind`) |
| Aggregates | `FC2_EXPR_STRUCT_LIT` | `17` | `lhs` = first field value `ExprId` (or `-1`), `rhs` = `field_count`, `aux` = struct token position |
| Aggregates | `FC2_EXPR_ARRAY_LIT` | `18` | `lhs` = first element `ExprId` (or `-1`), `rhs` = `elem_count` |
| Aggregates | `FC2_EXPR_STRUCT_UPDATE` | `27` | Reserved P2 opcode in verifier range (`1..=31`); no live parser/emitter push site yet |
| Aggregates | `FC2_EXPR_RANGE` | `30` | `lhs` = `lo` `ExprId`, `rhs` = `hi` `ExprId`, `aux` = `is_inclusive` (`0`/`1`) |
| Aggregates | `FC2_EXPR_TUPLE` | `31` | Reserved P2 opcode in verifier range (`1..=31`); no live parser/emitter push site yet |
| Control, Errors & Async | `FC2_EXPR_IF_EXPR` | `19` | `lhs` = cond `ExprId`, `rhs` = then `ExprId` (or `-1`), `aux` = else `ExprId` (or `-1`) |
| Control, Errors & Async | `FC2_EXPR_MATCH_EXPR` | `20` | `lhs` = scrutinee `ExprId`, `rhs` = `arm_count`, `aux` = `match` token position |
| Control, Errors & Async | `FC2_EXPR_TRY` | `21` | `lhs` = fallible `ExprId` |
| Control, Errors & Async | `FC2_EXPR_CATCH` | `22` | `lhs` = fallible `ExprId`, `rhs` = handler `ExprId` (or `-1`), `aux` = error binder token position (or `-1`) |
| Control, Errors & Async | `FC2_EXPR_CLOSURE` | `24` | `lhs` = body `ExprId` (or `-1`), `rhs` = `param_count`, `aux` = `|` token position |
| Control, Errors & Async | `FC2_EXPR_AWAIT` | `25` | `lhs` = future `ExprId` |
| Control, Errors & Async | `FC2_EXPR_ORELSE` | `29` | `lhs` = fallible/optional `ExprId`, `rhs` = fallback `ExprId`, `aux` = `orelse` token position |

*(Note: `fcore_v2.fmx` also defines `FC2_EXPR_FLAG_AT_MATCHES = 1` as an expression flag constant, not an opcode.)*

**Typed-handle discipline (`#552`)**: `FC2_EXPR_CALL`, `FC2_EXPR_METHOD_CALL`, `FC2_EXPR_STRUCT_LIT`, `FC2_EXPR_ARRAY_LIT`, `FC2_EXPR_MATCH_EXPR`, `FC2_EXPR_CLOSURE`, and `FC2_EXPR_AT_INTRINSIC` store a count (not an `ExprId`) in `rhs`; accordingly `fc2_push_expr` types `tid: TypeId` and `lhs: ExprId` while leaving `rhs: i64` explicitly documented as `ExprId` index or payload count depending on `op`. `fc2_push_load`, `fc2_push_store`, `fc2_push_layout`, `fc2_push_type` use typed handle parameters/returns (`TypeId`, `LayoutId`, `ExprId`, `LoadId`, `StoreId`), and Phase-1 semantic `type` aliases (`ir_defs.fmx`) replace all **120** raw `i64` arena/counter/bitmask fields on `FcoreV2Module` (**0** raw `i64` remaining across its **127** fields). Further handle tightening (splitting count vs `ExprId` payloads and promoting `type` aliases to nominal newtype structs) is tracked under `#552`.

- **Companion Arena Counts (Live from Source)**:
  - **`fcore_v2.fmx`**: **8** `FC2_TY_*` type kinds (`0..=7`: `PRIM`, `ARRAY`, `SLICE`, `PTR`, `ENUM`, `STRUCT`, `VECTOR`, `VLA`) + **5** `FC2_TY_FLAG_*` flags; **8** `FC2_PAT_*` pattern kinds (`1..=8`: `WILD`, `BIND`, `LIT`, `VARIANT`, `STRUCT`, `OR`, `RANGE`, `PAYLOAD`) + **2** `FC2_PAT_FLAG_*` flags.
  - **`fcore_v2_stmt.fmx` (`Fc2StmtArena`)**: **26** `FC2_STMT_*` statement kinds (`FC2_STMT_KIND_MIN = 1` .. `FC2_STMT_KIND_MAX = 26`, plus `FC2_STMT_NONE = 0` and `FC2_STMT_MAX_EMIT_DEPTH = 64`), covering base slice `1..=10` (`LET`, `ASSIGN`, `IF`, `WHILE`, `RETURN`, `BREAK`, `CONTINUE`, `DEFER`, `EXPR`, `BLOCK`) and extended v2 slice `11..=26` (`FOR_RANGE`, `MATCH_STMT`, `LOOP_LABELED`, `ASSIGN_OP`, `ASSERT`, `UNSAFE_SCOPED`, `COMPTIME_BLOCK`, `LET_TUPLE`, `ERASED`, `INOUT_BIND`, `LET_STRUCT`, `COMPTIME_IF`, `COMPTIME_FOR`, `ASM`, `CONST_LOCAL`, `RAW_BLOCK`), with typed handles `StmtId`, `BlockId`, `StmtSymId`, `StmtExprRef`, `StmtTypeRef`.
  - **`hir_cfg.fmx` (`HirCfg`)**: Uses `HIR_TY_*` (**12** kinds, `0..=11`), `HIR_SYM_*` (**7** flags), `HIR_STMT_*` (**7** kinds, `1..=7`), `CFG_TERM_*` (**7** kinds, `1..=7`), `CFG_EDGE_*` (**7** kinds, `1..=7`), and handle newtypes `HirBlockId`, `HirSymId`, `HirStmtId` (no `HIR_CFG_*`-prefixed constants exist).
- **Pure vs ANF Scalar Subsets**: `fc2_expr_is_pure_scalar` restricts direct emission to the formally grounded side-effect-free fragment matching `FermixFormal.FCoreV2.Expr`. `fc2_expr_is_anf_scalar` extends it with trapping (`/`, `%`, `<<`, `>>`) and short-circuit (`&&`, `||`) ops under explicit ANF sequencing (`fc2_collect_fn_anf_seq`).
- **Typed Expression & Statement Lowering Helpers**: `emit_c23_ir.fmx` lowers fixed-width signed/unsigned/float scalar Table 3 expressions directly to UB-free ISO C23; `fcore_v2_stmt.fmx` (`Fc2StmtArena`) provides a zero-token-stream structured statement IR with its own typed handles (`StmtId`, `BlockId`, `StmtSymId`, `StmtExprRef`, `StmtTypeRef`).

## 2. Historical F-Core v1: The 10 Orthogonal Primitives (Retired under `#447`)

> **Retired history**: F-Core v1 (`core_ir.fmx`, `lower_core*.fmx`) has been deleted under `#447`. The canonical single-track IR is `FcoreV2Module` (`bootstrap/stage1/src/fcore_v2.fmx`), which currently defines **31** `FC2_EXPR_*` Typed HIR expression node kinds (`1..=31`) paired with **26** `FC2_STMT_*` statement kinds in `fcore_v2_stmt.fmx` (not the historical `<=10`-primitive F-Core v1 surface). Downstream low-level lowering proceeds via `HirCfg`, `emit_c23_ir`, and `backends/native/`, with the orthogonal lower-level target IR deferred to the Phase 2 roadmap (`#1227`).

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
   - `let x = fallible() catch e => H;` -> `CORE_LET x = fallible()` followed by `CORE_BRANCH(!x.is_ok, [CORE_BIND[err] e = x.u.err; H], -1)` (matching the `uint8_t is_ok` tagged-union layout in `SPEC.md` and `docs/abi.md`, where `is_ok == 0` denotes the error arm; retired F-Core v1 error-predicate helper syntax is purged).
6. **Effect & TCB Boundary Isolation**:
   - `raw(Mem|Asm|FFI) { B }`, `@asm(...)`, `@print(...)`, and `parallel { B }` lower strictly into `CORE_EFFECT_CALL[mask]`.
   - All remaining 9 primitives are guaranteed side-effect free (`core_node_is_pure(tag) == true`).
7. **Top-Level `const` Calling `comptime fn` (Constant Evaluation Boundary, `#446` / `#447`)**:
   - Surface `const NAME: T = comptime_fn(args...);` lowers in `FcoreV2Module` to a `globals` entry initialized by a **folded literal/constant record** in `data_blob` (`const_i64` / `const_bool` / constant aggregate), **never** an unevaluated call node.
   - Compile-time evaluation runs in the middle-end via `core_eval_module_const_int` / `core_eval_const_*` (`bootstrap/stage1/src/ir_const.fmx`) with pure evaluation rules (zero `CORE_EFFECT_CALL` / TCB effects) and bounded fuel enforced by `check_comptime_fuel` (`bootstrap/stage1/src/checker_effects.fmx`, configurable via `--comptime-fuel=<N>`, default `1000000` in `cli.fmx`).
   - **Fail-closed rule**: If a top-level `const` initializer is non-constant or exceeds the comptime evaluation fuel limit during lowering, the middle-end MUST emit a compile-time diagnostic (`emit_comptime_fuel_diag` for fuel exhaustion) and reject compilation rather than forwarding a function call expression to ISO C23 or Lean 4.
8. **`subscript` Accessors & `yield inout` Projections (`#446` / `#447`)**:
   - Surface `subscript name(params...) -> [inout] T { yield ...; }` (e.g., `subscript elem(q: Quad, idx: i64) -> i64 where requires(idx >= 0) { yield q.a; }`) lowers in `FcoreV2Module` to ordinary functions in `fn_sigs` returning a projected value (for reads) or an exclusive mutable projection/handle (`ParamMode::Inout` / `CORE_INOUT` target) for `yield inout`, with bounds assertions attached as `CORE_ASSERT[bounds]` before the projection.
   - At call sites, `let v = container[i];` lowers to a read-accessor call (`load` / value return), while `container[i] = rhs;` or `modify(inout container[i]);` lowers to the mutable projection (`CORE_INOUT` / setter call) with strict MVS borrow, alias, and exclusivity checks performed in `HirCfg` (`bootstrap/stage1/src/hir_cfg.fmx`).
   - **Fail-closed rule**: The surface keywords `subscript`, `yield`, and `inout` MUST NOT leak as raw types, identifiers, or return tokens into `emit_c23` or `emit_lean` outputs.
9. **`with (name = expr)` & Named `using (name: Cap)` Bindings (`#446` / `#447`)**:
   - Surface named capability requirements `fn f(...) using (log: Logger)` and effect requirements `using (Mem|Asm|FFI|IO|Alloc|Spawn|Simd)` (canonical bit `CORE_EFF_SIMD = 64` in `ir_defs.fmx`, decoupled from x86-specific `Avx2` under `#639` / [ADR-16](DECISIONS.md#adr-16); `Avx2` is accepted only as a compatibility alias mapping to `CORE_EFF_SIMD`) lower in `FcoreV2Module` `fn_sigs` / `params` to an explicit synthetic capability parameter carrying the resolved `type_id`, `ParamMode`, and capability bit in `eff_mask` (parsed by `fc2_parse_using_mask`).
   - Surface `with (log = logger) { body }` lowers to a lexical `CORE_LET` binding for `log` spanning `body` (with LIFO `CORE_DROP` if the bound capability handle owns resources), propagates the scoped capability effect mask across `body`, and passes that binding explicitly as the corresponding synthetic argument at every downstream callee requiring `using (log: Logger)`.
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

1. **Phase 1 (Completed — Historical, later retired under `#447`)**: Originally landed `core_ir.fmx`, `lower_core.fmx`, constant-folding + tautological `CORE_ASSERT` elimination, deterministic `core_ir_dump`, `emit-core` CLI, and unit/integration test suite without altering existing `emit_c23` / `emit_lean` output.
2. **Phase 2 (Shared Proof & Optimization Passes)**: Extend `lower_core.fmx` with interval/windowed BCE and MVS exclusivity checks operating directly on `CoreModule`, recording discharged `CORE_ASSERT` proofs once for both backends.
3. **Phase 3 (Dual Backend Cutover)**: Progressively route `emit_lean` proof-obligation generation and `emit_c23` statement lowering through `CoreModule`, achieving a single verified semantic lowering pipeline while keeping ABI v1.0.0 (`"FMX1"`) snapshots byte-identical.

## 8. F-Core v1 -> F-Core v2 Single-Track Transition (`#167`, `#171`–`#173`, `#447`)

> **Status note:** F-Core v2 (`FcoreV2Module -> HirCfg`) is the **canonical
> single-track Core IR** in the zero-Rust Stage-1 compiler and is covered by
> `SPEC.md` and the test suite (use `fermix emit-fcore-v2` or
> `emit-core --version=2` for F-Core v2 witnesses). Shared pure helpers have
> been extracted into five v1-free modules under `bootstrap/stage1/src/`:
> `ir_defs.fmx`, `ir_const.fmx`, `ir_closures.fmx`, `ir_facts.fmx`, and
> `ir_intervals.fmx` (`#473`, `#475`, `#480`). Legacy F-Core v1
> (`core_ir.fmx`, `lower_core*.fmx`) has been **completely retired and deleted
> under `#447`**.
> See [docs/specs/FCORE_V2_SIMD_DESIGN_DRAFT.md](specs/FCORE_V2_SIMD_DESIGN_DRAFT.md)
> for schema details and [docs/BINARY_SIZE_BUDGET.md](BINARY_SIZE_BUDGET.md)
> for the current stripped core binary size budget (`<= 8 MiB`).

| Contract Area | F-Core v1 (Retired & Deleted under `#447`) | F-Core v2 (Canonical Single-Track, `FcoreV2Module -> HirCfg`) |
| --- | --- | --- |
| Storage model | Append-only 4-word `fmx_ast_*` arenas: `CoreModule.nodes`, `extras`, `links`, `fns`, plus `intervals`, `contracts`, `ghosts`, `matches`. | Four canonical flat arena tables: Types & Layouts, Function Signatures, explicit Expr/Load/Store, and Globals/Data blob, all indexed by dense 0-based IDs. |
| Type & layout representation | No typed layout table; opaque token spans and `CORE_ASSERT[bounds]` nodes; resilient layout lives in `AbiModule`/`"FMX1"` VWT contracts. | `types` + `layouts` tables with `O(1)` `layout_id` lookup and `LAYOUT_OPAQUE_VWT = -1` sentinel for resilient/VWT layouts. |
| Function signature model | `fns` entry `(name_pos, body_head, fn_extra(is_fallible, err_type_pos), eff_mask)`; parameter types remain token spans. | `fn_sigs` + contiguous `params` table with typed `ret_type_id`, `err_type_id`, `ParamMode`, ABI flags, and effect mask. |
| Memory operations & BCE | Reads/writes are embedded inside opaque `CORE_VALUE expr` spans; BCE/interval proofs recorded as separate `intervals` records keyed by source tokens. | First-class `exprs`, `loads`, and `stores` tables with typed offset expressions and direct `proof_id` references to proven BCE/interval records. |
| Globals & constant data | No dedicated globals table; module `const`/`static` facts are recovered from tokens during emission. | `globals` table plus flat `data_blob` byte arena covering zero/const/bytes/VWT/PWT initializers. |
| Generic surface & vectors | Function/struct generics monomorphized from token templates; no vector type or constant generic parameters. | Canonical portable abstraction is **VLA SIMD** with explicit `vsetvl(rem)` slice binding (`#639`, [ADR-16](DECISIONS.md#adr-16)); minimal constant-generic `Simd[T, N]` (`1 <= N <= 64`, zero type-level arithmetic) is target-specialized and superseded as the portable pre-1.0 surface model. |
| ABI boundary rules | Passing/returning a `resilient struct` by value across C ABI is rejected (`E4001`); `@flatten` + ABI-erased resilient generics is rejected (`E6001`). | Extends `E6002` prohibiting sizeless VLA vectors and fixed-width `Simd[T, N]` in `struct` fields, `sizeof`/layout queries, and across `export "C"` / `"FMX1"` / `resilient struct` boundaries. |
| Capability / CPU dispatch | Capability effects are `Mem`, `Asm`, `FFI`, `IO`, `Alloc`, `Spawn` declared via `using (...)` and tracked in `eff_mask`. | Capability lattice is decoupled from x86-specific `Avx2` to architecture-agnostic `Simd` (`CORE_EFF_SIMD = 64` in `ir_defs.fmx`, `#639`; `CORE_EFF_AVX2 = 64` remains only as a legacy alias); retains `if @cpu_has(...)` strictly for target microarchitecture specialization with always-correct scalar fallback. |
| Translation-validation witnesses | `fmx-tv-v3` modes `cfg`, `core-ir`, `c23-refinement`, `flatten-audit`; deterministic JSON, schema-locked offline tests. | Extended v3/new schema revision recording type/layout IDs, vector block widths, tail splits, and resolved CPU capability branches. |
| Shared IR helpers | All `lower_core*.fmx` compatibility shims deleted (`#447`). | Backed solely by v1-free `ir_defs.fmx`, `ir_const.fmx`, `ir_closures.fmx`, `ir_facts.fmx`, and `ir_intervals.fmx` (`#473`, `#475`, `#480`). |
| Implementation status | **Retired & deleted (`#447`)** — `0` files, `0` non-v1 callers (`ALLOWED_FCORE_V1_CALLERS = {}`), anti-resurrection guard enforced by `tests/test_ir_non_bypass_ratchet.py`. | **Canonical / shipped (`#167`, `#171`–`#173`, `#447`)** — single-track `FcoreV2Module -> HirCfg` pipeline; governed by the current `<= 8 MiB` (`8,388,608` bytes) stripped core binary budget in `docs/BINARY_SIZE_BUDGET.md` (v4). |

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

### Staged Migration Plan & Current Enforcement Status (`#447`, Complete)

1. **Step 1 (`FcoreV2Module -> HirCfg` lowering seam) — Converged (`ADR-15` implemented)**: Locked the single canonical lowering seam from `FcoreV2Module` into `HirCfg` (`bootstrap/stage1/src/fcore_v2.fmx`, `bootstrap/stage1/src/hir_cfg.fmx`), eliminating ad-hoc token-stream re-scanning during CFG construction.
2. **Step 2 (`checker.fmx` convergence) — Converged (`ADR-15` implemented)**: Migrated alias, move, and escape checking passes in `bootstrap/stage1/src/checker.fmx` onto `FcoreV2Module` + `HirCfg`.
3. **Step 3 (`backends/native/` convergence) — Converged (`ADR-15` implemented)**: Formalized and enforced the single canonical `FcoreV2Module -> HirCfg -> backends/native/` lowering boundary via `lower_fcore_v2_via_hir_cfg` and `native_ir_validate_header_contract` in `backends/native/native_core.fmx`, consumed by both `backends/native/fermix_native.fmx` and `backends/native/fcore_to_x86_64.fmx` with fail-closed schema version and non-bypass guards (`#121`).
4. **Step 4 (`emit_c23*.fmx` & `emit_lean.fmx` `toks` and `*TokView` elimination) — Converged (`#447`, `0` Raw `toks`, `0` `*TokView`)**: All five primary emitters (`emit_c23.fmx`, `emit_c23_stmt.fmx`, `emit_c23_types.fmx`, `emit_c23_bounds.fmx`, `emit_lean.fmx`) and all seven secondary emitters (`emit_async.fmx`, `emit_expr_infer.fmx`, `emit_expr_contracts.fmx`, `emit_expr.fmx`, `emit_expr_types.fmx`, `emit_expr_calls.fmx`, `emit_tv.fmx`) have reached **`0`** raw `\btoks\b` references, and all `*TokView` wrappers (`C23TokView`, `LeanTokView`, `TvTokView`) have been completely retired to **`0`** across `bootstrap/stage1/src/`. `tests/test_ir_non_bypass_ratchet.py` permanently locks all ceilings at `0`:

| Emitter File | Current `\btoks\b` Ceiling | `*TokView` Ceiling | `FcoreV2` Refs (`b742d81`) | `CoreModule` (v1) Refs | Status |
| --- | ---: | ---: | ---: | ---: | --- |
| `bootstrap/stage1/src/emit_c23.fmx` | `0` | `0` | `11` | `0` | Converged (`0` raw `toks`, `0` `*TokView`) |
| `bootstrap/stage1/src/emit_c23_stmt.fmx` | `0` | `0` | `0` | `0` | Converged (`0` raw `toks`, `0` `*TokView`) |
| `bootstrap/stage1/src/emit_c23_types.fmx` | `0` | `0` | `5` | `0` | Converged (`0` raw `toks`, `0` `*TokView`) |
| `bootstrap/stage1/src/emit_c23_bounds.fmx` | `0` | `0` | `0` | `0` | Converged (`0` raw `toks`, `0` `*TokView`, `#479`) |
| `bootstrap/stage1/src/emit_lean.fmx` | `0` | `0` | `1` | `0` | Converged (`0` raw `toks`, `0` `*TokView`, v2-migrated) |
| **Total** | **`0`** | **`0`** | **`17`** | **`0`** | **Converged from `2,511` (`d774441`) to `0`** |

5. **Step 5 (F-Core v1 retirement) — Complete (`#447`)**:
   - All 6 F-Core v1 source files (`core_ir.fmx`, `lower_core.fmx`, `lower_core_closures.fmx`, `lower_core_const.fmx`, `lower_core_facts.fmx`, `lower_core_intervals.fmx`) have been **deleted** after extracting all shared pure helpers into the five v1-free modules (`ir_defs.fmx`, `ir_const.fmx`, `ir_closures.fmx`, `ir_facts.fmx`, `ir_intervals.fmx`) and decoupling `fcore_v2.fmx` (`#481`) and `emit_c23_bounds.fmx`.
   - `ALLOWED_FCORE_V1_CALLERS` in `tests/test_ir_non_bypass_ratchet.py` is permanently empty (`frozenset()`), and anti-resurrection assertions fail closed if any deleted `core_ir.fmx` or `lower_core*.fmx` file or v1 caller is ever reintroduced.
   - `tests/test_lower_core_module_structure.py` enforces the acyclic dependency graph and zero duplicate top-level definitions across `ir_defs`, `ir_const`, `ir_closures`, `ir_facts`, and `ir_intervals`, as well as the absence of all 6 retired v1 files.

## 10. Relationship to Low-Level Lowering & Future Directions

`FcoreV2Module` intentionally sits at the **Typed HIR** layer (preserving source-level constructs such as `FC2_EXPR_IF_EXPR`, `FC2_EXPR_MATCH_EXPR`, `FC2_EXPR_TRY`/`CATCH`, `FC2_EXPR_ORELSE`, `FC2_EXPR_CLOSURE`, `FC2_EXPR_AWAIT`, `FC2_EXPR_RANGE`, and `FC2_EXPR_AT_INTRINSIC`). Downstream lowering proceeds strictly through explicit, single-track boundaries:

- **Tier 1 -> Tier 2 (`FcoreV2Module -> HirCfg`)**: Control-flow/dataflow checks (MVS exclusivity, `inout` projection non-escape, `sink` move, `Drop`, `UninitBuf`, `Send`/`Spawn`) enter exclusively via `hir_cfg_lower_module_from_fcore_v2` / `hir_cfg_validate_fcore_v2_module`.
- **ISO C23 Backend (`emit_c23`, `emit_c23_ir`, `fcore_v2_stmt`)**: Consumes `FcoreV2Module` types/layouts, Table 3 typed scalar expressions (`emit_c23_ir.fmx`), and structured statement arenas (`fcore_v2_stmt.fmx`). Remaining token-cursor emission paths continue migrating onto `FcoreV2Module` + `Fc2StmtArena`.
- **Native Backend (`backends/native/`)**: Enters strictly via `lower_fcore_v2_via_hir_cfg` and validates the checksummed `FMX-ENV-V1` wire envelope (`native_ir_validate_header_contract`) before lowering into NIR and x86_64 SysV assembly. Future low-level lowering (SSA/phi-node elimination, register allocation, and instruction selection) builds on top of `HirCfg` rather than re-scanning source tokens or duplicating `FcoreV2Module`.
- **Phase 2 Roadmap — Typed Handles (`#552`) & Lower-Level Orthogonality (`#1227`)**:
  - **`#552` Handle Tightening**: Phase-1 semantic `type` aliases (`ir_defs.fmx`) have replaced all **120** raw `i64` fields on `FcoreV2Module` (**0** raw `i64` remaining; `70` `IrTableHandle`, `1` `IrByteArena`, `48` `IrCount`, `1` `IrBitmask`). Next step: promote these zero-cost C23 `typedef` aliases to distinct nominal newtype structs (`ExprId`, `TypeId`, `LayoutId`, `FnId`, `GlobalId`, `LoadId`, `StoreId`, `DeclId`, `SymId`) and separate count vs `ExprId` payloads in `exprs.rhs`.
  - **`#1227` Lower-Level Orthogonal Target IR**: Keep `FcoreV2Module` + `Fc2StmtArena` honestly classified as the Typed HIR layer while designing a smaller, orthogonal lower-level IR below `HirCfg` for backend passes and broader formal refinement without reintroducing duplicate front-end IRs.

## 11. Trusted Computing Base (TCB) Boundary & Honest Proof Status

See [THREAT_MODEL.md](THREAT_MODEL.md) and [TCB_AUDIT.md](TCB_AUDIT.md) for the authoritative security inventory. Summary for `F-Core v2`:

- **Machine-Checked Metatheory (`fermix-formal`, Three-Kernel Verified)**: Core typing, MVS exclusivity, projection non-escape, capability attenuation, resilient `"FMX1"` layout/PWT prefix monotonicity, `FCoreV2.Expr` pure/ANF lowering, and `fmx-tv-v3` witness validator soundness are mechanized in Lean `v4.36.0` with **zero `sorry` and zero custom axioms** (only `{propext, Quot.sound, Classical.choice}`) in `FermixFormalCore.lean` and `Solution.lean`. CI applies **three-kernel checking**: Lean 4 kernel (`-DwarningAsError=true`), standalone `leanchecker`, and independent Rust kernel replay via `nanoda` (`lean4export` + `nanoda_bin`).
- **Real-Artifact Translation Validation (`fmx-tv-v3`)**: Rather than claiming end-to-end formal verification of the Stage-1 compiler binary, Fermix emits deterministic, schema-locked JSON witnesses (`cfg`, `core-ir`, `c23-refinement`, `flatten-audit`, `borrow-slice`) checked offline against Lean validators. `SourceCrossCheck.lean` independently cross-checks emitted `.fmx`/`.c` fragments so `emit_tv.fmx` is removed from the TCB for checked fragments.
- **Engineering Ratchet (Non-Bypass & Regression Gates)**: Automated repo-level checks (`tests/test_ir_non_bypass_ratchet.py`, `tests/test_lower_core_module_structure.py`, structural `FcoreV2Module` verifier) prevent F-Core v1 resurrection, raw `\btoks\b` emitter regressions, and malformed arena indices. These are engineering safeguards, not formal proofs of compiler correctness.
- **Explicitly Inside the TCB (Unproved)**: The Stage-1 compiler binary itself (`bootstrap/stage1/src/*.fmx` compiled via `bootstrap/seed/fermix1.c`), the handwritten C23 runtime (`runtime/fermix_std.{c,h}`), external C compilers (`gcc`/`clang`), and any un-cross-checked lowering paths outside the `FCoreV2.Expr` / `fmx-tv-v3` fragment. Known modeled-vs-implemented gaps are tracked candidly in `fermix-formal/docs/ROADMAP.md`.

## 12. VLA SIMD Lowering & `Simd` Capability Decoupling (`#639`, [ADR-16](DECISIONS.md#adr-16))

Under `#639` and [ADR-16](DECISIONS.md#adr-16), `FcoreV2Module` adopts **Vector Length Agnostic (VLA) SIMD** as the canonical portable vector model:

- **Sizeless Register-Only Values (`E6002`)**: VLA vector values have no static byte size or layout entry in `layouts` and are confined to register-only temporaries. The checker rejects VLA vectors (and fixed-width `Simd[T, N]`) in `struct` fields, `sizeof`/layout queries, and across C ABI / `"FMX1"` boundaries via extended `E6002`.
- **Explicit `vsetvl(rem)` Slice Binding**: `vsetvl(rem)` binds the active lane count `vl` directly to the remaining slice length (`1 <= vl <= rem`), ensuring `FMX_TRAP_OOB`-safe zero-tail loops and enabling hardware-width-independent Lean 4 (`fermix-formal`) scalar-vs-vector equivalence reduction.
- **Capability Lattice Decoupling**: The `eff_mask` capability lattice is decoupled from x86-specific `Avx2` to architecture-agnostic `Simd` (`CORE_EFF_SIMD = 64` in `ir_defs.fmx`; `CORE_EFF_AVX2 = 64` remains only as a legacy alias). `@cpu_has(...)` remains strictly for target microarchitecture specialization with an always-correct scalar fallback.
- **Three-Tier Lowering Matrix**:
  1. **Native VLA**: RVV 1.0 and ARM SVE2 lower `vsetvl(rem)` and active-lane vector operations directly to native scalable vector instructions.
  2. **Fixed-width SIMD**: x86 AVX2/AVX10 and ARM NEON lower to fixed-width masked/tail loops preserving `1 <= vl <= rem` semantics.
  3. **Tier 1 ISO C23 Fallback**: Portable targets emit readable, alias-free ISO C23 `FMX_RESTRICT` slice loops.
- **Pre-1.0 Disposition of `Simd[T, N]`**: Fixed-width `Simd[T, N]` (`1 <= N <= 64`) is retained only as a target-specialized subset and is superseded by VLA as the portable pre-1.0 surface abstraction, while keeping `E6002` ABI exclusion intact.

