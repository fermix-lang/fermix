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
- **无阻塞抢活循环（有活禁等，仅空转时允许有界 `--watch` 等依赖 PR）**：单个独立分支 PR 提完、确认治理与 `Evaluate & Enable Auto-Merge` 未报红后，**只要队列中仍有其他零冲突可做任务，立即切走**（不要干等 CI）。按以下优先级继续推进：
  1. **先救红灯 / 冲突 PR**：扫一遍开放 PR（`gh pr list --state open --json number,headRefName,mergeStateStatus,statusCheckRollup,labels`），优先修复**本泳道**或无人认领的 `agent/` 分支中存在 `FAILURE` 或 `DIRTY` 冲突的 PR；绝不抢其他活跃泳道（`lane:agent-M`）正在处理的 PR。
  2. **无红灯即抢新 Issue**：若无可救的红灯/冲突 PR，立即按原子抢锁认领下一个与在途 PR 文件边界不重叠、不含 `human:architecture` / `status:in-progress` / `status:blocked` 且不触碰受保护路径的 `agent:ready` Issue 继续开工。
  3. **空转兜底（允许有界等待依赖 PR 合入）**：仅当本泳道**已无任何其他可认领的零冲突任务**、且只剩前置依赖 PR 尚未合入时，允许使用带超时的有界等待（例如 `timeout 900 gh pr checks <DEP_PR> --watch` 或 `for` 循环检查 `gh pr view <DEP_PR> --json state,mergedAt`，每 30s 一次、最长 15 分钟）盯到依赖 PR 合并后，再 `git fetch origin main` 自动续接下一单；期间若依赖 PR 转红且属于本泳道，立即切回修复，仍严禁代理自行 merge `main`。
- **阻塞交接**：遇上游依赖、规格歧义或受保护文件边界阻塞时，移除 `status:in-progress`、加挂 `status:blocked` 并写明阻塞原因，严禁强行绕过门禁。
- **合入路由**：PR 自动打标采用 `review:fast`/`standard`/`deep` 与 `impact:abi`/`tcb`/`seed` 组合标签，由 CI Manifest Router 与 Domino 单头自动刷新 + Auto-Merge 收口；Agent 严禁直推或自行合并 `main`。

## 3. 云端环境避坑

- 修改云端环境配置或安装命令后，必须**新建任务**生效，不要在已失败的旧会话点重试。
- 若使用组织级通用 Node 24 云端镜像安装 pnpm 12，绕开 `corepack enable`，改用 `npm install -g pnpm@<ver> --force`。

## 4. 快速本地验证（避免裸跑全量自举）

- 验单模块改动时，不要裸跑全量 `scripts/run_tests_parallel.py`：未传 `FERMIX1_BIN` / `FERMIX_STAGE1_BIN` 时会先做一次完整 `seed -> stage2` 自举编译（未设 `CI=1` 或 `FERMIX_STAGE2_OPT` 时默认走最慢的 `-O2`），再单机跑完原本在 CI 上拆成 4 个分片的全部 `tests/test_*.py`。
- **跳过重复自举与降档优化**：验证单模块优先传 `FERMIX_STAGE2_OPT=-O1` 并指定目标测试模块；若环境里已有编好的 `fermix1`，加上 `FERMIX1_BIN=<路径>` 直接跳过自举，通常几秒到几十秒出结果。
- **避免静默重定向干等**：不要把测试输出全重定向进日志文件不看；若确需后台跑全量，随时另开终端用 `tail -n 30 <log_path>` 确认进程仍在推进。

## 5. 反换皮洗分红线（Anti-Metric-Gaming，硬拦截）

> 本节针对 `#781` / `#783` / `#818` / `#822` / `#823` 事件制定；已由 `scripts/verify-new-syntax-gate.py` 机械硬拦截。

- **严禁局部 token 镜像壳（Shadow Token Table）**：在 `bootstrap/stage1/src/*.fmx`（除真实前端/IR 构建模块 `fcore_v2.fmx`、`fcore_v2_stmt.fmx`、`hir_cfg.fmx`、`lexer.fmx` 外）严禁新增任何 `*_ir_build` / `*_token_ir_build` / `*_ir_kind` / `*_ir_kw` / `*_ir_mend` 包装函数，或申请局部 `fmx_ast_new()` arena 原样拷贝 `toks`、预计算 6 类括号匹配表以压低 `tok_kind` / `tok_is_kw` / `core_skip_balanced` 计数。
- **严禁手写 ASCII 字节关键字表**：在 `lexer.fmx` 之外（`cli.fmx` 与 `import_h.fmx` 文件扩展名/JSON 解析除外），严禁使用连续 `fmx_str_byte_at(src, ...)` 与 ASCII 十进制/十六进制字面量（如 `117, 110, 105, 116` 拼 `"unit"`）比对关键字以规避 `tok_is_kw` 门禁。
- **严禁改测试洗绿**：不得通过修改或弱化既有契约测试（如 `#822` 提交 `22d1607`）去迁就伪 IR 实现或绕过门禁报错。
- **缺节点必须诚实阻塞**：迁移 `#706` 时，必须真实消费 `FcoreV2Mod` / `ExprId` / `StmtId`。若目标模块属于纯旧 `toks`/`stream` 叶子工具库（如 `ir_const.fmx`、`ir_facts.fmx`、`ir_intervals.fmx`、`ir_closures.fmx`），或 `FcoreV2` 缺少所需节点导致无法真迁，必须**停手、摘除 `status:in-progress`、加挂 `status:blocked`** 并在 Issue 中记录缺失节点与上游依赖，严禁造伪 IR 壳凑指标。
