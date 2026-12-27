"""Contract tests for .github/workflows/domino-leaf-batch.yml."""

from __future__ import annotations

import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "domino-leaf-batch.yml"
MANIFEST_PATH = ROOT / "ssot" / "manifest.json"
CI_ROUTES_PATH = ROOT / ".github" / "ci-routes.json"
GOVERNANCE_PATH = ROOT / "scripts" / "verify-governance.py"


def _load_governance_module():
    spec = importlib.util.spec_from_file_location("verify_governance", GOVERNANCE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _parse_yaml_with_fallback(text: str) -> dict | None:
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        return None
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise AssertionError(f"Expected YAML mapping at top level, got {type(data).__name__}")
    return data


class DominoLeafBatchWorkflowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.assertTrue(WORKFLOW_PATH.is_file(), f"Missing {WORKFLOW_PATH}")
        self.text = WORKFLOW_PATH.read_text(encoding="utf-8")
        self.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.expected_sha = self.manifest["pins"]["org_github_workflow_sha"]
        self.assertRegex(self.expected_sha, r"^[0-9a-f]{40}$")
        self.parsed = _parse_yaml_with_fallback(self.text)

    def test_yaml_parses_and_has_expected_structure(self) -> None:
        if self.parsed is not None:
            on_block = self.parsed.get("on", self.parsed.get(True))
            self.assertIsInstance(on_block, dict)
            self.assertNotIn("schedule", on_block)
            self.assertIn("workflow_dispatch", on_block)
            self.assertNotIn("pull_request_target", on_block)
            self.assertEqual(self.parsed.get("permissions"), {"contents": "read"})
            concurrency = self.parsed.get("concurrency")
            self.assertIsInstance(concurrency, dict)
            self.assertEqual(concurrency.get("group"), "domino-leaf-batch")
            self.assertIs(concurrency.get("cancel-in-progress"), False)

            jobs = self.parsed.get("jobs")
            self.assertIsInstance(jobs, dict)
            self.assertIn("leaf-batch", jobs)
            job = jobs["leaf-batch"]
            self.assertEqual(
                job.get("permissions"),
                {
                    "contents": "write",
                    "pull-requests": "write",
                    "actions": "write",
                },
            )
            self.assertEqual(
                job.get("uses"),
                f"fermix-lang/.github/.github/workflows/_reusable-domino-leaf-batch.yml@{self.expected_sha}",
            )
            with_block = job.get("with")
            self.assertIsInstance(with_block, dict)
            self.assertEqual(with_block.get("base_branch"), "main")
            self.assertEqual(with_block.get("ci_workflow"), "ci.yml")
            self.assertEqual(with_block.get("max_batch_size"), 4)
            self.assertEqual(with_block.get("ci_routes_path"), ".github/ci-routes.json")
            self.assertEqual(with_block.get("control_plane_ref"), self.expected_sha)
            secrets_block = job.get("secrets")
            self.assertIsInstance(secrets_block, dict)
            self.assertIn("ci_bot_token", secrets_block)
        else:
            # Stdlib fallback checks when PyYAML is not installed.
            self.assertNotIn("schedule:", self.text)
            self.assertIn("workflow_dispatch:", self.text)
            self.assertNotIn("pull_request_target", self.text)
            self.assertRegex(self.text, r"(?m)^permissions:\s*\n  contents: read\s*$")
            self.assertRegex(self.text, r"(?m)^concurrency:\s*\n  group: domino-leaf-batch\s*\n  cancel-in-progress: false\s*$")

    def test_uses_and_control_plane_ref_sha_pinned(self) -> None:
        expected_uses = (
            f"uses: fermix-lang/.github/.github/workflows/_reusable-domino-leaf-batch.yml"
            f"@{self.expected_sha}"
        )
        self.assertIn(expected_uses, self.text)
        cp_matches = re.findall(r"(?m)^\s*control_plane_ref:\s*([^\s#]+)\s*$", self.text)
        self.assertEqual(cp_matches, [self.expected_sha])
        self.assertIn("ci_bot_token: ${{ secrets.CI_BOT_TOKEN || secrets.FERMIX_ORG_SYNC_TOKEN }}", self.text)

    def test_referenced_files_exist(self) -> None:
        self.assertTrue(CI_ROUTES_PATH.is_file())
        self.assertTrue((ROOT / ".github" / "workflows" / "ci.yml").is_file())

    def test_registered_in_org_pinned_workflows(self) -> None:
        gov = _load_governance_module()
        self.assertIn(".github/workflows/domino-leaf-batch.yml", gov.ORG_PINNED_WORKFLOWS)
        errors = gov.check_ssot_manifest_sync(ROOT)
        domino_errors = [e for e in errors if "domino-leaf-batch.yml" in e]
        self.assertEqual(domino_errors, [])


if __name__ == "__main__":
    unittest.main()
