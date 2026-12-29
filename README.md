<h3>English | <a href="README.zh-CN.md">简体中文</a></h3>

# Fermix (`1.0.0-beta.2`)

[![CI](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml/badge.svg)](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml)
[![License: Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0](https://img.shields.io/badge/License-Apache--2.0%20WITH%20LLVM--exception%20OR%20MulanPSL--2.0-blue.svg)](LICENSE)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25446058.svg)](https://doi.org/10.5281/zenodo.25446058)

**Fermix** is a systems programming language for kernels, embedded firmware, and cross-language core libraries that want memory safety without garbage collection or `'a` lifetime annotations. Its self-hosted, single-file compiler (`fermix`) stays compact (`<= 8 MiB` stripped budget), emits readable ISO C23/C99/C89, and ships C headers, zero-unsafe Rust bindings, a native x86_64/ELF64 backend, a formatter, a language server, and a VS Code extension.

```fermix
module packet;

enum ParseErr { TooShort }

fn sum_payload(buf: [u8], inout checksum: u64) -> usize ! ParseErr
    where requires(buf.len <= 65536)
{
    if buf.len < 2 { fail ParseErr.TooShort; }
    var i: usize = 0;
    while i < buf.len {
        checksum += buf[i] as u64;
        i += 1;
    }
    return buf.len;
}

fn main() -> i32 using (IO) {
    let frame: [u8; 4] = [10, 20, 30, 40];
    var sum: u64 = 0;
    let n: usize = sum_payload(frame, inout sum) catch e => 0;
    @print_kv("bytes", n);
    @print_kv("checksum", sum);
    return 0;
}
```

- **Compact self-hosted compiler (`<= 8 MiB` stripped budget)**: `fermix` is a single auditable binary built from the plain-text C23 seed, reaching a byte-for-byte self-hosting fixed point with no LLVM or external compiler framework.
- **Readable ISO C23 output**: `fermix emit` produces readable ISO C23/C99/C89 source (hosted, freestanding, audit, and verify profiles) plus matching C headers and `.fmxi` interfaces.
- **Zero-unsafe Rust/C interop bindings**: one `AbiModule` source of truth emits C headers and `#![no_std]`-compatible Rust bindings; safe APIs stay safe by default and raw-pointer entry points are explicitly marked `unsafe`.
- **Native x86_64/ELF64 backend**: `fermix-native` lowers F-Core to page-aligned W^X ELF64 binaries directly, without an external assembler or linker.
- **Formatter, LSP & VS Code**: `fermix-fmt` preserves comments and trivia while canonicalizing layout; `fermix-lsp` serves JSON-RPC diagnostics, go-to-definition, hover, and `.inout.`/`.sink.` completion; `editors/vscode-fermix/` wires both into VS Code.
- **Dual-track packaging**: the same sources build minimal core `fermix` (`<= 8 MiB`), standalone sibling tools (`fermix-fmt` / `fermix-lsp` / `fermix-native`), and the all-in-one `fermix-full` bundle (`<= 10 MiB`, unified `check` / `emit` / `fmt` / `lsp` / `native` dispatch).

- **User Docs**: [Quickstart](docs/getting-started/quickstart.md) · [C & Rust Interop Guide](docs/guides/c-rust-interop.md) · [Language Spec (`SPEC.md`)](SPEC.md) · [Fermix ABI 1.0.0-beta.2 (`docs/abi.md`)](docs/abi.md) · [FPGA & Freestanding HLS](docs/FPGA_HLS.md) ([简体中文](docs/FPGA_HLS.zh-CN.md))
- **Tooling**: [Dual-track packaging (`fermix-full`)](tools/fermix-full/README.md) · [Formatter (`fermix-fmt`)](tools/fermix-fmt/README.md) · [Language Server (`fermix-lsp`)](tools/fermix-lsp/README.md) · [VS Code extension](editors/vscode-fermix/README.md) · [Binary Size Budget](docs/BINARY_SIZE_BUDGET.md)
- **Roadmap & Benchmarks**: [Discussion #33 — Roadmap](https://github.com/fermix-lang/fermix/discussions/33) · [Discussion #63 — Performance Hub](https://github.com/fermix-lang/fermix/discussions/63)
- **Ecosystem**: [`fermix-formal`](https://github.com/fermix-lang/fermix-formal) (Lean 4 proofs) · [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) (<!-- SSOT:fermix_wheels_count -->59<!-- /SSOT --> pure-Fermix systems libraries) · [`fermix-os`](https://github.com/fermix-lang/fermix-os) (bare-metal `x86_64` kernel) · [`.github`](https://github.com/fermix-lang/.github) (org control plane)
- **Contributor & Governance**: [CONTRIBUTING.en.md](CONTRIBUTING.en.md) · [Architecture Decisions (ADR)](docs/DECISIONS.en.md) · [Stage-0 Freeze & Bootstrap](docs/STAGE0_FREEZE.md) · [Threat Model](docs/THREAT_MODEL.md) · [Doc Tavern Audit (#149)](https://github.com/fermix-lang/fermix/discussions/149) · [SECURITY.md](SECURITY.md)

## Trophy Case — Upstream Bugs Caught During Porting

Porting battle-tested C infrastructure 1:1 into Fermix forces implicit C sentinel and pointer-arithmetic assumptions into explicit bounds checks. Below are real bugs surfaced during porting and merged upstream:

| Upstream Project | Merged Fix | Bug Summary | Fermix Mechanism That Exposed It |
| --- | --- | --- | --- |
| [`ibireme/yyjson`](https://github.com/ibireme/yyjson) | [PR #339](https://github.com/ibireme/yyjson/pull/339) | Under `YYJSON_DISABLE_UTF8_VALIDATION`, `skip_utf8` in `read_str_opt()` advanced `src` by 2–4 bytes from the lead byte alone, skipping past the chunk-end `'\0'` sentinel on split multi-byte UTF-8 in `yyjson_incr_read()` and reading past `len`. | Explicit slice bounds checking (`eof - src >= 2/3/4`) instead of relying on an implicit trailing NUL sentinel. |

## Quick Start (3 Minutes)

You only need a C23-capable host compiler (`gcc`, `clang`, or `zig cc`).

1. **Install `fermix`** from the auditable plain-text C23 seed (inspect `install.sh` before running, or clone and install locally):

```bash
# Inspect before running, or install from a local git clone:
git clone https://github.com/fermix-lang/fermix.git && cd fermix
sh install.sh --from-local

# Or remote one-liner (builds from the plain-text C23 seed):
curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh
```

2. **Create `hello.fmx`**:

```fermix
module hello;

fn main() -> i32 using (IO) {
    @print_kv("hello_fermix", 42);
    return 0;
}
```

3. **Run it**:

```bash
fermix run hello.fmx
# hello_fermix = 42
```

## Why Fermix — and the Honest Tradeoffs

Fermix uses **local Mutable Value Semantics (MVS)**: values have a single owner, functions borrow mutably only via non-escaping `inout` parameters (checked against aliasing at compile time), and resources clean up deterministically via `Drop` and `defer`. You never write lifetime parameters (`'a`).

| Dimension | Fermix (`1.0.0-beta.2`) | C23 | Rust | Zig |
| --- | --- | --- | --- | --- |
| **Memory safety** | Default bounds checks + local MVS (`inout` non-aliasing, `sink` moves); no `'a` | Manual | Borrow checker + `'a` lifetimes | Manual + runtime safety checks in Debug/ReleaseSafe |
| **Error handling** | Value-returned `T ! E` (`fail` / `?` / `catch`), no unwinding | Return codes / `errno` | `Result<T, E>` | Error unions (`!T`) |
| **Backend & portability** | Readable ISO C23/C99/C89 transpiler plus native x86_64/ELF64 backend; no LLVM dependency | Native C compilers | LLVM / Cranelift | Self-hosted / LLVM |
| **Main tradeoff** | Graph/cyclic structures require explicit indices or generational arenas; C23 codegen relies on the host C compiler's optimizer | Undefined behavior by default | Steeper lifetime/borrow-checker learning curve | No compile-time aliasing or lifetime enforcement |

### C & Rust Integration (`export-h`, `bindgen-rust`, Freestanding)

Fermix modules export clean C headers and Cargo-ready Rust bindings from a single `AbiModule` source of truth (see [docs/abi.md](docs/abi.md)):

```fermix
module calc;

pub enum CalcErr { DivZero }

frozen struct Ratio {
    pub num: i64,
    pub den: i64,
}

export "C" fn safe_div(r: Ratio) -> i64 ! CalcErr {
    if r.den == 0 { fail CalcErr.DivZero; }
    return r.num / r.den;
}
```

```bash
# Generate freestanding ISO C source + C header, standalone header, and Cargo-ready Rust bindings
fermix emit --lib --profile=freestanding calc.fmx /tmp/calc
fermix export-h calc.fmx -o /tmp/calc.h
fermix bindgen-rust calc.fmx -o /tmp/calc.rs
```

- **Zero-unsafe Rust bindings (`bindgen-rust`)**: Uses `core::ffi` (`#![no_std]` compatible), emits no top-level `#![allow(...)]` so it works directly with `include!(concat!(env!("OUT_DIR"), "/calc.rs"))`, maps `T ! E` to `core::result::Result<T, E>`, preserves `#[repr(C, align(N))]`, keeps the safe surface zero-unsafe, and marks functions taking raw pointers as `pub unsafe fn`.
- **Escape hatches & bare-metal traps**: Low-level code opts into explicit `raw(Mem)` / `raw(Asm)` blocks (`@asm`, `@mmio`, `@naked`, `@section`, `@packed`, `@align(N)`). Under `--profile=freestanding`, unrecoverable traps call the pluggable C ABI symbol `void fermix_trap_code(uint32_t trap_code)` (overridable via `FMX_TRAP(code)`), avoiding symbol clashes with hosted `fermix_std.h`.
- **Resilient `.so` hot-upgrade**: `resilient struct` exports opaque handles backed by `.rodata` `"FMX1"` Value Witness Tables (`fmx_vwt_<module>_<Type>`). Inside a repo clone, run `python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py` to test swapping a `.so` under an unchanged Rust caller.

## Stage-1 CLI Reference

`fermix` ships as a standalone self-hosted binary under the 8 MiB budget with content-addressed caching:

```bash
# Build, run, test, and static-check
fermix build <file.fmx> -o <out>
fermix run <file.fmx>
fermix test <file.fmx|dir>
fermix check [--comptime-fuel=N] [--format=json] <file.fmx>

# C/Rust interop, C emission (hosted | freestanding | audit | verify | library), and formal extraction
fermix emit [--lib] [--profile=hosted|freestanding|audit|verify|library] [--trap=hook] [--with-provenance] [--c-std=c23|c11|c99|c89] <file.fmx> <out_prefix>
fermix export-h [--explain-abi] [--profile=hosted|freestanding|audit|verify|library] [--trap=hook] [--with-provenance] <file.fmx> -o <out.h>
fermix explain-abi <file.fmx> [-o <out.txt>]
fermix import-h <header.h> [out.fmx]
fermix bindgen-rust [--with-provenance] <file.fmx> -o <out.rs>
fermix emit-fmxi <file.fmx> <out.fmxi>
fermix emit-preamble-abi [--out <path>]    # Deterministic FMX_PREAMBLE_ABI v1 JSON manifest
fermix emit-lean <file.fmx> <out.lean>     # Lean 4 obligation schema: fmx-lean-v1 (bridge: fmx-lean-v2)
fermix emit-core <file.fmx> <out.fcore>    # F-Core IR
fermix emit-fcore-v2 <file.fmx> <out.fcore2>  # F-Core v2 IR (4 tables + Expr/Load/Store)
fermix emit-tv <file.fmx> <out.json>       # Translation-validation witness: fmx-tv-v3

# Cache, version, and help
fermix cache status|gc|clean [--format=json]
fermix capabilities [--format=json]        # fmx-capabilities-v1 JSON manifest
fermix version [--format=json]             # or: fermix --version
fermix help                                # or: fermix --help | fermix -h
```

## Formatter, LSP, Native Backend & Dual-Track Packaging

```bash
# Standalone sibling binaries emitted from the same source tree
fermix-fmt [--check] [--write|-w] [file.fmx]
fermix-lsp --stdio
fermix-native [--O0|--O2] [<in.fcore>|-] -o <out_elf>

# Build minimal core fermix, siblings, and the all-in-one fermix-full bundle
python3 tools/fermix-full/build.py --out-dir /tmp/fermix-tools

# Unified dispatch from the <= 10 MiB bundle
fermix-full check --format=json file.fmx
fermix-full emit --lib file.fmx /tmp/out
fermix-full fmt --write file.fmx
fermix-full lsp --stdio
fermix-full native /tmp/out.fcore2 -o /tmp/out.elf
```

See [tools/fermix-full/README.md](tools/fermix-full/README.md) for the bundle architecture and size budgets, [tools/fermix-fmt/README.md](tools/fermix-fmt/README.md), [tools/fermix-lsp/README.md](tools/fermix-lsp/README.md), and [editors/vscode-fermix/README.md](editors/vscode-fermix/README.md).

## Current Proven Boundary vs. Open Roadmap

### Proven in CI (`1.0.0-beta.2` Pre-Release Line)
> *Note*: Per [docs/abi.md](docs/abi.md), the **Fermix ABI `1.0.0-beta.2` (`"FMX1"`)** specification and cryptographic registry are frozen and anchored by `fermix-formal` `v1.0.0-beta.2`. Stage-1 compiler release tags use **CalVer + free compatibility suffix** (`vYYYY.MM.DD-<compat>`, first release tag: `v2026.12.29-abi1`, matching `tags: ["v*.*.*"]` and `^v[0-9]+\.[0-9]+\.[0-9]+([-.+][0-9A-Za-z.-]+)?$`); omit leading zeros on month/day in `package.json` or Cargo SemVer constraints when packaging.

- **Self-hosted 3-stage compiler (`<= 8 MiB` budget)**: `bootstrap/stage1/` (`fermix1.fmx`, `stdlib_core.fmx`, `stdlib_generic.fmx`, `src/`, `tests/`) compiles itself to a byte-for-byte SHA-256 fixed point in `bootstrap/seed/fermix1.c` (stripped binary within the `8 MiB` budget; verify locally with `python3 scripts/verify-bootstrap.py`).
- **ABI v1.0.0-beta.2 (`1.0.0-beta.2`) golden gate**: C89/C99/C23 freestanding headers, Rust bindings, `.fmxi` interfaces, and `"FMX1"` VWT outputs are verified byte-for-byte across `LP64` and `ILP32` (`python3 scripts/verify-abi-v1.py`), including `E4001` rejection of non-`frozen` structs on `export "C"`.
- **Memory safety, BCE, and formal extraction**: Bounds checks on arrays and slices by default, bitmask / fixed-array / multi-slice `min(len)` / fixed-window offset BCE, `@flatten` assembly audit, and Lean 4.36 extraction (obligation schema `fmx-lean-v1`, bridge schema `fmx-lean-v2`) + translation validation (`fmx-tv-v3`).
- **Fermix ABI 1.0.0-beta.2 (`docs/abi.md`, wire-compatible `"FMX1"` header)**: Consolidates monotonic-prefix PWT, `@export` resilient generics, `dyn Interface` (`#197`), `sink fn` escaping closures (`#203`), non-binding `async fn`/`.await` (`#206`), `--profile=library`/`--trap=hook` (`#208`), `--with-provenance`/`scripts/abi_diff.py` (`#205`), and the C/C++/Rust adversarial ABI gate (`scripts/verify-abi-adversarial.py`).
- **Native x86_64/ELF64 backend (experimental subset)**: `fermix-native` emits 4096-byte page-aligned three-segment W^X ELF64 executables with RIP-relative addressing, covered by a three-layer C23/N1/N4 differential suite. The N4 pure-Fermix direct emitter `backends/native/elf64_direct.fmx` is currently a minimal experimental subset with a fixed `BUF_CAP = 4096` byte code buffer; broader native backend ABI coverage remains tracked under `#121`.
- **Tooling**: standalone `fermix-fmt`, `fermix-lsp`, `fermix-native`, and the `<= 10 MiB` unified `fermix-full` bundle; the VS Code extension adds syntax highlighting, compiler diagnostics, LSP definition/hover/completion, and formatting.

### Open Roadmap & Known Limitations (Not Yet Shipped in Stage-1)
- **C header import & `.fmxlib` packaging (`#84`, `#209`, `#211`)**: Stage-1 supports `export-h`/`import-h`; `tools/fermix-pkg/` provides the reference `FMXPKG1` `.fmxlib` container and `#209` crypto-agile signing envelope/algorithm-registry CLI, while a full cryptographic sign/verify engine is not shipped yet. Compiler-integrated `.fmxlib` linking and the `#211` binding of declared `using(...)` capabilities plus the `"FMX1"` ABI hash into compiler-emitted signing transcripts are planned contracts, not yet produced by the Stage-1 compiler.
- **ABI GA (`1.0.0`, `#144`)**: `"FMX1"` VWT/PWT hardening continues toward final GA; monotonic-prefix PWT and explicit `@export` resilient generics are already implemented and covered by golden/adversarial gates.
- **Syntax ergonomics (`#139`)**: Local type/generic argument inference and UFCS remain tracked for an upcoming beta wave.
- **Long-term backends & features (`#121`, `#97`)**: Broader native backend ABI coverage and direct FPGA `emit-verilog` RTL output.

## Repository Internals & Contributing

Looking to contribute or run the full governance gates? Start with [CONTRIBUTING.en.md](CONTRIBUTING.en.md), [docs/STAGE0_FREEZE.md](docs/STAGE0_FREEZE.md), and [AGENTS.md](AGENTS.md). Documentation quality and boundary claims are publicly audited via the org-wide [Doc Tavern SSOT](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md) and [DOMAIN_PLUGINS.md](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md) ([Session #1 — Discussion #149](https://github.com/fermix-lang/fermix/discussions/149)).

## License

Dual-licensed under either of:

- Apache License, Version 2.0 with LLVM Exceptions ([LICENSE](LICENSE))
- Mulan Permissive Software License, Version 2 ([LICENSE-MULAN](LICENSE-MULAN))

at your option.

The SPDX `LLVM-exception` covers compiler-generated C/header outputs and embedded minimal runtime/prelude fragments, allowing redistribution in binary/object form without Apache-2.0 attribution requirements and enabling GPLv2-only compatibility.

## Trademark

Use of the Fermix name and logos is governed by the [Fermix Trademark Policy](https://github.com/fermix-lang/.github/blob/main/TRADEMARK.md).
