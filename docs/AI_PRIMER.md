# Fermix AI Coding-Agent Primer

> Concise, compiler-verified onboarding card for AI coding agents working in this repository.
> Verified against `fermix1` (`2026.12.29-abi1`, ABI `1.0.0`). For full tables and diagnostics, see
> [`docs/AGENT_CHEATSHEET.md`](AGENT_CHEATSHEET.md) and [`SPEC.md`](../SPEC.md).

---

## 1. Key Syntax Differences vs Rust / C / Go

Fermix uses strict LL(2) syntax, Mutable Value Semantics (MVS), explicit capability annotations, and compile-time / prove-or-trap contracts.

| Concept | Do NOT write | Write in Fermix | Diagnostic / Note |
| :--- | :--- | :--- | :--- |
| Mutable local | `let mut x: i64 = 0;` | `var x: i64 = 0;` | `let mut` rejected (`E1005`) |
| Struct literal | `Point { x: 1, y: 2 }` | `Point.{ x: 1, y: 2 }` (canonical) or `Point(x: 1, y: 2)` | Bare `Type { ... }` rejected (`E1005`) |
| Enum variant | `Status::Ok` | `Status.Ok` | `::` forbidden (`E1005`) |
| Parameter modes | `fn f(let x: T)` / `fn f(in x: T)` | `fn f(x: T)` / `fn f(inout x: T)` / `fn f(sink x: T)` | Read-only borrow is default |
| Slices & mutability | `[]T` / `[]mut T` | `[T]` / `Slice[T]` / `Slice[var T]` | Legacy forms rejected (`E1005`) |
| Raw pointers | `*const T` / `*mut T` | `*T` / `*var T` | Legacy C/Rust forms rejected (`E1005`) |
| Int <-> ptr cast | `addr as *T` / `p as usize` | `@int_to_ptr.[*T](addr)` / `@ptr_to_int(p)` | Forbidden `as` cast (`E1006`) |
| Option fallback | `opt ?? default_val` | `opt orelse default_val` | `orelse` also accepts blocks / `return` |
| Closures | `\|x\| x + 1` | `fn(x: i64) -> i64 => x + 1` | Pipe closures rejected (`E1007`) |
| Capabilities | implicit effects | `using(IO)`, `using(FFI)`, `using(Mem)`, `using(Simd)`, `using(Spawn)` | Missing=`E2001`/`E2007`, unused=`E2008` |
| Raw escape hatch | `raw { ... }` | `raw(Mem) { ... }` + `using(Mem)` | Unscoped `raw` rejected (`E2006`) |
| Contracts | `where requires x > 0` | `where requires(x > 0)` / `ensures(...)` / `static requires(...)` | Parenthesized canonical form |
| Unit type | `fn f() -> void` | `fn f() -> unit` | `void` only for `extern "C"` / `*void` |
| C ABI struct | `resilient struct S` | `frozen struct S` | Non-`frozen` by-value rejected (`E4001`) |
| Error returns | unhandled `T ! Err` | `catch` / `orelse` / `?` | Discarded fallible value (`E2002`) |

---

## 2. Verified Self-Contained Examples

Every ` ```fermix ` block in this section is verified by `tests/test_ai_primer_snippets.py` via `fermix1 check`.

### 2.1 MVS Basics: `let`, `var`, `inout`, `sink`, and `where` Contracts

```fermix
module primer.mvs;

struct Counter {
    value: i64,
}

fn bump(inout c: Counter, delta: i64)
    where requires(delta >= 0)
{
    c.value = c.value + delta;
}

fn consume_total(sink c: Counter) -> i64 {
    return c.value;
}

fn main() -> i32 {
    var c = Counter.{ value: 10 };
    bump(inout c, 5);
    let total: i64 = consume_total(sink c);
    if total == 15 {
        return 0;
    }
    return 1;
}
```

### 2.2 Struct Literals, Layout Qualifiers & Destructuring

```fermix
module primer.structs;

frozen struct Point {
    x: i64,
    y: i64,
}

