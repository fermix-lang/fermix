<h3><a href="README.md">English</a> | 简体中文</h3>

# Fermix 编程语言（`2026.12.29-abi1`）

[![CI](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml/badge.svg)](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml)
[![License: Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0](https://img.shields.io/badge/License-Apache--2.0%20WITH%20LLVM--exception%20OR%20MulanPSL--2.0-blue.svg)](LICENSE-MULAN)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25446058.svg)](https://doi.org/10.5281/zenodo.25446058)

**Fermix** 是一门面向操作系统内核、嵌入式固件与跨语言核心模块的系统编程语言：无垃圾回收（GC）、无需 `'a` 生命周期标注，通过局部可变值语义（MVS）提供默认内存安全。纯自举单文件编译器（`fermix`，strip 后 `<= 8 MiB` 预算）直接生成可读的 ISO C23/C99/C89 源码、C 头文件、零 `unsafe` 的 Rust 绑定与原生 x86_64/ELF64 可执行文件，零 LLVM 依赖。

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

## 30 秒快速上手

仅需支持 C23 的宿主机编译器（`gcc`、`clang` 或 `zig cc`）。

```bash
# 从可审计的纯文本 C23 引导种子本地安装
git clone https://github.com/fermix-lang/fermix.git && cd fermix
sh install.sh --from-local

# 运行第一个程序
printf 'module hello;\nfn main() -> i32 using (IO) { @print_kv("hello_fermix", 42); return 0; }\n' > hello.fmx
fermix run hello.fmx
# hello_fermix = 42
```

## 为什么选择 Fermix

| 维度 | Fermix（`2026.12.29-abi1`） | C23 | Rust | Zig |
| --- | --- | --- | --- | --- |
| **内存安全** | 默认越界检查 + 局部 MVS（`inout`、`sink`），无 `'a` | 手动管理 | 借用检查器 + `'a` | 手动 + Debug/ReleaseSafe 检查 |
| **错误处理** | 值返回 `T ! E`（`fail` / `?` / `catch`），无栈展开 | 返回码 / `errno` | `Result<T, E>` | 错误联合体（`!T`） |
| **后端与可移植性** | 可读 ISO C23/C99/C89 + 实验性 x86_64/ELF64，零 LLVM | 原生 C 编译器 | LLVM / Cranelift | 自研后端 / LLVM |
| **主要取舍** | 图或循环结构需索引/Arena；C23 依赖宿主优化器 | 默认存在 UB | 生命周期曲线陡峭 | 无编译期别名检查 |

- **实战战果**：将 `ibireme/yyjson` 移植到 Fermix 时暴露了 `YYJSON_DISABLE_UTF8_VALIDATION` 下 `skip_utf8` 的越界读取，已合入上游 [`ibireme/yyjson` PR #339](https://github.com/ibireme/yyjson/pull/339)。

## Stage-1 命令行与工具链

```bash
# 编译、运行、测试、静态检查与模块检视
fermix build <file.fmx> [-o <out>] [--keep-c] | fermix run <file.fmx>
fermix test <file.fmx> [--filter=<substr>] [--format=text|json]
fermix check <file.fmx> [--format=text|json|sarif] [--fix] | fermix inspect <file.fmx> [--format=text|json]

# C/Rust 互操作、裸机 C 输出与形式化导出
fermix emit [--lib] [--profile=hosted|freestanding|audit|verify|library|kernel] [--c-std=c23|c11|c99|c89] <file.fmx> <-o out.c|out_prefix>
fermix export-h <file.fmx> -o <out.h> | fermix explain-abi <file.fmx> | fermix import-h <header.h>
fermix bindgen-rust <file.fmx> -o <out.rs> | fermix emit-fmxi <file.fmx> <out.fmxi>
fermix emit-preamble-abi [--out <path>] | fermix emit-core <file.fmx> <out.fcore> | fermix emit-fcore-v2 <file.fmx> <out.fcore2>
fermix emit-lean <file.fmx> <out.lean>   # lean_obligation_schema: fmx-lean-v1；lean_bridge_schema: fmx-lean-v2
fermix emit-tv <file.fmx> <out.json>     # 翻译验证见证：fmx-tv-v3

# 缓存、能力清单、版本与帮助
fermix cache status|gc|clean | fermix capabilities | fermix version | fermix --version | fermix help | fermix --help | fermix -h
```

独立兄弟工具（`fermix-fmt`、`fermix-lsp`、`fermix-native`）与统一合体包 `fermix-full`（`<= 10 MiB`）通过 `python3 tools/fermix-full/build.py --out-dir /tmp/fermix-tools` 从同一代码库构建。

## 架构与仓库地图

| 路径 | 职责 |
| --- | --- |
| `bootstrap/stage1/` | 纯自举编译器（`fermix1.fmx`、`stdlib_core.fmx`、`stdlib_generic.fmx`、`src/`、`tests/`） |
| `bootstrap/seed/fermix1.c` | 冻结的纯文本 C23 引导种子（固定点已验证，受 `seed-break-glass` 标签保护） |
| `runtime/` | 零依赖纯 C 运行时（`fermix_std.c`、`fermix_std.h`） |
| `backends/native/` | 实验性 x86_64/ELF64 后端（`fermix-native`） |
| `tools/` 与 `editors/` | `fermix-full`、`fermix-fmt`、`fermix-lsp`、`fermix-pkg` 与 VS Code 扩展 |
| `ssot/manifest.json` | 版本、ABI v1.0.0（`1.0.0`）、依赖钉扎与 Schema（`fmx-lean-v2`、`fmx-tv-v3`）单一事实源 |
| `docs/governance/doc-tavern/` | Git 归档的文档酒馆审查裁决与夜间流水线账本（[索引](docs/governance/doc-tavern/INDEX.md)） |

## 发布与当前状态

- **发布线**：Fermix 锁定 **ABI 1.0.0（`1.0.0`，`"FMX1"`）**（锚定 `fermix-formal` `v2026.12.29-lean4.36`）；后续版本遵循 `CalVer` / 预发布标签节奏（当前 Stage-1 线：`2026.12.29-abi1`）。
- **CI 已验证**：三阶段逐字节自举（`<= 8 MiB`）、`LP64`/`ILP32` ABI 黄金与对抗门禁、越界检查消除（BCE）、递归/枚举 `Drop`、严格 pedantic C23/C11/C99 输出一致性、Lean 4 导出（`fmx-lean-v2`）与翻译验证（`fmx-tv-v3`）。
- **开放路线图**：Phase 2 IR 正交化（`#1227`）、形式化桥接清理（`#552`）、语法/标准库正交化（`#549`）、C23 发射优化（`#640`）、VLA SIMD（`#639`）、能力衰减格（`#209`）以及更完整的原生/FPGA 后端（`#121`、`#97`）。

## 文档与生态

- **用户文档**：[快速上手](docs/getting-started/quickstart.md) · [AI 入门卡片](docs/AI_PRIMER.md) · [代理速查卡](docs/AGENT_CHEATSHEET.md) · [C / Rust 互操作](docs/guides/c-rust-interop.md) · [语言规范（`SPEC.md`）](SPEC.md) · [ABI 1.0.0（`docs/abi.md`）](docs/abi.md) · [FPGA 与 HLS](docs/FPGA_HLS.zh-CN.md)（[English](docs/FPGA_HLS.md)）
- **工具链**：[`fermix-full`](tools/fermix-full/README.md) · [`fermix-fmt`](tools/fermix-fmt/README.md) · [`fermix-lsp`](tools/fermix-lsp/README.md) · [VS Code](editors/vscode-fermix/README.md) · [体积预算](docs/BINARY_SIZE_BUDGET.md)
- **生态仓库**：[`fermix-formal`](https://github.com/fermix-lang/fermix-formal) · [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels)（<!-- SSOT:fermix_wheels_count -->59<!-- /SSOT --> 个纯 Fermix 系统库） · [`fermix-os`](https://github.com/fermix-lang/fermix-os) · [`.github`](https://github.com/fermix-lang/.github)
- **贡献与治理**：[CONTRIBUTING.md](CONTRIBUTING.md) · [AGENTS.md](AGENTS.md) · [ADR](docs/DECISIONS.md) · [Stage-0 冻结](docs/STAGE0_FREEZE.zh-CN.md) · [威胁模型](docs/THREAT_MODEL.md) · [文档酒馆归档](docs/governance/doc-tavern/INDEX.md) · [SECURITY.md](SECURITY.md)

## 开源协议与商标

采用 Apache-2.0 WITH LLVM-exception（[LICENSE](LICENSE)）或木兰宽松许可证第 2 版（[LICENSE-MULAN](LICENSE-MULAN)）双协议发布，可任选其一。LLVM-exception 覆盖编译器生成的 C/头文件产物与内联最小运行时片段。商标使用请遵守 [Fermix 商标政策](https://github.com/fermix-lang/.github/blob/main/TRADEMARK.md)。
