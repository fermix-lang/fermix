**何时读我**：准备改动 `crates/`、演进 `bootstrap/stage1/` 下的自举编译器，或刷新零 Rust 依赖的 C23 引导种子前阅读。

> **已归档（零 Rust 主仓库）**：历史 Stage-0 Rust 代码（`Cargo.toml`、`Cargo.lock` 与 `crates/*`）已完整迁出至 **[fermix-lang/fermix-stage0-archive](https://github.com/fermix-lang/fermix-stage0-archive)** 并从 `fermix-lang/fermix` 主仓移除。纯 C23 运行时现位于 `runtime/fermix_std.{c,h}`，标准库模块位于 `std/`。

**单一事实来源**：架构决策背景见 [ADR-10](DECISIONS.md#adr-10)，语言文法与诊断码见 [SPEC.md](../SPEC.md)，工程红线见 [AGENTS.md](../AGENTS.md)。
**维护边界**：当 Stage-1 自举链路、机械冻结门禁、ABI 快照门禁、质量门禁或种子刷新流程发生变化时，需与 `scripts/verify-bootstrap.py`、`scripts/verify-abi-v1-rc.py`、`scripts/check_stage0_freeze.py`、`scripts/verify-quality.py` 和 `scripts/verify-governance.py` 同步更新本文档。

简体中文 | [English](STAGE0_FREEZE.md)

# Stage-0（Rust）冻结声明与零 Rust 自举指南

> **Note / 说明**: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

## 1. 正式冻结与 CI 机械冻结声明（依据 ADR-10）

依据 [ADR-10](DECISIONS.md#adr-10)，仓库内 `crates/` 下的 Rust Stage-0 编译器工作区现正式进入**仅维护（maintenance-only）且由 CI 机械强制执行**的冻结状态。

- **冻结范围（`Cargo.toml`、`Cargo.lock` 及 `crates/` 下除 `crates/fermix-std/runtime/` 外的全部路径）**：`crates/` 中的 11 个 Rust crate 仅作为只读参考实现与历史基线保留。仅允许合入**安全补丁**、**CI/工具链兼容性修复**，以及共享 C23 运行时（`crates/fermix-std/runtime/fermix_std.c`）的关键缺陷修复。
- **默认 CI 退役（`.github/workflows/ci.yml`）**：已冻结的 Stage-0 Rust 命令（`cargo fmt`、`cargo clippy`、`cargo test --workspace`、`cargo build --release --bin fermix`）已从默认 CI 中退役。默认 CI 全面采用零 Rust 的 Stage-1（`bootstrap/seed/fermix1.c` + `bootstrap/stage1/`）、治理与脚本单测、ABI v1.0.0-beta.1 黄金快照、Lean 4.36 三重校验、定量质量门禁以及 FFI/电机控制示例验证。
- **CI 机械冻结门禁（`.github/workflows/pr-governance.yml` + `scripts/check_stage0_freeze.py`）**：
  - 未触碰 `Cargo.toml`、`Cargo.lock` 或 `crates/`（`crates/fermix-std/runtime/` 除外）的 PR 走快速通道立即通过。
  - 任何修改冻结 Rust Stage-0 路径且未附加 `stage0-break-glass` 标签的 PR 将自动标红拦截，并输出中英双语诊断提示。
  - 如确需紧急维护，维护者可为 PR 添加 `stage0-break-glass` 标签以放行，门禁将同时**强制执行**完整 Stage-0 → Stage-1 → Stage-1 自举等价性校验（`python3 scripts/verify-bootstrap.py --with-stage0`）。
- **活跃开发目录（`bootstrap/stage1/`）**：所有后续 `#52`、`#32` 剩余项、`#30`、`#31`、`#34`、`#35` 工作，以及全部新语言特性、语义检查、降级（lowering）管线、优化与编译器架构演进均严格直接在 `bootstrap/stage1/` 下使用纯 Fermix 编写。经过目录整合后，`bootstrap/stage1/` 顶层包含 `fermix1.fmx`（薄编排入口）、`stdlib_core.fmx`（纯 Fermix、零 C 运行时标准库）、`stdlib_generic.fmx`（原生泛型容器 `Vec[T]`、`HashMap[K, V]`、`RingBuf[T]`）、`src/`（模块化编译器源码）以及 `tests/`（按契约组织的 Stage-1 测试夹具与统一运行器 `verify_examples.py`）。
- **ABI v1.0.0-beta.1（`1.0.0-beta.1`）黄金快照门禁（`scripts/verify-abi-v1-rc.py`）**：所有 ABI v1.0.0-beta.1 的 C89/C99/C23 独立（freestanding）头文件、Rust 绑定、`.fmxi` 接口以及 `"FMX1"` 弹性 ABI 产物均已在 CI 中与 `tests/abi_v1_rc_golden/` 逐字节锁定。
- **不可回退的治理红线**：
  - `crates/*` 保持零外部 Rust crate 依赖基线不变（[ADR-05](DECISIONS.md#adr-05)）。
  - 严禁往仓库提交不可审计的预编译二进制自举种子（如 `.wasm` 或原生二进制）；仓库仅维护可读的纯文本 ISO C23 种子 `bootstrap/seed/fermix1.c`（[ADR-10](DECISIONS.md#adr-10)）。
  - 在 Rust Stage-0 仍作为 `SPEC.md` 交叉校验参考期间，不删除 `crates/` 目录。

## 2. 零 Rust 自举构建配方与独立 Stage-1 CLI

构建、安装并校验 Fermix Stage-1 自举编译器**无需安装 Rust 工具链**——只需宿主机具备支持 ISO C23 的编译器（`gcc`、`clang` 或 `CC`）以及用于执行自动化校验脚本的 Python 3。

### 零 Rust 一键安装

无需 Rust 环境，直接基于可审计的 ISO C23 引导种子安装 `fermix`：

```bash
# 远程零 Rust 一键安装
curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh

# 或从本地仓库直接安装
sh install.sh --from-local
```

### 直接编译 C23 引导种子

也可以使用宿主机 C23 编译器直接编译仓库内的纯文本种子与 Fermix C23 运行时：

```bash
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o fermix
```

### 独立 Stage-1 CLI 完整能力对齐

`fermix` 现已具备完整的独立 CLI 能力，无需回退调用 Rust Stage-0：

| 子命令 | 说明 |
| --- | --- |
| `fermix build <file.fmx> [-o <out>]` | 编译并链接原生可执行文件，内置 [ADR-08](DECISIONS.md#adr-08) 内容寻址构建缓存。 |
| `fermix run <file.fmx> [-- args...]` | 基于 ADR-08 缓存构建并直接运行 Fermix 程序。 |
| `fermix test <file.fmx\|dir>` | 自动发现、编译并执行 Fermix 测试目标。 |
| `fermix check <file.fmx>` | 执行 Stage-1 静态与语义检查，不生成二进制产物。 |
| `fermix export-h <file.fmx> [-o <out.h>]` | 为 `frozen` 与 `resilient` 声明导出 C23/C++23 FFI 头文件。 |
| `fermix bindgen-rust <file.fmx> [-o <out.rs>]` | 为 Fermix 库生成调用侧零 `unsafe` 的 Rust 绑定代码。 |
| `fermix emit <file.fmx> [out.c]` | 将可执行目标发射为严格 ISO C23 源码。 |
| `fermix emit --lib <file.fmx> [out.c]` | 将动态/静态库目标发射为严格 ISO C23 源码（不含 `main` 包装入口）。 |
| `fermix emit-fmxi <file.fmx> [out.fmxi]` | 输出确定性纯文本 `.fmxi` ABI 模块接口文件。 |
| `fermix emit-lean <file.fmx> [out.lean]` | 导出独立 Lean 4（`fmx-lean-v2`）形式化证明目标与定理。 |
| `fermix emit-core <file.fmx> [out.fcore]` | 导出降级后的 F-Core 中间表示。 |
| `fermix emit-tv <file.fmx> [out.json]` | 导出 `fmx-tv-v3` 翻译验证与扁平化审计见证。 |
| `fermix cache status\|gc\|clean` | 查看、按 LRU 回收或清空 [ADR-08](DECISIONS.md#adr-08) 全局内容寻址构建缓存。 |
| `fermix version` | 输出 Stage-1 编译器版本与构建信息（支持 `--format=json`）。 |
| `fermix help` | 查看命令行帮助（`--help` / `-h` / `fermix <cmd> --help`）。 |

### 一键自动化校验

运行端到端零 Rust 自举门禁与 ABI v1.0.0-beta.1 黄金快照门禁：

```bash
python3 scripts/verify-bootstrap.py
python3 scripts/verify-abi-v1-rc.py
```

上述命令将自动完成以下校验：
1. 以 `-std=c23 -O2 -Wall -Wextra -Werror` 将 `bootstrap/seed/fermix1.c` 与 `crates/fermix-std/runtime/fermix_std.c` 编译为 `stage1_seed`。
2. 使用 `stage1_seed` 编译薄编排入口 `bootstrap/stage1/fermix1.fmx`（导入 `bootstrap/stage1/src/` 下的内聚编译器模块），生成 `stage2.c`。
3. 断言 `bootstrap/seed/fermix1.c` 与 `stage2.c` 的 **SHA-256 逐字节完全一致**。
4. 默认同步按 `FERMIX1_SIZE_LIMIT_BYTES` 检查剥离后 `stage1_seed` 二进制体积（`<= 768 KiB`，见 [docs/BINARY_SIZE_BUDGET.md](BINARY_SIZE_BUDGET.md)）并执行统一的 `bootstrap/stage1/tests/verify_examples.py` 与 `examples/prod_packet_kernel` 双宿主端到端校验（`--from-seed` 与 `--full` 保留向后兼容；如需审计历史 Rust Stage-0 等价性可显式传入 `--with-stage0`）。
5. `python3 scripts/verify-abi-v1-rc.py` 基于零 Rust `fermix` 重新生成 ABI v1.0.0-beta.1（`1.0.0-beta.1`）的 C89/C99/C23 独立头文件、Rust 绑定、`.fmxi` 接口与 `"FMX1"` 弹性 ABI 产物，并与 `tests/abi_v1_rc_golden/` 逐字节比对。

### 定量质量门禁（已接入 CI）

运行 CI 强制执行的定量质量门禁：

```bash
python3 scripts/verify-quality.py
```

该门禁包含以下五项检查（包含 [ADR-12](DECISIONS.md#adr-12) ASan + UBSan + TSan 三合一消毒器门禁与 [ADR-13](DECISIONS.md#adr-13) 安全诊断门禁）：
1. **ASan + UBSan 运行时验证**：在 AddressSanitizer 与 UndefinedBehaviorSanitizer 保护下编译并运行示例、测试与内核目标。
2. **剥离后二进制体积上限**：强制校验剥离符号后的二进制体积不超过预算上限：`hello`（`<= 24 KiB`）与 `fermix`（`<= 768 KiB`）。
3. **严格 C23 洁净度校验**：使用 `-std=c23 -O2 -fwrapv -Wall -Wextra -Werror`（依据 [ADR-12](DECISIONS.md#adr-12)）编译生成的 ISO C23 代码，确保确定性二补码回绕、零告警与严格标准合规。
4. **TSan 并发安全验证（Check 4，[ADR-12](DECISIONS.md#adr-12)）**：在 ThreadSanitizer（`-fsanitize=thread`）保护下编译并运行并发目标（含 `examples/concurrency_safe.fmx`），与 ASan + UBSan 构成 CI 零数据竞争三合一门禁。
5. **零 `raw(FFI)` 业务代码与负向安全诊断门禁（Check 5，[ADR-13](DECISIONS.md#adr-13)）**：机械断言 `examples/concurrency_safe.fmx` 不含 `raw(FFI)` 与手工 `fmx_*_free`，并回归验证 `E5001`、`E5002`、`E1002` 等负向诊断。

## 3. 可复现刷新 `bootstrap/seed/fermix1.c` 与固定点验证

当对 `bootstrap/stage1/fermix1.fmx` 或 `bootstrap/stage1/src/` 下任意模块的改动影响了生成的 C23 代码时，提交 PR 前须按以下步骤确定性地刷新 `bootstrap/seed/fermix1.c` 并验证逐字节固定点一致性：

```bash
# 1. 基于当前 C23 种子构建上一代自举编译器（零 Rust 依赖）
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1_prev

# 2. 用上一代编译器编译改动后的 Stage-1 源码，生成 stage2.c
/tmp/fermix1_prev bootstrap/stage1/fermix1.fmx /tmp/stage2.c

# 3. 编译 stage2.c 为 stage2 编译器，并再次自编译生成 stage3.c
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  /tmp/stage2.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1_stage2
/tmp/fermix1_stage2 bootstrap/stage1/fermix1.fmx /tmp/stage3.c

# 4. 验证逐字节固定点一致性（两者 SHA-256 必须完全相等）
sha256sum /tmp/stage2.c /tmp/stage3.c
cmp -s /tmp/stage2.c /tmp/stage3.c

# 5. 将已收敛的固定点产物更新为新的纯文本引导种子
cp /tmp/stage3.c bootstrap/seed/fermix1.c

# 6. 运行零 Rust 自举门禁、ABI v1.0.0-beta.1 黄金快照门禁、定量质量门禁与仓库治理门禁
python3 scripts/verify-bootstrap.py
python3 scripts/verify-abi-v1-rc.py
python3 scripts/verify-quality.py
python3 scripts/verify-governance.py
```

若本次修改引入了新的代码发射格式导致 `stage2.c` 与 `stage3.c` 首次尚未收敛，可再迭代一轮（`stage3` -> `stage4.c`），直至 `sha256sum` 达成逐字节固定点后再覆盖 `bootstrap/seed/fermix1.c`。

## 4. 自举 Stage-1 架构与生态概览

Stage-1 完全使用纯 Fermix 编写，建立在精简的**扁平整数句柄 HIR** 与节点池（由 `crates/fermix-std/runtime/fermix_std.c` 提供 `fmx_ast_*` 节点池与 `fmx_str_*` 字符串句柄）之上；经过目录整合后，`bootstrap/stage1/` 顶层包含 `fermix1.fmx`、`stdlib_core.fmx`、`stdlib_generic.fmx`、`src/` 与 `tests/`：

| 组件 | 路径 | 职责说明 |
| --- | --- | --- |
| **扁平整数句柄 HIR** | `fmx_ast_*` / `fmx_str_*` | 基于统一扁平节点池（`tag`、`a`、`b`、`c` 整数槽位），在无需指针图与 `'a` 生命周期标注的前提下解耦词法/语法分析、语义检查、降级与 C23 代码发射。 |
| **Stage-1 薄编排入口** | `bootstrap/stage1/fermix1.fmx` | 精简的纯 Fermix 顶层入口，提供完整独立 CLI（`build`、`run`、`test`、`check`、`export-h`、`bindgen-rust`、`emit`、`emit --lib`、`emit-fmxi`、`emit-lean`、`emit-core`、`emit-tv`、`cache status\|gc\|clean`、`version`、`help`），并可自我编译在 `bootstrap/seed/fermix1.c` 中收敛至 SHA-256 逐字节固定点。 |
| **模块化编译器源码** | `bootstrap/stage1/src/` | 内聚的纯 Fermix 编译器模块（共享词法分析器、语法/HIR 辅助模块、依据 [ADR-12](DECISIONS.md#adr-12) 默认启用 `-fwrapv` 与数组越界 `fermix_trap` 检查的双遍 ISO C23 发射器、ADR-08 构建缓存与 CLI 驱动），由 `fermix1.fmx` 导入并供各子系统复用。 |
| **Stage-1 契约测试与统一运行器** | `bootstrap/stage1/tests/` | 按语言契约边界组织的 Stage-1 测试夹具（`stage1_e2e_suite.fmx`、`test_checker.fmx`、`test_stack_array_struct.fmx`、`test_stdlib_core.fmx`、`test_bitwise_pack_and_result.fmx`、`test_exhaustive_match_and_catch.fmx`、`test_memory_safety_and_concurrency.fmx`、`test_abi_v1_rc_contracts.fmx`、`multi_file/`），由统一的 `verify_examples.py` 针对真实 `fermix` 编译器端到端验证。 |
| **零 C 运行时核心与泛型标准库** | `bootstrap/stage1/stdlib_core.fmx`、`stdlib_generic.fmx` | 纯 Fermix、零 C 运行时标准库（`StrView`、`RingBuf`、`IntVec`、`IntMap`）与原生泛型容器（`Vec[T]`、`HashMap[K, V]`、`RingBuf[T]`）。 |
| **零 Rust C23 引导种子** | `bootstrap/seed/fermix1.c` | 确定性生成、可读可审计的纯文本 ISO C23 引导种子，仅需标准 C23 编译器即可完成零 Rust 自举验证。 |
| **零 Rust 安装脚本** | `install.sh` | POSIX Shell 安装脚本，无需 Rust 工具链即可直接从 ISO C23 种子构建并安装 `fermix`（支持远程或 `--from-local` 本地安装）。 |
| **ABI v1.0.0-beta.1 黄金快照门禁** | `scripts/verify-abi-v1-rc.py` + `tests/abi_v1_rc_golden/` | 已接入 CI 的零 Rust 逐字节黄金快照门禁，锁定 ABI v1.0.0-beta.1（`1.0.0-beta.1`）的 C89/C99/C23 独立头文件、Rust 绑定、`.fmxi` 接口与 `"FMX1"` 弹性 ABI 产物。 |
| **Stage-0 机械冻结门禁** | `.github/workflows/pr-governance.yml` + `scripts/check_stage0_freeze.py` | 已接入 CI 的 PR 机械冻结门禁，拦截未经批准对 `Cargo.toml`、`Cargo.lock` 与 `crates/`（`crates/fermix-std/runtime/` 除外）的改动；附加 `stage0-break-glass` 标签时强制运行完整自举校验。 |
| **跨版本弹性 ABI 热升级演示** | `examples/resilient_abi_upgrade/` | 端到端跨版本 `.so` 热升级示例，结合 Stage-1 `resilient` Value Witness Table（`emit --lib`、`bindgen-rust`）与零 `unsafe` Rust 调用方，在不重新编译调用方的前提下平滑替换动态库版本。 |
| **零数据竞争并发演示** | `examples/concurrency_safe.fmx` | 端到端 [ADR-12](DECISIONS.md#adr-12) 并发示例，演示显式 `using(Spawn)`、跨线程 `sink` 所有权移交与受审计共享状态原语，并由 ThreadSanitizer（TSan Check 4）机械验证零数据竞争。 |
| **VS Code 语法高亮扩展** | `editors/vscode-fermix/` | 轻量级 TextMate 语法与语言配置扩展，为 VS Code 提供 `.fmx` 源码语法高亮与基础编辑支持。 |
| **定量质量门禁** | `scripts/verify-quality.py` | 已接入 CI 的定量校验门禁，强制执行 [ADR-12](DECISIONS.md#adr-12) ASan + UBSan + TSan 三合一消毒器检查（示例、测试、内核以及针对 `examples/concurrency_safe.fmx` 的 Check 4 TSan）、[ADR-13](DECISIONS.md#adr-13) Check 5 零 `raw(FFI)` 与负向安全诊断断言、剥离后二进制体积上限（`hello <= 24 KiB`、`fermix <= 768 KiB`）以及严格 `-std=c23 -O2 -fwrapv -Wall -Wextra -Werror` C23 洁净度检查。 |
