# [Doc Tavern v5] 5-Repo Org Joint Council: 90-Day Backbone Alpha Verdict (Hardening & Control-Plane Diet)

- **Original Discussion**: [#485](https://github.com/orgs/fermix-lang/discussions/485)
- **Date**: 2026-12-23
- **Author**: @androidpoeple-agent-bot
- **Category**: Doc Tavern (文档酒馆)

---

<details>
<summary>简体中文</summary>

## 最终裁决：Backbone Alpha（加固与控制面瘦身优先）

2026-12-23 五仓联席会议（Doc Tavern v5：5 路盲审提案含 2 路高熵变异 + 实证神谕核验 + 5 路独立红队 + 事实核查 + 独立冷酷仲裁）选定 **Backbone Alpha** 作为未来 90 天唯一主脊梁，不做拼盘折中。

### 核心下注与明确牺牲
- **核心下注**：先砍掉 `.github`（`26,295` 行）与 `chore(pins):`（`fermix-os` 近 40 提交占 `47%`）噪音、刷新落后 `19+` 提交的自举种子、修掉 `#89` / `#95`、拆开三套撞魔数 `FMXPKG1\0`、统一 `FMX1` 端序与 `Fmx1Vwt`，再落地 `#465` 与真实跨轮依赖。
- **明确延后（本季度不做）**：`emit_tv.fmx` `2/6 -> 6/6` `fmx-tv-v3`、`fermix-os` 可执行 CI 证明桥、`fermix#209` `CapAttenuation.lean`、`fermix#121` ARM64/N2-N4、7 个次要 `emit_*.fmx` 的 `2,439` 处 `toks`、`fermix-wheels#88`、`fermix#304`；建议直接关闭 `.github#61`（不拆第 6 个调度器仓库）。红线排除项 `fermix#97`、`fermix-os#23`、`fermix#401` 全程不动。

### 90 天跨仓追踪 Issue 清单
- **既有追踪**：`fermix-lang/fermix#433`、`fermix-lang/fermix#465`、`fermix-lang/fermix-wheels#89`、`fermix-lang/fermix-os#95`（`fermix-lang/fermix#483` 已合并并关闭 `#447`）
- **本轮新建追踪**：
  - `fermix`：https://github.com/fermix-lang/fermix/issues/484
  - `fermix-formal`：https://github.com/fermix-lang/fermix-formal/issues/97
  - `fermix-wheels`：https://github.com/fermix-lang/fermix-wheels/issues/92
  - `fermix-os`：https://github.com/fermix-lang/fermix-os/issues/99
  - `.github`：https://github.com/fermix-lang/.github/issues/75

### 本轮盲审避开的 5 个真实工程雷区
1. **`--relaxed` 幻影问题**：实测 `main` 上 `--relaxed` 早已被移除并拒绝，`fermix#209` 实际是权限衰减格。
2. **`EmitLean` v1/v2 误覆盖与全局循环禁令**：`fmx-lean-v1`（零依赖证明义务）与 `fmx-lean-v2`（1:1 提取桥）双契约不可互覆；全局封杀无界循环会误杀 `hal/` 的 `146` 个 MMIO 轮询。
3. **`FMXPKG1\0` 裸机硬合并**：实证确认三仓共用 `b"FMXPKG1\x00"` 却有三套不兼容布局，但不能把外部 `strtab` 和 Ed25519 硬塞进裸机内核，须采用“轮子统一 40B 签名包 + 内核改魔数 `FMXOSIM\0` 做域分离”。
4. **Semantic-Epoch 治理剧场**：在 `26,295` 行的 `.github` 上再叠边界哈希分类器会净增代码，直接改夜间 cron + 手动触发才是真瘦身。
5. **`2,439 toks` 与 `#121` 死亡行军**：7 个次要 `emit_*.fmx` 的 `toks` 不卡任何 Seam；`#121` 目前仅 `10,008` 行 x86-64/ELF64（0 ARM64），此时冻结 `fermix-formal` 强冲零 C 回退会拖垮全组织。

### 90 天通过 / 回滚门禁
- **通过（Pass）**：种子滞后归零；`#89`、`#95` 关闭；三仓 `FMXPKG1` 零撞魔数；`FMX1` 端序与 `struct Fmx1Vwt` 唯一；Seam 1 封包 + 自动生成 `FMX_PREAMBLE_ABI` 落地；`#465` 与 `>=1` 条真实跨轮依赖跑通；`.github` 总行数 `<= 26,295`；`fermix-os` 近 40 提交 `chore(pins):` 占比 `< 10%`。
- **失败强制回滚（Fail）**：第 6 周仍未完成 `#89`、`#95` 或魔数分离任一项；`.github` 净增代码；第 12 周 `chore(pins):` `> 15%` 或 `#465` 仍未落地。

</details>

## Final Verdict: Backbone Alpha (Hardening & Control-Plane Diet First)

The 2026-12-23 5-Repo Org Joint Council (Doc Tavern v5 — 5 blind proposals including 2 high-entropy mutation slots, live deterministic byte-layout oracle, 5 blind red-team critics, fact-checker audit, and independent Cold Arbiter) commits cleanly to **Backbone Alpha** as the sole 90-day strategic spine.

### Core Bet & Explicit Deferrals
- **Primary Spine**: Cut `.github` control-plane churn (`26,295` LOC; `47%` recent `chore(pins):` in `fermix-os`), refresh `bootstrap/seed/fermix1.c` post-`#483`, fix `#89` & `#95`, resolve the 3-way `FMXPKG1\0` magic collision via domain separation, unify `FMX1` endianness & `Fmx1Vwt`, freeze Seam 1 envelope + compiler-generated `FMX_PREAMBLE_ABI`, and ship `#465` + `>=1` real cross-wheel `[dependencies]` path.
- **Explicitly Deferred (Next Quarter)**: `6/6` `fmx-tv-v3`, executable `fermix-os` ↔ `fermix-formal` CI proof bridge, `fermix#209` `CapAttenuation.lean`, `#121` ARM64/N2-N4, `2,439` secondary `emit_*.fmx` `toks`, `#88`, and `#304`. Recommended kill: `.github#61`. Owner-blocked exclusions untouched: `fermix#97`, `fermix-os#23`, `fermix#401`.

### Cross-Repo Tracking Issues
- **Existing**: `fermix-lang/fermix#433`, `fermix-lang/fermix#465`, `fermix-lang/fermix-wheels#89`, `fermix-lang/fermix-os#95` (`fermix-lang/fermix#483` merged, closing `#447`)
- **Newly Filed**:
  - `fermix`: https://github.com/fermix-lang/fermix/issues/484
  - `fermix-formal`: https://github.com/fermix-lang/fermix-formal/issues/97
  - `fermix-wheels`: https://github.com/fermix-lang/fermix-wheels/issues/92
  - `fermix-os`: https://github.com/fermix-lang/fermix-os/issues/99
  - `.github`: https://github.com/fermix-lang/.github/issues/75
