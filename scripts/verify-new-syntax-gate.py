#!/usr/bin/env python3
"""New Syntax Gate: enforce strict non-increasing high-water marks on flat
token-stream scans (`tok_is_kw`, `skip_balanced`/`pb_skip_balanced`) and
source-to-source desugar passes (`desugar_*_src`) in Stage-1 checker,
C23 emitter, and loader.

New language features and analysis checks must consume structured
`FcoreV2Module` IR rather than adding new ad-hoc token-stream
scans in `checker.fmx`, `emit_c23.fmx`, or `loader.fmx`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Exact post-refactor high-water marks (future PRs may only decrease, never increase).
HIGH_WATER_MARKS: dict[str, dict[str, int]] = {
    "bootstrap/stage1/src/checker.fmx": {
        "tok_is_kw": 618,
        "skip_balanced": 338,
    },
    "bootstrap/stage1/src/emit_c23.fmx": {
        "tok_is_kw": 228,
        "skip_balanced": 91,
    },
    "bootstrap/stage1/src/loader.fmx": {
        "tok_is_kw": 191,
        "skip_balanced": 93,
        "desugar_passes": 10,
    },
}

_COMMENT_OR_STRING_RE = re.compile(r'//[^\n]*|"(?:\\.|[^"\\])*"')
_HELPER_PATTERNS: dict[str, re.Pattern[str]] = {
    "tok_is_kw": re.compile(r"\btok_is_kw\s*\("),
    "skip_balanced": re.compile(r"\b(?:pb_)?skip_balanced\s*\("),
    "desugar_passes": re.compile(r"\bfn\s+desugar_\w+_src\s*\("),
}


def strip_comments_and_strings(source_text: str) -> str:
    """Remove `//` line comments and double-quoted string literals."""
    return _COMMENT_OR_STRING_RE.sub("", source_text)


def count_token_scan_calls(source_text: str) -> dict[str, int]:
    """Count token-stream scan calls and `desugar_*_src` passes in Fermix code."""
    code = strip_comments_and_strings(source_text)
    return {name: len(pattern.findall(code)) for name, pattern in _HELPER_PATTERNS.items()}


def check_new_syntax_gate(
    root: Path = ROOT,
    limits: dict[str, dict[str, int]] | None = None,
) -> tuple[list[str], dict[str, dict[str, int]]]:
    """Verify every gated file stays at or below its non-increasing high-water mark."""
    active_limits = HIGH_WATER_MARKS if limits is None else limits
    errors: list[str] = []
    measured: dict[str, dict[str, int]] = {}

    for rel_path, file_limits in active_limits.items():
        full_path = root / rel_path
        if not full_path.is_file():
            errors.append(f"{rel_path}: missing gated Stage-1 source file")
            continue
        counts = count_token_scan_calls(full_path.read_text(encoding="utf-8"))
        measured[rel_path] = counts
        for helper, max_allowed in file_limits.items():
            actual = counts.get(helper, 0)
            if actual > max_allowed:
                delta = actual - max_allowed
                errors.append(
                    f"{rel_path}: `{helper}` call count {actual} exceeds high-water mark "
                    f"{max_allowed} (+{delta}). Route new analysis/lowering through "
                    "`FcoreV2Module` instead of scanning flat token streams."
                )

    return errors, measured


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Enforce non-increasing high-water marks on tok_is_kw/skip_balanced calls."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="Repository root directory (defaults to repo root).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary.",
    )
    args = parser.parse_args(argv)

    errors, measured = check_new_syntax_gate(root=args.root)
    if args.json:
        payload = {
            "passed": not errors,
            "limits": HIGH_WATER_MARKS,
            "measured": measured,
            "errors": errors,
        }
        print(json.dumps(payload, indent=2, sort_keys=True))
    elif errors:
        print("New Syntax Gate FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
    else:
        parts: list[str] = []
        for rel_path, file_limits in HIGH_WATER_MARKS.items():
            counts = measured.get(rel_path, {})
            file_tag = Path(rel_path).name
            metrics = ", ".join(
                f"{helper}={counts.get(helper, 0)}/{limit}"
                for helper, limit in file_limits.items()
            )
            parts.append(f"{file_tag} ({metrics})")
        print(f"New Syntax Gate PASSED: {'; '.join(parts)}")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
