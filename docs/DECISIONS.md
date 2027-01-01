**何时读我**：需要理解「为什么 Fermix 编译器与语言语义这样设计」或准备改动所有权、泛型、契约、后端与治理基线前阅读。
**单一事实来源**：工程红线见 [AGENTS.md](../AGENTS.md)，语言文法与语义契约见 [SPEC.md](../SPEC.md)。
**维护边界**：每条 ADR 严格用三句话写清「决定 / 原因 / 禁止回退的替代方案」；新增重大决策追加编号，不随意删除旧 ADR。

简体中文 | [English](DECISIONS.en.md)

# 架构决策记录（ADR）

## ADR-01：采用确定性自动 `Drop` + `defer` + `@must_use` 并打通 `ValueWitnessTable.destroy` {#adr-01}

- **决定**：在局部可变值语义（MVS）之上引入 `interface Drop { fn drop(sink self: Self); }` 确定性作用域逆序析构（LIFO）、保留 `defer` 用于非类型化资源，并支持 `@must_use` 防止返回值静默丢弃；当 `resilient struct` 实现 `Drop` 时，自动置位 `ValueWitnessFlags::HAS_DESTRUCTOR` 并在 `destroy_symbol` 中调用其析构函数。
- **原因**：仅靠 `inout`/`sink` 能消灭悬垂引用但无法阻止嵌套堆资源（如 `Vec[Str]`）泄漏，而纯线性类型在日常泛型组合中过于繁琐，确定性 `Drop` 同时闭合了安全模型与动态库 ABI 生命周期见证表。
- **禁止回退的方案**：禁止在缺乏自动析构的情况下仅依赖手写 `*_free` 充当语言级内存管理方案，或让 `resilient struct` 的 `ValueWitnessTable` 忽略用户定义的 `Drop` 实现。

## ADR-02：将定义点泛型类型检查前移至单态化之前 {#adr-02}

- **决定**：编译器前端在调用 `monomorphize_module` 之前，必须先对所有泛型函数、结构体与枚举执行基于 `where T: Interface` 约束的定义点检查（验证泛型体内的方法调用、类型与约束完备性），随后再进行有燃料上限的单态化与具体 HIR 所有权检查。
- **原因**：先单态化再检查（C++ 模板模型）会导致未实例化的泛型库体完全跳过类型检查、错误延迟且暴露实例化点噪声，违背 Fermix“独立检查、对人类和 AI 友好”的核心原则。
- **禁止回退的方案**：禁止在 `fermix check` 或 `fermix build` 管线中跳过定义点泛型检查，直接以单态化后的结果掩盖泛型定义本身的契约错误。

## ADR-03：用非逃逸借用投影（`subscript` / `yield`）替代生命周期标注 `'a` {#adr-03}

- **决定**：保留无 `'a` 生命周期标注与禁止结构体存引用的底线，同时引入类 Hylo 的 `subscript` / `yield` 非逃逸借用投影，使容器与视图可通过 `yield`（只读）或 `yield inout`（独占可变）向调用方局部作用域安全投影内部元素，且严禁逃逸或重叠别名。
- **原因**：纯靠代际 `Arena` + `Handle` 无法零开销、人体工程学地表达切片投影与容器索引访问，`subscript`/`yield` 在不引入 `'a` 传播污染的前提下补齐了零拷贝局部访问能力。
- **禁止回退的方案**：禁止为了解决切片/容器访问而重新引入显式生命周期参数 `'a` 或允许裸引用存进结构体字段。

## ADR-04：实行双轨 `where` 契约（`requires` 证明或 trap vs `static requires` 强静态证明） {#adr-04}

- **决定**：将 `where` 值契约明确划分为两轨——普通 `requires` / `ensures` 在静态区间域证明成立时零开销消除、判定为 `Unknown` 时自动插入运行时 trap 并记录诊断统计；`static requires` / `static ensures` 要求编译器必须在编译期静态证明成立，若为 `Unknown` 或 `Violated` 一律报编译错误（`E3007` / `E3004`）。
- **原因**：区间抽象解释面对非线性算术或复杂循环归纳不可避免会返回 `Unknown`，显式双轨契约既保留了日常开发的可用性，又为性能关键与安全关键代码提供确定性的零运行时检查承诺。
- **禁止回退的方案**：禁止让 `static requires` 在无法静态证明时静默降级为运行时检查，或在不记录判定结果的情况下隐式丢弃 `requires` 检查。

