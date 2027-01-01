# RFC #98b: Interface Polymorphism (`dyn`), Escaping `sink` Closures, and Zero-Hidden-Alloc `async`/`await` State Machines

> **Note / 说明** *(last synced at commit `d4c7ae8` / 最后同步基线：`d4c7ae8`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

> **Status: Shipped in Stage-1 (`#197`, `#203`, `#206`) & Consolidated into `docs/abi.md` (Fermix ABI 1.0.0) (`Refs: #98`, Milestone `#98b`, 2026-12-17).**
>
> **Shipped Ground Truth:**
> - **Wave 1 (`#98a`, `#138`, `#171`–`#173`, `#185`):** F-Core v2 four-table schema, portable `Simd[T, N]` (`E6002`), pure math operator overloading, `interface`/`impl` with 64-byte `"FMX1"` `FmxPwtHeader` monotonic-prefix witness tables, non-escaping stack closures (`FmxClosure`, `E1004`), `errdefer`, `using(Spawn)` (`E5002`), and auto-`Send` (`E5001`).
> - **Wave 2 (`#98b`, shipped in `#197`, `#203`, `#206` & consolidated into `docs/abi.md`):** Explicit `dyn Interface` 2-word fat pointers (`E1011`) & contravariant capability subtyping (`#197`), `sink fn` escaping owned closures (`E1002`/`E5001`) with deterministic LIFO `drop` vtables (`#203`), and module-internal zero-hidden-alloc `async fn`/`.await` state machines with No-Self-Referential (`E5003`), `@max_future_bytes(N)` (`E5004`), and `NoAwait` (`E5005`) safety gates (`#206`, intentionally non-binding to `export "C"`). Mechanically verified by Stage-1 tests and `tests/test_abi_v2_c23_lowering_contracts.py`.

---

## 简体中文摘要

本 RFC 为 Fermix 议题 `fermix-lang/fermix#98`（Milestone `#98b`）定义三项高表达力核心特性的形式化语法、静态安全规则与 C23 / F-Core v2 降级蓝图，旨在直接解锁 `fermix-os` 异步驱动/内核现代化重构（`fermix-os#51`）与 L1 兼容闭环（`fermix-os#23`），同时严格守住 Fermix 的 **LL(2) 语法纪律**、**零 `'a` 生命周期标注（MVS）**、**零隐式堆分配** 以及 **显式 `using(...)` 能力传播**：

1. **`interface` 多态（静态单态化 + 显式 `dyn Interface` 2-word 胖指针）**：保留零开销静态单态化，并以显式 `dyn Interface` 类型提供 `{ void *data; const VTable *vtable; }` 双字胖指针动态分发；虚表头部复用已落地的 64 字节 `"FMX1"` `FmxPwtHeader` 单调前缀协议见证表，支持调用端零运行时回退与 `using(...)` 能力逆变检查。
2. **`sink` 捕获逃逸闭包（Owned Escaping Closures）**：在保留现有零开销栈闭包（`FmxClosure`、`E1004`）的基础上，引入显式 `sink fn(...)` 逃逸闭包；所有捕获变量按 `sink` 值所有权语义移入闭包环境（禁止捕获 `inout` 借用与非逃逸切片，彻底消除 `'a`），静态推导 `Send` 能力，并在闭包虚表中挂载确定性 LIFO `drop` 清理钩子。
3. **结构化 `async`/`await` 零隐藏堆分配状态机**：`async fn` 降级为显式 `enum` 状态结构体 + `poll` 函数，支持取消时按状态位图触发 `errdefer`/`defer` 确定性 LIFO 清理，并强制三条面向内核与高并发场景的硬安全不变量：
   - **禁止自引用 Future（No-Self-Referential Rule）**：禁止跨 `.await` 持有 `inout` 借用或视图，Future 天然按值可移动，彻底消除 Rust `Pin`。
   - **静态帧大小上限 `@max_future_bytes(N)`**：编译期验证状态机 `sizeof <= N`，保护 `fermix-os` 8 KiB 内核栈。
   - **`NoAwait` 守卫**：静态禁止持有自旋锁守卫或活跃 DMA 描述符跨 `.await` 挂起。

上述三项机制的目标 C23 ABI 已通过 `tests/test_abi_v2_c23_lowering_contracts.py` 在 GCC 15 `-std=c23 -Wall -Wextra -Werror -fsanitize=address,undefined` 下完成可执行一致性验证。

---

## English Executive Summary

This RFC specifies the formal surface grammar, static safety rules, F-Core v2 IR extensions, and C23 lowering ABI for `fermix-lang/fermix#98` (Milestone `#98b`), unblocking `fermix-os` async driver modernization (`fermix-os#51`) and L1 compatibility (`fermix-os#23`) without compromising Fermix's **LL(2) parser discipline**, **`'a`-free Mutable Value Semantics (MVS)**, **zero hidden heap allocation**, or **explicit `using(...)` capability propagation**:

1. **Interface Polymorphism (`interface` + static monomorphization + explicit `dyn Interface`)**: Static monomorphization remains the zero-cost default; dynamic dispatch uses an explicit 2-word fat pointer `{ void *data; const VTable *vtable; }` anchored directly to the shipped 64-byte `"FMX1"` `FmxPwtHeader` monotonic-prefix witness table with caller-side fallback thunks and contravariant `using(...)` capability checks.
2. **Escaping / Owned Closures (`sink fn(...)`)**: Coexists with shipped zero-overhead stack closures (`FmxClosure`, `E1004`). Captured bindings move into the closure environment via explicit `sink` ownership transfer (forbidding `inout` / `[T]` capture — zero `'a` annotations), inherit auto-`Send` from their captured fields (`E5001`), and carry a deterministic LIFO `drop` hook in a 2-word fat-pointer ABI.
3. **Structured `async`/`await` Zero-Hidden-Alloc State Machines**: Lowers `async fn` to an explicit `enum`-tagged state struct plus a `poll` function with deterministic `errdefer`/`defer` LIFO cleanup on error or mid-flight cancellation, guarded by three hard safety invariants: **No-Self-Referential Future Rule** (eliminating `Pin`), **`@max_future_bytes(N)`** (protecting 8 KiB kernel stacks), and **`NoAwait`** (forbidding `.await` while holding spinlocks or in-flight DMA handles).

All three C23 lowering ABIs are mechanically validated under GCC 15 `-std=c23 -Wall -Wextra -Werror -fsanitize=address,undefined` in `tests/test_abi_v2_c23_lowering_contracts.py`.

---

## 1. Ground Truth & Non-Negotiable Invariants

This blueprint builds directly on the pure-Fermix Stage-1 compiler architecture documented in `SPEC.md`, `docs/abi.md`, and `docs/specs/FCORE_V2_SIMD_DESIGN_DRAFT.md`:

| Existing Stage-1 Anchor | Shipped Behavior Reused by `#98b` |
| --- | --- |
| `bootstrap/stage1/src/core_ir.fmx` | F-Core v2 four-table flat integer arenas (`types`/`layouts`, `fn_sigs`/`params`, `exprs`/`loads`/`stores`, `globals`/`data_blob`), dense 0-based `i64` handles, `O(1)` lookup. |
| `bootstrap/stage1/src/abi_ir.fmx` | 64-byte `"FMX1"` `FmxPwtHeader` (`FmxAbiHeader` prefix at offset `0`, `slot_count`, `_pad = 0`, `interface_hash[4]`, `reserved = 0` MBZ) and monotonic-prefix witness table emission (`drop_fn` @ offset `64`). |
| `bootstrap/stage1/src/lower_core.fmx` | LIFO `Drop`/`defer`/`errdefer` lowering, non-escaping `closure_env` lowering, and `using(...)` capability propagation. |
| `bootstrap/stage1/src/emit_tv.fmx` | Deterministic `fmx-tv-v3` witnesses (`cfg`, `core-ir`, `c23-refinement`, `flatten-audit`). |

### Non-Negotiable Design Rules

1. **LL(2) Context-Free Grammar**: Every new construct (`dyn`, `sink fn`, `async fn`, `.await`) is disambiguated with at most 2 tokens of lookahead and zero parser-state hacks.
2. **Zero `'a` Lifetime Annotations**: No borrowed references may escape into `dyn` objects, escaping closures, or across `.await` suspension points. Ownership is exclusively value-based or `sink`-transferred.
3. **Zero Hidden Heap Allocation**: Neither `dyn` coercion, nor `async fn` construction, nor stack/arena closures call `malloc` implicitly. Heap boxing is only ever performed via explicit library constructors requiring `using(Alloc)`, preserving `--profile=freestanding` and `--profile=kernel` compatibility.
4. **Explicit Capability Discipline**: Every ambient side effect (`IO`, `Alloc`, `Spawn`, `Mem`, `Asm`, `FFI`, `Avx2`) remains explicit in `using(...)` signatures; `Send` and `Spawn` checks (`E5001`, `E5002`) apply uniformly across closures and futures.

---

## 2. Pillar 1: Interface Polymorphism (`interface` + Monomorphization + `dyn Interface`)

### 2.1 Surface Syntax & LL(2) EBNF

Static monomorphization uses existing generic bounds (`fn copy[R](inout r: R) where R: Reader`). Dynamic dispatch introduces the contextual type prefix `dyn` (1-token lookahead in `TypeExpr`):

```ebnf
TypeExpr       = ...
               | DynType ;

DynType        = "dyn" Path [ TypeArgs ] [ UsingClause ] ;
UsingClause    = "using" "(" CapList ")" ;
```

Receiver and ownership modes compose orthogonally with `dyn`:

| Parameter / Value Form | Meaning | Ownership / Escape Rule |
| --- | --- | --- |
| `r: dyn Reader` | Read-only borrowed dynamic view | Non-escaping (`E1004`), `drop_fn` unused by callee |
| `inout r: dyn Reader` | Exclusive mutable dynamic view | Non-escaping (`E1004`), Law of Exclusivity (`E1003`) |
| `sink r: dyn Reader` | Owned type-erased object (e.g. arena/box handle) | Escaping allowed; callee invokes `vtable->drop_fn(data)` on scope exit |

### 2.2 Object Safety & Capability Bounds

An `interface I` is **dyn-compatible** iff every method `m` in `I`:
1. Takes an explicit receiver (`self: Self`, `inout self: Self`, or `sink self: Self`).
2. Has no method-level generic type parameters (`fn foo[U](...)` is static-monomorphization only).
3. Does not mention bare `Self` in non-receiver parameter or return positions.

**Capability Subtyping (Contravariant Effects):**
- If an interface method declares `using(IO)`, a concrete `impl` may declare any subset of `{IO}` (including pure / no `using(...)`).
- A concrete `impl` requiring a capability **not** declared on the interface method (or on `dyn Interface using(...)`) is rejected at coercion time (`E2001` / `E3006`).
- Calling a method through `dyn I using(C)` requires the caller to hold all capabilities in `C` plus the method's own `using(...)` set.

### 2.3 C23 2-Word Fat-Pointer ABI & `FmxPwtHeader` Integration

Every `dyn Interface` value lowers to an exact **2-word fat pointer** (`16` bytes on LP64, `8` bytes on ILP32):

```c
typedef struct FmxPwtHeader {
    FmxAbiHeader header;        /* offset  0..16 (16 B): shared "FMX1" prefix (struct_bytes >= 64 + (1 + slot_count) * sizeof(void (*)(void))) */
    uint32_t slot_count;        /* offset 16..20 ( 4 B): number of method witness slots */
    uint32_t _pad;              /* offset 20..24 ( 4 B): MUST be 0U */
    uint64_t interface_hash[4]; /* offset 24..56 (32 B): full 256-bit SHA-256(<module>::<Interface> + required non-default slot signatures) */
    uint64_t reserved;          /* offset 56..64 ( 8 B): MUST be 0 (MBZ on write) */
} FmxPwtHeader;                 /* _Static_assert(sizeof(FmxPwtHeader) == 64) */

typedef struct FmxReaderVTable {
    FmxPwtHeader header;
    void (*drop_fn)(void *self);              /* offset 64; NULL for non-owning views or trivial types */
    int64_t (*read_byte)(void *self);         /* slot 0 */
    int64_t (*peek_byte)(const void *self);   /* slot 1 (added in abi_minor = 1) */
} FmxReaderVTable;

typedef struct FmxDynReader {
    void *data;
    const FmxReaderVTable *vtable;
} FmxDynReader;              /* _Static_assert(sizeof(FmxDynReader) == 2 * sizeof(void *)) */
```

**Monotonic-Prefix Caller Dispatch:**
At load/bind time (cold path), the generated validator verifies:
1. `vtable->header.header.abi_magic == 0x464D5831U`, `abi_major == 1U`, all four limbs of `interface_hash[4] == EXPECTED_HASH[0..3]`, `vtable->header._pad == 0U`, and `(vtable->header.header.flags & FERMIX_ABI_FLAG_INCOMPAT_MASK) == 0U`.
2. `64 + (1 + vtable->header.slot_count) * sizeof(void (*)(void)) <= vtable->header.header.struct_bytes` (`drop_fn` fixed at offset `64`, slot `i` at offset `64 + (1 + i) * sizeof(void (*)(void))`).

On the hot call path for slot `i` (`0`-based), the generated `static inline` dispatcher checks `i < vtable->header.slot_count` and that the slot function pointer is non-`NULL`. If so, the provider's slot is invoked directly; otherwise, the caller's statically linked default-implementation fallback thunk runs — with zero heap allocation and zero runtime metadata table.

**F-Core v2 Lowering:**
- `types`: `TY_DYN_FAT_PTR(iface_id, flags)` with fixed 2-word layout `(2 * ptr_size, ptr_align, 2 * ptr_size)`.
- `globals`: `.rodata` vtable emitted as `GLOBAL_PWT` with `GLOBAL_CONST`.
- `exprs`: `CORE_DYN_COERCE(val_id, pwt_global_id)` and `CORE_DYN_CALL(fat_ptr_id, slot_idx, args...)`.

---

## 3. Pillar 2: Escaping / Owned Closures (`sink` Capture + `Send` + `drop`)

### 3.1 Coexistence with Shipped Stack Closures

| Closure Kind | Syntax | Capture Semantics | Escape | Heap Alloc |
| --- | --- | --- | --- | --- |
| **Stack Closure (Shipped)** | `fn(x: i64) -> i64 => x + k` | MVS value snapshot into caller stack `FmxClosure` | Forbidden (`E1004`) | Zero |
| **Owned Escaping Closure (`#98b`)** | `sink fn(x: i64) -> i64 { ... }` | Explicit `sink` ownership move into closure env | Allowed (return, struct field, `Spawn`) | Zero for inline/arena; explicit `using(Alloc)` when heap-boxed |

### 3.2 LL(2) Grammar & Capture Rules

`sink` is already a reserved keyword in `SPEC.md`. Leading a closure type or expression with `sink fn` requires 2 tokens of lookahead (`sink` followed by `fn`) and introduces zero ambiguity with `sink expr` call arguments or `sink param: T` parameters:

```ebnf
OwnedClosureType = "sink" "fn" "(" [ TypeList ] ")" [ "->" TypeExpr ] [ UsingClause ] ;
OwnedClosureExpr = "sink" [ CaptureList ] "fn" "(" [ ParamList ] ")" [ "->" TypeExpr ] [ UsingClause ] ( "=>" Expr | Block ) ;
CaptureList      = "[" Ident { "," Ident } [ "," ] "]" ;
```

**Static Ownership & `'a`-Free Rules:**
1. Every outer variable referenced inside `sink fn` (or explicitly listed in `[a, b]`) is moved by **`sink` ownership transfer** at closure creation time.
2. Subsequent use of a moved outer binding emits `E1002` (use after `sink` move).
3. Capturing an `inout` parameter, non-escaping `[T]` slice view, or `subscript` projection inside `sink fn` is a hard compile-time error (`E1004`). Because no borrowed pointer can enter the environment, closures require **zero `'a` lifetime annotations**.
4. **Auto-`Send` Derivation**: A `sink fn` value is `Send` iff **every** captured field in its synthesized environment struct is `Send`. Passing a non-`Send` escaping closure to `spawn` / `parallel` / cross-thread channels emits `E5001`.

### 3.3 C23 Lowering & Deterministic `drop` Hook

An escaping closure lowers to a concrete environment struct `FmxEnv_<id>` (holding all `sink`-moved captures by value) plus a 2-word fat pointer matching the `dyn Interface` discipline:

```c
/* Canonical Option (b) minimal 2-slot FmxClosureVTable_<sig> (32 B LP64 / 24 B ILP32) */
typedef struct FmxClosureVTable_i64_to_i64 {
    FmxAbiHeader header;                  /* offset  0..16 (16 B): shared "FMX1" prefix */
    void (*drop)(void *env);              /* offset 16..24 (LP64) / 16..20 (ILP32): deterministic LIFO field drops + env release */
    int64_t (*call)(void *env, int64_t arg0); /* offset 24..32 (LP64) / 20..24 (ILP32) */
} FmxClosureVTable_i64_to_i64;

typedef struct FmxOwnedClosure_i64_to_i64 {
    void *env;
    const FmxClosureVTable_i64_to_i64 *vtable;
} FmxOwnedClosure_i64_to_i64;       /* _Static_assert(sizeof == 2 * sizeof(void *)) */
```

**Deterministic Drop Contract:**
- `vtable->drop(env)` runs destructors of all captured `Drop` fields in strict **LIFO (reverse capture declaration) order**, then releases the environment backing storage (no-op for caller-owned stack/arena storage, or explicit allocator free when boxed under `using(Alloc)`).
- The generated scope-exit helper `fmx_closure_drop(FmxOwnedClosure *c)` checks `if (c->env != NULL && c->vtable != NULL && c->vtable->drop != NULL)`, invokes `c->vtable->drop(c->env)`, and immediately sets `c->env = NULL` to guarantee idempotence and prevent double-free.
- Static monomorphized callers (`fn apply[F](sink f: F) where F: Fn(i64) -> i64`) receive `FmxEnv_<id>` directly by value with **zero** indirect calls and **zero** heap allocation.

---

## 4. Pillar 3: Structured `async` / `await` Zero-Hidden-Alloc State Machines

### 4.1 Surface Syntax & LL(2) EBNF

`async` is a contextual prefix before `fn`; `.await` is a postfix operator at precedence level 16 (identical to `.field` and `?`), keeping the grammar strictly LL(2):

```ebnf
AsyncFnDecl = { Attr } [ "pub" ] "async" "fn" Ident [ GenericParams ]
              "(" [ ParamList ] ")" [ "->" TypeExpr [ "!" TypeExpr ] ]
              [ UsingClause ] [ WhereClause ] Block ;

PostfixOp   = ... | "." "await" ;
```

`async fn foo(x: i64) -> i64 ! IoErr using(IO)` desugars to a synchronous constructor returning an opaque, concrete value type implementing `Future[i64 ! IoErr]`:

```fermix
enum Poll[T] {
    Pending,
    Ready(T),
}

interface Future[T] {
    fn poll(inout self: Self, inout cx: Context) -> Poll[T];
}
```

### 4.2 Zero-Hidden-Alloc C23 State Machine Lowering

Each `async fn` lowers to a concrete value-typed C23 struct `FmxFuture_<fn>` — **never** heap-allocated implicitly. Callers store the future on the stack, inside a parent `async fn` state struct, in a static `fermix-os` kernel task slot, or in an explicit `using(Alloc)` slab:

```c
typedef enum FmxFutureState : uint32_t {
    FMX_STATE_START     = 0U,
    FMX_STATE_AWAIT_1   = 1U,
    FMX_STATE_AWAIT_2   = 2U,
    FMX_STATE_DONE      = 0xFFFFFFFEU,
    FMX_STATE_CANCELLED = 0xFFFFFFFFU,
} FmxFutureState;

typedef struct FmxFuture_transfer {
    FmxFutureState state;
    uint32_t cleanup_mask;   /* bitmask of active errdefer / defer / owned locals */
    /* Live-across-await arguments and locals (strictly non-self-referential) */
    /* Active child sub-future(s), laid out in a union across mutually exclusive states */
} FmxFuture_transfer;
```

**Poll & Deterministic `errdefer` / Cancellation Unwind:**
1. `fmx_future_<fn>_poll(FmxFuture_<fn> *self, FmxContext *cx)` dispatches via `switch (self->state)`.
2. When a child sub-future returns `POLL_PENDING`, `self->state` remains at `FMX_STATE_AWAIT_k` and `poll` returns `POLL_PENDING` without running any `defer` or `errdefer`.
3. On **normal completion** (`return ok_val`), active `defer` handlers and owned locals unwind in strict **LIFO order**, `errdefer` handlers are **skipped**, `self->cleanup_mask` is cleared, and `self->state = FMX_STATE_DONE`.
4. On **error exit** (`fail err` or `?` propagation), active `errdefer`, `defer`, and owned-local `Drop` handlers unwind in strict **LIFO order**, `self->cleanup_mask = 0`, and `self->state = FMX_STATE_DONE`.
5. On **mid-flight cancellation** (`fmx_future_<fn>_cancel(self)` — invoked automatically when an in-flight future is dropped before `FMX_STATE_DONE`):
   - First cancels any active child sub-future (innermost-first).
   - Executes all registered `errdefer` handlers, `defer` handlers, and owned-local `Drop` hooks whose bits are set in `cleanup_mask` in strict **LIFO order**.
   - Clears `cleanup_mask = 0` and transitions `self->state = FMX_STATE_CANCELLED` so subsequent cancels/drops are no-ops.

### 4.3 Three Hard Safety Invariants (Kernel & Systems Readiness)

To safely power `fermix-os` interrupt-driven drivers and high-concurrency services on 8 KiB kernel stacks without Rust's `Pin` complexity, the static checker enforces three mandatory invariants:

1. **No-Self-Referential Future Rule (`E5003`):**
   - Holding any `inout` borrow, non-escaping `[T]` slice view, or `subscript` projection across an `.await` point is a compile-time error.
   - Because `FmxFuture_<fn>` never stores pointers into its own frame fields, an in-flight future is **trivially relocatable by value (`memcpy`)** between polls — **eliminating `Pin<&mut T>` entirely**.
2. **Static Frame Ceiling `@max_future_bytes(N)` (`E5004`):**
   - Functions annotated with `@max_future_bytes(N)` fail compilation if the computed `sizeof(FmxFuture_<fn>)` (including nested child futures) exceeds `N` bytes.
   - Emitted C23 mirrors this check with `_Static_assert(sizeof(FmxFuture_<fn>) <= N, "...")` for defense-in-depth across target architectures.
3. **`NoAwait` Guard (`E5005`):**
   - Types marked `@no_await` (e.g. `SpinLockGuard`, `MutexGuardI64`, `IrqDisableGuard`, in-flight DMA descriptors) cannot remain live across an `.await` point. The checker verifies that every `@no_await` binding is dropped or `sink`-consumed before any `.await`, statically preventing kernel deadlocks and DMA use-after-suspend.

### 4.4 Structured Concurrency (`using(Spawn)` & `Send`)

- **Inline / Cooperative Polling**: Creating and polling an `async fn` future within the current task requires only the function's own `using(...)` capabilities — **not** `using(Spawn)` and **not** `Send`.
- **Spawning onto an Executor**: Submitting a future to a multi-threaded executor (`spawn(sink fut)`) requires explicit `using(Spawn)` (`E5002`) and requires `FmxFuture_<fn>` to be `Send` (every live-across-await local is `Send`, otherwise `E5001`).

---

## 5. F-Core v2 Extensions, Diagnostics & Verification Anchors

### 5.1 F-Core v2 Arena Extensions (Reserved, Not Yet Emitted)

The high-level `dyn Interface`, `sink fn`, and `async fn` constructs are shipped in Stage-1 lowering and C23 codegen. The dedicated F-Core v2 type/opcode tags listed below remain **reserved design vocabulary and are not yet emitted** by `emit-fcore-v2` (Stage-1 currently encodes these constructs with existing arena entries). When implemented, all `#98b` constructs fit into the F-Core v2 four-table arena schema without introducing pointer graphs:

| F-Core v2 Table | Reserved Extension (Not Yet Implemented) | Notes |
| --- | --- | --- |
| `types` / `layouts` | `TY_DYN_FAT_PTR`, `TY_OWNED_CLOSURE`, `TY_FUTURE_STATE` | Fixed concrete layouts for `dyn` / owned closures (`2 * ptr_size`); exact computed frame `(size, align, stride)` for `TY_FUTURE_STATE` (checked against `@max_future_bytes(N)`). |
| `fn_sigs` / `params` | `FN_FLAG_ASYNC`, `FN_FLAG_NO_AWAIT` | Preserves `eff_mask` (`IO`, `ALLOC`, `SPAWN`, etc.) and `err_type_id`. |
| `exprs` | `CORE_DYN_COERCE`, `CORE_DYN_CALL`, `CORE_CLOSURE_NEW`, `CORE_AWAIT_POLL`, `CORE_FUTURE_CANCEL` | Explicit state transitions and LIFO cleanup masks; intended to be traceable in `fmx-tv-v3` (`core-ir` & `c23-refinement`) once emitted. |
| `globals` | `GLOBAL_PWT`, `GLOBAL_CLOSURE_VTABLE` | Immutable `.rodata` witness and closure vtables. |

### 5.2 Diagnostic Codes (Shipped in Stage-1)

| Code | Category | Trigger |
| --- | --- | --- |
| `E1011` | Interfaces | Non-dyn-compatible `interface` used as `dyn Interface` |
| `E5003` | Async Safety | `inout` borrow, `[T]` slice view, or `subscript` projection held live across `.await` (No-Self-Referential Future Rule) |
| `E5004` | Async Safety | Synthesized future frame size exceeds `@max_future_bytes(N)` ceiling |
| `E5005` | Async Safety | `@no_await` guard type (e.g. spinlock / DMA guard) held live across `.await` |

*(Existing codes reused without change: `E1002` use-after-`sink`, `E1003` exclusivity, `E1004` non-escaping leak, `E2001` missing capability, `E5001` non-`Send`, `E5002` missing `using(Spawn)`.)*

### 5.3 Wave 2 Delivery Status & Binary Budget Note

Per `docs/BINARY_SIZE_BUDGET.md`, Wave 2 of `#98b` landed in three independently gated PRs with stripped binary size checkpoints (`scripts/verify-bootstrap.py`):
1. **Wave 2a (Shipped, `#197`)**: `dyn Interface` parsing, object-safety & capability subtyping checks, and `FmxPwtHeader`-backed C23 fat-pointer emission.
2. **Wave 2b (Shipped, `#203`)**: `sink fn` escaping closure capture analysis (`E1002`/`E1004`/`E5001`), env struct lowering, and deterministic `drop` vtable emission.
3. **Wave 2c (Shipped, `#206`)**: `async fn` / `.await` state-machine lowering, `errdefer` cancellation unwind, and `E5003`/`E5004`/`E5005` static safety gates.

Dedicated F-Core v2 opcode/type emission for these constructs remains reserved follow-up work (§5.1).

### 5.4 Mechanical C23 ABI Conformance Verification

`tests/test_abi_v2_c23_lowering_contracts.py` compiles and executes reference C23 lowerings of all three pillars under **GCC 15 `-std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined`**, validating:
1. 64-byte `"FMX1"` `FmxPwtHeader` field offsets (`interface_hash[4]`, `reserved = 0` MBZ), 2-word `dyn Interface` fat pointer, monotonic-prefix caller fallback dispatch, and `sink dyn` drop hook.
2. 2-word `sink`-captured escaping closure outliving its factory frame, strict LIFO drop of owned captures, idempotent double-drop protection, and freestanding arena-backed zero-`malloc` mode.
3. Multi-`.await` zero-hidden-alloc `async` state machine with normal `Ready` (`errdefer` skipped), error `fail` (`errdefer` + `defer` LIFO), mid-flight cancellation unwind, idempotent double-cancel, `@max_future_bytes` `_Static_assert`, and mid-flight `memcpy` relocation proving the No-Self-Referential Future Rule without `Pin`.
