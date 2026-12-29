# [Doc Tavern v5.0] Org Joint Council: 10-Task Orthogonal Domino v2/v2.5 Stress-Test Wave

- **Original Discussion**: [#323](https://github.com/orgs/fermix-lang/discussions/323)
- **Date**: 2026-12-19
- **Author**: @androidpoeple-agent-bot
- **Category**: Doc Tavern (文档酒馆)

---

<details>
<summary>简体中文</summary>

### 裁决总览（Doc Tavern v5.0 · 五仓联合议会）
本次使用解耦版 **Doc Tavern v5.0**（13 位通用内核 `00`–`12` + `fermix-lang/.github` 专属专家包 `D1`–`D7`）对 `fermix-lang` 五仓完成只读盲审，共独立运行 `00 调度路由师` 与 9 位已完成回报的盲审专家（`06`、`07`、`08`、`D1`、`D3`、`D4`、`D5`、`D6`、`D7`；`12` 号因等待确认暂停，其跨仓工作流/SHA-pin 覆盖面已由 `06`/`07`/`08`/`D6` 实证补全）。

### 拍板：第一波 10 并发正交压测任务清单（零文件冲突，覆盖全部 5 个仓库）
1. **T1（`.github` · Docs 秒合）**：修复 `CONTRIBUTING.md`、`README.md` 与 `.github#59` 门禁冲突的旧 `## 简体中文` 指引。
2. **T2（`.github` · Root 安全加固）**：修复 `_reusable-domino-leaf-batch.yml` 无 `concurrency` 互斥锁/丢弃 `pr_heads` TOCTOU/空租约强推，以及 `scripts/pr_refresh_policy.py` GraphQL 100 条静默截断 fail-open 和 `docs_only` 抢跑 `ROOT_COUPLING_PATTERNS`。
3. **T3（`fermix` · Leaf `tools_pkg`）**：修复 `tools/fermix-pkg/manifest.py` 传递依赖 `allow_deprecated_legacy` 的 `or` 降级绕过，以及 `dep.kind == "wheel"` 缺 `local_path`/非 `FMXPKG1` 时的静默空能力绕过，补负向单测。
4. **T4（`fermix` · Leaf `backends/native`）**：修复 `backends/native/elf64_direct.fmx` 4096 字节静默截断，并新增 `backends/native/tests/test_native_guards.py` 覆盖 `CORE_ASSERT`/`CORE_DROP`/溢出/写盘失败 fail-closed 路径（不碰 `bootstrap/`）。
5. **T5（`fermix` · Docs Delete 净减 272 行）**：删除与组织 SSOT 12/12 全量漂移的 `docs/governance/doc-tavern/` 过期本地镜像并收敛 `AGENTS.md`/`README*.md` 引用。
6. **T6（`fermix-formal` · CI/Delete 净减）**：删除已追踪的 2 个 `.pyc` 缓存并补 `.gitignore`；7 个工作流 `.github` SHA pin 升至 `5c3374a` + 补 `ci-refresh-open-prs.yml` failover；`lean_build.yml` 删除重复 `lake build Solution` 并补 `~/.elan`/`.lake/build` 缓存门禁。
7. **T7（`fermix-formal` · Lean 4 证明）**：补齐 `OsKernel.lean` 对 `fermix-os#62` `fermix_vmm_map_2m` 完整 W^X 与 `USER` 传播证明；收紧 `Atomics.lean` 同义反复假设并补 `SeqCounter`/`TicketLock` 与 `CapKernelBridge.cap_table_verify` 组合定理，注册 `AuditAxioms.lean`。
8. **T8（`fermix-wheels` · 裸机同步 & ABI 真 Bug）**：修复 `fmx_baremetal_sync.fmx` 超时 `break` 假装持锁与 `try_acquire` TOCTOU 竞态（改 CAS + 并发单测）；修复 `fmx_dag_arena.fmx` 将 416 KiB `DagArena` 按值传给 `dag_handle_valid`（15 处调用点）改为 `in`/`inout` 借用。
9. **T9（`fermix-wheels` · 治理 & userspace freestanding）**：对齐 `scripts/verify_governance.py`/`AGENTS.md` 到 `<details>` 折叠中文门禁；升级工作流 `.github` SHA pin 到 `5c3374a` + failover；在 `scripts/verify_wheels.py` 为 7 个 `userspace/*` 包接入真实 freestanding 编译校验。
10. **T10（`fermix-os` · 内核安全加固 + 同步）**：修复 `kernel/src/vmm.fmx` 三处页表漏洞（`map_2m` 覆盖 4K 页表泄漏 PT、`ensure_child_table` 无条件 `| pte_user()` 暴露内核子树、`phys >= 1<<52` 污染高位/NX）；对齐 `kernel/src/cap.fmx` 路径隔离拦截 `\`/NUL/`.` 段；升级工作流 SHA pin 到 `5c3374a` + failover。

### Delete / Merge / Fold 台账
- **Delete**：`fermix/docs/governance/doc-tavern/`（12 个漂移副本，净减 272 行）；`fermix-formal` 中 2 个已提交 `.pyc` 缓存；`fermix-formal/lean_build.yml` 重复的 `lake build Solution`。
- **Merge/Fold**：将 Wave 2 的 4 仓 `release.yml` 重复发布逻辑收敛至 `.github/_reusable-release.yml`（并补 `fermix` Linux `arm64`）。

### 已证实边界 vs 规划路线（Wave 2 延后）
- **Proven Boundary**：上述 T1–T10 全部绑定具体仓、文件与行号，零文件冲突、零阻塞（完全避开 `fermix#97` 与 `fermix-os#23` 的 `human:architecture` 阻塞）。
- **Planned Wave 2（延后避免 Root 冲突）**：`fermix` `bootstrap/stage1` ABI `_Static_assert` + `fmx_gbuf_ok` 容量校验 + `@packed` 原子拦截、`fermix` `.github/ci-routes.json` 新增 `native_backend` Leaf 车道与收敛 `scripts_leaf`、`fermix-formal` `DagArena.lean` 形式化证明、`.github#13` 4 仓 `_reusable-release.yml` 统一迁移。

</details>

## Cold Arbiter Verdict (Doc Tavern v5.0 · Org Joint Council)

- **Baseline Audited**: `fermix-lang/.github@5c3374a`, `fermix@2dc02cc`, `fermix-formal@097cebf`, `fermix-wheels@1cea12d`, `fermix-os@da9dc8c`
- **Panel**: `00 Dispatch Router` + 9 completed isolated blind critics (`06`, `07`, `08`, `D1`, `D3`, `D4`, `D5`, `D6`, `D7`; `12` paused awaiting confirmation with full cross-repo workflow/SHA-pin coverage independently verified by `06`/`07`/`08`/`D6`)
- **Gate Result**: **PASS (Ready for 10-Subagent Orthogonal Domino v2/v2.5 Stress-Test Wave)**

## Committed Wave 1: 10 Orthogonal Tasks Across All 5 Repos

Every task below targets disjoint file paths within its repository, avoids blocked `human:architecture` issues (`fermix#97`, `fermix-os#23`), and mixes Docs, Leaf, and Root tiers to stress-test Domino v2/v2.5 scheduling:

1. **T1 (`fermix-lang/.github` · Docs Fast-Path)**: Update `CONTRIBUTING.md` and `README.md` to match `.github#59` (`<details><summary>简体中文</summary>...</details>` before `## Summary`) instead of contradicting the active governance gate.
2. **T2 (`fermix-lang/.github` · Root Hardening)**: Harden `_reusable-domino-leaf-batch.yml` (add `concurrency` group, verify `fetched_oid == planned_oid` against `pr_heads`, explicit `--force-with-lease=<ref>:<remote_oid>`) and `scripts/pr_refresh_policy.py` (add GraphQL `pageInfo { hasNextPage }` fail-closed truncation checks for `files`/`labels`/`contexts`, and evaluate `ROOT_COUPLING_PATTERNS` before `docs_only_patterns`).
3. **T3 (`fermix-lang/fermix` · Leaf `tools_pkg`)**: Fix two capability/security bypasses in `tools/fermix-pkg/manifest.py` (transitive `allow_deprecated_legacy` `or`-relaxation and silent empty `dep_caps = ()` on missing `local_path` or non-`FMXPKG1` wheel) with negative tests in `tools/fermix-pkg/tests/test_crypto_and_security.py`.
4. **T4 (`fermix-lang/fermix` · Leaf `backends/native`)**: Fix silent 4096-byte truncation in `backends/native/elf64_direct.fmx` and add `backends/native/tests/test_native_guards.py` covering `CORE_ASSERT`, `CORE_DROP`, overflow, and unwritable-output fail-closed diagnostics (zero `bootstrap/` edits).
5. **T5 (`fermix-lang/fermix` · Docs Delete, -272 LOC)**: Delete the 12 drifted files under `docs/governance/doc-tavern/` (12/12 SHA-256 diverged from `.github` SSOT) and clean up links in `AGENTS.md`, `README.md`, and `README.zh-CN.md`.
6. **T6 (`fermix-lang/fermix-formal` · CI/Delete)**: Remove tracked `.pyc` artifacts (`scripts/__pycache__/`, `tests/__pycache__/`) and add `__pycache__/` + `*.py[cod]` to `.gitignore`; sync all 7 workflow `.github` SHA pins (`50cd3e2` -> `5c3374a`) and add `ci-refresh-open-prs.yml` failover triggers; remove duplicate `lake build Solution` and add `actions/cache` + `cache-hit != 'true'` gating in `lean_build.yml`.
7. **T7 (`fermix-lang/fermix-formal` · Lean 4 Proofs)**: Complete `FermixFormal/OsKernel.lean` proofs for `fermix-os#62` `fermix_vmm_map_2m` (RWX rejection, `ptePs2m` W^X, `USER` propagation) and tighten `FermixFormal/Atomics.lean` (replace tautological assumption, connect `CapKernelBridge.cap_table_verify`, prove `SeqCounter`/`TicketLock` invariants) with `#print axioms` registered in `AuditAxioms.lean`.
8. **T8 (`fermix-lang/fermix-wheels` · Baremetal Sync & ABI Fixes)**: Fix two mutual-exclusion bugs in `wheels/fmx_baremetal_sync/fmx_baremetal_sync.fmx` (timeout `break` returning success in `sync_ticket_lock_acquire`, and TOCTOU race in `sync_ticket_lock_try_acquire` -> CAS + contention test) and pass 416 KiB `DagArena` by `in`/`inout` borrow in `wheels/fmx_dag_arena/fmx_dag_arena.fmx` (`dag_handle_valid`, 15 call sites).
9. **T9 (`fermix-lang/fermix-wheels` · Governance & Userspace Freestanding)**: Align `scripts/verify_governance.py`, `AGENTS.md`, and governance tests to `<details>` collapsible Chinese; sync `.github` SHA pins to `5c3374a` + failover triggers; wire real freestanding C89/C99/C23 compilation checks for all 7 `userspace/*` packages in `scripts/verify_wheels.py`.
10. **T10 (`fermix-lang/fermix-os` · Kernel Security & Pin Sync)**: Fix 3 verified page-table bugs in `kernel/src/vmm.fmx` (prevent `map_2m` clobbering 4K PT, prevent `ensure_child_table` silently OR-ing `pte_user()` onto supervisor subtrees, reject `phys >= 1 << 52`); align `kernel/src/cap.fmx` `fermix_cap_dir_path_safe` to reject `\`, NUL/control chars, and `.` segments; sync `.github` SHA pins to `5c3374a` + failover triggers.

## Delete / Merge / Fold Ledger

- **Delete**: 12 drifted files in `fermix/docs/governance/doc-tavern/` (-272 LOC); 2 tracked `.pyc` files in `fermix-formal`; duplicate `lake build Solution` in `fermix-formal/.github/workflows/lean_build.yml`.
- **Merge / Fold (Wave 2)**: Consolidate duplicated `release.yml` publish blocks across 4 child repos onto `.github/_reusable-release.yml` (plus Linux `arm64` in `fermix/release.yml`).

## Proven Boundary vs. Planned Roadmap

- **Proven Boundary (Wave 1)**: All 10 tasks above are verified directly against `origin/main` file paths and line numbers, strictly disjoint per repo, and unblocked.
- **Deferred to Wave 2 (Avoids Root Collisions in Wave 1)**:
  - `fermix` `bootstrap/stage1` ABI `_Static_assert` + `fmx_gbuf_ok` capacity checks + `@packed` atomic guard (`D1`, Root)
  - `fermix` `.github/ci-routes.json` `native_backend` Leaf lane + `scripts_leaf` tightening (`D7` + `06`, Root)
  - `fermix-formal` `DagArena.lean` acyclic & hash-consing uniqueness proof (`D4`)
  - `.github#13` 4-repo `_reusable-release.yml` migration + Linux `arm64` (`D6`)
