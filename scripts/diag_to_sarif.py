#!/usr/bin/env python3
"""Thin, stdlib-only SARIF 2.1.0 adapter for Fermix JSON diagnostics.

Accepts both:
- Stage-1 flat diagnostic arrays emitted by ``checker.fmx``:
  ``[{"file": ..., "line": ..., "col": ..., "end_col": ..., "severity": ...,
      "code": ..., "function": ..., "message": ..., "hint": ..., "fix_id": ...}]``
- ``SPEC.md`` envelope objects:
  ``{"file": ..., "diagnostics": [{"code": ..., "severity": ..., "message": ...,
      "span": {"start_line": ..., "start_col": ..., "end_line": ..., "end_col": ...},
      "help": ..., "fix_id": ...}]}``
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"
DEFAULT_RULE_ID = "FERMIX0000"


def map_severity(severity: object) -> str:
    """Map Fermix diagnostic severity string to SARIF 2.1.0 level."""
    if not isinstance(severity, str):
        return "warning"
    normalized = severity.strip().lower()
    if normalized in {"error", "fatal", "critical", "bug"}:
        return "error"
    if normalized in {"warning", "warn"}:
        return "warning"
    if normalized in {"note", "info", "information", "help", "hint"}:
        return "note"
    return "warning"


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 1:
        return value
    return None


def _normalize_input(
    payload: object,
) -> tuple[list[dict[str, Any]], str | None]:
    """Normalize supported JSON diagnostic payloads into a flat list."""
    if isinstance(payload, list):
        items: list[dict[str, Any]] = []
        for idx, entry in enumerate(payload):
            if not isinstance(entry, dict):
                raise TypeError(
                    f"Diagnostic array element at index {idx} must be a JSON object"
                )
            items.append(entry)
        return items, None

    if isinstance(payload, dict):
        if "diagnostics" not in payload:
            raise ValueError(
                "JSON object input must contain a 'diagnostics' array field"
            )
        raw_diags = payload["diagnostics"]
        if not isinstance(raw_diags, list):
            raise TypeError("'diagnostics' field must be a JSON array")
        default_file = (
            payload.get("file") if isinstance(payload.get("file"), str) else None
        )
        items = []
        for idx, entry in enumerate(raw_diags):
            if not isinstance(entry, dict):
                raise TypeError(
                    f"Envelope diagnostics element at index {idx} must be a JSON object"
                )
            items.append(entry)
        return items, default_file

    raise ValueError(
        f"Unsupported top-level JSON type: {type(payload).__name__} "
        "(expected array or envelope object)"
    )


def _extract_region(diag: dict[str, Any]) -> dict[str, int] | None:
    span = diag.get("span")
    if isinstance(span, dict):
        start_line = _positive_int(span.get("start_line"))
        start_col = _positive_int(span.get("start_col"))
        end_line = _positive_int(span.get("end_line"))
        end_col = _positive_int(span.get("end_col"))
    else:
        start_line = _positive_int(diag.get("line"))
        start_col = _positive_int(diag.get("col"))
        end_line = _positive_int(diag.get("end_line"))
        end_col = _positive_int(diag.get("end_col"))

    if start_line is None:
        return None

    region: dict[str, int] = {"startLine": start_line}
    if start_col is not None:
        region["startColumn"] = start_col
    if end_line is not None and end_line >= start_line:
        region["endLine"] = end_line
    if end_col is not None and (
        (end_line is not None and end_line > start_line)
        or start_col is None
        or end_col >= start_col
    ):
        region["endColumn"] = end_col
    return region


def diagnostics_to_sarif(payload: object) -> dict[str, Any]:
    """Convert a parsed Fermix diagnostic JSON payload to a SARIF 2.1.0 dict."""
    items, default_file = _normalize_input(payload)

    rules: list[dict[str, Any]] = []
    seen_rules: set[str] = set()
    results: list[dict[str, Any]] = []

    for diag in items:
        raw_code = diag.get("code")
        rule_id = (
            raw_code.strip()
            if isinstance(raw_code, str) and raw_code.strip()
            else DEFAULT_RULE_ID
        )
        level = map_severity(diag.get("severity"))
        raw_message = diag.get("message")
        message_text = raw_message if isinstance(raw_message, str) else ""

        if rule_id not in seen_rules:
            seen_rules.add(rule_id)
            rules.append({"id": rule_id})

        result: dict[str, Any] = {
            "ruleId": rule_id,
            "level": level,
            "message": {"text": message_text},
        }

        uri = diag.get("file") if isinstance(diag.get("file"), str) else default_file
        region = _extract_region(diag)
        if uri is not None or region is not None:
            physical_location: dict[str, Any] = {}
            if uri is not None:
                physical_location["artifactLocation"] = {"uri": uri}
            if region is not None:
                physical_location["region"] = region
            result["locations"] = [{"physicalLocation": physical_location}]

        properties: dict[str, Any] = {}
        fix_id = diag.get("fix_id")
        if isinstance(fix_id, str) and fix_id and fix_id != "none":
            properties["fix_id"] = fix_id
        hint = diag.get("hint")
        if not (isinstance(hint, str) and hint):
            help_text = diag.get("help")
            if isinstance(help_text, str) and help_text:
                hint = help_text
        if isinstance(hint, str) and hint:
            properties["hint"] = hint
        function_name = diag.get("function")
        if isinstance(function_name, str) and function_name:
            properties["function"] = function_name
        if properties:
            result["properties"] = properties

        results.append(result)

    return {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "fermix",
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert Fermix JSON diagnostics into SARIF 2.1.0."
    )
    parser.add_argument(
        "--input",
        default="-",
        help="Input JSON file path, or '-' to read from stdin (default: '-').",
    )
    parser.add_argument(
        "--output",
        default="-",
        help="Output SARIF JSON file path, or '-' to write to stdout (default: '-').",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.input == "-":
            raw_text = sys.stdin.read()
        else:
            raw_text = Path(args.input).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"diag_to_sarif: failed to read input: {exc}", file=sys.stderr)
        return 1

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        print(f"diag_to_sarif: malformed JSON input: {exc}", file=sys.stderr)
        return 1

    try:
        sarif = diagnostics_to_sarif(payload)
    except (TypeError, ValueError) as exc:
        print(f"diag_to_sarif: invalid diagnostic payload: {exc}", file=sys.stderr)
        return 1

    rendered = json.dumps(sarif, indent=2) + "\n"
    try:
        if args.output == "-":
            sys.stdout.write(rendered)
        else:
            Path(args.output).write_text(rendered, encoding="utf-8")
    except OSError as exc:
        print(f"diag_to_sarif: failed to write output: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
