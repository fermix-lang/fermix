[简体中文](CONTRIBUTING.md) | English

# Contributing to Fermix — Quick-Start

Welcome! This is the **1-page quick-start for contributors**. AI agents and automated factory pipelines should also read [AGENTS.md](AGENTS.md) in full.

## Single Strict PR Gate

All PRs (human and AI agent alike) pass through the exact same strict governance gate (`scripts/verify-governance.py`) with no lenient bypass lane:

- **PR title**: English Conventional Commits (e.g. `feat(check): add deterministic Drop analysis`).
- **PR body**: `<details><summary>简体中文</summary>...</details>` before `## Summary`, followed by `## Verification` checkboxes (existing org exemptions such as `dependabot[bot]` remain unchanged).
- **Safety guards**: `bootstrap/seed/fermix1.c` (`seed-break-glass` required) and sealed redlines apply to every PR.
- **GitHub Discussions is for humans only.** Doc Tavern audit verdicts and nightly relay ledgers live strictly in Git under [`docs/governance/doc-tavern/`](docs/governance/doc-tavern/INDEX.md).
- **Issue Templates**: Use `Factory Task` or `Bug Report` (3 core fields: **Goal**, **Acceptance Criteria**, **Forbidden Boundaries**).

## Local Verification

```sh
python3 scripts/verify-governance.py
python3 -m unittest tests/test_verify_governance.py
# When touching compiler or ABI:
python3 scripts/verify-bootstrap.py
python3 scripts/verify-abi-v1.py
```

## Core Rules

- **Keep SPEC in sync**: Syntax, diagnostic code, or ABI changes must update [SPEC.md](SPEC.md) in the same PR; major semantic/architecture changes need an ADR in [docs/DECISIONS.en.md](docs/DECISIONS.en.md) first.
- **Contract-scoped tests**: Name test files and cases for the contract they verify—never for patch/PR/Issue numbers.
- **Zero external dependencies**: Keep the main repo pure C23 (`runtime/`) and self-hosted Fermix with no hardcoded host compiler paths.

Questions? Open an Issue or Discussion on [fermix-lang/fermix](https://github.com/fermix-lang/fermix), or email <sumingkai1@outlook.com>.
