#!/usr/bin/env python3
"""Standalone zero-dependency ABI snapshot diff & 3-layer PR diff engine (`abi-diff`).

Supports:
1. Legacy single-file and directory ABI snapshot comparisons with optional stripping of
   leading Fermix provenance comment headers (``/* fermix-provenance: ... */``
   and ``// fermix-provenance: ...``) while leaving all non-provenance comments
   and code untouched.
2. 3-Layer Deterministic Structured Diff Engine (``--pr-summary`` / ``--semantic``):
   - **L1 · Contract & ABI Surface**: exported functions, frozen/resilient structs,
     VWT/PWT slots, diagnostic codes (``E\\d{4}``), CLI subcommands, ``.fmxi``,
     ``tests/abi_v1_rc_golden/*.h``, ``docs/abi.md``, ``bootstrap/stage1/src/abi_ir.fmx``.
   - **L2 · Capability & TCB Boundary**: added/removed ``raw(...)`` capability
     annotations and high-risk core surface files.
   - **L3 · Test & Entropy Health**: test-naming violation checks, test assertion
     net delta, and changed file counts by subsystem.
   - Optional ``--json-out <path>`` emitting deterministic ``fermix-pr-diff-v1`` JSON.
"""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

_BLOCK_PROVENANCE_RE = re.compile(
    r"/\*\s*fermix-provenance:.*?\*/[ \t]*(?:\r?\n)?",
    re.DOTALL,
)
_LINE_PROVENANCE_RE = re.compile(
    r"//\s*fermix-provenance:[^\r\n]*(?:\r?\n)?",
)
_LEADING_BLANK_RE = re.compile(r"(?:[ \t]*\r?\n)+")

STICKY_COMMENT_MARKER = "<!-- fermix-pr-abi-summary -->"
PR_DIFF_SCHEMA = "fermix-pr-diff-v1"

ABI_CLASS_NONE = "No ABI change"
ABI_CLASS_ADDITIVE = "Additive / Compatible"
ABI_CLASS_BREAKING = "Breaking / Review Required"

HIGH_RISK_EXACT_PATHS: tuple[str, ...] = (
    "bootstrap/stage1/src/checker.fmx",
    "bootstrap/stage1/src/emit_c23.fmx",
    "bootstrap/stage1/src/abi_ir.fmx",
)
HIGH_RISK_PREFIXES: tuple[str, ...] = (
    "runtime/",
    "tools/fermix-pkg/",
)

_SEED_PATH = "bootstrap/seed/fermix1.c"

TCB_GOVERNANCE_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "SECURITY.md",
        "scripts/verify-governance.py",
        "scripts/verify-abi-adversarial.py",
        "scripts/verify-abi-v1.py",
        "scripts/verify-lean-triple-check.py",
        "scripts/verify-translation-validation.py",
        "scripts/trae_hook_guard.py",
        ".github/workflows/pr-governance.yml",
        ".github/workflows/pr-auto-merge.yml",
        ".github/workflows/pr-abi-comment.yml",
        ".github/workflows/pr-abi-summary.yml",
        ".github/workflows/seed-refresh.yml",
        ".github/workflows/codeql.yml",
        ".github/workflows/scorecard.yml",
    }
)

SUBSYSTEM_ORDER: tuple[str, ...] = (
    "stage1",
    "runtime",
    "fermix-pkg",
    "docs",
    "tests",
    "workflows",
)

TEST_NAMING_VIOLATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("issue_\\d+", re.compile(r"issue_?\d+", re.IGNORECASE)),
    ("rfc_\\d+", re.compile(r"rfc_?\d+", re.IGNORECASE)),
    ("adr_\\d+", re.compile(r"adr_?\d+", re.IGNORECASE)),
    ("regression", re.compile(r"regression", re.IGNORECASE)),
    ("edge_case", re.compile(r"edge_case", re.IGNORECASE)),
)

_PROVENANCE_SINGLE_LINE_RE = re.compile(
    r"^\s*(?:/\*\s*fermix-provenance:.*?\*/|//\s*fermix-provenance:.*)$"
)
_STRING_LITERAL_RE = re.compile(r'"(?:\\.|[^"\\])*"')
_EXPORT_DECL_RE = re.compile(
    r"(?:@export\s*\([^)]*\)\s*(?:pub\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)"
    r"|\bexport\s+fn\s+([A-Za-z_][A-Za-z0-9_]*)"
    r"|\bFMX_EXPORT\b[^;]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(|;))"
)
_TYPE_DECL_RE = re.compile(
    r"(?:@(?:frozen|resilient)\s+(?:pub\s+)?(?:struct|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"
    r"|\bpub\s+(?:struct|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"
    r"|\btypedef\s+(?:struct|enum)\s+([A-Za-z_][A-Za-z0-9_]*))"
)
_FROZEN_STRUCT_RE = re.compile(
    r"@(?:frozen|resilient)\s+(?:pub\s+)?struct\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_WITNESS_DECL_RE = re.compile(
    r"(?:\b(?:vwt|pwt)\s+([A-Za-z_][A-Za-z0-9_]*)"
    r"|\b(fmx_(?:vwt|pwt)_[A-Za-z0-9_]+)\b"
    r"|\b(fermix_(?:vwt|pwt)_t)\b"
    r"|\b((?:vwt|pwt)_slot[A-Za-z0-9_]*)\b)"
)
_DIAG_CODE_RE = re.compile(r"\b(E\d{4})\b")
_CLI_SUBCMD_RE = re.compile(
    r'(?:(?:c?str_eq)\s*\(\s*cmd\s*,\s*"([a-z0-9][a-z0-9-]*)"\s*\)'
    r'|\bcmd\s*==\s*"([a-z0-9][a-z0-9-]*)")'
)
_RAW_CAP_RE = re.compile(r"\braw\s*\(\s*([A-Za-z0-9_,\s]+?)\s*\)")
_WORKFLOW_PERMISSION_RE = re.compile(
    r"(?:\bpermissions\s*:"
    r"|\bpull_request_target\b"
    r"|\bworkflow_run\b"
    r"|\bsecrets\."
    r"|\bid-token\s*:"
    r"|\b(?:contents|pull-requests|issues|actions|security-events|packages)\s*:\s*write\b"
    r"|\bwrite-all\b"
    r"|\bpersist-credentials\s*:\s*true\b)"
)
_TCB_SUBSTANTIVE_CODE_RE = re.compile(
    r"\b(?:trust_root|axiom_whitelist|axiom_allowlist|axiom_check|tcb_boundary"
    r"|cap_grant|cap_check|has_capability|capability_check"
    r"|seccomp|pledge|unveil|mprotect|dlopen|dlsym|setuid|setgid)\b"
)
_ABI_VERSION_RE = re.compile(r"\babi_version\s*=")
_STATIC_ASSERT_RE = re.compile(r"\b_Static_assert\b")
_CONTRACT_OR_ASSERT_RE = re.compile(
    r"(?:@assert\b|\brequires\s*\(|\bensures\s*\(|\bFMX_TRAP\b|\bfmx_trap\b|\b_Static_assert\b)"
)
_ASSERTION_LINE_RE = re.compile(
    r"(?:@assert\b|\brequires\s*\(|\bensures\s*\(|\bFMX_TRAP\b|\bfmx_trap\b|\b_Static_assert\b"
    r"|\bassert(?:Equal|NotEqual|True|False|In|NotIn|Is|IsNot|IsNone|IsNotNone"
    r"|Raises|AlmostEqual|NotAlmostEqual|Greater|GreaterEqual|Less|LessEqual"
    r"|Regex|NotRegex|CountEqual|SequenceEqual|ListEqual|DictEqual|SetEqual)?\b)"
)
_ROOT_DOC_FILES: frozenset[str] = frozenset(
    {
        "SPEC.md",
        "README.md",
        "README.zh-CN.md",
        "CONTRIBUTING.md",
        "CONTRIBUTING.en.md",
        "CHANGELOG.md",
        "SECURITY.md",
        "AGENTS.md",
    }
)


@dataclasses.dataclass(frozen=True)
class FileDiff:
    """Parsed unified diff record for a single file."""

    path: str
    status: str  # "added" | "deleted" | "modified" | "renamed"
    old_path: str | None = None
    new_path: str | None = None
    added_lines: tuple[str, ...] = ()
    removed_lines: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class AbiSurfaceSummary:
    """L1: Semantic classification of contract & ABI surface changes."""

    classification: str
    touched_files: tuple[str, ...]
    added_declarations: tuple[str, ...]
    removed_declarations: tuple[str, ...]
    modified_declarations: tuple[str, ...]
    added_diagnostic_codes: tuple[str, ...]
    removed_diagnostic_codes: tuple[str, ...]
    added_cli_subcommands: tuple[str, ...]
    removed_cli_subcommands: tuple[str, ...]
    reasons: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class RawCapabilityHit:
    """Single added or removed ``raw(...)`` capability occurrence."""

    file: str
    capabilities: tuple[str, ...]
    line: str


@dataclasses.dataclass(frozen=True)
class CapabilityTcbSummary:
    """L2: Capability & TCB boundary findings."""

    high_risk_files: tuple[str, ...]
    added_raw_capabilities: tuple[RawCapabilityHit, ...]
    removed_raw_capabilities: tuple[RawCapabilityHit, ...]
    added_raw_kinds: tuple[str, ...]
    removed_raw_kinds: tuple[str, ...]
    red_team_recommended: bool
    substantive_reasons: tuple[str, ...] = ()
    tcb_substantive: bool = False
    seed_changed: bool = False


@dataclasses.dataclass(frozen=True)
class AssertionDeltaSummary:
    """Net delta of test assertions across test directories and core contract drops."""

    added: int
    removed: int
    net_delta: int
    per_file: tuple[tuple[str, int, int], ...]
    contract_drops: tuple[tuple[str, int, int], ...] = ()


@dataclasses.dataclass(frozen=True)
class TestNamingViolation:
    """Added test file violating contract-scoped naming conventions."""

    file: str
    pattern: str


@dataclasses.dataclass(frozen=True)
class TestEntropySummary:
    """L3: Test & entropy health findings."""

    assertions: AssertionDeltaSummary
    naming_violations: tuple[TestNamingViolation, ...]
    subsystem_counts: dict[str, int]


