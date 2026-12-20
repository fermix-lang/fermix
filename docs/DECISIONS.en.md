**When to read**: Read before modifying Fermix's ownership semantics, generics pipeline, contract verification, backend architecture, or repository governance baseline.
**Single source of truth**: Operational red lines live in [AGENTS.md](../AGENTS.md); language grammar and semantics live in [SPEC.md](../SPEC.md).
**Maintenance boundary**: Every ADR strictly uses three sentences (**Decision / Rationale / Forbidden rollback**); append numbered entries for major decisions and never delete historical ADRs.

[简体中文](DECISIONS.md) | English

# Architecture Decision Records (ADR)

## ADR-01: Deterministic Automatic `Drop` + `defer` + `@must_use` Wired to `ValueWitnessTable.destroy` {#adr-01}

- **Decision**: Layer deterministic LIFO scope-exit destruction (`interface Drop { fn drop(sink self: Self); }`) on top of local Mutable Value Semantics (MVS), retain `defer` for untyped cleanup, enforce `@must_use` on annotated return values, and automatically set `ValueWitnessFlags::HAS_DESTRUCTOR` (wired to `destroy_symbol`) for `resilient struct` types implementing `Drop`.
- **Rationale**: `inout`/`sink` eliminates dangling references but cannot prevent nested heap resource leaks (such as `Vec[Str]`), whereas pure linear types make generic composition overly verbose; deterministic `Drop` closes both memory-management safety and resilient dynamic-library lifecycles.
- **Forbidden rollback**: Never rely solely on manual `*_free` calls as the language-level resource story, and never let `resilient struct` `ValueWitnessTable` generation ignore user `Drop` implementations.

## ADR-02: Definition-Site Generic Type Checking Before Monomorphization {#adr-02}

- **Decision**: The compiler frontend must run definition-site generic checking against declared `where T: Interface` bounds before invoking `monomorphize_module`, followed by fuel-bounded monomorphization and concrete HIR ownership/capability/contract verification.
- **Rationale**: Checking only after monomorphization (the C++ template model) leaves uninstantiated generic bodies unverified and produces delayed, instantiation-site diagnostics that undermine Fermix's human- and AI-friendly local reasoning goals.
- **Forbidden rollback**: Never skip definition-site generic checking in `fermix check` or `fermix build` and rely exclusively on post-monomorphization diagnostics.

## ADR-03: Non-Escaping Borrowed Projections (`subscript` / `yield`) Instead of `'a` Lifetimes {#adr-03}

- **Decision**: Preserve `'a`-free value semantics and the ban on bare references in struct fields, while adding Hylo-style `subscript` / `yield` non-escaping borrowed projections (`yield` for immutable access, `yield inout` for exclusive mutable access) enforced strictly within the caller's scope.
- **Rationale**: Generational arenas and handles alone cannot express zero-copy slice views or ergonomic container indexing; `subscript`/`yield` provides safe, zero-copy local projections without introducing viral lifetime annotations.
- **Forbidden rollback**: Never reintroduce explicit `'a` lifetime annotations or permit bare references inside struct fields to work around container access.

## ADR-04: Dual-Track `where` Contracts (`requires` Prove-or-Trap vs `static requires`) {#adr-04}

- **Decision**: Split `where` value contracts into two explicit tracks: standard `requires` / `ensures` are eliminated when statically proven and lowered to runtime traps when `Unknown` (recorded in the check report), while `static requires` / `static ensures` fail compilation (`E3007` / `E3004`) whenever static proof is `Unknown` or `Violated`.
- **Rationale**: Interval abstract interpretation inevitably yields `Unknown` on non-linear arithmetic or complex loop invariants; explicit dual tracks balance everyday ergonomics with deterministic zero-overhead proof guarantees for hot or safety-critical paths.
- **Forbidden rollback**: Never silently downgrade `static requires` to a runtime check when unproven, and never drop unproven `requires` checks without emitting a runtime trap.

## ADR-05: Zero External Rust Dependencies, Cross-Platform C23 First-Class Backend, Experimental `x86_64` Linux Backend {#adr-05}

