#!/usr/bin/env python3
"""Contract tests for `.github/ci-routes.json` and org `ci-route` wiring in `.github/workflows/ci.yml`."""

from __future__ import annotations

import fnmatch
import json
import re
import subprocess
import unittest
from functools import cache
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / ".github" / "ci-routes.json"
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
SSOT_MANIFEST_PATH = REPO_ROOT / "ssot" / "manifest.json"
REMOVED_LOCAL_ROUTER = REPO_ROOT / "scripts" / "ci_router.py"

LEAF_LANES: tuple[str, ...] = (
    "tools_fmt",
    "tools_full",
    "tools_lsp",
    "tools_pkg",
    "editor_vscode",
    "native_backend",
    "scripts_leaf",
)

REQUIRED_LANES: tuple[str, ...] = (
    "governance",
    "compiler_bootstrap",
    "abi_and_examples",
    "stress_and_asm",
    "lean_formal",
    *LEAF_LANES,
)


def _normalize(raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _match_pattern(path: str, pattern: str) -> bool:
    p_parts = tuple(_normalize(path).split("/"))
    g_parts = tuple(_normalize(pattern).split("/"))

    @cache
    def _match(p_idx: int, g_idx: int) -> bool:
        if g_idx == len(g_parts):
            return p_idx == len(p_parts)
        token = g_parts[g_idx]
        if token == "**":
            return _match(p_idx, g_idx + 1) or (p_idx < len(p_parts) and _match(p_idx + 1, g_idx))
        if p_idx == len(p_parts):
            return False
        return fnmatch.fnmatchcase(p_parts[p_idx], token) and _match(p_idx + 1, g_idx + 1)

    return _match(0, 0)


def _evaluate_org_ci_route_contract(
    manifest: dict[str, Any],
    *,
    event: str,
    files: list[str] | None = None,
) -> dict[str, Any]:
    """Mirror of `fermix-lang/.github/.github/actions/ci-route` fail-closed contract."""
    lanes_cfg: dict[str, dict[str, Any]] = manifest["lanes"]
    all_true = {lane: True for lane in lanes_cfg}
    always_full_events = set(manifest.get("always_full_events", []))
    always_full_paths = list(manifest.get("always_full_paths", []))
    known_top = set(manifest.get("known_top_level_paths", []))
    docs_events = set(manifest.get("docs_only_routable_events", []))
    docs_patterns = list(manifest.get("docs_only_patterns", []))
    is_docs_candidate = bool(event and event in docs_events and docs_patterns)

    if not event or (event in always_full_events and not is_docs_candidate):
        return {"mode": "full", "lanes": all_true, "reason": f"event '{event}' requires full CI"}

    changed = [_normalize(f) for f in (files or []) if _normalize(f)]
    if not changed:
        return {"mode": "full", "lanes": all_true, "reason": "empty changed files (fail-closed)"}

    for path in changed:
        for pat in always_full_paths:
            if _match_pattern(path, pat):
                return {"mode": "full", "lanes": all_true, "reason": f"always_full_paths '{pat}'"}

    if known_top:
        for path in changed:
            top = path.split("/", 1)[0]
            if top not in known_top:
                return {"mode": "full", "lanes": all_true, "reason": f"unknown top-level '{top}'"}

    if is_docs_candidate:
        non_doc = next(
            (p for p in changed if not any(_match_pattern(p, pat) for pat in docs_patterns)),
            None,
        )
        if non_doc is None:
            return {
                "mode": "merge-group-docs-only",
                "lanes": {
                    k: bool(cfg.get("always_run", False)) or bool(cfg.get("always", False))
                    for k, cfg in lanes_cfg.items()
                },
                "reason": f"docs-only {event}",
            }
        if event in always_full_events:
            return {"mode": "full", "lanes": all_true, "reason": f"non-docs '{non_doc}'"}

    return {
        "mode": "pr-routed",
        "lanes": {
            k: (
                True
                if bool(cfg.get("always_run", False)) or bool(cfg.get("always", False))
                else any(_match_pattern(p, pat) for p in changed for pat in cfg.get("patterns", []))
            )
            for k, cfg in lanes_cfg.items()
        },
        "reason": f"routed {len(changed)} file(s)",
    }


class TestCIManifestRouter(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    def test_manifest_schema_and_existing_paths(self) -> None:
        self.assertEqual(self.manifest["schema"], "fermix-ci-routes-v1")
        self.assertFalse(REMOVED_LOCAL_ROUTER.exists(), "redundant scripts/ci_router.py must stay removed")
        for ev in ("push", "merge_group", "workflow_dispatch"):
            self.assertIn(ev, self.manifest["always_full_events"])
        for ev in ("pull_request", "merge_group"):
            self.assertIn(ev, self.manifest["docs_only_routable_events"])
        self.assertTrue(self.manifest["docs_only_patterns"])

        for req_path in (
            ".github/ci-routes.json",
            ".github/workflows/ci.yml",
        ):
            self.assertIn(req_path, self.manifest["always_full_paths"])
            self.assertTrue(
                (REPO_ROOT / req_path).exists(),
                f"always_full_paths entry does not exist: {req_path}",
            )
        self.assertNotIn("scripts/ci_router.py", self.manifest["always_full_paths"])

        known = set(self.manifest["known_top_level_paths"])
        git_proc = subprocess.run(
            ["git", "ls-tree", "--name-only", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        if git_proc.returncode == 0:
            tracked_top = {line.strip() for line in git_proc.stdout.splitlines() if line.strip()}
            self.assertEqual(tracked_top - known, set())
            truly_stale = {p for p in (known - tracked_top) if not (REPO_ROOT / p).exists()}
            self.assertEqual(truly_stale, set())

        for lane_name in REQUIRED_LANES:
            self.assertIn(lane_name, self.manifest["lanes"])
            for pat in self.manifest["lanes"][lane_name].get("patterns", []):
                if pat.endswith("/**"):
                    self.assertTrue((REPO_ROOT / pat[: -len("/**")]).exists(), pat)
                elif any(ch in pat for ch in ("*", "?", "[")):
                    self.assertTrue(list(REPO_ROOT.glob(pat)), pat)
                else:
                    self.assertTrue((REPO_ROOT / pat).exists(), pat)

    def test_every_lane_declares_valid_tier(self) -> None:
        valid_tiers = {"root", "leaf"}
        expected_tiers = {
            "governance": "root",
            "compiler_bootstrap": "root",
            "abi_and_examples": "root",
            "stress_and_asm": "root",
            "lean_formal": "root",
            **{lane: "leaf" for lane in LEAF_LANES},
        }
        lanes = self.manifest["lanes"]
        for lane_name, cfg in lanes.items():
            self.assertIn("tier", cfg, f"Lane {lane_name!r} missing required 'tier' field")
            self.assertIn(
                cfg["tier"],
                valid_tiers,
                f"Lane {lane_name!r} has invalid tier {cfg['tier']!r}; expected one of {sorted(valid_tiers)}",
            )
        for lane_name, expected in expected_tiers.items():
            self.assertEqual(
                lanes[lane_name]["tier"],
                expected,
                f"Lane {lane_name!r} expected tier {expected!r}",
            )

    def test_leaf_lanes_are_pairwise_disjoint_and_cover_tools_and_editors(self) -> None:
        lanes = self.manifest["lanes"]
        leaf_lanes = {name: cfg for name, cfg in lanes.items() if cfg.get("tier") == "leaf"}
        self.assertEqual(set(leaf_lanes.keys()), set(LEAF_LANES))

        prefixes: list[tuple[str, str]] = []
        for lane_name, cfg in leaf_lanes.items():
            self.assertTrue(cfg.get("patterns"), f"Leaf lane {lane_name!r} must define patterns")
            for pat in cfg["patterns"]:
                norm = _normalize(pat)
                prefix = norm.removesuffix("/**")
                prefixes.append((lane_name, prefix.rstrip("/")))

        for i, (lane_a, pref_a) in enumerate(prefixes):
            for lane_b, pref_b in prefixes[i + 1 :]:
                if lane_a == lane_b:
                    continue
                self.assertFalse(
                    pref_a == pref_b
                    or pref_a.startswith(f"{pref_b}/")
                    or pref_b.startswith(f"{pref_a}/"),
                    f"Leaf lanes {lane_a!r} ({pref_a!r}) and {lane_b!r} ({pref_b!r}) overlap",
                )

        # Every subdirectory under tools/ and editors/ must map to exactly one leaf lane.
        for parent in ("tools", "editors"):
            parent_dir = REPO_ROOT / parent
            subdirs = sorted(p for p in parent_dir.iterdir() if p.is_dir())
            self.assertTrue(subdirs, f"Expected subdirectories under {parent}/")
            for subdir in subdirs:
                sample = f"{parent}/{subdir.name}/README.md"
                matched = [
                    lane_name
                    for lane_name, cfg in leaf_lanes.items()
                    if any(_match_pattern(sample, pat) for pat in cfg["patterns"])
                ]
                self.assertEqual(
                    len(matched),
                    1,
                    f"Expected exactly 1 leaf lane for {sample!r}, got {matched}",
                )

    def test_push_and_workflow_dispatch_force_full(self) -> None:
        for event in ("push", "workflow_dispatch"):
            res = _evaluate_org_ci_route_contract(self.manifest, event=event, files=["README.md"])
            self.assertEqual(res["mode"], "full")
            self.assertTrue(all(res["lanes"].values()), f"{event} must enable all lanes")

    def test_merge_group_docs_only_fast_path_and_fail_closed_specs(self) -> None:
        docs_res = _evaluate_org_ci_route_contract(
            self.manifest,
            event="merge_group",
            files=["README.md", "docs/STAGE0_FREEZE.md"],
        )
        self.assertEqual(docs_res["mode"], "merge-group-docs-only")
        self.assertEqual(
            docs_res["lanes"],
            {
                "governance": True,
                "compiler_bootstrap": False,
                "abi_and_examples": False,
                "stress_and_asm": False,
                "lean_formal": False,
                **{lane: False for lane in LEAF_LANES},
            },
        )
        for critical in (".github/ci-routes.json", "bootstrap/stage1/src/cli.fmx"):
            full_res = _evaluate_org_ci_route_contract(
                self.manifest,
                event="merge_group",
                files=[critical],
            )
            self.assertEqual(full_res["mode"], "full", f"merge_group on {critical} must fail-closed")
            self.assertTrue(all(full_res["lanes"].values()))

    def test_docs_only_pr_runs_only_governance(self) -> None:
        res = _evaluate_org_ci_route_contract(
            self.manifest,
            event="pull_request",
            files=["README.md", "docs/STAGE0_FREEZE.md"],
        )
        self.assertEqual(res["mode"], "merge-group-docs-only")
        self.assertEqual(
            res["lanes"],
            {
                "governance": True,
                "compiler_bootstrap": False,
                "abi_and_examples": False,
                "stress_and_asm": False,
                "lean_formal": False,
                **{lane: False for lane in LEAF_LANES},
            },
        )

    def test_docs_abi_and_spec_pr_use_docs_only_fast_path(self) -> None:
        for spec_file in ("docs/abi.md", "SPEC.md"):
            res = _evaluate_org_ci_route_contract(
                self.manifest,
                event="pull_request",
                files=[spec_file],
            )
            self.assertEqual(
                res["mode"],
                "merge-group-docs-only",
                f"{spec_file} should use docs-only fast path",
            )
            self.assertTrue(res["lanes"]["governance"])
            self.assertFalse(res["lanes"]["compiler_bootstrap"])
            self.assertFalse(res["lanes"]["abi_and_examples"])
            self.assertFalse(res["lanes"]["lean_formal"])

    def test_leaf_lane_path_routing_isolation(self) -> None:
        # Evaluate path-based PR routing with docs_only_routable_events restricted to
        # merge_group to verify the manifest's disjoint leaf lane patterns independently
        # of the pinned org ci-route action's non-docs fail-closed behavior.
        pr_routed_manifest = {
            **self.manifest,
            "docs_only_routable_events": ["merge_group"],
        }
        cases = (
            ("tools/fermix-fmt/fermix_fmt.fmx", "tools_fmt"),
            ("tools/fermix-full/fermix_full.c", "tools_full"),
            ("tools/fermix-lsp/fermix_lsp.fmx", "tools_lsp"),
            ("tools/fermix-pkg/fermix_pkg.py", "tools_pkg"),
            ("editors/vscode-fermix/package.json", "editor_vscode"),
            ("backends/native/elf64_direct.fmx", "native_backend"),
            ("scripts/trae_hook_guard.py", "scripts_leaf"),
            ("scripts/run_fuzz_perf.py", "scripts_leaf"),
        )
        for sample_path, expected_leaf in cases:
            res = _evaluate_org_ci_route_contract(
                pr_routed_manifest,
                event="pull_request",
                files=[sample_path],
            )
            self.assertEqual(res["mode"], "pr-routed")
            self.assertEqual(
                res["lanes"],
                {
                    "governance": True,
                    "compiler_bootstrap": False,
                    "abi_and_examples": False,
                    "stress_and_asm": False,
                    "lean_formal": False,
                    **{lane: (lane == expected_leaf) for lane in LEAF_LANES},
                },
                f"Unexpected lane routing for {sample_path}",
            )

    def test_stage1_compiler_pr_enables_compiler_abi_stress_lean(self) -> None:
        pr_routed_manifest = {
            **self.manifest,
            "docs_only_routable_events": ["merge_group"],
        }
        res = _evaluate_org_ci_route_contract(
            pr_routed_manifest,
            event="pull_request",
            files=["bootstrap/stage1/src/emit_c23.fmx"],
        )
        self.assertEqual(res["mode"], "pr-routed")
        self.assertEqual(
            res["lanes"],
            {
                "governance": True,
                "compiler_bootstrap": True,
                "abi_and_examples": True,
                "stress_and_asm": True,
                "lean_formal": True,
                **{lane: False for lane in LEAF_LANES},
            },
        )

    def test_stage1_and_unit_tests_pr_skips_leaf_lanes(self) -> None:
        pr_routed_manifest = {
            **self.manifest,
            "docs_only_routable_events": ["merge_group"],
        }
        # Combined Stage-1 + unit test PR must not trigger leaf lanes.
        res = _evaluate_org_ci_route_contract(
            pr_routed_manifest,
            event="pull_request",
            files=["bootstrap/stage1/src/checker.fmx", "tests/test_example.py"],
        )
        self.assertEqual(res["mode"], "pr-routed")
        self.assertTrue(res["lanes"]["governance"])
        self.assertTrue(res["lanes"]["compiler_bootstrap"])
        self.assertTrue(res["lanes"]["abi_and_examples"])
        self.assertTrue(res["lanes"]["stress_and_asm"])
        self.assertTrue(res["lanes"]["lean_formal"])
        self.assertFalse(res["lanes"]["native_backend"])
        self.assertFalse(res["lanes"]["tools_fmt"])
        for leaf in LEAF_LANES:
            self.assertFalse(res["lanes"][leaf], f"Unexpected leaf lane {leaf} enabled")

        # Non-golden unit test PR alone routes to compiler_bootstrap only (+ governance).
        unit_res = _evaluate_org_ci_route_contract(
            pr_routed_manifest,
            event="pull_request",
            files=["tests/test_example.py"],
        )
        self.assertEqual(unit_res["mode"], "pr-routed")
        self.assertEqual(
            unit_res["lanes"],
            {
                "governance": True,
                "compiler_bootstrap": True,
                "abi_and_examples": False,
                "stress_and_asm": False,
                "lean_formal": False,
                **{lane: False for lane in LEAF_LANES},
            },
        )

        # Golden ABI test files still trigger abi_and_examples.
        golden_res = _evaluate_org_ci_route_contract(
            pr_routed_manifest,
            event="pull_request",
            files=["tests/abi_v1_rc_golden/sample.fmx"],
        )
        self.assertEqual(golden_res["mode"], "pr-routed")
        self.assertTrue(golden_res["lanes"]["abi_and_examples"])
        self.assertFalse(golden_res["lanes"]["native_backend"])
        self.assertFalse(golden_res["lanes"]["tools_fmt"])

    def test_always_full_path_forces_full(self) -> None:
        for full_path in (
            ".github/ci-routes.json",
            ".github/workflows/ci.yml",
            "scripts/verify-governance.py",
            "scripts/run_tests_parallel.py",
            "scripts/verify_examples.py",
            "install.sh",
        ):
            res = _evaluate_org_ci_route_contract(
                self.manifest,
                event="pull_request",
                files=[full_path],
            )
            self.assertEqual(res["mode"], "full", f"{full_path} must force full mode")
            self.assertTrue(all(res["lanes"].values()))

    def test_new_syntax_gate_script_routes_without_heavy_compiler_or_lean_lanes(self) -> None:
        res = _evaluate_org_ci_route_contract(
            self.manifest,
            event="pull_request",
            files=["scripts/verify-new-syntax-gate.py"],
        )
        self.assertEqual(res["mode"], "pr-routed")
        self.assertTrue(res["lanes"]["governance"])
        self.assertTrue(res["lanes"]["scripts_leaf"])
        self.assertFalse(res["lanes"]["lean_formal"])
        self.assertFalse(res["lanes"]["abi_and_examples"])
        self.assertFalse(res["lanes"]["stress_and_asm"])
        self.assertFalse(res["lanes"]["compiler_bootstrap"])

    def test_unknown_top_level_path_fails_closed_full(self) -> None:
        res = _evaluate_org_ci_route_contract(
            self.manifest,
            event="pull_request",
            files=["new_dir/foo.txt"],
        )
        self.assertEqual(res["mode"], "full")
        self.assertIn("new_dir", res["reason"])
        self.assertTrue(all(res["lanes"].values()))

    def test_empty_files_fails_closed_full(self) -> None:
        res = _evaluate_org_ci_route_contract(
            self.manifest,
            event="pull_request",
            files=None,
        )
        self.assertEqual(res["mode"], "full")
        self.assertTrue(all(res["lanes"].values()))

    def test_ci_workflow_invokes_org_ci_route_and_preserves_required_job_names(self) -> None:
        ci_text = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
        ssot = json.loads(SSOT_MANIFEST_PATH.read_text(encoding="utf-8"))
        org_sha = ssot["pins"]["org_github_workflow_sha"]

        self.assertNotIn("scripts/ci_router.py", ci_text)
        self.assertNotIn("tools_and_editor", ci_text)
        self.assertIn(
            f"uses: fermix-lang/.github/.github/actions/ci-route@{org_sha}",
            ci_text,
        )
        self.assertIn(
            "docs_only: ${{ steps.route.outputs.mode == 'merge-group-docs-only' }}",
            ci_text,
        )
        for lane in REQUIRED_LANES:
            self.assertIn(
                f"{lane}: ${{{{ fromJSON(steps.route.outputs.lanes-json).{lane} }}}}",
                ci_text,
                f"Missing lane output mapping for {lane}",
            )
        for required_name in (
            "name: CI Manifest Route",
            "name: Governance, Format & Clippy",
            "name: Lean 4.36 Triple-Check Gate",
            "name: Test Matrix (${{ matrix.os }})",
        ):
            self.assertIn(
                required_name,
                ci_text,
                f"Required job display name missing from ci.yml: {required_name}",
            )
        for job_id in ("governance-and-lint", "lean-triple-check", "test-matrix-core"):
            m = re.search(
                rf"(?m)^  {re.escape(job_id)}:\n(.*?)(?=^  [a-zA-Z0-9_-]+:|\Z)",
                ci_text,
                re.DOTALL,
            )
            self.assertIsNotNone(m, f"Job {job_id!r} not found in ci.yml")
            job_block = m.group(1)
            steps_idx = job_block.find("\n    steps:")
            self.assertGreater(steps_idx, 0)
            header = job_block[:steps_idx]
            self.assertNotRegex(
                header,
                r"(?m)^    if:",
                f"Job {job_id!r} must not have a job-level `if:` skip (breaks Rulesets)",
            )
        m_gate = re.search(
            r"(?m)^  test-matrix:\n(.*?)(?=^  [a-zA-Z0-9_-]+:|\Z)",
            ci_text,
            re.DOTALL,
        )
        self.assertIsNotNone(m_gate, "Aggregator job 'test-matrix' not found in ci.yml")
        gate_header = m_gate.group(1)[: m_gate.group(1).find("\n    steps:")]
        self.assertIn("needs: [route, governance-and-lint, test-matrix-core, test-shards-ubuntu]", gate_header)
        self.assertIn("if: always()", gate_header)


if __name__ == "__main__":
    unittest.main()
