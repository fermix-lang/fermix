<h3>English | <a href="README.zh-CN.md">简体中文</a></h3>

# Fermix (`2026.12.29-abi1`)

[![CI](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml/badge.svg)](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml)
[![License: Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0](https://img.shields.io/badge/License-Apache--2.0%20WITH%20LLVM--exception%20OR%20MulanPSL--2.0-blue.svg)](LICENSE)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25446058.svg)](https://doi.org/10.5281/zenodo.25446058)

**Fermix** is a systems programming language for kernels, embedded firmware, and cross-language core libraries that want memory safety without garbage collection or `'a` lifetime annotations. It uses local Mutable Value Semantics (MVS), compiles via a compact self-hosted single-file binary (`fermix`, `<= 8 MiB` stripped budget), and emits readable ISO C23/C99/C89, C headers, zero-unsafe Rust bindings, and native x86_64/ELF64 binaries with no LLVM dependency.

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

## 30-Second Quick Start

Requires only a C23-capable host compiler (`gcc`, `clang`, or `zig cc`).

```bash
# Install locally from the auditable plain-text C23 seed
git clone https://github.com/fermix-lang/fermix.git && cd fermix
sh install.sh --from-local

# Run your first program
printf 'module hello;\nfn main() -> i32 using (IO) { @print_kv("hello_fermix", 42); return 0; }\n' > hello.fmx
fermix run hello.fmx
# hello_fermix = 42
```

## Why Fermix

| Dimension | Fermix (`2026.12.29-abi1`) | C23 | Rust | Zig |
| --- | --- | --- | --- | --- |
| **Memory safety** | Default bounds checks + local MVS (`inout`, `sink`); no `'a` | Manual | Borrow checker + `'a` | Manual + Debug/ReleaseSafe checks |
| **Error handling** | Value-returned `T ! E` (`fail` / `?` / `catch`), no unwinding | Return codes / `errno` | `Result<T, E>` | Error unions (`!T`) |
| **Backend** | Readable ISO C23/C99/C89 + experimental x86_64/ELF64; zero LLVM | Native C compilers | LLVM / Cranelift | Self-hosted / LLVM |
| **Key tradeoff** | Graphs/cycles need indices or arenas; C23 relies on host optimizer | UB by default | Steeper lifetime curve | No compile-time aliasing check |

- **Real-world bug caught**: Porting `ibireme/yyjson` into Fermix exposed an out-of-bounds read in `skip_utf8` under `YYJSON_DISABLE_UTF8_VALIDATION`, merged upstream in [`ibireme/yyjson` PR #339](https://github.com/ibireme/yyjson/pull/339).

## Stage-1 CLI & Tooling

```bash
# Build, run, test, check, and inspect
fermix build <file.fmx> [-o <out>] [--keep-c] | fermix run <file.fmx>
fermix test <file.fmx> [--filter=<substr>] [--format=text|json]
fermix check <file.fmx> [--format=text|json|sarif] [--fix] | fermix inspect <file.fmx> [--format=text|json]

# C/Rust interop, freestanding C emission, and formal extraction
fermix emit [--lib] [--profile=hosted|freestanding|audit|verify|library|kernel] [--c-std=c23|c11|c99|c89] <file.fmx> <-o out.c|out_prefix>
fermix export-h <file.fmx> -o <out.h> | fermix explain-abi <file.fmx> | fermix import-h <header.h>
fermix bindgen-rust <file.fmx> -o <out.rs> | fermix emit-fmxi <file.fmx> <out.fmxi>
fermix emit-preamble-abi [--out <path>] | fermix emit-core <file.fmx> <out.fcore> | fermix emit-fcore-v2 <file.fmx> <out.fcore2>
fermix emit-lean <file.fmx> <out.lean>   # lean_obligation_schema: fmx-lean-v1; lean_bridge_schema: fmx-lean-v2
fermix emit-tv <file.fmx> <out.json>     # translation-validation witness: fmx-tv-v3

# Cache, capabilities, version, and help
fermix cache status|gc|clean | fermix capabilities | fermix version | fermix --version | fermix help | fermix --help | fermix -h
```

Standalone sibling tools (`fermix-fmt`, `fermix-lsp`, `fermix-native`) and the unified `<= 10 MiB` `fermix-full` bundle build from the same tree via `python3 tools/fermix-full/build.py --out-dir /tmp/fermix-tools`.

## Architecture & Repository Map

| Path | Role |
| --- | --- |
| `bootstrap/stage1/` | Self-hosted compiler (`fermix1.fmx`, `stdlib_core.fmx`, `stdlib_generic.fmx`, `src/`, `tests/`) |
| `bootstrap/seed/fermix1.c` | Frozen plain-text C23 bootstrap seed (fixed-point verified, guarded by `seed-break-glass`) |
| `runtime/` | Zero-dependency pure-C runtime (`fermix_std.c`, `fermix_std.h`) |
| `backends/native/` | Experimental x86_64/ELF64 backend (`fermix-native`) |
| `tools/` & `editors/` | `fermix-full`, `fermix-fmt`, `fermix-lsp`, `fermix-pkg`, and VS Code extension |
| `ssot/manifest.json` | Single source of truth for versions, ABI v1.0.0 (`1.0.0`), pins, and schemas (`fmx-lean-v2`, `fmx-tv-v3`) |
| `docs/governance/doc-tavern/` | Git-archived Doc Tavern audit verdicts & nightly relay ledgers ([INDEX](docs/governance/doc-tavern/INDEX.md)) |

## Releases & Status

- **Release line**: Fermix ships **ABI v1.0.0 (`2026.12.29-abi1`, `"FMX1"`)** anchored to `fermix-formal` `v2026.12.29-lean4.36`; versioned releases follow `CalVer` / pre-release tags on `main` (current Stage-1 line: `2026.12.29-abi1`).
- **Proven in CI**: byte-for-byte 3-stage self-hosting (`<= 8 MiB`), `LP64`/`ILP32` ABI golden & adversarial gates, bounds-check elimination, recursive/enum `Drop`, strict pedantic C23/C11/C99 emission parity, Lean 4 extraction (`fmx-lean-v2`), and translation validation (`fmx-tv-v3`).
- **Open roadmap**: Phase 2 IR orthogonality (`#1227`), formal bridge hardening (`#552`), surface/stdlib orthogonality (`#549`), C23 emitter optimizations (`#640`), VLA SIMD (`#639`), capability attenuation (`#209`), and broader native/FPGA backends (`#121`, `#97`).

## Documentation & Ecosystem

- **User Guides**: [Quickstart](docs/getting-started/quickstart.md) · [AI Primer](docs/AI_PRIMER.md) · [Agent Cheatsheet](docs/AGENT_CHEATSHEET.md) · [C & Rust Interop](docs/guides/c-rust-interop.md) · [Language Spec (`SPEC.md`)](SPEC.md) · [ABI 1.0.0 (`docs/abi.md`)](docs/abi.md) · [FPGA & HLS](docs/FPGA_HLS.md) ([简体中文](docs/FPGA_HLS.zh-CN.md))
- **Tooling**: [`fermix-full`](tools/fermix-full/README.md) · [`fermix-fmt`](tools/fermix-fmt/README.md) · [`fermix-lsp`](tools/fermix-lsp/README.md) · [VS Code](editors/vscode-fermix/README.md) · [Binary Size Budget](docs/BINARY_SIZE_BUDGET.md)
- **Ecosystem**: [`fermix-formal`](https://github.com/fermix-lang/fermix-formal) · [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) (<!-- SSOT:fermix_wheels_count -->59<!-- /SSOT --> pure-Fermix libraries) · [`fermix-os`](https://github.com/fermix-lang/fermix-os) · [`.github`](https://github.com/fermix-lang/.github)
- **Contributing & Governance**: [CONTRIBUTING.en.md](CONTRIBUTING.en.md) · [AGENTS.md](AGENTS.md) · [ADR](docs/DECISIONS.en.md) · [Stage-0 Freeze](docs/STAGE0_FREEZE.md) · [Threat Model](docs/THREAT_MODEL.md) · [Doc Tavern Archive](docs/governance/doc-tavern/INDEX.md) · [SECURITY.md](SECURITY.md)

## License & Trademark

Dual-licensed under Apache-2.0 WITH LLVM-exception ([LICENSE](LICENSE)) OR MulanPSL-2.0 ([LICENSE-MULAN](LICENSE-MULAN)), at your option. The LLVM exception covers compiler-generated C/header outputs and embedded minimal runtime fragments. Trademark usage is governed by the [Fermix Trademark Policy](https://github.com/fermix-lang/.github/blob/main/TRADEMARK.md).
