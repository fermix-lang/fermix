"""Unit tests for decoupled Stage-1 bootstrap, seed refresh, no-seed governance, and CI wiring."""

from __future__ import annotations

import importlib.util
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load_script(name: str, rel_path: str) -> ModuleType:
    script = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bootstrap = _load_script("verify_bootstrap_seed_test", "scripts/verify-bootstrap.py")
governance = _load_script("verify_governance_seed_test", "scripts/verify-governance.py")


class DecoupledAndRefreshCliTests(unittest.TestCase):
    def test_parse_args_supports_decoupled_alias_and_refresh_seed(self) -> None:
        args_decoupled = bootstrap.parse_args(["--decoupled"])
        self.assertTrue(args_decoupled.decoupled)
        self.assertFalse(args_decoupled.refresh_seed)
        self.assertFalse(args_decoupled.with_stage0)

        args_alias = bootstrap.parse_args(["--allow-seed-drift"])
        self.assertTrue(args_alias.decoupled)
        self.assertFalse(args_alias.refresh_seed)

        args_refresh = bootstrap.parse_args(["--refresh-seed"])
        self.assertTrue(args_refresh.refresh_seed)
        self.assertFalse(args_refresh.decoupled)

    def test_parse_args_rejects_conflicting_modes(self) -> None:
        for bad_argv in (
            ["--decoupled", "--refresh-seed"],
            ["--decoupled", "--with-stage0"],
            ["--refresh-seed", "--with-stage0"],
        ):
            with self.subTest(argv=bad_argv), self.assertRaises(SystemExit):
                bootstrap.parse_args(bad_argv)

    def test_main_routes_decoupled_and_refresh_seed(self) -> None:
        with (
            mock.patch.object(bootstrap, "find_c_compiler", return_value="gcc"),
            mock.patch.object(bootstrap, "verify_from_seed", return_value=0) as seed_mock,
            mock.patch.object(bootstrap, "verify_decoupled", return_value=0) as dec_mock,
            mock.patch.object(bootstrap, "refresh_seed", return_value=0) as ref_mock,
        ):
            self.assertEqual(bootstrap.main(["--decoupled"]), 0)
            self.assertEqual(bootstrap.main(["--allow-seed-drift"]), 0)
            self.assertEqual(dec_mock.call_count, 2)
            seed_mock.assert_not_called()
            ref_mock.assert_not_called()

            self.assertEqual(bootstrap.main(["--refresh-seed"]), 0)
            ref_mock.assert_called_once()
            seed_mock.assert_not_called()


