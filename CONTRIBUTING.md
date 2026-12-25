简体中文 | [English](CONTRIBUTING.en.md)

# 为 Fermix 编程语言贡献

欢迎参与 Fermix 编译器与语言规范建设。本项目采用 **核心维护者（BDFL）+ 确定性机械门禁 + AI Agent 规范协作** 的独立项目治理模式（详见 [AGENTS.md](AGENTS.md) 与 [docs/DECISIONS.md](docs/DECISIONS.md)）。

## 基本原则

- **机械门禁优于口头承诺**：所有语法、类型检查、ABI、跨平台工具链与治理规则必须由自动化测试和 `scripts/verify-governance.py` 强制校验。
- **SPEC 单一事实来源**：任何语言语法、诊断码或 ABI 语义变更，必须在同一 PR 中同步更新 [SPEC.md](SPEC.md) 与单元测试。
- **先 ADR 后大改**：涉及语言语义、编译管线或后端架构的重大调整，须先在 [docs/DECISIONS.md](docs/DECISIONS.md)（及 `.en.md`）记录三句式 ADR。
- **以造真实基建检验编译器**：鼓励用纯 Fermix 编写真实系统级基础设施轮子（如算法内核、压缩编解码、协议解析器、跨语言网关）并通过 C23（ASan+UBSan）与 `#![forbid(unsafe_code)]` Rust 双宿主压测；过程中暴露的编译器缺陷严禁静默绕过，须保留最小复现并直接修复或提交追踪。
- **契约级测试组织纪律**：按模块、函数或语言契约边界组织测试，禁止按补丁/PR/ADR 叙事不断新建文件或在末尾追加回归用例；未扩展公共 API 时就地更新或合并现有能力测试；测试文件名与用例名只描述契约行为，不写补丁、ADR 或 Issue/PR 编号；跨模块场景测试单独精简并确保所有测试均已接入 CI（不留孤儿脚本）。
- **工具链中性与零外部依赖**：主仓维持零外部依赖（纯 C23 运行时 `runtime/` 与纯 Fermix 自举编译器），严禁硬编码宿主机编译器绝对路径。

## 标准提交流程

1. 从最新 `main` 拉取特性分支（如 `feat/*`、`fix/*`、`agent/*`），禁止直推 `main`。
2. 保持改动范围聚焦、可审阅，不顺手混入无关重构。
3. 提交前在本地运行默认零 Rust Stage-1 门禁：
   ```sh
   python3 scripts/verify-bootstrap.py
   python3 scripts/verify-abi-v1.py
   python3 scripts/verify-governance.py
   python3 -m unittest discover -s tests -v
   ```
   *（历史 Rust Stage-0 参考实现已迁出至 [fermix-lang/fermix-stage0-archive](https://github.com/fermix-lang/fermix-stage0-archive) 并从主仓移除；详见 [docs/STAGE0_FREEZE.zh-CN.md](docs/STAGE0_FREEZE.zh-CN.md)。）*
4. 使用英文 Conventional Commits 填写 PR 标题（如 `feat(check): enforce definition-site generic bounds`），按 `.github/PULL_REQUEST_TEMPLATE.md` 在顶部（`## Summary` 之前）使用 `<details><summary>简体中文</summary>...</details>` 折叠块填写中文摘要并如实勾选实跑验证项。

## 联系方式

如有问题请在 [fermix-lang/fermix](https://github.com/fermix-lang/fermix) 提交 Issue / Discussion，或邮件联系 <sumingkai1@outlook.com>。