@dataclasses.dataclass(frozen=True)
class PrSemanticReport:
    """Full 3-layer deterministic PR analysis result."""

    base_ref: str
    head_ref: str
    abi: AbiSurfaceSummary
    capability_tcb: CapabilityTcbSummary
    test_entropy: TestEntropySummary
    total_files: int
    review_label: str = "review:standard"
    impact_labels: tuple[str, ...] = ()

    @property
    def all_labels(self) -> tuple[str, ...]:
        return (self.review_label, *self.impact_labels)

    @property
    def high_risk_files(self) -> tuple[str, ...]:
        return self.capability_tcb.high_risk_files

    @property
    def assertions(self) -> AssertionDeltaSummary:
        return self.test_entropy.assertions

    @property
    def subsystem_counts(self) -> dict[str, int]:
        return self.test_entropy.subsystem_counts

    def to_dict(self) -> dict[str, Any]:
        """Serialize to deterministic ``fermix-pr-diff-v1`` JSON dict."""
        return {
            "schema": PR_DIFF_SCHEMA,
            "base_ref": self.base_ref,
            "head_ref": self.head_ref,
            "total_files": self.total_files,
            "labels": {
                "review": self.review_label,
                "impact": list(self.impact_labels),
                "all": list(self.all_labels),
            },
            "l1_contract_abi": {
                "classification": self.abi.classification,
                "touched_files": list(self.abi.touched_files),
                "added_declarations": list(self.abi.added_declarations),
                "removed_declarations": list(self.abi.removed_declarations),
                "modified_declarations": list(self.abi.modified_declarations),
                "diagnostic_codes": {
                    "added": list(self.abi.added_diagnostic_codes),
                    "removed": list(self.abi.removed_diagnostic_codes),
                },
                "cli_subcommands": {
                    "added": list(self.abi.added_cli_subcommands),
                    "removed": list(self.abi.removed_cli_subcommands),
                },
                "reasons": list(self.abi.reasons),
            },
            "l2_capability_tcb": {
                "high_risk_files": list(self.capability_tcb.high_risk_files),
                "raw_capabilities": {
                    "added": [
                        {
                            "file": hit.file,
                            "capabilities": list(hit.capabilities),
                            "line": hit.line,
                        }
                        for hit in self.capability_tcb.added_raw_capabilities
                    ],
                    "removed": [
                        {
                            "file": hit.file,
                            "capabilities": list(hit.capabilities),
                            "line": hit.line,
                        }
                        for hit in self.capability_tcb.removed_raw_capabilities
                    ],
                    "added_kinds": list(self.capability_tcb.added_raw_kinds),
                    "removed_kinds": list(self.capability_tcb.removed_raw_kinds),
                },
                "red_team_recommended": self.capability_tcb.red_team_recommended,
                "tcb_substantive": self.capability_tcb.tcb_substantive,
                "seed_changed": self.capability_tcb.seed_changed,
                "substantive_reasons": list(self.capability_tcb.substantive_reasons),
            },
            "l3_test_entropy": {
                "assertion_delta": {
                    "added": self.test_entropy.assertions.added,
                    "removed": self.test_entropy.assertions.removed,
                    "net_delta": self.test_entropy.assertions.net_delta,
                    "warning": self.test_entropy.assertions.net_delta < 0
                    or bool(self.test_entropy.assertions.contract_drops),
                    "per_file": [
                        {
                            "file": path,
                            "added": added,
                            "removed": removed,
                            "net_delta": added - removed,
                        }
                        for path, added, removed in self.test_entropy.assertions.per_file
                    ],
                    "contract_drops": [
                        {
                            "file": path,
                            "added": added,
                            "removed": removed,
                            "net_delta": added - removed,
                        }
                        for path, added, removed in self.test_entropy.assertions.contract_drops
                    ],
                },
                "test_naming_violations": [
                    {"file": v.file, "pattern": v.pattern}
                    for v in self.test_entropy.naming_violations
                ],
                "subsystem_counts": dict(self.test_entropy.subsystem_counts),
            },
        }


def strip_provenance_header(text: str) -> str:
    """Strip leading Fermix provenance comment blocks from *text*.

    Recognizes leading ``/* fermix-provenance: ... */`` block comments
    (single- or multi-line) and ``// fermix-provenance: ...`` line comments.
    Stops at the first non-provenance comment or code line so non-provenance
    comments and embedded provenance strings are never modified.
    """
    pos = 0
    length = len(text)
    while pos < length:
        block_match = _BLOCK_PROVENANCE_RE.match(text, pos)
        if block_match is not None:
            pos = block_match.end()
            continue

        line_match = _LINE_PROVENANCE_RE.match(text, pos)
        if line_match is not None:
            pos = line_match.end()
            continue

        # Only consume blank lines that appear between provenance headers.
        if pos > 0:
            blank_match = _LEADING_BLANK_RE.match(text, pos)
            if blank_match is not None:
                after_blank = blank_match.end()
                if _BLOCK_PROVENANCE_RE.match(text, after_blank) or _LINE_PROVENANCE_RE.match(
                    text, after_blank
                ):
                    pos = after_blank
                    continue
        break

    return text[pos:]


def diff_abi_texts(
    expected: str,
    actual: str,
    *,
    ignore_provenance: bool = True,
    fromfile: str = "old",
    tofile: str = "new",
) -> list[str]:
    """Return unified diff lines between *expected* and *actual* ABI texts.

    Returns an empty list when the texts match (after provenance-header
    stripping when *ignore_provenance* is ``True``).
    """
    left = strip_provenance_header(expected) if ignore_provenance else expected
    right = strip_provenance_header(actual) if ignore_provenance else actual
    if left == right:
        return []
    return list(
        difflib.unified_diff(
            left.splitlines(keepends=True),
            right.splitlines(keepends=True),
            fromfile=fromfile,
            tofile=tofile,
        )
    )


def _collect_files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _format_missing_diff(label: str, text: str, *, removed: bool) -> str:
    if removed:
        header_old, header_new = f"{label} (removed)", "/dev/null"
        diff_lines = list(
            difflib.unified_diff(
                text.splitlines(keepends=True),
                [],
                fromfile=header_old,
                tofile=header_new,
            )
        )
    else:
        header_old, header_new = "/dev/null", f"{label} (added)"
        diff_lines = list(
            difflib.unified_diff(
                [],
                text.splitlines(keepends=True),
                fromfile=header_old,
                tofile=header_new,
            )
        )
    if diff_lines:
        return "".join(diff_lines)
    return f"--- {header_old}\n+++ {header_new}\n"


def diff_abi_paths(
    old_path: Path,
    new_path: Path,
    *,
    ignore_provenance: bool = True,
) -> tuple[bool, str]:
    """Compare two ABI files or directories.

    Returns ``(is_identical, diff_output)``. When comparing directories,
    relative file paths are matched recursively and added, removed, or changed
    files are reported as unified diffs.
    """
    if not old_path.exists():
        return False, f"error: path does not exist: {old_path}\n"
    if not new_path.exists():
        return False, f"error: path does not exist: {new_path}\n"

    if old_path.is_dir() != new_path.is_dir():
        return (
            False,
            f"error: cannot compare file with directory: {old_path} vs {new_path}\n",
        )

    if old_path.is_file():
        old_text = old_path.read_text(encoding="utf-8", errors="replace")
        new_text = new_path.read_text(encoding="utf-8", errors="replace")
        diff_lines = diff_abi_texts(
            old_text,
            new_text,
            ignore_provenance=ignore_provenance,
            fromfile=str(old_path),
            tofile=str(new_path),
        )
        return (not diff_lines), "".join(diff_lines)

    old_files = _collect_files(old_path)
    new_files = _collect_files(new_path)
    all_rels = sorted(set(old_files) | set(new_files))

    chunks: list[str] = []
    for rel in all_rels:
        old_file = old_files.get(rel)
        new_file = new_files.get(rel)
        if old_file is None and new_file is not None:
            new_text = new_file.read_text(encoding="utf-8", errors="replace")
            chunks.append(_format_missing_diff(f"{new_path.name}/{rel}", new_text, removed=False))
        elif new_file is None and old_file is not None:
            old_text = old_file.read_text(encoding="utf-8", errors="replace")
            chunks.append(_format_missing_diff(f"{old_path.name}/{rel}", old_text, removed=True))
        elif old_file is not None and new_file is not None:
            old_text = old_file.read_text(encoding="utf-8", errors="replace")
            new_text = new_file.read_text(encoding="utf-8", errors="replace")
            diff_lines = diff_abi_texts(
                old_text,
                new_text,
                ignore_provenance=ignore_provenance,
                fromfile=f"{old_path.name}/{rel}",
                tofile=f"{new_path.name}/{rel}",
            )
            if diff_lines:
                chunks.append("".join(diff_lines))

    output = "".join(chunks)
    return (not output), output


# ---------------------------------------------------------------------------
# 3-Layer Deterministic Structured Diff Engine (L1 / L2 / L3)
# ---------------------------------------------------------------------------


