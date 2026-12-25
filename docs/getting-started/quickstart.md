# Quickstart: Your First Fermix Program in 5 Minutes

This tutorial walks you from a zero-Rust install to a checked, tested, and runnable Fermix program with static contracts.

## Prerequisites

You only need a C23-capable host C compiler (`gcc` 14+, `clang` 18+, or `zig cc`) and a POSIX shell. No Rust toolchain is required.

If your default `cc`/`gcc` does not support `-std=c23`, select another compiler with `CC`, for example:

```bash
export CC=clang
```

## 1. Install `fermix` from the auditable C23 seed

From a local clone of the repository, inspect `install.sh` and install with:

```bash
sh install.sh --from-local
```

The installer compiles `bootstrap/seed/fermix1.c` plus `runtime/fermix_std.c` and places the `fermix` binary in `~/.local/bin` (pass `--prefix <dir>` to change the location). Add that directory to your `PATH` if the installer reminds you to.

## 2. Write and run `hello.fmx`

Create `hello.fmx`:

```fermix
module hello;

fn main() -> i32 using (IO) {
    @print_kv("hello_fermix", 42);
    return 0;
}
```

Run the compiler's static checker first, then build and execute:

```bash
fermix check hello.fmx
fermix run hello.fmx
```

Expected output:

```text
hello_fermix = 42
```

`fermix build hello.fmx -o hello_bin` produces a standalone native binary, while `fermix run` uses the global content-addressed build cache (ADR-08).

## 3. Add static contracts and tests

Fermix contracts live in `where` clauses. `where static requires` must be proven at compile time; `where requires` is proven when possible and otherwise guarded by a deterministic runtime trap. Replace the contents of `hello.fmx` with `quickstart.fmx` (or create a new file) containing:

```fermix
module quickstart;

frozen struct Vec2 {
    pub x: i64,
    pub y: i64,
}

fn dot(a: Vec2, b: Vec2) -> i64
    where static requires a.x >= 0 && b.x >= 0
{
    return a.x * b.x + a.y * b.y;
}

fn sum_to(n: i64) -> i64
    where requires n >= 0
{
    var acc: i64 = 0;
    var i: i64 = 1;
    while i <= n {
        acc += i;
        i += 1;
    }
    return acc;
}

fn test_dot() -> bool {
    let a: Vec2 = Vec2.{ x: 2, y: 3 };
    let b: Vec2 = Vec2.{ x: 4, y: 5 };
    return dot(a, b) == 23;
}

fn test_sum_to() -> bool {
    return sum_to(10) == 55;
}

fn main() -> i32 using (IO) {
    let p: Vec2 = Vec2.{ x: 2, y: 3 };
    let q: Vec2 = Vec2.{ x: 4, y: 5 };
    @print_kv("dot", dot(p, q));
    @print_kv("sum_to_10", sum_to(10));
    return 0;
}
```

Run the checker, the test functions (`test_*`), and the program:

```bash
fermix check quickstart.fmx
fermix test quickstart.fmx
fermix run quickstart.fmx
```

Expected output:

```text
PASS: test_dot
PASS: test_sum_to
fermix test: 2 passed, 0 failed
dot = 23
sum_to_10 = 55
```

For machine-readable diagnostics, `fermix check --format=json quickstart.fmx` prints a JSON report (a clean file prints `[]`).

## Next Steps

- **Language reference**: [SPEC.md](../../SPEC.md)
- **C/Rust interop and ABI contract**: [docs/abi.md](../abi.md) and [C & Rust Interop Guide](../guides/c-rust-interop.md)
- **Error handling (`T ! E`, `fail`, `?`, `catch`)**: [examples/error_handling.fmx](../../examples/error_handling.fmx)
- **Deterministic `Drop` and `defer`**: [examples/drop_raii.fmx](../../examples/drop_raii.fmx)
- **Ergonomic slice views & formatted I/O**: [docs/guides/stdlib-slice-and-io.md](../guides/stdlib-slice-and-io.md) and [examples/slice_and_io_ergonomics.fmx](../../examples/slice_and_io_ergonomics.fmx)
- **Resilient ABI hot-upgrade showcase**: [examples/resilient_abi_upgrade/README.md](../../examples/resilient_abi_upgrade/README.md)
