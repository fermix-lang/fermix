# Fermix Language Specification (`2026.12.29-abi1`)

> **Note / 说明** *(last synced at commit `666e763` / 最后同步基线：`666e763`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

**Status:** Active Specification (`2026.12.29-abi1` — Supersedes v0.1/v0.2 Drafts; see [docs/DECISIONS.md](docs/DECISIONS.md))  
**Scope:** Lexical structure, context-free grammar (CFG), Mutable Value Semantics, deterministic `Drop` + `@must_use`, non-escaping `subscript`/`yield` projections, definition-site generic checking, explicit capabilities, register error returns, dual-track `where` contracts, compile-time metaprogramming, ABI layout boundaries, memory & zero-data-race concurrency safety (ADR-12), three-state explicit arithmetic, embedded bitfield/MMIO/bounded-loop primitives, compilation profiles (`--profile`, `--c-std`), and canonical diagnostic codes.

---

## 0. Language Constitution (`Auditable · Verifiable · Extensible`)

Fermix 1.0 is governed by a three-pillar North Star constitution:

> **Auditable · Verifiable · Extensible**  
> *Concrete engineering mechanisms (compiler passes, IR encodings, diagnostic adapters, sandbox runtimes, and packaging formats) remain evolvable within major versions, provided every evolution preserves these three pillars and respects the sealed redlines below.*

- **Auditable:** Source code expresses ownership, mutation (`inout`), ownership transfer (`sink`), effects (`using`), unsafe blocks (`raw(Cap)`), and ABI layouts explicitly with no implicit semantic sugar; compatible surface spellings are mechanically normalized to a single canonical form by `fermix-fmt`. No hidden heap allocation, implicit control flow, or opaque syntactic sugar obscures program behavior during human or automated review.
- **Verifiable:** Core semantics, bounds, contracts (`where requires` / `static requires`), effect usage, capability attenuation, and ABI boundaries are mechanically checkable by the compiler and exportable to machine-verified formal witnesses (obligation schema `fmx-lean-v1` / bridge schema `fmx-lean-v2`, `fmx-tv-v3`).
- **Extensible:** Third-party tooling, domain analyzers, language-server integrations, and target ecosystems extend Fermix through narrow, versioned, capability-gated seams rather than by mutating the parser, type checker, or trusted computing base (TCB).

### 0.1 Six First-Class Open Extension Seams

1. **Versioned, Checksummed `FcoreV2` / `HirCfg` Wire Envelope:** External analyzers, proof exporters, and alternative backends consume canonical, schema-versioned, checksummed IR snapshots serialized at the `FcoreV2` and `HirCfg` boundaries. Consumers validate the version header and integrity digest before reading; unknown incompatible versions fail closed.
2. **Namespaced Attributes (`@vendor.attr(...)`):** Vendor- and tool-specific annotations use dot-qualified names (`@vendor.attr(...)`, using `.` per `E1005` rather than `::`). Third-party `@vendor.attr(...)` annotations are strictly metadata preserved in AST/IR for out-of-process tools and MUST NEVER alter core type-checking or verification semantics; any attribute affecting core semantics MUST enter the formal specification and an explicit `edition`.
3. **Canonical Diagnostic JSON + Thin SARIF Adapter:** All compiler diagnostics emit a single canonical JSON schema (Section 5) carrying stable `code`, `severity`, `span`, `labels`, `help`, and `fix_id` fields. SARIF 2.1.0 is produced by a thin adapter strictly outside `checker*.fmx` (`fermix check --format=sarif` and `scripts/diag_to_sarif.py`) over that JSON stream.
4. **Out-of-Process Pure IR Analyzers (and Optional Future Wasm-Sandboxed Lint Passes):** Custom lints, static audits, and domain verifiers execute out-of-process against read-only IR/diagnostic artifacts per [docs/ANALYZER_CONTRACT.md](docs/ANALYZER_CONTRACT.md) (with optional future Wasm-sandboxed lint passes restricted to deterministic, pure, side-effect-free execution). They never execute inside the compiler's address space.
5. **`edition` & `fermix capabilities` Gating:** Breaking surface cleanups and opt-in language/tooling features are gated by explicit module/project editions and advertised via the machine-readable `fermix capabilities --format=json` manifest (`fmx-capabilities-v1`). Tools probe declared capabilities instead of sniffing compiler version strings.
6. **`fermix-pkg` Build-Graph Separation:** Dependency resolution, container packaging (`FMXPKG1` `.fmxlib`), cryptographic envelope policy, and workspace build-graph orchestration live in `fermix-pkg` outside the core compiler (`fermix`), keeping the compiler TCB focused on single-unit checking, verification, and lowering.

### 0.2 Three Hard Sealed Redlines

The following boundaries are permanently sealed for the Fermix 1.x line and MUST NOT be weakened by extensions, flags, or profiles:

1. **No Syntax, Token-Tree, or Procedural Macros:** Fermix strictly forbids C-style preprocessors, token-tree macros, and procedural macros that rewrite arbitrary syntax outside typed, fuel-bounded `comptime` evaluation and lexical `@name(...)` intrinsics.
2. **No `dlopen` In-Process C/Rust Compiler Plugins:** The compiler MUST NOT dynamically load (`dlopen` / `LoadLibrary`) arbitrary native shared libraries into the compiler process to hook parsing, type checking, IR transformation, or codegen.
3. **No Canonical Verified IR Pipeline Bypass:** Lowering to executable backends, verification witnesses, and ABI projections MUST traverse the canonical verified IR pipeline (currently `FcoreV2 -> HirCfg` in 1.0). Extensions and alternate frontends MUST NOT inject unchecked raw AST or target code directly into backends, bypassing semantic, effect, or contract verification.

---

## 1. Design Principles

1. **Deterministic Context-Free Grammar (LL(2) Core + Bounded LL(3) Fixed Prefixes + Pratt Expressions):** Every syntactic form is unambiguous without symbol-table feedback (save for the documented semantic disambiguation of `TypeArg = TypeExpr | Expr` in Section 4). The core grammar is LL(2), while fixed-prefix declarations such as `extern "C" fn` vs. `extern "C" static` use bounded LL(3) lookahead rather than awkward boilerplate. Type parameters and generic arguments use `[T, U]` in declaration/type positions and `.[T, U]` in expression positions (ADR-11), eliminating `< >` shift/comparison ambiguity and distinguishing `f.[T](x)` from array/slice indexing `f[i]` with 2-token lookahead. Struct literals use `Type.{ ... }` (or contextually typed `.{ ... }`), deliberately disambiguating struct construction from block openers in control flow (`if x { ... }`, `while cond { ... }`, `match val { ... }`) without needing parser state like `allow_struct` or symbol-table feedback.
2. **No Black-Box Macros:** Fermix has no C preprocessor, token-tree macros, or procedural macros. Metaprogramming is expressed solely through fuel-bounded typed `comptime` functions, `comptime` blocks/control flow, and lexical built-in intrinsics (`@name(...)`).
3. **Zero Lifetime Annotations (`'a`-free) with Complete Resource Safety:** Memory safety is enforced through **Mutable Value Semantics (MVS)**, non-escaping `inout` projections, non-escaping `subscript`/`yield` borrowed views (ADR-03), explicit `sink` ownership transfer, deterministic LIFO `Drop` + `defer` + `@must_use` (ADR-01), and scoped capability arenas.
4. **Definition-Site Generic Verification:** Generic functions, structs, and enums are type-checked against their declared `where T: Interface` bounds **before** monomorphization (ADR-02), ensuring library code is independently checkable without instantiation-site template noise.
5. **Explicit Effects, Zero-Overhead Errors & Dual-Track Contracts:** Side-effectful resources (allocators, I/O rings, FFI contexts) are passed explicitly via `using(...)`. Recoverable failures use register-carried error returns (`! ErrorType`) with zero heap allocation and zero stack unwinding. `where` contracts explicitly distinguish prove-or-trap (`requires`) from compile-time-mandatory (`static requires`) (ADR-04).
6. **ABI-Aware Data Layouts & Portable First-Class C23 Backend:** Memory layout stability (`struct`, `frozen struct`, `resilient struct`) is a first-class type property enforced at `export module ... abi("1.0")` and `export "C"` / `extern "C"` boundaries (ADR-05).
7. **Readability & Local Explicitness First (E1):** Local `let`/`var` bindings may omit redundant `: T` annotations when the RHS type is uniquely determined (struct literals, typed calls, suffixed literals, etc.), and generic call sites may omit explicit `.[T]` arguments when type parameters are uniquely deduced from argument types. Function signatures, return types, ABI boundaries, and effect clauses remain 100% explicit; explicit `.[T]` call-site arguments remain available and canonical for disambiguation or high-assurance code.
8. **One Canonical Form — No Implicit Variadic or Arity Overloading (E3):** Every form has exactly one canonical spelling: parenthesized `where requires(...)` / `where ensures(...)` / `invariant(...)` contracts, default read-only parameters written as `x: T` without a `let` modifier, and built-in output strictly split into single-argument `@print(val)` and two-argument `@print_kv(label, val)`. `fermix-fmt` mechanically normalizes legacy unparenthesized contracts and redundant `let` parameter modifiers to their canonical forms. Implicit variadic built-ins and arity-based overloading are forbidden; argument-count mismatches are compile-time errors (`E1007`).

---

## 2. Lexical Structure

Source files are valid UTF-8. Byte offsets (`Span { start, end }`) are 0-based UTF-8 byte indices; line and column numbers in diagnostics are 1-based (columns count Unicode scalar values).

### 2.1 Whitespace & Comments
- Whitespace: ` `, `\t`, `\r`, `\n`.
- Line comments: `//` to end of line.
- Block comments: `/* ... */`, supporting arbitrary nesting (`/* outer /* inner */ outer */`).

### 2.2 Keywords
**Reserved keywords:**
`abi`, `as`, `async`, `await`, `break`, `catch`, `comptime`, `const`, `continue`, `defer`, `dyn`, `else`, `ensures`, `enum`, `errdefer`, `export`, `extern`, `fail`, `false`, `fn`, `for`, `frozen`, `ghost`, `if`, `impl`, `import`, `in`, `inout`, `interface`, `invariant`, `let`, `loop`, `match`, `module`, `observe`, `orelse`, `parallel`, `pub`, `raw`, `requires`, `resilient`, `return`, `sink`, `static`, `struct`, `subscript`, `true`, `type`, `using`, `var`, `where`, `while`, `with`, `yield`

**Contextual keywords:**
`assert`, `max` *(recognized only in fixed syntactic positions: `ghost assert expr;` and `loop(max = expr)`; usable as ordinary identifiers elsewhere)*

> Note: `in` remains a reserved keyword for `for x in iter` loops; its legacy use as a parameter passing-mode modifier is removed and hard-rejected in favor of unified `x: T` (Route A, §3.1).

**Primitive type keywords / predeclared identifiers:**
`bool`, `char`, `str`, `unit`, `Never`, `Type`, `i8`, `i16`, `i32`, `i64`, `i128`, `isize`, `u8`, `u16`, `u32`, `u64`, `u128`, `usize`, `f32`, `f64`

> **Canonical Unit Type (`unit` vs. `()` vs. `void`):** `unit` is the sole canonical unit type in Fermix signatures, closures, and fallible returns (`-> unit`, `-> unit ! ErrorType`). Empty-tuple `()` is accepted only as a compatibility spelling in existing ABI v1.0.0 interfaces and legacy `-> () ! E` functions (`return ();`). Bare `void` is **not** a Fermix type and is rejected outside FFI boundaries (`E1005`); C `void` is reserved strictly for `extern "C"` declarations, `extern "C" fn(...)` function-pointer types, opaque raw pointers (`*void` / `*var void`), and emitted C code.

### 2.3 Literals & Identifiers
- **Identifier:** `[A-Za-z_][A-Za-z0-9_]*` (excluding reserved keywords).
- **Built-in Intrinsic / Attribute:** `@` followed immediately by an identifier (e.g., `@must_use`, `@size_of`, `@fields`, `@align`, `@repr`, `@compile_error`, `@print(val)`, `@print_kv(label, val)`).
- **Integer Literal:** Decimal (`42`, `1_000_000`), hex (`0xFF_u32`), binary (`0b1010_0101`), octal (`0o755`), with optional numeric type suffix (`i8`..`i128`, `u8`..`u128`, `isize`, `usize`).
- **Float Literal:** `3.14`, `1e-9`, `2.5e+4f64` (dot must be followed by an ASCII digit so `0..10` and `1.to_f64()` remain unambiguous).
- **Character Literal:** `'a'`, `'\n'`, `'\x7F'`, `'\u{1F600}'`.
- **String Literal:** `"..."` with escapes `\\`, `\"`, `\n`, `\r`, `\t`, `\0`, `\xNN`, `\u{...}`.

---

## 3. Core Semantics

### 3.1 Value Semantics & Parameter Passing Modes (Route A)
Every parameter in a function, method, or `subscript` signature has an explicit or default passing mode. Under **Route A** (`#613`), the legacy `in` parameter passing-mode keyword is removed and hard-rejected in favor of unified `x: T`:

| Mode | Syntax | Semantics | Call-Site Annotation |
| :--- | :--- | :--- | :--- |
| **Read-only borrow (default)** | `x: T` | Semantic read-only borrow (immutable view of caller's value). No copy required; callee cannot mutate or store a reference. Canonical parameter syntax omits any `in` or `let` modifier. | `f(x)` |
| **Exclusive mutable borrow** | `inout x: T` | Exclusive in-place mutable projection. Strictly **non-escaping**: cannot be returned, stored in a struct, or captured by an escaping closure. Law of Exclusivity forbids overlapping aliases at the call site. | `f(inout x)` |
| **Ownership transfer** | `sink x: T` | Moves ownership of `x` into callee. Caller's binding becomes uninitialized after the call and is excluded from scope-exit `Drop`. | `f(sink x)` |
| **Compile-time parameter** | `comptime N: usize` / `comptime T: Type` | Must be known at compile time; specialized/evaluated prior to codegen. | `f(64)` |

> **Removal of `in` parameter mode:** `in` remains a reserved keyword for `for x in iter` loops, while `in x: T` parameter syntax, `using(in ...)`, and `f(in x)` call-site annotations are removed and hard-rejected by the checker in favor of plain `x: T`.

**Lowering rules (Internal vs. FFI Boundaries):**
- **Internal Fermix functions:** The compiler transparently chooses pass-by-value vs. `const T * FMX_RESTRICT` for large read-only aggregates without requiring user-written `in` annotations.
- **`export "C"` / `extern "C"` FFI boundaries:** Explicit C ABI passing rules apply with **no hidden compiler-invented pointer indirection**:
  - Scalar and C-compatible value types pass by value by default (unchanged even for large structs).
  - When C expects a pointer, the Fermix signature must declare an explicit raw pointer (`*T` for `const T *`, `*var T` for `T *`), slice (`[T]`), `inout` (`T * FMX_RESTRICT`), or `@byref` (`const T * FMX_RESTRICT`) parameter.
  - **`@byref` read-only borrow:** `@byref x: T` on an `export "C"` struct parameter explicitly lowers to `const T * FMX_RESTRICT x` in both generated C headers (`export-h` / `--lib`) and C definitions, keeping `x.field` read syntax inside the function body (lowered to `x->field`) while rejecting mutations (`E1008`) and trapping on `NULL` under `--profile=audit`.
  - **Oversized by-value warning (> 4096 bytes):** When an `export "C"` function takes a non-`inout`, non-`@byref` struct parameter whose estimated ABI size exceeds `4096` bytes (`4 KiB`), the compiler emits a non-fatal warning on `stderr` recommending `@byref` or an opaque handle without failing compilation or altering the by-value ABI.

Local bindings:
- `let x: T = expr;` — immutable local value binding. The `: T` annotation may be omitted when the RHS type is uniquely determined (E1): struct literals (`let p = Point.{ x: 1, y: 2 };`), calls with an explicit concrete return type (`let n = count();`), suffixed literals (`let n = 42u64;`), explicit or inferred generic container calls (`let v = vec_new.[i64]();`), method-call results. Function parameters, return types, and ABI boundaries remain fully explicit.
- `var x: T = expr;` — mutable local value binding (eligible for `inout x` projections and assignments); the same E1 inference boundary applies. Note: Fermix uses `var` (and `*var T` for mutable raw pointers), never `let mut` or `*mut T`.
- Parameter modes are never inferred: default read-only parameters are written `x: T` (legacy `in` is removed and rejected at parameter declarations, `using(...)` bindings, and call sites; `let x: T` is a deprecated read-only alias), exclusive mutation as `inout x: T`, ownership transfer as `sink x: T`.

### 3.2 Deterministic `Drop`, `defer`, and `@must_use` (ADR-01)
- **Built-in `Drop` interface:**
  ```fermix
  interface Drop {
      fn drop(sink self: Self);
  }
  ```
- Any local binding whose type implements `Drop` (directly or transitively) and has not been moved out via `sink` or returned has its `drop` invoked deterministically in **LIFO (reverse declaration) order** on every scope exit (`return`, `fail`, `break`, or block end).
- `defer { ... }` / `defer expr;` executes in LIFO order interleaved with local `Drop` cleanups for untyped resources (file descriptors, locks, C handles).
- `@must_use` on a function or struct marks return values that must be bound, returned, or explicitly consumed; discarding a `@must_use` call result as a bare statement produces `E2005`.
- When a `resilient struct` implements `Drop`, `fermix-abi` sets `ValueWitnessFlags::HAS_DESTRUCTOR` and wires its `ValueWitnessTable.destroy_symbol` to invoke the concrete `Drop.drop` implementation.

### 3.3 Non-Escaping Borrowed Projections (`subscript` / `yield`, ADR-03)
Instead of `'a` lifetime annotations on return types, containers and views expose zero-copy borrowed projections via `subscript`:

```fermix
subscript at(self: RingBuf, idx: usize) -> i64
    where requires(idx < self.len)
{
    yield self.data[idx];
}

subscript at_mut(inout self: RingBuf, idx: usize) -> inout i64
    where requires(idx < self.len)
{
    yield inout self.data[idx];
}
```

- `yield expr` (immutable projection) and `yield inout place` (exclusive mutable projection) are valid **only** inside a `subscript` body (`E1009` if used elsewhere).
- `yield inout` requires the `subscript` to declare `-> inout T` and to target a mutable/projected place (`E1008` / `E1009`).
- A `subscript` projection is strictly non-escaping: its projected reference lives solely for the enclosing caller expression or statement and cannot be returned or stored in a struct (`E1004`).

### 3.4 Definition-Site Generic Verification & Interface Dispatch (ADR-02)
- **Definition-site checking:** Generic functions (`fn f[T](x: T) where T: Area`) are statically verified against their declared `where T: Interface` bounds **prior to monomorphization**. Calling a method on `T` that is not declared in any bound interface emits `E3008` even if `f` is never instantiated.
- **Explicit & inferred generic calls (E1):** Explicit type arguments in expression position are written `f.[T](x)` (ADR-11). When all type parameters can be uniquely deduced from argument types (e.g., `vec_push(inout s.metrics, m)` deducing `.[Metric]` from `Vec[Metric]`, or `hashmap_put(inout m, k, v)` deducing `.[K, V]`), callers may omit `.[T]`; explicit `.[T]` remains canonical whenever deduction is ambiguous or higher auditability is desired.
- **Existential dynamic dispatch:** An `interface` name may appear directly as a parameter type (`fn measure(shape: Area) -> i64`). At call sites, concrete types implementing `Area` coerce into a two-word witness fat pointer `{ data_ptr, vtable_ptr }` lowered to static vtables in MIR/C23.

### 3.5 Explicit Capabilities (`using`)
Functions requiring ambient resources declare them in a `using(...)` clause:

```fermix
fn submit_read(
    fd: i32,
    inout buf: Slice[u8],
) -> u64 ! IoError
    using(inout ring: IoRing, alloc: Allocator)
{
    ...
}
```

- Capability parameters support default read-only (canonical form omits any `in` or `let` modifier) and `inout` modes, and may be named (`ring: IoRing`) or anonymous (`Allocator`, `FFI`).
- **Named Value Capabilities (in scope for 1.0, `#615`):** Named value capabilities such as `using(inout c: Counter)` paired with explicit caller bindings `with(c = ctr)` (or anonymous `with(inout x)`) are explicitly in scope for 1.0 alongside type-indexed ambient capabilities (`Allocator`, `FFI`).
- Callers provide capabilities either implicitly from an enclosing `using(...)` scope or explicitly via a `with(...)` block.
- **Root Capability Injection (`main`):** Runtime capabilities declared on the host entrypoint `fn main(...) using(...)` (`IO`, `Alloc`, and `FFI`) are supplied via **Root Capability Injection** by the host/runtime—not as an ad-hoc entrypoint special case or implicit bypass. Callees receive only attenuated or delegated subsets via `using(...)` / `with(...)`. High-risk capabilities (`Mem`, `Asm`, `Spawn`) remain strictly explicit and are never injected implicitly, even into `main`.
- Low-level escape hatches are capability-scoped rather than monolithic (ADR-09, ADR-11): bare `raw { ... }` is forbidden (`E2006`); callers must name explicit raw capabilities (`raw(Mem)`, `raw(Asm)`, `raw(FFI)`, or comma-separated combinations such as `raw(Mem, Asm)`) and declare all matching `using(Mem)` / `using(Asm)` / `using(FFI)` capabilities on the enclosing function (`E2007`). `Mem` and `Asm` are never injected implicitly by the runtime, even into `main`.
- Thread spawning requires the explicit `Spawn` capability (`using(Spawn)`, ADR-12): spawning threads without `using(Spawn)` emits `E5002`. Alongside `Mem` and `Asm`, `Spawn` is never injected implicitly, even into `main`.
- **Architecture-Agnostic SIMD Capability (`using(Simd)`, `#639`, ADR-16):** The portable capability lattice decouples SIMD authorization from x86-specific `Avx2` to the architecture-agnostic `Simd` capability. `@cpu_has(...)` is retained strictly for target microarchitecture specialization with an always-correct scalar fallback; see Section 3.14.
- **Capability Set Aliases (E4):** Reusable capability bundles are declared without new keywords via `type KernelCaps = using(Mem, Asm, FFI);` (and may compose other capability aliases such as `type BareMetal = using(Mem, Asm); type Kernel = using(BareMetal, FFI);`). Expanding aliases inside `using(...)` preserves full `E2007`/`E5002` capability checking and call-graph propagation.
- **Unused Capability Strict Enforcement (`E2008`):** Every function/subscript that declares `using(...)` must consume each declared capability in its body or transitive call subtree (including expanded capability aliases). Any declared capability that is never used is always rejected at compile time with `E2008` plus a `hint:` naming the redundant capability/capabilities to remove; Fermix provides no global relaxed-mode opt-out.
- **Escaping `sink fn` Capture Boxing & Contravariant Capabilities (`E2001`):** Escaping `sink fn` closures with captures are heap-boxed only when the enclosing function declares `using(Alloc)` (including `IO`, `FsCap`, and `NetCap` capability tracking); missing `Alloc` is rejected in hosted and freestanding profiles rather than silently dropping captures. Capabilities required by `sink` parameters/local `Drop` values, closure-level `using(...)` clauses, and generic `impl` methods dispatched through `dyn Interface` must be declared by the enclosing function or covered contravariantly by the interface method or `dyn Interface using(...)` clause.
- **Unified Closures (Non-Escaping Stack & Escaping `sink fn`, E2):** Both stack closures and escaping owned closures share one unified syntax: `fn(params) [-> R] [! E] [using(...)] (=> expr | { ... })` for non-escaping stack closures and `sink [captures] fn(params) [-> R] [! E] [using(...)] (=> expr | { ... })` for escaping owned closures. Empty parameter lists are written `fn()`, single-expression bodies use `=> expr`, block bodies use `{ ... }`, and omitting `-> R` is equivalent to `-> unit` (`-> ()` accepted as an empty-tuple compatibility spelling). Non-escaping stack closures (including arbitrarily nested closures lowered in post-order through F-Core) capture outer locals and enclosing closure parameters by MVS value snapshot into a stack-allocated environment fat pointer (`FmxClosure`) with zero heap allocation and zero `'a` lifetime annotations; returning a stack closure, storing `fn(...)` in a `struct` field, or capturing `inout`/slice/fixed-array bindings by value is rejected with `E1004`. Malformed closure expressions and unsupported pipe closures (`|x| ...`) are rejected at `check` time with `E1007`.

### 3.5.1 Method-Call Syntax (`.inout.` / `.sink.`, E2 Option A)
Fermix supports strictly left-associative postfix method-call syntax on receiver expressions. Method calls bind **exclusively** to methods declared by an `impl` block or an `interface` (including generic `where T: Interface` and `dyn Interface` dispatch); they never fall back to free-function name concatenation (zero C23 backend or ABI overhead):

| Syntax | Receiver mode | Binding | Canonical C23/ABI effect |
| :--- | :--- | :--- | :--- |
| `expr.method(args...)` | read-only borrow | `impl` / interface method | Passes receiver by read-only value; no hidden mutation. |
| `expr.inout.method(args...)` | exclusive mutable borrow | `impl` / interface method with `inout` receiver | Explicit call-site `inout` pointer/reference; preserves MVS auditability. |
| `expr.sink.method(args...)` | ownership transfer | `impl` / interface method with `sink` receiver | Explicit ownership move; source binding becomes uninitialized. |

- Arbitrary left-associative receiver chains are supported before the method suffix (e.g., `a.items[i].inout.bump(m)` invoking an `impl`/interface method).
- **Legacy `<type>_<method>` free-function concat sugar is retired (`#833`):** a method call whose receiver has no matching `impl`/interface method is rejected at `check` time with `E1007` (`legacy \`<Type>_<method>\` concatenated free-function method-call sugar is retired`) and a `help:` fix-it hint naming the `impl <Type> { fn <method>(...) }` declaration or direct free-function call. The former `Vec[T]` + `push` -> `vec_push`, `HashMap[K, V]` + `put` -> `hashmap_put`, `StrView` + `len` -> `strview_len` fallback is removed; call the free functions directly (e.g., `vec_push(inout v, x)`, `vec_len(v)`, `hashmap_get(m, k)`) or declare an `impl`/`interface` method.
- Omitting a required `.inout.` or `.sink.` receiver mode on a mutating/consuming method, or supplying `.inout.` / `.sink.` to a method whose receiver parameter is not `inout` / `sink`, is rejected with a deterministic `E1007` diagnostic.
- Generic type-parameter receivers bound by an interface (`where T: Interface`) and `dyn Interface` receivers dispatch through interface vtables and are unaffected by the concat retirement.

### 3.5.2 Pure Math Operator Overloading (`E1006`)
Fermix permits **pure, value-type-only operator overloading** for a fixed set of predefined mathematical, bitwise, and comparison operators—without custom operator tokens, precedence overrides, or hidden side effects:
- **Supported operators:** binary arithmetic `+` (`add`), `-` (`sub`), `*` (`mul`), `/` (`div`), `%` (`rem`); unary negation `-` (`neg`); binary bitwise `&` (`and`), `|` (`or`), `^` (`xor`); and binary comparisons `==` (`eq`), `!=` (`ne`), `<` (`lt`), `<=` (`le`), `>` (`gt`), `>=` (`ge`). Overloads are declared inside an inherent `impl Type { ... }` or `impl Interface for Type { ... }` block.
- **Hard purity & value-type invariants (enforced at `check` time with `E1006`):**
  - Target and operand types must be inline value types; duplicate overloads for the same `(Type, op)` pair are rejected.
  - All parameters must be passed strictly by value (no `inout` or `sink` modes); binary operators take exactly 2 parameters and unary `neg` takes exactly 1.
  - Operator implementations must be **strictly pure**: declaring any `using(...)` capability (such as `Alloc`, `IO`, or `Mem`) is rejected with `E1006`.
  - Arithmetic and bitwise operators must return the declaring value type; comparison operators must return `bool`.

### 3.6 Register Error Returns (`! ErrorType`)
Functions that can fail declare `! ErrorType` immediately after the return type (canonically `-> unit ! ErrorType`, or after the parameter list when returning `unit`; `-> () ! ErrorType` is accepted as an empty-tuple compatibility spelling for ABI v1.0.0):
- **ABI:** Lowered to a tagged multi-register return value, never heap-allocated and never unwound.
- **Returning errors:** `fail err_expr;` exits on the error path; `return val;` exits on the success path.
- **Propagation & handling:** Postfix `?` propagates errors; `expr catch err => { ... }` or `expr catch fallback` handles errors inline (ADR-11). Unhandled fallible values produce `E2002`.
- **Hot/cold branch codegen (ADR-13):** C23 codegen wraps `?` error-tag checks in `FMX_LIKELY` / `FMX_UNLIKELY` backed by `__builtin_expect_with_probability(!!(x), 1|0, 0.9999)` (with graceful fallback to `__builtin_expect`), keeping the `Ok` hot path straight-line and outlining the `Err` path cold rather than emitting branchless `cmov` speculation.

### 3.7 Dual-Track Contracts (`where`, ADR-04)
`where` clauses attach both **type bounds** and **value contracts** to functions, subscripts, structs, enums, interfaces, and `impl` blocks. Canonical contract predicates always use parentheses (`where requires(x > 0)`, `where static requires(x > 0)`, `where ensures(result >= 0)`, `invariant(i <= n)`); `fermix-fmt` normalizes legacy unparenthesized predicates to this form:

- `T: InterfaceA + InterfaceB` — interface bound on type parameter `T` (checked at definition site and instantiation site).
- `requires(<bool_expr>)` — **prove-or-trap** precondition: statically eliminated when proven by the interval/relational domain, lowered to a deterministic runtime trap when `Unknown`, and rejected at compile time (`E3004`) when statically `Violated`.
- `static requires(<bool_expr>)` — **compile-time-mandatory** precondition: **must** be statically proven (`Proven`); if `Unknown` emits `E3007`, if `Violated` emits `E3004`. Never silently degrades to a runtime check.
- `ensures(<bool_expr>)` / `static ensures(<bool_expr>)` — postconditions checked on normal return (same dual-track semantics).
- `invariant(<bool_expr>)` — data-type or loop invariant maintained across public operations or loop iterations.
- **Bitwise mask interval narrowing (ADR-13):** For any pure integer expression `x` and compile-time constant `c >= 0`, F-Core narrows `x & c` to `[0, c]` both inline and across immutable `let` bindings (e.g., `let idx = (base + i + 13) & 255; arr[idx]`), statically discharging bounds checks on fixed-size arrays `[T; N]` and slices `[T]` constrained by `where requires(arr.len == N)` / `where requires(arr.len >= N)` whenever `c < N`.

**Multi-line `where` Clause Formatting (`fermix-fmt` / `fermix fmt`):**
- Single short bounds or contracts may stay inline on the `where` line indented by 4 spaces beneath the function/subscript/type header (as in §3.3).
- When a `where` clause has multiple bounds or contract predicates, break after `where` and place **one predicate per line** indented by 4 spaces relative to `where` (8 spaces total for top-level declarations), using trailing commas on each item; keep the opening `{` on its own line at column 0:
  ```fermix
  fn copy_window[T](
      src: [T],
      inout dst: [T],
      n: usize,
  ) -> unit
      where
          T: Copy,
          requires(n <= src.len),
          requires(n <= dst.len),
          ensures(dst.len >= n),
  {
      ...
  }
  ```

### 3.8 Memory Layouts, FFI & ABI Boundaries
- `struct Foo { ... }` — **Internal layout:** compiler may reorder fields, pad, or scalar-replace freely; cannot cross an `export module ... abi(...)` public boundary by value.
- `frozen struct Foo { ... }` — **ABI-frozen layout:** exact C-compatible field order, size, and alignment are locked into the ABI contract and verified via C23 `static_assert`.
- `resilient struct Foo { ... }` — **ABI-resilient layout:** fields may be added or reordered in future minor ABI revisions; cross-module callers access size/offsets/destructors through `"FMX1"` `ValueWitnessTable` symbols. Passing a `resilient struct` by value across `extern "C"` / `export "C"` emits `E4001`.
- `enum` / `frozen enum` / `resilient enum` — algebraic sum types with dot-qualified variants (`Enum.Variant`, ADR-11) and exhaustive `match` (`E3005`).
- Raw pointer types use `*T` (read-only raw pointer) and `*var T` (mutable raw pointer, ADR-11), usable only within `raw(Mem)` capability scopes.
- `&` is strictly the binary bitwise AND operator; raw pointer creation, integer↔pointer conversion, and MMIO volatile memory access are confined to explicit `raw(Mem)` intrinsics (requiring both an enclosing `raw(Mem) { ... }` block and caller `using(Mem)` via `E2007`):
  - `@ptr_of(x) -> *T`: takes a read-only raw pointer to `x`.
  - `@ptr_mut(inout x) -> *var T`: takes a mutable raw pointer to a mutable place `x`, enforcing `inout` mutability (`E1008`) and exclusivity (`E1003`).
  - `@int_to_ptr.[*T](addr) -> *T` / `@int_to_ptr.[*var T](addr) -> *var T` (and shorthand `@int_to_ptr.[T](addr) -> *T`): converts an integer address to a raw pointer.
  - `@ptr_to_int(p) -> usize`: converts a raw pointer `*T` or `*var T` to a `usize` address.
  - `@volatile_read.[T](ptr) -> T`: performs a volatile MMIO read of `T` from `*T` or `*var T` (emitted as `(*(volatile <C_T>*)(ptr))`).
  - `@volatile_write.[T](ptr, val) -> unit`: performs a volatile MMIO write of `val: T` through `*var T` (emitted as `(*(volatile <C_T>*)(ptr) = (val))`).
- Casting between any integer type and any raw pointer type (`*T` / `*var T`) via `as` is forbidden (`E1006`); use `@int_to_ptr` / `@ptr_to_int` inside `raw(Mem)` instead.
- `export module pkg.path abi("1.0");` — versioned Fermix ABI module boundary.
- `export "C" fn ...` / `export abi("1.0") fn ...` — exported symbol linkage (`"C"` = unmangled C ABI; `abi("1.0")` = versioned SHA-256 mangled Fermix ABI).
- `extern "C" fn ...;` — foreign C ABI declaration (must terminate with `;`, no body).
- `import-h` translates C headers fail-closed: bitfields, packed/aligned/`#pragma pack` records, unions/anonymous nested records, flexible array members, and unrecognized C types are rejected with diagnostics instead of emitting corrupted layouts; 64-bit integer macros preserve accurate widths, and clang is invoked with `--` before input paths plus unique temporary files.

### 3.9 Compile-Time Evaluation (`comptime`)
- `comptime fn`, `comptime const`, `comptime { ... }`, `comptime if`, `comptime for` execute deterministically under explicit fuel and recursion limits.
- Stage-1 (`fermix`) defaults to a generous `1_000_000`-step compile-time fuel budget and accepts `--comptime-fuel=<N>` / `--comptime-fuel <N>` (positive integer) on `check`, `emit`, `build`, `run`, and `test`, emitting `E0401` (in both text and `--format=json` diagnostics) when exhausted.
- **Bounded Compile-Time Struct Field Introspection (`comptime for f in @fields[T]`):** Reusing the reserved `@fields` intrinsic (§3.2) and existing `comptime for` syntax (zero new keywords, zero RTTI, zero hidden heap):
  - **Descriptor properties & field access:** For a concrete `struct` type `T`, `comptime for f in @fields[T] { ... }` iterates `T`'s fields in declaration order. Inside the loop body, the compile-time descriptor `f` exposes `f.index` (`usize`, zero-based declaration order), `f.name` (compile-time `str` literal holding the field identifier), `f.offset` (`usize`, equivalent to `offsetof(T, field)`), and `f.size` (`usize`, equivalent to `sizeof(field_type)`). Field values are read with `@field(val, f)` and mutated with `@field(inout val, f) = expr` (normal MVS `inout` exclusivity/mutability rules apply: `E1003`/`E1008`; field type mismatches emit `E1006`).
  - **Static safety & fuel bounds:** `T` MUST be a concrete, visible `struct` declaration (module-local or imported). Unknown types, non-`struct` types (enums, interfaces, primitives), generic type parameters, and opaque `resilient struct` types (to preserve `"FMX1"` ABI resilience) are hard-rejected by `fermix check` with `E0402`. Using `@fields` or descriptor properties outside a `comptime for` field-introspection loop is likewise rejected with `E0402`. Unrolling obeys the existing `comptime` fuel budget (`--comptime-fuel=<N>`, default `1_000_000`; exhaustion emits `E0401`); unbounded expansion is forbidden.
  - **Zero runtime / ABI cost:** `@fields[T]` is fully expanded and constant-folded prior to codegen; it emits no RTTI metadata, performs no heap allocation, and does not change C23 codegen, struct layout, or the `"FMX1"` ABI in any way.

### 3.10 Memory Safety & Zero-Data-Race Concurrency (ADR-12, ADR-13)
Fermix enforces spatial, temporal, and concurrency safety across three lines of defense without `'a` or `'static` lifetime annotations:
- **Deterministic Signed Wrapping (Flag-Independent `fmx_wrap_*` Helpers):** Ordinary signed integer (`i8`, `i16`, `i32`, `i64`, `isize`) `+`, `-`, `*`, `/`, `%`, unary `-`, and `+=`/`-=` compound assignments lower directly to portable unsigned-arithmetic inline wrapping helpers (`fmx_wrap_*`, with `MIN / -1` and div-by-zero guards), guaranteeing deterministic two's-complement wraparound with zero C signed-overflow undefined behavior across C23/C99/C89 even when compiled without `-fwrapv`. (`-fwrapv` remains a harmless defense-in-depth flag when passed by `fermix build`.)
- **Default Bounds-Checked Array & Slice (`[T]`) Indexing:** Both fixed-size array indexing and dynamic slice (`[T]`) indexing are bounds-checked by default, emitting a deterministic runtime `fermix_trap` unless statically proven in-bounds (including via bitwise mask interval narrowing `x & c` -> `[0, c]`). Stage-1 static checking additionally enforces flow-sensitive `sink` move tracking (`E1002`) and field-level `inout` non-aliasing (`E1003`).
- **Zero-`raw(FFI)` RAII Standard Library (`std/sync.fmx`, `std/collections.fmx`):** All `extern "C"` declarations and `raw(FFI)` blocks are encapsulated inside audited stdlib modules with deterministic `impl Drop` cleanup. `std/sync.fmx` provides `Send` RAII handles (`AtomicI64`, `MutexI64`, `ChannelI64`, `JoinHandle`) and non-`Send` scoped `MutexGuardI64` (auto-unlocking on drop); `std/collections.fmx` provides owned RAII `SafeString` and `VecI64` holding raw pointers directly (making them automatically non-`Send`), eliminating `raw(FFI)` and manual `*_free` calls in business code.
- **Scoped `parallel { ... }`, Auto-`Send`, & Explicit `using(Spawn)`:** Pure value types and audited sync handles (`AtomicI64`, `MutexI64`, `ChannelI64`, `JoinHandle`) are `Send`; transferring values across thread boundaries requires explicit `sink` ownership transfer. All cross-thread transfer calls (`fmx_thread_spawn_i64`, `spawn_*`, `scoped_spawn`, `fmx_chan_send`, `chan_send`) reject non-`Send` values (`*T`, `*var T`, `SafeString`, `VecI64`, `MutexGuardI64`, and pointer-bearing or non-`Send` structs) with `E5001`. Spawning threads or entering scoped `parallel { ... }` structured concurrency blocks requires explicit `using(Spawn)` (`E5002`, never implicitly granted to `main`).

### 3.11 Embedded Primitives, Three-State Arithmetic & Compilation Profiles
- **Three-State Explicit Arithmetic Intrinsics (Canonical Short Names Only):** Fixed-width integer overflow semantics are expressed exclusively through pure builtin intrinsics with explicit type argument `T ∈ { i8, i16, i32, i64, u8, u16, u32, u64 }` (`E1006` otherwise; no extra operator tokens; removed long-name aliases `@saturating_*` and `@wrapping_*` are rejected with `E1005`), emitting portable C89/C99/C23 inline helpers with **zero signed-overflow undefined behavior** (via unsigned modular arithmetic and pre-operation range checks, even without `-fwrapv`):
  - *Saturating*: `@sat_add.[T](a, b) -> T`, `@sat_sub.[T](a, b) -> T`, `@sat_mul.[T](a, b) -> T`, `@sat_clamp.[T](x, lo, hi) -> T`.
  - *Wrapping*: `@wrap_add.[T](a, b) -> T`, `@wrap_sub.[T](a, b) -> T`, `@wrap_mul.[T](a, b) -> T`.
  - *Checked*: `@checked_add.[T](a, b, inout out) -> bool`, `@checked_sub.[T](a, b, inout out) -> bool`, `@checked_mul.[T](a, b, inout out) -> bool`, `@checked_div.[T](a, b, inout out) -> bool` (returns `true` on exact result; returns `false` on overflow, division by zero, or signed `T::MIN / -1` without UB; enforces `inout` mode `E1007`, mutability `E1008`, and non-aliasing `E1003`).
- **Built-in Output Intrinsics (`@print` / `@print_kv`):** Output built-ins have strict fixed arities — `@print(val)` accepts exactly one argument and prints `val`; `@print_kv(label, val)` accepts exactly two arguments (`label` and `val`) and prints `label = val` using the value's canonical type. Passing any other argument count to either built-in is a compile-time `E1007` error; there is no variadic `@print` or arity-based overloading. *(Stage-1 note: full `using(IO)` enforcement on `@print_kv` remains tracked under `#549`.)*
- **Compact Packed Bitfields (`@bitfield` / `@bits` / `@bf_get` / `@bf_set`):**
  - `@bitfield(T)` structs (`T ∈ { u8, u16, u32, u64 }`) with `@bits(offset, width)` field annotations statically reject out-of-range offsets/widths, overlapping field ranges, and out-of-width constant initializers (`E3003`).
  - `@bf_get.[T](raw, offset, width) -> T` and `@bf_set.[T](raw, offset, width, val) -> T` perform deterministic shift/mask bitfield access with static offset/width and constant-value bounds checks (`E3003`), projecting bit-width range propositions to Lean 4 under `--profile=verify`.
- **Typed MMIO Register Abstractions (`@mmio` / `@mmio_read` / `@mmio_write`):**
  - Top-level `@mmio(addr, RO | WO | RW) const REG: T = 0;` and local `@mmio.[T](addr, RO | WO | RW) -> usize` bind fixed-width unsigned registers (`u8`/`u16`/`u32`/`u64`, `E1006`).
  - `@mmio_read` and `@mmio_write` require `raw(Mem)` + `using(Mem)` (`E2007`), emit fixed-width `volatile` reads/writes, and statically reject writes to `RO` registers and reads from `WO` registers (`E1008`).
- **Native Inline Assembly (`@asm(...)`), Multiline `\\` Assembly Literals, & Immediate Constraints (`"i"` / `"N"`):**
  - `@asm("template")` and `@asm("template", out("=r", dst), in("r", src), inout("+r", acc), clobber("memory"), clobber("cc"))` lower directly to strict-ISO-safe GNU extended inline assembly (`__asm__ __volatile__(...)`).
  - Consecutive `\\...` multiline raw assembly literal lines inside `@asm(...)` or `@global_asm(...)` are joined with `\n` and C-escaped automatically so multi-instruction stubs (`isr_stub`, `fmx_context_switch`) avoid manual `\n` escapes.
  - `@asm(...)` must appear inside an enclosing `raw(Asm)` block (in a function declaring `using(Asm)`, `E2007`); template arguments must be string literals or `\\` multiline assembly literals (`E1006`), constraint/clobber arguments must be string literals (`E1006`), and `out(...)`/`inout(...)` target bindings must be mutable `var` places (`E1008`).
  - Compile-time immediate input operands `in("i", CONST_EXPR)` and `in("N", PORT_CONST)` are validated via F-Core constant evaluation (`E1006` if non-constant or used in `out`/`inout`; `E3003` if `"N"` is outside `0..=255`) and constant-folded into GCC/Clang extended assembly immediate operands for x86_64 `inb`/`outb` and MSR intrinsics.
- **Top-Level Global Assembly (`@global_asm(...)`):**
  - Module-level `@global_asm("...")` (or multiline `\\` assembly literal, optionally wrapped in top-level `raw(Asm) { ... }` or `comptime { ... }` and with optional `using (Asm)`) emits file-scope `__asm__("...");` in C source files (omitted from `.h` headers).
  - `@global_asm(...)` accepts a single template argument with no operand clauses (`E1006`), is forbidden inside function bodies (`E1006`), and top-level `raw(...)` wrappers around `@global_asm` must specify `Asm` (`E2007`).
- **Stage-1 Ergonomic Expressiveness (Tagged Enums, Range/Slice `for`-Loops, Shorthand & Tuples):**
  - **Tagged `enum` Payloads & Exhaustive `match` Destructuring:** `enum` declarations support mixed unit, tuple (`Key(u32)`, `Pair(i64, i64)`), and struct (`Mouse { x: i32, y: i32 }`) variants lowered to C23 tagged unions (`enum Name_Tag` + `struct Name { enum Name_Tag tag; union { ... } payload; }`), preserving pure unit-enum ABI layout unchanged. Canonical `Enum.Variant` construction (`Event.Key(code)`, `Input.Mouse.{ x, y }`) and `match` destructuring (`Event.Key(code)`, `Input.Mouse { x, y }`, `Input.Scroll { dx: sx, dy: _ }`, `_`) are verified for exhaustiveness (`E3005`); legacy `::` paths and dotless struct/variant construction (`Type { ... }`, `Enum.Variant { ... }`) are rejected under the LL(2) core + bounded LL(3) grammar (`E1005`).
  - **Range & Collection `for`-Loops with BCE Proof Propagation:** `for i in lo..hi` (exclusive), `for i in lo..=hi` (inclusive), `for item in coll`, and `for (i, item) in coll` (over slices `[T]` and fixed arrays `[T; N]`) propagate proven `0 <= i < len` / `0 <= i <= C` index facts into the loop body to eliminate redundant `fmx_idx_check` runtime bounds traps.
  - **Safe Bulk Slice Intrinsics (`@copy_slice`, `@move_slice`, `@fill_slice`):** `@copy_slice(inout dst, dst_off, src, src_off, len)`, `@move_slice(inout dst, dst_off, src, src_off, len)`, and `@fill_slice(inout dst, dst_off, len, val)` perform a single overflow-safe entry bounds check (`off >= 0 && len >= 0 && off <= slice.len && len <= slice.len - off`, trapping with `FMX_TRAP_OOB` on violation) and lower to freestanding-safe `__builtin_memcpy` / `__builtin_memmove` / `__builtin_memset` (or auto-vectorizable scalar fill loop) with zero libc dependency. Checker enforces exact arity (`E1007`) and mutable `inout` destination (`E1007`/`E1008`).
  - **Dominated Interval-Guard BCE:** Enclosing `if` guards (`base + n <= slice.len`, `n + base <= slice.len`, `base <= slice.len && n <= slice.len - base`) and early-exit guards (`if base + n > slice.len { return/fail/break; }`) with non-negative `base` propagate interval bounds into dominated `for i in 0..n` and bounded `while i < n` loops, eliminating `fmx_idx_check` on `slice[base + i]` / `slice[i + base]` whenever `base`, `n`, and `i` are unmutated inside the loop.
  - **Struct Field Shorthand & Tuple Destructuring:** Struct literals (`Point.{ x, y }`, `Point.{ x, y: 20 }`, `.{ x, y }`) and struct enum variants (`Input.Mouse.{ x, y }`) desugar shorthand fields to `.field = field`. Basic 2- and 3-tuples `(T1, T2)` / `(T1, T2, T3)` lower to deduplicated `FmxTuple_*` C23 structs with `.0`/`.1`/`.2` indexing and `let (a, b) = expr;` / `let (a, _) = expr;` destructuring (clean under `-Werror=unused-variable`).
- **Error-Path Scoped Cleanup (`errdefer`):**
  - `errdefer { ... }` and single-statement `errdefer stmt;` register lexically-scoped cleanup actions that execute in LIFO order (interleaved with `defer` and `Drop`) **only** on error exits (`fail expr;` or `?` error propagation), and are skipped on normal `return` or normal block exit.
  - `errdefer` is statically restricted to fallible functions (`-> T ! E`; rejected in non-fallible functions with a line-numbered `E1006` diagnostic).
- **Calling Conventions (`@calling_conv("ms_abi")`, `extern "efiapi"`, `export "efiapi"`):**
  - `@calling_conv("ms_abi")` (or `"efiapi"` / `"C"`) on `fn`, `export "C" fn`, and `extern "C" fn`, as well as `extern "efiapi" fn` / `export "efiapi" fn` shorthands, emit the guarded `FMX_MS_ABI` macro (`__attribute__((ms_abi))` under GCC/Clang, empty fallback otherwise) across C23/C99/C89 and freestanding headers; unknown calling conventions are rejected (`E1006`).
- **Compile-Time Binary Embedding (`@embed_bytes("relative/path")`):**
  - `@embed_bytes("relative/path")` embeds a binary file at compile time as a read-only `[u8]` slice backed by `static const uint8_t` storage, resolved safely relative to the source file's directory; absolute paths, `..` directory traversal, and missing files are rejected with line-numbered `E3004` diagnostics.
- **Bare-Metal Layout & Linker Attributes (`@section`, `@align`, `@packed`, `@interrupt`, `@naked`, `@used`, `@weak`, `@link_name`):**
  - `@section(".text.boot")` on `fn`, `const`, and `static var` lowers to `__attribute__((section("...")))` (string literal required, `E1006`).
  - `@align(N)` on `fn`, `struct`, `const`, and `static var` lowers to `__attribute__((aligned(N)))` with static positive power-of-two validation (`E3003`).
  - `@packed` on `struct` (no arguments permitted, `E1006`) emits `FMX_PACKED` (`__attribute__((packed))` under GCC/Clang, portable macro fallback) in both emitted C sources and `export-h` / `emit --lib` headers, eliminating inter-field padding and setting struct alignment to `1`.
  - `@interrupt` on `fn` lowers via the guarded `FMX_INTERRUPT` macro (`__attribute__((interrupt))` on bare-metal targets with target-safe override support).
  - `@naked` on `fn` (no arguments permitted, `E1006`; valid only on `fn`, `E1006`) lowers via the portable `FMX_NAKED` macro (`__attribute__((naked))` on GCC/Clang) with `FMX_MAYBE_UNUSED` parameters and zero C prologue/epilogue statements. `@naked` functions must declare `using(Asm)` (`E2007`) and their body must consist exclusively of one or more `raw(Asm) { @asm(...); }` statements (rejecting local variables, `return`, and other C statements with line-numbered `E1006` diagnostics).
  - `@used` (no arguments, `E1006`) emits `FMX_USED` (`__attribute__((used))`) on `fn`, `const`, and `static var`.
  - `@weak` (no arguments, `E1006`) emits `FMX_WEAK` (`__attribute__((weak))`) with non-`static` linkage on `fn` and `static var`.
  - `@link_name("sym")` (non-empty string literal required, `E1006`) emits `FMX_LINK_NAME("sym")` (`__asm__("sym")`) on function prototypes, `extern`/`export` declarations, `const`, and `static var` to override the emitted linker symbol name cleanly under `-Wall -Wextra -Werror`.
- **Module-Level Mutable Static Storage (`static var`) & External Linker Symbols (`extern "C" static`):**
  - `[pub | export "C"] static var NAME: TYPE [= EXPR];` declares file-scope mutable static storage (with optional `@section(...)`, `@align(...)`, fixed-size arrays `[T; N]`, and `@zeroed` zero-initialization); non-exported declarations emit `static` internal linkage, while `pub`/`export "C"` declarations emit external linkage and matching `extern` declarations in C headers (`emit --lib` / `export-h`).
  - `extern "C" static [var] NAME: TYPE;` declares external C or linker-script symbols (zero-length `[T; 0]` arrays lower to ISO C `extern T NAME[];`).
  - Accessing a mutable `static var` (or `extern "C" static var`) outside an enclosing `raw(Mem)` block (in a function declaring `using(Mem)`) or `@atomic_*` intrinsic is statically rejected (`E2007`), preserving pure-function and `const` guarantees.
- **Compile-Time Layout Intrinsics (`@offset_of`, `@alignof`):**
  - `@offset_of(Type, field)` / `@offset_of.[Type](field)` lowers to `((size_t)offsetof(Type, field))` returning `usize`.
  - `@alignof(Type)` / `@alignof.[Type]()` lowers to `((size_t)FMX_ALIGNOF(Type))` (`_Alignof(Type)` on C11/C23 and `offsetof(struct { char c; T x; }, x)` on C89/C99) returning `usize`.
  - Both intrinsics are valid in module-level `const` initializers and runtime expressions across C23, C99, C89, and `--profile=freestanding`.
- **Explicit Atomic Memory Orderings (`@atomic_fence`, `@atomic_load`, `@atomic_store`, `@atomic_fetch_add`):**
  - Ordering identifiers `Relaxed`, `Acquire`, `Release`, `AcqRel`, and `SeqCst` (`E1006` on invalid ordering) lower directly to compiler built-ins (`__atomic_thread_fence`, `__atomic_load_n`, `__atomic_store_n`, `__atomic_fetch_add` with `__ATOMIC_*` constants) requiring zero `<stdatomic.h>` or C runtime glue in `--profile=freestanding`.
- **Bounded Loops (`loop(max = N)`), `@no_recursion`, & Static Budgets:**
  - `loop(max = N) { ... }` requires a strictly positive compile-time constant integer `N > 0` (`E3003`), allows `break`/`continue` with guaranteed iteration-counter progression, and exports Lean 4 ranking-function termination obligations (`--profile=verify`).
  - `@no_recursion` statically verifies that a function participates in no direct or mutual call-graph recursion cycle (`E3004`).
  - `@flatten` marks a function for zero-overhead abstraction flattening (`FMX_FLATTEN` / `__attribute__((flatten))`) and enforces the 5-blocker structural flatten audit at compile time (`E6001`: address escape, unproven raw pointer aliasing, unresolved indirect calls, unguarded/wrapping index intervals, non-pure effects or residual runtime asserts, and >64-byte struct/array pass-by-value parameters without explicit pointer/slice/`inout` lowering), with machine-verifiable `fmx-tv-v3` `flatten-audit` witnesses (`fermix emit-tv --mode=flatten-audit`).
  - Exported C headers (`export-h` / `emit --lib`) emit machine-readable `FMX_STATIC_BUDGET(<fn>)`, `#define FMX_MAX_LOOP_ITERS_<fn>`, and `#define FMX_EST_STACK_BYTES_<fn>` macros for bounded and `@no_recursion` `export "C"` functions.
- **First-Class Compilation Profiles & C Standards (`--profile` & `--c-std`):**
  - `--profile=hosted` (default) emits standard hosted C with diagnostic trap messages.
  - `--profile=freestanding` omits `<stdio.h>`/`<stdlib.h>`/`<string.h>`, exposes the pluggable C ABI symbol `void fermix_trap_code(uint32_t trap_code)` (distinct from hosted `fermix_std.h` `void fermix_trap(const char *msg)`) (with compile-time `FMX_TRAP(code)` macro override support), and defines canonical trap codes `FMX_TRAP_OOB = 1`, `FMX_TRAP_CONTRACT = 2`, `FMX_TRAP_UNREACHABLE = 3`, `FMX_TRAP_AUDIT = 4`, and `FMX_TRAP_ARITH = 5`.
  - `--profile=audit` injects non-elidable boundary checks (null pointers/slices, unsigned enum discriminant bounds, and `where requires`/`static requires` assertions trapping with `FMX_TRAP_AUDIT = 4`) at every `export "C"` entry point.
  - `--profile=verify` (and `emit-lean`) projects `AbiModule` data models, `where` contracts, arithmetic/bitfield invariants, and bounded-loop termination theorems into standalone zero-dependency Lean 4 files emitting `lean_obligation_schema` (`fmx-lean-v1`) obligations bridged under `fermix-formal` `lean_bridge_schema` (`fmx-lean-v2`).
  - `--c-std=c23 | c11 | c99 | c89` selects orthogonal C emission compatibility (`FMX_RESTRICT`, `FMX_INLINE`, `FMX_MAYBE_UNUSED`, `FMX_ALIGNOF`, `FMX_NORETURN`, C11 `<stdatomic.h>` / `_Static_assert` / `{0}` zero-init, C89 declaration hoisting, and `<stdbool.h>` C89 guard).

### 3.12 ABI v1.0.0 (`1.0.0`) Contract Specification
> **Status: Beta (`ABI v1.0.0` / `1.0.0`)** — All C/Rust ABI contracts below (including opaque `"FMX1"` resilient VWT headers, fallible `! E` result lowering, and versioned symbol mangling) are stabilized for external review and cross-toolchain (`LP64` & `ILP32`) verification prior to the final ABI v1.0 GA freeze.

All external interface projections (`export-h`, `emit --lib`, and `bindgen-rust`) derive from the single `AbiModule` SSOT in Stage-1 (with archived Stage-0 reference) and adhere to the following `ABI v1.0.0` rules:

1. **`export "C"` Scalar Type Mappings (`ILP32` & `LP64`):**

   | Fermix Type | C ABI Type (`<stdint.h>` / `<stddef.h>` / `<stdbool.h>`) | Rust FFI Type | Width (ILP32) | Width (LP64) |
   | --- | --- | --- | --- | --- |
   | `bool` | `bool` (`fmx_bool` / `unsigned char` guard in C89) | `bool` | 1 B | 1 B |
   | `i8` / `u8` | `int8_t` / `uint8_t` | `i8` / `u8` | 1 B | 1 B |
   | `i16` / `u16` | `int16_t` / `uint16_t` | `i16` / `u16` | 2 B | 2 B |
   | `i32` / `u32` | `int32_t` / `uint32_t` | `i32` / `u32` | 4 B | 4 B |
   | `i64` / `u64` | `int64_t` / `uint64_t` | `i64` / `u64` | 8 B | 8 B |
   | `f32` / `f64` | `float` / `double` (IEEE 754) | `f32` / `f64` | 4 B / 8 B | 4 B / 8 B |
   | `isize` / `usize` | `ptrdiff_t` / `size_t` (never hardcoded 64-bit) | `isize` / `usize` | 4 B | 8 B |
   | `*T` / `*var T` | `const T *` / `T *` | `*const T` / `*mut T` | 4 B | 8 B |

2. **`frozen struct`, Standard C-Layout `struct`, & Fixed Arrays `[T; N]`:**
   - `frozen struct` (and `pub struct` exported across `export "C"`) emits a C `typedef struct` preserving exact declaration field order with target C ABI natural alignment and tail padding; `[T; N]` embeds inline as `C_T field[N]` (`[T; N]` in Rust `#[repr(C)]`), and in function parameter position emits `const C_T param[N]` (or `C_T param[N]` for `inout [T; N]`) with `N > 0` enforced at check time (`E1006`). Rust `unsafe extern "C"` declarations decay fixed-array parameters to `*const T` / `*mut T` while safe wrappers accept `[T; N]` / `&mut [T; N]`.
   - `@packed` frozen structs project to `#[repr(C, packed)]` in `bindgen-rust`; empty frozen structs occupy 1 byte in both C (`uint8_t _empty;`) and Rust (`pub _empty: u8`), and `fn(...)` closure parameters project to the target-pointer-dependent (`2 * sizeof(void *)`: `16 B` on `LP64`, `8 B` on `ILP32`/`wasm32`) `#[repr(C)] pub struct FmxClosure { pub fn_ptr: Option<unsafe extern "C" fn()>, pub env: *mut c_void }`.
   - Structs composed exclusively of naturally-aligned fixed-width scalars and fixed arrays are layout-invariant across `ILP32` and `LP64` (note: `alignof(int64_t/uint64_t/double)` follows the target C ABI — `8` on `LP64`, `AAPCS32`, `RV32`, and `wasm32`; `4` on `i386` SysV).
   - Structs containing pointer-width fields (`usize`, `isize`, `*T`, `*var T`, or slice views) scale deterministically with `sizeof(void *)` (`4` bytes on `ILP32`, `8` bytes on `LP64`).

3. **Unit & Tagged `enum`:**
   - Unit enums without payloads emit explicit fixed-width `typedef uint32_t Name;` paired with an anonymous `enum { Name_Variant = 0, ... };` (`#[repr(u32)] pub enum` in Rust) to guarantee deterministic 4-byte layout (`-fshort-enums` safe; see [docs/abi.md](docs/abi.md)).
   - Payload-carrying `frozen enum` values project to `#[repr(C)]` tagged `struct { uint32_t tag; union { ... } payload; }` in C and matching `#[repr(C)]` outer struct, `_payload` union, per-variant payload structs, and `Name_Tag_<Variant>: u32` constants in `bindgen-rust`.

4. **Zero-Copy Slice Parameters (`[T]` / `inout [T]`):**
   - Read-only slice parameter `buf: [T]` lowers to two consecutive C ABI parameters: `const C_T * FMX_RESTRICT buf_ptr, size_t buf_len` (Rust FFI: `buf_ptr: *const T, buf_len: usize`).
   - Mutable slice parameter `inout buf: [T]` lowers to: `C_T * FMX_RESTRICT buf_ptr, size_t buf_len` (Rust FFI: `buf_ptr: *mut T, buf_len: usize`).
   - Slice lengths are strictly `size_t` (`usize` in Rust) on both `ILP32` (4 bytes) and `LP64` (8 bytes) — never hardcoded `uint64_t`.

5. **Read-Only (`x: T`, Route A) & Exclusive Mutable (`inout x: T`) Parameters:**
   - At `export "C"` / `extern "C"` boundaries, plain `x: T` uses explicit C ABI passing rules with **no hidden compiler-invented pointer indirection**: scalar and small C-compatible types pass by value; when C expects a pointer, declare `*T` (`const T *`), `*var T` (`T *`), a slice (`[T]`), or `inout`. (For internal Fermix functions, the compiler may transparently lower large read-only aggregates to `const C_T * FMX_RESTRICT` without user-written `in` annotations.)
   - Scalar and struct `inout x: T` parameters lower to `C_T * FMX_RESTRICT x` (`x: *mut T` in Rust FFI), carrying non-aliasing guarantees enforced statically by `E1003`.

6. **Pluggable Freestanding Trap C ABI (`--profile=freestanding`):**
   - Freestanding C output and `export-h` / `--lib` headers declare the canonical pluggable C ABI symbol with zero `libc` headers (`<stdio.h>`, `<stdlib.h>`, `<string.h>`):
     ```c
     #define FMX_TRAP_OOB         1
     #define FMX_TRAP_CONTRACT    2
     #define FMX_TRAP_UNREACHABLE 3
     #define FMX_TRAP_AUDIT       4
     #define FMX_TRAP_ARITH       5

     void fermix_trap_code(uint32_t trap_code);
     ```
   - Default freestanding `FMX_TRAP(code)` invokes `fermix_trap_code((uint32_t)(code))` followed by a non-returning `for (;;) {}` halt guard if `fermix_trap_code` ever returns.
   - Integrators may either link a platform implementation of `void fermix_trap_code(uint32_t trap_code)` (e.g. MCU fault handler, watchdog reset, or host `longjmp` harness) or override `#define FMX_TRAP(code)` at compile time before including the generated `.c` translation unit.
   - `--profile=library` headers additionally declare the trap codes and the `fmx_trap_handler_t` / `fmx_set_trap_handler` / `fmx_trap_handler` hook contract used by the zero-`stdio` library runtime.

7. **`"FMX1"` Value Witness Table (`pub resilient struct`):**
   - Resilient structs remain strictly opaque across public ABI boundaries (`export-h` emits `typedef struct Foo Foo;` without leaking private fields; `bindgen-rust` emits `#[repr(C)] pub struct Foo { _private: [u8; 0] }`).
   - Whenever a public header exports a `resilient struct`, `export-h` emits the canonical `FERMIX_VWT_T_DEFINED` guard declaring `FERMIX_VWT_MAGIC = UINT32_C(0x464D5831)` (`"FMX1"`), `FERMIX_PROOF_ALG_NONE` (`0U`), `FERMIX_PROOF_ALG_SHA256` (`1U`), `FERMIX_PROOF_ALG_BLAKE3` (`2U`), and `typedef struct fermix_vwt_t` with zero implicit padding between `flags` and `size`: `uint32_t magic` (offset 0), `uint32_t vwt_size` (offset 4), `uint32_t flags` (offset 8), `uint16_t abi_minor` (offset 12, `0` for `1.0`), `uint16_t proof_alg` (offset 14), `uint64_t size` (offset 16), `uint64_t align`, `uint64_t stride`, `uint8_t proof_hash[32]`, the 6 lifecycle function pointers (`init_default`, `init_with_copy`, `assign_with_copy`, `destroy`, `init_with_take`, `assign_with_take`), and `uint64_t reserved[2]`.
   - **`reserved[2]` Zero-Initialization Contract:** v1.0 producers MUST zero-initialize `reserved[0] = 0; reserved[1] = 0;` and consumers MUST NOT read `reserved[2]` unless the corresponding feature flag is set.
   - **Namespaced VWT Symbol & `.rodata` Auto-Emission:** Each resilient type exports its `.rodata` `const fermix_vwt_t` instance and 6 static lifecycle witness trampolines under the module-namespaced symbol `FMX_EXPORT const fermix_vwt_t fmx_vwt_<module>_<Type>` so multiple loaded `.so` libraries never collide in ELF global symbol namespaces, while explicit `export "C"` functions remain bare-named.

8. **`ILP32` / `LP64` Data Width & Alignment Rules:**
   - **Fixed-width invariants:** `sizeof(int8_t)==1`, `sizeof(int16_t)==2`, `sizeof(int32_t)==4`, `sizeof(int64_t)==8`, `sizeof(float)==4`, `sizeof(double)==8`, `sizeof(bool)==1` on both `ILP32` and `LP64`.
   - **Pointer-width invariants:** `sizeof(size_t) == sizeof(ptrdiff_t) == sizeof(void *)` (`4` on `ILP32`, `8` on `LP64`); fat slice struct `(ptr, len)` has size `2 * sizeof(void *)` (`8` on `ILP32`, `16` on `LP64`) and alignment `alignof(void *)`.

9. **Fallible Return ABI (`-> T ! E`):**
   - Across `export "C"`, `export-h`, `emit --lib`, and `bindgen-rust`, a fallible function returning `T ! E` lowers to the compact union result struct specified in [docs/abi.md](docs/abi.md) (the single source of truth for ABI B1–B26 layout details):
     ```c
     typedef struct __fmx_res_<T>_<E> {
         uint8_t is_ok;
         union {
             C_T ok;      /* uint8_t _unit; when T is unit or () (or C void at extern "C" boundary) */
             C_E err;
         } u;
     } __fmx_res_<T>_<E>;
     ```
     (with a matching `#[repr(C)]` FFI struct/union in `bindgen-rust`, wrapped in `core::result::Result<T, E>` for callers). C headers wrap each result typedef in `#ifndef __FMX_RES_<T>_<E>_DEFINED` to prevent duplicate-definition errors across multiple module headers in one translation unit.
   - `is_ok != 0` (`1`) indicates `u.ok` holds the valid return value; `is_ok == 0` indicates `u.err` holds the error value.
   - Values are returned by value under the target platform's native C ABI calling convention (16-byte dual-register return on System V AMD64 / AAPCS64 for scalar/small payloads, or hidden `sret` pointer for larger aggregates), preserving deterministic `ILP32` and `LP64` layout.

10. **Versioned Symbol Mangling Contract (`export abi("1.0")` vs. `export "C"`):**
    - `export "C"` functions emit unmangled C linker symbols matching their declared identifier.
    - Versioned Fermix ABI exports (`export abi("major.minor")`) use deterministic SHA-256 mangling (`crates/fermix-abi/src/mangle.rs`):
      `fermix_v1__<module>__<name>__<hash>`
      where `<hash>` is a 16-hex-character (64-bit) truncated SHA-256 digest over `(abi_version, symbol_kind, canonical_module_path, symbol_name, canonical_signature)` with `SymbolKind` tags (`fn`, `vwt`, `get`, `set`, `init`, `copy`, `assign`, `destroy`, `init_take`, `assign_take`, `data`).
    - By default (`pin_minor_version = false`), only `abi_major` is hashed so compatible minor upgrades (`v1.0` -> `v1.1`) preserve symbol identity; setting `pin_minor_version = true` includes `abi_minor` for side-by-side coexistence.

11. **Monotonic-Prefix Protocol Witness Table (`FmxPwtHeader` / `fermix_pwt_t`, `v1.0.0` / `#138`):**
    - Resilient dynamically dispatched interfaces emit immutable `.rodata` witness tables prefixed by `FmxPwtHeader` (`typedef FmxPwtHeader fermix_pwt_t;`, guarded by `FERMIX_PWT_T_DEFINED`, `40` bytes with zero implicit padding on both `LP64` and `ILP32`): `uint32_t abi_magic` (offset `0`, `0x464D5831` / `"FMX1"`), `uint16_t abi_major` (offset `4`, `1U`), `uint16_t abi_minor` (offset `6`), `uint32_t table_bytes` (offset `8`, `40 + (1 + slot_count) * sizeof(void (*)(void))`), `uint32_t slot_count` (offset `12`), `uint64_t interface_hash` (offset `16`, first 64 bits of `SHA-256(<module>::<Interface>)`), and `uint64_t reserved[2]` (offset `24..40`, MUST be zero-initialized by producers and unread by consumers unless gated by a future feature contract). Every concrete `FmxPwt_<module>_<Interface>` table places a fixed nullable `void (*drop_fn)(void *)` slot at offset `40` (unifying pure PWT and owning `dyn Interface` vtable layouts), followed by monotonic-prefix method slots starting at offset `48` on `LP64`.
    - **Monotonic-Prefix Evolution Constitution:** Minor interface revisions may ONLY append new method witness slots at the tail (`index >= old_slot_count`) with static default-implementation fallback thunks; reordering, deleting, or altering the ABI signature of any existing slot is a hard ABI break. Receiver mutability is part of the slot signature: `inout self` / `sink self` slots accept a non-`const void *` receiver.
    - **Caller-Side `table_bytes` / `slot_count` Fallback Dispatch (Zero Runtime):** Before dispatching slot `i`, callers verify `abi_magic`, `abi_major`, `interface_hash`, `i < pwt->slot_count`, and `40 + (1 + i + 1) * sizeof(void (*)(void)) <= pwt->table_bytes`; if in-bounds and non-NULL, provider slot `i` at offset `40 + (1 + i) * sizeof(void (*)(void))` is invoked directly, otherwise the caller's statically linked default-implementation fallback thunk is invoked — with zero heap allocation, zero global metadata cache, and full `--profile=freestanding` / `--profile=kernel` compatibility.
    - **Non-trivial `Drop` Value Witnesses:** Emitted `fermix_vwt_t` tables propagate the module ABI minor version (`abi_minor`) and set `init_with_copy`/`assign_with_copy` to `NULL` for `has_drop == true` types; `FmxGenericBufHandle` helpers validate `magic`, `INCOMPAT_MASK`, `uint64_t` stride/offset overflow, `SIZE_MAX` truncation, alignment, and never silently bitwise-copy non-trivial `Drop` elements.
    - **Interface Projections (`.fmxi`, `export-h`, `bindgen-rust`):** `.fmxi` records `pwt fmx_pwt_<module>_<Interface> abi_minor=<N> slots=<K> hash=0x<16-hex>` with ordered `slot[i]` signatures; `export-h` emits C23/C99/C89-compatible `FmxPwtHeader`, concrete `.rodata` witness declarations (`fmx_pwt_<module>_<Interface>_for_<Type>`), and `static FMX_INLINE` fallback dispatchers; `bindgen-rust` emits matching `#[repr(C)]` FFI structs and safe inline dispatch wrappers (see [docs/abi.md](docs/abi.md)).

12. **Explicit `@export` Resilient Generics via VWT Dictionaries (`FmxGenericBufHandle`, `v1.0.0` / `#138`):**
    - **3-Word Fixed Handle Layout (`FmxGenericBufHandle`):** Cross-boundary resilient generic buffers pass a fixed 3-word C-compatible handle `typedef struct FmxGenericBufHandle { void *ptr; uint64_t len; uint64_t cap; } FmxGenericBufHandle;` (`24` bytes on `LP64`, offsets `0`/`8`/`16`, zero implicit padding), strictly layout-invariant across `ResilientT` minor upgrades (e.g., `v1.0` `size=12, align=4 -> stride=12` to `v1.1` `size=20, align=8 -> stride=24`).
    - **Implicit VWT Dictionary Passing:** Explicit `@export` resilient generic functions receive an implicit `const fermix_vwt_t *T_vwt` dictionary parameter per resilient type parameter `T`, driving element stride (`stride = ((size + align - 1) / align) * align`), aligned element offset (`i * stride`), move/copy, and drop directly via `T_vwt` with zero global metadata cache and 100% `--profile=freestanding` / `--profile=kernel` compatibility.
    - **Dual-Path Monomorphization & `@flatten` Prohibition (`E6001`):** Intra-module, static-link, and `@flatten` calls remain 100% monomorphized (zero indirection, zero VWT lookup); combining `@flatten` with cross-boundary ABI-erased resilient generics is rejected at compile time with `E6001` (see [docs/abi.md](docs/abi.md)).

---


### 3.13 Unified F-Core Interval/BCE IR, Resilient Module ABI Header & Ghost Proof Erasure

- **Unified F-Core Phase 2/3 IR**: `CoreModule` (`core_ir.fmx` / `lower_core.fmx`) carries structured interval facts, dominated BCE proof records (`min_len`, `idx_lt`, `interval_sum`, `bitmask`, `slice_le`, `nonneg`, `window`), contract obligations (`requires`, `static requires`, `ensures`, `observe`, `ghost assert`), and ghost proof declarations in a single shared IR consumed by both C23 codegen (`emit_c23.fmx`) and Lean 4 extraction (`emit_lean.fmx`).
- **Explicit Resilient Module ABI Header**: `export module <name> abi("1.0") resilient;` switches the module's `CoreModule.abi_mode` to `resilient`. In a `resilient` module, all `pub struct` and `export struct` declarations default to the canonical `"FMX1"` Value Witness Table (`fermix_vwt_t`) opaque layout unless explicitly annotated `frozen struct` (flat C-compatible layout). Non-resilient modules remain 100% backward compatible.
- **Zero-Byte Proof Erasure (`ghost` / `observe`) & Structured JSON Contract Diagnostics**:
  - `ghost fn`, `ghost let`, `ghost { ... }`, `ghost assert <expr>;`, and `observe <expr>;` are checked for strict purity (`E4002` rejects runtime state mutation, `raw(...)`, `inout`, and non-pure/FFI calls), extracted into Lean 4 (`emit-lean`) as executable definitions/theorem obligations, and completely erased (0 bytes, 0 symbols, 0 runtime overhead) in C23 codegen (`emit`).
  - `fermix check --json-contracts <file.fmx>` (alias `--json`) emits machine-readable JSON containing `status`, `abi_mode`, `summary`, `contracts` (proven vs unknown/refuted with concrete counterexample witnesses), `bce_proofs`, and `diagnostics`.

### 3.14 Vector Length Agnostic (VLA) SIMD & `Simd` Capability Lattice (`#639`, ADR-16, ADR-18)

Fermix establishes **Vector Length Agnostic (VLA) SIMD** as its canonical, first-class portable vector abstraction, decoupling portable language semantics from hardware register widths and vendor-specific instruction sets:

- **VLA Vector Type (`vvec[T]`) & Sizeless Register-Only Isolation (`E6002`):**
  - The canonical portable VLA vector type is **`vvec[T]`** (lowered in `FcoreV2Module` as `FC2_TY_VLA`), where `T` is a supported scalar lane element type (`i8`..`i64`, `u8`..`u64`, `f32`, `f64`). Nested vectors (`vvec[vvec[T]]`) and aggregate/pointer lane types are rejected at check time (`E1006`).
  - `vvec[T]` values are **sizeless and register-only** temporaries whose lane count is determined dynamically by the target hardware/lowering tier. They have no static byte size or layout entry in `FcoreV2Module.layouts` and are statically forbidden in:
    1. `struct` fields (including `frozen` and `resilient struct` definitions),
    2. `sizeof` / `@size_of` / `@align_of` / compile-time layout queries, and
    3. `@export`, `export "C"`, `extern "C"`, and `"FMX1"` witness/ABI boundaries.
  - Violations are rejected by the extended `E6002` diagnostic; callers pass scalar slices (`[T]` / `inout [T]`) across memory and ABI boundaries.
- **Explicit `vsetvl.[T](rem)` Active-Lane Slice Binding:**
  - The low-level primitive **`vsetvl.[T](rem: usize) -> usize`** (or inferred `vsetvl(rem)` when `T` is uniquely determined from surrounding `vvec[T]` context, per Principle E1; lowered to `FC2_EXPR_VSETVL` in `FcoreV2Module`) binds the active lane count `vl` directly to the remaining slice length `rem`:
    - For `rem > 0`, the returned lane count satisfies the hard invariant **`1 <= vl <= rem`** (aligned with RVV 1.0 `vsetvl` and ARM SVE2 `whilelt`).
    - For `rem == 0`, `vsetvl.[T](0)` returns **`0`**.
  - Because every vector load/store operates strictly on the active `vl`-lane prefix within the remaining slice, loops require **zero separate scalar tail**, remain **`FMX_TRAP_OOB`-safe** by construction, guarantee strict forward progress (`rem' = rem - vl < rem`), and admit **hardware-width-independent Lean 4 (`fermix-formal`) scalar-vs-vector equivalence reduction** (proving loop semantics independent of any concrete ISA vector width).
- **Frontend Syntactic Sugar (`simd_chunks`) & F-Core v2 Desugaring:**
  - To keep common VLA slice-bound loops concise without adding new reserved keywords, Fermix provides loop sugar reusing the existing `for ... in ...` grammar (matching §3.9 range/collection `for`-loops):
    - Read-only slice: `for (vl, chunk) in simd_chunks(slice) { ... }`
    - Mutable slice: `for (vl, inout chunk) in simd_chunks(inout slice) { ... }`
  - Inside the loop body, `vl: usize` is an immutable active-lane binding with proven interval `1 <= vl <= chunk.len`, and `chunk` is a non-escaping sub-slice view of exact length `vl` (`slice[i .. i + vl]`). Vector loads/stores operating on `chunk` inherit the dominated `vl <= chunk.len` BCE proof, eliminating redundant `fmx_idx_check` traps.
  - **Canonical Desugaring (F-Core v2):** The frontend deterministically desugars `simd_chunks` before analysis and backend emission into the explicit `vsetvl.[T](rem)` loop:
    ```fermix
    // Surface sugar:
    for (vl, inout chunk) in simd_chunks(inout data) {
        // vl: usize (immutable, 1 <= vl <= chunk.len), chunk: inout [T]
        ...
    }

    // Desugars to explicit vsetvl(rem) slice-bound loop (FC2_EXPR_VSETVL):
    var __simd_i: usize = 0;
    while __simd_i < data.len {
        let __simd_rem: usize = data.len - __simd_i;
        let vl: usize = vsetvl.[T](__simd_rem);
        // `chunk` is the non-escaping sub-slice view `inout data[__simd_i .. __simd_i + vl]`
        ...
        __simd_i = __simd_i + vl;
    }
    ```
  - When iterating multiple slices in lockstep, authors MUST either enforce equal lengths via `where requires(a.len == b.len)` or write the explicit `while` + `vsetvl.[T](rem)` loop with `rem` bounded by the shortest slice so no hidden bounds trap can occur.
- **Capability Lattice Decoupling (`using(Simd)` vs. `@cpu_has(...)`):**
  - The capability lattice is decoupled from x86-specific `Avx2` (legacy bit `CORE_EFF_AVX2 = 64`) to the architecture-agnostic **`Simd`** capability (`using(Simd)`).
  - `@cpu_has(...)` (e.g. `@cpu_has(Avx2)`) is retained strictly for **target microarchitecture specialization** inside an always-correct fallback branch; it does not define the portable capability lattice.
- **Multi-Tier Lowering Contract:**
  1. **Native VLA tier:** RVV 1.0 and ARM SVE2 lower `vsetvl.[T](rem)` and active-lane `vvec[T]` operations directly to native scalable vector instructions with predicated/active-lane zero-tail execution (`vsetvl` / `whilelt`).
  2. **Fixed-width SIMD tier:** x86 AVX2/AVX10 and ARM NEON lower VLA loops to fixed-width vector bodies plus masked or scalar tail loops preserving identical `1 <= vl <= rem` observable semantics.
  3. **Tier 1 ISO C23 portable fallback:** Targets without native SIMD lowering emit readable ISO C23 `FMX_RESTRICT` slice loops, guaranteeing deterministic, alias-free execution on any host compiler.
- **Pre-1.0 Disposition of Fixed-Width `Simd[T, N]`:** Fixed-width `Simd[T, N]` (`1 <= N <= 64`) is demoted to a **low-level, target-specific specialization** (gated by `@cpu_has(...)`) and is **superseded by `vvec[T]`** for portable user-space SIMD prior to 1.0. It is never exposed as a stable cross-ABI memory type; all `E6002` ABI, `struct`-field, `sizeof`/layout, and `resilient struct` exclusions remain intact for both `vvec[T]` and fixed-width `Simd[T, N]`.

## 4. Formal Context-Free Grammar (EBNF)

```ebnf
(* Grammar contract: LL(2) core + bounded LL(3) fixed prefixes (e.g., `extern "C" fn` vs.
   `extern "C" static`), zero symbol-table feedback for parsing, except `TypeArg` which uses
   syntax-level unified wide parsing with semantic disambiguation (documented below). *)
SourceFile     = [ ModuleDecl ] { ImportDecl } { Item } EOF ;

ModuleDecl     = [ "export" ] "module" Ident { "." Ident } [ "abi" "(" StringLit ")" ] [ "resilient" ] ";" ;

ImportDecl     = "import" Ident { "." Ident } [ "." "{" ImportItem { "," ImportItem } [ "," ] "}" ] ";" ;
ImportItem     = Ident [ "as" Ident ] ;

Item           = { Attribute } [ Visibility ] ItemBody ;
Attribute      = "@" Ident { "." Ident } [ "(" [ AttributeArg { "," AttributeArg } [ "," ] ] ")" ] ;
AttributeArg   = Ident | IntLit | StringLit | Expr ;
(* Covers core intrinsics/attributes (@repr(C), @align(N), @section(".text.boot"), @interrupt,
   @packed, @must_use, @bitfield(T), @bits(off, width), @mmio(addr, RO|WO|RW), @no_recursion)
   and dot-qualified vendor extension attributes (@vendor.attr(...), per Section 0.1 and 10.2). *)
Visibility     = "pub" | "export" [ "abi" "(" StringLit ")" | StringLit ] ;

CoreItemBody   = ExternDecl
               | StaticVarDecl
               | GhostFnDecl
               | FnDecl
               | SubscriptDecl
               | StructDecl
               | EnumDecl
               | InterfaceDecl
               | ImplDecl
               | TypeAliasDecl
               | ConstDecl ;
ItemBody       = CoreItemBody
               | "comptime" Block ;
LocalItem      = { Attribute } [ Visibility ] CoreItemBody ;

(* Declarations — `ExternDecl` is left-factored with a bounded LL(3) fixed prefix
   after `extern StringLit` (`fn` / `async` / `comptime` vs. `static`). *)
ExternDecl       = "extern" StringLit ( FnDecl | "static" [ "var" ] Ident ":" TypeExpr ";" ) ;
StaticVarDecl    = "static" "var" Ident ":" TypeExpr [ "=" Expr ] ";" ;
GhostFnDecl      = "ghost" FnDecl ;

FnDecl         = [ "comptime" | "async" ] "fn" Ident [ GenericParams ]
                 "(" [ ParamList ] ")"
                 [ "->" TypeExpr ]
                 [ "!" TypeExpr ]
                 [ UsingClause ]
                 [ WhereClause ]
                 ( Block | ";" ) ;

SubscriptDecl  = "subscript" Ident [ GenericParams ]
                 "(" [ ParamList ] ")"
                 "->" [ "inout" ] TypeExpr
                 [ UsingClause ]
                 [ WhereClause ]
                 ( Block | ";" ) ;

GenericParams  = "[" GenericParam { "," GenericParam } [ "," ] "]" ;
GenericParam   = [ "comptime" ] Ident [ ":" TypeExpr ] ;

ParamList      = Param { "," Param } [ "," ] ;
Param          = [ ParamMode ] Ident ":" TypeExpr ;
ParamMode      = "inout" | "sink" | "comptime" | "in" | "let" ; (* `in` parameter mode is retired and hard-rejected at declarations, `using(...)` bindings, and call sites (retained here for `verify-governance.py` / `for x in iter` keyword tracking); `let` is a deprecated read-only alias stripped by `fermix-fmt`; canonical read-only omits any modifier (Route A: `x: T`) *)

UsingClause    = "using" "(" [ CapParam { "," CapParam } [ "," ] ] ")" ;
CapParam       = [ "inout" ] ( Ident ":" TypeExpr | TypeExpr ) ;

WhereClause    = "where" WherePred { "," WherePred } [ "," ] ;
WherePred      = "static" ( "requires" | "ensures" ) "(" Expr ")"
               | "requires" "(" Expr ")"
               | "ensures" "(" Expr ")"
               | "invariant" "(" Expr ")"
               | TypePath ":" TypeBound { "+" TypeBound } ;
TypeBound      = TypePath ;

LayoutMod      = "frozen" | "resilient" ;

StructDecl     = [ LayoutMod ] "struct" Ident [ GenericParams ] [ WhereClause ]
                 "{" { FieldDecl } "}" ;
FieldDecl      = { Attribute } [ "pub" ] Ident ":" TypeExpr [ "," | ";" ] ;

EnumDecl       = [ LayoutMod ] "enum" Ident [ GenericParams ] [ WhereClause ]
                 "{" { VariantDecl } "}" ;
VariantDecl    = { Attribute } Ident [ VariantPayload ] [ "=" Expr ] [ "," ] ;
VariantPayload = "(" [ TypeExpr { "," TypeExpr } [ "," ] ] ")"
               | "{" { FieldDecl } "}" ;

InterfaceDecl  = "interface" Ident [ GenericParams ]
                 [ ":" TypeBound { "+" TypeBound } ]
                 [ WhereClause ]
                 "{" { Item } "}" ;

(* Left-factored `ImplDecl`: parses the first `TypeExpr` once and commits to trait impl iff followed by `"for"`. *)
ImplDecl       = "impl" [ GenericParams ] TypeExpr [ "for" TypeExpr ] [ WhereClause ]
                 "{" { Item } "}" ;

TypeAliasDecl  = [ "comptime" ] "type" Ident [ GenericParams ] [ "=" ( UsingClause | TypeExpr ) ] ";" ;
ConstDecl      = [ "comptime" ] "const" Ident ":" TypeExpr "=" Expr ";" ;

(* Types *)
TypeExpr       = "*" [ "var" ] TypeExpr
               | "[" TypeExpr [ ";" Expr ] "]"
               | "(" [ TypeExpr { "," TypeExpr } [ "," ] ] ")"
               | OwnedClosureType
               | "fn" "(" [ FnTypeParam { "," FnTypeParam } [ "," ] ] ")"
                 [ "->" TypeExpr ] [ "!" TypeExpr ] [ UsingClause ]
               | "dyn" TypePath
               | "Type"
               | "Never"
               | TypePath ;

OwnedClosureType = "sink" "fn" "(" [ FnTypeParam { "," FnTypeParam } [ "," ] ] ")"
                   [ "->" TypeExpr ] [ "!" TypeExpr ] [ UsingClause ] ;

FnTypeParam    = [ ParamMode ] TypeExpr ;
TypePath       = Ident { "." Ident } [ "[" TypeArg { "," TypeArg } [ "," ] "]" ] ;
(* Disambiguation contract for `TypeArg`: `[T]`, `(T)`, and `Ident` overlap syntactically
   between `TypeExpr` and const-generic `Expr`. The grammar specifies a syntax-level unified
   wide parse; the type checker resolves each argument to a type or compile-time value using
   the callee/type declaration's `GenericParams` signature (no pure CFG LL(k) claim is made
   for `TypeArg`). *)
TypeArg        = TypeExpr | Expr ;

(* Statements — `LocalItem` excludes `"comptime" Block` so block-local `comptime { ... }`
   parses unambiguously through `ExprStmt`. *)
Block          = "{" { Stmt } [ Expr ] "}" ;
Stmt           = LetStmt
               | VarStmt
               | ConstDecl
               | DeferStmt
               | GhostStmt
               | LocalItem
               | ExprStmt
               | ";" ;

LetStmt        = "let" Pattern [ ":" TypeExpr ] "=" Expr [ "else" Block ] ";" ; (* `else` block must diverge: `return`, `break`, `continue`, or `fail` *)
VarStmt        = "var" Ident [ ":" TypeExpr ] "=" Expr ";" ; (* intentionally restricted to a single mutable Ident; use `let` for pattern destructuring *)
DeferStmt      = ( "defer" | "errdefer" ) ( Block | Expr ";" ) ;
GhostStmt      = "ghost" ( LetStmt | Block | "assert" Expr ";" )
               | "observe" Expr ";" ;
ExprStmt       = Expr ( ";" | (* block-like expression without trailing semicolon *) ) ;

(* Expressions: Pratt Precedence Hierarchy *)
(* Precedence (low -> high):
   1. Control Flow:     return [Expr]  yield [inout] Expr  fail Expr  break [Expr]  (prefix, lowest)
   2. Assignment:       =  +=  -=  *=  /=  %=  &=  |=  ^=  <<=  >>=   (right-assoc)
   3. Range:            ..  ..=                                       (non-assoc)
   4. Catch / Orelse:   expr catch [ Ident "=>" ] Expr | expr orelse ( Expr | Block )  (right-assoc)
   5. Logical OR:       ||                                            (left-assoc)
   6. Logical AND:      &&                                            (left-assoc)
   7. Equality/Rel:     ==  !=  <  <=  >  >=                          (left-assoc)
   8. Bitwise OR:       |                                             (left-assoc)
   9. Bitwise XOR:      ^                                             (left-assoc)
  10. Bitwise AND:      &                                             (left-assoc)
  11. Shift:            <<  >>                                        (left-assoc)
  12. Additive:         +  -                                          (left-assoc)
  13. Multiplicative:   *  /  %                                       (left-assoc)
  14. Cast:             expr as TypeExpr                              (left-assoc)
  15. Prefix Unary:     -  !  ~  *                                    (right-assoc)
  16. Postfix:          .field  .await  .[TypeArgs]  .method.[..](args)  .inout.method(args)  .sink.method(args)  [idx]  (args)  ?   (left-assoc)
  17. Primary:          literals, paths (Enum.Variant), StructLit, ArrayLit,
                        TupleLit, Block, If, While, For, Loop, Match,
                        With, Comptime, Raw, Parallel, ClosureExpr, Continue, @builtin(args)
*)

(* Struct literals and explicit generic call arguments use LL(2) dot-disambiguation
   (no `allow_struct` parser state and no symbol-table feedback):
   after `Path`, `.` factors cleanly across `.` `{` (`StructLit`), `.` `[` (`TypeArgs`,
   which may itself precede `.` `{` or `(`), and `.` `Ident` (field/variant/method access).
   This separates `Foo.{ a: 1 }` / `Foo.[T].{ a: 1 }` / `.{ a: 1 }` from block openers
   (`if x { ... }`), and `fn.[T](x)` from indexing `arr[i]`. *)
(* Normative single canonical spelling (pre-1.0, LL(2) core + bounded LL(3) fixed prefixes):
   each construct has one canonical spelling; alternate spellings are rejected by the frontend.
   In particular: `orelse` (not `??`), `Point.{ ... }` (not `Point { ... }`),
   plain `x: T` (not retired `in x: T` or `f(in x)`), `var x` (not `let mut x`),
   and `Enum.Variant` (not `Enum::Variant`). *)
Path           = Ident { "." Ident } ;
TypeArgs       = "." "[" TypeArg { "," TypeArg } [ "," ] "]" ;
StructLit      = [ Path [ TypeArgs ] ] "." "{" [ FieldInit { "," FieldInit } [ "," ] ] "}" ;
FieldInit      = Ident [ ":" Expr ] ;
BuiltinCall    = "@" Ident [ TypeArgs ] [ "(" [ CallArg { "," CallArg } [ "," ] ] ")" ] ;
Literal        = IntLit | FloatLit | CharLit | StringLit | "true" | "false" ;
PostfixOp      = "." "await"
               | "." "inout" "." Ident [ TypeArgs ] "(" [ CallArg { "," CallArg } [ "," ] ] ")"
               | "." "sink" "." Ident [ TypeArgs ] "(" [ CallArg { "," CallArg } [ "," ] ] ")"
               | "." Ident [ TypeArgs ] [ "(" [ CallArg { "," CallArg } [ "," ] ] ")" ]
               | TypeArgs
               | "[" Expr "]"
               | "(" [ CallArg { "," CallArg } [ "," ] ] ")"
               | "?" ;

ControlFlowExpr  = "return" [ Expr ]
                 | "fail" Expr
                 | "break" [ Expr ]
                 | "continue" ;
CatchExpr        = Expr "catch" [ Ident "=>" ] ( Block | Expr ) ;
IfExpr           = "if" ( "let" Pattern "=" Expr | Expr ) Block
                   [ "else" ( IfExpr | Block ) ] ;
WhileExpr        = "while" ( "let" Pattern "=" Expr | Expr ) Block ;
ForExpr          = "for" Pattern "in" Expr Block ;
MatchExpr        = "match" Expr "{" { MatchArm } "}" ;
MatchArm         = Pattern [ "if" Expr ] "=>" ( Block | Expr [ "," ] ) ;
OrelseExpr       = Expr "orelse" ( Expr | Block ) ;
RawExpr          = "raw" "(" Ident { "," Ident } [ "," ] ")" Block ;
LoopExpr         = "loop" [ "(" "max" "=" Expr ")" ] Block ;
ParallelExpr     = "parallel" Block ;
ClosureExpr      = "fn" "(" [ Param { "," Param } [ "," ] ] ")"
                   [ "->" TypeExpr ] [ "!" TypeExpr ] [ UsingClause ] ( "=>" Expr | Block ) ;
OwnedClosureExpr = "sink" [ "[" Ident { "," Ident } [ "," ] "]" ]
                   "fn" "(" [ Param { "," Param } [ "," ] ] ")"
                   [ "->" TypeExpr ] [ "!" TypeExpr ] [ UsingClause ] ( "=>" Expr | Block ) ;
YieldExpr        = "yield" [ "inout" ] Expr ;
CallArg          = [ "inout" | "sink" ] Expr ; (* legacy `in` call-site modifier is removed and hard-rejected pre-1.0; plain `x` is canonical *)
WithExpr         = "with" "(" WithBinding { "," WithBinding } [ "," ] ")" Block ;
(* Disambiguation contract for `WithBinding`: inside `with(...)` parentheses, a leading
   `Ident "="` commits unambiguously (LL(2)) to a named capability binding (`with(c = ctr)`)
   rather than an assignment expression; moving assignment out of arbitrary `Expr` into `Stmt`
   is tracked as a post-doc cleanup under #1403 without breaking existing `.fmx` code here. *)
WithBinding      = [ "inout" ] [ Ident "=" ] Expr ;

(* Patterns *)
Pattern        = SinglePat { "|" SinglePat } ;
SinglePat      = "_"
               | "inout" Ident
               | Literal [ ( ".." | "..=" ) Literal ]
               | "(" [ Pattern { "," Pattern } [ "," ] ] ")"
               | Ident { "." Ident } [ "(" [ Pattern { "," Pattern } [ "," ] ] ")"
                                     | "{" [ PatField { "," PatField } [ "," ] ] "}" ] ;
PatField       = Ident [ ":" Pattern ] | ".." ;
```

---

## 5. Diagnostic Format & Canonical Code Registry

All Fermix frontend tools emit diagnostics in both human-readable form and deterministic JSON:

```json
{
  "file": "memory.fmx",
  "diagnostics": [
    {
      "code": "E0101",
      "severity": "error",
      "message": "expected `;` after statement",
      "span": {
        "start": 42,
        "end": 43,
        "start_line": 3,
        "start_col": 15,
        "end_line": 3,
        "end_col": 16
      },
      "labels": [],
      "help": null,
      "fix_id": "none"
    }
  ]
}
```

> **Canonical `fix_id` & `labels` Contract:** `"fix_id": "none"` (as well as `null` or an omitted field in legacy producers) denotes that no automated fix applies; thin SARIF 2.1.0 adapters (`fermix check --format=sarif` in `cli.fmx`, strictly outside `checker*.fmx`, and `scripts/diag_to_sarif.py`) treat all three identically, and `scripts/diag_to_sarif.py` maps non-empty `labels` entries to SARIF 2.1.0 `relatedLocations` with sequential 1-based `id`s.

### Frontend & Comptime Diagnostic Code Ranges

| Code Range | Component | Meaning |
| :--- | :--- | :--- |
| `E00xx` | Lexer (`fermix-syntax`) | Invalid character, unterminated string/comment, or malformed numeric/escape literal |
| `E01xx` | Parser (`fermix-syntax`) | Syntax error, unexpected token, missing delimiter/semicolon, or malformed declaration/clause |
| `E0101` | Parser (`fermix-syntax`) | Expected token / syntax error (e.g. missing `;` after statement) *(Stage-1 partial; full Stage-0 parity tracked before 1.0 freeze)* |
| `E04xx` | Comptime (`fermix-comptime`) | Compile-time evaluation error (fuel/recursion limit exceeded, invalid comptime operation, or monomorphization failure) |
| `E0401` | Comptime (`fermix-comptime` / Stage-1) | Compile-time evaluation fuel budget exhausted (configurable via `--comptime-fuel=<N>`) |
| `E0402` | Comptime (`fermix-comptime` / `fermix-check`) | Invalid `@fields[T]` compile-time field-introspection target (unknown, non-`struct`, generic, or opaque `resilient struct` type) or `@fields`/descriptor used outside a `comptime for` field-introspection loop |

### Static Checker Codes (`fermix-check`)

> **Stage-1 Parity Note:** Diagnostics `E0101`, `E2003`, `E3006`, `E3007`, and `E3008` are currently **Stage-1 partial** (emitted in Stage-1 for core cases, with full coverage tracked prior to the 1.0 GA freeze).

| Code | Category | Meaning |
| :--- | :--- | :--- |
| `E1001` | MVS / Ownership | Struct field stores a bare reference |
| `E1002` | MVS / Ownership | Use of a value after `sink` move |
| `E1003` | MVS / Ownership | Simultaneous mutable/shared aliasing violation |
| `E1004` | MVS / Ownership | `inout` reference, non-escaping slice view (`[T]`), closure, or `subscript` projection escapes local scope |
| `E1005` | Name Resolution | Undefined symbol (variable, function, struct, field, or removed arithmetic alias) or forbidden legacy/non-canonical syntax (incl. bare non-FFI `void`) |
| `E1006` | Type System | Type mismatch in expression, binding, call, or return |
| `E1007` | Type System | Call arity or parameter mode (`let`/`inout`/`sink`) mismatch |
| `E1008` | MVS / Ownership | Attempt to mutate or `inout`-borrow an immutable binding, write an `RO` MMIO register, or read a `WO` MMIO register |
| `E1009` | Projection | Invalid `yield` placement or mode mismatch with `subscript` signature |
| `E1010` | Control Flow | `break` or `continue` used outside an enclosing `while` / `for` / `loop` |
| `E1011` | Interfaces | Non-dyn-compatible `interface` used as `dyn Interface` (missing `self` receiver, method-level generics, or bare `Self` in non-receiver position) |
| `E1015` | Attributes | Reserved security-sensitive `@vendor.*` prefix or unknown `@vendor.attr` rejected under `--deny-unknown-attr` |
| `E1016` | Edition | Unsupported `--edition` or `[package].edition` value (supported set defined in `ssot/manifest.json`) |
| `E2001` | Effects | Missing required `using(...)` capability (including escaping `sink fn` capture boxing `Alloc` and contravariant `Drop`/closure/`dyn Interface` checks) |
| `E2002` | Errors | Unhandled fallible value (`! E`) discarded |
| `E2003` | Errors | Invalid `?` error propagation in non-fallible or incompatible function *(Stage-1 partial; full Stage-0 parity tracked before 1.0 freeze)* |
| `E2004` | Effects | Calling `extern "C"` without `using(FFI)` capability |
| `E2005` | Resource Safety | Discarded `@must_use` return value |
| `E2006` | Effects | Unscoped `raw { ... }` block or unknown raw capability in `raw(...)` (ADR-09, ADR-11) |
| `E2007` | Effects | `raw(Cap)` block used without explicit `using(Cap)` capability (ADR-09, ADR-11) |
| `E2008` | Effects | Declared `using(...)` capability (or expanded alias component) is never consumed by the function body or its transitive call subtree (always a compile-time error; no global opt-out) |
| `E2040` | Encapsulation | Direct external-module field access to a `@sealed_fields`, `@opaque_ir`, or `@sealed` struct field |
| `E3001` | Initialization | Reading uninitialized or partially initialized `UninitBuf` |
| `E3002` | Initialization | Freezing uninitialized `UninitBuf` |
| `E3003` | Bounds | Invalid buffer operation, static out-of-bounds index, invalid bitfield range/constant, or non-positive `loop(max = N)` bound |
| `E3004` | Contracts | `where` contract statically proven `Violated` or `@no_recursion` call-graph cycle detected |
| `E3005` | Exhaustiveness | Non-exhaustive `match` on enum or `bool` |
| `E3006` | Interfaces | `impl Interface for Type` missing required method or mismatched signature *(Stage-1 partial; full Stage-0 parity tracked before 1.0 freeze)* |
| `E3007` | Contracts | `where static requires` / `static ensures` could not be statically proven (`Unknown`) *(Stage-1 partial; full Stage-0 parity tracked before 1.0 freeze)* |
| `E3008` | Generics | Definition-site generic bound violation (method/interface not guaranteed by `where T: ...`) *(Stage-1 partial; full Stage-0 parity tracked before 1.0 freeze)* |
| `E4001` | ABI Boundary | Passing or returning a `resilient struct` or non-`frozen` `struct` by value across C ABI |
| `E4002` | Verification / Purity | Ghost / observe purity violation (`ghost` or `observe` code mutated runtime state, used `raw(...)`, or called a non-pure/FFI function) |
| `E5001` | Concurrency | Non-Send value transferred across thread boundary (ADR-12) |
| `E5002` | Concurrency | Thread spawning without explicit `using(Spawn)` capability (ADR-12) |
| `E5003` | Async Safety | `inout` borrow, `[T]` slice view, or `subscript` projection held live across `.await` (No-Self-Referential Future Rule) |
| `E5004` | Async Safety | Synthesized future frame size exceeds `@max_future_bytes(N)` ceiling |
| `E5005` | Async Safety | `@no_await` guard type (e.g. spinlock / DMA guard) held live across `.await` |
| `E5006` | Async Safety | `.await` used outside an `async fn` |
| `E6001` | Zero-Cost Flatten | `@flatten` function violates zero-overhead flattening guarantee (address escape, raw pointer aliasing, indirect call, unguarded/wrapping interval, non-pure effect / residual runtime assert, >64B pass-by-value parameter, or mixing `@flatten` with cross-boundary ABI-erased resilient generics) |
| `E6002` | SIMD ABI Boundary | Sizeless register-only VLA vector or fixed-width `Simd[T, N]` used in a `struct` field (incl. `resilient struct`), `sizeof` / layout query, or passed/returned by value across `@export` / `export "C"` / `extern "C"` / `"FMX1"` boundaries (`#639`, ADR-16) |

---

## 6. Module Resolution, Visibility, Shadowing & Import Cycles *(1.0 Pre-Freeze, Normative)*

- **Deterministic Module Resolution:** Module paths (`a.b.c`) resolve strictly against the explicit project/source root table provided by the build driver (`fermix-pkg` or CLI `-I` roots) with zero implicit current-working-directory scanning or search-order guessing. Path segments map uniquely to canonical UTF-8 lowercase identifiers (`a/b/c.fmx` or declared `module a.b.c;`); ambiguous matches fail closed at compile time.
- **Visibility (`pub` vs. Module-Private):** Every top-level declaration and struct field is **module-private** by default. `pub` exposes an item to importing modules within the same compilation package/interface boundary; `export "C"` / `export abi("1.0")` additionally exposes the symbol across the external ABI boundary (subject to Section 3.12). Private items MUST NOT leak into `.fmxi`, `export-h`, or `bindgen-rust` outputs.
- **Shadowing Rules:**
  - Local `let`/`var` bindings in an inner lexical block may shadow bindings from an outer block only when explicitly declared; redeclaring the same identifier within the same block scope is a compile-time error (`E1005` / duplicate-binding diagnostic).
  - Two distinct `import` declarations binding the same local identifier without an `as` alias are rejected at compile time (no silent last-import-wins override).
- **Import Cycles:**
  - The module dependency graph MUST be a directed acyclic graph (DAG) for value, type-layout, and `comptime` dependencies. Direct or mutual import cycles (`A -> B -> A`) are compile-time errors.
  - Intra-module mutual recursion between functions (when not marked `@no_recursion`) and pointer-indirected recursive types are permitted within a single module.

---

## 7. Canonical Expression Evaluation Order *(1.0 Pre-Freeze, Normative)*

All Fermix backends MUST preserve a single, deterministic **A-Normal Form (ANF) left-to-right evaluation order** for every expression, eliminating C-style unspecified argument/operand sequencing:

- **Function & Method Calls (`f(a, b, c)` / `r.m(a, b)`):** Evaluate the callee/receiver first, then arguments strictly left-to-right (`a`, then `b`, then `c`). All side effects, `?` error propagations, and traps occur in this order before entering the callee.
- **Binary Operators:** Evaluate LHS before RHS strictly left-to-right. Logical `&&` and `||` short-circuit (RHS is evaluated only if LHS does not determine the result).
- **Assignments (`lhs = rhs`):** Evaluate the `lhs` target place and bounds checks before `rhs` (or hoist `rhs` to a fresh ANF temporary when required to prevent `inout` aliasing across C23 sequence points), never allowing observable reordering across `inout` or volatile MMIO accesses.
- **Aggregate Literals (`Struct.{ a: e1, b: e2 }`, `[e1, e2]`, `(e1, e2)`):** Evaluate field/element initializer expressions strictly in **source declaration/textual order** left-to-right.
- **Drop & Cleanup Ordering:** Temporaries created during ANF lowering are destroyed in exact LIFO reverse creation order at the end of the enclosing full expression (or scope exit for named bindings, interleaved with `defer`/`errdefer`).

---

## 8. Generic Monomorphization & Recursion/Fuel Limits *(1.0 Pre-Freeze, Normative)*

- **Definition-Site Check First:** Generic declarations are type-checked against their `where` bounds once at definition site (Section 3.4) before any specialization occurs.
- **Dual-Path Specialization:** Intra-module, static-link, and `@flatten` generic calls are monomorphized at compile time. Only explicit `@export` resilient generic functions use `"FMX1"` VWT dictionary erasure (Section 3.12).
- **Deterministic Specialization Key:** Each monomorph is keyed canonically by `(module_path, item_name, normalized_type_args, normalized_comptime_args)`. Duplicate instantiations deduplicate deterministically; internal monomorphs carry `static` / `FMX_HIDDEN` linkage and are never exported as stable ABI symbols.
- **Bounded Recursion & Fuel Limits:**
  - Compilers MUST enforce explicit, deterministic bounds on `comptime` evaluation steps (`--comptime-fuel=<N>`, default `1_000_000`, emitting `E0401`), recursive `comptime` call depth, and recursive generic type/instantiation depth (preventing non-terminating polymorphic recursion `fn f[T](x: Wrap[T])`).
  - Exceeding any specialization depth or fuel limit terminates compilation cleanly with a structured diagnostic and non-zero exit code—never a stack overflow or compiler hang.

---

## 9. Floating-Point Determinism (`f32` / `f64`) *(1.0 Pre-Freeze, Normative)*

Fermix targets bit-reproducible numeric semantics across `x86_64`, `AArch64`, `RISC-V`, and `wasm32`:

- **IEEE-754 Binary32 / Binary64:** `f32` and `f64` conform to IEEE-754 binary32 (`float`) and binary64 (`double`) with round-to-nearest-ties-to-even default rounding mode.
- **Signed Zero (`-0.0`):** Signed zero values are preserved as distinct bit patterns (`to_bits`). Floating-point equality follows IEEE-754 (`-0.0 == +0.0` is `true`), while arithmetic sign propagation follows IEEE-754 rules (e.g., `1.0 / -0.0 == -inf`).
- **`NaN` Canonicalization:**
  - Any `NaN` produced by arithmetic or conversion in verified/deterministic contexts (`--profile=verify`, `comptime` evaluation, and canonical serialization) is normalized to the target-independent quiet canonical `NaN` bit pattern (`f32`: `0x7FC0_0000`, `f64`: `0x7FF8_0000_0000_0000`).
  - Cross-target bit-level `NaN` payload preservation is implementation-defined in hosted native arithmetic unless explicitly canonicalized via stdlib intrinsics; `NaN != NaN` holds universally per IEEE-754.
- **No Implicit FMA Contraction:** Compilers MUST NOT implicitly fuse `a * b + c` into a single fused multiply-add (`fma`) instruction (`-ffp-contract=off` baseline in generated C builds). Single-rounding FMA is available only through explicit opt-in intrinsics/stdlib calls.
- **No Unsafe Fast-Math:** Global `-ffast-math` / reassociation / finite-math assumptions are forbidden in default compilation profiles; they break IEEE-754 contract proofs and determinism.

---

## 10. Extension Seams, Namespaced Attributes, Editions & Deprecation Lifecycle *(1.0 Pre-Freeze, Normative)*

- **Open Extension Seams:** Third-party tools integrate strictly via the 6 seams in Section 0.1 (`FcoreV2`/`HirCfg` wire envelope, `@vendor.attr(...)`, canonical diagnostic JSON + SARIF adapter, out-of-process pure IR analyzers per [docs/ANALYZER_CONTRACT.md](docs/ANALYZER_CONTRACT.md) / optional future Wasm-sandboxed lint passes, `edition`/`fermix capabilities` gating, and `fermix-pkg` build-graph separation). Extensions MUST obey the 3 sealed redlines in Section 0.2.
- **Namespaced Attributes (`@vendor.attr(...)`):**
  - Core compiler attributes use single identifiers (`@packed`, `@must_use`, `@align(N)`).
  - External/vendor attributes MUST use dot-qualified names (`@vendor.attr(...)`, using `.` per `E1005`, never `::`). Unrecognized `@vendor.*` attributes are syntax-checked as `Attribute` nodes (Section 4), preserved verbatim in AST/IR metadata, and MUST NOT alter core type-checking, ownership, or ABI layout semantics unless explicitly implemented by an opted-in compiler extension contract.
- **Editions:**
  - Breaking surface-syntax or default-policy changes are introduced only at named language editions (declared in `fermix.toml` / module metadata).
  - All editions compile to the same canonical `FcoreV2 -> HirCfg` IR and `"FMX1"` ABI line within a major version so mixed-edition packages interoperate seamlessly.
- **Deprecation Lifecycle:**
  1. *Active:* Canonical documented spelling.
  2. *Deprecated (Warning):* Emits structured deprecation diagnostic with `fix_id` and automated `fermix-fmt` / migration guidance for at least one full minor release cycle (minimum 2 beta/minor releases before 1.0 GA where applicable).
  3. *Edition-Removed / Error:* Rejected deterministically with a clear diagnostic pointing to the canonical replacement (e.g. removed `@saturating_*` / `@wrapping_*` aliases under `E1005`).

---

## 11. Official Conformance Test Suite & Implementation-Defined vs. UB Boundary *(1.0 Pre-Freeze, Normative)*

- **Official Conformance Test Suite:**
  - A compiler implementation conforms to Fermix 1.0 iff it passes the canonical language conformance suite (`tests/` + `bootstrap/stage1/tests/`), the ABI v1 verification suites (`scripts/verify-abi-v1.py`, `scripts/verify-abi-adversarial.py`), and repository governance gates (`scripts/verify-governance.py`), producing matching pass/fail outcomes, diagnostic codes (`E0xxx–E6xxx`), and deterministic outputs on `LP64` and `ILP32` targets.
- **Defined, Implementation-Defined, and Undefined Behavior Boundary:**
  - **Defined (Normative, Portable):** Two's-complement wrapping signed integer arithmetic (`fmx_wrap_*`), explicit `@sat_*`/`@wrap_*`/`@checked_*` intrinsics, default bounds-checked array/slice indexing, ANF left-to-right evaluation order (Section 7), LIFO `Drop`/`defer`/`errdefer` ordering, `T ! E` union layout, and `"FMX1"` wire headers.
  - **Implementation-Defined (Must Be Documented by Target):** Pointer width (`sizeof(void *)` = 4 on `ILP32`/`wasm32`, 8 on `LP64`), `alignof(int64_t/uint64_t/double)` per target C ABI, internal field order/padding of non-`frozen` `struct`, exact quiet `NaN` payload bits outside canonicalized contexts, and stack-frame sizing.
  - **Undefined Behavior (Restricted Strictly to `raw(...)` / FFI Contracts):** Safe Fermix code (free of `raw(Mem)`, `raw(Asm)`, and `raw(FFI)`) has **zero language-level undefined behavior**; out-of-bounds accesses, arithmetic domain violations (`MIN / -1`, div-by-zero where guarded), and failed `requires` traps fail deterministically via `fermix_trap_code`. Undefined behavior can arise **only** when user code violates hardware/C ABI invariants inside explicit `raw(Mem)`, `raw(Asm)`, or `extern "C"` (`raw(FFI)`) boundaries (e.g., dereferencing invalid/dangling/unaligned raw pointers, violating `restrict`/exclusivity behind raw pointers, writing invalid inline assembly clobbers, or supplying a mismatched C ABI declaration).