fn manhattan(p: Point) -> i64 {
    let dx: i64 = if p.x < 0 { -p.x } else { p.x };
    let dy: i64 = if p.y < 0 { -p.y } else { p.y };
    return dx + dy;
}

fn main() -> i32 {
    let a = Point.{ x: 3, y: -4 };
    let b = Point(x: 1, y: 2);
    let Point.{ x: ax, .. } = a;
    if manhattan(a) == 7 && ax + b.y == 5 {
        return 0;
    }
    return 1;
}
```

### 2.3 Enums, `match`, and Single-Expression Functions

```fermix
module primer.enums;

enum MathOp {
    Add,
    Sub,
    Mul,
}

fn add_i64(a: i64, b: i64) -> i64 => a + b;

fn apply(op: MathOp, a: i64, b: i64) -> i64 {
    match op {
        MathOp.Add => add_i64(a, b),
        MathOp.Sub => a - b,
        MathOp.Mul => a * b,
    }
}

fn main() -> i32 {
    let r: i64 = apply(MathOp.Mul, 6, 7);
    if r == 42 {
        return 0;
    }
    return 1;
}
```

### 2.4 Fallible Functions (`! Err`), `catch`, and `orelse`

```fermix
module primer.errors;

enum DivErr {
    Zero,
}

fn safe_div(a: i64, b: i64) -> i64 ! DivErr {
    if b == 0 {
        return err(DivErr.Zero);
    }
    return a / b;
}

fn compute(a: i64, b: i64) -> i64 {
    return safe_div(a, b) catch {
        _ => -1,
    };
}

fn main() -> i32 {
    let ok_val: i64 = compute(20, 4);
    let err_val: i64 = compute(20, 0);
    if ok_val == 5 && err_val == -1 {
        return 0;
    }
    return 1;
}
```

### 2.5 Slices `[T]`, Bounds Checks & Indexed Loops

```fermix
module primer.slices;

fn sum_prefix(xs: [i64], n: usize) -> i64
    where requires(n <= xs.len)
{
    var acc: i64 = 0;
    var i: usize = 0;
    while i < n {
        acc = acc + xs[i];
        i = i + 1;
    }
    return acc;
}

fn main() -> i32 {
    let data: [i64; 4] = [10, 20, 30, 40];
    if sum_prefix(data, 3) == 60 {
        return 0;
    }
    return 1;
}
```

### 2.6 Interfaces & Dynamic Dispatch (`dyn Interface`)

```fermix
module primer.interfaces;

interface Measurable {
    fn score(self: Self) -> i64;
}

struct Task {
    weight: i64,
}

impl Measurable for Task {
    fn score(self: Self) -> i64 {
        return self.weight * 2;
    }
}

fn eval_score(item: dyn Measurable) -> i64 {
    return item.score();
}

fn main() -> i32 {
    let t = Task.{ weight: 21 };
    if eval_score(t) == 42 {
        return 0;
    }
    return 1;
}
```

### 2.7 Capabilities (`using(IO)` / `using(Mem)`) & Scoped `raw(Mem)`

```fermix
module primer.capabilities;

fn read_back(val: i64) -> i64 using (Mem) {
    var slot: i64 = val;
    var out: i64 = 0;
    raw(Mem) {
        let p: *i64 = @ptr_of(slot);
        let addr: usize = @ptr_to_int(p);
        let p2: *i64 = @int_to_ptr.[*i64](addr);
        out = *p2;
    }
    return out;
}

fn main() -> i32 using (Mem) {
    if read_back(77) == 77 {
        return 0;
    }
    return 1;
}
```

---

## 3. Exact CLI Templates

```sh
# 1. Semantic & safety check (JSON/SARIF diagnostics and safe --fix ideal for agents)
fermix1 check [--format=text|json|sarif] [--fix] [--comptime-fuel=1000000] <in.fmx>

# 2. Emit C23/C11/C99/C89 source or library pair (<out>.h + <out>.c)
fermix1 emit [--lib] [--profile=hosted|freestanding|audit|verify|library|kernel] [--c-std=c23|c11|c99|c89] <in.fmx> <-o out.c|out.c>