def _strip_diff_prefix(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.startswith('"') and cleaned.endswith('"'):
        cleaned = cleaned[1:-1]
    if cleaned.startswith(("a/", "b/")):
        return cleaned[2:]
    return cleaned


def parse_unified_diff(diff_text: str) -> list[FileDiff]:
    """Parse ``git diff --unified=0`` (or standard unified diff) output."""
    records: list[FileDiff] = []

    cur_old: str | None = None
    cur_new: str | None = None
    cur_status = "modified"
    cur_added: list[str] = []
    cur_removed: list[str] = []
    in_file = False
    in_hunk = False

    def flush() -> None:
        nonlocal cur_old, cur_new, cur_status, cur_added, cur_removed, in_file, in_hunk
        if not in_file:
            return
        path = cur_new if cur_new and cur_new != "/dev/null" else (cur_old or "")
        if path:
            records.append(
                FileDiff(
                    path=path,
                    status=cur_status,
                    old_path=cur_old,
                    new_path=cur_new,
                    added_lines=tuple(cur_added),
                    removed_lines=tuple(cur_removed),
                )
            )
        cur_old = None
        cur_new = None
        cur_status = "modified"
        cur_added = []
        cur_removed = []
        in_file = False
        in_hunk = False

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            flush()
            in_file = True
            in_hunk = False
            parts = line.split(" ", 3)
            if len(parts) == 4:
                cur_old = _strip_diff_prefix(parts[2])
                cur_new = _strip_diff_prefix(parts[3])
            continue
        if not in_file:
            continue
        if not in_hunk:
            if line.startswith("new file mode "):
                cur_status = "added"
                continue
            if line.startswith("deleted file mode "):
                cur_status = "deleted"
                continue
            if line.startswith("rename from "):
                cur_status = "renamed"
                cur_old = line[len("rename from ") :].strip()
                continue
            if line.startswith("rename to "):
                cur_status = "renamed"
                cur_new = line[len("rename to ") :].strip()
                continue
            if line.startswith("--- "):
                raw = line[4:].strip()
                if raw == "/dev/null":
                    cur_old = "/dev/null"
                    cur_status = "added"
                else:
                    cur_old = _strip_diff_prefix(raw)
                continue
            if line.startswith("+++ "):
                raw = line[4:].strip()
                if raw == "/dev/null":
                    cur_new = "/dev/null"
                    cur_status = "deleted"
                else:
                    cur_new = _strip_diff_prefix(raw)
                continue
        if line.startswith("@@"):
            in_hunk = True
            continue
        if line.startswith("\\ "):
            continue
        if line.startswith("+"):
            cur_added.append(line[1:])
        elif line.startswith("-"):
            cur_removed.append(line[1:])

    flush()
    return records


def _is_test_path(path: str) -> bool:
    return path.startswith(("tests/", "bootstrap/stage1/tests/"))


def _is_dedicated_abi_file(path: str) -> bool:
    if path.endswith(".fmxi"):
        return True
    if path == "docs/abi.md" or path == "bootstrap/stage1/src/abi_ir.fmx":
        return True
    return bool(path.startswith("tests/abi_v1_rc_golden/") and path.endswith(".h"))


def _is_diag_or_cli_surface_file(path: str) -> bool:
    if _is_test_path(path):
        return False
    return (
        path.startswith(("bootstrap/stage1/src/", "tools/fermix-pkg/"))
        or path == "SPEC.md"
        or path == "docs/abi.md"
    )


def _is_comment_or_blank(line: str, path: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if _PROVENANCE_SINGLE_LINE_RE.match(stripped):
        return True
    if path.endswith(".py"):
        return stripped.startswith("#")
    if path.endswith(".md"):
        if stripped.startswith("<!--") and stripped.endswith("-->"):
            return True
        if stripped.startswith(">") and (
            "Note / 说明" in stripped
            or "source code in this repository is the source of truth" in stripped
            or "文件涉及的相关代码正在快速演化中" in stripped
        ):
            return True
    if path.endswith((".fmx", ".fmxi", ".c", ".h", ".rs")):
        return stripped.startswith("//") or (
            stripped.startswith("/*") and stripped.endswith("*/")
        )
    return False


def _strip_c_style_comments(
    line: str,
    in_block_comment: bool,
) -> tuple[str, bool]:
    """Strip C/Fermix ``//`` and ``/* ... */`` comments while preserving literals."""
    out: list[str] = []
    i = 0
    n = len(line)
    in_quote: str | None = None
    while i < n:
        ch = line[i]
        nxt = line[i + 1] if i + 1 < n else ""
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue
        if in_quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            break
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out), in_block_comment


def _extract_declaration_tokens(line: str, *, include_types: bool) -> list[str]:
    stripped = line.strip()
    if not stripped or _PROVENANCE_SINGLE_LINE_RE.match(stripped):
        return []
    tokens: list[str] = []

    export_m = _EXPORT_DECL_RE.search(stripped)
    if export_m is not None:
        name = next((g for g in export_m.groups() if g), None)
        if name:
            tokens.append(f"export fn `{name}`")

    witness_m = _WITNESS_DECL_RE.search(stripped)
    if witness_m is not None:
        name = next((g for g in witness_m.groups() if g), None)
        if name:
            tokens.append(f"witness `{name}`")

    if include_types:
        type_m = _TYPE_DECL_RE.search(stripped)
        if type_m is not None:
            name = next((g for g in type_m.groups() if g), None)
            if name:
                tokens.append(f"type `{name}`")
        if _ABI_VERSION_RE.search(stripped):
            tokens.append("`abi_version`")
        if _STATIC_ASSERT_RE.search(stripped):
            tokens.append("`_Static_assert`")
    else:
        frozen_m = _FROZEN_STRUCT_RE.search(stripped)
        if frozen_m is not None:
            tokens.append(f"type `{frozen_m.group(1)}`")

    return tokens


def analyze_abi_surface(file_diffs: list[FileDiff]) -> AbiSurfaceSummary:
    """L1: Classify contract & ABI surface changes across *file_diffs*."""
    touched_files: list[str] = []
    added_decls: list[str] = []
    removed_decls: list[str] = []
    modified_decls: list[str] = []
    diag_added_all: set[str] = set()
    diag_removed_all: set[str] = set()
    cli_added_all: set[str] = set()
    cli_removed_all: set[str] = set()
    reasons: list[str] = []
    has_breaking = False
    has_additive = False

    for fd in file_diffs:
        dedicated = _is_dedicated_abi_file(fd.path)
        is_code_or_header = fd.path.endswith((".fmx", ".fmxi", ".h", ".c"))
        is_surface_meta = _is_diag_or_cli_surface_file(fd.path)

        if is_surface_meta:
            for line in fd.added_lines:
                if _is_comment_or_blank(line, fd.path):
                    continue
                diag_added_all.update(_DIAG_CODE_RE.findall(line))
                for m in _CLI_SUBCMD_RE.finditer(line):
                    cmd = next((g for g in m.groups() if g), None)
                    if cmd:
                        cli_added_all.add(cmd)
            for line in fd.removed_lines:
                if _is_comment_or_blank(line, fd.path):
                    continue
                diag_removed_all.update(_DIAG_CODE_RE.findall(line))
                for m in _CLI_SUBCMD_RE.finditer(line):
                    cmd = next((g for g in m.groups() if g), None)
                    if cmd:
                        cli_removed_all.add(cmd)

        if not dedicated and not is_code_or_header:
            continue

        file_added_tokens: list[str] = []
        file_removed_tokens: list[str] = []
        meaningful_added = 0
        meaningful_removed = 0

        in_block_comment = False
        for line in fd.added_lines:
            if fd.path.endswith((".fmx", ".fmxi", ".c", ".h", ".rs")):
                code_line, in_block_comment = _strip_c_style_comments(line, in_block_comment)
                if _is_comment_or_blank(code_line, fd.path):
                    continue
                meaningful_added += 1
                file_added_tokens.extend(
                    _extract_declaration_tokens(code_line, include_types=dedicated)
                )
            else:
                if not _is_comment_or_blank(line, fd.path):
                    meaningful_added += 1
                file_added_tokens.extend(
                    _extract_declaration_tokens(line, include_types=dedicated)
                )

        in_block_comment = False
        for line in fd.removed_lines:
            if fd.path.endswith((".fmx", ".fmxi", ".c", ".h", ".rs")):
                code_line, in_block_comment = _strip_c_style_comments(line, in_block_comment)
                if _is_comment_or_blank(code_line, fd.path):
                    continue
                meaningful_removed += 1
                file_removed_tokens.extend(
                    _extract_declaration_tokens(code_line, include_types=dedicated)
                )
            else:
                if not _is_comment_or_blank(line, fd.path):
                    meaningful_removed += 1
                file_removed_tokens.extend(
                    _extract_declaration_tokens(line, include_types=dedicated)
                )

        added_set = set(file_added_tokens)
        removed_set = set(file_removed_tokens)
        common_modified = sorted(added_set & removed_set)
        pure_added = sorted(added_set - removed_set)
        pure_removed = sorted(removed_set - added_set)

        if not dedicated and not (pure_added or pure_removed or common_modified):
            continue

        if dedicated and meaningful_added == 0 and meaningful_removed == 0 and fd.status != "deleted":
            # Provenance-only or pure comment/whitespace diff on an ABI file.
            continue

        touched_files.append(fd.path)

        for tok in pure_added:
            added_decls.append(f"{tok} ({fd.path})")
        for tok in pure_removed:
            removed_decls.append(f"{tok} ({fd.path})")
        for tok in common_modified:
            modified_decls.append(f"{tok} ({fd.path})")

        if fd.status == "deleted" and dedicated:
            has_breaking = True
            reasons.append(f"Deleted ABI surface file `{fd.path}`")
            continue

        if pure_removed or common_modified:
            has_breaking = True
            if pure_removed:
                reasons.append(
                    f"Removed declaration(s) in `{fd.path}`: {', '.join(pure_removed[:3])}"
                )
            if common_modified:
                reasons.append(
                    f"Modified declaration(s) in `{fd.path}`: {', '.join(common_modified[:3])}"
                )
        elif dedicated and fd.path != "docs/abi.md" and meaningful_removed > 0:
            has_breaking = True
            reasons.append(
                f"Removed or modified {meaningful_removed} ABI contract line(s) in `{fd.path}`"
            )
        elif pure_added or (dedicated and meaningful_added > 0):
            has_additive = True
            if pure_added:
                reasons.append(
                    f"Added declaration(s) in `{fd.path}`: {', '.join(pure_added[:3])}"
                )
            elif fd.path == "docs/abi.md":
                if meaningful_removed > 0:
                    has_breaking = True
                    reasons.append(f"Modified ABI specification text in `{fd.path}`")
                else:
                    reasons.append(f"Additive ABI specification update in `{fd.path}`")
            else:
                reasons.append(f"Additive ABI update in `{fd.path}`")

    added_diags = tuple(sorted(diag_added_all - diag_removed_all))
    removed_diags = tuple(sorted(diag_removed_all - diag_added_all))
    added_cmds = tuple(sorted(cli_added_all - cli_removed_all))
    removed_cmds = tuple(sorted(cli_removed_all - cli_added_all))

    if removed_diags:
        has_breaking = True
        reasons.append(f"Removed diagnostic code(s): {', '.join(f'`{c}`' for c in removed_diags[:5])}")
    elif added_diags:
        has_additive = True
        reasons.append(f"Added diagnostic code(s): {', '.join(f'`{c}`' for c in added_diags[:5])}")

    if removed_cmds:
        has_breaking = True
        reasons.append(f"Removed CLI subcommand(s): {', '.join(f'`{c}`' for c in removed_cmds[:5])}")
    elif added_cmds:
        has_additive = True
        reasons.append(f"Added CLI subcommand(s): {', '.join(f'`{c}`' for c in added_cmds[:5])}")

    if has_breaking:
        classification = ABI_CLASS_BREAKING
    elif has_additive:
        classification = ABI_CLASS_ADDITIVE
    else:
        classification = ABI_CLASS_NONE

    return AbiSurfaceSummary(
        classification=classification,
        touched_files=tuple(sorted(set(touched_files))),
        added_declarations=tuple(sorted(added_decls)),
        removed_declarations=tuple(sorted(removed_decls)),
        modified_declarations=tuple(sorted(modified_decls)),
        added_diagnostic_codes=added_diags,
        removed_diagnostic_codes=removed_diags,
        added_cli_subcommands=added_cmds,
        removed_cli_subcommands=removed_cmds,
        reasons=tuple(reasons),
    )


def detect_high_risk_files(file_diffs: list[FileDiff]) -> tuple[str, ...]:
    """Return sorted paths of changed files matching high-risk core surfaces."""
    matched: list[str] = []
    for fd in file_diffs:
        if fd.path in HIGH_RISK_EXACT_PATHS or fd.path.startswith(HIGH_RISK_PREFIXES):
            matched.append(fd.path)
    return tuple(sorted(set(matched)))


def _extract_raw_capabilities(line: str, path: str) -> tuple[str, ...]:
    if _is_comment_or_blank(line, path):
        return ()
    # Strip string literals so diagnostic messages mentioning `raw(Mem)` are not misclassified.
    code_only = _STRING_LITERAL_RE.sub('""', line)
    if "//" in code_only:
        code_only = code_only.split("//", 1)[0]
    caps: list[str] = []
    for m in _RAW_CAP_RE.finditer(code_only):
        raw_items = [item.strip() for item in m.group(1).split(",") if item.strip()]
        for item in raw_items:
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", item):
                caps.append(item)
    return tuple(sorted(set(caps)))


def _has_meaningful_change(fd: FileDiff) -> bool:
    if fd.status == "deleted":
        return True
    return any(not _is_comment_or_blank(line, fd.path) for line in fd.added_lines) or any(
        not _is_comment_or_blank(line, fd.path) for line in fd.removed_lines
    )


def _strip_code_comments_and_strings(line: str, path: str) -> str:
    if _is_comment_or_blank(line, path):
        return ""
    code_only = _STRING_LITERAL_RE.sub('""', line)
    if path.endswith((".fmx", ".fmxi", ".c", ".h", ".rs")) and "//" in code_only:
        code_only = code_only.split("//", 1)[0]
    elif path.endswith((".py", ".yml", ".yaml")) and "#" in code_only:
        code_only = code_only.split("#", 1)[0]
    return code_only


def analyze_capability_tcb(file_diffs: list[FileDiff]) -> CapabilityTcbSummary:
    """L2: Scan for substantive capability, TCB, security, axiom, governance, workflow-permission, and seed changes."""
    high_risk = detect_high_risk_files(file_diffs)
    added_hits: list[RawCapabilityHit] = []
    removed_hits: list[RawCapabilityHit] = []
    added_kinds: set[str] = set()
    removed_kinds: set[str] = set()
    substantive_reasons: list[str] = []
    seed_changed = False

    for fd in file_diffs:
        if fd.path == _SEED_PATH:
            seed_changed = True
            continue

        is_workflow = fd.path.startswith(".github/workflows/") and fd.path.endswith((".yml", ".yaml"))
        if is_workflow:
            perm_changed = any(
                _WORKFLOW_PERMISSION_RE.search(_strip_code_comments_and_strings(line, fd.path))
                for line in (*fd.added_lines, *fd.removed_lines)
            )
            if perm_changed:
                substantive_reasons.append(f"Workflow permission/trigger-trust change in `{fd.path}`")
            elif fd.path in TCB_GOVERNANCE_EXACT_PATHS and _has_meaningful_change(fd):
                substantive_reasons.append(f"Governance/security workflow change in `{fd.path}`")
            continue

        if fd.path in TCB_GOVERNANCE_EXACT_PATHS and _has_meaningful_change(fd):
            substantive_reasons.append(f"Governance/security gate change in `{fd.path}`")
            continue

        if _is_test_path(fd.path):
            continue

        if fd.path.endswith((".fmx", ".fmxi", ".c", ".h")):
            for line in fd.added_lines:
                caps = _extract_raw_capabilities(line, fd.path)
                if caps:
                    added_hits.append(RawCapabilityHit(file=fd.path, capabilities=caps, line=line.strip()))
                    added_kinds.update(caps)
            for line in fd.removed_lines:
                caps = _extract_raw_capabilities(line, fd.path)
                if caps:
                    removed_hits.append(RawCapabilityHit(file=fd.path, capabilities=caps, line=line.strip()))
                    removed_kinds.update(caps)

        if fd.path.endswith((".fmx", ".fmxi", ".c", ".h", ".py", ".rs")):
            tcb_kw_changed = any(
                _TCB_SUBSTANTIVE_CODE_RE.search(_strip_code_comments_and_strings(line, fd.path))
                for line in (*fd.added_lines, *fd.removed_lines)
            )
            if tcb_kw_changed:
                substantive_reasons.append(f"Substantive TCB/security/axiom change in `{fd.path}`")

    tcb_substantive = bool(added_hits or removed_hits or substantive_reasons)
    red_team_recommended = bool(tcb_substantive or seed_changed)

    return CapabilityTcbSummary(
        high_risk_files=high_risk,
        added_raw_capabilities=tuple(added_hits),
        removed_raw_capabilities=tuple(removed_hits),
        added_raw_kinds=tuple(sorted(added_kinds)),
        removed_raw_kinds=tuple(sorted(removed_kinds)),
        red_team_recommended=red_team_recommended,
        substantive_reasons=tuple(dict.fromkeys(substantive_reasons)),
        tcb_substantive=tcb_substantive,
        seed_changed=seed_changed,
    )


def analyze_assertion_delta(file_diffs: list[FileDiff]) -> AssertionDeltaSummary:
    """Count added vs. removed assertion lines in tests and contract/trap drops in source files."""
    total_added = 0
    total_removed = 0
    per_file: list[tuple[str, int, int]] = []
    contract_drops: list[tuple[str, int, int]] = []

    for fd in file_diffs:
        if _is_test_path(fd.path):
            added = sum(
                1
                for line in fd.added_lines
                if not _is_comment_or_blank(line, fd.path) and _ASSERTION_LINE_RE.search(line)
            )
            removed = sum(
                1
                for line in fd.removed_lines
                if not _is_comment_or_blank(line, fd.path) and _ASSERTION_LINE_RE.search(line)
            )
            if added or removed:
                per_file.append((fd.path, added, removed))
                total_added += added
                total_removed += removed
        elif fd.path.endswith((".fmx", ".fmxi", ".c", ".h", ".rs")):
            added = sum(
                1
                for line in fd.added_lines
                if _CONTRACT_OR_ASSERT_RE.search(_strip_code_comments_and_strings(line, fd.path))
            )
            removed = sum(
                1
                for line in fd.removed_lines
                if _CONTRACT_OR_ASSERT_RE.search(_strip_code_comments_and_strings(line, fd.path))
            )
            if removed > added:
                contract_drops.append((fd.path, added, removed))

    return AssertionDeltaSummary(
        added=total_added,
        removed=total_removed,
        net_delta=total_added - total_removed,
        per_file=tuple(per_file),
        contract_drops=tuple(contract_drops),
    )


def detect_test_naming_violations(file_diffs: list[FileDiff]) -> tuple[TestNamingViolation, ...]:
    """Detect patch-oriented naming violations on newly added test files."""
    violations: list[TestNamingViolation] = []
    for fd in file_diffs:
        if fd.status != "added" or not _is_test_path(fd.path):
            continue
        filename = Path(fd.path).name
        for label, pattern in TEST_NAMING_VIOLATION_PATTERNS:
            if pattern.search(filename):
                violations.append(TestNamingViolation(file=fd.path, pattern=label))
                break
    return tuple(sorted(violations, key=lambda v: v.file))


def classify_subsystem(path: str) -> str:
    """Map a repository-relative path to its primary subsystem bucket."""
    if path.startswith(("tests/", "bootstrap/stage1/tests/")):
        return "tests"
    if path.startswith(("bootstrap/stage1/", "bootstrap/")):
        return "stage1"
    if path.startswith("runtime/"):
        return "runtime"
    if path.startswith("tools/fermix-pkg/"):
        return "fermix-pkg"
    if path.startswith("docs/") or path in _ROOT_DOC_FILES:
        return "docs"
    if path.startswith(".github/workflows/"):
        return "workflows"
    return "other"


def analyze_pr_diff(
    diff_text: str,
    *,
    base_ref: str = "origin/main",
    head_ref: str = "HEAD",
) -> PrSemanticReport:
    """Run L1/L2/L3 deterministic structured PR diff analysis on *diff_text*."""
    file_diffs = parse_unified_diff(diff_text)
    abi = analyze_abi_surface(file_diffs)
    capability_tcb = analyze_capability_tcb(file_diffs)
    assertions = analyze_assertion_delta(file_diffs)
    naming_violations = detect_test_naming_violations(file_diffs)

    counts: dict[str, int] = {name: 0 for name in SUBSYSTEM_ORDER}
    other_count = 0
    for fd in file_diffs:
        bucket = classify_subsystem(fd.path)
        if bucket in counts:
            counts[bucket] += 1
        else:
            other_count += 1
    if other_count > 0:
        counts["other"] = other_count

    impact_list: list[str] = []
    if abi.classification != ABI_CLASS_NONE or abi.touched_files:
        impact_list.append("impact:abi")
    if capability_tcb.tcb_substantive:
        impact_list.append("impact:tcb")
    if capability_tcb.seed_changed:
        impact_list.append("impact:seed")

    l1_substantive = abi.classification == ABI_CLASS_BREAKING or bool(abi.touched_files)
    l2_substantive = capability_tcb.tcb_substantive or capability_tcb.seed_changed
    assertion_or_contract_drop = assertions.net_delta < 0 or bool(assertions.contract_drops)

    if l1_substantive or l2_substantive or assertion_or_contract_drop:
        review_label = "review:deep"
    elif (
        abi.classification == ABI_CLASS_NONE
        and not impact_list
        and len(file_diffs) > 0
        and all(classify_subsystem(fd.path) in ("docs", "tests") for fd in file_diffs)
    ):
        review_label = "review:fast"
    else:
        review_label = "review:standard"

    return PrSemanticReport(
        base_ref=base_ref,
        head_ref=head_ref,
        abi=abi,
        capability_tcb=capability_tcb,
        test_entropy=TestEntropySummary(
            assertions=assertions,
            naming_violations=naming_violations,
            subsystem_counts=counts,
        ),
        total_files=len(file_diffs),
        review_label=review_label,
        impact_labels=tuple(impact_list),
    )


_ABI_CLASSIFICATION_ZH: dict[str, str] = {
    ABI_CLASS_NONE: "无 ABI 变更",
    ABI_CLASS_ADDITIVE: "向后兼容新增",
    ABI_CLASS_BREAKING: "破坏性变更",
}


def _render_pr_summary_zh_lines(report: PrSemanticReport) -> list[str]:
    """Render a compact Simplified Chinese summary block for collapsible Qedium-style i18n."""
    cls_zh = _ABI_CLASSIFICATION_ZH.get(report.abi.classification, report.abi.classification)
    delta_sign = (
        f"+{report.assertions.net_delta}"
        if report.assertions.net_delta > 0
        else str(report.assertions.net_delta)
    )
    zh_lines: list[str] = [
        "<details>",
        "<summary>简体中文</summary>",
        "",
        f"对比范围：`{report.base_ref}...{report.head_ref}`（共变更 **{report.total_files}** 个文件 | Schema `{PR_DIFF_SCHEMA}`）",
        "自动标签：" + "、".join(f"`{lbl}`" for lbl in report.all_labels),
        "",
        f"- **L1 · 契约与 ABI 面**：**{cls_zh}**（`{report.abi.classification}`）",
    ]
    if report.abi.touched_files:
        zh_lines.append(
            "  - 涉及 ABI 文件：" + "、".join(f"`{p}`" for p in report.abi.touched_files)
        )
    if report.abi.added_declarations:
        zh_lines.append(
            f"  - 新增声明（{len(report.abi.added_declarations)}）："
            + "、".join(report.abi.added_declarations[:8])
        )
    if report.abi.modified_declarations:
        zh_lines.append(
            f"  - 修改声明（{len(report.abi.modified_declarations)}）："
            + "、".join(report.abi.modified_declarations[:8])
        )
    if report.abi.removed_declarations:
        zh_lines.append(
            f"  - 删除声明（{len(report.abi.removed_declarations)}）："
            + "、".join(report.abi.removed_declarations[:8])
        )
    if report.capability_tcb.red_team_recommended:
        zh_lines.append(
            "- **L2 · 能力与 TCB 边界**：**命中高风险/TCB 边界**，建议合入前做独立红队 / Doc Tavern v4 审查"
        )
    else:
        zh_lines.append("- **L2 · 能力与 TCB 边界**：未触及高风险核心文件")
    if report.capability_tcb.high_risk_files:
        zh_lines.append(
            "  - 高风险核心文件：" + "、".join(f"`{p}`" for p in report.capability_tcb.high_risk_files)
        )
    if report.capability_tcb.added_raw_capabilities:
        kinds = "、".join(f"`raw({k})`" for k in report.capability_tcb.added_raw_kinds)
        zh_lines.append(
            f"  - 新增 `raw(...)` 能力（{len(report.capability_tcb.added_raw_capabilities)} 处）：{kinds}"
        )
    else:
        zh_lines.append("  - 新增 `raw(...)` 能力：无")
    if report.capability_tcb.substantive_reasons:
        for reason in report.capability_tcb.substantive_reasons[:6]:
            zh_lines.append(f"  - 实质性 TCB/安全/治理变更：{reason}")
    zh_lines.append(
        f"- **L3 · 测试与熵健康**：断言新增 `{report.assertions.added}` / 删除 `{report.assertions.removed}` / 净增 `{delta_sign}`"
    )
    if report.assertions.net_delta < 0:
        zh_lines.append(
            f"  - 警告：测试断言净减少（`{report.assertions.net_delta}`），请确认未削弱回归覆盖或安全不变量"
        )
    if report.assertions.contract_drops:
        drop_files = "、".join(f"`{p}`" for p, _, _ in report.assertions.contract_drops[:6])
        zh_lines.append(
            f"  - 警告：源码断言/契约（`@assert`/`requires`/`ensures`/`fmx_trap`）净减少：{drop_files}"
        )
    if report.test_entropy.naming_violations:
        zh_lines.append(
            f"  - 测试命名违规（{len(report.test_entropy.naming_violations)} 处，请改为契约语义命名）："
            + "、".join(f"`{v.file}`" for v in report.test_entropy.naming_violations[:6])
        )
    else:
        zh_lines.append("  - 测试命名违规：无")
    zh_lines.extend(["", "</details>", ""])
    return zh_lines


def render_pr_summary_markdown(report: PrSemanticReport) -> str:
    """Render *report* as a concise, structured 3-layer Markdown PR comment."""
    lines: list[str] = [
        STICKY_COMMENT_MARKER,
        *_render_pr_summary_zh_lines(report),
        "## Fermix PR ABI & Structured Diff Summary",
        "",
        f"Diff range: `{report.base_ref}...{report.head_ref}` ({report.total_files} file(s) changed | schema `{PR_DIFF_SCHEMA}`)",
        "Auto labels: " + ", ".join(f"`{lbl}`" for lbl in report.all_labels),
        "",
        "### L1 · Contract & ABI Surface",
        f"- **Classification**: **{report.abi.classification}**",
    ]
    if report.abi.touched_files:
        files_str = ", ".join(f"`{p}`" for p in report.abi.touched_files)
        lines.append(f"- **Touched ABI files**: {files_str}")
    if report.abi.added_declarations:
        lines.append(
            f"- **Added declarations** ({len(report.abi.added_declarations)}): "
            + ", ".join(report.abi.added_declarations[:8])
        )
    if report.abi.modified_declarations:
        lines.append(
            f"- **Modified declarations** ({len(report.abi.modified_declarations)}): "
            + ", ".join(report.abi.modified_declarations[:8])
        )
    if report.abi.removed_declarations:
        lines.append(
            f"- **Removed declarations** ({len(report.abi.removed_declarations)}): "
            + ", ".join(report.abi.removed_declarations[:8])
        )
    if report.abi.added_diagnostic_codes or report.abi.removed_diagnostic_codes:
        diag_parts: list[str] = []
        if report.abi.added_diagnostic_codes:
            diag_parts.append("+" + ", ".join(f"`{c}`" for c in report.abi.added_diagnostic_codes[:8]))
        if report.abi.removed_diagnostic_codes:
            diag_parts.append("-" + ", ".join(f"`{c}`" for c in report.abi.removed_diagnostic_codes[:8]))
        lines.append(f"- **Diagnostic codes**: {' | '.join(diag_parts)}")
    if report.abi.added_cli_subcommands or report.abi.removed_cli_subcommands:
        cmd_parts: list[str] = []
        if report.abi.added_cli_subcommands:
            cmd_parts.append("+" + ", ".join(f"`{c}`" for c in report.abi.added_cli_subcommands[:8]))
        if report.abi.removed_cli_subcommands:
            cmd_parts.append("-" + ", ".join(f"`{c}`" for c in report.abi.removed_cli_subcommands[:8]))
        lines.append(f"- **CLI subcommands**: {' | '.join(cmd_parts)}")
    if report.abi.reasons:
        for reason in report.abi.reasons[:6]:
            lines.append(f"  - {reason}")

    lines.extend(["", "### L2 · Capability & TCB Boundary"])
    if report.capability_tcb.red_team_recommended:
        lines.append(
            "> **High-Risk / TCB Boundary Touched** — An independent read-only Red-Team / Doc Tavern v4 review pass is recommended before merge."
        )
    if report.capability_tcb.high_risk_files:
        lines.append(
            "- **High-risk core files**: "
            + ", ".join(f"`{p}`" for p in report.capability_tcb.high_risk_files)
        )
    else:
        lines.append("- **High-risk core files**: None")

    if report.capability_tcb.added_raw_capabilities:
        kinds = ", ".join(f"`raw({k})`" for k in report.capability_tcb.added_raw_kinds)
        lines.append(
            f"- **Added `raw(...)` capabilities** ({len(report.capability_tcb.added_raw_capabilities)} occurrence(s)): {kinds}"
        )
        for hit in report.capability_tcb.added_raw_capabilities[:6]:
            cap_list = ", ".join(hit.capabilities)
            lines.append(f"  - `{hit.file}`: `raw({cap_list})`")
    else:
        lines.append("- **Added `raw(...)` capabilities**: None")
    if report.capability_tcb.substantive_reasons:
        lines.append("- **Substantive TCB/security/governance triggers**:")
        for reason in report.capability_tcb.substantive_reasons[:6]:
            lines.append(f"  - {reason}")

    delta_sign = (
        f"+{report.assertions.net_delta}"
        if report.assertions.net_delta > 0
        else str(report.assertions.net_delta)
    )
    lines.extend(
        [
            "",
            "### L3 · Test & Entropy Health",
            f"- **Test assertion delta**: Added `{report.assertions.added}` | Removed `{report.assertions.removed}` | Net `{delta_sign}`",
        ]
    )
    if report.assertions.net_delta < 0:
        lines.append(
            f"> **WARNING: Net test assertions decreased (`{report.assertions.net_delta}`)** — "
            "Verify that no regression coverage or safety invariants were unintentionally weakened."
        )
    if report.assertions.contract_drops:
        lines.append(
            "> **WARNING: Source assertion/contract checks decreased** — "
            "Verify that no `@assert`, `requires`, `ensures`, `fmx_trap`, or `_Static_assert` invariant was weakened:"
        )
        for path, added, removed in report.assertions.contract_drops[:6]:
            fdelta = added - removed
            lines.append(f"  - `{path}`: +{added} / -{removed} ({fdelta})")
    if report.assertions.per_file:
        for path, added, removed in report.assertions.per_file[:10]:
            fdelta = added - removed
            fsign = f"+{fdelta}" if fdelta > 0 else str(fdelta)
            lines.append(f"  - `{path}`: +{added} / -{removed} ({fsign})")

    if report.test_entropy.naming_violations:
        lines.append(
            f"- **Test naming violations** ({len(report.test_entropy.naming_violations)} — use contract-scoped names):"
        )
        for v in report.test_entropy.naming_violations[:10]:
            lines.append(f"  - `{v.file}` (matched `{v.pattern}`)")
    else:
        lines.append("- **Test naming violations**: None")

    lines.extend(
        [
            "",
            "| Subsystem | Changed Files |",
            "| :--- | ---: |",
        ]
    )
    for subsystem in SUBSYSTEM_ORDER:
        lines.append(f"| `{subsystem}` | {report.subsystem_counts.get(subsystem, 0)} |")
    if "other" in report.subsystem_counts:
        lines.append(f"| `other` | {report.subsystem_counts['other']} |")

    return "\n".join(lines) + "\n"




# ============================================================================
# Semantic `.fmxi` Monotonic-Prefix Breaking-Change Checker (#264 / docs/abi.md)
# ============================================================================

_FMXI_KV_RE = re.compile(
    r'^(abi_version|abi_magic|abi_major|abi_minor|interface_hash|endian)\s*=\s*([^;]+);\s*$'
)
_FMXI_STRUCT_HEADER_RE = re.compile(
    r'^((?:@(?:packed|frozen|resilient)\s+)+)pub\s+struct\s+([A-Za-z_][A-Za-z0-9_]*)\s*(\{.*\}|\{|;)\s*$'
)
_FMXI_ENUM_HEADER_RE = re.compile(
    r'^pub\s+enum\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{\s*$'
)
_FMXI_EXPORT_FN_RE = re.compile(
    r'^(?:@export\([^)]+\)\s+)?pub\s+fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*(.+);\s*$'
)
_FMXI_VWT_HEADER_RE = re.compile(
    r'^vwt\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{\s*$'
)
_FMXI_PWT_HEADER_RE = re.compile(
    r'^pwt\s+([A-Za-z_][A-Za-z0-9_]*)\s*(.*)\{\s*$'
)
_FMXI_PWT_ATTR_RE = re.compile(
    r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^\s,;]+)'
)
_FMXI_PWT_SLOT_RE = re.compile(
    r'^slot\[(\d+)\]\s*:\s*(.+?);\s*$'
)


