import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = ROOT / "scripts" / "trae_hook_guard.py"

spec = importlib.util.spec_from_file_location("trae_hook_guard", SCRIPT_PATH)
assert spec is not None and spec.loader is not None
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class TraeHookGuardTest(unittest.TestCase):
    def test_pre_tool_use_blocks_dangerous_commands_and_protected_paths(self) -> None:
        blocked_commands = [
            "rm -rf /",
            "rm -rf ~",
            "git push --force origin feat/x",
            "git push origin main",
            "git push origin HEAD:main",
            "git reset --hard HEAD~1",
            "gh pr merge 163 --squash",
        ]
        for cmd in blocked_commands:
            verdict = guard.evaluate_pre_tool_use({"tool_input": {"command": cmd}})
            self.assertEqual(verdict["decision"], "block", f"Expected block for: {cmd}")

        blocked_paths = [
            ".trae/hooks.json",
            "scripts/trae_hook_guard.py",
            ".github/workflows/ci.yml",
            "scripts/verify-governance.py",
            "Cargo.toml",
            "Cargo.lock",
            "TODO.md",
            "./todo.md",
        ]
        for path in blocked_paths:
            verdict = guard.evaluate_pre_tool_use({"tool_input": {"file_path": path}})
            self.assertEqual(verdict["decision"], "block", f"Expected block for: {path}")

        allowed_inputs = [
            {"command": "python3 scripts/verify-bootstrap.py --decoupled", "file_path": "bootstrap/stage1/src/cli.fmx"},
            {"command": "gh pr view 163"},
            {"file_path": "runtime/fermix_std.c"},
            {"file_path": "runtime/fermix_std.h"},
        ]
        for tool_input in allowed_inputs:
            verdict = guard.evaluate_pre_tool_use({"tool_input": tool_input})
            self.assertEqual(verdict["decision"], "allow", f"Expected allow for: {tool_input}")

    def test_session_start_outputs_official_json_schema_and_concise_rules(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--event", "SessionStart"],
            input="{}",
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        hook_out = data["hookSpecificOutput"]
        self.assertEqual(hook_out["hookEventName"], "SessionStart")
        ctx = hook_out["additionalContext"]
        self.assertIsInstance(ctx, str)
        lines = [line for line in ctx.splitlines() if line.strip()]
        self.assertLessEqual(len(lines), 12)
        self.assertIn("lane:agent-N,status:in-progress", ctx)
        self.assertIn("track:no-seed", ctx)
        self.assertIn("verify-bootstrap.py --decoupled", ctx)
        self.assertIn("<details><summary>简体中文</summary>", ctx)
        self.assertIn("## Verification", ctx)

    def test_cli_protocol_outputs_official_json_shapes(self) -> None:
        denied = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--event", "PreToolUse"],
            input=json.dumps({"tool_input": {"command": "gh pr merge 163 --squash"}}),
            capture_output=True,
            text=True,
            check=True,
        )
        denied_json = json.loads(denied.stdout)
        self.assertEqual(denied_json["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        self.assertEqual(denied_json["hookSpecificOutput"]["permissionDecision"], "deny")

        peak_env = {**os.environ, "TRAE_HOOK_NOW": "2026-12-16T10:30:00+08:00"}
        peak = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--event", "Stop"],
            input=json.dumps({"hook_event_name": "Stop"}),
            capture_output=True,
            text=True,
            env=peak_env,
            check=True,
        )
        self.assertEqual(json.loads(peak.stdout), {})

    def test_schedule_windows_follow_utc8_peak_wrap_up_and_off_peak(self) -> None:
        self.assertEqual(
            guard.get_trae_schedule_window(guard.resolve_hook_now("2026-12-16T10:00:00+08:00"))["mode"],
            "peak",
        )
        self.assertEqual(
            guard.get_trae_schedule_window(guard.resolve_hook_now("2026-12-16T15:30:00+08:00"))["mode"],
            "peak",
        )
        self.assertEqual(
            guard.get_trae_schedule_window(guard.resolve_hook_now("2026-12-16T08:45:00+08:00"))["mode"],
            "wrap_up",
        )
        self.assertEqual(
            guard.get_trae_schedule_window(guard.resolve_hook_now("2026-12-16T13:45:00+08:00"))["mode"],
            "wrap_up",
        )
        self.assertEqual(
            guard.get_trae_schedule_window(guard.resolve_hook_now("2026-12-16T18:05:00+08:00"))["mode"],
            "off_peak",
        )
        self.assertEqual(
            guard.get_trae_schedule_window(guard.resolve_hook_now("2026-12-16T12:30:00+08:00"))["mode"],
            "off_peak",
        )
        self.assertEqual(
            guard.get_trae_schedule_window(guard.resolve_hook_now("2026-12-19T10:00:00+08:00"))["mode"],
            "off_peak",
        )

    def test_extract_pending_tasks_distinguishes_pr_progress_and_metadata(self) -> None:
        pr_body = (
            "## Summary\n- [ ] ignored summary box\n"
            "## Progress\n- [x] done item\n- [ ] wire resilient ABI test\n"
            "## Checklist\n- [ ] ignored metadata box\n"
        )
        self.assertEqual(
            guard.extract_pending_tracker_tasks(pr_body, "pr"),
            ["wire resilient ABI test"],
        )

        issue_body = (
            "## Tasks\n- [x] finished\n- [ ] add stage1 diagnostic\n"
            "## Verification\n- [ ] ignored verification box\n"
        )
        self.assertEqual(
            guard.extract_pending_tracker_tasks(issue_body, "issue"),
            ["add stage1 diagnostic"],
        )

    def test_stop_hook_enforces_tasks_gates_and_wrap_up_sync(self) -> None:
        peak_verdict = guard.evaluate_stop_hook(
            "## Tasks\n- [ ] pending",
            now="2026-12-16T10:30:00+08:00",
            git_state={"dirty": True, "unpushed": True},
        )
        self.assertEqual(peak_verdict["decision"], "allow")

        wrap_dirty = guard.evaluate_stop_hook(
            "## Tasks\n- [ ] pending",
            now="2026-12-16T08:40:00+08:00",
            git_state={"dirty": True, "unpushed": False},
        )
        self.assertEqual(wrap_dirty["decision"], "block")
        self.assertIn("git commit", wrap_dirty["reason"])

        wrap_clean = guard.evaluate_stop_hook(
            "## Tasks\n- [ ] pending",
            now="2026-12-16T08:40:00+08:00",
            git_state={"dirty": False, "unpushed": False},
        )
        self.assertEqual(wrap_clean["decision"], "allow")

        off_pending = guard.evaluate_stop_hook(
            "## Tasks\n- [ ] finish stage1",
            now="2026-12-16T20:00:00+08:00",
            source="Issue #138",
        )
        self.assertEqual(off_pending["decision"], "block")
        self.assertIn("finish stage1", off_pending["reason"])

        off_gate_fail = guard.evaluate_stop_hook(
            "## Tasks\n- [x] done",
            now="2026-12-16T20:00:00+08:00",
            gate_result={"ok": False, "summary": "verify-bootstrap 退出码 1"},
        )
        self.assertEqual(off_gate_fail["decision"], "block")
        self.assertIn("verify-bootstrap", off_gate_fail["reason"])

        off_clean = guard.evaluate_stop_hook(
            "## Tasks\n- [x] done",
            now="2026-12-16T20:00:00+08:00",
            gate_result={"ok": True},
            git_state={"dirty": False, "unpushed": False},
        )
        self.assertEqual(off_clean["decision"], "allow")

    def test_stop_hook_releases_merged_closed_or_open_ci_green_pr(self) -> None:
        pr_body_with_leftover_box = "## Progress\n- [x] implemented\n- [ ] optional follow-up\n"

        for terminal_state in ("MERGED", "CLOSED"):
            verdict = guard.evaluate_stop_hook(
                pr_body_with_leftover_box,
                now="2026-12-16T22:00:00+08:00",
                source="PR #228",
                tracker_kind="pr",
                git_state={"dirty": True, "unpushed": True},
                pr_state=terminal_state,
            )
            self.assertEqual(verdict["decision"], "allow", f"Expected allow for {terminal_state}")

        open_green = guard.evaluate_stop_hook(
            pr_body_with_leftover_box,
            now="2026-12-16T22:00:00+08:00",
            source="PR #228",
            tracker_kind="pr",
            git_state={"dirty": False, "unpushed": False},
            gate_result={"ok": True},
            ci_state={"ok": True},
            pr_state="OPEN",
            is_draft=False,
        )
        self.assertEqual(open_green["decision"], "allow")

        draft_with_pending = guard.evaluate_stop_hook(
            pr_body_with_leftover_box,
            now="2026-12-16T22:00:00+08:00",
            source="PR #228",
            tracker_kind="pr",
            git_state={"dirty": False, "unpushed": False},
            gate_result={"ok": True},
            ci_state={"ok": True},
            pr_state="OPEN",
            is_draft=True,
        )
        self.assertEqual(draft_with_pending["decision"], "block")
        self.assertIn("optional follow-up", draft_with_pending["reason"])

        open_dirty = guard.evaluate_stop_hook(
            pr_body_with_leftover_box,
            now="2026-12-16T22:00:00+08:00",
            source="PR #228",
            tracker_kind="pr",
            git_state={"dirty": True, "unpushed": False},
            gate_result={"ok": True},
            ci_state={"ok": True},
            pr_state="OPEN",
            is_draft=False,
        )
        self.assertEqual(open_dirty["decision"], "block")

        open_ci_red = guard.evaluate_stop_hook(
            pr_body_with_leftover_box,
            now="2026-12-16T22:00:00+08:00",
            source="PR #228",
            tracker_kind="pr",
            git_state={"dirty": False, "unpushed": False},
            gate_result={"ok": True},
            ci_state={"ok": False, "summary": "PR #228 有 1 项 CI 检查失败：CI Build"},
            pr_state="OPEN",
            is_draft=False,
        )
        self.assertEqual(open_ci_red["decision"], "block")

    def test_remote_parsing_and_rest_api_fallback(self) -> None:
        self.assertEqual(
            guard.parse_github_repo_from_remote("https://github.com/fermix-lang/fermix.git"),
            ("fermix-lang", "fermix"),
        )
        self.assertEqual(
            guard.parse_github_repo_from_remote("git@github.com:fermix-lang/fermix.git"),
            ("fermix-lang", "fermix"),
        )

        def fake_fetch(url: str, headers: dict[str, str], timeout: float) -> object:
            if "/pulls?" in url:
                return [{"number": 164, "body": "## Progress\n- [ ] test task"}]
            return None

        tracker = guard.fetch_github_tracker_via_api(
            owner="fermix-lang",
            repo="fermix",
            branch="ci/trae-hook-guard",
            fetch_json=fake_fetch,
        )
        self.assertEqual(tracker, {"source": "PR #164", "tracker_kind": "pr", "body": "## Progress\n- [ ] test task"})

    def test_ci_watchman_blocks_failing_ci_and_classifies_rollup(self) -> None:
        failed, pending = guard.classify_ci_rollup(
            [
                {"name": "CI Build", "status": "COMPLETED", "conclusion": "FAILURE"},
                {"name": "Lint", "status": "IN_PROGRESS", "conclusion": ""},
                {"name": "Docs", "status": "COMPLETED", "conclusion": "SUCCESS"},
            ]
        )
        self.assertEqual(failed, ["CI Build"])
        self.assertEqual(pending, ["Lint"])

        verdict = guard.evaluate_stop_hook(
            "- [x] done",
            now="2026-12-16T22:00:00+08:00",
            git_state={"dirty": False, "unpushed": False},
            gate_result={"ok": True},
            ci_state={"ok": False, "summary": "PR #1 有 1 项 CI 检查失败：CI Build"},
        )
        self.assertEqual(verdict["decision"], "block")
        self.assertIn("CI Build", verdict["reason"])

    def test_classify_ci_rollup_deduplicates_superseded_cancelled_runs(self) -> None:
        failed, pending = guard.classify_ci_rollup(
            [
                {"name": "CI Build", "status": "COMPLETED", "conclusion": "CANCELLED"},
                {"name": "CI Build", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"name": "Docs", "status": "COMPLETED", "conclusion": "SKIPPED"},
                {"name": "Docs", "status": "COMPLETED", "conclusion": "CANCELLED"},
                {"name": "Lint", "status": "COMPLETED", "conclusion": "CANCELLED"},
                {"name": "Lint", "status": "COMPLETED", "conclusion": "NEUTRAL"},
            ]
        )
        self.assertEqual(failed, [])
        self.assertEqual(pending, [])

        # Newer failure still beats older success when timestamps are present.
        failed_ts, pending_ts = guard.classify_ci_rollup(
            [
                {
                    "name": "CI Build",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "completedAt": "2026-12-17T01:00:00Z",
                },
                {
                    "name": "CI Build",
                    "status": "COMPLETED",
                    "conclusion": "FAILURE",
                    "completedAt": "2026-12-17T01:05:00Z",
                },
                {
                    "name": "Stage1",
                    "status": "COMPLETED",
                    "conclusion": "CANCELLED",
                    "completedAt": "2026-12-17T01:00:00Z",
                },
                {
                    "name": "Stage1",
                    "status": "IN_PROGRESS",
                    "conclusion": "",
                    "startedAt": "2026-12-17T01:06:00Z",
                },
            ]
        )
        self.assertEqual(failed_ts, ["CI Build"])
        self.assertEqual(pending_ts, ["Stage1"])

        # Standalone cancelled run with no newer pass still fails.
        failed_only, pending_only = guard.classify_ci_rollup(
            [{"name": "Orphan", "status": "COMPLETED", "conclusion": "CANCELLED"}]
        )
        self.assertEqual(failed_only, ["Orphan"])
        self.assertEqual(pending_only, [])

    def test_run_local_gate_uses_decoupled_bootstrap_verification(self) -> None:
        recorded: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            recorded.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(guard.subprocess, "run", side_effect=fake_run):
            result = guard.run_local_gate(str(ROOT))

        self.assertEqual(result, {"ok": True})
        self.assertIn([sys.executable, "scripts/verify-bootstrap.py", "--decoupled"], recorded)


class NightRelayHookTest(unittest.TestCase):
    def _state_file(self) -> Path:
        import tempfile

        fd, raw_path = tempfile.mkstemp(prefix="fermix_relay_test_", suffix=".json")
        os.close(fd)
        path = Path(raw_path)
        path.unlink(missing_ok=True)
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        return path

    def test_disabled_by_default(self) -> None:
        state_path = self._state_file()
        ready_called = False

        def fake_ready(_cwd: str) -> list[dict[str, object]]:
            nonlocal ready_called
            ready_called = True
            return [{"number": 304, "title": "next task", "body": "", "labels": []}]

        for env_val in ("", "0", "false"):
            with mock.patch.dict(os.environ, {"FERMIX_NIGHT_RELAY": env_val}, clear=False):
                verdict = guard.evaluate_night_relay(
                    str(ROOT),
                    git_state={"dirty": False, "unpushed": False},
                    current_issue="303",
                    state_path=str(state_path),
                    ready_issues_fn=fake_ready,
                    open_prs_fn=lambda _cwd: [],
                )
            self.assertEqual(verdict, {"decision": "allow"})
        self.assertFalse(ready_called)

    def test_immediate_dispatch_prefers_no_seed_and_skips_claimed(self) -> None:
        state_path = self._state_file()
        ready = [
            {"number": 401, "title": "claimed issue", "body": "", "labels": [{"name": "track:no-seed"}]},
            {"number": 402, "title": "regular ready", "body": "", "labels": [{"name": "agent:ready"}]},
            {
                "number": 403,
                "title": "fast no-seed",
                "body": "",
                "labels": [{"name": "agent:ready"}, {"name": "track:no-seed"}],
            },
        ]
        open_prs = [
            {
                "number": 500,
                "body": "Closes #401",
                "headRefName": "feat/issue-401",
                "state": "OPEN",
            }
        ]
        with mock.patch.dict(os.environ, {"FERMIX_NIGHT_RELAY": "1"}, clear=False):
            verdict = guard.evaluate_night_relay(
                str(ROOT),
                git_state={"dirty": False, "unpushed": False},
                current_issue="303",
                state_path=str(state_path),
                max_chain=3,
                ready_issues_fn=lambda _cwd: ready,
                open_prs_fn=lambda _cwd: open_prs,
                head_sha_fn=lambda _cwd: "aaaa1111",
            )
        self.assertEqual(verdict["decision"], "block")
        self.assertIn("Issue #403", verdict["reason"])
        self.assertIn("git checkout -b feat/issue-403 origin/main", verdict["reason"])
        saved = guard.load_relay_state(str(state_path))
        self.assertEqual(saved["completed_issues"], [303])
        self.assertEqual(saved["attempted_issues"], [403])
        self.assertEqual(saved["last_head"], "aaaa1111")

    def test_healthy_automerge_wait_merges_syncs_and_dispatches(self) -> None:
        state_path = self._state_file()
        ready = [
            {
                "number": 410,
                "title": "downstream task",
                "body": "Depends on #409",
                "labels": [{"name": "agent:ready"}],
            }
        ]
        open_prs = [
            {
                "number": 609,
                "body": "Closes #409",
                "headRefName": "feat/issue-409",
                "state": "OPEN",
                "isDraft": False,
                "autoMergeRequest": {"mergeMethod": "SQUASH"},
                "mergeStateStatus": "BLOCKED",
                "labels": [],
                "statusCheckRollup": [{"name": "CI", "status": "IN_PROGRESS", "conclusion": ""}],
            }
        ]
        poll_responses = [
            {
                "number": 609,
                "state": "OPEN",
                "isDraft": False,
                "autoMergeRequest": {"mergeMethod": "SQUASH"},
                "mergeStateStatus": "BLOCKED",
                "labels": [],
                "statusCheckRollup": [{"name": "CI", "status": "IN_PROGRESS", "conclusion": ""}],
            },
            {
                "number": 609,
                "state": "MERGED",
                "mergeCommit": {"oid": "deadbeef1234567890"},
                "isDraft": False,
                "labels": [],
            },
        ]
        now_t = [0.0]
        sleeps: list[float] = []
        synced: list[str] = []

        def fake_fetch(_cwd: str, pr_num: int) -> dict[str, object]:
            self.assertEqual(pr_num, 609)
            return poll_responses.pop(0)

        def fake_sleep(secs: float) -> None:
            sleeps.append(secs)
            now_t[0] += secs

        def fake_sync(_cwd: str, merge_sha: str) -> bool:
            synced.append(merge_sha)
            return True

        with mock.patch.dict(os.environ, {"FERMIX_NIGHT_RELAY": "1"}, clear=False):
            verdict = guard.evaluate_night_relay(
                str(ROOT),
                git_state={"dirty": False, "unpushed": False},
                current_issue="303",
                state_path=str(state_path),
                max_chain=2,
                wait_timeout_seconds=120.0,
                poll_interval_seconds=20.0,
                ready_issues_fn=lambda _cwd: ready,
                open_prs_fn=lambda _cwd: open_prs,
                fetch_pr_fn=fake_fetch,
                sync_fn=fake_sync,
                head_sha_fn=lambda _cwd: "bbbb2222",
                sleep_fn=fake_sleep,
                monotonic_fn=lambda: now_t[0],
            )
        self.assertEqual(verdict["decision"], "block")
        self.assertIn("PR #609 已 MERGED", verdict["reason"])
        self.assertIn("Issue #410", verdict["reason"])
        self.assertEqual(sleeps, [20.0])
        self.assertEqual(synced, ["deadbeef1234567890"])

    def test_ineligible_upstream_pr_exits_cleanly_without_sleeping(self) -> None:
        bad_prs: list[tuple[str, dict[str, object]]] = [
            (
                "draft",
                {"number": 700, "state": "OPEN", "isDraft": True, "autoMergeRequest": {}},
            ),
            (
                "non-automerge",
                {"number": 700, "state": "OPEN", "isDraft": False, "autoMergeRequest": None, "labels": []},
            ),
            (
                "failing-ci",
                {
                    "number": 700,
                    "state": "OPEN",
                    "isDraft": False,
                    "autoMergeRequest": {"mergeMethod": "SQUASH"},
                    "statusCheckRollup": [{"name": "Test", "status": "COMPLETED", "conclusion": "FAILURE"}],
                },
            ),
            (
                "blocking-label",
                {
                    "number": 700,
                    "state": "OPEN",
                    "isDraft": False,
                    "autoMergeRequest": {"mergeMethod": "SQUASH"},
                    "labels": [{"name": "needs-human"}],
                },
            ),
            (
                "conflict",
                {
                    "number": 700,
                    "state": "OPEN",
                    "isDraft": False,
                    "autoMergeRequest": {"mergeMethod": "SQUASH"},
                    "mergeStateStatus": "DIRTY",
                },
            ),
        ]
        ready = [{"number": 701, "title": "blocked child", "body": "Depends on #699", "labels": []}]
        open_prs = [{"number": 700, "body": "Closes #699", "headRefName": "feat/issue-699", "state": "OPEN"}]

        for label, bad_pr in bad_prs:
            state_path = self._state_file()
            sleeps: list[float] = []
            with mock.patch.dict(os.environ, {"FERMIX_NIGHT_RELAY": "1"}, clear=False):
                verdict = guard.evaluate_night_relay(
                    str(ROOT),
                    git_state={"dirty": False, "unpushed": False},
                    current_issue="303",
                    state_path=str(state_path),
                    wait_timeout_seconds=60.0,
                    poll_interval_seconds=20.0,
                    ready_issues_fn=lambda _cwd: ready,
                    open_prs_fn=lambda _cwd: open_prs,
                    fetch_pr_fn=lambda _cwd, _num, pr=bad_pr: pr,
                    sleep_fn=lambda s: sleeps.append(s),
                    monotonic_fn=lambda: 0.0,
                )
            self.assertEqual(verdict["decision"], "allow", f"Expected clean exit for {label}")
            self.assertEqual(sleeps, [], f"Should not sleep for {label}")

    def test_timeout_exits_cleanly(self) -> None:
        state_path = self._state_file()
        ready = [{"number": 801, "title": "waiting child", "body": "Depends on #800", "labels": []}]
        open_prs = [{"number": 800, "body": "Closes #800", "headRefName": "feat/issue-800", "state": "OPEN"}]
        pending_pr = {
            "number": 800,
            "state": "OPEN",
            "isDraft": False,
            "autoMergeRequest": {"mergeMethod": "SQUASH"},
            "mergeStateStatus": "BLOCKED",
            "statusCheckRollup": [{"name": "CI", "status": "IN_PROGRESS", "conclusion": ""}],
        }
        now_t = [0.0]
        sleeps: list[float] = []

        def fake_sleep(secs: float) -> None:
            sleeps.append(secs)
            now_t[0] += secs

        with mock.patch.dict(os.environ, {"FERMIX_NIGHT_RELAY": "1"}, clear=False):
            verdict = guard.evaluate_night_relay(
                str(ROOT),
                git_state={"dirty": False, "unpushed": False},
                current_issue="303",
                state_path=str(state_path),
                wait_timeout_seconds=50.0,
                poll_interval_seconds=20.0,
                ready_issues_fn=lambda _cwd: ready,
                open_prs_fn=lambda _cwd: open_prs,
                fetch_pr_fn=lambda _cwd, _num: pending_pr,
                sleep_fn=fake_sleep,
                monotonic_fn=lambda: now_t[0],
            )
        self.assertEqual(verdict["decision"], "allow")
        self.assertEqual(sleeps, [20.0, 20.0, 10.0])

    def test_max_chain_dirty_workspace_and_retry_fuse(self) -> None:
        ready = [{"number": 901, "title": "next", "body": "", "labels": []}]

        # Dirty workspace never relays
        state_dirty = self._state_file()
        with mock.patch.dict(os.environ, {"FERMIX_NIGHT_RELAY": "1"}, clear=False):
            verdict_dirty = guard.evaluate_night_relay(
                str(ROOT),
                git_state={"dirty": True, "unpushed": False},
                current_issue="303",
                state_path=str(state_dirty),
                ready_issues_fn=lambda _cwd: ready,
                open_prs_fn=lambda _cwd: [],
            )
        self.assertEqual(verdict_dirty["decision"], "allow")

        # Max-chain cap stops chaining
        state_cap = self._state_file()
        guard.save_relay_state(
            str(state_cap),
            {"completed_issues": [100], "attempted_issues": [200], "last_head": "old", "consecutive_retries": 0},
        )
        with mock.patch.dict(os.environ, {"FERMIX_NIGHT_RELAY": "1"}, clear=False):
            verdict_cap = guard.evaluate_night_relay(
                str(ROOT),
                git_state={"dirty": False, "unpushed": False},
                current_issue="200",
                state_path=str(state_cap),
                max_chain=2,
                ready_issues_fn=lambda _cwd: ready,
                open_prs_fn=lambda _cwd: [],
                head_sha_fn=lambda _cwd: "new",
            )
        self.assertEqual(verdict_cap["decision"], "allow")

        # Infinite-loop / no-new-commit fuse allows stop immediately
        state_loop = self._state_file()
        guard.save_relay_state(
            str(state_loop),
            {"completed_issues": [100], "attempted_issues": [901], "last_head": "same_sha", "consecutive_retries": 0},
        )
        with mock.patch.dict(os.environ, {"FERMIX_NIGHT_RELAY": "1"}, clear=False):
            verdict_loop = guard.evaluate_night_relay(
                str(ROOT),
                git_state={"dirty": False, "unpushed": False},
                current_issue="100",
                state_path=str(state_loop),
                max_chain=5,
                max_retries=2,
                ready_issues_fn=lambda _cwd: ready,
                open_prs_fn=lambda _cwd: [],
                head_sha_fn=lambda _cwd: "same_sha",
            )
        self.assertEqual(verdict_loop["decision"], "allow")
        self.assertEqual(guard.load_relay_state(str(state_loop))["consecutive_retries"], 1)

    def test_dependency_parsing_and_sync_origin_main(self) -> None:
        self.assertEqual(
            guard.parse_issue_dependencies("Some text\nDepends on #12, #34\nBlocked by: #12 and #56"),
            [12, 34, 56],
        )
        recorded: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            recorded.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(guard.subprocess, "run", side_effect=fake_run):
            ok = guard.sync_origin_main(str(ROOT), "abc123")
        self.assertTrue(ok)
        self.assertEqual(
            recorded,
            [
                ["git", "-C", str(ROOT), "fetch", "origin"],
                ["git", "-C", str(ROOT), "merge-base", "--is-ancestor", "abc123", "origin/main"],
            ],
        )


if __name__ == "__main__":
    unittest.main()
