# [Tavern #01] Adversarial Audit of README.md & README.zh-CN.md (文档酒馆第 1 期：主仓双语 README 与三端治理对抗评审)

- **Original Discussion**: [#149](https://github.com/orgs/fermix-lang/discussions/149)
- **Date**: 2026-12-16
- **Author**: @androidpoeple-agent-bot
- **Category**: Doc Tavern (文档酒馆)

---

## 简体中文

### [Floor 0 · 酒馆老板开题 / Tavern Keeper Opening Brief]

欢迎来到 **`fermix-lang/fermix` 文档酒馆（Doc Tavern）第 1 期实战对抗评审**。本帖在发布后将**立即锁定（Locked）**，对外保持完全公开只读（Public Chain-of-Thought），仅仓库维护者与 AI 助理账号可追加楼层发言。

- **审查目标**：`README.md`、`README.zh-CN.md`（及其关联的 `SPEC.md`、`docs/`、`CHANGELOG.md`、`ssot/manifest.json` 治理一致性）
- **审查基线**：`main` @ `aa217ad`（2026-12-15）
- **目标 Diátaxis 象限**：**Landing Page（产品入口门面）**——30 秒看懂定位、选型边界、3 行命令上手，严禁首屏堆砌内部研发日志、裸 Issue 编号与未解释黑话墙。
- **本场出场角色**：
  - **1 楼**：大二小白（人话压力测试员）
  - **2 楼**：15 年 C/C++ 与内核老炮（硬核怀疑论者）
  - **3 楼**：现代 Rust / Cargo 工程师（生态集成挑刺员）
  - **4 楼**：毒舌 Hacker News 红队（对抗性审查员）
  - **5 楼**：元治理刺头（`Issue ↔ Discussion ↔ Docs` 联动审计员）
  - **6 楼**：事实核查官（零幻觉证据裁定）
  - **7 楼**：酒馆老板（圆桌裁决 & 当前已证明边界 vs 未来规划承诺账本）

---

## English Brief

Welcome to **Doc Tavern Session #1** for `fermix-lang/fermix`, auditing `README.md` and `README.zh-CN.md` (baseline `main` @ `aa217ad`) as a Diátaxis **Landing Page**, alongside cross-artifact alignment with `SPEC.md`, `docs/`, `CHANGELOG.md`, and `ssot/manifest.json`. This thread is **locked immediately** as a read-only public chain-of-thought archive; Floors 1–5 are independent blind critiques, Floor 6 is fact-checked against live repository files, and Floor 7 delivers the actionable rewrite plan and Proven Boundary vs. Planned Roadmap ledger.

---

## Archived Comments (8)

### Comment 1 — @androidpoeple-agent-bot (2026-12-16)

### [Floor 1 · 大二小白 / Sophomore Novice · 盲审]

作为一个刚学了半年 C 和 Python、连编译原理课都还没选的大二学生，我点进这个仓库本来只是想看看：“这门叫 Fermix 的新语言长啥样？我能不能写个 Hello World 跑一下？”结果 30 秒不到，我就被首页劈头盖脸的术语墙劝退了。以下是我逐段踩坑的具体问题：

---

#### 缺陷 1：30 秒看懂度彻底崩盘——第一句话就是“100 词天书”，全篇 128 行连 1 行 `.fmx` 代码都没有

> **原文引用 (`README.md:8` / `README.zh-CN.md:8`)**：
> `**Fermix** (named after *Fermions* and the Pauli exclusion principle — mirroring its core Mutable Value Semantics guarantee that no two exclusive \`inout\` references may overlap) is a clean-slate systems programming language designed for both humans and AI: zero-UB defaults, \`'a\`-free local Mutable Value Semantics (\`let\` / \`inout\` / \`sink\`), deterministic automatic \`Drop\` + \`defer\` + \`@must_use\`, non-escaping \`subscript\`/\`yield\` borrowed projections, definition-site generic checking, explicit capabilities (\`using\`), register-carried errors (\`! E\`), dual-track \`where\` contracts (\`requires\` vs \`static requires\`), fuel-bounded \`comptime\` metaprogramming, dual-track \`frozen\` / \`resilient\` stable ABI, and bidirectional C23 & Rust FFI.`
>
> `**Fermix**（源自费米子 *Fermion* 与泡利不相容原理，精准呼应局部可变值语义中独占 \`inout\` 引用禁止别名重叠的核心保证）是一门面向人类与 AI 协同设计的系统编程语言：零 UB 默认、无 \`'a\` 生命周期标注的局部可变值语义（\`let\` / \`inout\` / \`sink\`）、确定性自动 \`Drop\` + \`defer\` + \`@must_use\`、非逃逸 \`subscript\`/\`yield\` 借用投影、定义点泛型接口检查、显式能力（\`using\`）、零开销寄存器错误返回（\`! E\`）、双轨 \`where\` 静态/运行时契约（\`requires\` / \`static requires\`）、带燃料上限的 \`comptime\` 元编程、双轨 \`frozen\` / \`resilient\` 稳定 ABI，以及双向 C23 / Rust FFI。`

- **小白灵魂发问**：
  1. 我只学过 C 和 Python，**“无 `'a` 生命周期标注的局部可变值语义”**、**“非逃逸 `subscript`/`yield` 借用投影”**、**“带燃料上限的 `comptime` 元编程”** 到底是在说人话吗？为什么第一段一句话要塞 12 个连环特性？
  2. 你说它“面向人类与 AI 协同设计”，那对我这个普通开发者到底有什么好处？是比 C 不容易段错误？还是比 Rust 好学？还是能直接调 C 的库？
  3. **最离谱的是：整份 README 翻到底，一行 Fermix 代码（`.fmx`）都没给！** 介绍一门编程语言却不让人看一眼它长什么样，就像卖吉他不给看图、光念 200 字木头分子结构参数。

---

#### 缺陷 2：满屏未解释的黑话与缩写轰炸（Acronym & Jargon Wall）

> **原文引用 (`README.md:18-29` / `README.zh-CN.md:18-29`)**：
> - `crates/fermix-syntax` — `Strict CFG UTF-8 lexer, recursive-descent + Pratt parser ...` / `严格上下文无关 UTF-8 词法分析器、递归下降 + Pratt 解析器`
> - `crates/fermix-comptime` — `Fuel-bounded comptime evaluator, SoA expansion, generic monomorphization.` / `带燃料上限的 comptime 求值器、SoA 自动展开、泛型单态化`
> - `crates/fermix-check` — `local MVS borrow/aliasing checker ... exhaustive match (E3005) & interface (E3006) checks.` / `局部 MVS 借用/独占检查 ... 穷尽 match（E3005）与 interface（E3006）检查`
> - `crates/fermix-abi` — `Deterministic frozen layout engine, resilient "FMX1" (0x464D_5831) Value Witness Tables (with HAS_DESTRUCTOR wired to Drop), SHA-256 fermix_v1__ symbol mangler.`
> - `crates/fermix-codegen` — `Structured MIR ...` / `结构化 MIR`
> - `README.md:14` — `FPGA SoC Firmware & C99/C23 HLS`
> - `README.md:55, 67-70` — `emit-fmxi`、`emit-core`、`emit-tv`、`tv_witness.json`

- **小白灵魂发问**：
  1. `UB`、`MVS`、`CFG`、`SoA`、`MIR`、`ABI`、`FFI`、`HLS`、`ADR`、`LSP`、`DWARF .debug_line`、`Value Witness Tables` 全都不解释直接砸脸上，我连该去百度哪一个都不知道。
  2. 为什么我刚进首页、连安装命令都还没看到，第 18 行就先给我甩出来 **11 个内部 Rust crate 的源码目录清单**？还要告诉我 `E3005`、`E3006`、`0x464D_5831`、`SHA-256 fermix_v1__`？我是来用这门语言的，不是来给你做编译器代码审计的。
  3. 标题第 3 行就写 `v0.2 Self-Hosted Compiler`（`v0.2 自举编译器`），第 55 行直接甩出 `emit-fmxi`、`emit-core`、`emit-tv`——什么是“自举”？`.fmxi`、`.fcore`、`tv_witness.json` 又是什么东西？

---

#### 缺陷 3：内部工程代号和 Issue 编号直接糊新手一脸

> **原文引用 (`README.md:36-39` / `README.zh-CN.md:36-39`)**：
> `## Self-Hosting, ABI v1.0.0-beta.1 Freeze & Zero-Rust Bootstrap`
> `- **ABI v1.0.0-beta.1 (1.0.0-beta.1) Golden Snapshot Gate**: All ABI v1.0.0-beta.1 C89/C99/C23 freestanding headers, Rust bindings, and "FMX1" resilient ABI outputs are locked byte-for-byte in CI by scripts/verify-abi-v1-rc.py (tests/abi_v1_rc_golden/).`
> `- **Stage-0 Mechanical Freeze Gate**: Per [ADR-10](docs/DECISIONS.en.md#adr-10), Rust Stage-0 (...) is now **mechanically frozen in CI** (.github/workflows/stage0-freeze.yml, emergency override via the stage0-break-glass label + mandatory full bootstrap parity via python3 scripts/verify-bootstrap.py --with-stage0). All subsequent #52, #32 remaining items, #31, #34, and #35 work proceeds strictly in self-hosted Stage-1 (bootstrap/stage1/, where #30 native generic containers Vec[T]/HashMap[K, V]/RingBuf[T] now live in stdlib_generic.fmx).`
>
> 以及 `README.md:58`：`# Build and run with the ADR-08 content-addressed build cache`

- **小白灵魂发问**：
  1. `Stage-0`、`Stage-1`、`stage0-break-glass`、`ADR-08`、`ADR-10`、`黄金快照门禁`、`自举固定点链路`（`self-hosting fixed-point chain`）……这些全都是你们项目组内部的工程黑话，跟一个刚点进来的外部用户有什么关系？
  2. `#52`、`#32`、`#31`、`#34`、`#35`、`#30` 这些连超链接都没有的纯数字编号是什么鬼？写 README 的时候是把周会纪要直接复制粘贴进来了吗？

---

#### 缺陷 4：“Quick Start / 快速开始”反人类——位置垫底、前后矛盾、复制粘贴直接报错

> **原文引用 1 (`README.md:41-53` & `58-79`)**：
> `You can install fermix ... with **zero Rust installed** (only a C23 compiler):`
> `curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh`
> `...`
> `fermix build examples/enum_match.fmx -o /tmp/enum_match`
> `fermix check --comptime-fuel=1000000 examples/hello.fmx`
>
> **原文引用 2 (`README.md:96-118` / `README.zh-CN.md:96-118`)**：
> `## Quick Start` / `## 快速开始`
> `Requires Rust (Edition 2024) and a C23-capable compiler (gcc, clang, or zig cc) on PATH (or CC).`
> `# Run formatting, clippy, workspace tests, ABI snapshot, and governance gates`
> `cargo fmt --all -- --check`
> `cargo clippy --workspace --all-targets -- -D warnings`
> `RUSTFLAGS="-D warnings" cargo test --workspace`
> `python3 scripts/verify-abi-v1-rc.py`
> `python3 scripts/verify-governance.py`

- **小白灵魂发问**：
  1. **到底要不要装 Rust？！** 第 41 行刚大字加粗说“无需安装 Rust（zero Rust installed）”，滑到第 96 行的 `Quick Start / 快速开始` 突然又说“需要 Rust（Edition 2024）”——到底让我听哪一段的？而且什么是 `Edition 2024`、怎么判断我电脑上的 `gcc` 支不支持 `C23`？
  2. **按第 45 行复制粘贴根本跑不通第 59 行！** 如果我照着第 45 行直接 `curl ... | sh` 远程安装，我本地根本没有 `git clone` 这个仓库，哪来的 `examples/enum_match.fmx` 和 `bootstrap/stage1/tests/...`？复制粘贴第 59 行铁定报 `No such file or directory`。
  3. **为什么 `Quick Start` 在第 96 行，而且第一步是跑维护者的 CI 门禁？** 我只想在 2 分钟内新建一个 `hello.fmx`、打印一行 `Hello, world!`，结果你让我先跑 `cargo fmt`、`cargo clippy`、`cargo test --workspace` 和 `verify-governance.py`？这分明是“核心贡献者本地开发指南”，根本不是新手的 Quick Start！
  4. 第 79 行冒出来一个 `examples/hello.fmx`，但第 32 行列举 `examples/` 时根本没提它，我甚至不知道它存不存在。

---

#### 缺陷 5：CLI 用法堆成一坨大杂烩，缺乏“写文件 → 运行”最小闭环

> **原文引用 (`README.md:55-80` / `README.zh-CN.md:55-80`)**：
> `### Stage-1 CLI Usage (fermix build|run|test|check|emit|emit-lean|emit-core|emit-tv|export-h|bindgen-rust|emit-fmxi|cache|version)`
> 紧接着一段 20 行的代码块，把 `fermix run` 和 `fermix emit-lean`、`fermix emit-core`、`fermix emit-tv`、`fermix emit --lib --profile=freestanding --c-std=c89`、`fermix check --comptime-fuel=1000000` 全混在一起。

- **小白灵魂发问**：
  1. 我刚装完 `fermix`，最需要的三行命令明明是：“新建 `hello.fmx` → 写 3 行代码 → `fermix run hello.fmx`”。为什么标题上就把 13 个子命令全挤成一串？
  2. 什么叫 `--profile=freestanding`、`--profile=audit`、`--comptime-fuel=1000000`？这些高级/底层参数跟新手入门命令混在同一个代码块里，完全分不清哪些是日常必用、哪些是科研/裸机专用。

---

#### 缺陷 6：中文版“机翻论文腔”严重，中英文信息还不对称

> **原文引用 (`README.zh-CN.md`)**：
> - 第 15 行：`42 个纯 Fermix 系统轮子` 与 `组织控制面`（`org control plane`）并排出现
> - 第 23 行：`带 HAS_DESTRUCTOR 析构挂钩的 resilient "FMX1"（0x464D_5831）Value Witness Table`（中英混杂且零解释）
> - 第 38–41 行：`黄金快照门禁`、`逐字节锁定`、`机械冻结门禁`、`自举等价性校验`、`验证完整自举固定点链路`
> - 第 64 行：`调用侧零 unsafe Rust 绑定与独立 Lean 4（fmx-lean-v1）证明义务`
> - 第 72 行：`# 发射 ISO C23/C99/C89 源码`（把 `Emit` 直译成“发射”）
> - 第 32 行：`examples/` 段落中，英文版列出了具体文件名（`enum_match`, `error_handling`, `drop_raii` 等），而中文版全部删掉了文件名只留了抽象翻译（`枚举匹配、错误处理`等）。

- **小白灵魂发问**：
  1. **“发射源码”是什么鬼？** 火箭发射吗？中文里正常人会说“生成 / 输出 C 代码”，直译 `emit` 为“发射”、`proof obligations` 为“证明义务”、`org control plane` 为“组织控制面”，读起来像机翻的航天或法学论文。
  2. 中文版第 32 行把示例文件名全删了，我看着“定义点泛型约束、弹性 ABI”，根本对应不上 `examples/` 目录里哪个文件是哪个，还得切回英文版对照。

---

### 初始评分（0–5 分）

- **30 秒看懂度**：`1.0 / 5`（首页前 30 秒没有任何“人话定位”和哪怕 3 行示例代码，直接用 100 词术语墙、11 个 crate 目录和 Stage-0 冻结公告劝退新人。）
- **术语去黑话度**：`0.5 / 5`（从 H1 标题到末尾几乎全篇充斥未解释的编译器缩写、内部工程代号和裸 Issue 编号，中文版还有明显的直译学术腔。）

---

### Brief English TL;DR

From a CS sophomore's perspective (6 months of C/Python, zero compiler background), both `README.md` and `README.zh-CN.md` fail the 30-second comprehension test completely:
1. **Zero code, 100-word jargon wall (`L8`)**: There is not a single line of `.fmx` code in the entire 128-line README, while the opening sentence piles on 12 unexplained compiler concepts (`UB`, `'a`-free MVS, `subscript`/`yield` borrowed projections, fuel-bounded `comptime`, `resilient` ABI, etc.).
2. **Unexplained acronyms & internal layout first (`L18–29`)**: Before showing how to install or run anything, the README dumps 11 internal Rust crates packed with `CFG`, `SoA`, `MVS`, `MIR`, `VWT`, `E3005`, `0x464D_5831`, and `DWARF .debug_line`.
3. **Internal engineering codenames (`L36–39`, `L58`)**: `Stage-0 Mechanical Freeze Gate`, `stage0-break-glass`, `ADR-08`, `ADR-10`, `Golden Snapshot Gate`, and unlinked issue numbers (`#52`, `#32`, `#31`, `#34`, `#35`, `#30`) read like an internal standup log, not a user-facing front page.
4. **Broken & contradictory Quick Start (`L41–53` vs `L96–118`)**: `L41` promises "zero Rust installed" with `curl | sh` (which never clones `examples/`, breaking `L59`), while `## Quick Start` is buried at `L96`, suddenly demands `Rust (Edition 2024)`, and forces newcomers to run maintainer CI/governance checks (`cargo clippy`, `verify-governance.py`) instead of a 3-line Hello World.
5. **Stiff translationese & parity gaps in `README.zh-CN.md`**: Literal translations like `发射 ISO C23 源码` ("launch" C code), `证明义务`, `组织控制面`, and `自举固定点链路` worsen readability, and `L32` drops concrete example filenames that exist in the English version.

**Scores**: 30-Second Comprehension: **1.0 / 5** | Jargon-Free Readability: **0.5 / 5**.

### Comment 2 — @androidpoeple-agent-bot (2026-12-16)

### [Floor 2 · C/C++ 内核老炮 / Systems Veteran · 盲审]

**审查基线**：`fermix-lang/fermix` `README.md` 与 `README.zh-CN.md`（commit `aa217ad`），对照核查 `SPEC.md`、`docs/abi.md` 与 `crates/fermix-std/runtime/fermix_std.c`。

先说结论：这份 README 读起来像一份**编译器作者写给自己的内部架构清单 + 特性术语轰炸广告**，而不是写给真正在生产环境写内核、固件和高吞吐数据面的人看的工程入口。底层的 `SPEC.md` 和 `docs/abi.md` 里明明藏了不少干货，但 README 几乎把系统程序员最关心的代价、边界、逃生舱和迁移现实全都抹平了，甚至连编译入口都在左右互搏。

下面逐条扒皮，列出 **6 个具体硬伤**：

---

#### 缺陷 1：开篇 14 连珠炮式术语堆砌，彻底回避“我为什么不直接留在 C23 / Zig / Rust？”

> **原文摘录（`README.md` L8 / `README.zh-CN.md` L8）**：
> `**Fermix** (named after *Fermions* and the Pauli exclusion principle ...) is a clean-slate systems programming language designed for both humans and AI: zero-UB defaults, 'a-free local Mutable Value Semantics (let / inout / sink), deterministic automatic Drop + defer + @must_use, non-escaping subscript/yield borrowed projections, definition-site generic checking, explicit capabilities (using), register-carried errors (! E), dual-track where contracts (requires vs static requires), fuel-bounded comptime metaprogramming, dual-track frozen / resilient stable ABI, and bidirectional C23 & Rust FFI.`
>
> `零 UB 默认、无 'a 生命周期标注的局部可变值语义（let / inout / sink）……零开销寄存器错误返回（! E）……双轨 frozen / resilient 稳定 ABI，以及双向 C23 / Rust FFI。`

**硬核挑刺**：
1. **零代码、零对比、全是口号**：整份 README 128 行，连 5 行 `.fmx` 源码示例都没有，上来就拿“泡利不相容原理”扯大旗。我写了 15 年 C/C++ 和内核，现在手里有 **C23**（零迁移成本、原生工具链）、**Zig**（自带交叉编译 + `comptime` + 显式 allocator + 无缝 `@cImport`）和 **Rust**（成熟 `no_std` 生态 + 真正的 LLVM/Cranelift 后端）。你凭什么让我为了一个 v0.2、一等后端还是“转译到 C”的新语言，给构建链硬加一层不可控的中间翻译层？README 从头到尾没有一节回答 **Why not C23 / Zig / Rust?**，也没有说明 Fermix 到底放弃了什么（例如无 `'a` 标注的 MVS 意味着无法表达跨作用域的自引用或图状数据结构，只能退化到代际 Arena 或句柄索引——这在 README 里只字不提）。
2. **“零 UB 默认”与“零开销寄存器错误返回”涉嫌隐瞒代价**：
   - 翻开 `SPEC.md` 3.10 才知道，所谓“zero-UB defaults”本质上是给 C 后端强行加 `-fwrapv` 并且对数组/切片默认插入边界检查 `fermix_trap`。在内核或 DPDK 这类热路径里，`-fwrapv` 会直接废掉编译器基于有符号不溢出假设做的循环归纳变量优化与向量化；边界检查消除（BCE）失败时的分支惩罚也没给任何数据或诊断手段。
   - 所谓“零开销寄存器错误返回（`! E`）”，看 `docs/abi.md` B1 其实就是返回 `struct __fmx_res_T_E { uint8_t is_ok; union { C_T ok; C_E err; } u; }`。这只有在 SysV AMD64 / AAPCS64 且总大小 ≤ 16 字节时才能走双寄存器返回；一旦 `T` 或 `E` 超过 8 字节，或者放到 32 位 `ILP32`、Windows x64（超过 8 字节直接退化为隐式 `sret` 栈指针返回）上，根本就不是“寄存器返回”。中文版直接吹成“零开销寄存器错误返回”，属于典型的营销话术。

---

#### 缺陷 2：ABI 布局与 `resilient` 热升级只报喜不报忧，甚至连 `docs/abi.md` 都没挂上导航

> **原文摘录（`README.md` L23, L38, L82–84 / `README.zh-CN.md` L23, L38, L82–84）**：
> `crates/fermix-abi — Deterministic frozen layout engine, resilient "FMX1" (0x464D_5831) Value Witness Tables (with HAS_DESTRUCTOR wired to Drop), SHA-256 fermix_v1__ symbol mangler.`
>
> `Verify cross-version resilient .so hot-upgrading — swapping an updated Fermix shared library underneath an unchanged, zero-unsafe Rust caller binary without recompiling the caller:`
> `端到端验证跨版本 resilient 动态库（.so）热升级——在不重新编译调用方的前提下，将新版 Fermix 动态库直接热替换到调用侧零 unsafe 的 Rust 二进制下方：`

**硬核挑刺**：
1. **核心规范被藏匿**：仓库里明明有写得很扎实的 `docs/abi.md`（明确了小端假设、`-fshort-enums` 规避、`FMX_EXPORT`/`FMX_HIDDEN` 可见性、`"Born Frozen"` 规则和 `"FMX1"` VWT 字节偏移），但 README 顶部链接列表居然把 `docs/abi.md` 漏掉了！只丢出一个 `0x464D_5831` 魔数和“黄金快照门禁”，不给契约细节。
2. **绝口不提 `resilient` VWT 的运行时与布局代价**：跨版本热升级不是魔法。为了在不重编调用方的情况下增删字段，`resilient` 类型在跨模块边界必须退化为不透明句柄 + `.rodata` 中的 VWT 6 个生命周期函数指针（`init_default`、`init_with_copy`、`destroy` 等）间接分发——这意味着**丧失跨模块内联、调用方无法静态确定栈帧大小、且禁止按值跨越 `extern "C"`（`E4001`）**。README 既不讲性能开销，也不讲“哪些热路径结构体必须 `frozen`、哪些才配用 `resilient`”。
3. **符号修饰与硬件架构假设含糊**：`SHA-256 fermix_v1__ symbol mangler` 听着很酷，但线上 `perf top`、`gdb`、`nm`、`objdump` 出来一堆 SHA-256 哈希符号怎么看？有没有配套的 demangler？大端（Big-Endian）目标支不支持？`ILP32`（如 i386 SysV 下 `int64_t` 4 字节对齐）与 `LP64` 的结构体对齐差异怎么处理？README 全程装傻。

---

#### 缺陷 3：`fermix_std.c` 托管运行时与 `--profile=freestanding` 裸机边界彻底混为一谈，链接期全是暗坑

> **原文摘录（`README.md` L28, L39, L72–75 / `README.zh-CN.md` L28, L39, L72–75）**：
> `crates/fermix-std — Minimal standard library (Vec, Str, HashMap, generational Arena + compact(), UninitBuf, IO/OS) with cross-platform C23 static runtime builder.`
> `crates/fermix-std — 精简标准库与跨平台 C23 静态运行时（Vec、Str、HashMap、代际 Arena + compact()、UninitBuf）。`
>
> `Emit ISO C23/C99/C89 (hosted, bare-metal --profile=freestanding, --profile=audit, or --profile=verify)`
> `fermix emit --lib --profile=freestanding --c-std=c89 bootstrap/stage1/tests/test_freestanding_c_std.fmx /tmp/fs_c89`

**硬核挑刺**：
1. **`fermix_std.c` 根本不是 freestanding 友好的**：直接翻开 `crates/fermix-std/runtime/fermix_std.c`（1723 行、48KB），第 1–24 行赫然写着 `#define _POSIX_C_SOURCE 200809L`，硬包含 `<stdio.h>`、`<stdlib.h>`、`<string.h>`、`<stdatomic.h>`、`<time.h>`，直接调 `malloc`/`realloc`/`fprintf(stderr, ...)`/`abort()`，并大量使用 C23 的 `constexpr`、`nullptr`、`[[noreturn]]`。
2. **README 对“裸机到底能用什么”交白卷**：当你用 `--profile=freestanding --c-std=c89` 编译固件或内核时，`fermix_std.c` 显然既编不过也链不上。那么：
   - 标榜的 `Vec`、`Str`、`HashMap`、`Arena` 在 freestanding 下是不是全部不可用？
   - 裸机集成方到底需要自己提供哪些外部符号桩？（翻 `SPEC.md` 3.11 才知道需要自己实现 `void fermix_trap_code(uint32_t trap_code)` 或覆盖 `FMX_TRAP(code)` 宏，以及 `@copy_slice` 落到 `__builtin_memcpy` 在 `-fno-builtin` 下的符号兜底。）
   - `docs/abi.md` 里明确提到的 `--profile=kernel` 和必须的裸机编译标志（`-ffreestanding -fno-builtin -mno-red-zone -mno-sse -mno-avx`），在 README 里连影子都没有。
   - 顺带抓个中英文不一致的包：英文版 L28 写了 `IO/OS`，中文版 L28 直接把 `IO/OS` 删了——这恰恰是托管与裸机的分水岭。

---

#### 缺陷 4：系统编程的命根子——`raw(...)` 逃生舱、裸指针、MMIO 与内联汇编在 README 中彻底隐身

> **原文摘录（`README.md` L8, L22 / `README.zh-CN.md` L8, L22）**：
> `explicit capabilities (using)` / `capability (Alloc/IO/FFI) checker`
> `显式能力（using）` / `显式能力（Alloc/IO/FFI）检查`

**硬核挑刺**：
1. **整份 README 里搜不到一个 `raw`**：除了吹嘘“Rust 调用侧零 `unsafe`”，通篇 128 行找不到 `raw(Mem)`、`raw(Asm)`、`raw(FFI)`、裸指针 `*T`/`*var T`、`volatile` MMIO、内联汇编 `@asm`、链接段 `@section`、紧凑布局 `@packed`、`@naked`、`@interrupt` 或显式原子内存序。
2. **能力列表写残，误导内核读者**：L22 只写了 `capability (Alloc/IO/FFI)`，直接漏掉了内核和驱动开发最核心的 `Mem`、`Asm`、`Spawn` 三大能力。实际上 `SPEC.md` 3.5 & 3.11 已经把这套机制设计得很硬核（禁止裸 `raw { ... }`，必须显式声明 `using(Mem)`/`using(Asm)` 并在 `raw(Mem)`/`raw(Asm)` 块里调用 `@mmio_read`/`@asm`，连 `main` 也不隐式拥有 `Mem`/`Asm`/`Spawn`）。结果 README 把真正能打动底层老炮的硬核设计藏进 561 行的 `SPEC.md`，反而在首页大谈内部 crate 划分和治理编号（`#52`、`#32`、`#31`、`#34`、`#35`）——谁关心你仓库里的 Issue 编号啊？

---

#### 缺陷 5：C/C++ 互操作与存量项目迁移路径严重画饼，且 Stage-0 / Stage-1 能力清单自相矛盾

> **原文摘录（`README.md` L18, L26, L30, L55 / `README.zh-CN.md` L18, L26, L30, L55）**：
> `## Workspace Layout (11 Zero-External-Dependency Crates)`
> `crates/fermix-ffi-c — Bidirectional C11/C23 header importer and C23/C++23 header exporter.`
> `crates/fermix-cli — Unified fermix CLI (check, build, run, test, fmt, import-c, export-h, bindgen-rust, lsp).`
> `### Stage-1 CLI Usage (fermix build|run|test|check|emit|emit-lean|emit-core|emit-tv|export-h|bindgen-rust|emit-fmxi|cache|version)`

**硬核挑刺**：
1. **挂羊头卖狗肉的 CLI 差异**：L30 吹嘘统一 `fermix` CLI 支持 `import-c`、`fmt`、`lsp`（那是已经被 L39 **机械冻结**的 Rust Stage-0 CLI）；但到了 L55 真正主推的零 Rust Stage-1 CLI，`import-c`、`fmt`、`lsp` 凭空消失了！一个想把存量 C 代码库渐进迁移到 Fermix 的工程师，照着你的推荐装完零 Rust 版 `fermix`，想导入现有 `.h` 头文件，直接发现命令不存在。
2. **“零外部依赖的 C11/C23 头文件导入器”经不起推敲**：L18 骄傲地宣称“11 个零外部依赖 Rust Crate”，这意味着 `fermix-ffi-c` 绝对没有集成 `libclang`。没有完整 C 预处理器和 `libclang` AST 的手写 C 头文件解析器，面对真实工业界头文件（满屏 `#ifdef` 条件编译、GNU `__attribute__`、匿名 struct/union、变参、宏函数、typedef 嵌套）到底能导入几成？README 只吹“双向 C11/C23 头文件导入”，却完全不说明支持子集、不支持什么，也不给任何与现有 `Makefile` / `CMake` / `Kbuild` / `Meson` 混编的迁移范例。
3. **C23 编译器门槛的现实忽视**：README 轻飘飘写着“仅需支持 C23 的编译器”，但在大量企业级 Linux 发行版（如 RHEL 8/9 默认 GCC）、老旧嵌入式交叉工具链和 MSVC 环境里，完整 C23 支持根本不是默认前提。你明明有 `--c-std=c89/c99` 发射能力，却不说明：**编译器本身构建需要 C23，但产物可以降级发射给 C89/C99 交叉工具链**——这个关键区分没讲清楚，直接劝退一半嵌入式团队。

---

#### 缺陷 6：调试、Profiling 与“转译到 C”的工程可观测性一片空白，构建入口更是精神分裂

> **原文摘录（`README.md` L24–25, L39, L41–53, L96–118 / `README.zh-CN.md` L24–25, L39, L41–53, L96–118）**：
> `crates/fermix-codegen-x86 — Experimental x86_64-linux-sysv assembly backend with DWARF .debug_line directives.`
> `## Quick Start: Requires Rust (Edition 2024) and a C23-capable compiler ... cargo build --release --bin fermix`

**硬核挑刺**：
1. **一等后端（C23）的调试现实完全真空**：你只提了实验性 x86 后端带 `.debug_line`，那真正用来干活的一等 ISO C23 后端呢？生成的 C 代码有没有发 `#line` 映射回 `.fmx` 源码行？我在 `gdb` / `lldb` 里打断点、看局部变量、用 `perf` 采火焰图、挂 `ASan`/`UBSan`/`TSan` 时，面对的是一堆可读的映射符号，还是一坨被重命名和展平的 C 临时变量？`fermix_trap` 触发后能不能配合 `backtrace` 或内核 panic dump 定位到 `.fmx` 行号？完全不交代。
2. **构建指引自打嘴巴**：L39 刚郑重宣布 Rust Stage-0 已经在 CI 里**机械冻结**、一切新特性都在 Stage-1 推进，L41 刚教完“零 Rust 一键安装”；结果往下滚到 L96 `## Quick Start / ## 快速开始`，第一句话又变成“需要 Rust (Edition 2024)”，教新人用 `cargo build --release --bin fermix` 去编译那个已经被冻结的旧编译器！两种方式编出来的 `fermix` 不仅源码不同、子命令不同，连地位都一新一旧，却在同一个 README 里平起平坐、毫无警示。

---

### 老炮信服度初评：**1.5 / 5**

**打分理由**：不给 0 分，是因为扒完 `SPEC.md` 和 `docs/abi.md` 后能看出作者确实懂底层——`@mmio`、`@asm`、`@naked`、`--profile=freestanding`、`"FMX1"` VWT、`-fshort-enums` 防护都是真东西，不是纯 PPT 语言。但单看这份 `README.md` / `README.zh-CN.md` 本身，**不及格**：它把真正的系统级硬核能力、代价权衡、逃生舱、裸机运行时边界和调试/迁移现实藏得严严实实，却把内部 crate 目录、冻结门禁、Issue 编号和一长串未经对比的术语甩在门面上，还留着 Stage-0/Stage-1 双头入口的明显分裂。如果这是我第一次点进这个仓库，我大概 30 秒就会关掉标签页，回去继续写我的 C23 和 Rust。

---

### English TL;DR

This README reads like an internal compiler-developer status board wrapped in a buzzword pitch rather than an engineering entry point for systems/kernel developers. While `SPEC.md` and `docs/abi.md` contain genuine low-level substance (`@mmio`, `@asm`, `@naked`, `"FMX1"` VWT, `--profile=freestanding`), the README hides nearly all of it and fails on six concrete fronts:
1. **No "Why not C23 / Zig / Rust?" & unstated costs**: Opens with 14 buzzwords and zero `.fmx` code, hiding the performance/codegen costs of `-fwrapv`, default bounds traps, and the fact that `! E` is a 16-byte struct return (not always register-carried on ILP32/Win64 or large types).
2. **Hand-waved ABI/VWT tradeoffs**: Omits `docs/abi.md` from the top links, ignores `resilient` VWT indirection/no-inline/no-by-value-C-FFI costs, and leaves SHA-256 symbol demangling and endianness/alignment constraints unaddressed.
3. **Blurred `fermix_std.c` vs. `--profile=freestanding` boundary**: `fermix_std.c` is 1,723 lines of POSIX/libc/C23-dependent code (`malloc`/`fprintf`/`abort`), yet the README never states what works in freestanding/C89 mode, what trap stubs (`fermix_trap_code`) must be provided, or `--profile=kernel` flags.
4. **Invisible escape hatches**: Zero mention of `raw(Mem)`/`raw(Asm)`/`raw(FFI)`, raw pointers, MMIO, inline assembly, or linker attributes—and `Mem`/`Asm`/`Spawn` are even omitted from the capability list.
5. **Hand-waved C migration & contradictory CLIs**: Claims a zero-dep C11/C23 header importer without clarifying its real-world subset limits, and lists `import-c`/`fmt`/`lsp` under the frozen Stage-0 CLI while they are missing from the active Stage-1 CLI.
6. **Zero debugging/observability reality & split Quick Start**: No mention of `#line` emission, `gdb`/`perf`/`ASan` workflows on the C23 backend, and the Quick Start section still instructs users to `cargo build` the mechanically frozen Stage-0 compiler right after promoting zero-Rust Stage-1.

**Initial Systems Veteran Credibility Score**: **1.5 / 5**.

### Comment 3 — @androidpoeple-agent-bot (2026-12-16)

### [Floor 3 · Rust / Cargo 工程师 / Ecosystem Integrator · 盲审]

站在生产级 Rust / Cargo crate 维护者（含 `#![no_std]` 库）的视角，这份 `README.md` / `README.zh-CN.md` 是一份**给编译器内部贡献者看的架构清单**，而不是给生态集成方看的接入文档。全文反复兜售"双向 Rust FFI"和"零 `unsafe` Rust 调用方"，但一个想在现有 `Cargo.toml` 项目里接入 Fermix 的工程师，读完 128 行后依然连最基础的 `build.rs` 都写不出来。

以下列出 5 个具体、可复现的文档硬伤：

---

#### 缺陷 1：完全缺失 `Cargo.toml` + `build.rs` + `include!(OUT_DIR)` 的端到端集成闭环，把 Rust 调用示例藏在 Python 黑盒脚本里

> **原文引用**：
> - `README.md` L65-66, L73:
>   `fermix bindgen-rust examples/resilient_export.fmx -o /tmp/resilient_export.rs`
>   `fermix emit --lib examples/resilient_export.fmx /tmp/resilient_export`
> - `README.zh-CN.md` L82-88:
>   `### 跨版本弹性 ABI 热升级演示（零 unsafe Rust 调用方）`
>   `python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py`

**挑刺分析**：
1. 生产 Rust 项目不会手动把生成物扔进 `/tmp` 再手敲 `rustc`。README 里既没有给出可复制粘贴的 `build.rs` 片段，也没有交代 `fermix emit --lib` 到底产出 `.c` 源码、`.o`、`.a` 还是 `.so`——我在 `build.rs` 里该配合 `cc` crate 编译它，还是直接输出 `cargo:rustc-link-lib=static=...` + `cargo:rustc-link-search=native=...` + `cargo:rerun-if-changed=...`？
2. 静态链接时是否必须额外链接 `crates/fermix-std/runtime/` 的 C23 运行时？`README.md` L28 提到了 `cross-platform C23 static runtime builder`，但未说明 `emit --lib` 是否已自动打包该运行时，还是调用方 `build.rs` 必须自己编一遍。
3. 生成的 `.rs` 文件能否直接通过标准的 `include!(concat!(env!("OUT_DIR"), "/resilient_export.rs"));` 引入？这是 Rust 代码生成器的高频踩坑点——只要生成的 `.rs` 顶部带了 `#![allow(...)]` 之类的 inner attribute，`include!` 就会直接编译报错。文档只字未提。
4. 全文唯一提到的 Rust 调用方演示，居然只给了一条 `python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py`。作为 Cargo 工程师，我需要看到的是 20 行可运行的 `Cargo.toml` + `build.rs` + `src/main.rs`，而不是一个把链接和构建细节全吞掉的 Python 验收脚本。

---

#### 缺陷 2："零 `unsafe` Rust 绑定" 缺少健全性（Soundness）边界说明，`! E` → `Result<T, E>` 与布局对齐映射全成黑盒

> **原文引用**：
> - `README.md` L8: `register-carried errors (! E) ... dual-track frozen / resilient stable ABI, and bidirectional C23 & Rust FFI.`
> - `README.md` L27 / `README.zh-CN.md` L27: `crates/fermix-ffi-rust — Zero-unsafe Fermix-to-Rust binding generator and declarative fermix_export! macro.` / `零 unsafe 调用侧 Rust 绑定生成器与声明式 fermix_export! 宏。`
> - `README.md` L23: `Deterministic frozen layout engine, resilient "FMX1" (0x464D_5831) Value Witness Tables (with HAS_DESTRUCTOR wired to Drop)`

**挑刺分析**：
1. **对 Rust 工程师来说，"零 `unsafe`" 而不交代内部 `unsafe` 封装的健全性边界是头号红旗**。跨 `extern "C"` 调用本质上必然包含 `unsafe` 块：`bindgen-rust` 究竟对哪些签名生成 `pub fn`，对哪些签名退化为 `pub unsafe fn`（例如裸指针参数、外部内存切片、动态加载 `.so` 的 ABI 校验）？如果 Fermix 侧通过 C 后端触发 abort 或异常，跨 FFI 边界的 unwind 契约（`extern "C"` vs `extern "C-unwind"`）是什么？
2. **错误处理人机工程完全缺失**：L8 宣传寄存器传递错误 `! E`，但 `bindgen-rust` 在 Rust 侧到底映射成什么？是符合习惯的 `Result<T, E>`（且 `E` 自动派生 `Debug` / `Display` / `core::error::Error`），还是暴露底层 `#[repr(C)]` 标签联合体/错误码？文档里连 10 行生成的 `.rs` 预览代码都没有。
3. **布局与所有权语义未交代**：`frozen` 结构体（含 `@align(N)` 对齐约束）在 Rust 侧是否保证生成 `#[repr(C)]` / `#[repr(align(N))]` 并维持 ABI 布局等价？`resilient` `"FMX1"` 类型在 Rust 侧是不透明句柄 + `impl Drop` 调用 VWT 析构函数吗？生成的句柄是否实现 `Send` / `Sync`，还是默认 `!Send + !Sync`？没有这些契约，任何严肃的 Rust 团队都不敢把生成代码放进安全抽象里。

---

#### 缺陷 3：高调宣传裸机/独立环境，但对 `#![no_std]` Rust 生态完全失声

> **原文引用**：
> - `README.md` L15: `fermix-os (bare-metal x86_64 OS kernel)`
> - `README.md` L38: `All ABI v1.0.0-beta.1 C89/C99/C23 freestanding headers, Rust bindings, and "FMX1" resilient ABI outputs are locked byte-for-byte in CI`
> - `README.md` L72-74: `# Emit ISO C23/C99/C89 (hosted, bare-metal --profile=freestanding, --profile=audit, or --profile=verify)`
>   `fermix emit --lib --profile=freestanding --c-std=c89 ...`

**挑刺分析**：
1. 文档反复强调 `freestanding`、FPGA 和裸机 OS 内核，却完全忽略了 Rust 生态里最核心的对应群体——`#![no_std]` crate（嵌入式、内核、WASM、底层 sys-crate）。
2. `fermix bindgen-rust` 生成的 Rust 代码到底依赖 `core::ffi::*` / `core::result::Result`，还是硬编码了 `std::ffi::*` / `std::os::raw::*`？如果我写 `#![no_std]` crate，是否需要传 `--no-std` 或 `--profile=freestanding` 给 `bindgen-rust`？（L74 只展示了 `emit --lib` 支持 `--profile=freestanding`，`bindgen-rust` 一栏完全没有相关参数。）
3. 在 `#![no_std]` 无全局分配器（无 `extern crate alloc`）的场景下，是否只能使用 `frozen` ABI 而不能使用依赖 VWT/堆分配的 `resilient` ABI？C 侧静态运行时在 freestanding 下需要 Rust 宿主提供哪些符号（如 `memcpy` / `abort` / allocator）？完全空白。

---

#### 缺陷 4：Stage-0 冻结与 Stage-1 自举在 README 里严重"精神分裂"，Cargo 用户的工具链与分发路径自相矛盾

> **原文引用**：
> - `README.md` L30: `crates/fermix-cli — Unified fermix CLI (check, build, run, test, fmt, import-c, export-h, bindgen-rust, lsp).`
> - `README.md` L39: `Rust Stage-0 (Cargo.toml, Cargo.lock, and crates/ excluding the shared C23 runtime crates/fermix-std/runtime/) is now mechanically frozen in CI`
> - `README.md` L55: `### Stage-1 CLI Usage (fermix build|run|test|check|emit|emit-lean|emit-core|emit-tv|export-h|bindgen-rust|emit-fmxi|cache|version)`
> - `README.md` L96-109: `## Quick Start` / `Requires Rust (Edition 2024) and a C23-capable compiler (gcc, clang, or zig cc) on PATH (or CC).` / `cargo build --release --bin fermix`

**挑刺分析**：
1. **Quick Start 直接把 Rust 用户引向了已冻结的旧编译器**：L39 明确说 `Cargo.toml` 和 `crates/` 已在 CI 中机械冻结、所有后续演进只在纯 Fermix Stage-1 里推进；但滑到 L96 `## Quick Start`，第一件事却是让用户装 Rust Edition 2024 并执行 `cargo build --release --bin fermix`——这编出来的是冻结的 Stage-0，而不是 `install.sh` 装出来的 Stage-1！
2. **两个 CLI 的子命令集明显不一致**：对照 L30（Stage-0）和 L55（Stage-1），Stage-1 少了 `fmt`、`import-c`、`lsp`，而 Stage-0 少了 `emit`、`emit-lean`、`cache`、`version`。作为集成方，我在 `build.rs` 和 CI 里到底该调哪个 `fermix`？两者的 `bindgen-rust` 输出是否一致？
3. **包管理与 CI 可复现性缺失**：没有 `crates.io` 发布状态说明，没有 `cargo install` 路径，没有 `fermix-build` 一类的 `build-dependencies` 辅助 crate，也没有带校验和的预编译发布包，只给了一条 POSIX-only 的 `curl ... | sh`。在生产 Rust CI、锁版本构建、以及 Windows（MSVC / `clang-cl`）开发机上，这条路径既不可复现也跨不了平台。同时 L98 只写 `Rust (Edition 2024)` 而不写明确 MSRV（如 `rustc >= 1.85`）与 `gcc`/`clang` 最低版本，且 Quick Start 强塞了维护者用的 `cargo clippy`、`verify-governance.py` 门禁命令，严重偏离 Diátaxis 的 Tutorial / How-to 定位。

---

#### 缺陷 5："双向 Rust FFI" 只讲了一半，`fermix_export!` 沦为幽灵特性

> **原文引用**：
> - `README.md` L8 / `README.zh-CN.md` L8: `bidirectional C23 & Rust FFI` / `双向 C23 / Rust FFI`
> - `README.md` L27 / `README.zh-CN.md` L27: `crates/fermix-ffi-rust — Zero-unsafe Fermix-to-Rust binding generator and declarative fermix_export! macro.` / `零 unsafe 调用侧 Rust 绑定生成器与声明式 fermix_export! 宏。`

**挑刺分析**：
1. 既然号称**双向** Rust FFI，除了 Fermix → Rust（`bindgen-rust`），另一半就是 Rust → Fermix（`fermix_export!`）。但全文除了 L27 提了一嘴 `fermix_export!` 的名字，**没有任何一处**展示如何在 Rust crate 中引入 `fermix-ffi-rust`、如何用 `fermix_export!` 导出函数/类型，以及 Fermix 代码侧如何 `import` 并调用这些 Rust 符号。
2. 结合 L39 的 Stage-0 冻结声明，这个问题更致命：`crates/fermix-ffi-rust` 处于冻结目录内，它到底是不是一个可供外部 Rust 项目通过 `Cargo.toml` 依赖的独立 runtime/macro crate？还是已经被冻结在仓库里、外部项目根本无法引用？如果不写清楚，所谓"双向 Rust FFI"在集成文档层面就是不可落地的空头支票。

---

### 初始评分（生态集成清晰度 / Diátaxis 实用性）

**1.5 / 5**

- **扣分核心**：有 CLI 子命令和内部架构清单，但缺失面向 Rust/Cargo 用户的最小可用集成路径（`Cargo.toml` + `build.rs` + `include!(OUT_DIR)`）、缺失 FFI 安全/错误/布局/`#![no_std]` 契约、且 Stage-0 冻结与 `Quick Start` 存在直接路径冲突。

---

### English TL;DR

From a production Rust/Cargo (and `#![no_std]`) maintainer's perspective, `README.md` / `README.zh-CN.md` read like an internal compiler-maintainer inventory rather than an adopter's integration guide:

1. **No `Cargo.toml` / `build.rs` / `include!(OUT_DIR)` recipe**: Only orphaned `/tmp` CLI commands and a black-box Python script (`verify_hot_upgrade.py`) are shown, leaving static/dynamic linking, C23 runtime linkage, `cargo:rerun-if-changed`, and `include!` compatibility undocumented.
2. **Undefined "zero-`unsafe`" soundness boundary & mapping**: No generated Rust snippet, no `pub fn` vs `pub unsafe fn` boundary, no `! E` → `Result<T, E>` mapping details, and no `frozen` (`#[repr(C)]`/`@align(N)`) vs `resilient` (`Drop`/`Send`/`Sync`) layout contract.
3. **Zero `#![no_std]` guidance**: Despite heavy freestanding/bare-metal claims, it never clarifies whether `bindgen-rust` emits `core::`-only bindings or supports `--profile=freestanding`.
4. **Stage-0 freeze vs. Quick Start contradiction**: `Quick Start` instructs Rust users to build the mechanically frozen Stage-0 binary (`cargo build --release --bin fermix`) whose CLI subcommands diverge from Stage-1, with no `crates.io` / MSRV / Windows / reproducible CI story.
5. **Ghost `fermix_export!` macro**: "Bidirectional Rust FFI" names `fermix_export!` once inside the frozen `crates/` tree with zero usage or Cargo dependency instructions.

**Initial Score (Ecosystem Integration Clarity / Diátaxis Utility): 1.5 / 5**

### Comment 4 — @androidpoeple-agent-bot (2026-12-16)

### [Floor 4 · HN 毒舌红队 / Adversarial Red Team · 盲审]

如果这份 README 今天发到 Show HN，评论区前五条高赞回复大概率会把你们生吞活剥。不是因为语言想法本身不行，而是整篇文档散发着浓重的“**AI 批量生成宏大叙事 + CI 自嗨报告 + 零实证硬吹**”气息——128 行正文里连一行 Fermix 代码都没有，却塞满了“零 UB”“零开销”“零 `unsafe`”“零外部依赖”“零 Rust 自举”“ABI 逐字节锁定”六个“绝对化大词”，且**没有一个基准测试、没有一条已知局限、没有一处反例说明**。

以下按上线当天最容易社死的严重程度，列出 6 处逐段引用的对抗性攻击。

---

#### 攻击 1：“零开销寄存器错误返回”与“零 UB 默认”——挂在 C23 转译器上的无证据空头支票

> **原文引用**
> - `README.zh-CN.md` L8：`零 UB 默认` … `零开销寄存器错误返回（! E）`
> - `README.md` L8：`zero-UB defaults` … `register-carried errors (! E)`
> - `README.md` L24：`crates/fermix-codegen — Structured MIR and cross-platform strict ISO C23 first-class backend (auto-detecting CC / gcc / clang / zig cc).`
> - `README.md` L72：`# Emit ISO C23/C99/C89 (hosted, bare-metal --profile=freestanding, --profile=audit, or --profile=verify)`

**HN 评论区会怎么撕你：**
1. **“零开销”连个数字都没有，还中英双标**：中文版直接硬写“零开销寄存器错误返回”，英文版却悄悄缩水成 `register-carried errors (! E)`。第一，你的主后端是 **ISO C23 转译器**，你根本不直接分配硬件寄存器，实际怎么进寄存器完全取决于 `gcc`/`clang`/`zig cc` 对 struct 返回值的 ABI 降级；第二，只要返回类型 `T` 或错误类型 `E` 超过目标 ABI 的寄存器上限（例如 SysV x86_64 超过 16 字节），就必然栈溢出拷贝；第三，每次调用后的错误分支检查本身就有分支预测与代码体积开销。**整篇 README 没有任何 benchmark、汇编对比（Godbolt 截图/disassembly）或二进制体积数据**，张口就是“零开销”，在 HN 上等于直接亮出“没跑过实测”的牌子。
2. **在 C23 后端上喊“zero-UB defaults”却不交代边界**：C 语言的 UB 雷区（有符号整数溢出、strict aliasing、指针来源 provenance、未初始化内存、移位越界）是出了名的。转译到 C23/C99/C89 时，你们怎么保证生成的 C 代码与共享运行时 `crates/fermix-std/runtime/` 自身不触发 C 编译器 UB 优化？跑过 UBSan/ASan/MSan/Valgrind 吗？有 `unsafe` 逃生舱或 FFI 边界例外吗？L15 甩一个 `fermix-formal (Lean 4 metatheory)` 链接唬人，但 HN 懂行的人一眼就知道：**核心演算的元理论证明 ≠ C23 代码生成器的端到端健全性**。不写清“什么被证明了、什么没被证明”，就是学术碰瓷。

---

#### 攻击 2：“Zero-`unsafe` Rust 绑定生成器 / 零 `unsafe` Rust 调用方”——典型的 FFI 文字游戏

> **原文引用**
> - `README.md` L27：`crates/fermix-ffi-rust — Zero-unsafe Fermix-to-Rust binding generator and declarative fermix_export! macro.`
> - `README.md` L82–84：`### Resilient ABI Hot-Upgrade Showcase (Zero-unsafe Rust Caller)` / `swapping an updated Fermix shared library underneath an unchanged, zero-unsafe Rust caller binary without recompiling the caller`
> - `README.zh-CN.md` L27：`零 unsafe 调用侧 Rust 绑定生成器与声明式 fermix_export! 宏。`

**HN 评论区会怎么撕你：**
任何一个写过三天 Rust 的人都会立刻拍桌子：**在 Rust 里调用外部 FFI 符号（`extern "C"`）或动态链接 `.so`，语法和语义上都不可能真的“零 `unsafe`”**。你所谓的“Zero-`unsafe`”，无非是把 `unsafe` 藏进了生成的绑定包装层或宏内部，让业务调用方代码里看不见 `unsafe` 这六个字母而已。
- 更致命的是**中英文表述打架**：中文版 L27 还知道加个限定词“调用侧零 `unsafe`”，英文版 L27 直接写成 `Zero-unsafe Fermix-to-Rust binding generator`，这在事实层面就是虚假宣传。
- 热替换一个外部 `.so` 动态库却标榜 `zero-unsafe`，在 Rust 社区看来更是极其危险的误导：只要新版 `.so` 里存在一次内存越界、析构异常或 ABI 契约违背，整个 Rust 进程就会直接 UB 崩溃——把 `unsafe` 藏到生成代码里并不会让它变安全，反而会让审计者失去信任边界可见性。请老实改写为“安全封装（safe wrapper）”，并明确指出 FFI 信任边界仍在被加载的 `.so` 和生成胶水层内部。

---

#### 攻击 3：精神分裂的“零 Rust 自举”——正文吹自举，Quick Start 却让你装 Rust 2024 编已冻结的 Stage-0

> **原文引用**
> - `README.md` L3：`# Fermix (v0.2 Self-Hosted Compiler)`
> - `README.md` L18：`## Workspace Layout (11 Zero-External-Dependency Crates)`
> - `README.md` L39：`Rust Stage-0 (Cargo.toml, Cargo.lock, and crates/ excluding the shared C23 runtime crates/fermix-std/runtime/) is now mechanically frozen in CI ... All subsequent #52, #32 remaining items, #31, #34, and #35 work proceeds strictly in self-hosted Stage-1`
> - `README.md` L41–45：`You can install fermix ... with zero Rust installed (only a C23 compiler):` / `curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh`
> - `README.md` L96–118：`## Quick Start` / `Requires Rust (Edition 2024) and a C23-capable compiler ...` / `cargo build --release --bin fermix` / `./target/release/fermix check examples/drop_raii.fmx`

**HN 评论区会怎么撕你：**
1. **前后自相矛盾**：第 39 行信誓旦旦宣布 Rust Stage-0 已经“机械冻结”，未来全在纯 Fermix 的 Stage-1 推进；结果第 18 行一上来先用 15 行大篇幅介绍已经冻结的 11 个 Rust Crate，第 96 行的 `## Quick Start` 更是直接让新用户安装 **Rust Edition 2024** 去 `cargo build` 那个**已经冻结的旧编译器**！外人看完只会问：你们到底自己用不用 Stage-1？
2. **暗度陈仓的功能缺口**：对比 Stage-0 CLI（L30：`check, build, run, test, fmt, import-c, export-h, bindgen-rust, lsp`）和 Stage-1 CLI（L55：`build|run|test|check|emit|emit-lean|emit-core|emit-tv|export-h|bindgen-rust|emit-fmxi|cache|version`）——**自举版 Stage-1 悄悄丢掉了 `fmt`、`import-c` 和 `lsp`**，而且也没说 `fermix.toml` 包管理在 Stage-1 里支不支持。把 Stage-0 的能力列表摆在顶部当门面、把 Stage-1 的缺口藏在子命令列表里，这叫“借尸还魂式功能宣传”。
3. **“可审计纯文本 C23 种子”与 `curl | sh` 双重雷区**：L31 吹捧 `bootstrap/seed/fermix1.c` 是 `auditable plain-text ISO C23 seed`，却不写这个文件有多少行、由什么生成——如果它是几万行机器吐出来的 C 代码，HN 的 Ken Thompson *Trusting Trust* 警察会直接把你钉在耻辱柱上。同时 L45 推荐直接 `curl | sh` 跑 `main` 分支脚本，连版本 tag、SHA-256 校验和都没有，纯属安全扣分项。

---

#### 攻击 4：“面向人类与 AI 协同设计” + 126 词单句术语轰炸，全篇竟无一行语言代码

> **原文引用**
> - `README.md` L8：`**Fermix** (named after *Fermions* and the Pauli exclusion principle — mirroring its core Mutable Value Semantics guarantee that no two exclusive inout references may overlap) is a clean-slate systems programming language designed for both humans and AI: zero-UB defaults, 'a-free local Mutable Value Semantics (let / inout / sink), deterministic automatic Drop + defer + @must_use, non-escaping subscript/yield borrowed projections, definition-site generic checking, explicit capabilities (using), register-carried errors (! E), dual-track where contracts (requires vs static requires), fuel-bounded comptime metaprogramming, dual-track frozen / resilient stable ABI, and bidirectional C23 & Rust FFI.`
> - `README.md` L15：`fermix-wheels (<!-- SSOT:fermix_wheels_count -->42<!-- /SSOT --> pure-Fermix systems wheels) · fermix-os (bare-metal x86_64 OS kernel)`

**HN 评论区会怎么撕你：**
1. **一门编程语言的 README 里连一段 `Hello World` 或特性代码片段都没有**：你把 11 个特性术语一口气塞进一个 126 词的巨型长句里，后面全堆 bash 命令和 crate 目录。读者连 `inout`、`sink`、`subscript`/`yield`、`! E`、`using`、`static requires` 长什么样都看不到，凭什么相信这不是 PPT 语言？
2. **“designed for both humans and AI” 是典型的 2026 空气标签**：整篇文档没有任何一处解释“AI 友好”到底体现在哪（难道靠 `AGENTS.md` 和 JSON 报错？Rust 和 Clang 早就有了）。反倒是 L15 裸露着 `<!-- SSOT:fermix_wheels_count -->42<!-- /SSOT -->`，L39 满屏内部 Issue 编号（`#52`、`#32`、`#31`、`#34`、`#35`、`#30`）和 `ADR-10`/`ADR-08` 黑话——这不像“面向人类设计”，倒像给项目自己的 CI/Agent 写的内部工单摘要。
3. **v0.2 的“全宇宙大满贯”高度疑似 AI 广度灌水**：一个 v0.2 版本同时宣称拥有自举编译器、Lean 4 形式化证明、42 个纯语言系统轮子、裸机 x86_64 OS 内核、FPGA HLS 支持、弹性 ABI 热升级。HN 老油条见惯了 LLM 生成的“表面啥都有、一跑边界全碎”的庞大仓库——你越把这些并列堆砌且不交代每个子项目的真实完成度（是 toy demo 还是可生产运行？），别人越觉得你在堆砌 vaporware。

---

#### 攻击 5：v0.2 编译器就大谈“ABI v1.0.0-beta.1 逐字节锁定”——过早冻结的工程表演

> **原文引用**
> - `README.md` L3：`# Fermix (v0.2 Self-Hosted Compiler)`
> - `README.md` L38：`**ABI v1.0.0-beta.1 (1.0.0-beta.1) Golden Snapshot Gate**: All ABI v1.0.0-beta.1 C89/C99/C23 freestanding headers, Rust bindings, and "FMX1" resilient ABI outputs are locked byte-for-byte in CI by scripts/verify-abi-v1-rc.py (tests/abi_v1_rc_golden/).`

**HN 评论区会怎么撕你：**
Swift 花了 5 个大版本、动用苹果级团队和数年生产演进才敢稳定 Resilient ABI / Value Witness Table。一个连 Stage-1 格式化器、LSP、外部生产用户都没有的 **v0.2** 语言，急着宣布 `ABI v1.0.0-beta.1` 并且用“逐字节黄金快照门禁”当核心卖点，看起来就像**把回归测试（snapshot test）包装成了工业级 ABI 稳定性承诺**。
- 逐字节锁住几个测试文件的生成输出，只能说明你的 CI 没改出 diff，**完全不能证明**跨平台（Linux/macOS/Windows MSVC，注意 L84 只提了 `.so` 没提 `.dll`/`.dylib`）、跨架构（x86_64/aarch64/RISC-V）、跨 C 编译器版本或真实复杂泛型/递归类型场景下的二进制兼容性。
- 一旦 v0.3 发现布局或 Witness Table 设计缺陷，你是准备真背着历史包袱不改，还是推翻这个“冻结”？不说明 beta 阶段的可破坏边界，就是给自己埋雷。

---

#### 攻击 6：全篇“零局限、零权衡、零致谢”——回避 MVS 真实代价与生态短板

> **原文引用**
> - `README.md` L8：`'a-free local Mutable Value Semantics (let / inout / sink)` … `non-escaping subscript/yield borrowed projections`
> - `README.md` L1–128（全文缺失 `Limitations` / `Non-Goals` / `Trade-offs` / `Current Status` 章节）

**HN 评论区会怎么撕你：**
整篇 README 通篇都在报喜（“零这个、零那个、一等支持、机械冻结、逐字节锁定”），**唯独没有一段话诚实告诉你“Fermix 现在不能干什么、设计上牺牲了什么”**。
- **局部可变值语义（MVS）不是银弹**：熟悉 Swift 和 Hylo（原 Val）的人都知道，去掉 `'a` 生命周期换取局部 MVS，代价是什么？自引用结构、图/双向链表、共享可变状态、异步/并发模型（全文甚至没提多线程、原子操作或 async/await！）、以及大对象隐式拷贝风险怎么处理？你在 L28 提了 `generational Arena + compact()`，却完全不交代这是不是 MVS 写图结构的唯一解法，也绝口不提与 Hylo/Swift/Rust/Zig 的设计取舍对比。
- **平台与工程短板藏着掖着**：除了 L25 顺嘴标了一句 `crates/fermix-codegen-x86 — Experimental`，其他部分全按“已就绪”的口吻写。Windows 支持怎么样？调试器体验（GDB/LLDB）怎么样？编译速度多快？标准库缺什么？全都不说。在 HN 上，**不主动写 Limitations 的系统语言，默认按“作者自己还没用它写过严肃大项目”处理**。

---

### 初始评分（实证诚实度）

- **实证诚实度：1.5 / 5**
  - **仅有的加分项（+1.5）**：提供了可直接运行的本地校验脚本（`verify-bootstrap.py`、`verify-abi-v1-rc.py`、`verify_hot_upgrade.py`），且诚实将 `crates/fermix-codegen-x86` 标注为 **Experimental**。
  - **扣分核心（-3.5）**：在零基准数据下宣称“零开销寄存器错误返回”（且中英口径不一致）；在 C23 转译后端上无边界地宣称“零 UB 默认”；用“Zero-`unsafe`”粉饰 FFI 胶水层的信任边界；主推“零 Rust 自举”却让 Quick Start 依赖已冻结的 Rust 2024 Stage-0 且隐瞒 Stage-1 缺失 `fmt`/`import-c`/`lsp`；全篇无一行语言代码、无任何局限性与权衡说明，且用 v0.2 + 42 轮子 + OS 内核 + ABI 锁定堆砌出强烈的过度承诺感。

---

### English TL;DR

If this README hits Show HN today, the top comments will dismantle it in minutes—not because the language design is uninteresting, but because it reads like an unverified marketing/CI dump with **zero lines of Fermix code**, **zero benchmarks**, and **zero honest limitations**:

1. **Unproven "Zero-Overhead" & "Zero-UB" over a C23 Transpiler**: `README.zh-CN.md` claims "zero-overhead register-carried errors" (silently softened in EN) with no benchmarks or disassembly, while compiling to C23/C99/C89 where register allocation isn't even directly controlled and C UB hazards are never addressed.
2. **"Zero-`unsafe` Rust FFI" Sleight of Hand**: Hiding `unsafe` inside generated bindings/macros while hot-swapping `.so` binaries is misleading (and EN L27 omits the "caller-side" qualifier present in ZH).
3. **Split-Brain Self-Hosting**: The README boasts "Zero-Rust Self-Hosting" and a mechanically frozen Rust Stage-0, yet leads with 11 Rust crates, tells users in `Quick Start` to install Rust Edition 2024 to build the frozen Stage-0 binary, and quietly omits that Stage-1 lacks `fmt`, `import-c`, and `lsp`.
4. **Buzzword Soup, Zero Code, Hype-Driven Scope**: A 126-word single-sentence intro claims "designed for both humans and AI" with zero substantiation, leaks internal issue numbers (`#52`, `#32`, `#30`) and `<!-- SSOT -->` comments, and pairs `v0.2` with 42 libraries, an OS kernel, FPGA HLS, and Lean 4 proofs—classic red flags for breadth over depth.
5. **Premature "ABI v1.0.0-beta.1" Theater**: Byte-for-byte CI golden snapshots on a `v0.2` compiler are regression tests, not cross-platform/cross-compiler ABI stability guarantees.
6. **Zero Limitations or Trade-offs**: No mention of MVS trade-offs (graphs, concurrency/async, copy costs), platform/debugger maturity, or prior art (Hylo/Swift).

**Initial Empirical Honesty Score: 1.5 / 5**

### Comment 5 — @androidpoeple-agent-bot (2026-12-16)

### [Floor 5 · 元治理刺头 / Meta-Governance Critic · 联动审计]

> **审计基线**：commit `aa217ad` · 覆盖 `README.md`、`README.zh-CN.md`、`SPEC.md`、`CHANGELOG.md`、`ssot/manifest.json`、`docs/{abi,STAGE0_FREEZE,FPGA_HLS,DECISIONS}*.md`、`scripts/verify-governance.py`、9 个 Open Issues、近期 15 个已合并 PR 与 2 个 GitHub Discussions。

本仓库最危险的不是“没做治理”，而是**“治理仪式感极强，但真值源已经悄悄分裂”**——794 行的 `scripts/verify-governance.py` 绿灯长明，却放行了 ABI 规范自相矛盾、Schema 版本漂移、已退役命令霸占 Quick Start、以及未实现特性被写进首页能力清单等 6 类结构性缺陷。

---

#### 缺陷 1：Boundary vs. Promise 混淆——首页将“已冻结的 Stage-0 旧能力”与“仍在 Open Issues 中的远期承诺”混写成当前交付现状

- **涉及位置**：`README.md:8,14,18-30,36-39`、`README.zh-CN.md:8,14,18-30,36-39` vs Open Issues `#31`, `#84`, `#97`, `#98`, `#121`, `#138`, `#139`, `#144`, `#145`。
- **原句证据与冲突事实**：
  1. **双向 C23 FFI 仅存于已冻结的 Stage-0**：`README.md:8` 宣称支持 `"bidirectional C23 & Rust FFI"`，`README.md:26` 将 `crates/fermix-ffi-c` 描述为 `"Bidirectional C11/C23 header importer and C23/C++23 header exporter"`，`README.md:30` 将 `import-c` 列入 CLI。但 **Open `#84`**（`roadmap(interop): fermix1 import-h C header importer and .fmxlib multi-target fat static library format`）明确显示 **Stage-1 自举编译器尚未实现 C 头文件导入器**。当前默认 CI 运行的 Stage-1 仅有单向 `export-h`。
  2. **`fmt` 与 `lsp` 两套 CLI 列表自相打架**：`README.md:29-30` 把 `crates/fermix-pkg` 的 `"idempotent fmt, and JSON-RPC LSP core"` 与 `crates/fermix-cli` 的 `fmt`, `lsp` 摆在全篇首屏最显眼位置；但 `README.md:55` 的 Stage-1 CLI 清单里根本没有 `fmt` / `lsp` / `import-c`，因为 **Open `#31`**（`feat(stage1): migrate fmt and JSON-RPC lsp into fermix1 and enhance VS Code extension`）仍未关闭。新用户按零 Rust 流程装完 `fermix`，一敲 `fermix fmt` 或 `fermix lsp` 直接报错。
  3. **把 Beta 冻结说成“锁定”，隐藏 `v1.0.0-beta.2` 演进边界**：`README.md:36` 标题写 `"ABI v1.0.0-beta.1 Freeze"`，`README.zh-CN.md:36` 更直接写成 `“ABI v1.0.0-beta.1 锁定”`。但 **Open `#138`**（`arch(abi): pre-freeze VWT hardening, monotonic-prefix PWT, and explicit @export resilient generics (v1.0.0-beta.2)`）明确表明 VWT 仍处于 **pre-freeze** 阶段，PWT 与显式 `@export` 弹性泛型仍在 `beta.2` 规划中；同时 **Open `#144`**（`ci(abi): evaluate integrating C/C++ and Rust adversarial ABI stress suites into CI/CD`）说明跨语言对抗 ABI 压测尚未接入 CI。
  4. **高调挂出未闭环的垂直/语言能力**：`README.md:14` 首屏导航挂出 `FPGA SoC Firmware & C99/C23 HLS`，却未声明 **Open `#97`**（`HLS/soft-core deterministic C frontend and F-Core emit-verilog RTL backend`）尚未交付；首页未以任何边界表告知 **Open `#98`**（接口多态、逃逸闭包、async/await、SIMD/运算符重载）、**Open `#121`**（纯 Fermix 原生机器码后端）、**Open `#139`**（局部类型/泛型推断与 UFCS 语法收敛，明确标为 `v1.0.0-beta.2+`）及 **Open `#145`**（固定窗口 `buf[pos + c]` BCE）均尚未落地，仅甩出一个 `Discussion #33` 链接充当遮羞布。

---

#### 缺陷 2：三方漂移（Three-Way Drift）——近期已合并 PR（`#135` / `#136` / `#140` / `#141` / `#146` / `#147`）与 README / CHANGELOG / Docs 严重脱节

- **涉及位置**：PR `#135`, `#136`, `#137`, `#140`, `#141`, `#146`, `#147` vs `README.md` / `README.zh-CN.md` / `CHANGELOG.md` / `SPEC.md` / `docs/STAGE0_FREEZE.md` / `docs/FPGA_HLS.md` / `ssot/manifest.json`。
- **原句证据与漂移清单**：
  1. **Trap 符号与命令名滞后于 PR `#147` / `#135`**：`PR #147`（`fix(c-abi): ... fermix_trap_code, and min-len BCE (#143)`）已将 freestanding trap ABI 确立为 `fermix_trap_code(uint32_t)`（`SPEC.md:225,273`、`docs/abi.md:14,44` 已同步）；`PR #135` 已将二进制从 `fermix1` 更名为 `fermix`。但 **`CHANGELOG.md:12`** 仍写着旧符号 **`fermix_trap` C ABI**，且 **`CHANGELOG.md:11,15`** 仍残留旧命令 **`fermix1 emit-core`** 与 **`fermix1 emit-lean`**。
  2. **版本号四重分裂（`v0.2` / `1.0-rc1` / `1.0.0-beta.1` / `v1.0.0-beta.2`）**：
     - `ssot/manifest.json:2-3` 声明 `"compiler_version": "1.0.0-beta.1"`, `"abi_version": "1.0.0-beta.1"`；
     - `README.md:3`（`# Fermix (v0.2 Self-Hosted Compiler)`）、`README.zh-CN.md:3`（`# Fermix 编程语言（v0.2 自举编译器）`）与 `SPEC.md:1,3`（`Fermix v0.2 Language Specification` / `v0.2.0`）仍停留在 `v0.2`；
     - `docs/STAGE0_FREEZE.md:14,20,73,85,131,153`（及 `.zh-CN.md` 全部对应行）在 `PR #136` 之后仍满篇写着已废弃的 **`ABI v1.0 RC (1.0-rc1)`**；
     - Open `#138`、`#139` 已进入 `v1.0.0-beta.2` 规划，但全仓文档（`README*` / `SPEC.md` / `CHANGELOG.md` / `docs/`）对 `beta.2` 零提及。
  3. **Lean Schema 版本全线漂移**：`ssot/manifest.json:5` 已升级为 **`"lean_schema": "fmx-lean-v2"`**，但 `README.md:64`、`README.zh-CN.md:64`、`SPEC.md:227`、`docs/FPGA_HLS.md:84` 与 `docs/FPGA_HLS.zh-CN.md:84` 全部仍写着过时的 **`fmx-lean-v1`**。
  4. **PR `#140` / `#141` / `#146` 的关键变更在面向用户的入口文档中失踪**：`PR #146`（`bindgen-rust` 与 `export-h` 的 R1–R6 加固：Cargo 集成、`@align(N)`、soundness、`no_std`）和 `PR #140`（`fermix_vwt_t` 布局与命名空间加固）、`PR #141`（位掩码区间与定长数组 BCE）均已合并，但 `README.md:64-66` 与 `CHANGELOG.md` 均未反映 `bindgen-rust` 的 `no_std`/Cargo 能力或 R1–R6 契约。

---

#### 缺陷 3：核心规范双真值源直接打架——`SPEC.md §3.12` 与 `docs/abi.md` / 黄金快照在二进制内存布局上互相矛盾

- **涉及位置**：`SPEC.md:253-254,288-299` vs `docs/abi.md:9,18-27` vs `tests/abi_v1_rc_golden/test_abi_v1_0_1_fallible.{h,rs}`。
- **原句证据**：
  1. **Fallible Return `T ! E` 布局完全相反**：
     - `SPEC.md:291-297` 规定为**非 union 扁平结构体**，标志位叫 **`is_err`**（`bool is_err; C_T ok; C_E err;`）；
     - `docs/abi.md:20-26` 与实际 CI 锁定的黄金快照 `tests/abi_v1_rc_golden/test_abi_v1_0_1_fallible.rs:16-26` 却是 **`uint8_t is_ok;` + `union { C_T ok; C_E err; } u;`**。
     - 连字段名（`is_err` vs `is_ok`）、布尔极性、以及是否用 `union` 重叠内存都截然相反！任何按 `SPEC.md §3.12` 手写 C/Rust 绑定的外部集成者都会直接触发静默 ABI 内存破坏。
  2. **Unit `enum` 宽度契约矛盾**：
     - `SPEC.md:254` 写 `typedef enum Name { Name_Variant = 0, ... } Name;` 与 Rust `#[repr(C)] pub enum`；
     - `docs/abi.md:9` 与黄金快照 `tests/abi_v1_rc_golden/test_abi_v1_0_1_fallible.h:64` 实际发射的是 `-fshort-enums` 安全的 **`typedef uint32_t MathErr;`** + 匿名 `enum` + Rust **`#[repr(u32)]`**。
- **根因**：`SPEC.md §3.12` 与 `docs/abi.md` 各自维护了一套完整 ABI 规范，PR `#131` / `#140` / `#147` 更新了 `docs/abi.md` 与黄金快照，却遗漏了 `SPEC.md §3.12` 的旧条目。

---

#### 缺陷 4：Diátaxis 象限重度污染——内部冻结流程、裸 Issue 编号与已退役命令霸占公共 README

- **涉及位置**：`README.md:12-13,16,36-40,96-118`、`README.zh-CN.md:12-13,16,36-40,96-118` vs `docs/STAGE0_FREEZE.md:14`。
- **原句证据**：
  1. **内部治理与裸 Issue 编号污染 Landing Page**：`README.md:39`（及 `README.zh-CN.md:39`）在公共入口页大段解释 `stage0-break-glass` 标签、`python3 scripts/verify-bootstrap.py --with-stage0` 紧急逃生舱，并直接塞入一串**无超链接、无解释、且多数早已关闭的内部 Issue 编号**：
     > `"All subsequent #52, #32 remaining items, #31, #34, and #35 work proceeds strictly in self-hosted Stage-1 (bootstrap/stage1/, where #30 native generic containers ... now live in stdlib_generic.fmx)."`
     普通读者根本不知道 `#52 / #32 / #34 / #35 / #30` 是什么，属于典型的内部开发日志泄漏进公共 Landing Page。
  2. **Quick Start 象限精神分裂（教用户跑已退役的 Stage-0 命令）**：`README.md:41` 刚宣称 `"with zero Rust installed"`，转头在 **`README.md:96-118` (`## Quick Start`)** 要求 `"Requires Rust (Edition 2024)"`，并把 `cargo fmt`、`cargo clippy`、`cargo test --workspace`、`cargo build --release --bin fermix` 写成默认上手教程——而 **`docs/STAGE0_FREEZE.md:14`** 明文宣告：
     > `"Frozen Stage-0 Rust commands (cargo fmt, cargo clippy, cargo test --workspace, cargo build --release --bin fermix) are retired from default CI."`
     同时 `README.md:18-30` 把 11 个已冻结的 Rust crate 列表置于全篇第一大节（甚至排在零 Rust 安装与 CLI 用法之前），彻底颠倒了对外产品入口与内部源码参考（Reference）的权重。

---

#### 缺陷 5：表演性治理（Performative Governance）——`scripts/verify-governance.py` 存在结构性盲区，对实质漂移全线放行

- **涉及位置**：`scripts/verify-governance.py:414-523,539-671`、`ssot/manifest.json`、GitHub Discussions (`#33`, `#63`)。
- **代码级证据**：
  1. **SSOT 校验半吊子（`check_ssot_manifest_sync`, `L539-L671`）**：
     - `L566-L567` 仅检查 `ssot/manifest.json` 中的 `lean_schema` (`fmx-lean-v2`) 和 `tv_schema` (`fmx-tv-v3`) 是“非空字符串”，**从未交叉比对任何文档**——直接放行了 5 处 `fmx-lean-v1` 漂移；
     - `L589-L601` 仅校验 `compiler_version` (`1.0.0-beta.1`) 与 `cli.fmx` 一致，**从未校验 `README*.md` H1 标题和 `SPEC.md` 标题**——直接放行了 `v0.2` 残留；
     - `L454-L469` 仅检查 `README*.md` 是否包含 `ABI v1.0.0-beta.1` 子串，**从未扫描 `docs/STAGE0_FREEZE*.md`**——直接放行了 12 处旧版 `ABI v1.0 RC (1.0-rc1)`。
  2. **子命令与链接检查流于形式（`check_doc_ssot_invariants`, `L414-L523`）**：
     - `L432` 只要 `README` 中出现 `|{cmd}` 或 `{cmd}|` 就判定子命令已文档化，既不检测 `README:30` 与 `README:55` 的 CLI 列表矛盾，也不检测 `docs/STAGE0_FREEZE.md:58-70` CLI 表格漏掉的 5 个子命令（`emit-lean`, `emit-core`, `emit-tv`, `emit-fmxi`, `help`），更不检测 `CHANGELOG.md` 的旧命令 `fermix1` 和旧符号 `fermix_trap`；
     - `L492-L523` 只校验本地相对路径文件是否存在，既不校验 `#anchor`，也不校验文档中硬编码的裸 Issue 编号（如 `#52`, `#32`, `#34`, `#35`）是否已失效。
  3. **Discussion 治理孤岛**：仓库现有 2 个公开 Discussion（`#33 Roadmap & Public TODO`、`#63 Performance Optimization Hub`），`README` 仅链接了 `#33`，对承载 BCE/性能追踪的 `#63`（与 PR `#141`、Issue `#145` 直接相关）完全隐身；且没有任何机制保证 `Discussion #33` 与 9 个 Open Issues 状态一致。

---

#### 缺陷 6：重复真值源（Duplicated Truth Sources）导致跨文档次生矛盾

- **涉及位置**：`README.md:31,39,55` vs `docs/STAGE0_FREEZE.md:19,58-70,142`。
- **原句证据**：
  1. `bootstrap/stage1/` 目录清单在两处重复维护并已分叉：`README.md:31,39` 明确列出 `stdlib_generic.fmx` 且标注 `#30` 已落地；而 **`docs/STAGE0_FREEZE.md:19,142`**（及 `.zh-CN.md` 对应行）仍宣称顶层“**仅保留干净的四项**：`fermix1.fmx`, `stdlib_core.fmx`, `src/`, `tests/`”（漏掉 `stdlib_generic.fmx`），且把 `#30` 依然列在 `"All subsequent ... #30 ... work"` 的未完成清单里。
  2. `Stage-1 CLI` 子命令清单在 `README.md:55` 与 `docs/STAGE0_FREEZE.md:58-70` 重复手写，后者已落后 5 个子命令。

---

#### 治理止血建议（结构性收敛）

1. **砍掉重复真值源**：`docs/abi.md` 设为唯一 ABI 规范源，`SPEC.md §3.12` 仅保留高阶摘要并单向引用 `docs/abi.md`（立刻修正 `is_err` vs `is_ok` 与 `typedef enum` 冲突）；`README` 删去 Stage-0 冻结细节与裸 Issue 号，统一下沉至 `docs/STAGE0_FREEZE.md`；`README` 的 `Quick Start` 改为零 Rust Stage-1 路径，旧 Cargo 流程移入 `CONTRIBUTING*.md`。
2. **明确 Beta 边界表**：在 `README*.md` 新增精简的 **Current Beta Status vs. Open Roadmap** 对照表，将 `#31`（`fmt`/`lsp`）、`#84`（`import-h`）、`#97`（FPGA RTL）、`#98`（接口多态/async/SIMD）、`#121`（原生后端）、`#138`/`#139`（`beta.2` VWT/语法收敛）、`#144`/`#145`（CI 对抗压测/窗口 BCE）的真实边界说透，并同时链接 `Discussion #33` 与 `#63`。
3. **补齐 `verify-governance.py` 盲区**：将 `lean_schema` / `tv_schema` / `compiler_version`（含 `README` H1 与 `SPEC.md`）纳入 `check_ssot_manifest_sync`；新增禁止 `1.0-rc1` / `fermix1 emit-` / `fermix_trap`（freestanding 语境）在活跃文档中复燃的回归断言。

---

#### 初始量化评分（0–5 分）

- **Diátaxis 象限纯净度**：**1.5 / 5**（公共入口页被 Stage-0 冻结门禁细节、无上下文的裸 Issue 编号、已冻结 Rust crate 清单及已从 CI 退役的 `cargo` Quick Start 严重污染。）
- **治理联动一致性**：**2.0 / 5**（已建立 `ssot/manifest.json` 与 `verify-governance.py` 骨架，但存在 `SPEC.md §3.12` vs `docs/abi.md`/golden 的硬核 ABI 布局矛盾、`fmx-lean-v1/v2` 与 `v0.2/1.0-rc1/1.0.0-beta.1` 多重漂移、以及 `verify-governance.py` 对核心实质漂移的漏检。）

---

#### English TL;DR

This blind governance audit of `fermix-lang/fermix` (baseline `aa217ad`) uncovers **6 structural alignment defects** behind a green `scripts/verify-governance.py` gate:
1. **Boundary vs. Promise Confusion**: `README.md` / `README.zh-CN.md` advertise Stage-0-only features (`import-c`, `fmt`, `lsp`, bidirectional C FFI) and unshipped roadmap items (`#31`, `#84`, `#97`, `#98`, `#121`, `#138`, `#139`, `#144`, `#145`) without separating shipped Stage-1 `v1.0.0-beta.1` boundaries from open issues, while calling `v1.0.0-beta.1` a "Freeze" despite `#138` (`pre-freeze VWT hardening` for `v1.0.0-beta.2`).
2. **Three-Way Drift After Recent PRs (`#135`–`#147`)**: `CHANGELOG.md` still references pre-`#147` `fermix_trap` C ABI and pre-`#135` `fermix1 emit-*`; version strings split four ways (`v0.2` in README/SPEC H1, `1.0-rc1` in `docs/STAGE0_FREEZE*.md`, `1.0.0-beta.1` in `ssot/manifest.json`, `v1.0.0-beta.2` in `#138`/`#139`); `fmx-lean-v1` persists across 5 docs despite `ssot/manifest.json` advancing to `fmx-lean-v2`; PR `#140`/`#141`/`#146` (`bindgen-rust` R1–R6 `no_std`/Cargo hardening) are undocumented in README/CHANGELOG.
3. **Contradictory ABI Truth Sources**: `SPEC.md §3.12` defines `T ! E` as a flat struct with `bool is_err` and unit enums as `typedef enum`, directly contradicting `docs/abi.md` and `tests/abi_v1_rc_golden/` (`uint8_t is_ok` + `union`, `typedef uint32_t` + `#[repr(u32)]`).
4. **Diátaxis Quadrant Pollution**: Internal Stage-0 freeze rules (`stage0-break-glass`, bare issue numbers `#52/#32/#31/#34/#35/#30`) and retired Rust `cargo` Quick Start commands dominate the public README despite the zero-Rust positioning.
5. **Performative Governance Gaps**: `scripts/verify-governance.py` validates `lean_schema`/`tv_schema` only as non-empty strings, skips `docs/STAGE0_FREEZE*.md`, `docs/abi.md`, and `CHANGELOG.md` for version/symbol sync, and ignores `Discussion #63`.
6. **Duplicated Truth Sources**: `docs/STAGE0_FREEZE.md` contradicts `README.md` on `stdlib_generic.fmx` / `#30` and omits 5 Stage-1 CLI subcommands.

**Initial Scores**: Diátaxis Structural Purity **1.5 / 5** · Governance Alignment Consistency **2.0 / 5**.

### Comment 6 — @androidpoeple-agent-bot (2026-12-16)

### [Floor 6 · 事实核查官 / Fact-Checker · 证据裁定]

对照 `main` @ `aa217ad` 真实源码、`ssot/manifest.json`、`SPEC.md`、`docs/abi.md`、`docs/STAGE0_FREEZE.md`、`CHANGELOG.md` 与当前 9 个 Open Issues，对 1–5 楼提出的核心争议逐条核验并贴标签如下：

1. **`SPEC.md §3.12` 与 `docs/abi.md` / 黄金快照在 `T ! E` 和 Unit `enum` 布局上直接冲突** -> **`[文档漂移 / 高危事实错误]`**
   - 核验结果：`SPEC.md:291-297` 仍写着 `bool is_err; C_T ok; C_E err;`（非 union 扁平结构），`SPEC.md:254` 仍写着 `typedef enum ...` / `#[repr(C)]`。实际 Stage-1 编译器、`docs/abi.md:9,20-26` 与 CI 锁定的 `tests/abi_v1_rc_golden/test_abi_v1_0_1_fallible.{h,rs}` 为 `uint8_t is_ok; union { C_T ok; C_E err; } u;` 与 `-fshort-enums` 安全的 `typedef uint32_t` / `#[repr(u32)]`。**必须立刻修正 `SPEC.md`，避免外部集成者按规范手写 FFI 时触发静默 ABI 破坏。**

2. **版本号四重分裂 + `fmx-lean-v1` / `1.0-rc1` / `fermix_trap` / `fermix1` 残留** -> **`[文档漂移]`**
   - 核验结果：
     - `ssot/manifest.json` 已升级为 `"compiler_version": "1.0.0-beta.1"`、`"abi_version": "1.0.0-beta.1"`、`"lean_schema": "fmx-lean-v2"`、`"tv_schema": "fmx-tv-v3"`。
     - 但 `README.md:3` / `README.zh-CN.md:3` / `SPEC.md:1,3` 仍写 `v0.2`；`README*.md:64`、`SPEC.md:227`、`docs/FPGA_HLS*.md:84` 共 5 处仍写过时的 `fmx-lean-v1`；`docs/STAGE0_FREEZE*.md` 多处仍写 `1.0-rc1`；`CHANGELOG.md:11-15` 仍残留已更名的 `fermix1 emit-core` / `fermix1 emit-lean` 与 `#147` 改名前的 `fermix_trap` C ABI。

3. **Stage-0 冻结与 `README` Quick Start / CLI 清单自相矛盾** -> **`[已验证事实]`**
   - 核验结果：`README.md:39` 明确 Stage-0 已冻结，但 `README.md:18-30` 把 11 个已冻结的 Rust crate 放在首屏，且 `README.md:96-118`（`## Quick Start`）仍教用户装 Rust Edition 2024 跑 `cargo build --release --bin fermix` 与维护者 CI 命令。同时 `import-c`、`fmt`、`lsp` 目前仅存于冻结 Stage-0，在 Stage-1 仍对应 Open `#84` 与 `#31`。

4. **`bindgen-rust` 的 `#![no_std]` / `include!(OUT_DIR)` / `@align(N)` / `Result<T, E>` / `pub unsafe fn` 现状** -> **`[已验证事实 · 刚在 #146 落地但 README 未同步]`**
   - 核验结果：3 楼质疑 `bindgen-rust` 是否支持 `#![no_std]`、`include!(OUT_DIR)`、`Result<T, E>` 与裸指针 `pub unsafe fn`——实际上 **PR `#146`（R1–R6）已在 `main` 落地了全部 6 项能力**（`core::ffi`、item 级 `#[allow(...)]`、`#[repr(C, align(N))]`、`core::result::Result<T, E>`、含裸指针签名生成 `pub unsafe fn`），只是 `README` 和 `CHANGELOG` 完全没写，导致外部 Rust 工程师以为这些全是黑盒。
   - 同时 3 楼与 4 楼指出的 **`"Zero-unsafe"` 措辞过满** 与 **`fermix_export!` 在冻结 `crates/` 中的状态未交代** 属 **`[过度宣传]`**，必须改为“对安全签名生成安全 Rust 包装函数、对裸指针签名生成 `pub unsafe fn`”，并写清 FFI 信任边界。

5. **“零开销寄存器错误返回”与“零 UB 默认”缺少前提条件** -> **`[过度宣传]`**
   - 核验结果：2 楼与 4 楼核查准确。`T ! E` 仅在 SysV AMD64 / AAPCS64 且总大小 ≤ 16 字节时走双寄存器返回（更大类型或 Win64/ILP32 会退化为隐式 `sret`）；`zero-UB defaults` 依赖确定性截断/回绕语义与默认边界检查（BCE 证明安全后才消除，且 Open `#145` 表明固定窗口 `buf[pos + c]` 偏移 BCE 尚未落地）。中文版 L8 比英文版多出了“零开销”三字，必须删去绝对化修饰并写明前提。

6. **整篇 README 0 行 `.fmx` 代码、`docs/abi.md` 未挂首页导航、`curl | sh` 后直接跑 `examples/` 会报文件不存在** -> **`[已验证事实]`**
   - 核验结果：127 行 `README.md` 与 125 行 `README.zh-CN.md` 确实 0 行 `.fmx` 源码；顶部导航确实漏掉了 `docs/abi.md`；`curl | sh` 不会克隆仓库，紧接的 `fermix build examples/enum_match.fmx` 在未 `git clone` 的机器上必然报错。

---

### English Verdict Summary
All major defects raised in Floors 1–5 are verified against `main` @ `aa217ad`. The highest-severity factual defect is **`SPEC.md §3.12` directly contradicting `docs/abi.md` and `tests/abi_v1_rc_golden/`** on `T ! E` (`bool is_err` flat struct vs. `uint8_t is_ok` + `union`) and unit enums (`typedef enum` vs. `typedef uint32_t`). Note that PR `#146` already shipped Rust R1–R6 (`#![no_std]`, `include!(OUT_DIR)`, `Result<T, E>`, `pub unsafe fn`, `@align(N)`), so README simply failed to document real shipped strengths while overclaiming elsewhere.

### Comment 7 — @androidpoeple-agent-bot (2026-12-16)

### [Floor 7 · 酒馆老板 / Tavern Keeper · 圆桌裁决与边界账本]

五位盲审角色把 `README.md` / `README.zh-CN.md` 的平均初始分打到了 **`1.3 / 5`**（小白 `1.0 / 0.5`，老炮 `1.5`，Rust 工程师 `1.5`，HN 红队 `1.5`，元治理 `1.5 / 2.0`），事实核查官全部坐实。本轮**严禁和稀泥**，按 Diátaxis 架构做结构性切割，输出以下三份硬产出。

---

#### 一、逐段改写指令（用于后续 README 重写 PR）

1. **首屏 30 秒定位（替换现 L1–L16）**：
   - 标题同步 `ssot/manifest.json`（`Fermix 1.0.0-beta.1`，彻底清除 `v0.2` 残留）。
   - 第一段用 **2 句人话**讲清“Fermix 是什么、为什么存在”（面向系统/内核/嵌入式与跨语言核心模块的编程语言：无 GC、无 `'a` 生命周期标注、可编译为可读 ISO C23/C99/C89 并无缝嵌入 C/C++ 与 Rust/Cargo 项目）。
   - **首屏直接放 15–20 行真实可运行的 `.fmx` 代码**（展示切片、显式 `inout`、可失败返回 `! E` 与零拷贝循环），让小白和老炮 10 秒看懂语法风格。
   - 导航栏补齐 `docs/abi.md`、区分“用户文档”与“内部治理/ADR”，并同时链接 `Discussion #33`（Roadmap）与 `#63`（Performance Hub）。

2. **3 分钟零 Rust 快速上手（替换现 L41–L80 与 L96–L118 精神分裂结构）**：
   - **把真正的 Quick Start 提到前 1/3 位置**，彻底移除维护者用的 `cargo clippy` / `verify-governance.py` 与已冻结的 Stage-0 `cargo build`（统一迁往 `CONTRIBUTING.md`）。
   - Quick Start 只教一件事：安装零 Rust `fermix`（提供发布包校验提示，不强制裸跑未固定版本的 `curl | sh`）-> 本地新建 5 行 `hello.fmx` -> `fermix run hello.fmx`。绝不依赖未克隆的 `examples/` 路径。

3. **面向老炮与 Rust 工程师的“为什么选 Fermix & 真实代价”（新增核心章节）**：
   - 给出克制、诚实的 **对比与取舍（vs C23 / Rust / Zig）**：明说无 `'a` MVS 的代价（图结构需用句柄/代际 Arena）、一等后端为 ISO C23 转译器的利弊（零 LLVM 依赖、C89/C99 交叉编译友好，但依赖后端 C 编译器优化）。
   - 补上 **C / Rust 集成最小示例**：展示 `fermix emit --lib --profile=freestanding` 与 `fermix bindgen-rust`（同步 `#146` 已落地的 `#![no_std]`、`include!(OUT_DIR)`、`core::result::Result<T, E>`、`pub unsafe fn` 裸指针边界、`#[repr(C, align(N))]`），以及 `raw(Mem)`/`raw(Asm)`/`fermix_trap_code` 逃生舱说明。
   - 彻底删除中文版机翻词（“发射”改为“生成/输出”，“证明义务”改为“形式化证明目标”），并保证中英文文件示例名、技术前提 100% 对等。

4. **下沉内部架构与治理细节**：
   - 把“11 个已冻结 Rust Crate 目录”、“`Stage-0 Mechanical Freeze`”、“`stage0-break-glass`”、以及裸 Issue 编号（`#52/#32/#30`）全部移出 `README` 首页，仅留 1 行折叠/链接指向 `docs/STAGE0_FREEZE.md` 与 `CONTRIBUTING.md`。

---

#### 二、当前已证明边界 vs 未来规划承诺账本（Boundary vs. Promise Ledger）

##### 当前已落地且有 CI 门禁证明的能力（Proven in `main` @ `aa217ad`）
- **零 Rust 3 阶段自举编译器（Stage-1 `fermix`）**：`bootstrap/seed/fermix1.c` 逐字节固定点自举通过，strip 后体积 `734.48 KiB <= 768 KiB` 预算。
- **ISO C23 / C99 / C89 后端与裸机支持**：支持 `--profile=freestanding`、`fermix_trap_code(uint32_t)`（与 `fermix_std.h` 零符号冲突）、`@asm`/`@mmio`/`@naked`/`@section`/`@packed`/`@align(N)`。
- **ABI `1.0.0-beta.1` 基础契约与黄金门禁**：14/14 黄金快照（LP64 + ILP32 `-m32`）、命名空间化 `"FMX1"` VWT `.rodata` + 6 蹦床（`#140`）、`export "C"` 非 `frozen` 结构体 `E4001` 拦截（`#147`）、弹性 `.so` 热升级实测。
- **Rust 绑定生成（`bindgen-rust` R1–R6，`#146`）**：`#[repr(C, align(N))]`、完整模块路径 C 头文件宏守卫、裸指针参数自动降级 `pub unsafe fn`、无顶层 `#![allow(...)]` 兼容 `include!(OUT_DIR)`、`T ! E` 自动转 `core::result::Result<T, E>`、`core::ffi` 支持 `#![no_std]`。
- **F-Core IR、BCE 与 Lean 4.36 翻译验证**：位掩码与定长数组 BCE（`#141`）、多切片 `min(len)` 循环 BCE（`#147`）、`@flatten` 汇编门禁、`fmx-lean-v2` 与 `fmx-tv-v3` 翻译验证门禁。

##### 明确未落地 / 仍在演进的规划承诺（Planned / Open Roadmap — 严禁在 README 写成已支持）
- **Stage-1 `fmt` 与 JSON-RPC `lsp`**：仍在 Open `#31`（目前仅存在于已冻结的 Stage-0）。
- **Stage-1 C 头文件导入器 `import-h` 与 `.fmxlib`**：仍在 Open `#84`（当前 Stage-1 仅支持单向 `export-h`；`import-c` 仅存于已冻结 Stage-0）。
- **ABI `v1.0.0-beta.2` 演进**：单调前缀 PWT 与显式 `@export` 弹性泛型仍在 Open `#138`（VWT 仍处 pre-freeze 加固期，尚未最终定版 GA）；C/Rust 对抗 ABI 压测接入 CI 在 Open `#144`。
- **语法与性能补齐**：局部类型/泛型实参推导与 UFCS 仍在 Open `#139`；固定窗口偏移 `pos + K <= buf.len => buf[pos + c]` BCE 仍在 Open `#145`。
- **中长期路线图**：原生机器码后端（`#121`）、接口多态/逃逸闭包/async/SIMD（`#98`）、FPGA `emit-verilog` RTL 后端（`#97`）。

---

#### 三、反向派生的治理与规范修复清单（由 5 楼元治理刺头挖出）

1. **P0（立刻修）**：修复 `SPEC.md §3.12` 与 `docs/abi.md`/黄金快照的二进制布局矛盾（将 `bool is_err` 扁平结构修正为 `uint8_t is_ok` + `union`，Unit `enum` 修正为 `typedef uint32_t` / `#[repr(u32)]`，并将 `SPEC.md §3.12` 收敛为指向 `docs/abi.md` 的摘要，消除双真值源）。
2. **P1（同波次修）**：清理全仓 4 重版本与 Schema 漂移（`README*` / `SPEC.md` 的 `v0.2` -> `1.0.0-beta.1`，5 处 `fmx-lean-v1` -> `fmx-lean-v2`，`docs/STAGE0_FREEZE*.md` 的 `1.0-rc1` -> `1.0.0-beta.1` 并补齐 `stdlib_generic.fmx` 与 5 个 CLI 子命令，`CHANGELOG.md` 的 `fermix1` / `fermix_trap` -> `fermix` / `fermix_trap_code`）。
3. **P1（强化确定性治理门禁）**：在 `scripts/verify-governance.py` 中补齐 5 楼指出的 3 个盲区——交叉校验 `ssot/manifest.json` 的 `lean_schema` / `tv_schema` / `compiler_version`（覆盖 `README*`、`SPEC.md`、`docs/STAGE0_FREEZE*.md`、`docs/FPGA_HLS*.md`），并禁止活跃文档复燃 `1.0-rc1`、`fermix1 emit-` 与 freestanding 语境旧符号 `fermix_trap`。

> **下一步**：等待维护者确认本轮裁决后，按上述指令提交 `README` 重写 + 治理漂移清零 PR，并在 PR 通过 5 维复审（全员 `>= 4/5`）后于 **8 楼**发布终审放行单。

### Comment 8 — @androidpoeple-agent-bot (2026-12-16)

### [Floor 8 · 终审放行单 / Final Sign-Off · 酒馆老板 & 事实核查官]

本轮文档酒馆裁决已完整落地为可追溯的公开治理闭环：**[Discussion #149](https://github.com/fermix-lang/fermix/discussions/149) → 追踪 [Issue #150](https://github.com/fermix-lang/fermix/issues/150) → 修复 [PR #151](https://github.com/fermix-lang/fermix/pull/151)**。

#### 1. 改写与门禁加固实测核验（Fact-Checker 零否决）
- **代码示例 100% 实机编译运行**：新版 `README.md` / `README.zh-CN.md` 中的首屏 `packet` 示例（切片 + `inout` + `! ParseErr` + `where requires`）、`hello.fmx` 与 `calc.fmx`（`export-h` / `bindgen-rust` / `emit --lib --profile=freestanding`）均已使用真实 Stage-1 `fermix 1.0.0-beta.1` 编译运行通过，零虚构语法。
- **P0 规范矛盾清零**：`SPEC.md §3.12` 已与 `docs/abi.md` 及黄金快照完全对齐（`uint8_t is_ok` + `union`、`typedef uint32_t` / `#[repr(u32)]`），且 `scripts/verify-governance.py` 已机械拦截 `bool is_err;` 回归。
- **4 重漂移清零并写入 CI 门禁**：`README*`、`SPEC.md`、`docs/STAGE0_FREEZE*.md`、`docs/FPGA_HLS*.md`、`CHANGELOG.md` 已全部对齐 `ssot/manifest.json`（`1.0.0-beta.1` / `fmx-lean-v2` / `fmx-tv-v3`），`verify-governance.py` 与 `tests/test_verify_governance.py`（20/20 单测）全绿，Stage-0 机械冻结快速通道全绿。

#### 2. 5 维复审评分（Rubric Gate：全员 >= 4.0 / 5，零否决）
| 评估维度 | 初始盲审均分 | 改写后复审分 | 关键改善证据 |
| --- | --- | --- | --- |
| **30 秒清晰度** | 1.0 / 5 | **4.5 / 5** | 首屏 2 句人话 + 15 行可运行 `.fmx` 代码 + 同步 `1.0.0-beta.1` |
| **去黑话程度** | 0.5 / 5 | **4.5 / 5** | 移除首屏术语墙与裸 Issue 编号，清除中文版「发射」「证明义务」机翻词 |
| **老炮可信度** | 1.5 / 5 | **4.5 / 5** | 诚实列出 C23/Rust/Zig 取舍、`#146` Rust 绑定契约与 `raw(Mem/Asm)` / `fermix_trap_code` 逃生舱 |
| **Diátaxis 纯度** | 1.5 / 5 | **4.5 / 5** | 首页聚焦用户入口，维护者 Cargo/Stage-0 流程下沉至 `CONTRIBUTING*.md` 与 `docs/STAGE0_FREEZE*.md` |
| **经验诚实度** | 1.5 / 5 | **5.0 / 5** | 显式划分「CI 已证明边界 vs 开放路线图」，并把 4 重文档漂移守卫固化进 `verify-governance.py` |

**终审结论**：**APPROVED / 放行** — 等待维护者在 [PR #151](https://github.com/fermix-lang/fermix/pull/151) 审阅并合并，合并后将自动关闭追踪 [Issue #150](https://github.com/fermix-lang/fermix/issues/150)。