# 3. Build, run, test, and inspect
fermix1 build [--std] [--static] [--no-cache] [--keep-c] [--profile=<p>] <in.fmx> [-o <out_bin>]
fermix1 run   [--std] [--no-cache] <in.fmx>
fermix1 test  [--filter=<substr>] [--format=text|json] [--std] <in.fmx>
fermix1 inspect [--format=text|json] <in.fmx>

# 4. Inspect ABI boundary and export C / Rust headers
fermix1 explain-abi  <in.fmx>
fermix1 export-h     [--profile=hosted|freestanding] [--c-std=c23] <in.fmx> [-o <out.h>]
fermix1 bindgen-rust <in.fmx> [-o <out.rs>]

# 5. Package manifest & .fmxlib CLI (tools/fermix-pkg)
python3 tools/fermix-pkg/fermix_pkg.py check-manifest [fermix.toml]
python3 tools/fermix-pkg/fermix_pkg.py lock           [fermix.toml] [--check]
python3 tools/fermix-pkg/fermix_pkg.py build          [fermix.toml] [-o <out_bin>]
python3 tools/fermix-pkg/fermix_pkg.py test           [fermix.toml]
```

---

## 4. High-Frequency `std/` APIs

- **`std/slice.fmx`** (freestanding, zero `raw`/heap): `SliceSpan` (`span_subspan`, `span_try_subspan`, `span_head`, `span_tail`), `WindowIter` (`windows_new`, `windows_with_step`, `windows_next`), `ChunkIter` (`chunks_new`, `chunks_next`, `chunks_next_exact`, `chunks_remainder`), byte ops (`slice_u8_eq`, `slice_u8_starts_with`, `slice_u8_contains`, `slice_u8_copy_range`), endian loads/stores (`slice_u8_read_u32_le/be`, `slice_u8_write_u64_le/be`), reductions (`slice_f64_dot`, `slice_i64_chunk_sums`).
- **`std/io.fmx`** (`using (IO, FFI)`, typed `IoErr`): `FmtBuf` (`fmt_new`, `fmt_str`, `fmt_i64`, `fmt_u64`, `fmt_f64_fixed`, `fmt_flush_stdout`, `fmt_flush_stderr`, `fmt_write_file`), `FileWriter` (`file_writer_create`, `file_writer_append`, `file_write_line`, `file_flush`, `file_close`), `write_file_checked`, `print_str`, `println_cstr`.
- **`std/collections.fmx`**, **`std/sync.fmx`**, **`std/os.fmx`**, **`std/prelude.fmx`**: containers, `SafeString`, synchronization primitives, OS helpers, and prelude traits.

---

## 5. Top-10 AI Agent Pitfalls

1. **Writing `let mut`** — always use `var` for mutable locals (`E1005`).
2. **Omitting `.` in struct literals** — prefer `Type.{ field: val }` over `Type { field: val }` (`E1005`).
3. **Using `::` for enums/paths** — Fermix always uses `.` (`Enum.Variant`, `E1005`).
4. **Adding unused `using(...)` caps** — `E2008` is always a hard compile error; remove unused caps.
5. **Forgetting `inout`/`sink` at call sites** — both definition AND call site must mark `inout x` / `sink x` (`E1007`).
6. **Using pipe closures `|x| ...`** — use `fn(x: T) -> R => expr` (`E1007`).
7. **Casting int <-> pointer with `as`** — use `@int_to_ptr.[*T](addr)` / `@ptr_to_int(p)` inside `raw(Mem)` (`E1006`).
8. **Ignoring fallible return values** — handle `T ! Err` with `catch`, `orelse`, or `?` (`E2002`).
9. **Passing non-`frozen` structs by value across `export "C"`** — mark C ABI structs `frozen struct` (`E4001`).
10. **Running `fermix build` with stale seed expectations** — always verify edits with `fermix1 check --format=json` and `fermix1 emit` before C compilation; never modify `bootstrap/stage1/` or `bootstrap/seed/fermix1.c` without explicit approval.
