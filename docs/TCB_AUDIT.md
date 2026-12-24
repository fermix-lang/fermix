# Trusted Computing Base (TCB) Audit & Seed Hygiene

> **Note / 说明** *(last synced at commit `d4c7ae8` / 最后同步基线：`d4c7ae8`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

> **Tracking**: Refs #393 (Item 3: TCB auditability & `bootstrap/seed/fermix1.c` commit-noise hygiene).
> **Related**: [Threat Model & Security Boundaries](THREAT_MODEL.md), [Stage-0 Freeze & Zero-Rust Self-Hosting Guide](STAGE0_FREEZE.md), [Binary Size Budget](BINARY_SIZE_BUDGET.md), [Security Policy](../SECURITY.md).

## 1. TCB Surface Inventory

Baseline measured on `main` (`d4c7ae8`):

| Component | Path | Lines | Bytes | SHA-256 | Role |
| --- | --- | ---: | ---: | --- | --- |
| Zero-Rust Stage-1 C23 seed | `bootstrap/seed/fermix1.c` | 67,430 | 3,495,651 (~3.33 MiB) | `9a339dfdcde35d184c68140a21fcfdcc95f46c4fe5542fbf9d793c8a96178840` | Deterministically generated plain-text ISO C23 compiler seed; compiled into `stage1_seed` and replaced only via fixed-point refresh. |
| Pure C23 runtime | `runtime/fermix_std.c` | 2,305 | 67,634 (~66.0 KiB) | `94b76efa62d0c9d05e47e50890e2308e884d4fa357a97038cc19122f6f43be71` | Handwritten freestanding/hosted runtime helpers linked into Stage-1 and compiled Fermix programs. |
| Runtime ABI header | `runtime/fermix_std.h` | 365 | 13,263 (~13.0 KiB) | `658b85a902c96e95df30df3e212c54ff99281f1acda70c566ed57908eeab3c69` | Public C23 runtime interface declarations. |
| Host C23 compiler boundary | `gcc` / `clang` / `CC` | external | external | host toolchain | Compiles `bootstrap/seed/fermix1.c` + `runtime/fermix_std.c` with `-std=c23 -O2 -Wall -Wextra -Werror`. |

Total checked-in C/H TCB footprint: **70,100 lines / 3,576,548 bytes** (of which **97.7%** by bytes is the generated seed `bootstrap/seed/fermix1.c`, and **2.3%** is the handwritten runtime `runtime/fermix_std.{c,h}`).

## 2. Commit-Noise & Diff Hygiene

Before this change, `bootstrap/seed/fermix1.c` appeared in frequent automated PRs (100 of the last 100 commits touching `bootstrap/seed/fermix1.c` were `chore(seed): refresh bootstrap/seed/fermix1.c`), triggered on every `push` to `main` touching `bootstrap/stage1/**`.

Mitigations in place:

1. **`.gitattributes` diff suppression & Linguist tagging**
   ```gitattributes
   bootstrap/seed/fermix1.c text eol=lf linguist-generated=true -diff
   ```
   - `linguist-generated=true` collapses the generated seed in GitHub PR diffs and excludes it from repository language statistics.
   - `-diff` suppresses multi-megabyte textual hunks in local `git diff` output while **preserving** non-zero exit status from `git diff --quiet bootstrap/seed/fermix1.c` when file contents change (verified by `tests/test_tcb_seed_hygiene.py`).
   - `text eol=lf` keeps line endings deterministic for SHA-256 fixed-point checks.

2. **Coalesced refresh cadence (`.github/workflows/seed-refresh.yml`)**
   - Removed the per-commit `on.push` trigger on `main` (`paths: ["bootstrap/stage1/**"]`) so individual compiler PRs do not each spawn a 2.7 MiB seed-refresh PR.
   - Kept:
     - `schedule`: daily cron `"30 20 * * *"` (coalesces all `main` commits of the day into at most one refresh PR),
     - `release`: `types: [published]` (ensures published releases refresh the seed if needed),
     - `workflow_dispatch`: manual on-demand refresh when immediate convergence is desired,
     - `concurrency`: `group: seed-refresh-main` with `cancel-in-progress: true`.

3. **Governance & CI interaction**
   - **PR Governance (`.github/workflows/pr-governance.yml`)**: Pull requests editing `bootstrap/seed/fermix1.c` remain blocked unless labeled `seed-break-glass`.
   - **PR CI (`.github/workflows/ci.yml`)**: Runs `python3 scripts/verify-bootstrap.py --decoupled --out-stage1 /tmp/fermix1_ci`, proving multi-pass Stage-1 fixed-point convergence (`SHA-256(stage3.c) == SHA-256(stage4.c)`) without requiring `bootstrap/seed/fermix1.c` to be updated in the same PR.
   - **Main push CI (`.github/workflows/ci.yml`)**: Strict fixed-point verification (`python3 scripts/verify-bootstrap.py --out-stage1 /tmp/fermix1_ci`) is intentionally preserved. Between a `bootstrap/stage1/**` merge and the next scheduled/release/manual refresh PR, strict `main` push seed-parity checks will surface drift until the coalesced refresh lands.

## 3. Verification Commands

```bash
# Measure TCB surface and verify .gitattributes + seed-refresh.yml invariants
python3 -m unittest tests/test_tcb_seed_hygiene.py tests/test_seed_refresh_automation.py

# Check resolved git attributes on the seed
git check-attr -a bootstrap/seed/fermix1.c

# Full fixed-point bootstrap verification
python3 scripts/verify-bootstrap.py --from-seed
```
