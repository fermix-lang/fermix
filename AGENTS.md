# AGENTS.md · Fermix 编译器与语言仓库执行手册

本手册定义 Fermix 编程语言与编译器仓库的独立工程治理规范；重大架构决策见 [docs/DECISIONS.md](docs/DECISIONS.md)，语言规范见 [SPEC.md](SPEC.md)，Stage-0 冻结政策见 [docs/STAGE0_FREEZE.zh-CN.md](docs/STAGE0_FREEZE.zh-CN.md)，贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 1. 八条绝对红线

1. **零外部 Rust 依赖与纯 Stage-1 主仓**：历史 Rust Stage-0 参考实现已归档至 [fermix-lang/fermix-stage0-archive](https://github.com/fermix-lang/fermix-stage0-archive) 并从本仓移除；当前主仓由纯 Fermix 自举 Stage-1（`bootstrap/stage1/`）、纯 C23 运行时（`runtime/fermix_std.{c,h}`）与标准库（`std/`）组成，且由 `scripts/verify-governance.py` 机械禁止重新引入 Rust 工作区目录或外部 Rust 依赖。新增外部依赖前必须先在 `docs/DECISIONS.md` 留下 ADR 并获维护者批准；所有编译器特性、优化与修复工作均在 `bootstrap/stage1/` 中推进。
2. **规范、ABI 快照与实现单一事实来源**：凡新增或修改语言语法、诊断码、ABI 规则或 CLI 契约，必须**同批**更新 [SPEC.md](SPEC.md) 与对应单测，禁止“代码漂移、文档滞后”或残留 Rust 术语（如 `let mut`）；**ABI v1.0.0-beta.2（`1.0.0-beta.2` / `"FMX1"`）** 已由 CI 黄金快照门禁（`scripts/verify-abi-v1.py` / `tests/abi_v1_rc_golden/`）逐字节锁定，禁止无授权破坏性漂移。
3. **跨平台工具链中性**：严禁在源码、测试或脚本中硬编码宿主机绝对路径（如 `/tmp/tools/gcc15`、`/usr/bin/as`）；C23 后端必须通过环境变量与 `PATH` 跨平台探测 `CC` / `gcc` / `clang` / `zig cc`。
4. **编译管线语义顺序**：必须坚持**定义点泛型检查在单态化之前**（ADR-02）；禁止退回“先单态化再做类型检查”的 C++ 模板式延迟报错路径。
5. **进度与基线治理**：禁止根目录 `TODO.md`（进度统一维护在 GitHub Issue / Discussion）；保持 `.gitattributes` 统一 `eol=lf`；PowerShell 写 UTF-8 禁用 `>` 重定向。
6. **门禁与安全底线**：GitHub Actions 第三方 Action 必须锁定 40 位（SHA-1）或 64 位（SHA-256）完整 Commit SHA，最小权限 `permissions: contents: read`；禁止静默吞错或用 `#[ignore]` / 宽泛放宽掩盖失败测试。
7. **分支与范围**：自动化与 AI Agent 仅可在独立分支（`agent/*`、`feat/*`、`fix/*`、`exp/*`、`ci/*`）工作，严禁直推或擅自合并 `main`；PR 必须使用英文 Conventional Commits 标题并在顶部（`## Summary` 之前）提供 `<details><summary>简体中文</summary>...</details>` 折叠中文摘要（与 `.github/PULL_REQUEST_TEMPLATE.md` 一致）。
8. **双语文档与双协议**：面向用户的顶层文档（`README`、`CONTRIBUTING`、`docs/DECISIONS`、`docs/STAGE0_FREEZE`）保持中英文双语成对互链；仓库严格保留 `LICENSE`（Apache-2.0 WITH LLVM-exception）与 `LICENSE-MULAN`（MulanPSL-2.0）。

## 1.5 组织级 Doc Tavern SSOT 与 4-Lane 协作入口

- **组织级文档酒馆单一事实来源**：跨 5 仓的提示词治理与对抗评审以 [`fermix-lang/.github/governance/doc-tavern/README.md`](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md) 与 [`DOMAIN_PLUGINS.md`](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md) 为准；本仓不再保留本地镜像副本。
- **双层分治**：语言语义、ABI 契约、跨仓边界、治理红线与路线图取舍由维护者与圆桌裁决，对应 `human:architecture` 标签，执行 Agent 严禁擅自修改其结论或绕过门禁。
- **4-Lane 认领协议（第 1 步优先抢锁，Actions 兜底）**：云端执行采用 `2 账号 × 2 并发 Agent = 4 条泳道`（`lane:agent-1` ~ `lane:agent-4`）。认领前确认 Issue 带有 `agent:ready` 且未被其他泳道占用；**开工第 1 步（建分支或修改代码前）**优先直接用容器透传的 `gh` 凭据一步原子切标签完成认领：
  `gh issue edit <ISSUE_NUMBER> --remove-label agent:ready --add-label lane:agent-N --add-label status:in-progress`
  （无需额外发占位评论；GitHub Actions 的 `Allowlisted Claim & Status Label Controller` 退居兜底，在提 PR 时依据正文 `Lane: agent-N` 自动补齐标签）。优先选择与历史 C23 种子解耦的 `track:no-seed` 任务（常规 PR 使用 `--decoupled` 自举校验，未挂 `seed-break-glass` 标签禁止改动 `bootstrap/seed/fermix1.c`；种子刷新统一由 `.github/workflows/seed-refresh.yml` 滚动 PR 维护）；PR 自动打标采用 `review:fast`/`standard`/`deep` 与 `impact:abi`/`tcb`/`seed` 组合标签，并通过显式 CI Manifest Router 与 Domino 单头 PR 自动刷新 + Auto-Merge 收口；遇上游依赖、规格歧义或门禁阻塞时改挂 `status:blocked` 并写明阻塞原因，严禁强行绕过门禁。
- **合并与交付纪律**：Agent 仅在独立分支提交并开启 PR，严禁直推或自行合并 `main`；合并前必须通过 PR 模板要求的中英双语闸门与本地实跑验证。

## 2. SSOT 索引

| 单一事实来源 | 联动消费者 |
| --- | --- |
| [SPEC.md](SPEC.md) | `bootstrap/stage1/`、`bootstrap/seed/fermix1.c`、`runtime/`、`std/`、`examples/`、`tools/` |
| [docs/DECISIONS.md](docs/DECISIONS.md) | [docs/DECISIONS.en.md](docs/DECISIONS.en.md)、全仓编译器架构与后端策略 |
| [ssot/manifest.json](ssot/manifest.json) | `bootstrap/stage1/src/cli.fmx`、`SPEC.md`、`scripts/verify-translation-validation.py`、`.github/workflows/`、`README*.md`、`AGENTS.md`（编译器/ABI 版本、协议/schema、外部 SHA pin 与生态计数单一事实来源） |
| `tests/abi_v1_rc_golden/` + `scripts/verify-abi-v1.py` | `.github/workflows/ci.yml`（ABI v1.0.0-beta.2 `1.0.0-beta.2` C89/C99/C23 头文件、Rust 绑定与 `"FMX1"` 弹性 ABI 逐字节快照门禁） |
| `scripts/verify-bootstrap.py` + `.github/workflows/ci.yml` | `bootstrap/seed/fermix1.c`、`bootstrap/stage1/`、[docs/STAGE0_FREEZE.zh-CN.md](docs/STAGE0_FREEZE.zh-CN.md)、[docs/STAGE0_FREEZE.md](docs/STAGE0_FREEZE.md)（零 Rust 自举固定点、二进制预算与种子刷新门禁） |
| `bootstrap/stage1/src/abi_ir.fmx` | `bootstrap/stage1/src/emit_c23.fmx`、`tests/abi_v1_rc_golden/`、`runtime/fermix_std.{c,h}`、`std/`（ABI 头文件、弹性 VWT/PWT 与 C23 运行时契约） |
| `bootstrap/stage1/src/emit_c23.fmx` | `bootstrap/stage1/src/cli.fmx`、`runtime/fermix_std.{c,h}`（C23 代码发射与跨平台编译器探测） |
| `scripts/verify-governance.py` | `.github/workflows/ci.yml`、`.github/workflows/pr-governance.yml` |
| [`fermix-lang/.github` Doc Tavern SSOT](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md) + [`DOMAIN_PLUGINS.md`](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md) | `README*.md`、`docs/getting-started/`、`docs/guides/`（Diátaxis 文档入口） |

## 3. 子系统按需 SOP

1. **自举 Stage-1 编译器（`bootstrap/stage1/`，活跃主开发目录）**：所有后续编译器特性、后端优化与契约演进均在 `bootstrap/stage1/` 下推进；常规 PR 严禁手动改动 `bootstrap/seed/fermix1.c`（未挂 `seed-break-glass` 标签将被 CI 拦截），须通过 `python3 scripts/verify-bootstrap.py --decoupled`（解耦自举不动点校验）与 `python3 scripts/verify-abi-v1.py`；种子刷新统一由 `.github/workflows/seed-refresh.yml` 滚动 PR（或维护者加挂 `seed-break-glass` 标签后运行 `python3 scripts/verify-bootstrap.py --refresh-seed`）按 [docs/STAGE0_FREEZE.zh-CN.md](docs/STAGE0_FREEZE.zh-CN.md) 完成。
2. **纯 C23 运行时与标准库（`runtime/`、`std/`）**：`runtime/fermix_std.{c,h}` 承载 Stage-1 生成代码所依赖的扁平整数句柄 HIR 节点池、I/O 与内存运行时，`std/` 提供纯 Fermix 标准库模块；二者不得引入宿主绝对路径或隐式第三方依赖。`resilient struct` 存在 `Drop` 实现时，必须置位对应 VWT 析构标记并接入 `destroy` 槽位；VWT 魔数为 `"FMX1"`（`0x464D_5831`）。
3. **治理、文档与 CI（`.github/`、`docs/`、`scripts/`）**：改动 CI 或门禁脚本后必须本地运行 `python3 scripts/verify_examples.py`、`python3 scripts/verify-governance.py`、`python3 scripts/verify-abi-v1.py` 与 `python3 -m unittest discover -s tests -v` 验证零告警通过。

## 4. 验证等价性铁律

- **本地必跑门禁**：
  ```sh
  python3 scripts/verify-bootstrap.py --decoupled
  python3 scripts/verify-abi-v1.py
  python3 scripts/verify_examples.py
  python3 scripts/verify-governance.py
  python3 -m unittest discover -s tests -v
  ```
  主仓不再包含 Rust 工作区，无需运行 `cargo`；历史 Stage-0 参考实现见 [fermix-lang/fermix-stage0-archive](https://github.com/fermix-lang/fermix-stage0-archive)。
- **Feature-with-Gate**：新增语言特性或修复缺陷必须在**同批变更**补齐对应单元测试与 `.fmx` 端到端用例。
- **函数/模块契约级测试组织纪律**：按模块、函数或语言契约能力边界组织测试，禁止按补丁、PR 或 ADR 叙事不断新增独立文件或向文件末尾追加回归用例；未扩展公共 API 或语言表面时，必须就地更新或合并对应能力测试；测试文件名与用例名只描述契约行为（禁止使用 `adr12`、`edge_cases`、`修复…`、Issue/PR 编号等历史叙事）；跨模块端到端场景测试单独精简，避免重复执行同一条测试矩阵。
- **以造真实基建检验编译器（Wheel-Driven Stress Testing）**：不满足于玩具单测，定期用纯 Fermix 编写高密度真实系统轮子（如加密散列、压缩编解码器、二进制/文本协议状态机、弹性 ABI 网关模块）并经由 C23（ASan+UBSan）与 `#![forbid(unsafe_code)]` Rust 双宿主端到端压测；造轮子过程中暴露出的任何编译器前端、类型/区间证明、代码生成或 FFI 缺陷，**严禁静默绕过或降级语义掩盖**，必须记录最小复现并在同批或追踪 PR 彻底修复。
- **诚实交付**：若本地宿主缺少 C23 编译器导致端到端原生编译测试被阻塞，须如实列出实跑通过项与环境阻塞项，严禁编造通过结果。

## Binary Size Budget Policy

- The stripped `fermix1` size cap in `scripts/verify-bootstrap.py` is a bloat-regression guard, not a code-golfing target.
- **Never sacrifice readability or clean architecture to save a few bytes.** If a legitimate feature approaches or exceeds the cap, request a budget bump from the maintainer per [`docs/BINARY_SIZE_BUDGET.md`](docs/BINARY_SIZE_BUDGET.md).
