[简体中文](CONTRIBUTING.md) | English

# Contributing to the Fermix Programming Language

Thanks for helping build Fermix. This repository follows an independent single-maintainer (BDFL) governance model backed by deterministic mechanical gates and disciplined AI-agent workflows (see [AGENTS.md](AGENTS.md) and [docs/DECISIONS.en.md](docs/DECISIONS.en.md)).

## Ground Rules

- **Mechanical gates over prose**: Grammar, ownership/type checks, ABI layouts, cross-platform toolchain discovery, and repo hygiene are enforced by automated tests and `scripts/verify-governance.py`.
- **SPEC as SSOT**: Any change to language syntax, diagnostic codes, or ABI guarantees must update [SPEC.md](SPEC.md) and unit tests in the same pull request.
- **ADR before architectural shifts**: Major semantic, pipeline, or backend decisions must be recorded in [docs/DECISIONS.md](docs/DECISIONS.md) and [docs/DECISIONS.en.md](docs/DECISIONS.en.md) first.
- **Wheel-driven compiler stress testing**: Validate the compiler by building real-world pure-Fermix infrastructure (crypto primitives, codecs, protocol parsers, resilient ABI gateways) under dual C23 (ASan+UBSan) and `#![forbid(unsafe_code)]` Rust hosts. Never silently work around compiler bugs discovered along the way—capture a minimal reproducer and fix or track them directly.
- **Contract-scoped test organization**: Organize tests by module, function, or language contract boundary rather than creating files or appending tail regression cases per patch, PR, or ADR. When changing behavior without expanding the public API or language surface, update or consolidate existing capability tests in place. Name test files and cases for the contract behavior they verify—never for patch/ADR/Issue narratives—keep cross-module scenario tests concise, and wire every test suite into CI (no orphan scripts).
- **Toolchain-neutral & zero external dependencies**: Keep the main repository free of external dependencies (pure C23 runtime in `runtime/` and pure-Fermix self-hosted compiler) and never hardcode host compiler paths.

## Typical Workflow

1. Branch off the latest `main` (`feat/*`, `fix/*`, `agent/*`); never push directly to `main`.
2. Keep changes focused and reviewable; avoid unrelated refactors.
3. Run the default zero-Rust Stage-1 verification gates before opening a PR:
   ```sh
   python3 scripts/verify-bootstrap.py
   python3 scripts/verify-abi-v1.py
   python3 scripts/verify-governance.py
   python3 -m unittest discover -s tests -v
   ```
   *(The legacy Rust Stage-0 reference implementation has been archived to [fermix-lang/fermix-stage0-archive](https://github.com/fermix-lang/fermix-stage0-archive) and removed from this repository; see [docs/STAGE0_FREEZE.md](docs/STAGE0_FREEZE.md).)*
4. Use an English Conventional Commits PR title (e.g. `feat(check): enforce definition-site generic bounds`) place a collapsible `<details><summary>简体中文</summary>...</details>` section at the top before `## Summary`, and check only the verification items you actually ran in `.github/PULL_REQUEST_TEMPLATE.md`.

## Release Versioning & CI Triggers

- **Release tags (CalVer + compat suffix)**: Compiler releases use `vYYYY.MM.DD-<compat>` (first release tag: `v2026.12.29-abi1`), matching `.github/workflows/release.yml` (`tags: ["v*.*.*"]` and `^v[0-9]+\.[0-9]+\.[0-9]+([-.+][0-9A-Za-z.-]+)?$`). When writing `package.json` or Cargo SemVer constraints during packaging, omit leading zeros on month and day. Normative ABI version numbers (e.g., `ABI v1.0.0` / `1.0.0-beta.2`) remain independent and unchanged.
- **CI/CD workflow triggers** (post-`#1020`):
  - `codeql.yml`: daily schedule (`17 3 * * *`) + `workflow_dispatch` (does not run on every `push: main`).
  - `pr-abi-summary.yml`: path-filtered `pull_request` (`bootstrap/**`, `runtime/**`, `docs/abi.md`, `SPEC.md`, `scripts/abi_diff.py`, `tests/**`).
  - `notify-pin-sync.yml`: path-filtered `push: main` + `workflow_dispatch`.
  - `sync-issue-checklist.yml`: `push: main` only (not `pull_request: closed`).
  - `sync-agent-labels.yml`: `pull_request` (without `edited`) and `issue_comment` (`created`) requiring `/` in the comment body.

## Contact

Open an Issue or Discussion on [fermix-lang/fermix](https://github.com/fermix-lang/fermix), or email <sumingkai1@outlook.com>.
