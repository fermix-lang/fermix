#!/usr/bin/env python3
"""Deterministic verifier for Fermix 1.0's 3 Hard Sealed Redlines (SPEC.md:28-34)."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class RedlineRule:
    redline: str
    pattern: re.Pattern[str]
    target_files: tuple[str, ...] | None = None
    exclude_files: tuple[str, ...] = ()
    suffix: str | None = None


REDLINE_RULES: tuple[RedlineRule, ...] = (
    RedlineRule(
        redline="Redline 1 (No syntax/proc macros)",
        pattern=re.compile(r"\b(?:macro_rules|proc_macro|TOK_MACRO|define_macro)\b"),
    ),
    RedlineRule(
        redline="Redline 2 (No in-process dlopen/dynamic plugins)",
        pattern=re.compile(r"(?:\b(?:dlopen|dlsym|LoadLibrary|GetProcAddress)\b|--plugin\b)"),
    ),
    RedlineRule(
        redline="Redline 3 (No FcoreV2 -> HirCfg bypass flags)",
        pattern=re.compile(r"(?:--bypass-hir-cfg\b|--skip-hir-cfg\b|hir_cfg_bypass=1)"),
        target_files=("cli.fmx", "fcore_v2.fmx"),
    ),
    RedlineRule(
        redline="IR Encapsulation Ratchet (Zero external raw fmx_ast_* reads on v2/hir/amod)",
        pattern=re.compile(r"fmx_ast_(?:tag|kind|a|b|c|d|e|len)\s*\(\s*(?:v2|m|hir|h|amod|abi)\."),
        exclude_files=("fcore_v2.fmx", "hir.fmx", "abi_ir.fmx"),
        suffix=".fmx",
    ),
)


def scan_sealed_redlines(root: Path = ROOT) -> list[str]:
    """Scan bootstrap/stage1/src/ and return exact file:line violation reports."""
    src_dir = root / "bootstrap" / "stage1" / "src"
    if not src_dir.is_dir():
        return [f"Missing required directory: {src_dir}"]

    violations: list[str] = []
    source_files = sorted(p for p in src_dir.rglob("*") if p.is_file())
    for path in source_files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            violations.append(f"{rel}:1: unable to read file: {exc}")
            continue

        for lineno, line in enumerate(text.splitlines(), start=1):
            for rule in REDLINE_RULES:
                if rule.suffix is not None and path.suffix != rule.suffix:
                    continue
                if rule.target_files is not None and path.name not in rule.target_files:
                    continue
                if path.name in rule.exclude_files:
                    continue
                match = rule.pattern.search(line)
                if match is not None:
                    violations.append(
                        f"{rel}:{lineno}: {rule.redline} violation ({match.group(0)})"
                    )
    return violations


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify Fermix 1.0's 3 Hard Sealed Redlines across bootstrap/stage1/src/."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="Repository root directory to scan (default: repo root).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    violations = scan_sealed_redlines(args.root)
    if violations:
        for violation in violations:
            print(violation, file=sys.stderr)
        print(
            f"verify-sealed-redlines: FAILED ({len(violations)} violation(s))",
            file=sys.stderr,
        )
        return 1
    print("verify-sealed-redlines: OK (0 violations)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
