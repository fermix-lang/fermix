#!/usr/bin/env python3
"""Mechanical repository governance gate for the Fermix programming language."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES: tuple[str, ...] = (
    "LICENSE",
    "LICENSE-MULAN",
    "AGENTS.md",
    "SPEC.md",
    "ssot/manifest.json",
    "SECURITY.md",
    "README.md",
    "README.zh-CN.md",
    "CONTRIBUTING.md",
    "CONTRIBUTING.en.md",
    "docs/DECISIONS.md",
    "docs/DECISIONS.en.md",
    "docs/STAGE0_FREEZE.md",
    "docs/STAGE0_FREEZE.zh-CN.md",
    ".gitattributes",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/workflows/ci.yml",
    ".github/workflows/pr-governance.yml",
)

STAGE0_FREEZE_NON_EMPTY_FILES: tuple[str, ...] = (
    "bootstrap/seed/fermix1.c",
    "docs/STAGE0_FREEZE.md",
    "docs/STAGE0_FREEZE.zh-CN.md",
)

USES_RE = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)")
SHA_PIN_RE = re.compile(r"^[^@]+@(?:[0-9a-f]{40}|[0-9a-f]{64})$")
CONVENTIONAL_TITLE_RE = re.compile(
    r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9._/-]+\))?!?: .+"
)
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
STAGE1_CMD_RE = re.compile(r'cstr_eq\(cmd,\s*"([a-z0-9-]+)"\)')
STALE_SHA40_EN_RE = re.compile(r"40-char(?![^\n]*64-char)", re.IGNORECASE)
STALE_SHA40_ZH_RE = re.compile(r"40\s*位(?![^\n]*64\s*位)")
STALE_STAGE0_TITLE_RE = re.compile(
    r"(?m)^#\s+Fermix\b[^\n]*Stage-0\s*(?:Compiler|编译器)"
)
STALE_V02_H1_RE = re.compile(r"(?m)^#\s+Fermix\b[^\n]*v0\.2\b")
H1_LINE_RE = re.compile(r"(?m)^#\s+(.+)$")
# Split Lean schema contract:
# - `lean_obligation_schema` (`fmx-lean-v1`): emitted by `fermix1 emit-lean`
#   and verified by `fermix-formal/scripts/verify_emitted_lean.py`.
# - `lean_bridge_schema` (`fmx-lean-v2`): Lean bridge schema tracked in
#   `ssot/manifest.json` (`lean_schema` / `lean_bridge_schema`).
LEAN_OBLIGATION_SCHEMA = "fmx-lean-v1"
LEAN_BRIDGE_SCHEMA = "fmx-lean-v2"
STALE_ACTIVE_DOC_TOKENS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("stale ABI tag `1.0-rc1`", re.compile(r"\b1\.0-rc1\b")),
    ("stale CLI binary `fermix1 emit-`", re.compile(r"\bfermix1\s+emit-")),
    (
        "stale Lean bridge schema `fmx-lean-v1` (use `lean_bridge_schema` `fmx-lean-v2`, or qualify `emit-lean` / `lean_obligation_schema`)",
        re.compile(
            r"(?im)^(?!.*\b(?:emit-lean|lean_obligation_schema|obligation)\b).*?\bfmx-lean-v1\b"
        ),
    ),
)
STALE_CHANGELOG_TRAP_RE = re.compile(r"`fermix_trap`\s+C\s+ABI")
STALE_SPEC_FLAT_RESULT_RE = re.compile(r"bool\s+is_err\s*;")
SPEC_ABI_VERSION_RE = re.compile(
    r"(?m)^###\s+\d+\.\d+\s+(ABI v[0-9.]+(?:-[0-9A-Za-z.]+)?(?:\s+RC)?)\s+\(`([^`]+)`\)"
)
CLI_JSON_VERSION_RE = re.compile(
    r'\\"version\\":\\"([^"\\]+)\\",\\"abi\\":\\"([^"\\]+)\\"'
)
TV_FORMAL_SHA_RE = re.compile(r'(?m)^FERMIX_FORMAL_SHA\s*=\s*"([0-9a-f]{40})"')
ORG_WORKFLOW_USES_RE = re.compile(
    r"fermix-lang/\.github/\.github/(?:workflows|actions)/[^\s@]+@([0-9a-f]{40}|[0-9a-f]{64})"
)
ORG_WORKFLOW_ANY_REF_RE = re.compile(r"fermix-lang/\.github/[^\s#]+")
CONTROL_PLANE_REF_RE = re.compile(
    r"(?m)^\s*control_plane_ref:\s*([0-9a-f]{40}|[0-9a-f]{64})\s*$"
)
CONTROL_PLANE_REF_ANY_RE = re.compile(r"(?m)^\s*control_plane_ref:\s*([^\s#]+)\s*$")
SSOT_WHEELS_COUNT_RE = re.compile(
    r"<!--\s*SSOT:fermix_wheels_count\s*-->(\d+)<!--\s*/SSOT\s*-->"
)
AGENTS_SEMVER_RE = re.compile(
    r"(?<![\d.])\bv?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)(?![\w.-])"
)
SPEC_PARAM_MODE_RE = re.compile(r"(?m)^ParamMode\s*=\s*([^;]+);")
ORG_PINNED_WORKFLOWS: tuple[str, ...] = (
    ".github/workflows/ci.yml",
    ".github/workflows/ci-refresh-open-prs.yml",
    ".github/workflows/domino-leaf-batch.yml",
    ".github/workflows/mirror-cn.yml",
    ".github/workflows/pr-auto-merge.yml",
    ".github/workflows/pr-governance.yml",
    ".github/workflows/sync-agent-labels.yml",
    ".github/workflows/sync-issue-checklist.yml",
)
STAGE1_C23_EMIT_SOURCES: tuple[str, ...] = ("emit_c23.fmx", "emit_expr.fmx")
SPEC_REQUIRED_PARAM_MODES: tuple[str, ...] = ("let", "in", "inout", "sink", "comptime")
SPEC_REQUIRED_KEYWORDS: tuple[str, ...] = ("errdefer", "ghost", "observe", "in")


def check_required_and_forbidden_files() -> list[str]:
    errors: list[str] = []
    for rel in REQUIRED_FILES:
        if not (ROOT / rel).is_file():
            errors.append(f"Missing required governance file: {rel}")
    if (ROOT / "TODO.md").exists():
        errors.append("Root TODO.md is forbidden by Fermix repository governance (use GitHub Issues/Discussions).")
    return errors


def check_stage0_freeze_artifacts() -> list[str]:
    errors: list[str] = []
    for rel in STAGE0_FREEZE_NON_EMPTY_FILES:
        path = ROOT / rel
        if not path.is_file():
            errors.append(f"Missing required Stage-0 freeze artifact: {rel}")
            continue
        if path.stat().st_size == 0 or not path.read_text(encoding="utf-8").strip():
            errors.append(f"Stage-0 freeze artifact must be non-empty: {rel}")
    return errors


def check_zero_external_deps() -> list[str]:
    """Verify zero-Rust main repo invariant (Stage-0 archived in fermix-lang/fermix-stage0-archive)."""
    errors: list[str] = []
    for retired in ("Cargo.toml", "Cargo.lock", "crates"):
        if (ROOT / retired).exists():
            errors.append(
                f"Legacy Stage-0 Rust path `{retired}` must not exist in fermix main "
                "(archived in fermix-lang/fermix-stage0-archive)."
            )
    for req in ("runtime/fermix_std.c", "runtime/fermix_std.h"):
        if not (ROOT / req).is_file():
            errors.append(f"Missing required pure-C runtime file: {req}")
    return errors


ACTIVE_HARDCODED_PATH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hardcoded sandbox gcc15 path", re.compile(r"/tmp/tools/gcc15")),
    ("hardcoded /usr/local/cargo/bin path", re.compile(r"/usr/local/cargo/bin/")),
    ("hardcoded /usr/bin/gcc path", re.compile(r'"/usr/bin/gcc"')),
    ("hardcoded /usr/bin/as path", re.compile(r'"/usr/bin/as"')),
)


LEGACY_TEST_FILENAME_ALLOWLIST: frozenset[str] = frozenset()
FORBIDDEN_TEST_NAME_RE = re.compile(
    r"(?:(?:^|_)(?:test_)?(?:issue|wave|phase)\d+|_\d{2,4}\.(?:py|fmx)$|(?:issue|rfc|adr|wave|phase)_\d+|regression|edge_case)",
    re.IGNORECASE,
)
RETIRED_WORKFLOW_CRATES_RE = re.compile(
    r"""(?:^|[\s"'=:,\[])crates(?:/|[\s"',\]]|$)"""
)


def check_test_naming_hygiene(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    for test_root in ("tests", "bootstrap/stage1/tests"):
        tdir = root / test_root
        if not tdir.is_dir():
            continue
        for tfile in sorted(tdir.rglob("*")):
            if not tfile.is_file() or tfile.suffix not in {".py", ".fmx"}:
                continue
            rel = tfile.relative_to(root).as_posix()
            if rel in LEGACY_TEST_FILENAME_ALLOWLIST:
                continue
            if FORBIDDEN_TEST_NAME_RE.search(tfile.name):
                errors.append(
                    f"{rel}: Issue/Wave/RFC/ADR/regression/edge_case test filename forbidden; "
                    "use a contract-scoped name"
                )
    return errors


def check_workflow_deleted_paths(root: Path = ROOT) -> list[str]:
    """Fail if any workflow references retired Stage-0 `crates/` as a live package/build path."""
    errors: list[str] = []
    wf_dir = root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return errors
    for yml in sorted(wf_dir.glob("*.yml")):
        rel = yml.relative_to(root).as_posix()
        for lineno, line in enumerate(yml.read_text(encoding="utf-8").splitlines(), start=1):
            if line.lstrip().startswith("#"):
                continue
            code_part = line.split(" #", 1)[0]
            if RETIRED_WORKFLOW_CRATES_RE.search(code_part):
                errors.append(
                    f"{rel}:{lineno}: workflow references retired Stage-0 `crates/` directory "
                    "(use `runtime/` instead)"
                )
    return errors


def check_crates_hygiene(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    skip_self = {"scripts/verify-governance.py", "tests/test_verify_governance.py"}
    for sub in ("scripts", "tests", "bootstrap/stage1/tests"):
        sub_dir = root / sub
        if not sub_dir.is_dir():
            continue
        for py_file in sorted(sub_dir.rglob("*.py")):
            rel = py_file.relative_to(root).as_posix()
            if rel in skip_self:
                continue
            text = py_file.read_text(encoding="utf-8")
            for label, pattern in ACTIVE_HARDCODED_PATH_PATTERNS:
                for match in pattern.finditer(text):
                    lineno = text.count("\n", 0, match.start()) + 1
                    errors.append(f"{rel}:{lineno}: forbidden {label}")
    errors.extend(check_test_naming_hygiene(root))
    return errors


ACTION_TAG_COMMENT_RE = re.compile(r"#\s*(v[0-9][0-9A-Za-z.\-_]*)\s*$")
TOP_LEVEL_PERMISSIONS_RE = re.compile(r"(?m)^permissions:[ \t]*(?:\S|$)")
RUNS_ON_RE = re.compile(r"(?m)^[ \t]*runs-on:[ \t]*\S")
TIMEOUT_MINUTES_RE = re.compile(r"(?m)^[ \t]*timeout-minutes:[ \t]*\d+")
PULL_REQUEST_TARGET_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:-[ \t]*)?pull_request_target[ \t]*(?::|$)"
)
CHECKOUT_ACTION_RE = re.compile(r"(?:^|/)checkout@")
PERSIST_CRED_FALSE_RE = re.compile(r"persist-credentials:[ \t]*false")
C_STRING_LITERAL_RE = re.compile(r'"(?:\\.|[^"\\])*"')
DEFINED_FMX_SYM_RE = re.compile(r"\b(fmx_[a-z0-9_]+)\s*\(")

TagMap = tuple[dict[str, str], dict[str, str]]
TagFetcher = Callable[[str], TagMap | None]


def _strip_yaml_comments(text: str) -> str:
    return re.sub(r"(?m)^[ \t]*#.*", "", text)


def _extract_step_block(lines: list[str], start_idx: int) -> str:
    key_col = lines[start_idx].index("uses:")
    out: list[str] = []
    for line in lines[start_idx + 1 :]:
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if indent < key_col:
            break
        out.append(line)
    return "\n".join(out)


def _fetch_upstream_tags(repo: str) -> TagMap | None:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    try:
        proc = subprocess.run(
            ["git", "ls-remote", "--tags", f"https://github.com/{repo}"],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    by_tag: dict[str, str] = {}
    tag_of_sha: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, ref_name = parts
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            continue
        m = re.match(r"^refs/tags/(.+?)(\^\{\})?$", ref_name)
        if not m:
            continue
        tag, is_deref = m.group(1), bool(m.group(2))
        if is_deref or tag not in by_tag:
            by_tag[tag] = sha
            tag_of_sha.setdefault(sha, tag)
    return by_tag, tag_of_sha


def _major_tag(tag: str) -> str:
    m = re.match(r"^(v\d+)", tag)
    return m.group(1) if m else tag


def verify_action_tag_pins(
    tasks: list[tuple[str, int, str, str, str]],
    fetcher: TagFetcher = _fetch_upstream_tags,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    cache: dict[str, TagMap | None] = {}

    for rel, lineno, repo, pin, tag in tasks:
        if repo not in cache:
            cache[repo] = fetcher(repo)
        info = cache[repo]
        if info is None:
            warnings.append(
                f"{rel}:{lineno}: skipped upstream tag check for `{repo}` (network unavailable)"
            )
            continue
        by_tag, tag_of_sha = info
        exact = by_tag.get(tag)
        if exact is not None:
            if exact == pin:
                continue
            actual = tag_of_sha.get(pin)
            if actual is None:
                errors.append(
                    f"{rel}:{lineno}: `{repo}@{pin[:12]}...` is not any published tag commit on `{repo}` (comment claims `{tag}`)"
                )
            elif _major_tag(actual) == _major_tag(tag):
                warnings.append(
                    f"{rel}:{lineno}: `{repo}` pin resolves to `{actual}` while comment says `{tag}`"
                )
            else:
                errors.append(
                    f"{rel}:{lineno}: `{repo}` pin resolves to `{actual}`, mismatching major of comment `{tag}`"
                )
            continue

        actual = tag_of_sha.get(pin)
        if actual is not None:
            errors.append(
                f"{rel}:{lineno}: tag `{tag}` does not exist on `{repo}`; pin resolves to `{actual}`"
            )
        else:
            warnings.append(
                f"{rel}:{lineno}: could not verify tag `{tag}` or pin `{pin[:12]}...` on `{repo}`"
            )
    return errors, warnings


def check_actions_sha_pinning(
    root: Path = ROOT,
    *,
    skip_pin_check: bool | None = None,
    tag_fetcher: TagFetcher = _fetch_upstream_tags,
) -> list[str]:
    errors: list[str] = []
    wf_dir = root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return ["Missing .github/workflows/ directory."]

    if skip_pin_check is None:
        skip_pin_check = os.environ.get("SKIP_PIN_CHECK") == "1"

    pin_tasks: list[tuple[str, int, str, str, str]] = []

    for yml in sorted(wf_dir.glob("*.yml")):
        rel = yml.relative_to(root).as_posix()
        text = yml.read_text(encoding="utf-8")
        stripped = _strip_yaml_comments(text)

        if not TOP_LEVEL_PERMISSIONS_RE.search(stripped):
            errors.append(f"{rel}: missing explicit top-level `permissions:` block")
        if RUNS_ON_RE.search(stripped) and not TIMEOUT_MINUTES_RE.search(stripped):
            errors.append(f"{rel}: jobs using `runs-on:` must declare `timeout-minutes:`")
        if PULL_REQUEST_TARGET_RE.search(stripped):
            errors.append(f"{rel}: `pull_request_target` is forbidden by supply-chain governance")

        lines = text.splitlines()
        for idx, line in enumerate(lines):
            lineno = idx + 1
            if line.lstrip().startswith("#"):
                continue
            m = USES_RE.match(line)
            if not m:
                continue
            target = m.group(1)
            if target.startswith("./"):
                continue
            if not SHA_PIN_RE.match(target):
                errors.append(
                    f"{rel}:{lineno}: GitHub Action `{target}` must be pinned to a "
                    "40-char (SHA-1) or 64-char (SHA-256) commit SHA"
                )
                continue

            if CHECKOUT_ACTION_RE.search(target):
                step_body = _extract_step_block(lines, idx)
                if not PERSIST_CRED_FALSE_RE.search(step_body):
                    errors.append(
                        f"{rel}:{lineno}: `{target}` step must explicitly set `persist-credentials: false`"
                    )

            tag_m = ACTION_TAG_COMMENT_RE.search(line)
            if tag_m and not skip_pin_check:
                action_path, pin = target.rsplit("@", 1)
                parts = action_path.split("/")
                if len(parts) >= 2 and len(pin) == 40:
                    pin_tasks.append((rel, lineno, f"{parts[0]}/{parts[1]}", pin, tag_m.group(1)))

    if pin_tasks and not skip_pin_check:
        pin_errors, pin_warnings = verify_action_tag_pins(pin_tasks, fetcher=tag_fetcher)
        for warning in pin_warnings:
            print(f"Governance warning: {warning}", file=sys.stderr)
        errors.extend(pin_errors)

    return errors


def check_stage1_runtime_abi_contract(root: Path = ROOT) -> list[str]:
    """Verify every `fmx_*(` runtime call emitted by Stage-1 C23 codegen exists in `fermix_std.h` or inline preamble."""
    errors: list[str] = []
    src_dir = root / "bootstrap" / "stage1" / "src"
    runtime_hdr = root / "runtime" / "fermix_std.h"
    emit_paths = sorted(
        {
            p
            for name in STAGE1_C23_EMIT_SOURCES
            for p in (
                ([src_dir / name] if (src_dir / name).is_file() else [])
                + list(src_dir.glob(f"{Path(name).stem}_*.fmx"))
            )
            if p.is_file()
        }
    )
    if not emit_paths or not runtime_hdr.is_file():
        return ["Missing emit_c23.fmx/emit_expr.fmx or fermix_std.h for Stage-1 runtime ABI contract check."]

    emitted_by_file: list[tuple[str, list[str]]] = []
    total_emitted = 0
    for emit_path in emit_paths:
        syms = sorted(
            {
                sym
                for lit in C_STRING_LITERAL_RE.findall(emit_path.read_text(encoding="utf-8"))
                for sym in DEFINED_FMX_SYM_RE.findall(lit)
            }
        )
        emitted_by_file.append((emit_path.name, syms))
        total_emitted += len(syms)
    if total_emitted == 0:
        return ["Stage-1 C23 emitters emitted zero `fmx_*` runtime calls (unexpected parser drift)."]

    defined = set(DEFINED_FMX_SYM_RE.findall(runtime_hdr.read_text(encoding="utf-8")))
    # Also recognize self-contained `static FMX_INLINE` helpers emitted inline by Stage-1 preamble.
    inline_def_re = re.compile(
        r'FMX_MAYBE_UNUSED\s+static\s+(?:FMX_INLINE|inline)\s+[^({;"\n]+?\b(fmx_[a-z0-9_]+)\s*\('
    )
    for emit_path in emit_paths:
        defined.update(inline_def_re.findall(emit_path.read_text(encoding="utf-8")))

    for src_name, syms in emitted_by_file:
        for sym in syms:
            if sym not in defined:
                errors.append(
                    f"Stage-1 {src_name} emits runtime call `{sym}(...)` which is missing from runtime/fermix_std.h"
                )
    return errors


STALE_README_SIZE_CLAIM_RE = re.compile(
    r"(?:under\s+1\s*mb|不到\s*1\s*mb|低于\s*1\s*mib|<=\s*1\s*mib|\b1\s*mib\s*预算|<=\s*2\s*mib)",
    re.IGNORECASE,
)


def check_binary_size_budget_doc(root: Path = ROOT) -> list[str]:
    """Verify docs/BINARY_SIZE_BUDGET.md and README*.md stay synced with size budgets."""
    errors: list[str] = []
    budget_doc = root / "docs" / "BINARY_SIZE_BUDGET.md"
    if not budget_doc.is_file():
        errors.append("Missing required binary size budget policy doc: docs/BINARY_SIZE_BUDGET.md")
    else:
        text = budget_doc.read_text(encoding="utf-8")
        if "FERMIX1_SIZE_LIMIT_BYTES" not in text:
            errors.append(
                "docs/BINARY_SIZE_BUDGET.md must reference `FERMIX1_SIZE_LIMIT_BYTES` "
                "(budget SSOT in scripts/verify-bootstrap.py)."
            )

    for rel in ("README.md", "README.zh-CN.md"):
        doc = root / rel
        if not doc.is_file():
            continue
        doc_text = doc.read_text(encoding="utf-8")
        for match in STALE_README_SIZE_CLAIM_RE.finditer(doc_text):
            lineno = doc_text.count("\n", 0, match.start()) + 1
            errors.append(
                f"{rel}:{lineno}: stale binary size claim `{match.group(0)}` "
                "(sync with docs/BINARY_SIZE_BUDGET.md v4: core <= 8 MiB, fermix-full <= 10 MiB)"
            )
    return errors


# Legacy unquoted shell-interpolation sites pending Issue #353 remediation.
# Format: (relative_path, normalized_stripped_line) -> max allowed occurrences.
LEGACY_SHELL_EXEC_ALLOWLIST: dict[tuple[str, str], int] = {
    ("bootstrap/stage1/src/cache.fmx", 'fmx_str_push_cstr(cmd, "d=\'");'): 3,
    ("bootstrap/stage1/src/cli.fmx", 'fmx_str_push_cstr(rm_cmd, "rm -f \'");'): 3,
}
UNQUOTED_SHELL_EXEC_RE = re.compile(
    r'fmx_str_(?:push|from)_cstr\((?:[^",\n]+,\s*)?"'
    r"(?:d='|(?:rm\s+-[a-zA-Z]+\s+|test\s+-[a-zA-Z]+\s+|cp\s+|mv\s+"
    r"|mkdir\s+-p\s+|chmod\s+[^\"']*\s+|cd\s+|sh\s+-c\s+)')",
)


def check_stage1_shell_exec_hygiene(root: Path = ROOT) -> list[str]:
    """Reject new unquoted single-quote shell interpolation feeding fermix_os_exec."""
    errors: list[str] = []
    src_dir = root / "bootstrap" / "stage1" / "src"
    if not src_dir.is_dir():
        return errors

    counts: dict[tuple[str, str], int] = {}
    for fmx in sorted(src_dir.glob("*.fmx")):
        rel = fmx.relative_to(root).as_posix()
        text = fmx.read_text(encoding="utf-8")
        if "fermix_os_exec" not in text:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("//"):
                continue
            if not UNQUOTED_SHELL_EXEC_RE.search(stripped):
                continue
            key = (rel, stripped)
            counts[key] = counts.get(key, 0) + 1
            limit = LEGACY_SHELL_EXEC_ALLOWLIST.get(key)
            if limit is None:
                errors.append(
                    f"{rel}:{lineno}: unquoted shell interpolation feeding fermix_os_exec "
                    f"(use shell_push_quoted_handle/shell_push_quoted_cstr): {stripped}"
                )
            elif counts[key] > limit:
                errors.append(
                    f"{rel}:{lineno}: legacy allowlisted shell interpolation exceeded ratchet "
                    f"limit ({counts[key]} > {limit}; pending #353): {stripped}"
                )
    return errors


def check_spec_diagnostic_codes(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    spec_md = root / "SPEC.md"
    checker_fmx = root / "bootstrap" / "stage1" / "src" / "checker.fmx"
    if not spec_md.is_file() or not checker_fmx.is_file():
        return ["Missing checker.fmx or SPEC.md for diagnostic sync audit."]

    spec_text = spec_md.read_text(encoding="utf-8")
    sources: tuple[tuple[str, Path], ...] = (
        ("bootstrap/stage1/src/checker.fmx", checker_fmx),
        ("bootstrap/stage1/src/hir_cfg.fmx", root / "bootstrap" / "stage1" / "src" / "hir_cfg.fmx"),
        ("bootstrap/stage1/src/flatten_audit.fmx", root / "bootstrap" / "stage1" / "src" / "flatten_audit.fmx"),
        ("scripts/verify-stress.py", root / "scripts" / "verify-stress.py"),
    )
    diag_code_re = re.compile(r"""['"](E\d{4})['"]""")
    for rel, src_path in sources:
        if not src_path.is_file():
            continue
        codes = sorted(set(diag_code_re.findall(src_path.read_text(encoding="utf-8"))))
        for code in codes:
            if code not in spec_text:
                errors.append(f"Diagnostic code {code} exists in {rel} but is undocumented in SPEC.md")
    return errors



def check_doc_ssot_invariants(root: Path = ROOT) -> list[str]:
    """Verify doc links, Stage-1 CLI subcommand inventory, README titles, and SHA wording."""
    errors: list[str] = []

    # 1. Stage-1 CLI subcommand inventory (bootstrap/stage1/fermix1.fmx <-> README*.md)
    fermix1 = root / "bootstrap" / "stage1" / "fermix1.fmx"
    if fermix1.is_file():
        subcmds = sorted(set(STAGE1_CMD_RE.findall(fermix1.read_text(encoding="utf-8"))))
        for rel in ("README.md", "README.zh-CN.md"):
            doc = root / rel
            if not doc.is_file():
                continue
            text = doc.read_text(encoding="utf-8")
            if STALE_STAGE0_TITLE_RE.search(text):
                errors.append(
                    f"{rel}: stale Stage-0 compiler H1 title (Stage-0 is frozen per ADR-10)"
                )
            for cmd in subcmds:
                if f"fermix {cmd}" not in text and f"|{cmd}" not in text and f"{cmd}|" not in text:
                    errors.append(
                        f"{rel}: Stage-1 CLI subcommand `{cmd}` from bootstrap/stage1/fermix1.fmx "
                        "is undocumented"
                    )

    # 1a. Stage-1 stdlib module inventory (bootstrap/stage1/stdlib_*.fmx <-> README*.md)
    stage1_dir = root / "bootstrap" / "stage1"
    if stage1_dir.is_dir():
        stdlib_files = sorted(p.name for p in stage1_dir.glob("stdlib_*.fmx"))
        for rel in ("README.md", "README.zh-CN.md"):
            doc = root / rel
            if not doc.is_file():
                continue
            text = doc.read_text(encoding="utf-8")
            for mod in stdlib_files:
                if mod not in text:
                    errors.append(
                        f"{rel}: Stage-1 stdlib module `{mod}` from bootstrap/stage1/ "
                        "is undocumented"
                    )

    # 1b. SPEC.md ABI version <-> README*.md SSOT sync
    spec_md = root / "SPEC.md"
    if spec_md.is_file():
        spec_match = SPEC_ABI_VERSION_RE.search(spec_md.read_text(encoding="utf-8"))
        if spec_match:
            abi_label, abi_semver = spec_match.group(1), spec_match.group(2)
            for rel in ("README.md", "README.zh-CN.md"):
                doc = root / rel
                if not doc.is_file():
                    continue
                text = doc.read_text(encoding="utf-8")
                if abi_label not in text or abi_semver not in text:
                    errors.append(
                        f"{rel}: ABI version drifted from SPEC.md "
                        f"(expected `{abi_label}` / `{abi_semver}`)"
                    )

    # 2. No stale 40-char-only SHA pinning wording in governance docs
    sha_docs = (
        "AGENTS.md",
        "README.md",
        "README.zh-CN.md",
        "docs/DECISIONS.md",
        "docs/DECISIONS.en.md",
        "docs/STAGE0_FREEZE.md",
        "docs/STAGE0_FREEZE.zh-CN.md",
    )
    for rel in sha_docs:
        doc = root / rel
        if not doc.is_file():
            continue
        for lineno, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), start=1):
            if STALE_SHA40_EN_RE.search(line) or STALE_SHA40_ZH_RE.search(line):
                errors.append(
                    f"{rel}:{lineno}: stale 40-char-only SHA wording "
                    "(must document both 40-char SHA-1 and 64-char SHA-256)"
                )

    # 3. Relative local markdown links resolve
    link_docs: list[Path] = []
    for rel in (
        "README.md",
        "README.zh-CN.md",
        "AGENTS.md",
        "CONTRIBUTING.md",
        "CONTRIBUTING.en.md",
        "SPEC.md",
    ):
        p = root / rel
        if p.is_file():
            link_docs.append(p)
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        link_docs.extend(sorted(docs_dir.glob("*.md")))

    for doc in link_docs:
        rel = doc.relative_to(root).as_posix()
        stripped = INLINE_CODE_RE.sub("", FENCED_CODE_RE.sub("", doc.read_text(encoding="utf-8")))
        for raw_target in LINK_RE.findall(stripped):
            target = raw_target.strip().strip("<>").split()[0] if raw_target.strip() else ""
            target = target.split("#", 1)[0]
            if not target or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
                continue
            if "/" not in target and "." not in target:
                continue
            candidate = Path(target.lstrip("/"))
            if not (root / candidate).exists() and not (doc.parent / candidate).exists():
                errors.append(f"{rel}: broken local markdown link `{target}`")

    # 4. Reject stale active-doc tokens (`1.0-rc1`, `fermix1 emit-`, unqualified bridge `fmx-lean-v1`, stale H1 v0.2, stale SPEC/CHANGELOG ABI)
    active_docs = (
        "README.md",
        "README.zh-CN.md",
        "SPEC.md",
        "CHANGELOG.md",
        "docs/STAGE0_FREEZE.md",
        "docs/STAGE0_FREEZE.zh-CN.md",
        "docs/FPGA_HLS.md",
        "docs/FPGA_HLS.zh-CN.md",
    )
    for rel in active_docs:
        doc = root / rel
        if not doc.is_file():
            continue
        text = doc.read_text(encoding="utf-8")
        if rel in ("README.md", "README.zh-CN.md", "SPEC.md") and STALE_V02_H1_RE.search(text):
            errors.append(f"{rel}: stale `v0.2` version in H1 heading (sync with ssot/manifest.json)")
        for label, pat in STALE_ACTIVE_DOC_TOKENS:
            for match in pat.finditer(text):
                lineno = text.count("\n", 0, match.start()) + 1
                errors.append(f"{rel}:{lineno}: {label}")
        if rel == "CHANGELOG.md" and STALE_CHANGELOG_TRAP_RE.search(text):
            errors.append("CHANGELOG.md: stale `` `fermix_trap` C ABI `` (use `fermix_trap_code` for freestanding trap C ABI)")
        if rel == "SPEC.md" and STALE_SPEC_FLAT_RESULT_RE.search(text):
            errors.append("SPEC.md: stale flat `bool is_err;` fallible return struct (must match `uint8_t is_ok` union in docs/abi.md)")

    return errors


def _extract_markdown_section(text: str, start_heading: str, end_heading_re: str | None) -> str:
    idx = text.find(start_heading)
    if idx == -1:
        return ""
    rest = text[idx:]
    if end_heading_re is None:
        return rest
    m = re.search(end_heading_re, rest[len(start_heading) :])
    if not m:
        return rest
    return rest[: len(start_heading) + m.start()]


def check_ssot_manifest_sync(root: Path = ROOT) -> list[str]:
    """Verify ssot/manifest.json stays synchronized with CLI, SPEC, TV pin, org workflows, READMEs, and AGENTS.md."""
    errors: list[str] = []
    manifest_path = root / "ssot" / "manifest.json"
    if not manifest_path.is_file():
        return ["Missing canonical SSOT manifest: ssot/manifest.json"]

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"ssot/manifest.json: failed to parse JSON ({exc})"]

    if not isinstance(manifest, dict):
        return ["ssot/manifest.json: top-level JSON value must be an object"]

    compiler_version = manifest.get("compiler_version")
    abi_version = manifest.get("abi_version")
    pins = manifest.get("pins") if isinstance(manifest.get("pins"), dict) else {}
    ecosystem = manifest.get("ecosystem") if isinstance(manifest.get("ecosystem"), dict) else {}
    fermix_formal_sha = pins.get("fermix_formal_sha")
    org_wf_sha = pins.get("org_github_workflow_sha")
    wheels_count = ecosystem.get("fermix_wheels_count")

    for key, val in (
        ("compiler_version", compiler_version),
        ("abi_version", abi_version),
        ("abi_protocol", manifest.get("abi_protocol")),
        ("lean_schema", manifest.get("lean_schema")),
        ("tv_schema", manifest.get("tv_schema")),
        ("pins.fermix_formal_sha", fermix_formal_sha),
        ("pins.org_github_workflow_sha", org_wf_sha),
    ):
        if not isinstance(val, str) or not val.strip():
            errors.append(f"ssot/manifest.json: missing or invalid string field `{key}`")
    if not isinstance(wheels_count, int) or isinstance(wheels_count, bool) or wheels_count <= 0:
        errors.append("ssot/manifest.json: missing or invalid positive integer field `ecosystem.fermix_wheels_count`")
    if errors:
        return errors

    # 1. bootstrap/stage1/src/cli.fmx (`compiler_version`, `abi_version`)
    cli_path = root / "bootstrap" / "stage1" / "src" / "cli.fmx"
    if not cli_path.is_file():
        errors.append("Missing bootstrap/stage1/src/cli.fmx for SSOT version check.")
    else:
        cli_text = cli_path.read_text(encoding="utf-8")
        cli_m = CLI_JSON_VERSION_RE.search(cli_text)
        if not cli_m:
            errors.append("bootstrap/stage1/src/cli.fmx: could not parse JSON version/abi string")
        else:
            cli_ver, cli_abi = cli_m.group(1), cli_m.group(2)
            if cli_ver != compiler_version:
                errors.append(
                    f"bootstrap/stage1/src/cli.fmx: compiler_version `{cli_ver}` != ssot/manifest.json `{compiler_version}`"
                )
            if cli_abi != abi_version:
                errors.append(
                    f"bootstrap/stage1/src/cli.fmx: abi_version `{cli_abi}` != ssot/manifest.json `{abi_version}`"
                )
        expected_text_ver = f"fermix {compiler_version} (ABI {abi_version})"
        if expected_text_ver not in cli_text:
            errors.append(
                f"bootstrap/stage1/src/cli.fmx: missing expected version banner `{expected_text_ver}`"
            )

    # 2. SPEC.md §3.12 (`abi_version`)
    spec_path = root / "SPEC.md"
    if not spec_path.is_file():
        errors.append("Missing SPEC.md for SSOT ABI version check.")
    else:
        spec_m = SPEC_ABI_VERSION_RE.search(spec_path.read_text(encoding="utf-8"))
        if not spec_m:
            errors.append("SPEC.md: could not locate §3.12 ABI version heading")
        else:
            spec_label, spec_semver = spec_m.group(1), spec_m.group(2)
            if spec_semver != abi_version or spec_label != f"ABI v{abi_version}":
                errors.append(
                    f"SPEC.md: §3.12 ABI version `{spec_label}` (`{spec_semver}`) != "
                    f"ssot/manifest.json `ABI v{abi_version}` (`{abi_version}`)"
                )

    # 3. scripts/verify-translation-validation.py (`FERMIX_FORMAL_SHA`)
    tv_script = root / "scripts" / "verify-translation-validation.py"
    if not tv_script.is_file():
        errors.append("Missing scripts/verify-translation-validation.py for SSOT pin check.")
    else:
        tv_m = TV_FORMAL_SHA_RE.search(tv_script.read_text(encoding="utf-8"))
        if not tv_m:
            errors.append("scripts/verify-translation-validation.py: could not parse `FERMIX_FORMAL_SHA`")
        elif tv_m.group(1) != fermix_formal_sha:
            errors.append(
                f"scripts/verify-translation-validation.py: FERMIX_FORMAL_SHA `{tv_m.group(1)}` != "
                f"ssot/manifest.json `{fermix_formal_sha}`"
            )

    # 4. Org reusable workflow pins (baseline ORG_PINNED_WORKFLOWS + dynamic scan of all workflows referencing fermix-lang/.github/)
    org_workflows: list[str] = list(ORG_PINNED_WORKFLOWS)
    wf_dir = root / ".github" / "workflows"
    if wf_dir.is_dir():
        known_org_wfs = set(org_workflows)
        for yml in sorted(wf_dir.glob("*.yml")):
            rel = yml.relative_to(root).as_posix()
            if rel in known_org_wfs:
                continue
            stripped_yml = _strip_yaml_comments(yml.read_text(encoding="utf-8"))
            if ORG_WORKFLOW_ANY_REF_RE.search(stripped_yml) or CONTROL_PLANE_REF_ANY_RE.search(stripped_yml):
                org_workflows.append(rel)
                known_org_wfs.add(rel)

    for rel in org_workflows:
        wf_path = root / rel
        if not wf_path.is_file():
            errors.append(f"Missing workflow file for SSOT org pin check: {rel}")
            continue
        stripped_wf = _strip_yaml_comments(wf_path.read_text(encoding="utf-8"))
        raw_refs = ORG_WORKFLOW_ANY_REF_RE.findall(stripped_wf)
        if not raw_refs:
            errors.append(f"{rel}: missing `fermix-lang/.github/.github/(workflows|actions)/...@<sha>` pin")
        for raw_ref in raw_refs:
            m_pin = ORG_WORKFLOW_USES_RE.fullmatch(raw_ref)
            if not m_pin:
                errors.append(
                    f"{rel}: org control-plane reference `{raw_ref}` must be pinned to "
                    f"ssot/manifest.json SHA `{org_wf_sha}`"
                )
            elif m_pin.group(1) != org_wf_sha:
                errors.append(
                    f"{rel}: reusable workflow pin `{m_pin.group(1)}` != ssot/manifest.json `{org_wf_sha}`"
                )
        for raw_cp_ref in CONTROL_PLANE_REF_ANY_RE.findall(stripped_wf):
            cp_ref = raw_cp_ref.strip("'\"")
            if cp_ref != org_wf_sha:
                errors.append(
                    f"{rel}: `control_plane_ref` `{cp_ref}` != ssot/manifest.json `{org_wf_sha}`"
                )

    # 5. README.md / README.zh-CN.md ecosystem counts (`fermix_wheels_count`)
    for rel in ("README.md", "README.zh-CN.md"):
        doc = root / rel
        if not doc.is_file():
            continue
        doc_text = doc.read_text(encoding="utf-8")
        m_cnt = SSOT_WHEELS_COUNT_RE.search(doc_text)
        if not m_cnt:
            errors.append(
                f"{rel}: missing `<!-- SSOT:fermix_wheels_count -->N<!-- /SSOT -->` marker"
            )
        elif int(m_cnt.group(1)) != wheels_count:
            errors.append(
                f"{rel}: fermix_wheels_count `{m_cnt.group(1)}` != ssot/manifest.json `{wheels_count}`"
            )

    # 6. Cross-doc sync for `compiler_version`, `lean_bridge_schema` (`lean_schema`), and `tv_schema`
    lean_schema = manifest.get("lean_bridge_schema") or manifest["lean_schema"]
    tv_schema = manifest["tv_schema"]
    for rel in ("README.md", "README.zh-CN.md", "SPEC.md"):
        doc = root / rel
        if not doc.is_file():
            continue
        doc_text = doc.read_text(encoding="utf-8")
        h1_m = H1_LINE_RE.search(doc_text)
        if h1_m and compiler_version not in h1_m.group(1):
            errors.append(
                f"{rel}: H1 title `{h1_m.group(1)}` missing ssot/manifest.json compiler_version `{compiler_version}`"
            )
        if lean_schema not in doc_text:
            errors.append(f"{rel}: missing ssot/manifest.json lean_schema `{lean_schema}`")
        if tv_schema not in doc_text:
            errors.append(f"{rel}: missing ssot/manifest.json tv_schema `{tv_schema}`")
    for rel in ("docs/FPGA_HLS.md", "docs/FPGA_HLS.zh-CN.md"):
        doc = root / rel
        if not doc.is_file():
            continue
        doc_text = doc.read_text(encoding="utf-8")
        if lean_schema not in doc_text:
            errors.append(f"{rel}: missing ssot/manifest.json lean_schema `{lean_schema}`")

    # 7. AGENTS.md (`abi_version` parity and stale semver drift rejection)
    agents_path = root / "AGENTS.md"
    if agents_path.is_file():
        agents_text = agents_path.read_text(encoding="utf-8")
        expected_abi_label = f"ABI v{abi_version}"
        expected_abi_code = f"`{abi_version}`"
        if expected_abi_label not in agents_text or expected_abi_code not in agents_text:
            errors.append(
                f"AGENTS.md: missing ssot/manifest.json abi_version `{expected_abi_label}` / {expected_abi_code}"
            )
        for lineno, line in enumerate(agents_text.splitlines(), start=1):
            for m_ver in AGENTS_SEMVER_RE.finditer(line):
                found_ver = m_ver.group(1)
                if found_ver != abi_version:
                    errors.append(
                        f"AGENTS.md:{lineno}: stale semver `{found_ver}` != "
                        f"ssot/manifest.json abi_version `{abi_version}`"
                    )

    return errors


def check_spec_consistency(root: Path = ROOT) -> list[str]:
    """Verify SPEC.md §2.2 keywords, §4 EBNF ParamMode/keywords, and §5 Stage-1 diagnostics stay in sync."""
    errors: list[str] = []
    spec_path = root / "SPEC.md"
    if not spec_path.is_file():
        return ["Missing SPEC.md for mechanical SPEC consistency check."]

    spec_text = spec_path.read_text(encoding="utf-8")
    sec22 = _extract_markdown_section(spec_text, "### 2.2 Keywords", r"(?m)^(?:###\s+2\.3|##\s+3\.)")
    sec4 = _extract_markdown_section(spec_text, "## 4. Formal Context-Free Grammar", r"(?m)^##\s+5\.")
    sec5 = _extract_markdown_section(spec_text, "## 5. Diagnostic Format", None)

    if not sec22:
        errors.append("SPEC.md: missing `### 2.2 Keywords` section")
    if not sec4:
        errors.append("SPEC.md: missing `## 4. Formal Context-Free Grammar` section")
    if not sec5:
        errors.append("SPEC.md: missing `## 5. Diagnostic Format` section")
    if errors:
        return errors

    # 1. ParamMode consistency across §4 EBNF and §2.2 keywords
    pm_match = SPEC_PARAM_MODE_RE.search(sec4)
    if not pm_match:
        errors.append("SPEC.md §4: missing `ParamMode = ...;` EBNF production")
    else:
        pm_modes = set(re.findall(r'"([a-z]+)"', pm_match.group(1)))
        for mode in SPEC_REQUIRED_PARAM_MODES:
            if mode not in pm_modes:
                errors.append(f"SPEC.md §4: `ParamMode` is missing required mode `{mode}`")
            if f"`{mode}`" not in sec22:
                errors.append(f"SPEC.md §2.2: keyword table is missing `ParamMode` keyword `{mode}`")

    # 2. Required keywords consistency across §2.2 and §4 EBNF
    for kw in SPEC_REQUIRED_KEYWORDS:
        if f"`{kw}`" not in sec22:
            errors.append(f"SPEC.md §2.2: keyword table is missing `{kw}`")
        if f'"{kw}"' not in sec4:
            errors.append(f"SPEC.md §4: EBNF grammar is missing `{kw}`")

    # 3. Every Stage-1 `E\d{4}` diagnostic code must appear in SPEC.md §5
    stage1_src = root / "bootstrap" / "stage1" / "src"
    if stage1_src.is_dir():
        diag_code_re = re.compile(r"""['"](E\d{4})['"]""")
        for fmx in sorted(stage1_src.glob("*.fmx")):
            rel = fmx.relative_to(root).as_posix()
            codes = sorted(set(diag_code_re.findall(fmx.read_text(encoding="utf-8"))))
            for code in codes:
                if f"`{code}`" not in sec5:
                    errors.append(
                        f"SPEC.md §5: Stage-1 diagnostic `{code}` from {rel} is missing from §5 registry"
                    )

    return errors


SEED_FILE_PATH = "bootstrap/seed/fermix1.c"
SEED_BREAK_GLASS_LABEL = "seed-break-glass"


def _split_env_items(raw: str) -> list[str]:
    return [item.strip() for item in re.split(r"[\n,]+", raw) if item.strip()]


def is_agent_pr(
    pr_labels: set[str],
    pr_head_ref: str = "",
    pr_author: str = "",
) -> bool:
    """Return True when a PR should follow the strict Agent lane governance rules."""
    if any(lbl.startswith("lane:agent-") or lbl.startswith("agent:") for lbl in pr_labels):
        return True
    head = pr_head_ref.strip()
    if head.startswith("night/") or head.startswith("agent/"):
        return True
    author = pr_author.strip().lower()
    if author.endswith("[bot]") and author != "dependabot[bot]":
        return True
    return False


def check_pr_metadata() -> list[str]:
    errors: list[str] = []
    hints: list[str] = []
    pr_title = os.environ.get("PR_TITLE", "").strip()
    pr_body = os.environ.get("PR_BODY", "")
    pr_head_ref = os.environ.get("PR_HEAD_REF", "").strip()
    pr_author = os.environ.get("PR_AUTHOR", "").strip()
    changed_files = set(_split_env_items(os.environ.get("PR_CHANGED_FILES", "")))
    pr_labels = set(_split_env_items(os.environ.get("PR_LABELS", "")))
    agent_lane = is_agent_pr(pr_labels, pr_head_ref=pr_head_ref, pr_author=pr_author)

    if not agent_lane:
        if not pr_title:
            errors.append("PR title must be non-empty.")
        elif not CONVENTIONAL_TITLE_RE.match(pr_title):
            hints.append(
                f"Optional hint: Conventional Commits PR title (e.g. `feat(check): ...`) is encouraged; got `{pr_title}`."
            )
        if not pr_body.strip():
            errors.append("PR body must be non-empty.")
        else:
            zh_match = re.search(
                r"(?ms)^\s*<details\b[^>]*>\s*<summary>\s*简体中文\s*</summary>.*?</details>",
                pr_body,
            )
            if not zh_match:
                hints.append("Optional hint: adding `<details><summary>简体中文</summary>...</details>` helps bilingual review.")
            if "## Summary" not in pr_body:
                hints.append("Optional hint: adding a `## Summary` section helps reviewers scan changes quickly.")
            if "## Verification" not in pr_body:
                hints.append("Optional hint: noting how you verified this change helps faster merge.")
    else:
        if pr_title and not CONVENTIONAL_TITLE_RE.match(pr_title):
            errors.append(
                f"PR title `{pr_title}` must follow English Conventional Commits (e.g. `feat(check): ...`)."
            )
        if pr_body:
            zh_match = re.search(
                r"(?ms)^\s*<details\b[^>]*>\s*<summary>\s*简体中文\s*</summary>.*?</details>",
                pr_body,
            )
            if not zh_match:
                errors.append(
                    "PR body must include a `<details><summary>简体中文</summary>...</details>` block."
                )
            if "## Summary" not in pr_body:
                errors.append("PR body must include an English `## Summary` section.")
            elif zh_match:
                zh_pos = zh_match.start()
                en_pos = pr_body.index("## Summary")
                if zh_pos > en_pos:
                    errors.append(
                        "PR body must place the `<details><summary>简体中文</summary>...</details>` block before `## Summary`."
                    )
            if "## Verification" not in pr_body or "- [" not in pr_body:
                errors.append("PR body must include a `## Verification` checklist with checkboxes.")

    if SEED_FILE_PATH in changed_files and SEED_BREAK_GLASS_LABEL not in pr_labels:
        errors.append(
            f"PR modifies `{SEED_FILE_PATH}` without the `{SEED_BREAK_GLASS_LABEL}` label. "
            f"Feature PRs default to `track:no-seed`: do not commit `{SEED_FILE_PATH}` "
            "(`.github/workflows/seed-refresh.yml` refreshes it automatically post-merge), "
            f"or apply the `{SEED_BREAK_GLASS_LABEL}` label for bootstrap lockstep PRs."
        )

    for hint in hints:
        print(f"PR governance notice (human lane): {hint}")
    return errors


def check_new_syntax_gate_sync(root: Path = ROOT) -> list[str]:
    """Enforce the New Syntax Gate non-increasing high-water marks via scripts/verify-new-syntax-gate.py."""
    gate_script = root / "scripts" / "verify-new-syntax-gate.py"
    if not gate_script.is_file():
        return ["Missing scripts/verify-new-syntax-gate.py for New Syntax Gate check."]
    proc = subprocess.run(
        [sys.executable, str(gate_script), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return [f"New Syntax Gate failed: {detail}"]
    return []


def check_sealed_redlines_sync(root: Path = ROOT) -> list[str]:
    """Enforce Fermix 1.0's 3 Hard Sealed Redlines via scripts/verify-sealed-redlines.py."""
    redline_script = root / "scripts" / "verify-sealed-redlines.py"
    if not redline_script.is_file():
        return ["Missing scripts/verify-sealed-redlines.py for Sealed Redlines check."]
    proc = subprocess.run(
        [sys.executable, str(redline_script), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return [f"Sealed Redlines Gate failed: {detail}"]
    return []


def main() -> int:
    if "--pr-only" in sys.argv[1:]:
        pr_labels = set(_split_env_items(os.environ.get("PR_LABELS", "")))
        lane_name = (
            "agent"
            if is_agent_pr(
                pr_labels,
                pr_head_ref=os.environ.get("PR_HEAD_REF", ""),
                pr_author=os.environ.get("PR_AUTHOR", ""),
            )
            else "human"
        )
        pr_errors = check_pr_metadata()
        if pr_errors:
            print(f"PR governance check FAILED ({lane_name} lane):", file=sys.stderr)
            for err in pr_errors:
                print(f"  - {err}", file=sys.stderr)
            return 1
        if lane_name == "agent":
            print("PR governance check PASSED (agent lane): Conventional Commits title, bilingual summary, verification checklist.")
        else:
            print("PR governance check PASSED (human lane): non-empty title/body and protected-path guards verified.")
        return 0

    all_errors: list[str] = []
    all_errors.extend(check_required_and_forbidden_files())
    all_errors.extend(check_stage0_freeze_artifacts())
    all_errors.extend(check_zero_external_deps())
    all_errors.extend(check_crates_hygiene())
    all_errors.extend(check_actions_sha_pinning())
    all_errors.extend(check_workflow_deleted_paths())
    all_errors.extend(check_binary_size_budget_doc())
    all_errors.extend(check_spec_diagnostic_codes())
    all_errors.extend(check_doc_ssot_invariants())
    all_errors.extend(check_stage1_runtime_abi_contract())
    all_errors.extend(check_stage1_shell_exec_hygiene())
    all_errors.extend(check_ssot_manifest_sync())
    all_errors.extend(check_spec_consistency())
    all_errors.extend(check_new_syntax_gate_sync())
    all_errors.extend(check_sealed_redlines_sync())
    if "--check-pr" in sys.argv[1:]:
        all_errors.extend(check_pr_metadata())

    if all_errors:
        print("Governance check FAILED:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        "Governance check PASSED: dual licenses, bilingual docs, Stage-0 freeze & C23 seed, "
        "ADR-05 zero-dep, no hardcoded paths, SHA-pinned Actions, SPEC diagnostic sync."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
