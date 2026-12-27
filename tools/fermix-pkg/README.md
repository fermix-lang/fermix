# `fermix-pkg`

Standalone zero-dependency **pure-Fermix** sibling tool (`fermix_pkg_core.fmx` + `fermix_pkg.fmx`) plus pure Python 3 stdlib reference implementation for Fermix **`.fmxlib` (`FMXPKG1`)** binary containers, **`#209` crypto-agile inline signing envelope / `alg_id` registry**, and **`fermix.toml` / `fermix.lock`** manifests (`Refs: #84, #209, #264`).

Specification: [`docs/specs/FMXLIB_AND_MANIFEST_RFC.md`](../../docs/specs/FMXLIB_AND_MANIFEST_RFC.md) and [`docs/abi.md`](../../docs/abi.md).

## Architecture (Pure-Fermix, Zero Core Compiler Bloat)

- **`fermix_pkg_core.fmx`** (100% freestanding: zero `extern "C"`, zero `raw(Mem)`, zero `raw(FFI)`, zero heap allocation; verified with `fermix1 emit --profile=freestanding` + `gcc -std=c23 -ffreestanding -Werror`):
  - Pure-Fermix **SHA-256**, **SHA-512 + RFC 8032 Ed25519**, and **IEEE CRC-32**.
  - `FMXPKG1` structural validator and `O(log N)` TOC binary search.
  - 24-byte inline signature envelope (`<HBBI16s` + `sig_bytes`) and canonical `FMXSIG1\0` signing transcript binding payload digest, `"FMX1"` ABI hash, `has_untrusted_asm` bit, and canonically sorted `declared_caps`.
  - Fail-Closed `#209` crypto policy table: `0x8001` (Ring 3 local pure-Fermix Ed25519, rejecting `RING0_EXEC` / `BRIDGE_CTL`) is supported end-to-end; Core PQ/Hybrid (`0x0002–0x0009`), disabled legacy `0x0101`, and unknown IDs **fail-closed** (never fake-pass or silently downgrade).
- **`fermix_pkg.fmx`** (thin hosted CLI linked against `fermix_pkg_core.fmx` + `runtime/fermix_std.c`, keeping core `fermix1` untouched and `< 1 MiB`):
  - Subcommands: `pack`, `inspect`, `verify`, `extract-obj`, `keygen`, `sign`, `verify-sig`.
- **`fmxlib.py` / `crypto_registry.py` / `fermix_pkg.py`**: Python 3 stdlib reference modules for `fermix.toml` / `fermix.lock` manifest checks and wire-format cross-verification.

## Build & Verify (Pure-Fermix)

```bash
# Build pure-Fermix binary (verifies freestanding core + C23 -Werror)
python3 tools/fermix-pkg/build.py --sanitize -o /tmp/fermix-pkg

# Run RFC 8032 Ed25519 keygen, deterministic pack, sign, and verify-sig
/tmp/fermix-pkg keygen --seed-hex 9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60
/tmp/fermix-pkg pack \
  --name demo --version 0.1.0 --abi-version FMX1 \
  --header abi/public.h \
  --obj x86_64-linux-gnu=build/x86_64.o \
  --capability FS_READ \
  -o dist/demo.fmxlib
/tmp/fermix-pkg sign dist/demo.fmxlib \
  --seed-hex 9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60 \
  -o dist/demo.signed.fmxlib
/tmp/fermix-pkg verify-sig dist/demo.signed.fmxlib \
  --pubkey-hex d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a \
  --target x86_64-linux-gnu --abi-version FMX1
```

## 简体中文用法（纯 Fermix CLI 与 Python 参考工具）

- **编译并运行纯 Fermix `fermix-pkg`**：
  ```bash
  python3 tools/fermix-pkg/build.py --sanitize -o /tmp/fermix-pkg
  /tmp/fermix-pkg pack --name demo --version 0.1.0 --abi-version FMX1 \
    --header abi/public.h --obj x86_64-linux-gnu=build/x86_64.o -o dist/demo.fmxlib
  /tmp/fermix-pkg verify dist/demo.fmxlib --target x86_64-linux-gnu --abi-version FMX1
  /tmp/fermix-pkg extract-obj dist/demo.fmxlib --target x86_64-linux-gnu -o out/demo.o
  ```
- **校验 `fermix.toml`（含 `[security].allow_caps` 与 `#209` 签名算法策略）与生成/检测 `fermix.lock`**：
  ```bash
  python3 tools/fermix-pkg/fermix_pkg.py check-manifest fermix.toml
  python3 tools/fermix-pkg/fermix_pkg.py lock fermix.toml -o fermix.lock
  python3 tools/fermix-pkg/fermix_pkg.py lock fermix.toml --check
  ```

## Tests

```bash
python3 tools/fermix-pkg/verify.py
# or directly:
python3 -m unittest discover -s tools/fermix-pkg/tests -v
```
