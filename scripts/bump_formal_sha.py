#!/usr/bin/env python3
"""Atomic updater and skew checker for ssot/manifest.json pins.fermix_formal_sha.

Zero external dependencies (Python 3 stdlib only). Never runs git push or any git write.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = REPO_ROOT / "ssot" / "manifest.json"
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")


def validate_sha(sha: str) -> str:
    normalized = sha.strip().lower()
    if not SHA40_RE.match(normalized):
        raise ValueError(f"Invalid 40-hex SHA: {sha!r}")
    return normalized


def load_manifest(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_manifest_atomic(path: Path, data: dict) -> None:
    payload = json.dumps(data, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".manifest_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
            tmp_file.write(payload)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--sha", type=str, default=None, help="Target 40-hex fermix_formal_sha")
    parser.add_argument(
        "--check-skew",
        action="store_true",
        help="Validate pinned fermix_formal_sha matches --sha (exit 1 on skew)",
    )
    args = parser.parse_args(argv)

    if not args.manifest.is_file():
        print(f"Manifest not found: {args.manifest}", file=sys.stderr)
        return 1

    data = load_manifest(args.manifest)
    pins = data.get("pins")
    if not isinstance(pins, dict) or "fermix_formal_sha" not in pins:
        print("Manifest missing pins.fermix_formal_sha", file=sys.stderr)
        return 1

    current_sha = str(pins["fermix_formal_sha"]).strip().lower()

    if args.check_skew:
        try:
            validate_sha(current_sha)
        except ValueError as exc:
            print(f"Manifest pin invalid: {exc}", file=sys.stderr)
            return 1
        if args.sha is None:
            print(f"Manifest fermix_formal_sha format OK: {current_sha}")
            return 0
        try:
            expected_sha = validate_sha(args.sha)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if current_sha != expected_sha:
            print(
                f"SHA skew detected: manifest={current_sha} expected={expected_sha}",
                file=sys.stderr,
            )
            return 1
        print(f"No SHA skew: {current_sha}")
        return 0

    if args.sha is None:
        print("Either --sha <40-hex> or --check-skew is required", file=sys.stderr)
        return 2

    try:
        new_sha = validate_sha(args.sha)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    data["pins"]["fermix_formal_sha"] = new_sha
    write_manifest_atomic(args.manifest, data)
    print(f"Updated {args.manifest}: fermix_formal_sha {current_sha} -> {new_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
