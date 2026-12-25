"""Unit tests for scripts/verify-abi-v1.py golden snapshot verification."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_abi() -> ModuleType:
    script = ROOT / "scripts" / "verify-abi-v1.py"
    spec = importlib.util.spec_from_file_location("verify_abi_v1_rc_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


abi_gate = _load_verify_abi()


class VerifyAbiV1RcTests(unittest.TestCase):
    def test_diff_snapshots_passes_on_exact_match(self) -> None:
        spec = abi_gate.SnapshotSpec(
            golden_name="sample.h",
            subcommand="export-h",
            source_rel="examples/resilient_export.fmx",
            required_substrings=("void fermix_trap_code(uint32_t trap_code);",),
        )
        content = b"/* header */\nvoid fermix_trap_code(uint32_t trap_code);\n"
        with tempfile.TemporaryDirectory() as td:
            golden_dir = Path(td)
            (golden_dir / "sample.h").write_bytes(content)
            errors = abi_gate.diff_snapshots({"sample.h": content}, golden_dir, (spec,))
            self.assertEqual(errors, [])

    def test_diff_snapshots_detects_byte_drift_with_unified_diff(self) -> None:
        spec = abi_gate.SnapshotSpec(
            golden_name="sample.h",
            subcommand="export-h",
            source_rel="examples/resilient_export.fmx",
            required_substrings=("void fermix_trap_code(uint32_t trap_code);",),
        )
        expected = b"/* header */\nvoid fermix_trap_code(uint32_t trap_code);\nint32_t foo(void);\n"
        drifted = b"/* header */\nvoid fermix_trap_code(uint32_t trap_code);\nint64_t foo(void);\n"
        with tempfile.TemporaryDirectory() as td:
            golden_dir = Path(td)
            (golden_dir / "sample.h").write_bytes(expected)
            errors = abi_gate.diff_snapshots({"sample.h": drifted}, golden_dir, (spec,))
            self.assertEqual(len(errors), 1)
            self.assertIn("ABI v1.0 RC golden snapshot mismatch", errors[0])
            self.assertIn("-int32_t foo(void);", errors[0])
            self.assertIn("+int64_t foo(void);", errors[0])

    def test_diff_snapshots_detects_missing_golden_file(self) -> None:
        spec = abi_gate.SnapshotSpec(
            golden_name="missing.h",
            subcommand="export-h",
            source_rel="examples/resilient_export.fmx",
        )
        with tempfile.TemporaryDirectory() as td:
            golden_dir = Path(td)
            errors = abi_gate.diff_snapshots({"missing.h": b"ok\n"}, golden_dir, (spec,))
            self.assertEqual(len(errors), 1)
            self.assertIn("missing golden snapshot file", errors[0])

    def test_diff_snapshots_detects_missing_required_contract_token(self) -> None:
        spec = abi_gate.SnapshotSpec(
            golden_name="sample.h",
            subcommand="export-h",
            source_rel="examples/resilient_export.fmx",
            required_substrings=("FMX_TRAP_OOB",),
        )
        payload = b"/* no trap macro */\n"
        with tempfile.TemporaryDirectory() as td:
            golden_dir = Path(td)
            (golden_dir / "sample.h").write_bytes(payload)
            errors = abi_gate.diff_snapshots({"sample.h": payload}, golden_dir, (spec,))
            self.assertEqual(len(errors), 1)
            self.assertIn("FMX_TRAP_OOB", errors[0])

    def test_diff_snapshots_detects_forbidden_private_field_leak(self) -> None:
        spec = abi_gate.SnapshotSpec(
            golden_name="resilient_export.h",
            subcommand="export-h",
            source_rel="examples/resilient_export.fmx",
            forbidden_substrings=("internal_flags",),
        )
        leaked = b"typedef struct Account { uint32_t internal_flags; } Account;\n"
        with tempfile.TemporaryDirectory() as td:
            golden_dir = Path(td)
            (golden_dir / "resilient_export.h").write_bytes(leaked)
            errors = abi_gate.diff_snapshots({"resilient_export.h": leaked}, golden_dir, (spec,))
            self.assertEqual(len(errors), 1)
            self.assertIn("internal_flags", errors[0])

    def test_repo_vwt_fmx1_signature_and_golden_files_exist(self) -> None:
        self.assertEqual(abi_gate.verify_vwt_fmx1_signature(ROOT), [])
        for spec in abi_gate.ABI_V1_RC_SNAPSHOTS:
            path = abi_gate.DEFAULT_GOLDEN_DIR / spec.golden_name
            self.assertTrue(path.is_file(), f"missing checked-in golden snapshot: {path}")

    def test_born_frozen_rejects_frozen_to_resilient_flip(self) -> None:
        baseline = "typedef struct Money {\n    int64_t cents;\n} Money;\n"
        candidate = "typedef struct Money Money;\n"
        errors = abi_gate.verify_born_frozen_compat(baseline, candidate)
        self.assertEqual(len(errors), 1)
        self.assertIn("Born Frozen violation", errors[0])
        self.assertIn("Money", errors[0])

    def test_born_frozen_rejects_resilient_to_frozen_flip(self) -> None:
        baseline = "typedef struct Account Account;\n"
        candidate = "typedef struct Account {\n    int64_t balance;\n} Account;\n"
        errors = abi_gate.verify_born_frozen_compat(baseline, candidate)
        self.assertEqual(len(errors), 1)
        self.assertIn("Born Frozen violation", errors[0])
        self.assertIn("Account", errors[0])

    def test_born_frozen_allows_unchanged_types(self) -> None:
        header = (
            "typedef struct Money {\n    int64_t cents;\n} Money;\n"
            "typedef struct Account Account;\n"
        )
        self.assertEqual(abi_gate.verify_born_frozen_compat(header, header), [])


if __name__ == "__main__":
    unittest.main()
