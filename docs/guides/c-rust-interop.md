# C & Rust Interop Guide: Static Libraries, Cargo `build.rs`, and Resilient ABI Hot-Upgrade

> **Note / 说明** *(last synced at commit `d4c7ae8` / 最后同步基线：`d4c7ae8`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

This guide shows how to export a Fermix module as a C ABI library, consume it from C23/C89 and Cargo, and hot-upgrade a `resilient struct` shared library without recompiling the host.

All commands assume a C23-capable host compiler (`gcc` 14+, `clang` 18+, or `zig cc`) and `fermix` on `PATH`. If your default `cc` lacks C23 support, export `CC=clang`.

> **Windows toolchain boundary:** Compiling emitted C23 `.c` sources (which use C23 `auto`) requires `clang`, `gcc` 14+, or `zig cc`. MSVC (`cl.exe`) can **consume** exported C89/C99/C11 `.h` headers (the generated header checks `ATOMIC_POINTER_LOCK_FREE >= 1` under `_MSC_VER`, while keeping `== 2` on GCC/Clang), but is not supported for compiling emitted C23 `.c` implementation files directly.

## 1. Define the exported ABI module

Create `calc.fmx`:

```fermix
module calc;

pub enum CalcErr { DivZero }

frozen struct Ratio {
    pub num: i64,
    pub den: i64,
}

export "C" fn safe_div(r: Ratio) -> i64 ! CalcErr {
    if r.den == 0 { fail CalcErr.DivZero; }
    return r.num / r.den;
}
```

Check the module and generate the C library, standalone C header, Cargo-ready Rust bindings, and `.fmxi` interface from the same `AbiModule` source of truth:

```bash
mkdir -p build
fermix check calc.fmx
fermix emit --lib calc.fmx build/calc
fermix export-h calc.fmx -o build/calc.h
fermix bindgen-rust calc.fmx -o build/calc.rs
fermix emit-fmxi calc.fmx -o build/calc.fmxi
```

`fermix emit --lib` writes `build/calc.c` (which includes `calc.h`) and `build/calc.h`. The fallible `T ! E` return is lowered to the 16-byte `__fmx_res_i64_CalcErr` union with an `is_ok` tag, and `safe_div` is exported with C linkage.

## 2. Link as a C23 static library

Create `host.c`:

```c
#include <stdio.h>
#include "calc.h"

int main(void) {
    Ratio ok_in = { 84, 2 };
    Ratio bad_in = { 7, 0 };
    __fmx_res_i64_CalcErr ok = safe_div(ok_in);
    __fmx_res_i64_CalcErr err = safe_div(bad_in);
    printf("ok=%d value=%lld err=%d code=%u\n",
           (int)ok.is_ok, (long long)ok.u.ok,
           (int)err.is_ok, (unsigned)err.u.err);
    return 0;
}
```

Compile the emitted C23 source, archive it, and link the host:

```bash
cc -std=c23 -O2 -Wall -Wextra -Werror -Ibuild -c build/calc.c -o build/calc.o
ar rcs build/libcalc.a build/calc.o
cc -std=c23 -O2 -Wall -Wextra -Werror -Ibuild host.c build/libcalc.a -o host
./host
```

Expected output:

```text
ok=1 value=42 err=0 code=0
```

## 3. Serve C89 consumers

Emit a freestanding C89-compatible header and library pair:

```bash
fermix emit --lib --profile=freestanding --c-std=c89 calc.fmx build/calc_c89
fermix export-h --profile=freestanding --c-std=c89 calc.fmx -o build/calc_c89.h
```

Create `host_c89.c`:

```c
#include "calc_c89.h"
int main(void) { Ratio r = { 4, 2 }; (void)safe_div(r); return 0; }
```

Compile the C89 host against the generated header in strict freestanding C89 mode:

```bash
cc -std=c89 -pedantic -ffreestanding -Wall -Wextra -Werror -Ibuild -c host_c89.c -o build/host_c89.o
```

The generated header is C89-clean (guarded `<stdbool.h>`/`<stdatomic.h>`, no C99-only constructs in declarations). The emitted `.c` implementation itself uses C99 compound literals for fallible returns, so compile that implementation with a C23/C99 compiler (or without `-pedantic` when targeting C89); only the header is guaranteed strict-pedantic C89.

## 4. Consume from Cargo via `build.rs`

This zero-external-crate Cargo project invokes `fermix` from `build.rs`, compiles the generated C ABI library with the host C compiler, and includes the generated Rust bindings directly from `OUT_DIR`.

`Cargo.toml`:

```toml
[package]
name = "calc_host"
version = "0.1.0"
edition = "2021"
```

`build.rs`:

```rust
use std::env;
use std::path::PathBuf;
use std::process::Command;

fn main() {
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());
    let manifest = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    let fmx = manifest.join("calc.fmx");
    let prefix = out.join("calc");

    let status = Command::new("fermix")
        .args(["emit", "--lib"])
        .arg(&fmx)
        .arg(&prefix)
        .status()
        .expect("spawn fermix emit");
    assert!(status.success());

    let status = Command::new("fermix")
        .args(["bindgen-rust"])
        .arg(&fmx)
        .arg("-o")
        .arg(out.join("calc.rs"))
        .status()
        .expect("spawn fermix bindgen-rust");
    assert!(status.success());

    let cc = env::var("CC").unwrap_or_else(|_| "clang".into());
    let status = Command::new(&cc)
        .args(["-std=c23", "-O2", "-c"])
        .arg(out.join("calc.c"))
        .arg("-I")
        .arg(&out)
        .arg("-o")
        .arg(out.join("calc.o"))
        .status()
        .expect("spawn C compiler");
    assert!(status.success());

    let status = Command::new("ar")
        .arg("rcs")
        .arg(out.join("libcalc.a"))
        .arg(out.join("calc.o"))
        .status()
        .expect("spawn ar");
    assert!(status.success());

    println!("cargo:rerun-if-changed=calc.fmx");
    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rustc-link-lib=static=calc");
}
```

`src/main.rs`:

```rust
include!(concat!(env!("OUT_DIR"), "/calc.rs"));

fn main() {
    let ok = safe_div(Ratio { num: 84, den: 2 });
    let err = safe_div(Ratio { num: 7, den: 0 });
    println!("ok={:?} err={:?}", ok, err);
    assert_eq!(ok, Ok(42));
    assert_eq!(err, Err(CalcErr::DivZero));
}
```

Build and run (place `calc.fmx` next to `Cargo.toml`):

```bash
cargo run
```

Expected output:

```text
ok=Ok(42) err=Err(DivZero)
```

The generated bindings use `core::ffi`, map `T ! E` to `core::result::Result<T, E>`, and emit no top-level `#![allow(...)]`, so `include!(concat!(env!("OUT_DIR"), "/calc.rs"))` works directly. You can also use `fermix emit-fmxi` output as a stable, diffable module interface for ABI review.

## 5. Resilient ABI hot-upgrade recipe

`resilient struct` layouts may grow across minor ABI revisions. Hosts query `widget_size()`/`widget_align()` and treat the value as an opaque pointer, so the same host binary can load either library version.

`widget_v1.fmx`:

```fermix
module widget;

pub resilient struct Widget {
    pub id: i64,
    pub score: i64,
}

export "C" fn widget_size() -> u64 {
    return @sizeof.[Widget]();
}

export "C" fn widget_align() -> u64 {
    return @alignof.[Widget]();
}

export "C" fn widget_init_into(inout w: Widget, id: i64, score: i64) {
    w = Widget.{ id: id, score: score };
}

export "C" fn widget_score(inout w: Widget) -> i64 {
    return w.score;
}
```

`widget_v1_1.fmx` (same module and exported symbols, two added fields):

```fermix
module widget;

pub resilient struct Widget {
    pub id: i64,
    pub score: i64,
    pub weight: i64,
    pub flags: i64,
}

export "C" fn widget_size() -> u64 {
    return @sizeof.[Widget]();
}

export "C" fn widget_align() -> u64 {
    return @alignof.[Widget]();
}

export "C" fn widget_init_into(inout w: Widget, id: i64, score: i64) {
    w = Widget.{ id: id, score: score, weight: 100, flags: 1 };
}

export "C" fn widget_score(inout w: Widget) -> i64 {
    return w.score;
}
```

`host.c` loads whichever `libwidget.so` is present and never hardcodes `sizeof(Widget)`:

```c
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef uint64_t (*size_fn)(void);
typedef uint64_t (*align_fn)(void);
typedef void (*init_fn)(void *, int64_t, int64_t);
typedef int64_t (*score_fn)(void *);

int main(int argc, char **argv) {
    (void)argc;
    void *h = dlopen(argv[1], RTLD_NOW);
    if (!h) { fprintf(stderr, "%s\n", dlerror()); return 1; }
    size_fn size = (size_fn)dlsym(h, "widget_size");
    align_fn align = (align_fn)dlsym(h, "widget_align");
    init_fn init_into = (init_fn)dlsym(h, "widget_init_into");
    score_fn score = (score_fn)dlsym(h, "widget_score");
    size_t sz = (size_t)size();
    size_t al = (size_t)align();
    size_t alloc_sz = ((sz + al - 1) / al) * al;
    void *obj = aligned_alloc(al, alloc_sz);
    init_into(obj, 42, 100);
    printf("size=%zu score=%lld\n", sz, (long long)score(obj));
    free(obj);
    dlclose(h);
    return 0;
}
```

Build the host once, then swap `libwidget.so` in place from v1.0 to v1.1:

```bash
fermix emit --lib widget_v1.fmx widget_v1
cc -shared -fPIC -std=c23 -O2 -Wall -Wextra -Werror widget_v1.c -I. -o libwidget.so
cc -std=c23 -O2 -Wall -Wextra -Werror host.c -ldl -o host
./host ./libwidget.so

fermix emit --lib widget_v1_1.fmx widget_v1_1
cc -shared -fPIC -std=c23 -O2 -Wall -Wextra -Werror widget_v1_1.c -I. -o libwidget.so
./host ./libwidget.so
```

Expected output (the host binary is not recompiled between runs):

```text
size=16 score=100
size=32 score=100
```

The generated header also declares the `.rodata` `"FMX1"` Value Witness Table symbol `fmx_vwt_widget_Widget` (`const fermix_vwt_t`) for hosts that need lifecycle operations such as `init_with_copy` and `destroy`. For a full end-to-end v1.0 → v1.1 hot-upgrade demo with a `#![forbid(unsafe_code)]` Rust host, ASan/UBSan C23 host, and `Drop` verification, see [examples/resilient_abi_upgrade/README.md](../../examples/resilient_abi_upgrade/README.md) and the [ABI specification](../abi.md).
