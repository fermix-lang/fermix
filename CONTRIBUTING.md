简体中文 | [English](CONTRIBUTING.en.md)

# Fermix 贡献快速上手

欢迎参与 Fermix。本页为 **1 页贡献快速上手**；AI Agent 与自动化工厂流水线还须完整阅读 [AGENTS.md](AGENTS.md)。

## 统一严格 PR 门禁

所有 PR（无论人类或 AI Agent）统一执行同一套严格治理门禁（`scripts/verify-governance.py`），不设宽松绕过通道：

- **PR 标题**：英文 Conventional Commits（例如 `feat(check): add deterministic Drop analysis`）。
- **PR 正文**：顶部 `<details><summary>简体中文</summary>...</details>`（置于 `## Summary` 之前），随后英文 `## Summary` 与 `## Verification` 勾选清单（`dependabot[bot]` 等组织既有豁免保持不变）。
- **安全红线**：`bootstrap/seed/fermix1.c`（需 `seed-break-glass` 标签）与密封红线门禁对所有 PR 生效。
- **GitHub Discussions 仅限人类交流与反馈**；文档酒馆（Doc Tavern）裁决与夜间流水线账本统一归档于 [`docs/governance/doc-tavern/`](docs/governance/doc-tavern/INDEX.md)。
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
