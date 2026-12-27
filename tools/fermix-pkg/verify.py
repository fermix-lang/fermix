#!/usr/bin/env python3
"""Verification runner for standalone pure-Fermix `fermix-pkg` (#264)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent

if __package__ not in (None, ""):
    from .crypto_registry import (
        validate_signing_envelope_dict,
        verify_inline_digest,
        verify_signing_envelope,
    )
    from .manifest import validate_capabilities_against_allowlist

    __all__ = [
        "main",
        "validate_capabilities_against_allowlist",
        "validate_signing_envelope_dict",
        "verify_inline_digest",
        "verify_signing_envelope",
    ]


def main() -> int:
    cmd = [
        sys.executable,
        "-m",
        "unittest",
        "discover",
        "-s",
        str(TOOL_DIR / "tests"),
        "-v",
    ]
    return subprocess.run(cmd, cwd=TOOL_DIR.parent.parent, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