def _norm_ws(value: str) -> str:
    return " ".join(value.strip().split())


def _strip_quotes(value: str) -> str:
    v = value.strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        return v[1:-1]
    return v


def _split_top_level_commas(text: str) -> list[str]:
    """Split *text* on commas not nested inside ``[]``, ``()``, ``<>``, or ``{}``."""
    parts: list[str] = []
    start = 0
    depth_sq = 0
    depth_pa = 0
    depth_an = 0
    depth_br = 0
    for idx, ch in enumerate(text):
        if ch == "[":
            depth_sq += 1
        elif ch == "]":
            depth_sq = max(0, depth_sq - 1)
        elif ch == "(":
            depth_pa += 1
        elif ch == ")":
            depth_pa = max(0, depth_pa - 1)
        elif ch == "<":
            depth_an += 1
        elif ch == ">":
            depth_an = max(0, depth_an - 1)
        elif ch == "{":
            depth_br += 1
        elif ch == "}":
            depth_br = max(0, depth_br - 1)
        elif ch == "," and depth_sq == 0 and depth_pa == 0 and depth_an == 0 and depth_br == 0:
            parts.append(text[start:idx])
            start = idx + 1
    parts.append(text[start:])
    return parts


@dataclasses.dataclass(frozen=True)
class FmxiStruct:
    name: str
    layout_kind: str  # "frozen" or "resilient"
    fields: tuple[tuple[str, str], ...] = ()
    packed: bool = False


