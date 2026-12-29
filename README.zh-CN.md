<h3><a href="README.md">English</a> | 简体中文</h3>

# Fermix 编程语言（`1.0.0-beta.2`）

[![CI](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml/badge.svg)](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml)
[![License: Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0](https://img.shields.io/badge/License-Apache--2.0%20WITH%20LLVM--exception%20OR%20MulanPSL--2.0-blue.svg)](LICENSE-MULAN)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25446058.svg)](https://doi.org/10.5281/zenodo.25446058)

**Fermix** 是一门面向操作系统内核、嵌入式固件与跨语言核心模块的系统编程语言：无垃圾回收（GC）、无需 `'a` 生命周期标注，通过局部可变值语义提供默认内存安全。它的纯自举单文件编译器（`fermix`）体积紧凑（strip 后 `<= 8 MiB` 预算），直接生成可读的 ISO C23/C99/C89 源码，并自带 C 头文件、零 `unsafe` 的 Rust 绑定、原生 x86_64/ELF64 后端、格式化器、语言服务器与 VS Code 扩展。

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

- **紧凑的纯自举单文件编译器（strip 后 `<= 8 MiB` 预算）**：`fermix` 从纯文本 C23 种子编译为单一可审计二进制，达成逐字节自举固定点，不依赖 LLVM 或外部编译器框架。
- **可读的 ISO C23 输出**：`fermix emit` 生成可读的 ISO C23/C99/C89 源码（支持 hosted、freestanding、audit、verify 配置）以及配套 C 头文件与 `.fmxi` 接口。
- **零 `unsafe` 的 Rust/C 跨语言绑定**：同一份 `AbiModule` 事实源同时产出 C 头文件与兼容 `#![no_std]` 的 Rust 绑定；安全 API 默认零 `unsafe`，裸指针入口显式标注 `unsafe`。
- **原生 x86_64/ELF64 后端**：`fermix-native` 将 F-Core 直接降级为页对齐 W^X ELF64 可执行文件，不依赖外部汇编器或链接器。
- **格式化器、LSP 与 VS Code 扩展**：`fermix-fmt` 保留注释与空行等 trivia 并规范化排版；`fermix-lsp` 提供 JSON-RPC 实时诊断、跳转定义、悬停与 `.inout.`/`.sink.` 补全；`editors/vscode-fermix/` 将两者接入 VS Code。
- **双轨统一封装**：同一代码库分别产出精简核心 `fermix`（`<= 8 MiB`）、独立兄弟工具（`fermix-fmt` / `fermix-lsp` / `fermix-native`）以及全功能合体包 `fermix-full`（`<= 10 MiB`，统一分发 `check` / `emit` / `fmt` / `lsp` / `native`）。

- **用户文档**：[新手快速上手](docs/getting-started/quickstart.md) · [C / Rust 互操作指南](docs/guides/c-rust-interop.md) · [语言规范（`SPEC.md`）](SPEC.md) · [Fermix ABI 1.0.0-beta.2 规范（`docs/abi.md`）](docs/abi.md) · [FPGA 与裸机 HLS 指南](docs/FPGA_HLS.zh-CN.md)（[English](docs/FPGA_HLS.md)）
- **工具链**：[双轨封装（`fermix-full`）](tools/fermix-full/README.md) · [格式化器（`fermix-fmt`）](tools/fermix-fmt/README.md) · [语言服务器（`fermix-lsp`）](tools/fermix-lsp/README.md) · [VS Code 扩展](editors/vscode-fermix/README.md) · [二进制体积预算](docs/BINARY_SIZE_BUDGET.md)
- **路线图与性能基准**：[Discussion #33 — 路线图](https://github.com/fermix-lang/fermix/discussions/33) · [Discussion #63 — 性能基准中心](https://github.com/fermix-lang/fermix/discussions/63)
- **生态仓库**：[`fermix-formal`](https://github.com/fermix-lang/fermix-formal)（Lean 4 形式化验证） · [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels)（<!-- SSOT:fermix_wheels_count -->59<!-- /SSOT --> 个纯 Fermix 系统库） · [`fermix-os`](https://github.com/fermix-lang/fermix-os)（裸机 `x86_64` 内核） · [`.github`](https://github.com/fermix-lang/.github)（组织治理控制面）
- **贡献与治理**：[CONTRIBUTING.md](CONTRIBUTING.md) · [架构决策记录（ADR）](docs/DECISIONS.md) · [Stage-0 冻结与自举指南](docs/STAGE0_FREEZE.zh-CN.md) · [威胁模型（THREAT_MODEL）](docs/THREAT_MODEL.md) · [文档酒馆审查记录（#149）](https://github.com/fermix-lang/fermix/discussions/149) · [SECURITY.md](SECURITY.md)

## 实战战果 —— 移植中捕获的上游缺陷

将久经考验的经典 C 基础设施 1:1 移植到 Fermix 时，C 代码中隐式的哨兵字节与指针算术假设会被强制显式化为边界检查。以下是在真实移植过程中暴露并已合入上游的缺陷记录：

| 上游项目 | 已合入修复 | 缺陷摘要 | 触发暴露的 Fermix 机制 |
| --- | --- | --- | --- |
| [`ibireme/yyjson`](https://github.com/ibireme/yyjson) | [PR #339](https://github.com/ibireme/yyjson/pull/339) | 开启 `YYJSON_DISABLE_UTF8_VALIDATION` 时，`read_str_opt()` 的 `skip_utf8` 仅凭首字节直接推进 `src += 2/3/4`，在 `yyjson_incr_read()` 遇到跨块截断的多字节 UTF-8 时会一步跨过块尾 `'\0'` 哨兵并越界读取 `len` 之后的内存。 | 强制显式切片边界检查（`eof - src >= 2/3/4`），不依赖隐式末尾 NUL 哨兵假设。 |

## 3 分钟快速上手

仅需一台装有支持 C23 的编译器（`gcc`、`clang` 或 `zig cc`）的机器。

1. **安装 `fermix`**（直接从可审计的纯文本 C23 引导种子构建；建议先审阅 `install.sh` 或本地克隆后安装）：

```bash
# 推荐：克隆仓库审阅后本地安装
git clone https://github.com/fermix-lang/fermix.git && cd fermix
sh install.sh --from-local

# 或远程一行安装（从纯文本 C23 种子本地编译）
curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh
```

2. **新建 `hello.fmx`**：

```fermix
module hello;

fn main() -> i32 using (IO) {
    @print_kv("hello_fermix", 42);
    return 0;
}
```

3. **直接运行**：

```bash
fermix run hello.fmx
# hello_fermix = 42
```

## 为什么选择 Fermix，以及真实代价

Fermix 采用**局部可变值语义（MVS）**：值保持单一所有权，函数仅通过不可逃逸的 `inout` 参数进行独占可变借用（编译期静态检查非别名），资源通过 `Drop` 与 `defer` 确定性释放，全程不引入 `'a` 生命周期标注。

| 维度 | Fermix（`1.0.0-beta.2`） | C23 | Rust | Zig |
| --- | --- | --- | --- | --- |
| **内存安全** | 默认越界检查 + 局部 MVS（`inout` 非别名、`sink` 移动），无 `'a` | 手动管理 | 借用检查器 + `'a` 生命周期 | 手动管理 + Debug/ReleaseSafe 运行时检查 |
| **错误处理** | 值返回 `T ! E`（`fail` / `?` / `catch`），无栈展开 | 返回码 / `errno` | `Result<T, E>` | 错误联合体（`!T`） |
| **后端与可移植性** | 可读 ISO C23/C99/C89 转译后端 + 原生 x86_64/ELF64 后端，零 LLVM 依赖 | 原生 C 编译器 | LLVM / Cranelift | 自研后端 / LLVM |
| **主要取舍** | 图或循环引用结构需用索引句柄或代际 Arena；C23 代码优化依赖宿主机 C 编译器 | 默认存在未定义行为（UB） | 生命周期与借用检查上手门槛较高 | 无编译期别名与生命周期静态检查 |

### 嵌入 C / Rust 项目（`export-h`、`bindgen-rust` 与裸机模式）

Fermix 从单一 `AbiModule` 事实源同时生成标准 C 头文件与可直接接入 Cargo 的 Rust 绑定（完整契约见 [docs/abi.md](docs/abi.md)）：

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
# 生成裸机 ISO C 库源码与头文件、独立 C 头文件及 Cargo 就绪的 Rust 绑定
fermix emit --lib --profile=freestanding calc.fmx /tmp/calc
fermix export-h calc.fmx -o /tmp/calc.h
fermix bindgen-rust calc.fmx -o /tmp/calc.rs
```

- **零 `unsafe` 的 Rust 绑定（`bindgen-rust`）**：使用 `core::ffi`（原生支持 `#![no_std]`），不输出顶层 `#![allow(...)]` 以便直接通过 `include!(concat!(env!("OUT_DIR"), "/calc.rs"))` 接入 `build.rs`，将 `T ! E` 自动映射为 `core::result::Result<T, E>`，保留 `#[repr(C, align(N))]`，安全接口默认零 `unsafe`，并自动将含裸指针参数的函数标记为 `pub unsafe fn`。
- **底层逃生舱与裸机陷阱**：底层硬件操作需显式进入 `raw(Mem)` / `raw(Asm)` 块（支持 `@asm`、`@mmio`、`@naked`、`@section`、`@packed`、`@align(N)`）。在 `--profile=freestanding` 模式下，不可恢复错误统一调用可插拔 C ABI 符号 `void fermix_trap_code(uint32_t trap_code)`（支持编译期覆盖 `FMX_TRAP(code)`），与宿主运行时 `fermix_std.h` 零符号冲突。
- **弹性 `.so` 热升级**：`resilient struct` 导出不透明句柄，底层由 `.rodata` 中的 `"FMX1"` Value Witness Table（`fmx_vwt_<module>_<Type>`）驱动。在仓库内运行 `python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py`，即可实测在不重编 Rust 调用方的前提下热替换 `.so`。

## Stage-1 命令行速查

`fermix` 是体积在 8 MiB 预算内、内置内容寻址构建缓存的独立自举二进制：

```bash
# 编译、运行、测试与静态检查
fermix build <file.fmx> -o <out>
fermix run <file.fmx>
fermix test <file.fmx|dir>
fermix check [--comptime-fuel=N] [--format=json] <file.fmx>

# C/Rust 互操作、C 代码生成（hosted | freestanding | audit | verify | library）与形式化导出
fermix emit [--lib] [--profile=hosted|freestanding|audit|verify|library] [--trap=hook] [--with-provenance] [--c-std=c23|c99|c89] <file.fmx> <out_prefix>
fermix export-h [--explain-abi] [--profile=hosted|freestanding|audit|verify|library] [--trap=hook] [--with-provenance] <file.fmx> -o <out.h>
fermix explain-abi <file.fmx> [-o <out.txt>]
fermix import-h <header.h> [out.fmx]
fermix bindgen-rust [--with-provenance] <file.fmx> -o <out.rs>
fermix emit-fmxi <file.fmx> <out.fmxi>
fermix emit-preamble-abi [--out <path>]    # 导出确定性 FMX_PREAMBLE_ABI v1 JSON 宏清单
fermix emit-lean <file.fmx> <out.lean>     # 导出 Lean 4 形式化证明目标（fmx-lean-v2）
fermix emit-core <file.fmx> <out.fcore>    # 导出 F-Core 中间表示
fermix emit-fcore-v2 <file.fmx> <out.fcore2>  # 导出 F-Core v2 中间表示（四表 + Expr/Load/Store）
fermix emit-tv <file.fmx> <out.json>       # 导出翻译验证见证（fmx-tv-v3）

# 缓存、版本与帮助
fermix cache status|gc|clean [--format=json]
fermix capabilities [--format=json]        # 导出 fmx-capabilities-v1 JSON 能力清单
fermix version [--format=json]             # 或 fermix --version
fermix help                                # 或 fermix --help | fermix -h
```

## 格式化器、LSP、原生后端与双轨封装

```bash
# 从同一代码库产出的独立兄弟二进制
fermix-fmt [--check] [--write|-w] [file.fmx]
fermix-lsp --stdio
fermix-native [--O0|--O2] [<in.fcore>|-] -o <out_elf>

# 一次构建精简核心 fermix、兄弟工具与全功能合体包 fermix-full
python3 tools/fermix-full/build.py --out-dir /tmp/fermix-tools

# 通过 <= 10 MiB 合体包统一分发
fermix-full check --format=json file.fmx
fermix-full emit --lib file.fmx /tmp/out
fermix-full fmt --write file.fmx
fermix-full lsp --stdio
fermix-full native /tmp/out.fcore2 -o /tmp/out.elf
```

合体包架构与体积预算见 [tools/fermix-full/README.md](tools/fermix-full/README.md)，另见 [tools/fermix-fmt/README.md](tools/fermix-fmt/README.md)、[tools/fermix-lsp/README.md](tools/fermix-lsp/README.md) 与 [editors/vscode-fermix/README.md](editors/vscode-fermix/README.md)。

## 当前已证明边界 vs 规划路线图

### 已在 CI 中验证落地（`1.0.0-beta.2` 预发布线）
> *说明*：按 [docs/abi.md](docs/abi.md)，**Fermix ABI `1.0.0-beta.2`（`"FMX1"`）** 规范与密码算法注册表已冻结并锚定至 `fermix-formal` `v1.0.0-beta.2`。Stage-1 编译器发布标签采用 **CalVer + 自由兼容后缀** 约定（`vYYYY.MM.DD-<compat>`，首个发布标签为 `v2026.12.29-abi1`，兼容既有 `tags: ["v*.*.*"]` 与正则 `^v[0-9]+\.[0-9]+\.[0-9]+([-.+][0-9A-Za-z.-]+)?$`）；在 `package.json` 或 Cargo SemVer 约束中打包时，请省略月份/日期的前导零。

- **紧凑的自举三阶段编译器（`<= 8 MiB` 预算）**：`bootstrap/stage1/`（`fermix1.fmx`、`stdlib_core.fmx`、`stdlib_generic.fmx`、`src/`、`tests/`）自我编译并在 `bootstrap/seed/fermix1.c` 达成 SHA-256 逐字节固定点（strip 后体积在 `8 MiB` 预算内；本地可用 `python3 scripts/verify-bootstrap.py` 复现）。
- **ABI v1.0.0-beta.2（`1.0.0-beta.2`）黄金快照门禁**：C89/C99/C23 裸机头文件、Rust 绑定、`.fmxi` 接口文件与 `"FMX1"` VWT 产物在 `LP64` 与 `ILP32` 下逐字节锁定（`python3 scripts/verify-abi-v1.py`），并在 `export "C"` 边界以 `E4001` 拦截非 `frozen` 结构体。
- **内存安全、越界检查消除（BCE）与形式化验证**：数组与切片默认越界检查，支持位掩码、定长数组、多切片 `min(len)` 与固定窗口偏移 BCE、`@flatten` 汇编审计，以及 Lean 4.36 形式化导出（`fmx-lean-v2`）与翻译验证（`fmx-tv-v3`）。
- **Fermix ABI 1.0.0-beta.2（`docs/abi.md`，线级兼容 `"FMX1"` 文件头）**：整合单调前缀 PWT、`@export` 弹性泛型、`dyn Interface`（`#197`）、`sink fn` 逃逸闭包（`#203`）、非绑定 `async fn`/`.await`（`#206`）、`--profile=library`/`--trap=hook`（`#208`）、`--with-provenance`/`scripts/abi_diff.py`（`#205`），以及 C/C++/Rust 对抗 ABI 门禁（`scripts/verify-abi-adversarial.py`）。
- **原生 x86_64/ELF64 后端（实验性子集）**：`fermix-native` 直出 4096 字节页对齐三段 W^X ELF64 可执行文件与 RIP 相对寻址，并纳入 C23/N1/N4 三层差分测试。N4 纯 Fermix 直出实现 `backends/native/elf64_direct.fmx` 目前仍是固定 `BUF_CAP = 4096` 字节代码缓冲的最小实验子集，更完整的原生后端 ABI 覆盖面仍归 `#121` 跟踪。
- **工具链生态**：独立 `fermix-fmt`、`fermix-lsp`、`fermix-native` 以及 `<= 10 MiB` 的统一合体包 `fermix-full`；VS Code 扩展提供语法高亮、编译器诊断、LSP 跳转/悬停/补全与格式化。

### 仍在演进的路线图与已知限制（Stage-1 尚未支持）
- **C 头文件导入与 `.fmxlib` 封装（`#84`、`#209`、`#211`）**：Stage-1 已支持 `export-h`/`import-h`；`tools/fermix-pkg/` 提供 `FMXPKG1` `.fmxlib` 容器与 `#209` 密码敏捷内联签名信封/算法注册表参考 CLI，但完整的加密签名/验签引擎尚未交付。编译器原生 `.fmxlib` 链接，以及 `#211` 将模块声明的 `using(...)` 能力集与 `"FMX1"` ABI 哈希绑定进编译器生成的签名摘要（transcript），均仍属规划中的契约，尚未由 Stage-1 编译器产出。
- **ABI GA（`1.0.0`，`#144`）**：`"FMX1"` VWT/PWT 仍处 GA 前加固期；单调前缀 PWT 与显式 `@export` 弹性泛型已落地并纳入黄金快照与对抗门禁。
- **语法易用性（`#139`）**：局部类型/泛型实参推导与 UFCS 计划在后续 beta 波次落地。
- **中长期后端与语言特性（`#121`、`#97`）**：原生后端 ABI 覆盖面扩展与 FPGA `emit-verilog` RTL 直出。

## 内部架构与参与贡献

如需参与开发或运行完整治理门禁，请参阅 [CONTRIBUTING.md](CONTRIBUTING.md)、[docs/STAGE0_FREEZE.zh-CN.md](docs/STAGE0_FREEZE.zh-CN.md) 与 [AGENTS.md](AGENTS.md)。核心文档的清晰度与真实边界通过组织级 [文档酒馆（Doc Tavern）SSOT](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md) 与 [DOMAIN_PLUGINS.md](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md) 公开审计（[第一期审查记录 — Discussion #149](https://github.com/fermix-lang/fermix/discussions/149)）。

## 开源协议

本项目采用双协议发布，使用者可任选其一遵守：

- Apache License, Version 2.0（含 LLVM-exception，[LICENSE](LICENSE)）
- 木兰宽松许可证第 2 版（[LICENSE-MULAN](LICENSE-MULAN)）

SPDX `LLVM-exception` 覆盖编译器生成的 C/头文件产物及内联最小运行时/prelude 片段，在二进制/目标文件分发时不触发 Apache-2.0 署名义务，并支持与 GPLv2-only 生态兼容。

## 商标政策

Fermix 名称与标识的使用请遵守 [Fermix 商标政策](https://github.com/fermix-lang/.github/blob/main/TRADEMARK.md)。
