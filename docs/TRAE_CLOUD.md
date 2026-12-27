# Trae Cloud 云端代理执行手册（`fermix-lang/fermix`）

> 仅在 **Trae 云端环境**（或无人值守云端编码 Agent）开工前读取本手册；本地桌面端仍保留并使用 `scripts/trae_hook_guard.py` 与 `scripts/trae_hook_policy.json`。

## 1. 云端双层约束边界

- **规则注入层**：Trae 云端**不执行**本地桌面端 IDE 钩子配置；云端自动加载根目录 `AGENTS.md`，再按指针读取本文件与任务提示词。
- **硬拦截兜底层**：GitHub Actions CI（`PR Governance Gate`、`verify-governance.py`、防篡改路径检查与分支保护）负责最终机械拦截。
- **云端排队排除路径**：常规无人值守云端泳道**禁止**认领或修改受保护路径，包括未挂 `seed-break-glass` 标签时的 `bootstrap/seed/fermix1.c`、`.github/workflows/**`、`scripts/verify-governance.py`、`scripts/trae_hook_guard.py` 与 `scripts/trae_hook_policy.json`（种子刷新统一由 `.github/workflows/seed-refresh.yml` 滚动 PR 维护）。

## 2. 4-Lane 认领与连续排队协议

- **双层分治**：语言语义、ABI 契约、跨仓边界、治理红线与路线图取舍归 `human:architecture` 标签，由维护者与圆桌裁决，云端 Agent 严禁擅自改动其结论或绕过门禁。
- **泳道划分（`2 账号 × 2 并发 Agent = 4 条泳道`）**：`lane:agent-1` ~ `lane:agent-4`。仅认领带 `agent:ready` 且无 `human:architecture`、`status:in-progress`、`status:blocked` 的 Issue，优先选择与历史 C23 种子解耦的 `track:no-seed` 任务。
- **开工第 1 步原子抢锁**：建分支或改代码前，优先直接用容器透传的 `gh` 凭据一步切标签完成认领：
  `gh issue edit <ISSUE_NUMBER> --remove-label agent:ready --add-label lane:agent-N --add-label status:in-progress`
  （无需额外发占位评论；GitHub Actions 的 `Allowlisted Claim & Status Label Controller` 退居兜底，在提 PR 时依据正文 `Lane: agent-N` 自动补齐标签）。
- **无阻塞抢活循环（禁止 `--watch` 干等）**：单个独立分支 PR 提完、确认治理与 `Evaluate & Enable Auto-Merge` 未报红后，**立即切走**，严禁挂 `gh pr checks --watch` 干等（由 CI 与 Auto-Merge 自动收口）。按以下优先级继续推进：
  1. **先救红灯 / 冲突 PR**：扫一遍开放 PR（`gh pr list --state open --json number,headRefName,mergeStateStatus,statusCheckRollup,labels`），优先修复**本泳道**或无人认领的 `agent/` 分支中存在 `FAILURE` 或 `DIRTY` 冲突的 PR；绝不抢其他活跃泳道（`lane:agent-M`）正在处理的 PR。
  2. **无红灯即抢新 Issue**：若无可救的红灯/冲突 PR，立即按原子抢锁认领下一个与在途 PR 文件边界不重叠、不含 `human:architecture` / `status:in-progress` / `status:blocked` 且不触碰受保护路径的 `agent:ready` Issue 继续开工。
- **阻塞交接**：遇上游依赖、规格歧义或受保护文件边界阻塞时，移除 `status:in-progress`、加挂 `status:blocked` 并写明阻塞原因，严禁强行绕过门禁。
- **合入路由**：PR 自动打标采用 `review:fast`/`standard`/`deep` 与 `impact:abi`/`tcb`/`seed` 组合标签，由 CI Manifest Router 与 Domino 单头自动刷新 + Auto-Merge 收口；Agent 严禁直推或自行合并 `main`。

## 3. 云端环境避坑

- 修改云端环境配置或安装命令后，必须**新建任务**生效，不要在已失败的旧会话点重试。
- 若使用组织级通用 Node 24 云端镜像安装 pnpm 12，绕开 `corepack enable`，改用 `npm install -g pnpm@<ver> --force`。

## 4. 快速本地验证（避免裸跑全量自举）

- 验单模块改动时，不要裸跑全量 `scripts/run_tests_parallel.py`：未传 `FERMIX1_BIN` / `FERMIX_STAGE1_BIN` 时会先做一次完整 `seed -> stage2` 自举编译（未设 `CI=1` 或 `FERMIX_STAGE2_OPT` 时默认走最慢的 `-O2`），再单机跑完原本在 CI 上拆成 4 个分片的全部 `tests/test_*.py`。
- **跳过重复自举与降档优化**：验证单模块优先传 `FERMIX_STAGE2_OPT=-O1` 并指定目标测试模块；若环境里已有编好的 `fermix1`，加上 `FERMIX1_BIN=<路径>` 直接跳过自举，通常几秒到几十秒出结果。
- **避免静默重定向干等**：不要把测试输出全重定向进日志文件不看；若确需后台跑全量，随时另开终端用 `tail -n 30 <log_path>` 确认进程仍在推进。