@dataclasses.dataclass(frozen=True)
class FmxiEnum:
    name: str
    variants: tuple[tuple[str, str], ...] = ()


@dataclasses.dataclass(frozen=True)
class FmxiPwt:
    symbol: str
    abi_magic: str | None = None
    abi_major: int | None = None
    abi_minor: int | None = None
    declared_slots: int | None = None
    interface_hash: str | None = None
    slots: tuple[tuple[int, str], ...] = ()
    duplicate_slots: tuple[int, ...] = ()

    @property
    def slot_map(self) -> dict[int, str]:
        return dict(self.slots)


@dataclasses.dataclass(frozen=True)
class FmxiDocument:
    abi_version: str | None = None
    abi_magic: str | None = None
    abi_major: int | None = None
    abi_minor: int | None = None
    interface_hash: str | None = None
    endian: str | None = None
    structs: dict[str, FmxiStruct] = dataclasses.field(default_factory=dict)
    enums: dict[str, FmxiEnum] = dataclasses.field(default_factory=dict)
    functions: dict[str, str] = dataclasses.field(default_factory=dict)
    vwts: dict[str, dict[str, str]] = dataclasses.field(default_factory=dict)
    pwts: dict[str, FmxiPwt] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class FmxiSemanticDiffResult:
    classification: str
    is_compatible: bool
    breaking_reasons: tuple[str, ...]
    additive_reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "fermix-fmxi-semantic-diff-v1",
            "classification": self.classification,
            "is_compatible": self.is_compatible,
            "breaking_reasons": list(self.breaking_reasons),
            "additive_reasons": list(self.additive_reasons),
        }


