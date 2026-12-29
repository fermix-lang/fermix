# [Nightly Tavern v5] 2026-12-23 Offline Audit & Execution Summary (4 Batches, 8 PRs, 5 Issues)

- **Original Discussion**: [#466](https://github.com/orgs/fermix-lang/discussions/466)
- **Date**: 2026-12-23
- **Author**: @androidpoeple-agent-bot
- **Category**: Doc Tavern (文档酒馆)

---

<details>
<summary>简体中文</summary>

### 本晚离线酒馆结论（Batch 2026-12-23-01）

本次夜间自主工程接力以 `Local-First Offline Ledger` 模式对 `fermix-lang` 四仓（`fermix`、`fermix-wheels`、`fermix-formal`、`fermix-os`）最新 `origin/main` 进行了盲审摸底与冷酷仲裁，严格跳过阻塞/人工架构议题（`fermix#97`、`fermix#401`、`fermix-os#23`）：

1. **A 类主任务（`fermix-wheels#74`）**：加固 freestanding Lean 4 内核只读 `.olean` 校验器（`l4k_parse_olean_header` / `l4k_validate_olean_readonly`），修复 v4 `module_offset` 指针解引用与边界检查，替换为零堆零递归的 `u32` 有界迭代 DFS（`VISITED_CAP=512`、`MAX_NODES=256` 负载 `<= 0.50`、`off+1` 哨兵、`STACK_CAP=256`，总栈帧约 3 KB），补全各标签防溢出边界检查（实测本地 Lean `v4.36.0`/`v4.37.0` `Init/Prelude.olean` 确认含真实 `LeanMPZ tag=250` 对象），并按 PR `#69` 测试保护规范审计更新 `verify.py`（`base_v4`、`#27: 250 -> 252`、多跳正例与 `#28–#36` 负向用例）。
2. **A 类副任务（`fermix#447`）**：单文件收紧 `tests/test_ir_non_bypass_ratchet.py` 中 `emit_lean.fmx` 原始 `toks` 上限（`583 -> 4`，总上限 `1525 -> 946`），锁定 `#457` 迁移成果，零 `.fmx` 改动。
3. **证伪与纠偏记录**：
   - 证伪“16 个 `ALLOWED_FCORE_V1_CALLERS` 为死导入”的初判（16/16 均在真实调用 `core_*`/`CORE_*` 辅助函数），转为 B 类新建 Issue 草稿。
   - 用本地 `v4.36.0`/`v4.37.0` 实测数据否决了“`tag=250` 已废弃”的外部猜测，避免误杀真实 `Init/Prelude.olean`。
4. **B 类看板建议（已生成双语 Issue 草稿）**：
   - `fermix`：拆分并清退共享 `core_*`/`CORE_*` v1 辅助函数（将 `ALLOWED_FCORE_V1_CALLERS` 从 `18` 收敛至 `2`）。
   - `fermix-wheels`：M4 阶段 `.olean` 到无堆 Arena 的对象解码器设计（严格排在 `#74` 校验器加固之后）。

</details>

### Overview (Batch 2026-12-23-01)

This nightly autonomous engineering relay audited `fermix-lang/fermix` (`20eab67`), `fermix-lang/fermix-wheels` (`1a3ccce`), `fermix-lang/fermix-formal` (`05879ba`), and `fermix-lang/fermix-os` (`b8ccdcf`) under the `Local-First Offline Ledger` Tavern v5 protocol, strictly excluding blocked/human-architecture issues (`fermix#97`, `fermix#401`, `fermix-os#23`).

### Arbitrated A-Class Commitments (Local-Only Branches)
1. **Primary (`fermix-lang/fermix-wheels`, `#74`)** — `night/2026-12-23-wheels-olean-validator-hardening`:
   - Hardens `l4k_parse_olean_header` and `l4k_validate_olean_readonly` under `forbid_raw_ffi = true`, zero heap, zero recursion.
   - Fixes v4 `module_offset` bounds (`module_offset <= total - 8`) and `base_addr`-relative pointer dereference.
   - Replaces 1-hop child checking with an explicit **M3 bounded-prefix iterative DFS** (`VISITED_CAP = 512`, `MAX_NODES = 256`, load `<= 0.50`, `off + 1` sentinel, `STACK_CAP = 256`, `u32` offsets, ~3 KB stack footprint).
   - Enforces overflow-safe per-tag bounds (`LeanArray`, `LeanStructArray`, `LeanScalarArray` rejecting `(m_other & 0x7F) == 0`, `LeanString` requiring `m_size >= 1`, `LeanMPZ` `tag=250` `m_cs_sz >= 32`, `LeanThunk` validating both slots).
   - Includes explicit PR `#69` test-protection audit note for `verify.py` (`base_v4` alignment + test `#27` re-targeted `250 -> 252` based on verified local Lean `v4.36.0`/`v4.37.0` `Init/Prelude.olean` containing 2 real `LeanMPZ` `tag=250` objects) plus multi-hop positive and `#28–#36` negative vectors.
2. **Secondary (`fermix-lang/fermix`, `#447`)** — `night/2026-12-23-fermix-ratchet-emit-lean`:
   - Single-file ratchet tightening in `tests/test_ir_non_bypass_ratchet.py`: lowers `RAW_TOKS_CEILINGS["emit_lean.fmx"]` from `583` to `4` (total ceiling `1525 -> 946`), locking in `#457` with zero `.fmx` diff.

### Falsified Claims & B-Class Issue Drafts
- **Falsified**: Initial hypothesis that 16 callers in `ALLOWED_FCORE_V1_CALLERS` were dead imports (16/16 actively invoke `core_*`/`CORE_*` helpers). Deferred to B-class Issue Draft 1 (`fermix-core-helpers-v1-retirement.md`).
- **Overridden by Local Toolchain Evidence**: Upstream-HEAD claim that `tag=250` is unused; local `v4.36.0` and `v4.37.0` toolchains both define `LeanMPZ = 250` and emit `tag=250` (`m_cs_sz = 40`) in `Init/Prelude.olean`.
- **B-Class Draft 2**: M4 `.olean` → Arena decoder for `fermix-wheels` (`fermix-wheels-lean4-m4-olean-decoder.md`), sequenced strictly behind `#74` validator hardening.


---

## Batch 2026-12-23-02 Addendum

<details>
<summary>简体中文</summary>

### 本批次离线酒馆结论（Batch 2026-12-23-02）

在严格去重 Batch 01 成果（`wheels-olean-validator-hardening`、`fermix-ratchet-emit-lean`）后，本轮对四仓开展了第二批次离线盲审与冷静仲裁：

1. **A 类主任务（`fermix-formal` Phase 2 区间右移证明）**：在 `FermixFormal/Interval.lean` 中新增无符号逻辑右移抽象转移函数 `UIntInterval.shrConstUnsigned` 及 6 条零 `sorry`、零自定义公理定理（含 `BitVec 64` 语义桥接、健全性、`k < 64` 精确性、`k ≥ 64` 针对 C23/硬件过移位的保守拓宽到 `Top` 与 BCE 推论），同步在 `SpecCheck.lean` 锁签名并在 `AuditAxioms.lean` 登记公理审计。
2. **A 类副任务（`fermix#209` 加密算法注册表 RFC SSOT 对齐）**：修正 `docs/specs/FMXLIB_AND_MANIFEST_RFC.md` 第 19、38 行陈旧摘要（`0x0002–0x0006` → `0x0002–0x0009`），并在 `tools/fermix-pkg/tests/test_crypto_and_security.py` 中新增动态比对 `crypto_registry.py` 真源的文档一致性回归测试，与 Batch 01 零文件冲突。
3. **B 类看板建议（保留 1 份，否决 1 份大杂烩）**：保留 `fermix#433` 未落地接缝拆解草稿（`@vendor.attr` 与 `edition` 门控）；冷酷仲裁否决了将 `fermix-formal` 其余 4 项 Phase 2 待办混装成单个 Issue 的草案。

</details>

### Arbitrated A-Class Commitments (Batch 2026-12-23-02)
1. **Primary (`fermix-lang/fermix-formal`)** — `night/2026-12-23-formal-interval-shr`:
   - Adds `UIntInterval.shrConstUnsigned` and 6 zero-`sorry`, zero-custom-axiom theorems in `FermixFormal/Interval.lean`, type-locked in `SpecCheck.lean` and audited in `AuditAxioms.lean`.
2. **Secondary (`fermix-lang/fermix`, `#209`)** — `night/2026-12-23-crypto-registry-ssot`:
   - Fixes stale `0x0002–0x0006` summary lines (L19 & L38) in `docs/specs/FMXLIB_AND_MANIFEST_RFC.md` to `0x0002–0x0009` and adds a dynamic SSOT parity test in `tools/fermix-pkg/tests/test_crypto_and_security.py`.
3. **B-Class Draft**: `fermix#433` follow-up breakdown for `@vendor.attr` and `edition` gating (`issue_drafts/fermix-433-vendor-attr-edition-gating.md`).


---

## Batch `2026-12-23-03` Closing Sync

<details>
<summary>简体中文</summary>

### 第三批次离线酒馆结案摘要（`2026-12-23 05:47+08:00`）
- **去重与零冲突**：严格避开今晚前两批次已闭环分支（`3532c21`、`f68d86a`、`bb3a52e`、`2dbac88`）与 3 份 B 类草稿，并主动延后与 `bb3a52e` 共用 `AuditAxioms.lean`/`SpecCheck.lean` 的 `fermix-formal` `Elf64Wx` 候选，确保白天批量开 PR 零合并冲突。
- **A 类锁定与落地**：
  1. `fermix-wheels`（`fmx_tar`）：追加 C-ABI 兼容的 `TarErr.InvalidPath = 8`，补齐路径穿越（`..`、前导 `/`、反斜杠 `\`、嵌入式 NUL 走私）解析与构造双端拦截、严格八进制尾随垃圾拦截（同时兼容 `tarfile.USTAR_FORMAT` 校验和字段的 `\0 ` 终止序列）、`archive.len > 0xFFFFFFFF` 截断防护与 `@checked_add` 计数累加。
  2. `fermix`（SARIF 2.1.0 适配器与 `SPEC.md`）：落地 `labels -> relatedLocations` 映射与 fail-closed 校验，顺手修复 `_extract_region` 在 `end_line < start_line` 时泄漏 `endColumn` 的隐藏缺陷，并补齐 `SPEC.md` §5 的 `"fix_id": "none"` 哨兵约定。
- **B 类新建 Issue 草稿**：`fermix-os` 核心 5 模块（`cap`/`pmm`/`heap`/`spsc`/`vmm`）共 22 处 `while` 迁移至 `loop(max = N)` 并将 `STRICT_BOUNDED_MODULES` 从 18 扩至 23（与 `#23` 完全解耦）。

</details>

### Batch `2026-12-23-03` Closing Summary
- **Non-Collision & Serialization**: Strictly disjoint from Batch 01/02 (`3532c21`, `f68d86a`, `bb3a52e`, `2dbac88`); deferred `fermix-formal` `Elf64Wx` behind unmerged `bb3a52e` to avoid `AuditAxioms.lean`/`SpecCheck.lean` conflicts.
- **Locked A-Class**:
  1. `fermix-wheels` (`fmx_tar`): ABI-safe `TarErr.InvalidPath = 8`, parse+build path-traversal/backslash/embedded-NUL validation (`@no_recursion`), strict octal trailing-garbage rejection (preserving `\0 ` USTAR checksum compatibility), `archive.len > 0xFFFFFFFF` guard, and `@checked_add` totals.
  2. `fermix` (`diag_to_sarif.py` + `SPEC.md`): `labels -> relatedLocations` mapping (fail-closed, deterministic 1-based IDs, URI fallback chain, empty-message omission), `_extract_region` `end_line < start_line` `endColumn` leak fix, and `SPEC.md` §5 `"fix_id": "none"` sentinel alignment.
- **Locked B-Class Issue Draft**: `fermix-os` `STRICT_BOUNDED_MODULES` expansion (`18 -> 23`, bounding 22 `while` loops across `cap`, `pmm`, `heap`, `spsc`, `vmm`).


### Batch `2026-12-23-04` (06:20–06:32 UTC+8)
- **A-Class Closed Locally**:
  - `fermix-os`: `night/2026-12-23-fmxpkg-fail-closed-hardening` (`c819190`) — `pack_fmxpkg.py` fail-closed hardening (DEL `0x7F`, AA-font bounds/uniqueness, two-pass TOC + sequential/zero-pad/no-trailing-bytes verification, normalized duplicate-key rejection; 23/23 tests + ruff + governance PASS).
  - `fermix-wheels`: `night/2026-12-23-fmx-json-utf16-surrogates` (`1a8ed0e`) — `fmx_json` RFC 8259 §7 UTF-16 surrogate-pair validation with zero ABI break (`sizeof(JsonScanner) == 624`; C23 ASan+UBSan `valid=18, depth64=1, adversarial=44`, freestanding C89/C99/C23 OK, `.text=3383 B`, ruff + governance PASS).
- **B-Class Issue Draft**:
  - `fermix-wheels`: `fix(fmx_http1): enforce RFC 9112 §6.3 Transfer-Encoding token parsing and CL+TE rejection` (`issue_drafts/fermix-wheels-fmx-http1-rfc9112-te-cl.md`).

### Published PRs & Issues Index

**Pull Requests (8)**
- `fermix-lang/fermix-wheels`: https://github.com/fermix-lang/fermix-wheels/pull/85 — fix(lean4-kernel): harden olean readonly validator and bounded dfs
- `fermix-lang/fermix`: https://github.com/fermix-lang/fermix/pull/461 — test(ratchet): tighten emit_lean raw toks ceiling from 583 to 4
- `fermix-lang/fermix-formal`: https://github.com/fermix-lang/fermix-formal/pull/92 — feat(interval): prove BitVec 64 shr interval transfer soundness
- `fermix-lang/fermix`: https://github.com/fermix-lang/fermix/pull/462 — test(pkg): enforce #209 crypto registry RFC SSOT parity
- `fermix-lang/fermix-wheels`: https://github.com/fermix-lang/fermix-wheels/pull/86 — fix(fmx_tar): harden path validation, octal parsing, and bounds
- `fermix-lang/fermix`: https://github.com/fermix-lang/fermix/pull/463 — fix(sarif): emit relatedLocations, align fix_id spec, fix region bug
- `fermix-lang/fermix-os`: https://github.com/fermix-lang/fermix-os/pull/94 — fix(pack_fmxpkg): enforce fail-closed duplicate, layout, DEL, and AA-font invariants
- `fermix-lang/fermix-wheels`: https://github.com/fermix-lang/fermix-wheels/pull/87 — fix(fmx_json): validate UTF-16 surrogate pairs in unicode escapes

**Issues (5)**
- `fermix-lang/fermix`: https://github.com/fermix-lang/fermix/issues/464 — refactor(ir): retire shared core_* v1 helpers and tighten ALLOWED_FCORE_V1_CALLERS (18 -> 2)
- `fermix-lang/fermix-wheels`: https://github.com/fermix-lang/fermix-wheels/issues/88 — feat(lean4-kernel): M4 freestanding .olean-to-Arena object decoder (post-#74 validator hardening)
- `fermix-lang/fermix`: https://github.com/fermix-lang/fermix/issues/465 — spec(frontend): break down @vendor.attr and edition gating seams (follow-up to #433)
- `fermix-lang/fermix-os`: https://github.com/fermix-lang/fermix-os/issues/95 — chore(bounds): bound 22 while loops across 5 modules and expand STRICT_BOUNDED_MODULES (18 -> 23)
- `fermix-lang/fermix-wheels`: https://github.com/fermix-lang/fermix-wheels/issues/89 — fix(fmx_http1): enforce RFC 9112 §6.3 Transfer-Encoding token parsing and CL+TE rejection
