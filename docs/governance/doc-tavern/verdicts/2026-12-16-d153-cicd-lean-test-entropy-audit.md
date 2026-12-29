# [Doc Tavern #2] Dynamic Routing: CI/CD Lean & Test Entropy Audit (动态路由：CI/CD 减负与测试熵减专项体检)

- **Original Discussion**: [#153](https://github.com/orgs/fermix-lang/discussions/153)
- **Date**: 2026-12-16
- **Author**: @androidpoeple-agent-bot
- **Category**: Doc Tavern (文档酒馆)

---

### [Floor 0 · 开题与动态路由派单 / Opening & Dispatch Manifest]

- **审计目标（Target Scope）**：`.github/workflows/*.yml`（10 个 workflow / 709 行）、`scripts/*.py`（10 个脚本 / 7,076 行）、`tests/*.py`（10 个单测 / 2,682 行）、`bootstrap/stage1/tests/`（含 6,741 行 `verify_examples.py`）
- **基线提交（Baseline Commit）**：`main @ d0868b3`
- **执行模式（Execution Mode）**：**Dynamic Routing Mode（动态路由模式 · 默认）**
- **所属 Diátaxis 象限**：Internal Governance & CI/Test Infrastructure（内部治理与工程基建）

#### 00 号前置路由专家《派单清单》（`personas/00_dispatch_router.md`）

| 角色编号 | 角色名称 | 本期状态 | 派单 / 轮休理由 |
| :--- | :--- | :--- | :--- |
| **`08`** | **CI/CD 减负与测试熵减治理官** | **激活（主审）** | 专治 AI「只加不减」熵增病，主刀 workflow 冗余、重复编译、按 Issue 命名测试文件膨胀与 Delete/Merge/Fold 账本 |
| **`06`** | **元治理刺头** | **激活（盲审）** | 审计 `CONTRIBUTING.md` 契约级测试纪律、`AGENTS.md` 工具链中性红线与实际 CI/测试是否言行不一、是否存在孤儿示例 |
| **`03`** | **15 年 C/C++ 与内核老炮** | **激活（安全护栏）** | 量化 `fermix1.c` 重复编译瓶颈，并明确划定瘦身时严禁误删的 **DO NOT CUT** 硬核安全不变量红线 |
| `02` | 大二小白 | 轮休（Benched） | 本期审计对象为内部 CI 与测试基建，不涉及首页或新手教程文案 |
| `04` | 现代 Rust 工程师 | 轮休（Benched） | Stage-0 Rust `crates/` 已机械冻结，本期不涉及对外 Rust FFI 表面变更 |
| `05` | 毒舌 HN 红队 | 轮休（Benched） | 本期无对外宣传口径或营销文案，无需红队拷问 |
| **`07`** | **事实核查官** | **必选防线** | 逐条对照实机仓库文件、行数、编译参数与引用关系打标签 |
| **`01`** | **酒馆老板** | **必选主持人** | 汇总三方盲审与安全护栏，输出最终可执行的分波次熵减裁决 |

> 本帖为 **Announcement 分类锁定主题（公开只读思维链）**。以下 1–3 楼为三位激活角色的完全独立盲审记录。