def _is_fmxi_closing_brace(line: str) -> bool:
    """Return True when a stripped `.fmxi` line closes a block (`}`, `};`, or `} // ...`)."""
    no_comment = line.split("//", 1)[0].strip()
    return no_comment in ("}", "};")


def parse_fmxi(text: str, *, ignore_provenance: bool = True) -> FmxiDocument:
    """Parse a `.fmxi` module interface file into structured ABI records."""
    cleaned = strip_provenance_header(text) if ignore_provenance else text
    lines = cleaned.splitlines()

    abi_version: str | None = None
    abi_magic: str | None = None
    abi_major: int | None = None
    abi_minor: int | None = None
    interface_hash: str | None = None
    endian: str | None = None
    structs: dict[str, FmxiStruct] = {}
    enums: dict[str, FmxiEnum] = {}
    functions: dict[str, str] = {}
    vwts: dict[str, dict[str, str]] = {}
    pwts: dict[str, FmxiPwt] = {}

    idx = 0
    total = len(lines)
    while idx < total:
        raw = lines[idx].strip()
        idx += 1
        if not raw or raw.startswith("//"):
            continue

        m_kv = _FMXI_KV_RE.match(raw)
        if m_kv:
            key, val = m_kv.group(1), _strip_quotes(m_kv.group(2))
            if key == "abi_version":
                abi_version = val
            elif key == "abi_magic":
                abi_magic = val
            elif key == "abi_major":
                abi_major = int(val, 0)
            elif key == "abi_minor":
                abi_minor = int(val, 0)
            elif key == "interface_hash":
                interface_hash = val.lower()
            elif key == "endian":
                endian = val
            continue

        m_struct = _FMXI_STRUCT_HEADER_RE.match(raw)
        if m_struct:
            attr_tokens = set(m_struct.group(1).split())
            is_packed = "@packed" in attr_tokens
            if "@resilient" in attr_tokens:
                layout_kind = "resilient"
            elif "@frozen" in attr_tokens:
                layout_kind = "frozen"
            else:
                layout_kind = "packed"
            sname, delim = m_struct.group(2), m_struct.group(3)
            fields_list: list[tuple[str, str]] = []
            if delim.startswith("{") and delim.endswith("}"):
                inner = delim[1:-1].strip()
                for part in _split_top_level_commas(inner):
                    f_clean = part.strip().rstrip(",;")
                    if not f_clean:
                        continue
                    if f_clean.startswith("pub "):
                        f_clean = f_clean[4:].strip()
                    if ":" in f_clean:
                        fname, ftype = f_clean.split(":", 1)
                        fields_list.append((fname.strip(), _norm_ws(ftype)))
            elif delim == "{":
                while idx < total:
                    body_line = lines[idx].strip()
                    idx += 1
                    if _is_fmxi_closing_brace(body_line):
                        break
                    if not body_line or body_line.startswith("//"):
                        continue
                    for part in _split_top_level_commas(body_line):
                        f_clean = part.strip().rstrip(",;")
                        if not f_clean:
                            continue
                        if f_clean.startswith("pub "):
                            f_clean = f_clean[4:].strip()
                        if ":" in f_clean:
                            fname, ftype = f_clean.split(":", 1)
                            fields_list.append((fname.strip(), _norm_ws(ftype)))
            structs[sname] = FmxiStruct(
                name=sname,
                layout_kind=layout_kind,
                fields=tuple(fields_list),
                packed=is_packed,
            )
            continue

        m_enum = _FMXI_ENUM_HEADER_RE.match(raw)
        if m_enum:
            ename = m_enum.group(1)
            variants: list[tuple[str, str]] = []
            while idx < total:
                body_line = lines[idx].strip()
                idx += 1
                if _is_fmxi_closing_brace(body_line):
                    break
                if not body_line or body_line.startswith("//"):
                    continue
                v_clean = body_line.rstrip(",;")
                if "=" in v_clean:
                    vname, vval = v_clean.split("=", 1)
                    variants.append((vname.strip(), vval.strip()))
                else:
                    variants.append((v_clean.strip(), ""))
            enums[ename] = FmxiEnum(name=ename, variants=tuple(variants))
            continue

        m_fn = _FMXI_EXPORT_FN_RE.match(raw)
        if m_fn:
            functions[m_fn.group(1)] = _norm_ws(m_fn.group(2))
            continue

        m_vwt = _FMXI_VWT_HEADER_RE.match(raw)
        if m_vwt:
            vsym = m_vwt.group(1)
            vfields: dict[str, str] = {}
            while idx < total:
                body_line = lines[idx].strip()
                idx += 1
                if _is_fmxi_closing_brace(body_line):
                    break
                if not body_line or body_line.startswith("//"):
                    continue
                if "=" in body_line:
                    vk, vv = body_line.rstrip(";").split("=", 1)
                    vfields[vk.strip()] = _strip_quotes(vv)
            vwts[vsym] = vfields
            continue

        m_pwt = _FMXI_PWT_HEADER_RE.match(raw)
        if m_pwt:
            psym = m_pwt.group(1)
            attr_str = m_pwt.group(2)
            p_magic: str | None = None
            p_major: int | None = None
            p_minor: int | None = None
            p_slots_decl: int | None = None
            p_hash: str | None = None
            for ak, av in _FMXI_PWT_ATTR_RE.findall(attr_str):
                av_clean = _strip_quotes(av)
                if ak in ("abi_magic", "magic"):
                    p_magic = av_clean
                elif ak == "abi_major":
                    p_major = int(av_clean, 0)
                elif ak == "abi_minor":
                    p_minor = int(av_clean, 0)
                elif ak == "slots":
                    p_slots_decl = int(av_clean, 0)
                elif ak in ("hash", "interface_hash"):
                    p_hash = av_clean.lower()

            slot_entries: list[tuple[int, str]] = []
            seen_slot_indices: set[int] = set()
            dup_slot_indices: list[int] = []
            while idx < total:
                body_line = lines[idx].strip()
                idx += 1
                if _is_fmxi_closing_brace(body_line):
                    break
                if not body_line or body_line.startswith("//"):
                    continue
                m_slot = _FMXI_PWT_SLOT_RE.match(body_line)
                if m_slot:
                    slot_idx = int(m_slot.group(1))
                    if slot_idx in seen_slot_indices:
                        dup_slot_indices.append(slot_idx)
                    else:
                        seen_slot_indices.add(slot_idx)
                    slot_entries.append((slot_idx, _norm_ws(m_slot.group(2))))
                elif "=" in body_line:
                    bk, bv = body_line.rstrip(";").split("=", 1)
                    bk_s = bk.strip()
                    bv_s = _strip_quotes(bv)
                    if bk_s in ("abi_magic", "magic"):
                        p_magic = bv_s
                    elif bk_s == "abi_major":
                        p_major = int(bv_s, 0)
                    elif bk_s == "abi_minor":
                        p_minor = int(bv_s, 0)
                    elif bk_s == "slots":
                        p_slots_decl = int(bv_s, 0)
                    elif bk_s in ("hash", "interface_hash"):
                        p_hash = bv_s.lower()

            pwts[psym] = FmxiPwt(
                symbol=psym,
                abi_magic=p_magic,
                abi_major=p_major,
                abi_minor=p_minor,
                declared_slots=p_slots_decl,
                interface_hash=p_hash,
                slots=tuple(slot_entries),
                duplicate_slots=tuple(dup_slot_indices),
            )
            continue

    return FmxiDocument(
        abi_version=abi_version,
        abi_magic=abi_magic,
        abi_major=abi_major,
        abi_minor=abi_minor,
        interface_hash=interface_hash,
        endian=endian,
        structs=structs,
        enums=enums,
        functions=functions,
        vwts=vwts,
        pwts=pwts,
    )


