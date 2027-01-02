# Fermix Coding-Agent Cheat Sheet / 编码代理速查卡

> **Note / 说明** *(last synced at commit `d5d702e` / 最后同步基线：`d5d702e`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

> Compact context card for LLMs and coding agents (`fermix-lang/fermix#202`, last verified `2027-01-02`).
> Authoritative specs: [`SPEC.md`](../SPEC.md), [`docs/specs/INTERFACE_ESCAPING_CLOSURES_ASYNC_RFC.md`](specs/INTERFACE_ESCAPING_CLOSURES_ASYNC_RFC.md), [`docs/specs/FMXLIB_AND_MANIFEST_RFC.md`](specs/FMXLIB_AND_MANIFEST_RFC.md).
> 本卡聚焦 Fermix 与 Rust/C/Zig 的常见语法差异、核心片段、诊断码、CLI 工具链与 Android/JNI 嵌入要点。

---

## 1. Common Mistakes from Rust / C / Zig (常见误用)

| Do NOT write (常见错误) | Write instead (正确写法) | Why / Diagnostic |
| :--- | :--- | :--- |
| `let mut x: i64 = 0;` | `var x: i64 = 0;` | `checker.fmx` rejects `let mut` with **`E1005`** (`var` = mutable local) |
| `Foo { a: 1 }` / `E.V { a: 1 }` | `Foo.{ a: 1 }` / `E.V.{ a: 1 }` | Strict LL(2) requires `.{ ... }` (**`E1005`** in `checker.fmx`) |
| `Enum::Variant` | `Enum.Variant` | Legacy `::` separator is forbidden (**`E1005`**) |
| `*mut T` / `*const T` | `*var T` / `*T` | Legacy C/Rust pointer modifiers rejected (**`E1005`**) |
| `[]T` / `[]mut T` / `[mut] T` | `[T]` or `Slice[T]` / `Slice[var T]` | Legacy slice syntax rejected (**`E1005`**) |
| `where requires x > 0` | `where requires(x > 0)` | Canonical contracts use parens (`requires(...)`, `ensures(...)`, `invariant(...)`); `fermix-fmt` normalizes |
| `fn f(let x: T)` / `fn f(in x: T)` | `fn f(x: T)` | Read-only borrow is default; omit `let` / deprecated `in` on params and call sites `f(x)` (keep `inout` / `sink`) |
| `opt ?? fallback` | `opt orelse fallback` | Single canonical Option fallback spelling (`??` is not used); `orelse` also accepts `{ ... }` |
| `vvec[T]` / `vsetvl.[T](rem)` / `simd_chunks(...)` | Add `using(Simd)` (or `if @cpu_has(...)` guard) | Missing `Simd` capability triggers **`E2007`** (`Avx2` is an accepted alias for `Simd`) |
| `using(FFI)` when body does no FFI | Remove unused capability | Strict unused-capability enforcement (**`E2008`**, always a compile-time error) |
| `raw { ... }` | `raw(Mem) { ... }` + `using(Mem)` | Bare `raw` is **`E2006`**; missing matching `using(...)` is **`E2007`** |
| `addr as *T` / `ptr as usize` | `@int_to_ptr.[*T](addr)` / `@ptr_to_int(ptr)` | Integer↔pointer `as` cast forbidden (**`E1006`**); use `raw(Mem)` intrinsics |
| `fn f() -> void` | `fn f() -> unit` | Canonical unit type is `unit` (`()` kept for legacy ABI `-> () ! E`); bare `void` rejected outside `extern "C"` & `*void`/`*var void` (**`E1005`**) |
| `\|x\| x + 1` (pipe closure) | `fn(x: i64) -> i64 => x + 1` | Pipe closures rejected (**`E1007`**); unified `fn(...)` / `sink [caps] fn(...)` support `=> expr` or `{ ... }` (stack closures non-escaping, **`E1004`**) |
| `resilient struct` in `export "C"` | `frozen struct` at C ABI boundary | By-value non-`frozen` / `resilient struct` across C ABI is **`E4001`** |
| `@sat_add_i32` (long alias) | `@sat_*` / `@wrap_*` canonical name | Removed arithmetic aliases trigger **`E1005`** |

---

## 2. Core Syntax Snippets (核心语法速览)

### Modules, Constants & Bindings
```fermix
module net.packet;                     // internal module (or: export module pkg.api abi("1.0");)
import std.core;

const MAX_LEN: usize = 256;

fn sum_prefix(xs: [i64], n: usize) -> i64
    where requires(n <= xs.len)        // prove-or-trap; use `static requires(...)` for compile-time mandatory
{
    var acc: i64 = 0;                  // mutable local (never `let mut`)
    let limit = n;                     // immutable local; `: T` optional when RHS type is clear (E1)
    for i in 0..limit {
        acc += xs[i];
    }
    return acc;
}
```

### Structs & ABI Layout Qualifiers
```fermix
struct Internal { a: i64, b: bool }        // compiler may reorder; internal only
frozen struct Header { tag: u32, len: u32 } // locked C ABI order/size/align (static_assert verified)
resilient struct Config { timeout: u64 }   // cross-module access via "FMX1" ValueWitnessTable; no C by-value (E4001)

let h = Header.{ tag: 1, len: 16 };        // canonical dot-brace literal
```

### Surface Ergonomics & Pattern Sugars (前端脱糖速览)
```fermix
// Single-expression function / method bodies
fn add(a: i64, b: i64) -> i64 => a + b;

// Indexed slice loop (lowers to 0..xs.len, BCE-proven)
for (i, v) in xs { ... }

// Range membership, conditional/loop pattern matching, let-else & orelse
if x in 0..=10 { ... }
if let Option.Some(v) = maybe_opt { ... } else { ... }
while let Option.Some(item) = next_item() { ... }
let Option.Some(val) = maybe_opt else { return err_code; };  // `else` must diverge
let fallback_val = maybe_opt orelse default_val;             // canonical (not `??`); also `orelse return err_code` / `{ ... }`

// Struct destructuring with rename & `..` rest
let Header.{ tag: t, .. } = h;

// Match guards, ranges, rest patterns, and `@matches` predicate
match ev {
    Ev.Pair(10, y) if y > 0 => y,
    0..=9 => 1,
    _ => 0,
}
if @matches(ev, Ev.Rect.{ w, h }) { ... }     // dotted `.{ ... }` under strict LL(2)
```

### VLA / SIMD (`using(Simd)` — `E2007` if missing)
```fermix
fn step_lanes(rem: usize) -> usize using (Simd) {
    return vsetvl.[f32](rem);              // turbofish form (or `vsetvl(rem)`); `Avx2` is accepted alias for `Simd`
}
// `vvec[T]` and `for (vl, chunk) in simd_chunks(...)` also require `using(Simd)` or an `if @cpu_has(...)` guard (else `E2007`).
```

### Slices `[T]`, Parameter Modes & `.inout.` / `.sink.` Sugar
- Read-only borrow (default): `fn f(x: T)` — call as `f(x)` (or `x.f()` only when an `impl T` / interface declares `f`)
- Exclusive mutable borrow: `fn f(inout x: T)` — call as `f(inout x)` or `x.inout.f()` (with `inout` receiver method)
- Ownership move: `fn f(sink x: T)` — call as `f(sink x)` or `x.sink.f()` (with `sink` receiver method)
- Slices & projections: `[T]` / `Slice[T]` / `Slice[var T]`; `subscript` + `yield` (non-escaping, **`E1004`** / **`E1009`**).

```fermix
vec_push(inout a.items[i], m);         // direct free-function call; legacy `<type>_<method>` concat sugar is retired
buf_freeze(sink buf);                  // `buf` moved (E1002 if reused)
```
Method calls bind only to `impl` / interface methods; a `.method()` with no matching `impl`/interface method is rejected with **`E1007`**. Omitting `.inout.` / `.sink.` for a mutating/consuming method (or adding it when not required) also emits **`E1007`**.

### `interface`, `dyn Interface` & Object Safety (`E1011`)
```fermix
interface Reader {
    fn read(inout self: Self, inout buf: Slice[u8]) -> usize;
}

fn pull(inout r: dyn Reader, inout buf: Slice[u8]) -> usize {
    return r.inout.read(buf);          // 2-word fat pointer: { void *data; const VTable *vtable; }
}                                      // VTable starts with 64-byte "FMX1" FmxPwtHeader (1 cache line, interface_hash[4], drop_fn at offset 64)
```
- `r: dyn I` / `inout r: dyn I`: non-escaping borrowed view (**`E1004`**). `sink r: dyn I`: owned erased object (calls `vtable->drop_fn(data)` on scope exit).
- **`E1011` object-safety rules** (verified in `bootstrap/stage1/src/checker.fmx`): an interface is **not** dyn-compatible if any method is generic, lacks a `self` receiver, uses `Self` in a non-receiver parameter, or returns `Self`.
- **Capability rule (`E2001`)**: an `impl` method may not require a capability absent from the interface method declaration.

### Capability-Scoped `raw(...)` Escape Hatches
```fermix
fn mmio_write(addr: usize, val: u32) using(Mem) {
    raw(Mem) {
        let p = @int_to_ptr.[*var u32](addr);
        @volatile_write.[u32](p, val);
    }
}
```
Capabilities: `Mem`, `Asm`, `FFI`, `Spawn` (plus aliases like `type KernelCaps = using(Mem, Asm, FFI);`). `Mem`, `Asm`, and `Spawn` are never granted implicitly, even in `main`. Other intrinsics inside `raw(Mem)`: `@ptr_of(x)`, `@ptr_mut(inout x)`, `@ptr_to_int(p)`, `@volatile_read.[T](p)`.

---

## 3. Capabilities & Safety Diagnostics Quick Table (诊断码速查)

Verified against `SPEC.md` §5 and `bootstrap/stage1/src/checker.fmx`.

| Code | Category | Meaning |
| :--- | :--- | :--- |
| `E0101` | Parser | Expected token / syntax error *(Stage-0 only)* |
| `E0401` | Comptime | Compile-time fuel exhausted (raise via `--comptime-fuel=<N>`) |
| `E0402` | Comptime | Invalid `@fields[T]` target (unknown/non-struct/generic/`resilient struct`) or use outside `comptime for` field introspection |
| `E1001` | MVS / Ownership | Struct field stores a bare reference |
| `E1002` | MVS / Ownership | Use of value after `sink` move |
| `E1003` | MVS / Ownership | Simultaneous mutable/shared aliasing violation |
| `E1004` | MVS / Ownership | `inout`, `[T]`, closure, or `subscript` projection escapes local scope |
| `E1005` | Name / Syntax | Undefined symbol, `let mut`, `::`, `*mut`/`*const`, `[]T`, dotless `Type { ... }`, bare non-FFI `void`, or removed alias |
| `E1006` | Type System | Type mismatch or forbidden integer↔raw-pointer `as` cast |
| `E1007` | Type System | Arity, passing mode (`.inout.`/`.sink.`), or malformed/pipe closure mismatch |
| `E1008` | MVS / Ownership | Mutating/`inout`-borrowing immutable binding, or invalid `RO`/`WO` MMIO access |
| `E1009` | Projection | Invalid `yield` placement or mode mismatch inside `subscript` |
| `E1010` | Control Flow | `break` or `continue` outside enclosing loop |
| `E1011` | Interfaces | Non-dyn-compatible `interface` used as `dyn Interface` |
| `E2001` | Effects | Missing required `using(...)` capability (also `impl` exceeding interface caps) |
| `E2002` | Errors | Unhandled fallible value (`! ErrorType`) discarded |
| `E2003` | Errors | Invalid `?` propagation in non-fallible function *(Stage-0 only)* |
| `E2004` | Effects | Calling `extern "C"` without `using(FFI)` |
| `E2005` | Resource Safety | Discarded `@must_use` return value |
| `E2006` | Effects | Unscoped `raw { ... }` or unknown capability in `raw(...)` |
| `E2007` | Effects | `raw(Cap)` used without matching `using(Cap)` |
| `E2008` | Effects | Unused capability in `using(...)` (always a compile-time error; no global opt-out) |
| `E3001`–`E3003` | Init / Bounds | Uninit `UninitBuf` read/freeze (`3001`/`3002`), static OOB / bad bitfield / loop bound (`3003`) |
| `E3004` / `E3007` | Contracts | `where` statically `Violated` / `@no_recursion` cycle (`3004`); `static requires` `Unknown` (`3007`) |
| `E3005` / `E3006` | Match / Impl | Non-exhaustive `match` (`3005`); missing/mismatched `impl` method (`3006`, *Stage-0 only*) |
| `E4001` / `E4002` | ABI / Purity | Non-`frozen` / `resilient` struct by value across C ABI (`4001`); `ghost`/`observe` purity violation (`4002`) |
| `E5001` / `E5002` | Concurrency | Non-`Send` across thread boundary (`5001`); spawning without `using(Spawn)` (`5002`) |
| `E6001` / `E6002` | Flatten / SIMD | `@flatten` contract violation (`6001`); by-value `Simd[T, N]` across C ABI / `resilient struct` (`6002`) |

---

## 4. CLI & Interop Commands (命令行与互操作)

### Stage-1 Compiler (`fermix` / `fermix1`, `bootstrap/stage1/fermix1.fmx`)
```sh
# Semantic / safety check (JSON/SARIF and safe --fix ideal for agents)
fermix1 check [--format=text|json|sarif] [--fix] [--comptime-fuel=1000000] <in.fmx> [diag_out.txt]

# Emit C23/C11/C99/C89 source, library pair (<out>.h + <out>.c), or Lean 4 obligations
fermix1 emit [--lib] [--profile=hosted|freestanding|audit|verify|library|kernel] [--c-std=c23|c11|c99|c89] <in.fmx> <-o out.c|out>

# Build / run / test / inspect
fermix1 build [--std] [--static] [--no-cache] [--keep-c] [--profile=<p>] <in.fmx> [-o <out_bin>]
fermix1 run   [--std] [--no-cache] <in.fmx>
fermix1 test  [--filter=<substr>] [--format=text|json] [--std] <in.fmx>
fermix1 inspect [--format=text|json] <in.fmx>

# ABI & FFI interop generators
fermix1 export-h     [--profile=hosted|freestanding] [--c-std=c23|c11|c99|c89] <in.fmx> [-o <out.h>]
fermix1 bindgen-rust <in.fmx> [-o <out.rs>]       # zero-unsafe Rust FFI bindings from AbiModule IR
fermix1 emit-fmxi    <in.fmx> [-o <out.fmxi>]     # stable module interface
```
Also available: `emit-lean`, `emit-tv [--mode=...]`, `cache [status|gc|clean]`, `version [--format=json]`.

### Formatter (`tools/fermix-fmt/`)
```sh
fermix-fmt [--check] [--write|-w] [file.fmx]      # exit 0 ok, 1 diff (--check), 2 error
python3 tools/fermix-fmt/build.py --out /tmp/fermix-fmt
```
Normalizes 4-space indent, `where requires(...)` parens, and strips redundant `let` on params.

### Package Container & Manifest CLI (`tools/fermix-pkg/`, `FMXPKG1` `.fmxlib`)
```sh
python3 tools/fermix-pkg/fermix_pkg.py pack           ...   # deterministic bit-for-bit .fmxlib (40B header + TOC)
python3 tools/fermix-pkg/fermix_pkg.py inspect        <pkg.fmxlib>
python3 tools/fermix-pkg/fermix_pkg.py verify         <pkg.fmxlib> [--target <t>] [--abi-version <v>]
python3 tools/fermix-pkg/fermix_pkg.py extract-obj    <pkg.fmxlib> --target <t> -o <out.o>
python3 tools/fermix-pkg/fermix_pkg.py check-manifest [fermix.toml]
python3 tools/fermix-pkg/fermix_pkg.py lock           ...   # generate or verify deterministic fermix.lock
python3 tools/fermix-pkg/fermix_pkg.py build          [fermix.toml] [-o <out_bin>]
python3 tools/fermix-pkg/fermix_pkg.py test           [fermix.toml]
```

---

## 5. Android / JNI Embedding Notes (Android / JNI 嵌入要点)

- **`timespec_get` guard (API < 29)** — In `runtime/fermix_std.c` (`#199`), monotonic/wall-clock timing tries `clock_gettime(CLOCK_MONOTONIC, &ts)` first and guards the `timespec_get(&ts, TIME_UTC)` fallback behind:
  ```c
  #if !defined(__ANDROID__) || (defined(__ANDROID_API__) && __ANDROID_API__ >= 29)
      if (timespec_get(&ts, TIME_UTC) != 0) { ... }
  #endif
  ```
  Safe to compile directly with Android NDK targeting API < 29 without missing-symbol linker errors.
- **Avoid `abort()` in host apps via `#ifndef FMX_TRAP`** — Emitted C code (`bootstrap/stage1/src/emit_expr.fmx`) guards trap macros with `#ifndef FMX_TRAP`:
  - **Hosted default**: prints to `stderr` and calls `abort()`.
  - **Host override (recommended for JNI/Android)**: define `FMX_TRAP(code)` before including/compiling generated C (e.g. via `-DFMX_TRAP(code)=my_host_trap(code)` or a force-included header) so traps route to logging, `longjmp`, or a controlled JNI exception instead of killing the host process.
  - **Freestanding profile (`--freestanding`)**: emits `FMX_NORETURN extern void fermix_trap_code(uint32_t trap_code);` for the embedder to implement (`FMX_TRAP_OOB=1`, `CONTRACT=2`, `UNREACHABLE=3`, `AUDIT=4`, `ARITH=5`).

---

## 6. Minimal Stdlib Ergonomics (`std/slice.fmx` & `std/io.fmx`)

- **Freestanding slice views (`std/slice.fmx`, zero `raw`/heap)**: `SliceSpan` (`span_subspan`, `span_try_subspan`, `span_head`, `span_tail`), `WindowIter` (`windows_new`, `windows_with_step`, `windows_next`), `ChunkIter` (`chunks_new`, `chunks_next`, `chunks_next_exact`, `chunks_remainder`), byte ops (`slice_u8_eq`, `slice_u8_starts_with`, `slice_u8_ends_with`, `slice_u8_contains`, `slice_u8_copy_range`, `slice_u8_fill_range`, `slice_u8_chunk_xor`), endian word loads/stores (`slice_u8_read_u32_le/be`, `slice_u8_read_u64_le/be`, `slice_u8_write_u32_le/be`, `slice_u8_write_u64_le/be`), and numeric reductions (`slice_i64_window_sums`, `slice_i64_chunk_sums`, `slice_f64_dot`, `slice_f64_window_means`).
- **Formatted output & RAII file writes (`std/io.fmx`, `using (IO, FFI)`, typed `IoErr`)**:
  - `FmtBuf` (`impl Drop`, non-`Send`): `fmt_new`, `fmt_str`, `fmt_bytes`, `fmt_i64`, `fmt_u64`, `fmt_f64`, `fmt_f64_fixed`, `fmt_bool`, `fmt_kv_str/i64/f64`, `fmt_flush_stdout`, `fmt_flush_stderr`, `fmt_write_file`, `fmt_append_file`.
  - `FileWriter` (`impl Drop` auto-flushes & closes, non-`Send`): `file_writer_create`, `file_writer_append`, `file_write_str/line/bytes/i64/u64/f64/f64_fixed/fmt`, `file_flush`, `file_close`, plus `write_file_checked`, `write_bytes_file`, `print_str`, `println_cstr`.
- See [`docs/guides/stdlib-slice-and-io.md`](guides/stdlib-slice-and-io.md) and [`examples/slice_and_io_ergonomics.fmx`](../examples/slice_and_io_ergonomics.fmx).