class DecoupledAndRefreshExecutionTests(unittest.TestCase):
    def _setup_fake_repo(self, base: Path, seed_bytes: bytes = b"/* old seed */\n") -> tuple[Path, Path]:
        seed = base / "bootstrap" / "seed" / "fermix1.c"
        src = base / "bootstrap" / "stage1" / "fermix1.fmx"
        std_c = base / "runtime" / "fermix_std.c"
        seed.parent.mkdir(parents=True, exist_ok=True)
        src.parent.mkdir(parents=True, exist_ok=True)
        std_c.parent.mkdir(parents=True, exist_ok=True)
        seed.write_bytes(seed_bytes)
        src.write_text("fn main() -> i32 { return 0 }\n", encoding="utf-8")
        std_c.write_text("/* std */\n", encoding="utf-8")
        return seed, src

    def test_verify_decoupled_succeeds_with_seed_drift_and_exports_stage3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _seed, src = self._setup_fake_repo(root, seed_bytes=b"/* stale seed v1 */\n")
            out_stage1 = root / "out" / "fermix1_bin"
            outputs = {
                "stage2.c": b"/* stage2 intermediate */\n",
                "stage3.c": b"/* stage3 fixed point */\n",
                "stage4.c": b"/* stage3 fixed point */\n",
            }
            called_cmds: list[list[str]] = []

            def fake_run(cmd: list[str], cwd: Path | None = None, check: bool = False) -> mock.Mock:
                called_cmds.append(cmd)
                if cmd[0] == "gcc":
                    out_idx = cmd.index("-o") + 1
                    Path(cmd[out_idx]).write_bytes(b"ELF_BIN_SMALL")
                else:
                    out_path = Path(cmd[2])
                    out_path.write_bytes(outputs[out_path.name])
                return mock.Mock(returncode=0)

            with (
                mock.patch.object(bootstrap, "detect_c23_std_flag", return_value="-std=c23"),
                mock.patch.object(bootstrap.subprocess, "run", side_effect=fake_run),
                mock.patch.object(bootstrap.shutil, "which", return_value=None),
                mock.patch.object(bootstrap, "verify_stage1_suite") as suite_mock,
            ):
                rc = bootstrap.verify_decoupled(
                    root, src, "gcc", "", run_full_suite=True, out_stage1=out_stage1
                )

            self.assertEqual(rc, 0)
            self.assertTrue(out_stage1.is_file())
            self.assertEqual(out_stage1.read_bytes(), b"ELF_BIN_SMALL")
            suite_mock.assert_called_once()
            self.assertEqual(suite_mock.call_args.args[1].name, "stage3")
            self.assertEqual(len(called_cmds), 6)

    def test_verify_decoupled_fails_when_stage3_and_stage4_diverge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _seed, src = self._setup_fake_repo(root)
            outputs = {
                "stage2.c": b"/* stage2 */\n",
                "stage3.c": b"/* stage3 A */\n",
                "stage4.c": b"/* stage4 B (diverged) */\n",
            }

            def fake_run(cmd: list[str], cwd: Path | None = None, check: bool = False) -> mock.Mock:
                if cmd[0] == "gcc":
                    Path(cmd[cmd.index("-o") + 1]).write_bytes(b"BIN")
                else:
                    out_path = Path(cmd[2])
                    out_path.write_bytes(outputs[out_path.name])
                return mock.Mock(returncode=0)

            with (
                mock.patch.object(bootstrap, "detect_c23_std_flag", return_value="-std=c23"),
                mock.patch.object(bootstrap.subprocess, "run", side_effect=fake_run),
                mock.patch.object(bootstrap.shutil, "which", return_value=None),
                mock.patch.object(bootstrap, "verify_stage1_suite") as suite_mock,
            ):
                rc = bootstrap.verify_decoupled(root, src, "gcc", "", run_full_suite=True)

            self.assertEqual(rc, 1)
            suite_mock.assert_not_called()

    def test_refresh_seed_atomically_updates_seed_and_verifies_from_seed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            seed, src = self._setup_fake_repo(root, seed_bytes=b"/* stale seed */\n")
            fixed_point_bytes = b"/* fresh fixed point c23 */\n"
            outputs = {
                "stage2.c": b"/* intermediate */\n",
                "stage3.c": fixed_point_bytes,
                "stage4.c": fixed_point_bytes,
            }

            def fake_run(cmd: list[str], cwd: Path | None = None, check: bool = False) -> mock.Mock:
                if cmd[0] == "gcc":
                    Path(cmd[cmd.index("-o") + 1]).write_bytes(b"BIN")
                else:
                    out_path = Path(cmd[2])
                    out_path.write_bytes(outputs[out_path.name])
                return mock.Mock(returncode=0)

            with (
                mock.patch.object(bootstrap, "detect_c23_std_flag", return_value="-std=c23"),
                mock.patch.object(bootstrap.subprocess, "run", side_effect=fake_run),
                mock.patch.object(bootstrap.shutil, "which", return_value=None),
                mock.patch.object(bootstrap, "verify_from_seed", return_value=0) as verify_seed_mock,
            ):
                rc = bootstrap.refresh_seed(root, src, "gcc", "", run_full_suite=True)

            self.assertEqual(rc, 0)
            self.assertEqual(seed.read_bytes(), fixed_point_bytes)
            self.assertEqual(sorted(p.name for p in seed.parent.iterdir()), ["fermix1.c"])
            verify_seed_mock.assert_called_once()

    def test_refresh_seed_leaves_seed_untouched_on_fixed_point_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            original_seed = b"/* untouched original seed */\n"
            seed, src = self._setup_fake_repo(root, seed_bytes=original_seed)
            outputs = {
                "stage2.c": b"/* s2 */\n",
                "stage3.c": b"/* s3 */\n",
                "stage4.c": b"/* s4 mismatch */\n",
            }

            def fake_run(cmd: list[str], cwd: Path | None = None, check: bool = False) -> mock.Mock:
                if cmd[0] == "gcc":
                    Path(cmd[cmd.index("-o") + 1]).write_bytes(b"BIN")
                else:
                    out_path = Path(cmd[2])
                    out_path.write_bytes(outputs[out_path.name])
                return mock.Mock(returncode=0)

            with (
                mock.patch.object(bootstrap, "detect_c23_std_flag", return_value="-std=c23"),
                mock.patch.object(bootstrap.subprocess, "run", side_effect=fake_run),
                mock.patch.object(bootstrap.shutil, "which", return_value=None),
                mock.patch.object(bootstrap, "verify_from_seed", return_value=0) as verify_seed_mock,
            ):
                rc = bootstrap.refresh_seed(root, src, "gcc", "", run_full_suite=True)

            self.assertEqual(rc, 1)
            self.assertEqual(seed.read_bytes(), original_seed)
            verify_seed_mock.assert_not_called()


