**When to read**: Read before modifying `crates/`, updating the Stage-1 self-hosting compiler under `bootstrap/stage1/`, or refreshing the zero-Rust C23 bootstrap seed.

> **Archived (Zero-Rust Main Repository)**: Legacy Stage-0 Rust (`Cargo.toml`, `Cargo.lock`, and `crates/*`) has been moved to **[fermix-lang/fermix-stage0-archive](https://github.com/fermix-lang/fermix-stage0-archive)** and removed from `fermix-lang/fermix`. The pure-C23 runtime now lives in `runtime/fermix_std.{c,h}` and standard library modules live in `std/`.

**Single source of truth**: Architecture rationale lives in [ADR-10](DECISIONS.en.md#adr-10); language grammar and diagnostics live in [SPEC.md](../SPEC.md); operational red lines live in [AGENTS.md](../AGENTS.md).
**Maintenance boundary**: Keep this document synchronized with `scripts/verify-bootstrap.py`, `scripts/verify-abi-v1-rc.py`, `scripts/check_stage0_freeze.py`, `scripts/verify-quality.py`, and `scripts/verify-governance.py` whenever the Stage-1 bootstrap chain, freeze gate, ABI snapshot gate, quality gates, or seed refresh procedure changes.

[简体中文](STAGE0_FREEZE.zh-CN.md) | English

# Stage-0 (Rust) Freeze & Zero-Rust Self-Hosting Guide

> **Note / 说明**: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

## 1. Formal & Mechanical Freeze Declaration (Per ADR-10)

In accordance with [ADR-10](DECISIONS.en.md#adr-10), the Rust Stage-0 compiler workspace under `crates/` is formally and **mechanically frozen in CI** in maintenance-only mode.

- **Frozen Scope (`Cargo.toml`, `Cargo.lock`, and `crates/` excluding `crates/fermix-std/runtime/`)**: All 11 Rust crates in `crates/` now serve strictly as a read-only reference implementation and historical baseline. Only **security fixes**, **CI/toolchain compatibility fixes**, and **critical bug fixes** in the shared C23 runtime (`crates/fermix-std/runtime/fermix_std.c`) are permitted.
- **Default CI Retirement (`.github/workflows/ci.yml`)**: Frozen Stage-0 Rust commands (`cargo fmt`, `cargo clippy`, `cargo test --workspace`, `cargo build --release --bin fermix`) are retired from default CI. Default CI validates the repository exclusively through zero-Rust Stage-1 (`bootstrap/seed/fermix1.c` + `bootstrap/stage1/`), governance/harness tests, ABI v1.0.0-beta.1 snapshots, Lean 4.36 triple-check, quantitative quality gates, and FFI/motor-control showcases.
- **CI Mechanical Freeze Gate (`.github/workflows/pr-governance.yml` + `scripts/check_stage0_freeze.py`)**:
  - Any PR that does **not** touch `Cargo.toml`, `Cargo.lock`, or `crates/` (outside `crates/fermix-std/runtime/`) passes immediately on the fast path.
  - Any PR that modifies a frozen Rust Stage-0 path **without** the `stage0-break-glass` label fails red automatically with a bilingual diagnostic.
  - For emergency maintenance, applying the `stage0-break-glass` label allows the PR to proceed and **mandatorily executes** full Stage-0 → Stage-1 → Stage-1 bootstrap parity (`python3 scripts/verify-bootstrap.py --with-stage0`) directly inside the gate.
- **Active Development (`bootstrap/stage1/`)**: All subsequent `#52`, `#32` remaining items, `#30`, `#31`, `#34`, and `#35` work — along with all new language features, semantic checks, lowering passes, optimizations, and compiler architecture work — proceeds strictly in pure Fermix under `bootstrap/stage1/`. Following directory consolidation, `bootstrap/stage1/` keeps a clean top-level layout containing `fermix1.fmx` (orchestrator), `stdlib_core.fmx` (pure-Fermix, zero-C-runtime standard library), `stdlib_generic.fmx` (native generic containers `Vec[T]`, `HashMap[K, V]`, `RingBuf[T]`), `src/` (modular compiler sources), and `tests/` (contract-scoped Stage-1 test fixtures and the unified `verify_examples.py` runner).
- **ABI v1.0.0-beta.1 (`1.0.0-beta.1`) Golden Snapshot Gate (`scripts/verify-abi-v1-rc.py`)**: All ABI v1.0.0-beta.1 C89/C99/C23 freestanding headers, Rust bindings, `.fmxi` interfaces, and `"FMX1"` resilient ABI outputs are locked byte-for-byte in CI against `tests/abi_v1_rc_golden/`.
- **Non-Negotiable Invariants**:
  - Zero external Rust crate dependencies remain enforced across `crates/*` ([ADR-05](DECISIONS.en.md#adr-05)).
  - Opaque precompiled binary bootstrap blobs (such as `.wasm` or native binaries) remain strictly forbidden; the repository ships only the auditable plain-text ISO C23 seed `bootstrap/seed/fermix1.c` ([ADR-10](DECISIONS.en.md#adr-10)).
  - Rust Stage-0 (`crates/`) will not be deleted while it continues to serve as a cross-check reference against `SPEC.md`.

## 2. Zero-Rust Bootstrap Recipe & Standalone Stage-1 CLI

Building, installing, and verifying the self-hosted Fermix Stage-1 compiler requires **zero Rust toolchain** — only a host ISO C23 compiler (`gcc`, `clang`, or `CC`) and Python 3 for the automated verification scripts.

### Zero-Rust One-Line Install

Install `fermix` directly from the auditable ISO C23 seed without Rust:

```bash
# Remote zero-Rust install
curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh

# Or install from a local repository checkout
sh install.sh --from-local
```

### Direct C23 Seed Compilation

Alternatively, compile the checked-in plain-text C23 seed directly with the Fermix C23 runtime:

```bash
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o fermix
```

### Standalone Stage-1 CLI Parity

`fermix` provides complete standalone CLI parity without invoking Rust Stage-0:

| Subcommand | Description |
| --- | --- |
| `fermix build <file.fmx> [-o <out>]` | Compiles and links a native executable backed by the [ADR-08](DECISIONS.en.md#adr-08) content-addressed build cache. |
| `fermix run <file.fmx> [-- args...]` | Builds (via the ADR-08 cache) and executes a Fermix program directly. |
| `fermix test <file.fmx\|dir>` | Discovers, compiles, and runs Fermix test targets. |
| `fermix check <file.fmx>` | Runs Stage-1 static and semantic verification without emitting a binary. |
| `fermix export-h <file.fmx> [-o <out.h>]` | Exports C23/C++23 FFI headers for `frozen` and `resilient` declarations. |
| `fermix bindgen-rust <file.fmx> [-o <out.rs>]` | Generates zero-`unsafe` caller-side Rust bindings for Fermix libraries. |
| `fermix emit <file.fmx> [out.c]` | Emits strict ISO C23 source code for an executable target. |
| `fermix emit --lib <file.fmx> [out.c]` | Emits strict ISO C23 source code for a shared/static library target (no `main` wrapper). |
| `fermix emit-fmxi <file.fmx> [out.fmxi]` | Emits the deterministic plain-text `.fmxi` ABI module interface. |
| `fermix emit-lean <file.fmx> [out.lean]` | Extracts standalone Lean 4 (`fmx-lean-v2`) obligations and theorems. |
| `fermix emit-core <file.fmx> [out.fcore]` | Emits the lowered F-Core IR representation. |
| `fermix emit-tv <file.fmx> [out.json]` | Emits `fmx-tv-v3` translation-validation and flatten-audit witnesses. |
| `fermix cache status\|gc\|clean` | Inspects, LRU-garbage-collects, or clears the [ADR-08](DECISIONS.en.md#adr-08) global content-addressed build cache. |
| `fermix version` | Prints the Stage-1 compiler version and build metadata (`--format=json` supported). |
| `fermix help` | Displays CLI usage (`--help` / `-h` / `fermix <cmd> --help`). |

### Automated One-Command Verification

Run the end-to-end zero-Rust bootstrap and ABI v1.0.0-beta.1 golden snapshot gates:

```bash
python3 scripts/verify-bootstrap.py
python3 scripts/verify-abi-v1-rc.py
```

This single command:
1. Compiles `bootstrap/seed/fermix1.c` + `crates/fermix-std/runtime/fermix_std.c` into `stage1_seed` with `-std=c23 -O2 -Wall -Wextra -Werror`.
2. Runs `stage1_seed` on the thin orchestrator `bootstrap/stage1/fermix1.fmx` (which imports the cohesive compiler modules under `bootstrap/stage1/src/`) to emit `stage2.c`.
3. Asserts **byte-for-byte SHA-256 parity** between `bootstrap/seed/fermix1.c` and `stage2.c`.
4. Verifies the stripped `stage1_seed` binary size against `FERMIX1_SIZE_LIMIT_BYTES` (`<= 768 KiB`, see [docs/BINARY_SIZE_BUDGET.md](BINARY_SIZE_BUDGET.md)) and runs the unified Stage-1 example/contract test runner (`bootstrap/stage1/tests/verify_examples.py`) plus `examples/prod_packet_kernel` C + Python hosts by default (`--from-seed` and `--full` remain accepted for backward compatibility; pass `--with-stage0` to audit legacy Rust Stage-0 parity).
5. `python3 scripts/verify-abi-v1-rc.py` regenerates the ABI v1.0.0-beta.1 (`1.0.0-beta.1`) freestanding C89/C99/C23 headers, Rust bindings, `.fmxi` interfaces, and `"FMX1"` resilient ABI outputs using zero-Rust `fermix` and diffs them byte-for-byte against `tests/abi_v1_rc_golden/`.

### Quantitative Quality Gate (Wired into CI)

Run the quantitative quality gate enforced in CI:

```bash
python3 scripts/verify-quality.py
```

This gate enforces five checks (covering the [ADR-12](DECISIONS.en.md#adr-12) ASan + UBSan + TSan three-in-one sanitizer gate and [ADR-13](DECISIONS.en.md#adr-13) safety diagnostic gate):
1. **ASan + UBSan runtime verification**: Compiles and executes examples, tests, and kernel targets under AddressSanitizer and UndefinedBehaviorSanitizer.
2. **Stripped binary size ceilings**: Verifies strict stripped binary size budgets for `hello` (`<= 24 KiB`) and `fermix` (`<= 768 KiB`).
3. **Strict C23 cleanliness verification**: Compiles emitted ISO C23 code with `-std=c23 -O2 -fwrapv -Wall -Wextra -Werror` (per [ADR-12](DECISIONS.en.md#adr-12)) to guarantee deterministic wrapping arithmetic, zero warnings, and strict standard conformance.
4. **TSan concurrency verification (Check 4, [ADR-12](DECISIONS.en.md#adr-12))**: Compiles and executes concurrent targets (including `examples/concurrency_safe.fmx`) under ThreadSanitizer (`-fsanitize=thread`) to mechanically verify zero data races alongside ASan + UBSan.
5. **Zero-`raw(FFI)` business-code and negative safety diagnostics (Check 5, [ADR-13](DECISIONS.en.md#adr-13))**: Mechanically asserts `examples/concurrency_safe.fmx` has no `raw(FFI)` or manual `fmx_*_free` calls and re-verifies negative diagnostics such as `E5001`, `E5002`, and `E1002`.

## 3. Reproducibly Refreshing `bootstrap/seed/fermix1.c`

Whenever changes to `bootstrap/stage1/fermix1.fmx` or any module under `bootstrap/stage1/src/` alter the emitted C23 output, refresh `bootstrap/seed/fermix1.c` deterministically and prove fixed-point convergence before opening a PR:

```bash
# 1. Build the current bootstrap compiler from the existing C23 seed (no Rust required)
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1_prev

# 2. Emit Stage-2 C23 from the updated Stage-1 source
/tmp/fermix1_prev bootstrap/stage1/fermix1.fmx /tmp/stage2.c

# 3. Compile Stage-2 and re-emit Stage-3 C23
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  /tmp/stage2.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1_stage2
/tmp/fermix1_stage2 bootstrap/stage1/fermix1.fmx /tmp/stage3.c

# 4. Verify byte-for-byte fixed-point parity (SHA-256 hashes MUST match identically)
sha256sum /tmp/stage2.c /tmp/stage3.c
cmp -s /tmp/stage2.c /tmp/stage3.c

# 5. Promote the converged fixed-point output as the new plain-text seed
cp /tmp/stage3.c bootstrap/seed/fermix1.c

# 6. Run the zero-Rust bootstrap, ABI v1.0.0-beta.1 snapshot, quantitative quality, and repository governance gates
python3 scripts/verify-bootstrap.py
python3 scripts/verify-abi-v1-rc.py
python3 scripts/verify-quality.py
python3 scripts/verify-governance.py
```

If `stage2.c` and `stage3.c` differ on the first pass (for example, when introducing a new emission format), iterate once more (`stage3` -> `stage4.c`) until `sha256sum` reaches an exact byte-for-byte fixed point before copying into `bootstrap/seed/fermix1.c`.

## 4. Self-Hosted Stage-1 Architecture & Ecosystem Summary

Stage-1 is written in pure Fermix on top of a compact, flat integer-handle HIR and arena representation (`fmx_ast_*` node pools and `fmx_str_*` string buffers provided by `crates/fermix-std/runtime/fermix_std.c`), with a consolidated `bootstrap/stage1/` directory containing `fermix1.fmx`, `stdlib_core.fmx`, `stdlib_generic.fmx`, `src/`, and `tests/`:

| Component | Path | Responsibility |
| --- | --- | --- |
| **Flat Integer-Handle HIR** | `fmx_ast_*` / `fmx_str_*` | Unified flat arena (`tag`, `a`, `b`, `c` integer slots) decoupling lexing/parsing from semantic analysis, lowering, and C23 emission without pointer graphs or `'a` lifetimes. |
| **Thin Stage-1 Orchestrator** | `bootstrap/stage1/fermix1.fmx` | Thin pure-Fermix entry point implementing the full standalone CLI (`build`, `run`, `test`, `check`, `export-h`, `bindgen-rust`, `emit`, `emit --lib`, `emit-fmxi`, `emit-lean`, `emit-core`, `emit-tv`, `cache status\|gc\|clean`, `version`, `help`) and compiling itself to a byte-for-byte SHA-256 fixed point in `bootstrap/seed/fermix1.c`. |
| **Modular Compiler Sources** | `bootstrap/stage1/src/` | Cohesive pure-Fermix compiler modules (shared lexer, parser/HIR helpers, two-pass ISO C23 emitter with `-fwrapv` and default array bounds-check `fermix_trap` guards per [ADR-12](DECISIONS.en.md#adr-12), ADR-08 build cache, and CLI drivers) imported by `fermix1.fmx` and reused across Stage-1 subsystems. |
| **Stage-1 Contract Tests & Runner** | `bootstrap/stage1/tests/` | Contract-scoped Stage-1 test fixtures (`stage1_e2e_suite.fmx`, `test_checker.fmx`, `test_stack_array_struct.fmx`, `test_stdlib_core.fmx`, `test_bitwise_pack_and_result.fmx`, `test_exhaustive_match_and_catch.fmx`, `test_memory_safety_and_concurrency.fmx`, `test_abi_v1_rc_contracts.fmx`, `multi_file/`) driven by the unified `verify_examples.py` runner against the real `fermix` compiler. |
| **Zero-C-Runtime Core & Generic Stdlib** | `bootstrap/stage1/stdlib_core.fmx`, `stdlib_generic.fmx` | Pure-Fermix, zero-C-runtime standard library (`StrView`, `RingBuf`, `IntVec`, `IntMap`) plus native generic containers (`Vec[T]`, `HashMap[K, V]`, `RingBuf[T]`). |
| **Zero-Rust C23 Seed** | `bootstrap/seed/fermix1.c` | Deterministically generated, human-auditable ISO C23 source seed enabling zero-Rust bootstrap verification with any standard C23 compiler. |
| **Zero-Rust Installer** | `install.sh` | POSIX shell installer building `fermix` directly from the ISO C23 seed (remote or `--from-local`) without requiring a Rust toolchain. |
| **ABI v1.0.0-beta.1 Golden Snapshot Gate** | `scripts/verify-abi-v1-rc.py` + `tests/abi_v1_rc_golden/` | CI-enforced zero-Rust byte-for-byte snapshot gate locking ABI v1.0.0-beta.1 (`1.0.0-beta.1`) freestanding C89/C99/C23 headers, Rust bindings, `.fmxi` interfaces, and `"FMX1"` resilient ABI outputs. |
| **Stage-0 Mechanical Freeze Gate** | `.github/workflows/pr-governance.yml` + `scripts/check_stage0_freeze.py` | CI-enforced pull request gate blocking unapproved edits to `Cargo.toml`, `Cargo.lock`, and `crates/` (excluding `crates/fermix-std/runtime/`) unless `stage0-break-glass` is applied with mandatory full bootstrap parity. |
| **Resilient ABI Hot-Upgrade Showcase** | `examples/resilient_abi_upgrade/` | End-to-end cross-version `.so` hot-upgrade demonstration pairing Stage-1 `resilient` Value Witness Tables (`emit --lib`, `bindgen-rust`) with a zero-`unsafe` Rust caller binary swapped across library versions without recompiling the caller. |
| **Zero-Data-Race Concurrency Showcase** | `examples/concurrency_safe.fmx` | End-to-end [ADR-12](DECISIONS.en.md#adr-12) concurrency example demonstrating explicit `using(Spawn)`, `sink` ownership transfer across threads, and audited shared-state primitives verified under ThreadSanitizer (TSan Check 4). |
| **VS Code Syntax Extension** | `editors/vscode-fermix/` | Minimal TextMate grammar and language configuration extension providing `.fmx` syntax highlighting and editor integration in VS Code. |
| **Quantitative Quality Gate** | `scripts/verify-quality.py` | CI-wired verification gate enforcing the [ADR-12](DECISIONS.en.md#adr-12) ASan + UBSan + TSan three-in-one sanitizer gate (examples, tests, kernel, and Check 4 TSan on `examples/concurrency_safe.fmx`), the [ADR-13](DECISIONS.en.md#adr-13) Check 5 zero-`raw(FFI)` and negative safety diagnostic assertions, stripped binary size ceilings (`hello <= 24 KiB`, `fermix <= 768 KiB`), and strict `-std=c23 -O2 -fwrapv -Wall -Wextra -Werror` C23 cleanliness. |
