# Fermix Threat Model & Security Boundaries

> **Status**: Current for `fermix` `2026.12.29-abi1` / `ABI 1.0.0` (`"FMX1"`), `fmx-lean-v1` (obligations), `fmx-lean-v2` (bridge), `fmx-tv-v3` (translation validation), pinned `fermix-formal` SHA `9896041e8defab49fafb0c27b931d2a02c9b7185` (`ssot/manifest.json`).
> **Audience**: External C/kernel engineers and security auditors.
> **Related**: [TCB Audit & Seed Hygiene](TCB_AUDIT.md) · [Security Policy](../SECURITY.md) · [ABI Specification (`"FMX1"`)](abi.md) · [Language Specification](../SPEC.md) · [Stage-0 Freeze & Bootstrap](STAGE0_FREEZE.md)

This document states candidly what Fermix **proves**, what it **enforces statically or dynamically**, what sits in the **Trusted Computing Base (TCB)**, and what is **explicitly out of scope**.

---

## 1. Machine-Checked Guarantees (`fermix-formal`)

The sibling repository [`fermix-formal`](https://github.com/fermix-lang/fermix-formal) formalizes Fermix's core metatheory in **Lean `v4.36.0`** (`lean-toolchain`, zero external dependencies). All proof modules (`FermixFormalCore`, `Solution`, `SpecCheck`) have zero `sorry`, zero `unsafe`/`partial`/`extern`/`implemented_by`, and zero custom axioms, checked strictly within `{propext, Quot.sound, Classical.choice}` by `AuditEnv.lean` (Layer 1) after `Challenge.lean` / `AuditAxioms.lean` retirement. CI applies triple checking: Lean 4 kernel (`lake build --wfail` with `-DwarningAsError=true`), standalone `leanchecker`, and independent Rust kernel replay via `nanoda` (`lean4export` + `nanoda_bin` with `unsafe_permit_all_axioms: false`).

| Area | Primary Modules | Key Verified Properties |
| --- | --- | --- |
| **Core types & MVS exclusivity / non-escape** | `Types.lean`, `MVS.lean`, `Projection.lean`, `Closures.lean`, `BorrowSlice.lean`, `E2AnfExclusivity.lean` | `send_no_raw_ptr`, `exclusivity_forbids_rw_and_ww_alias`, `sink_flow_soundness`, `lifo_drop_sound`, `projected_cannot_escape`, `projection_never_dangles`, `closure_cannot_escape_captured_scope`, `in_borrow_shared_read_sound`, `inout_in_alias_rejected`, `mut_slice_overlap_rejected`, `slice_escape_rejected`, `slice_inbounds_safe`, `suffix_exclusive_iff_prefix`, `suffix_sink_no_double_free`. |
| **Capability confinement & attenuation lattice** | `Capabilities.lean`, `CapAttenuation.lean` | `capability_confinement`, `main_lacks_privileged_caps`, `multi_cap_confinement`, `pure_safe_no_raw_ptr_or_mmio`; monotonic attenuation (`attenuate_le_parent`, `attenuateChain_le_parent`), untrusted assembly taint collapse (`attenuateChain_untrusted_asm_collapse`), fail-closed bottom on invalid/unsigned/incompatible algorithms (`ceiling_fail_closed_bot`, `attenuate_invalid_sig_eq_bot`), cross-guest and ring-0 isolation (`attenuate_cross_guest_request_none`, `attenuate_ring0_bridge_isolated`). |
| **`fmx-tv-v3` translation-validation scope** | `TranslationValidator.lean`, `CfgDataflow.lean`, `CoreIrLowering.lean`, `C23Refinement.lean`, `FlattenAudit.lean`, `BorrowSlice.lean`, `SourceCrossCheck.lean` | Witness validators for `fmx-tv-v1`/`v2` (`drop`, `bce`, `cursor-bce`) and `fmx-tv-v3` (`kind: "cfg"`, `"core-ir"`, `"c23-refinement"`, `"flatten-audit"`, `"borrow-slice"`). `SourceCrossCheck.lean` independently cross-checks `.fmx`/`.c` fragments to remove `emit_tv.fmx` from the TCB for checked fragments. |
| **Resilient ABI & layout** | `ResilientABI.lean`, `PwtMonotonicPrefix.lean`, `ResilientGenericStride.lean` | Zero-padding `"FMX1"` headers, monotonic-prefix PWT subtyping/dispatch (`prefixSub_preserves_slot`, `pwt_dispatch_sound`), and aligned VWT generic stride/disjointness (`alignedStride_spec`, `elem_slots_disjoint`). |

**Scope caveat**: `fermix-formal` proves soundness of the **modeled** core semantics, lowering rules, and witness validators—not the entire Stage-1 compiler binary. Known modeled-vs-implemented gaps are tracked explicitly in `fermix-formal/docs/ROADMAP.md` (for example, `Interval.lean` records `unbounded_add_unsound_under_fwrapv`, closed in archived Stage-0 `interval.rs` with the Stage-1 interval port tracked as open).

---

## 2. Compiler & Runtime Static/Dynamic Defenses

1. **Tri-state integer arithmetic (`SPEC.md`)**
   - **Wrapping**: `@wrap_add.[T]`, `@wrap_sub.[T]`, `@wrap_mul.[T]` (plus defined two's-complement wrapping signed arithmetic `fmx_wrap_*`).
   - **Saturating**: `@sat_add.[T]`, `@sat_sub.[T]`, `@sat_mul.[T]`, `@sat_clamp.[T]`.
   - **Checked**: `@checked_add.[T]`, `@checked_sub.[T]`, `@checked_mul.[T]`, `@checked_div.[T]` returning `bool` and writing `inout out` without UB on overflow, division by zero, or signed `T::MIN / -1`.
2. **Bounds checking, BCE, and deterministic traps (`SPEC.md`, `runtime/fermix_std.h`)**
   - Arrays and slices are bounds-checked by default. Bulk slice intrinsics (`@copy_slice`, `@move_slice`, `@fill_slice`) perform a single overflow-safe entry check (`off >= 0 && len >= 0 && off <= slice.len && len <= slice.len - off`).
   - Bounds-check elimination (BCE) removes checks only when statically justified (bitmask, fixed-array, multi-slice `min(len)`, or fixed-window/cursor-guard offset proofs).
   - Freestanding/library builds trap via pluggable `void fermix_trap_code(uint32_t trap_code)` (overridable via `FMX_TRAP(code)`) with canonical codes: `FMX_TRAP_OOB = 1`, `FMX_TRAP_CONTRACT = 2`, `FMX_TRAP_UNREACHABLE = 3`, `FMX_TRAP_AUDIT = 4`, `FMX_TRAP_ARITH = 5`.
   - **Integer-handle byte-string lifetime (`runtime/fermix_std.h`)**: `fmx_str_as_cstr(h)` returns a single-owner borrowed pointer into the string-pool slot; concurrent `fmx_str_push_*` / `fmx_str_free` on the same handle may reallocate or free the backing buffer and invalidate the pointer. Multithreaded C consumers must use `fmx_str_copy_cstr(h, buf, cap)` to copy a NUL-terminated snapshot while holding the runtime pool lock.
3. **Explicit capability scoping & purity gates (`SPEC.md`)**
   - Bare `raw { ... }` is rejected (`E2006`). Callers must name explicit capabilities (`raw(Mem)`, `raw(Asm)`, `raw(FFI)`) and declare matching `using(...)` on the enclosing function (`E2007`). `Mem` and `Asm` are never granted implicitly, even to `main`.
   - **`E2008` (no opt-out)**: Any declared `using(...)` capability (or expanded alias component) not consumed in the body or transitive call subtree is rejected at compile time.
   - **`E4002`**: `ghost` / `observe` code is rejected if it mutates runtime state, uses `raw(...)`, takes `inout`, or calls non-pure/FFI functions; it is erased completely (0 bytes, 0 runtime symbols) during C23 emission.
   - **`E4001`**: Passing non-`frozen` (`resilient`) structs by value across `extern "C"` / `export "C"` is rejected.
4. **`"FMX1"` resilient ABI layout checks (`docs/abi.md`, `SPEC.md`)**
   - Resilient structs and interfaces emit canonical 40-byte zero-implicit-padding `"FMX1"` (`0x464D5831`, `abi_major = 1`) headers for `fermix_vwt_t` (VWT) and `FmxPwtHeader` / `fermix_pwt_t` (PWT).
   - Verified byte-for-byte across `LP64` and `ILP32` by golden snapshots (`scripts/verify-abi-v1.py`) and C/C++/Rust adversarial tests (`scripts/verify-abi-adversarial.py`).
   - *Not yet shipped*: Compiler-native `.fmxlib` linking, cryptographic signature verification, and binding `using(...)` capabilities or `"FMX1"` ABI hashes into compiler-emitted signing transcripts remain planned contracts (`docs/abi.md`, `README.md`).

---

## 3. Trusted Computing Base (TCB) & Out-of-Scope Assumptions

### In the TCB (Unproved in Lean 4)
- **Stage-1 frontend & compiler implementation** (`bootstrap/stage1/` and generated seed `bootstrap/seed/fermix1.c`): lexer, parser, desugaring, typechecker, and emitters are **not** Lean-proved. Confidence relies on byte-for-byte self-hosting fixed-point verification (`verify-bootstrap.py`), regression suites, and differential/translation-validation checks (`fmx-tv-v3`).
- **Pure C23 runtime** (`runtime/fermix_std.{c,h}`): handwritten freestanding/hosted helpers (measured footprint in [TCB Audit](TCB_AUDIT.md)).
- **Downstream C23 compiler & flags**: `gcc`, `clang`, or `zig cc` (discovered via `CC`/`PATH`), optimizer correctness, and `-fwrapv` / target ABI semantics where relied upon; host `libc` when using `--profile=hosted`.
- **Linker, loader, OS kernel, and hardware**: ELF/dynamic linker, memory protection enforcement, and CPU execution/microarchitecture.
- **Experimental native backend**: `fermix-native` / `backends/native/elf64_direct.fmx` is currently an experimental subset (fixed `BUF_CAP = 4096` byte code buffer), not a hardened general-purpose replacement for the C23 backend.

### Explicit Non-Goals & Out-of-Scope Threats
- **Unchecked code inside `raw(Mem)`, `raw(Asm)`, or `raw(FFI)` (`extern "C"`)**: Safe Fermix code has zero language-level UB, but dereferencing dangling/unaligned raw pointers, violating aliasing behind raw pointers, writing invalid inline assembly clobbers, or supplying mismatched C ABI declarations re-introduces UB (`SPEC.md`).
- **Microarchitectural & timing side channels**: Constant-time execution is **not** a compiler-wide guarantee. While specific library primitives may be audited individually (e.g., `WheelInvariants.lean` models branch-free `cswap` algebra for X25519), the C23 backend and host compiler may still introduce timing or cache side channels unless separately audited on the generated binary.
- **Physical resource exhaustion**: Physical stack overflow (e.g., unbounded recursion), OOM / host allocator exhaustion aborts, and hardware faults are out of scope.
- **Supply-chain signing enforcement**: The reference `tools/fermix-pkg/` container does not yet ship a full cryptographic sign/verify engine enforced by the Stage-1 compiler or loader.

---

## 4. Reproducible Audit Commands

Run from a `fermix` repository clone (with plain system `python3` and a C23 host compiler):

```bash
# 1. Self-hosting fixed-point verification (and decoupled PR mode)
python3 scripts/verify-bootstrap.py --from-seed
python3 scripts/verify-bootstrap.py --decoupled

# 2. ABI "FMX1" golden snapshot gate (LP64 / ILP32) & adversarial C/C++/Rust gate
python3 scripts/verify-abi-v1.py
python3 scripts/verify-abi-adversarial.py

# 3. Translation validation (fmx-tv-v3) & Lean triple-check harnesses
python3 scripts/verify-translation-validation.py --formal-dir ../fermix-formal
python3 scripts/verify-lean-triple-check.py --require-lean

# 4. Repository governance, TCB seed hygiene, and example checks
python3 scripts/verify-governance.py
python3 -m unittest tests/test_tcb_seed_hygiene.py tests/test_seed_refresh_automation.py
python3 scripts/verify_examples.py
```

Run from a `fermix-formal` repository clone (requires Lean `v4.36.0` via `elan` and Python 3):

```bash
python3 scripts/check_no_secrets.py --tree
python3 scripts/verify_ssot.py
lake build --wfail FermixFormal FermixFormalCore Solution SpecCheck fmx-tv
lake env lean -DwarningAsError=true AuditEnv.lean
lake env leanchecker FermixFormalCore
lake exe fmx-tv --self-test
```

For reporting unpatched vulnerabilities privately, see [SECURITY.md](../SECURITY.md).
