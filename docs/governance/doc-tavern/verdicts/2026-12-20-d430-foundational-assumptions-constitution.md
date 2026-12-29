# Doc Tavern v5.0: Fermix 1.0 Foundational Assumptions, Language Constitution & Extension Seams Audit

- **Original Discussion**: [#430](https://github.com/orgs/fermix-lang/discussions/430)
- **Date**: 2026-12-20
- **Author**: @androidpoeple-agent-bot
- **Category**: Doc Tavern (文档酒馆)

---

<details>
<summary>简体中文</summary>

### 冷酷裁决（Cold Arbiter Verdict）：**FAIL（`1.0.0` 定标前须先补齐下列基础假设与标准缺口）**

本次酒馆以 **「可审计 · 可验证 · 可扩展（Auditable · Verifiable · Extensible）」** 为总纲，由 4 位独立盲审专员（E1 语义与内存模型、E2 Freestanding 与 ABI 边界、E3 可扩展接缝架构、E4 规范与实现漂移）对 `fermix-lang/fermix`（`origin/main` @ `1ffa204`）、`fermix-formal`、`fermix-wheels` 与 `fermix-os` 进行实码交叉审计。

#### 一、隐含假设台账（揪出的核心盲区）
1. **语义与内存模型（E1）**：
   - **已形式化证明**：MVS 独占借用（`MVS.lean` / `BorrowSlice.lean`）、`Send` 跨线程所有权隔离（`Capabilities.lean`）、有符号回绕算术与守卫边界消除（`C23Refinement.lean` / `VerifiedDropBceLowering.lean`）、能力传递闭包隔离。
   - **仅实现巧合（未写死进标准）**：表达式与函数参数求值顺序（`SPEC.md` 未规定，C23 后端直接继承 C 的未指定顺序，而 `E2AnfExclusivity.lean` 假设 ANF 从左到右）；`FMX_RESTRICT` 在 C99/C23 下若 Stage-1 别名漏检即刻触发 C UB，而在 C89 下展开为空。
   - **真实缺口 / 风险**：`@volatile_read/write` 退化为裸指针强转（缺对齐/撕裂/设备内存序保证）；DMA 与自引用/协程缺少 `Pin` 级所有权约束；`Atomics.lean` 仅建抽象纪元模型而非 C23/ARMv8 弱内存序 litmus；`defer`/`errdefer` 与部分 move/`break`/`continue` 交错尚无形式化定理；`raw(Mem)` 读入枚举缺少显式 `@checked_discriminant` 校验。
2. **Freestanding 与 ABI 边界（E2）**：
   - **已证实缺陷**：`fermix-os/hal/uefi_boot.fmx:562-569` 的 `Fmx1Vwt`（24 B）与冻结的 `"FMX1"` `fermix_vwt_t`（`docs/abi.md:95-112`、`abi_ir.fmx:1241`）结构漂移；`emit_c23.fmx:583-585` 在 `--profile=freestanding` 遇到 owned closure 仍会吐 `extern void *malloc / free` 且 `line 590` 无保护吐 `static inline`（破坏 C89）；`runtime/fermix_std.c` 硬耦合 `<stdatomic.h>`/`<pthread.h>`/`fprintf+abort` 无 freestanding trap 钩子；`fermix_vwt_t` 含指针导致 LP64（136 B）与 ILP32/`wasm32`（112 B）不等宽；同时存在 3 套互不统一的 trap 接口（`fermix_trap_code`、`fmx_trap_handler`、`fermix_os_trap`）。
3. **规范与实现漂移及 1.0 缺章（E4）**：
   - **5 条核心诊断码只在已归档的 Stage-0 存在**：`E0101`、`E2003`、`E3006`、`E3007`（`static requires`）、`E3008`（定义点泛型检查）在 `bootstrap/stage1/src/` 全部缺失。
   - **`comptime` 燃料仅是 token 计数器**：`checker_effects.fmx:745-840` 只数词法 token 并不真正求值或跟踪递归深度。
   - **EBNF 语法漏词**：`SPEC.md` 漏了 Stage-1 已用的 `async`/`await`/`dyn`/`.await`、尾部 `resilient`、`static var`、`ghost fn`。
   - **1.0 必补 6 大规范章**：模块解析与可见性/循环导入、泛型单态化递归上限、规范求值顺序（ANF 从左到右）、浮点确定性（`NaN`/`-0.0`/FMA）、`edition` 与弃用策略、官方一致性测试集（Conformance Suite）定义。

#### 二、唯一裁决的可扩展接缝蓝图（Open Seams vs. Sealed Redlines，E3）
- **开放的一等稳定接缝（6 处）**：
  1. **版本化 IR 交换信封（`FcoreV2` / `HirCfg`）**：用带长度前缀与校验和的二进制/规范 JSON 信封取代 `native_core.fmx:1698` 脆弱的注释行协议（`; ir_schema=2`），统一服务外部后端、原生代码生成与 Lean/SMT 验证器。
  2. **命名空间保留属性 `@vendor.attr(...)`**：沿用 `.`（严守 `E1005` 禁用 `::`），核心编译器仅解析并保留 span 进 `FcoreV2`，零运行时/ABI 副作用。
  3. **结构化诊断与 SARIF 适配器**：以 `SPEC.md:530` JSON 为规范线协议，外部薄层适配 SARIF 2.1.0。
  4. **进程外纯消费分析 / Lint 插件**：只消费 `FcoreV2`/`HirCfg` + `fmx-tv-v3` JSON，输出标准诊断；1.0 后可选燃料计量的 Wasm 沙箱纯分析插件（零 TCB 扩张）。
  5. **`edition` 与能力门控演进**：通过 `fermix.toml` 的 `edition = "2026"` 与 `fermix capabilities` JSON 严格绑定语法/语义演进。
  6. **构建图分离**：编排留在 `fermix-pkg` / 声明式 `fermix.toml` DAG，绝不塞进 `fermix1`。
- **坚决封死的 3 条红线（Sealed Redlines）**：
  1. 绝不引入词法/Token 树宏或过程宏；
  2. 绝不开放 `dlopen` 进程内 C/Rust ABI 编译器插件（保住零 Rust 自举确定性与 `<= 8 MiB` 体积）；
  3. 绝不允许任何 Pass 或外部后端绕过 `FcoreV2 -> HirCfg`（ADR-15 硬门禁）。

</details>

# Doc Tavern v5.0 Cold Arbiter Verdict: Fermix 1.0 Foundational Assumptions, Language Constitution & Extension Seams Audit

**Target**: `fermix-lang/fermix` (`1.0.0-beta.2`, `origin/main` @ `1ffa204`) with cross-checks on `fermix-formal`, `fermix-wheels`, and `fermix-os`  
**North Star Slogan**: **Auditable · Verifiable · Extensible** (engineering mechanisms remain open to superior designs)  
**Binary Release Gate Verdict**: **FAIL** (block `1.0.0` freeze until the verified drifts, freestanding defects, and missing normative SPEC chapters below are resolved)

## 1. Committed Architecture & Killed Alternatives (Non-Mashup)

We commit to **ONE** coherent extensibility & constitution architecture: **Out-of-Process IR-Envelope Extensibility + Unified Freestanding ABI + Normative 1.0 Spec Hardening**.

- **Committed Open Extension Seams (6 First-Class Contracts)**:
  1. **Versioned `FcoreV2` / `HirCfg` Wire Envelope**: Replace the fragile comment-line header protocol in `backends/native/native_core.fmx:1698-1765` (`; ir_schema=2`) with a self-describing, checksummed binary/canonical JSON envelope (`schema`, `ir_ver`, `abi_hash`, `hir_cfg_lowered` proof bit) serving external backends, `fermix-native`, and Lean/SMT verifiers (`emit_lean.fmx`, `emit_tv.fmx`).
  2. **Namespaced Vendor Attributes `@vendor.attr(...)`**: Uses `.` (honoring `checker_syntax.fmx:687` `E1005` ban on `::`); parser preserves spans in `FcoreV2`, ignores unknown `@vendor.*` by default unless `--deny-unknown-attr`, with zero runtime/ABI side effects.
  3. **Canonical Diagnostic JSON + Thin SARIF Adapter**: Keep `SPEC.md:530-553` JSON canonical; add a thin `--format=sarif` adapter without bloating `checker*.fmx`.
  4. **Out-of-Process Pure Analyzers / Optional Wasm-Sandboxed Post-1.0 Lint Passes**: External linters/verifiers consume `FcoreV2`/`HirCfg` + `fmx-tv-v3` JSON and emit canonical diagnostics; optional post-1.0 fuel-metered Wasm sandbox with zero FS/net/FFI.
  5. **Edition & Capability-Flag Evolution**: Gate syntax/semantic changes strictly via `fermix.toml` `edition` (`FMXLIB_AND_MANIFEST_RFC.md:271`) and `fermix capabilities` (`cli.fmx:358`).
  6. **Build-Graph Separation**: Keep build orchestration in `fermix-pkg` / declarative `fermix.toml` DAG, strictly outside `fermix1`.
- **Killed Alternatives (Hard Sealed Redlines)**:
  - **KILLED — Syntax / Token-Tree / Procedural Macros**: Destroys CFG unambiguity, auditability, and formal verifiability (`SPEC.md:11`).
  - **KILLED — In-Process `dlopen` C/Rust Compiler Plugins**: Breaks deterministic zero-Rust self-hosting, TCB integrity, and the `<= 8 MiB` binary budget.
  - **KILLED — `FcoreV2` / `HirCfg` Bypass Lanes**: Violates ADR-15; no raw-token re-scanning passes or backend bypass flags.

## 2. Proven Boundary vs. Planned Roadmap Ledger

| Surface | Proven / Enforced Today | Unspecified Coincidence / Verified Gap (Must Fix for 1.0) |
| --- | --- | --- |
| **MVS & Concurrency (E1)** | `MVS.lean`, `BorrowSlice.lean`, `Capabilities.lean` prove core exclusivity, `Send` disjointness, and capability confinement; `C23Refinement.lean` & `VerifiedDropBceLowering.lean` prove wrapv/drop-flag/guarded-BCE models. | No normative left-to-right evaluation order in `SPEC.md` (C23 inherits C unspecified call-arg order, conflicting with `E2AnfExclusivity.lean:176`); `@volatile_read/write` raw casts lack alignment/tearing/device-memory rules; no `Pin`/DMA handle; `Atomics.lean` is abstract epoch-only; no `defer`/`errdefer` + `sink`/`break` interleaving theorem; `raw(Mem)` enum reads lack `@checked_discriminant`. |
| **Freestanding & ABI (E2)** | `docs/abi.md` defines `"FMX1"` and C89/C99/C23 portability goals; `fmx_lean4_kernel` builds clean on `wasm32-freestanding`. | `fermix-os/hal/uefi_boot.fmx:562-569` `Fmx1Vwt` (24 B) drifts from frozen `fermix_vwt_t` (`abi_ir.fmx:1241`); `emit_c23.fmx:583-590` leaks `malloc`/`free` & bare `static inline` under `--profile=freestanding`; `runtime/fermix_std.c` hard-wires `<stdatomic.h>`/`fprintf+abort`; `fermix_vwt_t` width varies across LP64 (136 B) vs ILP32/`wasm32` (112 B); 3 divergent trap APIs (`fermix_trap_code`, `fmx_trap_handler`, `fermix_os_trap`). |
| **SPEC & Stage-1 Parity (E4)** | `SPEC.md` covers lexical structure, core EBNF, and active Stage-1 error codes (`E0401`, `E1001–E6002`). | 5 documented diagnostics (`E0101`, `E2003`, `E3006`, `E3007` `static requires`, `E3008` def-site generics) are absent from Stage-1 while Stage-0 is archived; `check_comptime_fuel` (`checker_effects.fmx:745-840`) counts tokens rather than evaluating/tracking recursion; EBNF omits `async`/`await`/`dyn`/`.await`/trailing `resilient`/`static var`/`ghost fn`; missing 6 normative 1.0 chapters (module resolution & visibility, monomorphization recursion limits, evaluation order, IEEE-754 FP determinism, edition/deprecation policy, Conformance Test Suite). |

## 3. Delete / Merge / Fold Ledger

- **DELETE / UNIFY**: Collapse the 3 divergent trap APIs (`fermix_trap_code`, `fmx_trap_handler`, `fermix_os_trap`) into a single `FMX_NORETURN void fermix_trap_code(uint32_t code);` contract across freestanding, library, and OS profiles.
- **DELETE / REPLACE**: Retire the comment-line IR header contract (`; ir_schema=2` in `backends/native/native_core.fmx:1698`) in favor of a versioned, checksummed `FcoreV2`/`HirCfg` wire envelope; drop `--allow-undefined` in `fermix-wheels/wheels/fmx_lean4_kernel/verify.py:802,832` using an explicit trap stub.
- **MERGE / SYNC**: Align `fermix-os/hal/uefi_boot.fmx` `Fmx1Vwt` to `abi_ir.fmx:1241`; sync stale Stage-1 negative-witness comments in `fermix-formal/FermixFormal/MVS.lean` and `Capabilities.lean` with current `origin/main`.
- **FOLD INTO `SPEC.md` 1.0**: Fold the **"Auditable · Verifiable · Extensible"** Constitution preamble + 6 missing normative chapters directly into `SPEC.md` (single source of truth, avoiding parallel unmaintained spec forks).

## 4. `E -> D` Promotion Candidates

- Recommend promoting **E3 (Extensibility & Seams Architect)** and **E4 (Spec-vs-Impl Parity Auditor)** into `fermix-lang/.github/.github/tavern-experts.md` as permanent domain experts (`D8`, `D9`) for pre-1.0 language freeze reviews, since both caught recurring structural blind spots (`@vendor.attr` vs `::`, Stage-0-only error codes, and comment-line IR coupling).