class SeedGovernanceGuardTests(unittest.TestCase):
    VALID_BODY = (
        "<details>\n<summary>简体中文</summary>\n\n测试变更。\n\n</details>\n\n"
        "## Summary\n\nTest change.\n\n"
        "Tracking: none\n\n"
        "## Verification\n\n- [x] Verified\n"
    )

    def test_pr_metadata_blocks_seed_edit_without_break_glass_label(self) -> None:
        env = {
            "PR_TITLE": "feat(stage1): add optimizer pass",
            "PR_BODY": self.VALID_BODY,
            "PR_CHANGED_FILES": "bootstrap/stage1/src/emit_c23.fmx\nbootstrap/seed/fermix1.c",
            "PR_LABELS": "enhancement,ci",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            errors = governance.check_pr_metadata()
        self.assertEqual(len(errors), 1)
        self.assertIn("bootstrap/seed/fermix1.c", errors[0])
        self.assertIn("seed-break-glass", errors[0])
        self.assertIn("track:no-seed", errors[0])

    def test_pr_metadata_allows_seed_edit_with_break_glass_label(self) -> None:
        env = {
            "PR_TITLE": "chore(seed): refresh bootstrap/seed/fermix1.c",
            "PR_BODY": self.VALID_BODY,
            "PR_CHANGED_FILES": "bootstrap/seed/fermix1.c",
            "PR_LABELS": "chore,seed-break-glass",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            errors = governance.check_pr_metadata()
        self.assertEqual(errors, [])

    def test_pr_metadata_allows_non_seed_pr_and_empty_changed_files(self) -> None:
        for changed in ("", "bootstrap/stage1/src/checker.fmx,tests/test_seed_refresh_automation.py"):
            env = {
                "PR_TITLE": "feat(stage1): checker update",
                "PR_BODY": self.VALID_BODY,
                "PR_CHANGED_FILES": changed,
                "PR_LABELS": "",
            }
            with self.subTest(changed=changed), mock.patch.dict(os.environ, env, clear=False):
                self.assertEqual(governance.check_pr_metadata(), [])


class SeedRefreshWorkflowTests(unittest.TestCase):
    def test_seed_refresh_workflow_meets_governance_and_contract(self) -> None:
        wf_path = ROOT / ".github" / "workflows" / "seed-refresh.yml"
        self.assertTrue(wf_path.is_file(), "Missing .github/workflows/seed-refresh.yml")
        text = wf_path.read_text(encoding="utf-8")

        errors = governance.check_actions_sha_pinning(ROOT, skip_pin_check=True)
        seed_errors = [e for e in errors if "seed-refresh.yml" in e]
        self.assertEqual(seed_errors, [])

        self.assertNotIn("  push:", text)
        self.assertNotIn("bootstrap/stage1/**", text)
        self.assertIn("schedule:", text)
        self.assertIn('cron: "30 20 * * *"', text)
        self.assertIn("release:", text)
        self.assertIn("types: [published]", text)
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("group: seed-refresh-main", text)
        self.assertIn("cancel-in-progress: true", text)
        self.assertIn("contents: write", text)
        self.assertIn("issues: write", text)
        self.assertIn("pull-requests: write", text)
        self.assertIn("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", text)
        self.assertIn("persist-credentials: false", text)
        self.assertIn("python3 scripts/verify-bootstrap.py --refresh-seed", text)
        self.assertIn("git diff --quiet bootstrap/seed/fermix1.c", text)
        self.assertIn("chore/seed-refresh", text)
        self.assertIn("chore(seed): refresh bootstrap/seed/fermix1.c", text)
        self.assertIn("gh label create seed-break-glass", text)
        self.assertIn("--label seed-break-glass", text)
        self.assertIn("--add-label seed-break-glass", text)
        self.assertIn("secrets.FERMIX_ORG_SYNC_TOKEN || secrets.GITHUB_TOKEN", text)
        self.assertIn("git fetch origin chore/seed-refresh || true", text)
        self.assertIn("git push --force-with-lease origin chore/seed-refresh", text)
        self.assertNotIn("git push --force ", text)
        self.assertIn("::warning::", text)
        self.assertIn("gh pr merge", text)
        self.assertIn("--auto --squash", text)

        m = re.search(r"cat <<EOF > /tmp/seed_refresh_pr_body\.md\n(.*?)\n\s*EOF", text, re.DOTALL)
        self.assertIsNotNone(m, "Workflow must construct a PR body heredoc")
        assert m is not None
        pr_body = "\n".join(line[10:] if line.startswith(" " * 10) else line for line in m.group(1).splitlines())
        with mock.patch.dict(
            os.environ,
            {
                "PR_TITLE": "chore(seed): refresh bootstrap/seed/fermix1.c",
                "PR_BODY": pr_body,
                "PR_CHANGED_FILES": "bootstrap/seed/fermix1.c",
                "PR_LABELS": "seed-break-glass",
            },
            clear=False,
        ):
            self.assertEqual(governance.check_pr_metadata(), [])
        self.assertIn("Tracking: none", pr_body)

    def test_pr_governance_workflow_wires_changed_files_and_labels(self) -> None:
        wf_path = ROOT / ".github" / "workflows" / "pr-governance.yml"
        text = wf_path.read_text(encoding="utf-8")
        self.assertIn("PR_LABELS:", text)
        self.assertIn("github.event.pull_request.labels.*.name", text)
        self.assertIn("PR_CHANGED_FILES", text)
        self.assertIn("git diff --name-only", text)
        self.assertIn("python3 scripts/verify-governance.py --pr-only", text)
        self.assertIn("cancel-in-progress: false", text)
        self.assertNotIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", text)

    def test_ci_workflow_wires_decoupled_pr_bootstrap_without_merge_group(self) -> None:
        wf_path = ROOT / ".github" / "workflows" / "ci.yml"
        text = wf_path.read_text(encoding="utf-8")
        self.assertNotIn("merge_group", text)
        self.assertIn('"$EVENT_NAME" = "pull_request"', text)
        self.assertIn("python3 scripts/verify-bootstrap.py --decoupled --out-stage1 /tmp/fermix1_ci", text)
        self.assertIn("python3 scripts/verify-bootstrap.py --out-stage1 /tmp/fermix1_ci", text)


if __name__ == "__main__":
    unittest.main()