> **[Status: Superseded by Stage-0 Archive]** Clauses below referencing the 11 Stage-0 Rust workspace `crates/*` and `fermix-codegen-x86` are preserved for historical reference only; Stage-0 has been archived per [ADR-10](#adr-10) and the active compiler is the zero-Rust Stage-1 self-hosted toolchain.

- **Decision**: Keep all 11 Stage-0 compiler crates strictly free of external Rust dependencies, elevate the ISO C23 backend into a cross-platform first-class backend (auto-detecting `CC` -> `gcc` -> `clang` -> `zig cc` with zero hardcoded Linux paths), and explicitly designate `fermix-codegen-x86` as an experimental `x86_64-linux-sysv` backend with clear host-platform diagnostics.
- **Rationale**: Pulling in heavy native backend crates (e.g. Cranelift/LLVM) before v0.2 semantics stabilize slows iteration, whereas a portable C23 backend delivers cross-OS optimization with zero external Rust dependencies.
- **Forbidden rollback**: Never hardcode host paths such as `/tmp/tools/gcc15` or `/usr/bin/as` in source or tests, and never add external Cargo dependencies to `crates/*` without a new ADR.

## ADR-06: Independent Mechanical Governance, Dual Licensing, and SPEC-as-SSOT {#adr-06}

- **Decision**: Adopt official dual licensing (`LICENSE` Apache-2.0 + `LICENSE-MULAN` MulanPSL-2.0), bilingual top-level documentation, `AGENTS.md`, SHA-pinned CI and PR governance checks (`scripts/verify-governance.py`), and enforce `SPEC.md` as the single source of truth for syntax, diagnostic codes, and ABI rules.
- **Rationale**: Rapid compiler iteration easily drifts across spec, diagnostics, and cross-platform builds unless guarded by independent, deterministic mechanical gates rather than prose promises.
- **Forbidden rollback**: Never modify grammar or diagnostic codes without updating `SPEC.md` and tests in the same change, never use unpinned GitHub Actions tags, and never add a root `TODO.md`.

## ADR-07: Official Brand Identity as Fermix (`.fmx`, `fermix.toml`, `"FMX1"` ABI Magic) {#adr-07}

> **[Status: Superseded by Stage-0 Archive]** The clause below referencing 11 Stage-0 Rust workspace crates (`crates/*`, `fermix-*` prefix) is superseded by the Stage-0 archive; the Fermix brand name, `.fmx`, `fermix.toml`, `"FMX1"`, and `fermix_v1__` identifiers remain active.

- **Decision**: Formally name the language **Fermix** (derived from *Fermions* and the Pauli exclusion principle) and standardize all tooling and binary identifiers: `fermix` CLI, `.fmx` source extension, `fermix.toml` manifest, `fermix-*` workspace crates, `"FMX1"` (`0x464D_5831`) resilient `ValueWitnessTable` magic, and `fermix_v1__` symbol mangling prefix.
- **Rationale**: The earlier prototype name collided with generic mathematical notation and existing trademarks; Fermix establishes an unambiguous independent identity that directly echoes MVS exclusive `inout` non-aliasing semantics.
- **Forbidden rollback**: Never reintroduce or mix legacy prototype naming prefixes in public ABI symbols, CLI surfaces, crates, or documentation.

## ADR-08: Global Content-Addressed Build Cache with Automatic LRU Eviction {#adr-08}

- **Decision**: Implement a user-level global content-addressed build cache in `fermix-pkg` and `fermix-cli` (default `~/.cache/fermix` or `%LOCALAPPDATA%\fermix\cache`, overridable via `FERMIX_CACHE_DIR`), keyed by SHA-256 of canonical generated source, ABI/version, backend flags, and host target to deduplicate compiled binaries and the `fermix-std` static runtime across workspaces, bounded by automatic LRU eviction (`FERMIX_CACHE_MAX_MB`, default 512 MiB) and managed via `fermix cache status|gc|clean`.
- **Rationale**: Per-workspace `target/` directories duplicate identical dependency builds across repositories and silently accumulate tens to hundreds of gigabytes of stale artifacts; a bounded global content-addressed cache delivers fast rebuilds without disk bloat.
- **Forbidden Rollback**: Never emit unbounded per-workspace private build-cache trees or remove automatic LRU size enforcement from the global cache.

## ADR-09: Capability-Scoped Fine-Grained `unsafe(Cap)` Replacing Monolithic `unsafe {}` (Surface Syntax Unified to `raw(Mem|Asm|FFI)` in [ADR-11](#adr-11)) {#adr-09}

- **Decision**: Forbid unscoped bare escape-hatch blocks (`E2006`), requiring every low-level escape hatch to name explicit raw capabilities (originally `unsafe(RawMem)`, `unsafe(Asm)`, or `unsafe(FFI)`, unified in [ADR-11](#adr-11) to `raw(Mem)`, `raw(Asm)`, or `raw(FFI)`) matched by explicit `using(Mem)` / `using(Asm)` / `using(FFI)` on the enclosing function (`E2007`); `Mem` (formerly `RawMem`) and `Asm` are never granted implicitly, even to `main`.
- **Rationale**: A single monolithic `unsafe` keyword conflates FFI calls, raw memory access, and inline assembly, obscuring privilege boundaries for both human and AI reviewers; binding escape hatches to fine-grained `using(...)` capabilities keeps audit surfaces narrow and visible at function signatures.
- **Forbidden Rollback**: Never re-enable unscoped `unsafe {}` or `raw {}` blocks or grant `Mem`/`Asm` implicitly to `main`.

## ADR-10: Post-Bootstrap Architecture — Flat Handle HIR, Auditable C23 Source Seed, and Stage-0 Freeze Criterion {#adr-10}

- **Decision**: Evolve the pure-Fermix Stage-1 compiler onto a single flat integer-handle HIR layer above `fmx_ast_*` (hosting MVS checking, deterministic `Drop` injection, dual-track `where` contracts, and multi-backend emission), ship a deterministically generated plain-text `bootstrap/seed/fermix1.c` source seed for zero-Rust bootstrapping with only a host C23 compiler, and freeze Rust Stage-0 as a read-only reference once Stage-1 passes the full example suite, multi-file `import`, and global cache gates.
- **Rationale**: Checking opaque binary bootstrap seeds (such as `.wasm` blobs) into Git creates supply-chain audit and distro reproducibility friction, whereas a plain-text C23 seed verifies byte-for-byte fixed-point self-hosting with zero Rust installed; a single flat HIR prevents parser-emitter sprawl while keeping future native backends decoupled.
- **Forbidden Rollback**: Never commit opaque precompiled binary bootstrap blobs to the repository, and never delete Rust Stage-0 before Stage-1 passes the full example suite and fixed-point CI gates.

## ADR-11: Fermix Surface Syntax & Call Style Unification (`raw(Cap)`, `.` Paths, `catch =>`, `*var T`, Unified Call Style; Item 5 Superseded by [ADR-14](#adr-14)) {#adr-11}

- **Decision**: Unify Fermix's surface syntax and call style across six rules: (1) replace `unsafe(RawMem|Asm|FFI)` / `using(RawMem|Asm|FFI)` with `raw(Mem|Asm|FFI)` / `using(Mem|Asm|FFI)` and retire the `unsafe` keyword and `unsafe fn` while preserving `E2006`/`E2007`; (2) retire `::` in favor of `.` for module paths, enum variants (`Enum.Variant`), and explicit generic calls (`f.[T](x)`); (3) unify error capture syntax to `expr catch e => body` (matching `match` arms instead of `catch |e|`); (4) represent raw pointer types as `*T` and `*var T`, retiring the `mut` keyword; (5) **[Superseded by ADR-14]** canonicalize `where requires <expr>` and `where static requires <expr>` without outer parentheses; and (6) standardize capability and escape-hatch call style (`using(Cap)`, `raw(Cap)`) to eliminate legacy Rust surface conventions.
- **Rationale**: Early prototype syntax mixed `::`, `|e|`, `*mut T`, `unsafe(RawMem)`, and parenthesized `requires(...)` across features, fracturing Fermix's cohesive `let`/`var`, `=>`, and `.` mental model for both human and AI authors.
- **Forbidden Rollback**: Never reintroduce `unsafe`, `mut`, `::` path/generic separators, or `catch |e|` as canonical syntax in `SPEC.md`, examples, or the self-hosted frontend. (Item 5's paren-free `where requires` rule is **Superseded by [ADR-14](#adr-14)**.)

## ADR-12: 100% Memory Safety & Zero-Data-Race Concurrency (Three Lines of Defense) {#adr-12}

- **Decision**: Mechanically enforce 100% memory safety and zero-data-race concurrency across language semantics, C23 codegen, and CI through three lines of defense: (1) **Line 1 (Zero-UB Single-Threaded Foundation)**: pass `-fwrapv` across all C23 backends for deterministic two's-complement signed wrapping, emit default bounds-checked array indexing (`fermix_trap` unless statically proven in-bounds), and enforce Stage-1 flow-sensitive `sink` move tracking plus field-level `inout` non-aliasing; (2) **Line 2 (MVS Zero-Data-Race Concurrency without `'static` Hell)**: make pure value types auto-`Send`, require explicit `sink` ownership transfer across threads, mark raw-pointer/handle types non-`Send` (`E5001`), require explicit `using(Spawn)` capability to spawn threads (`E5002`, never implicitly granted to `main`), and provide scoped `parallel` borrowing alongside three audited shared-state channels (`Atomic`, `Channel`, `Mutex`); (3) **Line 3 (Three-in-One Sanitizer Gate)**: add ThreadSanitizer (TSan) Check 4 to `scripts/verify-quality.py` alongside ASan + UBSan for mechanical spatial, temporal, and concurrency safety enforcement in CI.
- **Rationale**: Single-threaded value semantics alone cannot eliminate signed-overflow UB in C backends, unchecked array indexing, or cross-thread data races, while adopting Rust-style `'static` lifetime bounds would erode Fermix's `'a`-free mental model; these three lines of defense close spatial, temporal, and concurrency safety end-to-end with zero lifetime annotations.
- **Forbidden Rollback**: Never strip `-fwrapv` or default array bounds-check `fermix_trap` guards from C23 codegen, never allow non-`Send` raw-pointer/handle values across thread boundaries or grant `Spawn` implicitly to `main`, and never remove the TSan Check 4 concurrency gate from `scripts/verify-quality.py`.

## ADR-13: Zero-`raw(FFI)` RAII Safe Stdlib, Scoped `parallel` & Slice Bounds Trap, Bitwise Mask Interval Narrowing, and `Result` Hot/Cold Branch Codegen {#adr-13}

- **Decision**: Harden ADR-12's safety and performance guarantees across four pillars: (1) **Zero-`raw(FFI)` RAII Safe Standard Library**: encapsulate all `extern "C"` declarations and `raw(FFI)` blocks inside audited stdlib modules `std/sync.fmx` (`Send` RAII handles `AtomicI64`, `MutexI64`, `ChannelI64`, `JoinHandle` and non-`Send` auto-unlocking `MutexGuardI64`) and `std/collections.fmx` (pointer-owning, automatically non-`Send` RAII `SafeString` and `VecI64` with deterministic `impl Drop`), forbidding `raw(FFI)`, `extern "C"`, and manual `fmx_*_free` calls in business concurrency code (`examples/concurrency_safe.fmx`); (2) **Scoped `parallel { ... }` Structured Concurrency & Default Slice (`[T]`) Bounds Trap**: enforce `using(Spawn)` (`E5002`) on scoped `parallel { ... }` blocks with deterministic scope-exit join, emit default `fermix_trap` bounds checks on slice (`[T]`) indexing alongside fixed arrays, and reject non-`Send` values (`*T`/`*var T`, `SafeString`, `VecI64`, `MutexGuardI64`, and pointer-bearing structs) with `E5001` across all cross-thread transfer calls (`fmx_thread_spawn_i64`, `spawn_*`, `scoped_spawn`, `fmx_chan_send`, `chan_send`) in both Stage-0 and Stage-1; (3) **Bitwise Mask Interval Narrowing & `Result` Hot/Cold Branch Codegen**: narrow `x & c` (for constant `c >= 0`) to `[0, c]` in the interval domain to eliminate provably safe bitmask/ring-buffer bounds checks, and upgrade `FMX_LIKELY`/`FMX_UNLIKELY` in C23 codegen to `__builtin_expect_with_probability(!!(x), 1|0, 0.9999)` (with `__builtin_expect` fallback) to defeat branchless `cmov` speculation on GCC 15+ and keep `Ok` hot paths straight-line; (4) **Quality Gate Hardening**: add Check 5 to `scripts/verify-quality.py` mechanically asserting zero `raw(FFI)` / manual `*_free` in `examples/concurrency_safe.fmx` and verifying Stage-1 negative safety diagnostics (`E5001`, `E5002`, `E1002`).
- **Rationale**: Safe concurrency abstractions are hollow if application code still requires manual `raw(FFI)` blocks and `*_free` calls; meanwhile, systems kernels and parsers rely heavily on power-of-two bitmask indexing and low-error-rate `Result` hot paths that must optimize cleanly without weakening memory or concurrency safety.
- **Forbidden Rollback**: Never reintroduce `raw(FFI)` or manual `fmx_*_free` calls into `examples/concurrency_safe.fmx`, never remove default slice (`[T]`) bounds-check traps or downgrade `FMX_LIKELY`/`FMX_UNLIKELY` probability hints, and never weaken or bypass Check 5 negative safety diagnostic gates in `scripts/verify-quality.py`.

## ADR-14: Canonical Parenthesized `where requires(...)` Contracts (E3, Supersedes ADR-11 Item 5) {#adr-14}

- **Decision**: Per `SPEC.md` Design Principle #8 (E3) and Section 3.7, establish parenthesized contract predicates — `where requires(<bool_expr>)`, `where static requires(<bool_expr>)`, `where ensures(<bool_expr>)`, `where static ensures(<bool_expr>)`, and `invariant(<bool_expr>)` — as the single canonical spelling, mechanically normalized from legacy unparenthesized forms by `fermix-fmt`, superseding [ADR-11](#adr-11) item (5).
- **Rationale**: Unparenthesized `where requires <expr>` conflicted with `invariant(...)`, `using(...)`, `raw(...)`, and LL(k) delimiter clarity when chaining multiple clauses or complex expressions; parenthesizing all contract predicates yields one unambiguous canonical form consistent with the rest of Fermix's call-style grammar.
- **Forbidden Rollback**: Never reintroduce unparenthesized `where requires <expr>` or `where static requires <expr>` as canonical syntax in `SPEC.md`, examples, or formatter output.

## ADR-15: Two-Tier Core IR Contract (`FcoreV2Module` -> `HirCfg`) and Non-Bypass Invariant {#adr-15}

- **Decision**: Ratify an explicit two-tier Core IR contract (see [CORE_IR.md](CORE_IR.md), Refs: `#366`, `#121`): **Tier 1 (Structured `FcoreV2Module`, `bootstrap/stage1/src/fcore_v2.fmx`)** is the canonical mid-end SSOT using compile-time strongly-typed newtype handles (`TypeId`, `FnId`, `ExprId`, `DeclId`, `SymId`, etc., `#395`) to serve readable ISO C23 emission and Lean 4 formal proof export; **Tier 2 (Flow-Sensitive SSA/CFG `HirCfg`, `bootstrap/stage1/src/hir_cfg.fmx`)** is lowered strictly from `FcoreV2Module` via a single canonical lowering seam to serve deep flow-sensitive static analysis (alias/move/escape checks) and `backends/native/` optimization and register allocation (`#121`); migration proceeds in three stages: Step 1 (`FcoreV2Module -> HirCfg` lowering seam) -> Step 2 (migrate `checker.fmx` alias/escape passes onto `FcoreV2Module` + `HirCfg`) -> Step 3 (converge `backends/native/` onto `FcoreV2Module -> HirCfg`).
- **Rationale**: Forcing a single IR to satisfy both readable structured C23/Lean 4 emission and SSA/CFG optimization/register allocation couples conflicting concerns, invites semantic drift, and encourages redundant parsing; separating the structured SSOT from the flow-sensitive CFG behind one canonical lowering seam preserves proof/output readability while giving deep analysis and native codegen a single authoritative dataflow model.
- **Forbidden Rollback**: Never add analysis or backend passes that bypass `FcoreV2Module` to independently re-scan raw token streams or introduce duplicate CFG representations outside `hir_cfg.fmx`.

