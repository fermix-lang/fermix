# [Doc Tavern v5] Full-Repo Tech-Debt & Red-Team Audit Verdict (Freeze Monoliths + 4-PR Surgical Queue)

- **Original Discussion**: [#661](https://github.com/orgs/fermix-lang/discussions/661)
- **Date**: 2026-12-25
- **Author**: @androidpoeple-agent-bot
- **Category**: Doc Tavern (文档酒馆)

---

<details>
<summary>简体中文</summary>

## 裁决摘要（基于 `origin/main` `c6776fa`）
本轮 10 槽位全仓技术债与红队盲审（覆盖 181 个 `.fmx` 文件 123,428 行代码与 18 个 `scripts/` 脚本 14,525 行）由独立冷静仲裁官终审拍板：**采用「冻结大单体 + 精准防 Bug 手术」路线（5/5 审计门全过）**，否决按文件行数硬拆大单体与强行合并门禁脚本的伪重构。

### 关键实证纠偏
1. **大单体不是高息债**：`emit_c23_stmt.fmx`（6,619 行）与 `native_core.fmx`（5,804 行，消费序列化 `FMX-ENV-V1` IR 而非重扫源码）均不应硬拆；`coff64_direct.fmx` 的静态 `.text`/`.xdata`/`.pdata` 分区与 `native_core.fmx` 中 `CORE_DROP[defer]`（`has_error=2`）/ `CORE_ASSERT`（`has_error=1`）独立 fail-closed 报错码必须保留。
2. **真正的高息盲区在 `abi_ir.fmx` 与 7 个未锁下游文件**：`verify-new-syntax-gate.py` 漏锁 `abi_ir.fmx`（近 200 次提交修复率 50%）、`flatten_audit.fmx`、`ir_intervals.fmx`、`ir_facts.fmx`、`ir_closures.fmx`、`ir_const.fmx`、`lowering.fmx`（共 1,268 处 `tok_kind`）；`abi_ir.fmx` 既未纳入 `test_ir_non_bypass_ratchet.py`，又在 `L1239-1273` 存在 `fmx_file_read` + `lex_source` 非封闭磁盘重读隐患。
3. **拦下两处二阶陷阱**：严禁将合法 IR 构建器 `fcore_v2.fmx` 纳入下游 token 扫描棘轮；严禁将 `lowering.fmx` 合并进 `ir_const.fmx`（会经 `emit_expr.fmx` 引发循环依赖）。
4. **门禁脚本均为活跃项**：`verify-abi-v1-rc.py`、`verify-translation-validation.py`（`fmx-tv-v1`）与 `run_native_tests_parallel.py` 均在 `ci.yml` 中活跃运行，不可误删；其中 `verify-abi-v1-rc.py` 更名为 `verify-abi-v1.py` 并同步 `1.0.0-beta.2` 文案。

### 原子 PR 优先级队列
- **P0**：补齐 7 个下游文件至 `verify-new-syntax-gate.py`（排除 `fcore_v2.fmx`、`cli.fmx`），将 `abi_ir.fmx` 纳入 `test_ir_non_bypass_ratchet.py`，新增 `unittest` 锁死 `coff64_direct.fmx` 与 `fermix_native.fmx` 的 5 项 `MAX_*` 常量一致。
- **P1**：在 `ctx` 透传入口 `module_name`，随后删除 `abi_ir.fmx:1239-1273` 的非封闭磁盘重读与重词法回退。
- **P2**：新增约 150 行纯 `unittest` 的 C23-vs-Native 与 ABI 差分回归语料。
- **P3**：将 `scripts/verify-abi-v1-rc.py` 重命名为 `scripts/verify-abi-v1.py` 并同步 `ci.yml` 及 `1.0.0-beta.2` 文案（本轮同步开 PR 落地）。

</details>

## Verdict Summary (Baseline: `origin/main` `c6776fa`)
A 10-slot blind red-team and repo-wide technical debt audit covering 181 `.fmx` files (123,428 LOC) and 18 `scripts/*.py` files (14,525 LOC) concluded with an independent Cold Arbiter verdict committing to **Minimal-Churn Failure-Mode Economics ("Freeze Monoliths + Surgical Bug-Prevention")**, passing 5/5 binary rubric gates and rejecting vanity LOC-splitting and script-merging refactors.

### Four Empirical Premise & Red-Team Corrections
1. **Large cohesive files are NOT high-interest debt**: `emit_c23_stmt.fmx` (6,619 LOC) and `native_core.fmx` (5,804 LOC, which parses serialized `FMX-ENV-V1` IR rather than raw `.fmx` source) must remain **FROZEN**. Splitting `native_core.fmx` or rewriting `coff64_direct.fmx`'s static `.text`/`.xdata`/`.pdata` `c.code_buf` layout risks bootstrap churn and weakens distinct fail-closed rejection codes (`has_error = 2` for `CORE_DROP[defer]` vs `1` for `CORE_ASSERT`).
2. **Real high-interest blind spot — `abi_ir.fmx` & 7 ungated downstream files**: `scripts/verify-new-syntax-gate.py` leaves 7 downstream files ungated (`abi_ir.fmx` with a 50% fix ratio over the last 200 commits, `flatten_audit.fmx`, `ir_intervals.fmx`, `ir_facts.fmx`, `ir_closures.fmx`, `ir_const.fmx`, `lowering.fmx` — 1,268 `tok_kind` calls combined). `abi_ir.fmx` is also absent from `tests/test_ir_non_bypass_ratchet.py` and contains a non-hermetic/TOCTOU disk re-read (`fmx_file_read` + `lex_source` at `L1239-1273`) when `mod_pos < 0`.
3. **Two second-order traps blocked**: Never place legitimate IR builder `fcore_v2.fmx` into the downstream token-scan ratchet (reflexive self-sabotage), and never merge `lowering.fmx` into `ir_const.fmx` (layering inversion / circular import via `emit_expr.fmx`).
4. **Legacy-named gates are active**: `verify-abi-v1-rc.py`, `verify-translation-validation.py` (`fmx-tv-v1`), and `run_native_tests_parallel.py` are all actively invoked by `.github/workflows/ci.yml`. `verify-abi-v1-rc.py` is renamed to `verify-abi-v1.py` with stale `1.0.0-beta.1` text synced to `1.0.0-beta.2` without touching golden snapshots.

### Subsystem Boundaries
- **FREEZE**: `emit_c23_stmt.fmx`, `cli.fmx`, `native_core.fmx`, `coff64_direct.fmx` static slices & `fermix_native.fmx` structure, `lowering.fmx`, `fcore_v2.fmx`, `verify-translation-validation.py`, `run_native_tests_parallel.py`, `trae_hook_guard.py`.
- **REFACTOR**: Lock the 7 ungated downstream files in `verify-new-syntax-gate.py` (excluding `fcore_v2.fmx` and `cli.fmx`), add `abi_ir.fmx` to `test_ir_non_bypass_ratchet.py`, add a `unittest` drift check for the 5 duplicated `MAX_*` caps across `coff64_direct.fmx` and `fermix_native.fmx`, and thread `module_name` through `ctx`.
- **DELETE**: Remove `abi_ir.fmx:1239-1273` (`fmx_file_read` + `lex_source`) only after `ctx` carries `module_name`.
- **MERGE**: None (all cross-module / cross-script merges rejected).

### Ranked Atomic PR Queue
1. **P0 — Close Downstream Ratchet & `MAX_*` Drift Guard**: Add the 7 ungated downstream files to `verify-new-syntax-gate.py`, add `abi_ir.fmx` to `test_ir_non_bypass_ratchet.py`, and add a `unittest` asserting parity across the 5 `MAX_*` constants in `coff64_direct.fmx` and `fermix_native.fmx`.
2. **P1 — Eliminate Non-Hermetic Disk Re-Read in `abi_ir.fmx`**: Thread `module_name` through `ctx`, delete `abi_ir.fmx:1239-1273`, and verify `verify-bootstrap.py --decoupled` + TV + ABI gates.
3. **P2 — Differential C23-vs-Native & ABI Regression Corpus**: Add ~150 LOC of pure `unittest` coverage (0 `pytest`) for shift/bitwise args, short-circuit bools, variadic `extern "C"`, and transitive unexported-type pruning.
4. **P3 — Rename `verify-abi-v1-rc.py` to `verify-abi-v1.py` & Sync CI/Docs**: Executed immediately alongside this closing sync.