def compare_fmxi_semantic(
    old_text: str,
    new_text: str,
    *,
    ignore_provenance: bool = True,
) -> FmxiSemanticDiffResult:
    """Compare two `.fmxi` snapshots using semantic monotonic-prefix ABI rules.

    Allows:
      - Trailing PWT slot additions (prefix slots 0..K-1 unchanged in order & signature)
      - New exported functions, new structs/enums, new VWT/PWT entries, trailing enum variants
      - Non-breaking `@resilient` struct internal evolution

    Rejects (Breaking):
      - Existing PWT slot signature changes, slot removal, slot reordering, or non-trailing inserts
      - Duplicate `slot[i]` overrides inside a PWT block or `slots=<K>` mismatch vs parsed slots
      - `@frozen` <-> `@resilient` switches in either direction or `@packed` changes on frozen structs
      - `@frozen` struct field changes, removals, or reorderings
      - `abi_version` / `abi_magic` / `abi_major` / `endian` changes or `abi_minor` drops/regressions
      - ANY `interface_hash` change (top-level or per-PWT), even alongside additive trailing growth
      - Exported function removals or signature changes
      - VWT removals or changes/removals of required or existing VWT fields
    """
    old_doc = parse_fmxi(old_text, ignore_provenance=ignore_provenance)
    new_doc = parse_fmxi(new_text, ignore_provenance=ignore_provenance)

    breaking: list[str] = []
    additive: list[str] = []

    # 1. Header-level metadata checks
    if old_doc.abi_version != new_doc.abi_version:
        breaking.append(
            f"abi_version changed: {old_doc.abi_version!r} -> {new_doc.abi_version!r}"
        )
    if old_doc.abi_magic != new_doc.abi_magic:
        breaking.append(
            f"abi_magic changed: {old_doc.abi_magic!r} -> {new_doc.abi_magic!r}"
        )
    if old_doc.abi_major != new_doc.abi_major:
        breaking.append(
            f"abi_major changed: {old_doc.abi_major!r} -> {new_doc.abi_major!r}"
        )
    if old_doc.endian != new_doc.endian:
        breaking.append(f"endian changed: {old_doc.endian!r} -> {new_doc.endian!r}")
    if old_doc.abi_minor is not None and new_doc.abi_minor is None:
        breaking.append(f"abi_minor removed: {old_doc.abi_minor} -> None")
    elif (
        old_doc.abi_minor is not None
        and new_doc.abi_minor is not None
        and new_doc.abi_minor < old_doc.abi_minor
    ):
        breaking.append(
            f"abi_minor regressed: {old_doc.abi_minor} -> {new_doc.abi_minor}"
        )

    # 2. Structs: frozen <-> resilient switches and frozen layout stability
    for sname, old_s in sorted(old_doc.structs.items()):
        if sname not in new_doc.structs:
            breaking.append(f"struct `{sname}` removed")
            continue
        new_s = new_doc.structs[sname]
        if old_s.layout_kind != new_s.layout_kind:
            breaking.append(
                f"struct `{sname}` switched layout contract: "
                f"@{old_s.layout_kind} -> @{new_s.layout_kind}"
            )
            continue
        if old_s.packed != new_s.packed:
            breaking.append(
                f"struct `{sname}` changed @packed contract: "
                f"{old_s.packed} -> {new_s.packed}"
            )
            continue
        if old_s.layout_kind in ("frozen", "packed") and old_s.fields != new_s.fields:
            breaking.append(
                f"@{old_s.layout_kind} struct `{sname}` layout changed: "
                f"{list(old_s.fields)} -> {list(new_s.fields)}"
            )
    for sname in sorted(new_doc.structs):
        if sname not in old_doc.structs:
            additive.append(f"struct `{sname}` added (@{new_doc.structs[sname].layout_kind})")

    # 3. Enums: existing variants & discriminants must remain stable
    for ename, old_e in sorted(old_doc.enums.items()):
        if ename not in new_doc.enums:
            breaking.append(f"enum `{ename}` removed")
            continue
        new_e = new_doc.enums[ename]
        if len(new_e.variants) < len(old_e.variants):
            breaking.append(
                f"enum `{ename}` removed variants: {len(old_e.variants)} -> {len(new_e.variants)}"
            )
            continue
        for i, old_v in enumerate(old_e.variants):
            if new_e.variants[i] != old_v:
                breaking.append(
                    f"enum `{ename}` variant[{i}] changed: {old_v} -> {new_e.variants[i]}"
                )
        if len(new_e.variants) > len(old_e.variants):
            for vname, vval in new_e.variants[len(old_e.variants):]:
                additive.append(f"enum `{ename}` appended variant `{vname}` = {vval}")
    for ename in sorted(new_doc.enums):
        if ename not in old_doc.enums:
            additive.append(f"enum `{ename}` added")

    # 4. Exported functions
    for fname, old_sig in sorted(old_doc.functions.items()):
        if fname not in new_doc.functions:
            breaking.append(f"exported function `{fname}` removed")
        elif new_doc.functions[fname] != old_sig:
            breaking.append(
                f"exported function `{fname}` signature changed: "
                f"`{old_sig}` -> `{new_doc.functions[fname]}`"
            )
    for fname in sorted(new_doc.functions):
        if fname not in old_doc.functions:
            additive.append(f"exported function `{fname}` added")

    # 5. Value Witness Tables (VWT)
    vwt_core_keys = ("magic", "abi_magic", "abi_major", "type", "symbol")
    for vsym, old_v in sorted(old_doc.vwts.items()):
        if vsym not in new_doc.vwts:
            breaking.append(f"VWT `{vsym}` removed")
            continue
        new_v = new_doc.vwts[vsym]
        for key in vwt_core_keys:
            if old_v.get(key) != new_v.get(key):
                breaking.append(
                    f"VWT `{vsym}` field `{key}` changed: "
                    f"{old_v.get(key)!r} -> {new_v.get(key)!r}"
                )
        for key in sorted(old_v):
            if key in vwt_core_keys:
                continue
            if key not in new_v:
                breaking.append(
                    f"VWT `{vsym}` field `{key}` removed (was {old_v[key]!r})"
                )
            elif new_v[key] != old_v[key]:
                breaking.append(
                    f"VWT `{vsym}` field `{key}` changed: "
                    f"{old_v[key]!r} -> {new_v[key]!r}"
                )
        for key in sorted(new_v):
            if key in vwt_core_keys or key in old_v:
                continue
            additive.append(f"VWT `{vsym}` field `{key}` added: {new_v[key]!r}")
    for vsym in sorted(new_doc.vwts):
        if vsym not in old_doc.vwts:
            additive.append(f"VWT `{vsym}` added")

    # 6. Protocol Witness Tables (PWT): monotonic-prefix evolution
    for psym, old_p in sorted(old_doc.pwts.items()):
        if psym not in new_doc.pwts:
            breaking.append(f"PWT `{psym}` removed")
            continue
        new_p = new_doc.pwts[psym]
        if old_p.abi_magic != new_p.abi_magic:
            breaking.append(
                f"PWT `{psym}` abi_magic changed: {old_p.abi_magic!r} -> {new_p.abi_magic!r}"
            )
        if old_p.abi_major != new_p.abi_major:
            breaking.append(
                f"PWT `{psym}` abi_major changed: {old_p.abi_major!r} -> {new_p.abi_major!r}"
            )
        if old_p.abi_minor is not None and new_p.abi_minor is None:
            breaking.append(f"PWT `{psym}` abi_minor removed: {old_p.abi_minor} -> None")
        elif (
            old_p.abi_minor is not None
            and new_p.abi_minor is not None
            and new_p.abi_minor < old_p.abi_minor
        ):
            breaking.append(
                f"PWT `{psym}` abi_minor regressed: {old_p.abi_minor} -> {new_p.abi_minor}"
            )

        old_slots = old_p.slot_map
        new_slots = new_p.slot_map
        old_count = len(old_slots)
        new_count = len(new_slots)

        if new_p.duplicate_slots:
            for dup_idx in new_p.duplicate_slots:
                breaking.append(
                    f"PWT `{psym}` contains duplicate slot[{dup_idx}] override"
                )
        if (
            new_p.declared_slots is not None
            and new_p.declared_slots != len(new_p.slots)
        ):
            breaking.append(
                f"PWT `{psym}` declared slot count mismatch: "
                f"slots={new_p.declared_slots} != parsed {len(new_p.slots)}"
            )

        if old_p.declared_slots is not None and new_p.declared_slots is None:
            breaking.append(
                f"PWT `{psym}` declared slots removed: {old_p.declared_slots} -> None"
            )
        elif (
            old_p.declared_slots is not None
            and new_p.declared_slots is not None
            and new_p.declared_slots < old_p.declared_slots
        ):
            breaking.append(
                f"PWT `{psym}` declared slot count shrank: "
                f"{old_p.declared_slots} -> {new_p.declared_slots}"
            )

        if new_count < old_count:
            breaking.append(
                f"PWT `{psym}` removed slots: {old_count} -> {new_count}"
            )

        old_sig_to_idx = {sig: i for i, sig in old_slots.items()}
        new_sig_to_idx = {sig: i for i, sig in new_slots.items()}

        for idx_slot, old_sig in sorted(old_slots.items()):
            if idx_slot not in new_slots:
                breaking.append(
                    f"PWT `{psym}` slot[{idx_slot}] (`{old_sig}`) removed"
                )
                continue
            new_sig = new_slots[idx_slot]
            if new_sig != old_sig:
                moved_to = new_sig_to_idx.get(old_sig)
                if moved_to is not None and moved_to != idx_slot:
                    breaking.append(
                        f"PWT `{psym}` slot[{idx_slot}] (`{old_sig}`) reordered to slot[{moved_to}]"
                    )
                elif new_sig in old_sig_to_idx:
                    breaking.append(
                        f"PWT `{psym}` slot[{idx_slot}] reordered: "
                        f"`{old_sig}` replaced by `{new_sig}`"
                    )
                else:
                    breaking.append(
                        f"PWT `{psym}` slot[{idx_slot}] signature changed: "
                        f"`{old_sig}` -> `{new_sig}`"
                    )

        # Check new slots are strictly trailing (indices >= old_count, contiguous)
        expected_next = old_count
        for idx_slot in sorted(new_slots):
            if idx_slot in old_slots:
                continue
            if idx_slot != expected_next:
                breaking.append(
                    f"PWT `{psym}` non-trailing slot[{idx_slot}] inserted "
                    f"(expected trailing slot[{expected_next}])"
                )
            else:
                additive.append(
                    f"PWT `{psym}` appended trailing slot[{idx_slot}]: `{new_slots[idx_slot]}`"
                )
                expected_next += 1

        # PWT interface_hash MUST stay immutable across additive trailing slot appends.
        if old_p.interface_hash != new_p.interface_hash:
            if new_p.interface_hash is None:
                breaking.append(
                    f"PWT `{psym}` interface_hash removed (was {old_p.interface_hash})"
                )
            else:
                breaking.append(
                    f"PWT `{psym}` interface_hash changed: "
                    f"{old_p.interface_hash} -> {new_p.interface_hash}"
                )

    for psym in sorted(new_doc.pwts):
        if psym not in old_doc.pwts:
            new_p = new_doc.pwts[psym]
            if new_p.duplicate_slots:
                for dup_idx in new_p.duplicate_slots:
                    breaking.append(
                        f"PWT `{psym}` contains duplicate slot[{dup_idx}] override"
                    )
            if (
                new_p.declared_slots is not None
                and new_p.declared_slots != len(new_p.slots)
            ):
                breaking.append(
                    f"PWT `{psym}` declared slot count mismatch: "
                    f"slots={new_p.declared_slots} != parsed {len(new_p.slots)}"
                )
            additive.append(f"PWT `{psym}` added")

    # 7. Top-level interface_hash MUST remain immutable across additive evolution.
    if old_doc.interface_hash != new_doc.interface_hash:
        if new_doc.interface_hash is None:
            breaking.append(
                f"interface_hash removed (was {old_doc.interface_hash})"
            )
        else:
            breaking.append(
                f"interface_hash changed: "
                f"{old_doc.interface_hash} -> {new_doc.interface_hash}"
            )

    if breaking:
        classification = ABI_CLASS_BREAKING
    elif additive:
        classification = ABI_CLASS_ADDITIVE
    else:
        classification = ABI_CLASS_NONE

    return FmxiSemanticDiffResult(
        classification=classification,
        is_compatible=not breaking,
        breaking_reasons=tuple(breaking),
        additive_reasons=tuple(additive),
    )


