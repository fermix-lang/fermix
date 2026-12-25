"""Contract test: keep duplicated static caps aligned across native backends."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_DIR = REPO_ROOT / "backends" / "native"
BACKEND_FILES: tuple[str, ...] = (
    "coff64_direct.fmx",
    "fermix_native.fmx",
)
EXPECTED_CAPS: dict[str, int] = {
    "MAX_COMPILED": 256,
    "MAX_LABELS": 512,
    "MAX_BR_FIX": 2048,
    "MAX_CALL_FIX": 2048,
    "MAX_RIP_FIX": 4096,
}

_CONST_INT_RE = re.compile(r"^\s*const\s+([A-Z0-9_]+)\s*:\s*i64\s*=\s*(\d+)\s*;\s*$")


def _parse_i64_consts(path: Path) -> dict[str, int]:
    consts: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _CONST_INT_RE.match(line)
        if match:
            consts[match.group(1)] = int(match.group(2))
    return consts


class TestNativeCapParity(unittest.TestCase):
    def test_duplicated_static_caps_match_expected_values(self) -> None:
        parsed: dict[str, dict[str, int]] = {}
        for filename in BACKEND_FILES:
            path = NATIVE_DIR / filename
            self.assertTrue(path.is_file(), f"Missing native backend file: {path}")
            consts = _parse_i64_consts(path)
            parsed[filename] = consts
            for cap_name, expected_val in EXPECTED_CAPS.items():
                self.assertIn(
                    cap_name,
                    consts,
                    f"Missing cap `{cap_name}` in backends/native/{filename}",
                )
                self.assertEqual(
                    consts[cap_name],
                    expected_val,
                    f"Cap `{cap_name}` in backends/native/{filename} is "
                    f"{consts[cap_name]}, expected {expected_val}",
                )

        left_name, right_name = BACKEND_FILES
        for cap_name in EXPECTED_CAPS:
            self.assertEqual(
                parsed[left_name][cap_name],
                parsed[right_name][cap_name],
                f"Cap `{cap_name}` drifted between {left_name} and {right_name}",
            )


if __name__ == "__main__":
    unittest.main()
