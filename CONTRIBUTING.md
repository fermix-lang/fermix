简体中文 | [English](CONTRIBUTING.en.md)

# Fermix 贡献快速上手（人类与 Agent 双通道）

欢迎参与 Fermix。本页为 **1 页人类快速上手**；AI Agent 与自动化工厂流水线请直接阅读 [AGENTS.md](AGENTS.md)。

## 双通道协作模型

| 维度 | 人类通道（默认） | Agent 通道 |
| --- | --- | --- |
| **触发条件** | 普通贡献者 PR（含 `dependabot[bot]`） | 含 `lane:agent-*` / `agent:*` 标签、分支以 `night/` 或 `agent/` 开头，或非 dependabot 的 `[bot]` 作者 |
| **PR 标题 / 正文** | 非空标题 + 非空正文即可（格式化提示仅作建议不阻断） | 强制英文 Conventional Commits、`<details><summary>简体中文</summary>...</details>`（置于 `## Summary` 之前）、`## Verification` 勾选清单 |
| **安全红线** | 同样受 `bootstrap/seed/fermix1.c`（需 `seed-break-glass` 标签）与密封红线门禁保护 | 同左 + 严格遵守 [AGENTS.md](AGENTS.md) |

- **GitHub Discussions 仅限人类交流**；文档酒馆（Doc Tavern）裁决与夜间流水线账本统一归档于 [`docs/governance/doc-tavern/`](docs/governance/doc-tavern/INDEX.md)。
- **Issue 模板**：使用 `Factory Task` 或 `Bug Report`（聚焦 **Goal / Acceptance Criteria / Forbidden Boundaries** 三要素）。

## 本地最小验证

```sh
python3 scripts/verify-governance.py
python3 -m unittest tests/test_verify_governance.py
# 改动编译器或 ABI 时加跑：
python3 scripts/verify-bootstrap.py
python3 scripts/verify-abi-v1.py
```

## 核心准则

- **SPEC 与代码同步**：语言语法、诊断码或 ABI 变化须同 PR 更新 [SPEC.md](SPEC.md)；重大设计变更先记 [docs/DECISIONS.md](docs/DECISIONS.md)。
- **契约级测试**：测试文件名与用例名描述契约行为，不按补丁/PR/Issue 编号命名。
- **零外部依赖**：主仓保持纯 C23 运行时（`runtime/`）与纯 Fermix 自举编译器，不硬编码宿主机编译器路径。

联系与反馈：[fermix-lang/fermix](https://github.com/fermix-lang/fermix) Issues / Discussions，或邮件 <sumingkai1@outlook.com>。