def render_fmxi_semantic_report(result: FmxiSemanticDiffResult) -> str:
    """Render a deterministic human-readable report for semantic `.fmxi` comparison."""
    lines = [
        f"classification: {result.classification}",
        f"compatible: {'yes' if result.is_compatible else 'no'}",
    ]
    if result.breaking_reasons:
        lines.append("breaking:")
        for reason in result.breaking_reasons:
            lines.append(f"  - {reason}")
    if result.additive_reasons:
        lines.append("additive:")
        for reason in result.additive_reasons:
            lines.append(f"  - {reason}")
    return "\n".join(lines) + "\n"


def run_git_diff(
    base_ref: str,
    head_ref: str,
    *,
    repo_root: Path | None = None,
) -> str:
    """Run ``git diff --unified=0 <base_ref>...<head_ref>`` and return stdout."""
    cmd = ["git", "diff", "--unified=0", f"{base_ref}...{head_ref}"]
    proc = subprocess.run(
        cmd,
        cwd=str(repo_root) if repo_root is not None else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        # Fallback to two-dot diff when merge-base is unavailable (e.g. shallow clone).
        fallback = subprocess.run(
            ["git", "diff", "--unified=0", base_ref, head_ref],
            cwd=str(repo_root) if repo_root is not None else None,
            capture_output=True,
            text=True,
            check=False,
        )
        if fallback.returncode != 0:
            err = fallback.stderr.strip() or proc.stderr.strip() or "git diff failed"
            raise RuntimeError(err)
        return fallback.stdout
    return proc.stdout


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="abi-diff",
        description=(
            "Compare Fermix ABI snapshot files or directories with optional "
            "provenance-header stripping, or run the 3-layer deterministic PR diff engine."
        ),
    )
    parser.add_argument("old", nargs="?", type=Path, help="Baseline ABI file or directory.")
    parser.add_argument("new", nargs="?", type=Path, help="Candidate ABI file or directory.")
    parser.add_argument(
        "--strict-provenance",
        action="store_true",
        help="Include leading fermix-provenance comment headers in the diff.",
    )
    parser.add_argument(
        "--semantic",
        action="store_true",
        help="Run L1/L2/L3 deterministic PR diff analysis on a git diff.",
    )
    parser.add_argument(
        "--pr-summary",
        action="store_true",
        help="Generate a structured 3-layer PR ABI & assertion summary from a git diff.",
    )
    parser.add_argument(
        "--base-ref",
        default="origin/main",
        help="Git base ref for --semantic / --pr-summary (default: origin/main).",
    )
    parser.add_argument(
        "--head-ref",
        default="HEAD",
        help="Git head ref for --semantic / --pr-summary (default: HEAD).",
    )
    parser.add_argument(
        "--markdown",
        action="store_true",
        help="Format semantic PR summary output as Markdown.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Write deterministic `fermix-pr-diff-v1` JSON report to this path.",
    )
    parser.add_argument(
        "--fail-on-breaking",
        action="store_true",
        help="Exit with code 1 when L1 classification is `Breaking / Review Required`.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Repository root directory for running git diff.",
    )
    parser.add_argument(
        "--diff-file",
        type=Path,
        default=None,
        help="Read unified diff from a file instead of invoking git diff.",
    )
    args = parser.parse_args(argv)
    if not (args.semantic or args.pr_summary) and (args.old is None or args.new is None):
        parser.error("the following arguments are required: old, new (or pass --pr-summary / --semantic)")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.semantic and args.old is not None and args.new is not None:
        try:
            old_text = args.old.read_text(encoding="utf-8")
            new_text = args.new.read_text(encoding="utf-8")
        except OSError as exc:
            sys.stderr.write(f"error: {exc}\n")
            return 2
        fmxi_result = compare_fmxi_semantic(
            old_text,
            new_text,
            ignore_provenance=not args.strict_provenance,
        )
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(
                json.dumps(fmxi_result.to_dict(), indent=2, sort_keys=False) + "\n",
                encoding="utf-8",
            )
        sys.stdout.write(render_fmxi_semantic_report(fmxi_result))
        return 0 if fmxi_result.is_compatible else 1

    if args.semantic or args.pr_summary:
        try:
            if args.diff_file is not None:
                diff_text = args.diff_file.read_text(encoding="utf-8", errors="replace")
            else:
                diff_text = run_git_diff(
                    args.base_ref,
                    args.head_ref,
                    repo_root=args.repo_root,
                )
        except (OSError, RuntimeError) as exc:
            sys.stderr.write(f"error: {exc}\n")
            return 2

        report = analyze_pr_diff(
            diff_text,
            base_ref=args.base_ref,
            head_ref=args.head_ref,
        )
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(
                json.dumps(report.to_dict(), indent=2, sort_keys=False) + "\n",
                encoding="utf-8",
            )
        output = render_pr_summary_markdown(report)
        sys.stdout.write(output)
        if args.fail_on_breaking and report.abi.classification == ABI_CLASS_BREAKING:
            return 1
        return 0

    is_identical, diff_output = diff_abi_paths(
        args.old,
        args.new,
        ignore_provenance=not args.strict_provenance,
    )
    if diff_output:
        sys.stdout.write(diff_output)
        if not diff_output.endswith("\n"):
            sys.stdout.write("\n")
    return 0 if is_identical else 1


if __name__ == "__main__":
    raise SystemExit(main())
