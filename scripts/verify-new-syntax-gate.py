#!/usr/bin/env python3
"""New Syntax Gate: enforce strict non-increasing high-water marks on flat
token-stream scans (`tok_is_kw`, `skip_balanced`/`pb_skip_balanced`, `tok_kind`)
and source-to-source desugar passes (`desugar_*_src`) across all Stage-1
emitters (`emit_*.fmx`), checkers (`checker*.fmx`), `loader.fmx`, and the
7 downstream IR/lowering/audit modules (`abi_ir.fmx`, `flatten_audit.fmx`,
`ir_closures.fmx`, `ir_const.fmx`, `ir_facts.fmx`, `ir_intervals.fmx`,
`lowering.fmx`).

Frontend/IR builders and entrypoints (`fcore_v2.fmx`, `hir_cfg.fmx`,
`prescan*.fmx`, `lexer.fmx`, `cli.fmx`) are intentionally excluded.

New language features and analysis checks must consume structured Core IR
(`FcoreV2 -> HirCfg` / `FcoreV2Module`) rather than adding new ad-hoc
token-stream scans or creating new unscoped emitter/checker files.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGE1_SRC_REL = Path("bootstrap/stage1/src")
GATED_GLOB_PATTERNS: tuple[str, ...] = (
    "emit_*.fmx",
    "checker*.fmx",
    "loader.fmx",
    "abi_ir.fmx",
    "flatten_audit.fmx",
    "ir_closures.fmx",
    "ir_const.fmx",
    "ir_facts.fmx",
    "ir_intervals.fmx",
    "lowering.fmx",
)

# Exact post-refactor high-water marks (future PRs may only decrease, never increase).
# Any file matching GATED_GLOB_PATTERNS not listed here defaults to all-zero quotas.
HIGH_WATER_MARKS: dict[str, dict[str, int]] = {
    "bootstrap/stage1/src/abi_ir.fmx": {
        "tok_is_kw": 190,
        "skip_balanced": 57,
        "tok_kind": 315,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker.fmx": {
        "tok_is_kw": 44,
        "skip_balanced": 38,
        "tok_kind": 114,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_caps.fmx": {
        "tok_is_kw": 110,
        "skip_balanced": 52,
        "tok_kind": 161,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_effects.fmx": {
        "tok_is_kw": 167,
        "skip_balanced": 86,
        "tok_kind": 352,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_lowlevel.fmx": {
        "tok_is_kw": 290,
        "skip_balanced": 103,
        "tok_kind": 406,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_syntax.fmx": {
        "tok_is_kw": 225,
        "skip_balanced": 125,
        "tok_kind": 405,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_types.fmx": {
        "tok_is_kw": 198,
        "skip_balanced": 206,
        "tok_kind": 598,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_v2.fmx": {
        "tok_is_kw": 71,
        "skip_balanced": 57,
        "tok_kind": 216,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_async.fmx": {
        "tok_is_kw": 27,
        "skip_balanced": 15,
        "tok_kind": 68,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23.fmx": {
        "tok_is_kw": 15,
        "skip_balanced": 15,
        "tok_kind": 44,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23_bounds.fmx": {
        "tok_is_kw": 47,
        "skip_balanced": 34,
        "tok_kind": 157,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23_ir.fmx": {
        "tok_is_kw": 16,
        "skip_balanced": 0,
        "tok_kind": 2,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23_stmt.fmx": {
        "tok_is_kw": 309,
        "skip_balanced": 136,
        "tok_kind": 605,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23_types.fmx": {
        "tok_is_kw": 96,
        "skip_balanced": 33,
        "tok_kind": 254,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr.fmx": {
        "tok_is_kw": 110,
        "skip_balanced": 18,
        "tok_kind": 169,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr_calls.fmx": {
        "tok_is_kw": 91,
        "skip_balanced": 49,
        "tok_kind": 250,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr_contracts.fmx": {
        "tok_is_kw": 50,
        "skip_balanced": 27,
        "tok_kind": 88,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr_infer.fmx": {
        "tok_is_kw": 60,
        "skip_balanced": 51,
        "tok_kind": 160,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr_types.fmx": {
        "tok_is_kw": 128,
        "skip_balanced": 31,
        "tok_kind": 168,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_lean.fmx": {
        "tok_is_kw": 103,
        "skip_balanced": 30,
        "tok_kind": 189,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_tv.fmx": {
        "tok_is_kw": 135,
        "skip_balanced": 44,
        "tok_kind": 213,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/flatten_audit.fmx": {
        "tok_is_kw": 131,
        "skip_balanced": 58,
        "tok_kind": 333,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/ir_closures.fmx": {
        "tok_is_kw": 97,
        "skip_balanced": 0,
        "tok_kind": 131,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/ir_const.fmx": {
        "tok_is_kw": 46,
        "skip_balanced": 0,
        "tok_kind": 105,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/ir_facts.fmx": {
        "tok_is_kw": 34,
        "skip_balanced": 0,
        "tok_kind": 138,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/ir_intervals.fmx": {
        "tok_is_kw": 74,
        "skip_balanced": 0,
        "tok_kind": 224,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/loader.fmx": {
        "tok_is_kw": 8,
        "skip_balanced": 0,
        "tok_kind": 28,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/lowering.fmx": {
        "tok_is_kw": 7,
        "skip_balanced": 4,
        "tok_kind": 15,
        "desugar_passes": 0,
    },
}

_COMMENT_OR_STRING_RE = re.compile(r'//[^\n]*|"(?:\\.|[^"\\])*"')
_HELPER_PATTERNS: dict[str, re.Pattern[str]] = {
    "tok_is_kw": re.compile(r"\btok_is_kw\s*\("),
    "skip_balanced": re.compile(r"\b(?:pb_)?skip_balanced\s*\("),
    "tok_kind": re.compile(r"\btok_kind\s*\("),
    "desugar_passes": re.compile(r"\bfn\s+desugar_\w+_src\s*\("),
}
ZERO_QUOTA_DEFAULTS: dict[str, int] = {name: 0 for name in _HELPER_PATTERNS}


def strip_comments_and_strings(source_text: str) -> str:
    """Remove `//` line comments and double-quoted string literals."""
    return _COMMENT_OR_STRING_RE.sub("", source_text)


def count_token_scan_calls(source_text: str) -> dict[str, int]:
    """Count token-stream scan calls and `desugar_*_src` passes in Fermix code."""
    code = strip_comments_and_strings(source_text)
    return {name: len(pattern.findall(code)) for name, pattern in _HELPER_PATTERNS.items()}


def discover_gated_files(root: Path = ROOT) -> list[str]:
    """Return sorted repo-relative paths for all Stage-1 files covered by glob gates."""
    src_dir = root / STAGE1_SRC_REL
    if not src_dir.is_dir():
        return []
    matched: set[str] = set()
    for pattern in GATED_GLOB_PATTERNS:
        for path in src_dir.glob(pattern):
            if path.is_file():
                matched.add(path.relative_to(root).as_posix())
    return sorted(matched)


def check_new_syntax_gate(
    root: Path = ROOT,
    limits: dict[str, dict[str, int]] | None = None,
) -> tuple[list[str], dict[str, dict[str, int]]]:
    """Verify every gated file (and any newly added matching file) stays at or below limits."""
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
                    f"{max_allowed} (+{delta}). Route new analysis/lowering through Core IR "
                    "(`FcoreV2 -> HirCfg` / `FcoreV2Module`) instead of scanning flat token streams."
                )

    for rel_path in discover_gated_files(root):
        if rel_path in active_limits:
            continue
        full_path = root / rel_path
        counts = count_token_scan_calls(full_path.read_text(encoding="utf-8"))
        measured[rel_path] = counts
        for helper, max_allowed in ZERO_QUOTA_DEFAULTS.items():
            actual = counts.get(helper, 0)
            if actual > max_allowed:
                errors.append(
                    f"{rel_path}: unlisted Stage-1 file has `{helper}` call count {actual} "
                    f"(zero-quota default {max_allowed}). New `emit_*.fmx`/`checker*.fmx`/"
                    "`loader.fmx` files must consume Core IR (`FcoreV2 -> HirCfg` / "
                    "`FcoreV2Module`) with zero flat token-stream scans."
                )

    return errors, measured


def _extract_high_water_marks(source_text: str) -> dict[str, dict[str, int]]:
    """Safely extract HIGH_WATER_MARKS dict literal from a gate script via ast.literal_eval."""
    tree = ast.parse(source_text)
    for node in tree.body:
        target_name: str | None = None
        value_node: ast.expr | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            value_node = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(
            node.targets[0], ast.Name
        ):
            target_name = node.targets[0].id
            value_node = node.value
        if target_name == "HIGH_WATER_MARKS" and value_node is not None:
            data = ast.literal_eval(value_node)
            if not isinstance(data, dict):
                raise ValueError("HIGH_WATER_MARKS must be a dict literal")
            return data
    raise ValueError("HIGH_WATER_MARKS assignment not found in gate script")


def load_high_water_marks_from_git(git_ref: str, root: Path = ROOT) -> dict[str, dict[str, int]]:
    """Load HIGH_WATER_MARKS from a git ref using `git show` and `ast.literal_eval`."""
    proc = subprocess.run(
        ["git", "show", f"{git_ref}:scripts/verify-new-syntax-gate.py"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or "unknown git error"
        raise RuntimeError(f"Failed to load gate script from git ref '{git_ref}': {detail}")
    return _extract_high_water_marks(proc.stdout)


def load_file_counts_from_git(
    git_ref: str,
    rel_paths: list[str],
    root: Path = ROOT,
) -> dict[str, dict[str, int]]:
    """Measure token-scan counts for files that already existed at `git_ref`."""
    counts_by_path: dict[str, dict[str, int]] = {}
    for rel_path in rel_paths:
        proc = subprocess.run(
            ["git", "show", f"{git_ref}:{rel_path}"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            counts_by_path[rel_path] = count_token_scan_calls(proc.stdout)
    return counts_by_path


def check_watermark_ratchet(
    base_limits: dict[str, dict[str, int]],
    head_limits: dict[str, dict[str, int]],
    allow_gate_edit: bool = False,
    base_file_counts: dict[str, dict[str, int]] | None = None,
) -> list[str]:
    """Fail if any high-water mark increases, any tracked metric is removed, or a new file has non-zero limits."""
    if allow_gate_edit:
        return []

    errors: list[str] = []
    for rel_path, base_metrics in sorted(base_limits.items()):
        if rel_path not in head_limits:
            non_zero = {k: v for k, v in base_metrics.items() if v > 0}
            if non_zero:
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} was removed from HIGH_WATER_MARKS "
                    f"while holding non-zero limits {non_zero}."
                )
            continue

        head_metrics = head_limits[rel_path]
        for metric, base_val in sorted(base_metrics.items()):
            if metric not in head_metrics:
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} dropped tracked metric `{metric}` "
                    f"(was {base_val})."
                )
            elif head_metrics[metric] > base_val:
                head_val = head_metrics[metric]
                delta = head_val - base_val
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} raised `{metric}` high-water mark "
                    f"from {base_val} to {head_val} (+{delta})."
                )

    for rel_path, head_metrics in sorted(head_limits.items()):
        if rel_path in base_limits:
            continue
        existing_counts = (
            base_file_counts.get(rel_path) if base_file_counts is not None else None
        )
        for metric, head_val in sorted(head_metrics.items()):
            if head_val <= 0:
                continue
            if existing_counts is None:
                errors.append(
                    f"RATCHET VIOLATION: new file {rel_path} added to HIGH_WATER_MARKS "
                    f"with non-zero `{metric}` limit {head_val}. New files must start at 0."
                )
            else:
                base_actual = existing_counts.get(metric, 0)
                if head_val > base_actual:
                    delta = head_val - base_actual
                    errors.append(
                        f"RATCHET VIOLATION: newly gated file {rel_path} set `{metric}` "
                        f"limit {head_val} above base count {base_actual} (+{delta})."
                    )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Enforce non-increasing high-water marks on tok_is_kw, skip_balanced, "
            "tok_kind, and desugar_*_src across Stage-1 emitters, checkers, and loader."
        )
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
    parser.add_argument(
        "--ratchet-base",
        type=str,
        default=None,
        help="Git ref to compare HIGH_WATER_MARKS against (prevents raising watermarks).",
    )
    parser.add_argument(
        "--allow-gate-edit",
        action="store_true",
        help="Bypass the watermark ratchet check (also enabled via ALLOW_GATE_EDIT=1).",
    )
    args = parser.parse_args(argv)

    allow_edit = args.allow_gate_edit or os.environ.get("ALLOW_GATE_EDIT") == "1"
    errors, measured = check_new_syntax_gate(root=args.root)
    ratchet_errors: list[str] = []

    if args.ratchet_base:
        try:
            base_limits = load_high_water_marks_from_git(args.ratchet_base, root=args.root)
            newly_added = [p for p in HIGH_WATER_MARKS if p not in base_limits]
            base_file_counts = (
                load_file_counts_from_git(args.ratchet_base, newly_added, root=args.root)
                if newly_added
                else {}
            )
            ratchet_errors = check_watermark_ratchet(
                base_limits,
                HIGH_WATER_MARKS,
                allow_gate_edit=allow_edit,
                base_file_counts=base_file_counts,
            )
        except (RuntimeError, ValueError, SyntaxError) as exc:
            ratchet_errors = [str(exc)]
        errors.extend(ratchet_errors)

    if args.json:
        payload: dict[str, object] = {
            "passed": not errors,
            "limits": HIGH_WATER_MARKS,
            "measured": measured,
            "errors": errors,
        }
        if args.ratchet_base:
            payload["ratchet_base"] = args.ratchet_base
            payload["ratchet_errors"] = ratchet_errors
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
        extra = f" | ratchet vs {args.ratchet_base}: OK" if args.ratchet_base else ""
        print(f"New Syntax Gate PASSED ({len(HIGH_WATER_MARKS)} files{extra}): {'; '.join(parts)}")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
