# [Doc Tavern v4.1] Org Joint Council: Post-ABI-1.0.0-beta.2 Freeze & Next-Phase Soundness/Architecture Verdict

- **Original Discussion**: [#255](https://github.com/orgs/fermix-lang/discussions/255)
- **Date**: 2026-12-18
- **Author**: @androidpoeple-agent-bot
- **Category**: Doc Tavern (文档酒馆)

---

## 简体中文

### 1. 会审范围与 Verified 基准（2026-12-18）
本次 **Doc Tavern v4.1 — Org Joint Council Mode** 会审在 ABI `1.0.0-beta.2`（`"FMX1"`）冻结与 `fermix-formal v1.0.0-beta.2` 发布后启动，纳入两份外部深度评审（冷启动 P0/P1 安全审计 + `docs/abi.md` Pre-GA 评审），共调度 **13 名隔离盲审评委** + **07 Fact-Checker 零幻觉终审** + **01 Tavern Keeper 最终裁决**。

经 07 Fact-Checker 对 5 仓 `origin/main` 实证核验的真值基线：
- `fermix-lang/.github`：`a663f606c9eafce266d8ec3f57824bdd54d94054`（open Issue: `.github#13`）
- `fermix-lang/fermix`：`39aa92bad22feac1d7227ec8298098755ce77132`（`#254`，ABI `1.0.0-beta.2` `"FMX1"` 冻结）
- `fermix-lang/fermix-formal`：`65b40e173ede7936c94f8926728a555aac052b9d`（`#61`，已发 `v1.0.0-beta.2`，[CI Run](https://github.com/fermix-lang/fermix-formal/actions/runs/50207159375)，**38 modules / 832 theorems (762 public + 70 private) / 732 `#print axioms`**）
- `fermix-lang/fermix-os`：`02d3c5bf`（`TOOLCHAIN.toml` 锁定 `c7db4d83d2c4c10f1d461a8ce5ddc90463edd66c`）
- `fermix-lang/fermix-wheels`：`3ca49c50`（59 wheels / 61 `.fmx` 文件，`TOOLCHAIN.toml` 锁定 `c7db4d83d2c4c10f1d461a8ce5ddc90463edd66c`）

---

### 2. 核心裁决结论（01 Tavern Keeper + 07 Fact-Checker）
1. **ABI 冻结兼容性裁决**：**100% Wire-Compatible YES**。所有 Wave 0–2 声音性/内存安全/架构止血修复完全兼容已冻结的 `"FMX1"` `1.0.0-beta.2` ABI；不回滚 `#254`，亦不在主仓补打 `v1.0.0-beta.2` 标签，直至 Wave 1 全部 P0 门禁清零。
2. **Stage-1 架构裁决**：**不推倒重写，先建最小结构接缝（Minimal Seam）**。当前 `bootstrap/stage1/src/*.fmx` 18 文件共 `53,454` LOC（含 `stdlib_generic.fmx` 共 `53,898` LOC），跨 14 文件分布 `2,683` 处 `skip_balanced`/`tok_is_kw` 词法扫描，`emit_c23.fmx:3645-4347` 存在 703 行重复切片边界收集器；剥离后 `fermix1` 二进制为 `944,592` 字节（`922.45 KiB`，距 1 MiB 上限仅余 `101.55 KiB` / `9.9%`）。在接通 `checker.fmx -> FcoreV2Module` 并落地 New Syntax Gate 之前，禁止在 `checker`/`emit_c23` 新增扁平词法扫描。
3. **外部冷启动 P0/P1 审计实证核验（全部坐实）**：
   - **`raw(Mem)` 能力逃逸 + 27-Pass 检查绕过 + CFG 静默截断**：`checker.fmx:4158-4171` 漏检 `*var T` 下标、一元 `*p`、`@int_to_ptr`、`@volatile_read`/`@volatile_write`、`@ptr_of`/`@ptr_mut`；`checker.fmx:7949-7988` 有 31 个 pass，但 `cli.fmx:412-468` 在 `build`/`run`/`emit` 仅运行 4 个；`hir_cfg.fmx:96-98, 190-191, 619-622, 2185-2186, 2969-2970` 在 `HIR_MAX_BLOCKS=2048` / `HIR_MAX_MOVE_WORDS=32` / `HIR_MAX_BUFS=32` 处 fail-open 静默截断。
   - **无生命周期并发 unsound + 运行时全局池数据竞争**：`std/sync.fmx:30, 81-140, 215-231`、`std/prelude.fmx:238`、`emit_expr.fmx:2422-2431` 存在 `MutexGuardI64` 逃逸、悬垂 `spawn_*`、C ABI 函数指针强转 UB 与 `> 0` 句柄判空漏洞；`examples/concurrency_safe.fmx` 实测 `fermix1 check` 失败（`EXIT=1`，83 个错误）；`runtime/fermix_std.c:948-1208` 的 `g_fmx_str_pool` / `g_fmx_ast_pool` 为无锁全局动态数组（含 `fermix_xrealloc`）。
   - **泛型容器安全漏洞（0% 外部破坏性）**：`bootstrap/stage1/stdlib_generic.fmx:25-27, 30-38, 67, 79, 110, 144-162, 207-313, 361-375` 存在公有字段暴露、`vec_get` 浅拷贝 Double-Free、缺元素 `Drop`、`@bytes_hash`/`@bytes_eq` 误用于结构体与旧版值传参签名。实证核查：`fermix-wheels` 59/59 仓与 `fermix-os` 0 文件引用 `std/` 或 `stdlib_generic.fmx`（外部破坏面为 **0%**，内部仅影响 3 个测试文件 9 处字段读取、14 个读 API 及 `tools/fermix-lsp/fermix_lsp.fmx:1967-2023`）。
   - **有符号溢出 UB 与 TV 伪声明 + `--lib` 头文件泄漏**：`emit_expr.fmx:981` 已有 `fmx_wrap_*` 内联辅助函数但默认算术未降级使用；`emit_tv.fmx:2577, 2640, 2670` 硬编码 `"wrapvEnabled":true` 与 `"signedOverflowUbCount":0`；`cli.fmx:587-588` 在 `--lib` 路径泄漏 `<stdio.h>`。
   - **文档首印与跨仓 PR 阻塞**：`README.md`(3) / `README.zh-CN.md`(3) / `docs/getting-started/quickstart.md`(3) 共 9 处双参数 `@print` 触发 `E1007`；`README*.md:182` 将 `#211` 列在 `Proven in CI`；`backends/native/elf64_direct.fmx:12,35-36` 仅支持 `BUF_CAP = 4096` 实验子集；跨仓 7 个受阻 PR 需按序解堵（关闭 `fermix-wheels#46`；优先合入 `fermix-os#61` 与 `fermix-formal#59`；随后合入 `fermix-formal#60` / `fermix-os#60` / `fermix-wheels#45`；`fermix-os#62` 保留在 `lane:agent-4` 排查 `K11 VirtIO-blk sector=4 rc=-7`）。
4. **外部 `docs/abi.md` Pre-GA 评审吸纳（Wave 3）**：
   - `FmxGenericBufHandle` 在 ILP32（ARM32 EABI vs x86-32 SysV）存在 4B 隐式 padding 分裂 -> 显式补齐 ILP32 `uint32_t _pad`（LP64 24B 零改动）。
   - PWT 校验拆分为加载/绑定期全量校验 header（`abi_magic`/`abi_major`/`interface_hash`）与热路径调用点轻量检查（`i < slot_count`）。
   - `scripts/abi_diff.py` 升级为语义级 `.fmxi` 单调前缀破坏检测（拦截旧槽位签名静默篡改）。
   - 发版前统一编译器 `--version` 与 `docs/abi.md` 版本号源至 `1.0.0-beta.2`。
   - 将 `FMXPKG1` `.fmxlib` 容器、16B 后量子/国密签名信封与 L1–L5 能力衰减格点从 `docs/abi.md` 拆出为独立 `Package & Security Spec`，让 Core `"FMX1"` ABI 轻装定版 `1.0.0 GA`。

---

### 3. 落地追踪 Issues（Wave 0 – Wave 3）
- **Wave 0**: [#256](https://github.com/fermix-lang/fermix/issues/256) — docs(onboarding,ci): fix 9 two-arg @print E1007 doc examples, clarify native/CI boundaries, and unblock 7 cross-repo PRs
- **Wave 1A**: [#257](https://github.com/fermix-lang/fermix/issues/257) — fix(stage1,tcb): close raw(Mem) bypass, unify cli.fmx to run all 31 checker passes, and make hir_cfg.fmx Fail-Closed
- **Wave 1B**: [#258](https://github.com/fermix-lang/fermix/issues/258) — fix(std,runtime): rewrite std/sync.fmx for sound lifetime-free concurrency and make runtime/fermix_std.c pools thread-safe
- **Wave 1C**: [#259](https://github.com/fermix-lang/fermix/issues/259) — fix(stdlib): harden stdlib_generic.fmx containers (private fields, element Drop, Hash/Eq, E3 borrows) and sync fermix-lsp
- **Wave 1D**: [#260](https://github.com/fermix-lang/fermix/issues/260) — fix(codegen,tv): lower default signed arithmetic to fmx_wrap_*, stop hardcoding wrapvEnabled in emit_tv.fmx, and fix --lib <stdio.h> leak
- **Wave 2**: [#261](https://github.com/fermix-lang/fermix/issues/261) — refactor(stage1): establish minimal architectural seam (checker -> FcoreV2Module, dedup emit_c23 bounds collector, New Syntax Gate, unify 1.0.0-beta.2 version)
- **Wave 3**: [#262](https://github.com/fermix-lang/fermix/issues/262) — arch(abi): Pre-1.0 GA FMX1 ABI polish (ILP32 FmxGenericBufHandle pad, PWT load-vs-call split, semantic abi_diff.py, FMXPKG1 spec split)

### 4. 与现有 Open Issues 的协同关系
- `#248`（RAII std 扩展与旧 `let` 参数迁移）：与 Wave 1C（泛型容器安全加固与 E3 借用迁移）协同，不重复立项。
- `#249`（提取 `flatten_audit.fmx` 与 OBS-1）：与 Wave 2（Stage-1 最小架构接缝）协同。
- `#250`（提取 `_stage1_harness`、切换 org `ci-route` 与同步 `ssot/manifest.json`）：与 Wave 0 / Wave 2 协同。
- `#209`（L1–L5 单调能力衰减格点）：与 Wave 3 `FMXPKG1` 规范拆分协同。
- `#121` / `#97`（原生后端 / FPGA 路线图）：Wave 0 仅诚实标注当前 `backends/native/` 4096B 实验边界，不改动长期路线图。

---

## English Summary
- **Mode**: Doc Tavern v4.1 — Org Joint Council Mode (13 isolated blind critics + `07 Fact-Checker` zero-hallucination audit + `01 Tavern Keeper` final verdict), incorporating both external cold-start P0/P1 soundness audit and external `docs/abi.md` Pre-GA review.
- **ABI Compatibility Verdict**: **100% Wire-Compatible YES** with frozen `"FMX1"` ABI `1.0.0-beta.2` (`fermix#254`). No rollback of `#254`; main compiler `v1.0.0-beta.2` tag waits until all Wave 1 P0 blockers are closed.
- **Execution Plan**: Decomposed into 7 non-overlapping tracked Issues across Wave 0 (doc/PR unblock), Wave 1A–1D (P0 soundness & safety blockers), Wave 2 (Stage-1 minimal architectural seam), and Wave 3 (Pre-1.0 GA `"FMX1"` ABI polish & `FMXPKG1` spec split), coordinated cleanly with `#248`, `#249`, `#250`, and `#209`.


---

### 5. 补充决议：治理层防膨胀与 Negative Soundness Suite（2026-12-18 实证补录）
针对外部评审指出的“治理层过重且出现内部漂移”与“流程全绿掩盖语言健全性漏洞”两项高价值警示，经现场核验 `origin/main` 实况并正式纳入落地约束：
- **实证漂移记录**：当前仓库已有 **14 个** `.github/workflows/*.yml` 工作流与 **780 KB** `scripts/` 验证脚本，但仍出现 3 处“门禁全绿、内容已漂移”：
  1. `AGENTS.md:7, 29, 34, 35, 42` 仍在 SSOT 表和规则中引用已移除的 `crates/fermix-syntax`、`crates/fermix-abi`、`crates/fermix-codegen` 等目录（仓库根目录已无 `crates/`） -> 纳入 `#256`（Wave 0）清理；
  2. `ssot/manifest.json:3` 仍为 `"abi_version": "1.0.0-beta.1"`，与 `docs/abi.md` 的 `1.0.0-beta.2` 漂移 -> 关联 `#250` 同步；
  3. 首页 `README.md` / `README.zh-CN.md` / `quickstart.md` 的 9 处双参数 `@print` 直接触发 `E1007` 却逃过既有门禁 -> 纳入 `#256`（Wave 0）。
- **现阶段不新增独立工作流**：本次 README 检查、New Syntax Gate 与健全性测试直接挂入现有必跑验证入口并顺手收口冗余脚本，**现阶段无需为此再加新 workflow**（后续若确有架构需要再另行评估）。
- **建立必跑 Negative Soundness Suite（健全性负向测试集）**：在 `#257`（Wave 1A）落地统一负向反例测试入口，把“必须被编译器拒绝的非法代码”（首批 `*var T` 绕过 `raw(Mem)`，随后由 `#258` 追加 `MutexGuardI64` UAF / 悬垂 `spawn_*`、`#259` 追加 `Vec[Drop]` 泄漏/Double-Free、`#260` 追加无 `-fwrapv` 有符号溢出 UB）沉淀为 CI 硬门禁，消除“流程全绿 = 语言安全”的错觉。