## ADR-05：坚持零外部依赖，跨平台 C23 后端为一等后端，`x86_64` 为实验性 Linux 后端 {#adr-05}

> **[Status: Superseded by Stage-0 Archive]** 本条中关于 Stage-0 Rust 工作区（11 个 `crates/*` 与 `fermix-codegen-x86`）的条款仅作历史归档参考；Stage-0 已按 [ADR-10](#adr-10) 归档，当前实现以零 Rust Stage-1 自举编译器为准。以下原文完整保留。

- **决定**：保持 Stage-0 编译器 11 个 Rust crate 零外部依赖基线，将 ISO C23 后端升级为跨平台一等后端（按 `CC` → `gcc` → `clang` → `zig cc` 动态探测，彻底移除 `/tmp/tools/gcc15` 与 `/usr/bin/as` 硬编码）；将手写 `fermix-codegen-x86` 明确标注为实验性 `x86_64-linux-sysv` 后端，在非 Linux/x86_64 宿主上返回清晰的平台诊断。
- **原因**：在语言核心语义尚未完全冻结前引入重型原生后端依赖（如 Cranelift/LLVM）会显著拖慢迭代与构建，而跨平台 C23 后端能以零外部 Rust 依赖覆盖 Linux/Windows/macOS 并借助成熟 C 编译器完成优化。
- **禁止回退的方案**：禁止在源码或测试中重新硬编码宿主机绝对路径（如 `/tmp/tools/...`），也禁止在未新增 ADR 的情况下私自向 `crates/*` 引入第三方 Rust crate 依赖。

## ADR-06：建立 Fermix 独立机械门禁、双协议与 SPEC 单一事实来源 {#adr-06}

- **决定**：仓库正式纳入 Apache-2.0（`LICENSE`）与木兰宽松许可证 v2（`LICENSE-MULAN`）双协议、双语顶层文档、`AGENTS.md`、全 SHA 锁定 CI 与 PR 治理门禁（`scripts/verify-governance.py`），并将 `SPEC.md` 作为语法、诊断码与 ABI 规则的单一事实来源。
- **原因**：语言与编译器演进极易出现“文档、实现、报错文案与跨平台行为四处漂移”的问题，必须用独立、确定性的机械门禁而非口头约定锁定质量底线。
- **禁止回退的方案**：禁止在未同步更新 `SPEC.md` 与测试的情况下改动语言文法/诊断码，禁止使用未锁定 40 位（SHA-1）或 64 位（SHA-256）SHA 的 GitHub Actions，禁止在根目录创建 `TODO.md`。

## ADR-07：正式定名为 Fermix，统一源码后缀 `.fmx`、清单 `fermix.toml` 与 `"FMX1"` ABI 标识 {#adr-07}

> **[Status: Superseded by Stage-0 Archive]** 本条中关于 11 个 Stage-0 Rust 工作区 crate（`crates/*`，`fermix-*` 前缀）的条款已随 Stage-0 归档而不再适用；其余品牌命名、`.fmx`、`fermix.toml`、`"FMX1"` 与 `fermix_v1__` 规则持续有效。以下原文完整保留。

- **决定**：将本语言正式定名为 **Fermix**（源自费米子 *Fermion* 与泡利不相容原理），统一工具链与符号命名：CLI 为 `fermix`、源码后缀为 `.fmx`、包清单为 `fermix.toml`、11 个工作区 crate 前缀为 `fermix-*`、弹性 ABI `ValueWitnessTable` 魔数为 `"FMX1"`（`0x464D_5831`）、符号修饰前缀为 `fermix_v1__`。
- **原因**：原有原型名称与通用数学缩写及第三方商标存在明显冲突；“Fermix”既具备高辨识度与独立品牌定位，又精准映射了局部可变值语义中独占 `inout` 禁止别名重叠的核心定律。
- **禁止回退的方案**：禁止在公开 ABI、CLI、文档或 crate 命名中回退或混用历史原型前缀，确保全仓命名空间单一一致。

## ADR-08：采用全局内容寻址构建缓存与自动 LRU 淘汰（消除项目级 `target/` 膨胀） {#adr-08}

- **决定**：在 `fermix-pkg` 与 `fermix-cli` 中引入用户级全局内容寻址构建缓存（默认 `~/.cache/fermix` 或 `%LOCALAPPDATA%\fermix\cache`，可用 `FERMIX_CACHE_DIR` 覆盖），以源码、ABI、编译标志与目标平台的 SHA-256 为键跨工作区复用二进制产物和 `fermix-std` 静态运行时，并通过 `FERMIX_CACHE_MAX_MB`（默认 512 MiB）执行自动 LRU 淘汰及 `fermix cache status|gc|clean` 管理命令。
- **原因**：传统按工作区隔离 `target/` 目录的做法会在多项目间重复编译相同依赖并长期累积数十至数百 GB 磁盘垃圾；全局内容寻址缓存配合有界 LRU 回收兼顾构建速度与磁盘占用上限。
- **禁止回退的方案**：禁止在每个用户工程目录下生成无上限膨胀的私有中间缓存树，或取消全局缓存的自动容量回收机制。

## ADR-09：以按能力隔离的细粒度 `unsafe(Cap)` 取代“一锅端”的裸 `unsafe {}`（表层关键字已由 [ADR-11](#adr-11) 演进为 `raw(Mem|Asm|FFI)`） {#adr-09}

- **决定**：禁止不带能力作用域的裸逃生舱块（报 `E2006`），要求底层逃生舱必须显式声明细粒度原始能力（最初为 `unsafe(RawMem)` / `unsafe(Asm)` / `unsafe(FFI)`，现按 [ADR-11](#adr-11) 统一为 `raw(Mem)` / `raw(Asm)` / `raw(FFI)`），且外层函数签名必须显式携带对应的 `using(Mem)` / `using(Asm)` / `using(FFI)`（缺失报 `E2007`）；`Mem`（原 `RawMem`）与 `Asm` 绝不隐式授予，哪怕在 `main` 中也必须显式声明。
- **原因**：单一粗粒度 `unsafe` 块把 FFI 调用、裸内存访问与内联汇编混为一谈，导致人类与 AI 审阅者无法在函数边界直接判断越界权限；按能力细分后，日常 I/O、分配与 FFI 通过 `using(...)` 透明传播，真正的底层逃生舱被收窄到最小可审计范围。
- **禁止回退的方案**：禁止重新放开无作用域的裸 `unsafe {}` 或 `raw {}` 块，或让 `main` 隐式拥有 `Mem` / `Asm` 权限。

## ADR-10：自举演进架构——扁平整数句柄 HIR、纯文本 C23 引导种子与 Stage-0 冻结标准 {#adr-10}

- **决定**：Stage-1 自举编译器在 `fmx_ast_*` 节点池之上演进为单一精简的扁平整数句柄 HIR（统一承载 MVS 检查、确定性 `Drop` 注入、双轨 `where` 契约与多后端代码生成），在仓库内维护确定性生成的纯文本 `bootstrap/seed/fermix1.c` 作为零 Rust 依赖的透明引导种子，并在 Stage-1 覆盖完整示例集、多文件 `import` 与全局缓存后将 Rust Stage-0 冻结为只读参考实现。
- **原因**：直接往仓库提交二进制自举种子（如 `.wasm`）会带来供应链审计与发行版复现构建障碍，而可读的 C23 源码种子只需宿主机 `cc` 即可在零 Rust 环境下验证逐字节固定点；同时单一扁平 HIR 既避免语法发射层腐化，也为未来接入原生后端保留干净边界。
- **禁止回退的方案**：禁止往仓库提交不可审计的预编译二进制自举种子，也禁止在 Stage-1 未通过全量示例与固定点校验前提前删除 Rust Stage-0。

## ADR-11：Fermix 表层语法与调用风格统一（`raw(Cap)`、`.` 路径、`catch =>`、`*var T` 与统一调用风格；第 5 项已由 [ADR-14](#adr-14) 取代） {#adr-11}

- **决定**：对 Fermix 表层文法与调用风格实施六项统一——（1）以 `raw(Mem|Asm|FFI)` 与 `using(Mem|Asm|FFI)` 取代 `unsafe(RawMem|Asm|FFI)` 并移除 `unsafe` 关键字与 `unsafe fn`（保留诊断码 `E2006`/`E2007`）；（2）全面退役 `::`，将模块路径、枚举变体（`Enum.Variant`）与显式泛型调用（`f.[T](x)`）统一为 `.` 分隔符；（3）将错误捕获绑定语法统一为与 `match` 分支一致的 `expr catch e => body`（取代 `catch |e|`）；（4）裸指针类型统一为 `*T`（只读）与 `*var T`（可变），彻底移除 `mut` 保留字；（5）**[Superseded by ADR-14]** 规范 `where requires <expr>` 与 `where static requires <expr>` 省略外层冗余括号；（6）统一能力子句与逃生舱调用风格（`using(Cap)`、`raw(Cap)`），消除来自 Rust 的表层语法残留。
- **原因**：早期原型混杂了 `::`、`|e|`、`*mut T`、`unsafe(RawMem)` 与带括号 `requires(...)` 等多源语法风格，割裂了 Fermix 自身的 `let`/`var`、`=>` 分支与 `.` 路径心智模型，增加了人类与 AI 编写和解析的歧义成本。
- **禁止回退的方案**：禁止在 `SPEC.md`、示例或自举前端中重新引入 `unsafe`、`mut`、`::` 路径/泛型分隔符或 `catch |e|` 规范写法。（第 5 项无括号 `where requires` 规则已由 [ADR-14](#adr-14) 取代 / **Superseded by ADR-14**。）

## ADR-12：100% 内存安全与零数据竞争并发模型（三道硬防线） {#adr-12}

- **决定**：通过三道硬防线在语言语义、C23 后端与 CI 门禁上机械锁定 100% 内存安全与零数据竞争并发——（1）**第一道防线（单线程零 UB 地基）**：所有 C23 后端默认启用 `-fwrapv` 保证有符号整数确定性二补码回绕、数组索引默认插入越界 `fermix_trap` 检查（仅当静态证明未越界时消除），并在 Stage-1 检查器中实施流敏感 `sink` 移动追踪与字段级 `inout` 互斥非别名校验；（2）**第二道防线（无 `'static` 地狱的 MVS 零数据竞争并发）**：纯值类型自动满足 `Send`、跨线程传递强制使用 `sink` 移交所有权、含裸指针/句柄的类型自动非 `Send`（跨线程传递报 `E5001`）、创建线程必须显式声明 `using(Spawn)` 能力（缺失报 `E5002`，且绝不隐式授予 `main`），同时提供作用域 `parallel` 借用与三种受审计共享状态通道（`Atomic`、`Channel`、`Mutex`）；（3）**第三道防线（三合一消毒器门禁）**：在 `scripts/verify-quality.py` 中新增 Check 4（ThreadSanitizer / TSan），与 ASan + UBSan 构成空间、时间与并发安全三合一 CI 机械门禁。
- **原因**：仅靠单线程值语义无法阻断 C 后端有符号溢出 UB、数组越界或跨线程共享可变状态引发的数据竞争，而引入 Rust 式的 `'static` 生命周期传播会破坏 Fermix 无 `'a` 的心智模型；三道防线以最小语法负担把单线程零 UB、MVS 并发隔离与 TSan 机械验证连成闭环。
- **禁止回退的方案**：禁止在 C23 编译管线中移除 `-fwrapv` 或默认数组越界 `fermix_trap` 守卫，禁止允许含裸指针/句柄的非 `Send` 值跨线程传递或向 `main` 隐式授予 `Spawn` 能力，也禁止从 `scripts/verify-quality.py` 移除 TSan 并发门禁。

## ADR-13：零 `raw(FFI)` RAII 安全标准库、作用域 `parallel` 与切片越界守卫、位掩码区间收窄及 `Result` 冷热分支优化 {#adr-13}

- **决定**：在 ADR-12 内存与并发安全地基之上实施四项工程深化——（1）**零 `raw(FFI)` RAII 安全标准库**：将全部 `extern "C"` 与 `raw(FFI)` 封装进受审计标准库模块 `std/sync.fmx`（`Send` 句柄 `AtomicI64`、`MutexI64`、`ChannelI64`、`JoinHandle` 及非 `Send` 作用域自动解锁 `MutexGuardI64`）与 `std/collections.fmx`（直接持有裸指针、自动非 `Send` 且由 `impl Drop` 确定性释放的 `SafeString`、`VecI64`），业务并发代码（如 `examples/concurrency_safe.fmx`）严禁出现 `raw(FFI)`、`extern "C"` 或手工 `fmx_*_free`；（2）**作用域 `parallel { ... }` 结构化并发与默认切片 `[T]` 越界守卫**：`parallel { ... }` 结构化并发块强制 `using(Spawn)`（`E5002`）并在离开作用域前确定性汇合，默认切片 `[T]` 索引与定长数组一致插入越界 `fermix_trap`；同时 Stage-0 与 Stage-1 对全部跨线程传递原语（`fmx_thread_spawn_i64`、`spawn_*`、`scoped_spawn`、`fmx_chan_send`、`chan_send`）统一拦截非 `Send` 类型（`*T`/`*var T`、`SafeString`、`VecI64`、`MutexGuardI64` 及含裸指针结构体，`E5001`）；（3）**位掩码区间收窄与 `Result` 冷热分支优化**：抽象解释区间域对非负常量掩码 `x & c`（`c >= 0`）收窄为 `[0, c]` 以消除环形缓冲区/位掩码越界检查，C23 代码生成将 `FMX_LIKELY`/`FMX_UNLIKELY` 升级为 `__builtin_expect_with_probability(!!(x), 1|0, 0.9999)`（旧编译器优雅回退 `__builtin_expect`），避免 GCC 15+ 对 `Result` 错误路径生成无分支 `cmov` 投机指令；（4）**质量门禁加固**：在 `scripts/verify-quality.py` 中新增 Check 5，机械断言 `examples/concurrency_safe.fmx` 零 `raw(FFI)` / 零手工释放，并用 Stage-1 `fermix1 check` 回归验证 `E5001`、`E5002`、`E1002` 负向诊断。
- **原因**：如果业务并发代码仍需手写 `raw(FFI)` 和 `fmx_*_free`，安全抽象就只是纸面承诺；同时，系统内核与高性能解析器广泛依赖位掩码索引和极低错误率的 `Result` 热路径，必须在零 UB 与零数据竞争的前提下给出可验证的零开销代码生成。
- **禁止回退的方案**：禁止在 `examples/concurrency_safe.fmx` 等安全并发示例或业务代码中重新引入 `raw(FFI)` 或手工 `fmx_*_free`，禁止移除切片 `[T]` 默认越界守卫或降低 `FMX_LIKELY`/`FMX_UNLIKELY` 概率提示，也禁止绕过 `scripts/verify-quality.py` 的 Check 5 负向安全诊断门禁。

## ADR-14：统一采用带括号规范契约语法 `where requires(...)`（E3，取代 ADR-11 第 5 项） {#adr-14}

- **决定**：依据 `SPEC.md` 设计原则 #8（E3）与第 3.7 节，将带括号的契约谓词——`where requires(<bool_expr>)`、`where static requires(<bool_expr>)`、`where ensures(<bool_expr>)`、`where static ensures(<bool_expr>)` 与 `invariant(<bool_expr>)`——确立为唯一规范写法，并由 `fermix-fmt` 将历史无括号形式机械归一化为规范写法；本条正式取代 [ADR-11](#adr-11) 第 5 项（**Superseded by ADR-14**）。
- **原因**：无括号的 `where requires <expr>` 与 `invariant(...)`、`using(...)`、`raw(...)` 风格割裂，且在多子句串联或复杂表达式下削弱了 LL(k) 定界清晰度；统一加括号后，所有契约谓词与 Fermix 其余调用风格语法保持单一无歧义形态。
- **禁止回退的方案**：禁止在 `SPEC.md`、示例或格式化器输出中重新将无括号 `where requires <expr>` 或 `where static requires <expr>` 设为规范写法。

## ADR-15：确立两层 Core IR 契约（`FcoreV2Module` -> `HirCfg`）与非旁路不变量 {#adr-15}

- **决定**：正式确立两层 Core IR 契约（详见 [CORE_IR.md](CORE_IR.md)，Refs: `#366`, `#121`）——**Tier 1（结构化 `FcoreV2Module`，`bootstrap/stage1/src/fcore_v2.fmx`）**作为中端单一事实来源（SSOT），采用编译期强类型 newtype 句柄（`TypeId`、`FnId`、`ExprId`、`DeclId`、`SymId` 等，`#395`），服务可读 ISO C23 输出与 Lean 4 形式化证明导出；**Tier 2（流敏感 SSA/CFG `HirCfg`，`bootstrap/stage1/src/hir_cfg.fmx`）**仅通过单一规范 lowering 接缝严格从 `FcoreV2Module` 降级而来，服务深度流敏感静态分析（别名/移动/逃逸检查）及 `backends/native/` 优化与寄存器分配（`#121`）；并按三阶段迁移：Step 1（建立 `FcoreV2Module -> HirCfg` lowering 接缝）→ Step 2（将 `checker.fmx` 别名/逃逸检查迁至 `FcoreV2Module` + `HirCfg`）→ Step 3（将 `backends/native/` 收敛至 `FcoreV2Module -> HirCfg`）。
- **原因**：同时让单个 IR 兼顾可读 C23/Lean 4 结构化输出与 SSA/CFG 寄存器分配会导致关注点耦合、语义漂移与重复解析；将结构化 SSOT 与流敏感 CFG 明确分层并以单一 lowering 接缝衔接，可在保持 C23/Lean 4 验证可读性的同时为深度分析与原生后端提供唯一权威的数据流模型。
- **禁止回退的方案**：禁止新增分析或后端 pass 绕过 `FcoreV2Module` 独立重扫原始 token 流，也禁止在 `hir_cfg.fmx` 之外引入重复的 CFG 表示。

## ADR-16：采用向量长度无关（VLA）SIMD 抽象并将能力格从 `Avx2` 解耦为 `Simd`（`#639`） {#adr-16}

- **决定**：将向量长度无关（VLA）SIMD 确立为 Fermix 的一等可移植向量抽象（Refs: `#639`，详见 `SPEC.md` 第 3.14 节与 [CORE_IR.md](CORE_IR.md) 第 12 节）：（1）**无尺寸纯寄存器隔离**：VLA 向量值为无静态尺寸、仅驻留寄存器的临时值，禁止出现在 `struct` 字段、`sizeof`/布局查询以及 C ABI / `"FMX1"` 跨边界签名中（扩展既有 `E6002`）；（2）**显式 `vsetvl(rem)` 活跃通道切片绑定**：将 `vsetvl(rem)` 显式绑定到剩余切片长度（`1 <= vl <= rem`），实现 `FMX_TRAP_OOB` 安全的零尾部循环与位宽无关的 Lean 4（`fermix-formal`）标量-向量等价性归约；（3）**能力格解耦与分级 lowering**：将能力格从 x86 专用的 `Avx2` 解耦为架构无关的 `Simd`（`@cpu_has(...)` 仅保留用于目标微架构特化与标量回退），按 RVV 1.0 / ARM SVE2 原生 VLA、x86 AVX2/AVX10 与 ARM NEON 定宽掩码/尾部循环、以及 Tier 1 ISO C23 可读 `FMX_RESTRICT` 切片循环三级降低；定宽 `Simd[T, N]` 作为 1.0 前的目标特化子集被 VLA 取代，但继续保留 `E6002` ABI 隔离约束。
- **原因**：定宽 `Simd[T, N]` 与 `using(Avx2)` 将可移植语言语义与特定 ISA 位宽及厂商指令集耦合，既无法在 RVV 1.0 / SVE2 等可变长向量架构上实现单二进制零尾部扩展，也会把位宽参数暴露给布局/ABI 边界与形式化验证；VLA + `vsetvl(rem)` + `Simd` 能力格同时收敛了跨架构性能可移植性、`FMX_TRAP_OOB` 内存安全与与硬件位宽无关的形式化等价证明。
- **禁止回退的方案**：禁止允许 VLA 向量值进入 `struct` 字段、`sizeof`/布局查询或 C ABI / `"FMX1"` 边界（绕过 `E6002`），禁止将能力格重新绑定回 x86 专用的 `Avx2`，也禁止在 1.0 前将定宽 `Simd[T, N]` 恢复为默认可移植向量抽象。

## ADR-17：锁定受限编译期结构体字段遍历 `comptime for f in @fields[T]`（`#401` 方案 B · Step 0） {#adr-17}

- **决定**：复用已预留的 `@fields` 内建（`SPEC.md` §3.2）与既有 `comptime for` 语法，锁定 `comptime for f in @fields[T] { ... }` 的编译期结构体字段遍历契约（详见 [SPEC.md](../SPEC.md) §3.9）：`T` 必须为具体可见的 `struct`，循环体内描述符暴露 `f.index`（`usize`）、`f.name`（编译期 `str` 字面量）、`f.offset`（`usize`，等价 `offsetof`）、`f.size`（`usize`，等价 `sizeof`），字段读写使用 `@field(val, f)` / `@field(inout val, f)`；未知类型、非 `struct`、泛型参数及不透明 `resilient struct` 在 `fermix check` 以 `E0402` 硬拒绝，展开受既有 `comptime` fuel 上限约束（耗尽报 `E0401`）。
- **原因**：序列化、GUI 胶水、FFI 边界桥接与审计工具普遍需要对结构体字段做零运行时开销的受限反射，而全量 RTTI 或运行期描述符会破坏 Fermix 的零隐藏堆、零 ABI 负担与 `resilient struct` 的弹性布局承诺；以编译期展开 + 显式安全边界提供最小可用字段内省，能在不引入新关键字和新运行时机制的前提下关闭该类样板代码。
- **禁止回退的方案**：禁止将 `@fields[T]` 放宽到未知类型、非 `struct`、泛型参数或 `resilient struct`，禁止在展开中引入 RTTI 元数据、堆分配或任何 C23 / `"FMX1"` ABI 变更，也禁止绕过 `comptime` fuel 上限进行无界展开。

## ADR-18：细化 VLA SIMD 表层契约（`vvec[T]`、`vsetvl.[T](rem)` 与 `simd_chunks` 循环语法糖）（`#639`） {#adr-18}

- **决定**：在 [ADR-16](#adr-16) 原则决议基础上，正式锁定 `#639` 的完整表层类型、原语与前端语法糖契约（详见 [SPEC.md](../SPEC.md) §3.14，Refs: `#639`）：（1）**规范类型名 `vvec[T]` 与无尺寸纯寄存器隔离**：以 `vvec[T]`（对应 `FcoreV2Module` 的 `FC2_TY_VLA`）作为唯一可移植 VLA 向量类型，元素类型 `T` 限于标量数值类型（`i8`..`i64`、`u8`..`u64`、`f32`、`f64`），禁止嵌套向量及聚合/指针通道（`E1006`）；严禁出现在 `struct` 字段（含 `frozen`/`resilient struct`）、`sizeof` / `@size_of` / `@align_of` / 布局查询及 C ABI / `"FMX1"` 跨边界签名中（`E6002`）；（2）**显式原语 `vsetvl.[T](rem)`**：签名 `vsetvl.[T](rem: usize) -> usize`（上下文唯一确定 `T` 时允许 `vsetvl(rem)`，降级至 `FC2_EXPR_VSETVL`），`rem > 0` 时严格保证 `1 <= vl <= rem`、`rem == 0` 时返回 `0`；（3）**零新关键字循环语法糖 `simd_chunks`**：复用既有 `for ... in ...` 语法提供 `for (vl, chunk) in simd_chunks(slice) { ... }` 与 `for (vl, inout chunk) in simd_chunks(inout slice) { ... }`，在前端分析前确定性去糖为显式 `while` + `vsetvl.[T](__simd_rem)` + 非逃逸子切片视图（`chunk` 精确长度为 `vl`，继承 `vl <= chunk.len` BCE 证明，消除冗余 `fmx_idx_check`）；多切片协同遍历须显式声明 `where requires(a.len == b.len)` 或退回显式 `vsetvl.[T](rem)` 循环；（4）**旧定宽 `Simd[T, N]` 降级与 `Simd` 能力解耦**：定宽 `Simd[T, N]`（`1 <= N <= 64`）降级为仅由 `@cpu_has(...)` 门控的底层目标特化结构，不作为稳定跨 ABI 内存类型暴露，能力格由 x86 专用的 `Avx2`（旧位 `CORE_EFF_AVX2 = 64`）解耦为架构无关的 `Simd`（按 RVV 1.0 / ARM SVE2 原生 VLA、x86 AVX2/AVX10 与 ARM NEON 定宽掩码/尾部循环、以及 Tier 1 ISO C23 `FMX_RESTRICT` 切片循环三级降低）。
- **原因**：`ADR-16` 确立了 VLA + `vsetvl` + `Simd` 的架构方向，但仍需明确无歧义的表层类型名（`vvec[T]`）、泛型调用写法（`vsetvl.[T](rem)`）以及在不新增保留关键字前提下可机械去糖到 `FC2_EXPR_VSETVL` 的人体工程学循环语法糖（`simd_chunks`），以便前端、`fermix-formal` 等价证明与多后端降低遵循单一权威规范。
- **禁止回退的方案**：禁止为 VLA 循环新增破坏既有 LL(2) 语法的保留关键字，禁止让 `simd_chunks` 隐式截断不同长度多切片或绕过 `FC2_EXPR_VSETVL` 直接发射后端特定指令，也禁止恢复 `Simd[T, N]` 作为可移植跨 ABI 内存类型。

