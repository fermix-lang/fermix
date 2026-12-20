#!/usr/bin/env python3
"""Trae unattended night-shift supervisor hook for Fermix (.trae/hooks.json).

0. SessionStart:
   - Injects crisp bilingual Fermix agent rules via `hookSpecificOutput.additionalContext`.

1. PreToolUse (24/7 hard guard):
   - Blocks destructive shell commands (`rm -rf /|~|$HOME`, `git push --force`,
     direct push to `origin main|master`, `git reset --hard`, and `gh pr merge`).
   - Blocks unattended writes to root `TODO.md`, `.trae/hooks.json`,
     `scripts/trae_hook_guard.py`, `.github/workflows/**`, `scripts/verify-*.py`,
     and retired Rust Stage-0 manifest paths (`Cargo.toml`, `Cargo.lock`).
   - Emits Trae's official `hookSpecificOutput.permissionDecision` JSON protocol.

2. Stop (UTC+8 Beijing schedule supervisor):
   - Peak (Mon-Fri 09:00-12:00, 14:00-18:00): allow immediately.
   - Wrap-up (Mon-Fri 08:30-09:00, 13:30-14:00): stop taking new tasks; block
     only if dirty/unpushed so progress is committed, pushed, and saved in a Draft PR.
   - Off-peak 50% (Mon-Fri 18:00-08:30, 12:00-13:30; Sat-Sun all day): block if
     the linked PR/Issue still has pending `- [ ]` tasks, local gates fail, or
     changes remain uncommitted/unpushed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time as _time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

BEIJING_TZ = timezone(timedelta(hours=8))

SESSION_START_CONTEXT = "\n".join(
    [
        "[Fermix Agent Rules / 协作铁律]",
        "1. Claim lock / 认领锁: Add `lane:agent-N,status:in-progress` before coding; never push directly to `main`; 1 issue = 1 branch = 1 PR.",
        "2. Scope / 范围红线: `track:no-seed` tasks must NEVER touch `bootstrap/seed/fermix1.c` (refreshed post-merge unless `seed-break-glass` is applied); Stage-1 tasks must pass `python3 scripts/verify-bootstrap.py --decoupled`.",
        "3. PR format / PR 门禁: Conventional Commits English title; `<details><summary>简体中文</summary>...</details>` BEFORE `## Summary`; `Closes #<N>` (or `Refs: #<N>` / `Tracking: none`); `## Verification` with `- [x]` checkboxes.",
        "4. Stop discipline / 释放槽位: Once PR is OPEN, CI is green, and working tree is clean & pushed, stop immediately to release the lane slot.",
    ]
)

DANGEROUS_SHELL_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f?\b[^\n]*(?:\s+/(?:\s|$)|~|\$HOME|%USERPROFILE%)",
            re.IGNORECASE,
        ),
        "禁止执行指向根目录或用户主目录的递归删除命令（rm -rf）。",
    ),
    (
        re.compile(r"\bgit\s+push\b[^\n]*(?:--force|-f\b|--force-with-lease)", re.IGNORECASE),
        "禁止强制推送（git push --force / -f），避免覆盖远端历史。",
    ),
    (
        re.compile(
            r"\bgit\s+push\b[^\n]*\borigin\s+(?:[^\s:]+:)?(?:refs/heads/)?(?:main|master)\b",
            re.IGNORECASE,
        ),
        "禁止直推 origin/main 或 origin/master（含 HEAD:main 等 refspec）；请留在当前功能分支提 PR。",
    ),
    (
        re.compile(r"\bgit\s+reset\s+--hard\b", re.IGNORECASE),
        "禁止执行 git reset --hard，避免在无人值守任务中意外清空未提交进度。",
    ),
    (
        re.compile(r"\bgh\s+pr\s+merge\b", re.IGNORECASE),
        "禁止在无人值守任务中执行 gh pr merge 自合 PR；请推送分支后交由维护者审阅合并。",
    ),
]

PR_TASK_HEADING_RE = re.compile(r"(?:进度|任务|待办|todo|progress|tasks|remaining)", re.IGNORECASE)
METADATA_HEADING_RE = re.compile(
    r"(?:变更类型|验证方式|红线自查|change\s*type|verification|checklist)", re.IGNORECASE
)
GITHUB_REMOTE_RE = re.compile(r"(?:github\.com[:/])([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", re.IGNORECASE)


def normalize_repo_path(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def is_frozen_stage0_path(path: str) -> bool:
    norm = normalize_repo_path(path)
    return norm in ("Cargo.toml", "Cargo.lock")


def is_protected_gate_path(path: str) -> bool:
    norm = normalize_repo_path(path)
    if not norm:
        return False
    if norm in (".trae/hooks.json", "scripts/trae_hook_guard.py"):
        return True
    if norm.startswith(".github/workflows/"):
        return True
    if re.match(r"^scripts/verify-[^/]+\.py$", norm):
        return True
    return False


def extract_target_paths(tool_input: dict[str, Any]) -> list[str]:
    if not isinstance(tool_input, dict):
        return []
    keys = ("file_path", "path", "Path", "target_file", "TargetFile")
    paths = [normalize_repo_path(tool_input.get(k)) for k in keys]
    return [p for p in paths if p]


def extract_command_text(tool_input: dict[str, Any]) -> str:
    if not isinstance(tool_input, dict):
        return ""
    for key in ("command", "CommandLine", "cmd", "script"):
        val = tool_input.get(key)
        if val is not None and str(val).strip():
            return str(val)
    return ""


def resolve_hook_now(now_override: datetime | str | None = None) -> datetime:
    if isinstance(now_override, datetime):
        return now_override if now_override.tzinfo else now_override.replace(tzinfo=timezone.utc)
    raw = now_override if isinstance(now_override, str) else os.environ.get("TRAE_HOOK_NOW", "")
    if raw and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def get_trae_schedule_window(now: datetime | None = None) -> dict[str, str]:
    bjt = (now or datetime.now(timezone.utc)).astimezone(BEIJING_TZ)
    if bjt.weekday() >= 5:
        return {"mode": "off_peak", "label": "周末全天闲时 5 折"}
    total_minutes = bjt.hour * 60 + bjt.minute
    if 510 <= total_minutes < 540:
        return {"mode": "wrap_up", "next_peak": "09:00", "label": "早高峰前收工暂存窗口"}
    if 810 <= total_minutes < 840:
        return {"mode": "wrap_up", "next_peak": "14:00", "label": "午后高峰前收工暂存窗口"}
    if (540 <= total_minutes < 720) or (840 <= total_minutes < 1080):
        return {"mode": "peak", "label": "工作日忙时"}
    return {"mode": "off_peak", "label": "工作日闲时 5 折"}


def evaluate_pre_tool_use(payload: dict[str, Any]) -> dict[str, str]:
    tool_input = payload.get("tool_input") or payload.get("input") or {}
    cmd = extract_command_text(tool_input)
    if cmd:
        for pattern, reason in DANGEROUS_SHELL_RULES:
            if pattern.search(cmd):
                return {"decision": "block", "reason": f"[Trae Hook] {reason}"}

    for target in extract_target_paths(tool_input):
        if re.match(r"^todo\.md$", target, re.IGNORECASE):
            return {
                "decision": "block",
                "reason": (
                    "[Trae Hook] 禁止在仓库根目录创建或修改临时 TODO.md 污染 Git 历史；"
                    "请以 GitHub Issue / PR 描述作为唯一进度看板。"
                ),
            }
        if is_protected_gate_path(target):
            return {
                "decision": "block",
                "reason": f"[Trae Hook] 禁止在无人值守任务中修改受保护门禁或监工配置（{target}）；请改回业务代码并修复根因。",
            }
        if is_frozen_stage0_path(target):
            return {
                "decision": "block",
                "reason": (
                    f"[Trae Hook] 路径 {target} 属于 CI 机械冻结的 Rust Stage-0 范围；"
                    "无人值守任务请在纯 Fermix 自举目录 bootstrap/stage1/ 中推进。"
                ),
            }

    return {"decision": "allow"}


def format_session_start_output(context: str = SESSION_START_CONTEXT) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": context,
        }
    }


def format_pre_tool_use_output(verdict: dict[str, str]) -> dict[str, Any]:
    if verdict.get("decision") == "block":
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": verdict.get("reason", "[Trae Hook] 操作被监工策略拦截。"),
            }
        }
    return {}


def format_stop_output(verdict: dict[str, str]) -> dict[str, Any]:
    if verdict.get("decision") == "block":
        return {
            "decision": "block",
            "reason": verdict.get("reason", "[Trae Hook] 当前轮次尚未满足结束条件。"),
        }
    return {}


def extract_pending_tracker_tasks(body: str, tracker_kind: str = "issue") -> list[str]:
    pending: list[str] = []
    current_heading = ""
    for raw_line in (body or "").splitlines():
        line = raw_line.strip()
        heading_match = re.match(r"^#{2,3}\s+(.+)$", line)
        if heading_match:
            current_heading = heading_match.group(1).strip()
            continue
        task_match = re.match(r"^[-*]\s+\[\s\]\s+(.+)$", line)
        if not task_match:
            continue
        if tracker_kind == "pr":
            if PR_TASK_HEADING_RE.search(current_heading):
                pending.append(task_match.group(1).strip())
            continue
        if not METADATA_HEADING_RE.search(current_heading):
            pending.append(task_match.group(1).strip())
    return pending


def parse_github_repo_from_remote(remote_url: str) -> tuple[str, str] | None:
    raw = (remote_url or "").strip()
    if not raw:
        return None
    match = GITHUB_REMOTE_RE.search(raw)
    if not match:
        return None
    return match.group(1), match.group(2)


def _default_fetch_json(url: str, headers: dict[str, str], timeout: float = 5.0) -> Any:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            return None
        return json.loads(resp.read().decode("utf-8"))


def fetch_github_tracker_via_api(
    owner: str,
    repo: str,
    branch: str = "",
    issue_num: str = "",
    token: str = "",
    fetch_json: Callable[[str, dict[str, str], float], Any] = _default_fetch_json,
) -> dict[str, Any] | None:
    if not owner or not repo:
        return None
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fermix-trae-hook-guard",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    norm_branch = (branch or "").strip()
    if norm_branch and norm_branch not in ("HEAD", "main", "master"):
        try:
            head_q = urllib.parse.quote(f"{owner}:{norm_branch}", safe="")
            pr_url = f"https://api.github.com/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}/pulls?state=all&head={head_q}"
            prs = fetch_json(pr_url, headers, 5.0)
            if isinstance(prs, list) and prs and isinstance(prs[0], dict) and prs[0].get("number"):
                pr = prs[0]
                result: dict[str, Any] = {
                    "source": f"PR #{pr['number']}",
                    "tracker_kind": "pr",
                    "body": str(pr.get("body") or ""),
                }
                if pr.get("merged_at"):
                    result["state"] = "MERGED"
                elif pr.get("state"):
                    result["state"] = str(pr["state"]).upper()
                if "draft" in pr:
                    result["is_draft"] = bool(pr.get("draft"))
                return result
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            pass

    norm_issue = (issue_num or "").strip()
    if norm_issue.isdigit():
        try:
            issue_url = f"https://api.github.com/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}/issues/{norm_issue}"
            issue = fetch_json(issue_url, headers, 5.0)
            if isinstance(issue, dict) and issue.get("number"):
                return {
                    "source": f"Issue #{issue['number']}",
                    "tracker_kind": "issue",
                    "body": str(issue.get("body") or ""),
                }
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            pass

    return None


def _run_git(cwd: str, args: list[str]) -> str:
    res = subprocess.run(
        ["git", "-C", cwd, *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
    )
    return res.stdout.strip()


def get_git_sync_state(cwd: str) -> dict[str, bool]:
    try:
        dirty = len(_run_git(cwd, ["status", "--porcelain"])) > 0
        unpushed = False
        try:
            ahead = int(_run_git(cwd, ["rev-list", "--count", "@{u}..HEAD"]))
            unpushed = ahead > 0
        except (subprocess.CalledProcessError, ValueError):
            try:
                count = int(_run_git(cwd, ["rev-list", "--count", "HEAD", "--not", "--remotes"]))
                unpushed = count > 0
            except (subprocess.CalledProcessError, ValueError):
                unpushed = False
        return {"dirty": dirty, "unpushed": unpushed}
    except (subprocess.SubprocessError, OSError):
        return {"dirty": False, "unpushed": False}


def resolve_tracking_context(cwd: str) -> dict[str, Any]:
    branch = ""
    try:
        branch = _run_git(cwd, ["rev-parse", "--abbrev-ref", "HEAD"])
    except (subprocess.SubprocessError, OSError):
        pass

    env_issue = os.environ.get("TRAE_TRACKING_ISSUE", "").strip()
    issue_num = env_issue if env_issue.isdigit() else ""
    if not issue_num and branch:
        match = re.search(r"(?:^|[/-])issue[/-]?(\d+)\b", branch, re.IGNORECASE)
        if match:
            issue_num = match.group(1)

    remote_repo = None
    try:
        remote_repo = parse_github_repo_from_remote(_run_git(cwd, ["remote", "get-url", "origin"]))
    except (subprocess.SubprocessError, OSError):
        pass

    return {"branch": branch, "issue_num": issue_num, "remote_repo": remote_repo}


def fetch_github_tracker(cwd: str) -> dict[str, Any] | None:
    try:
        res = subprocess.run(
            ["gh", "pr", "view", "--json", "number,body,state,isDraft"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        pr = json.loads(res.stdout)
        if isinstance(pr, dict) and pr.get("number"):
            result: dict[str, Any] = {
                "source": f"PR #{pr['number']}",
                "tracker_kind": "pr",
                "body": str(pr.get("body") or ""),
            }
            if pr.get("state"):
                result["state"] = str(pr["state"]).upper()
            if "isDraft" in pr:
                result["is_draft"] = bool(pr.get("isDraft"))
            return result
    except (subprocess.SubprocessError, ValueError, OSError):
        pass

    ctx = resolve_tracking_context(cwd)
    if ctx["issue_num"]:
        try:
            res = subprocess.run(
                ["gh", "issue", "view", ctx["issue_num"], "--json", "number,body"],
                cwd=cwd,
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            issue = json.loads(res.stdout)
            if isinstance(issue, dict) and issue.get("number"):
                return {
                    "source": f"Issue #{issue['number']}",
                    "tracker_kind": "issue",
                    "body": str(issue.get("body") or ""),
                }
        except (subprocess.SubprocessError, ValueError, OSError):
            pass

    if ctx["remote_repo"]:
        owner, repo = ctx["remote_repo"]
        token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
        return fetch_github_tracker_via_api(
            owner=owner,
            repo=repo,
            branch=ctx["branch"],
            issue_num=ctx["issue_num"],
            token=token,
        )

    return None


def run_local_gate(cwd: str) -> dict[str, Any]:
    commands = [
        ("verify-governance", [sys.executable, "scripts/verify-governance.py"]),
        ("verify-abi-v1-rc", [sys.executable, "scripts/verify-abi-v1-rc.py"]),
        ("unittest", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]),
        ("verify-bootstrap", [sys.executable, "scripts/verify-bootstrap.py", "--decoupled"]),
    ]
    for label, cmd in commands:
        try:
            res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return {"ok": False, "summary": f"{label} 超时（>60s）"}
        if res.returncode != 0:
            return {"ok": False, "summary": f"{label} 退出码 {res.returncode}"}
    return {"ok": True}


CI_FAILURE_CONCLUSIONS: frozenset[str] = frozenset(
    {
        "FAILURE",
        "TIMED_OUT",
        "CANCELLED",
        "ACTION_REQUIRED",
        "STARTUP_FAILURE",
        "STALE",
        "ERROR",
    }
)
CI_PENDING_STATES: frozenset[str] = frozenset(
    {
        "QUEUED",
        "IN_PROGRESS",
        "PENDING",
        "WAITING",
        "REQUESTED",
        "EXPECTED",
    }
)


def _classify_single_ci_item(item: dict[str, Any]) -> tuple[str, int]:
    """Return (bucket, quality_rank) for one check-run/status item."""
    status = str(item.get("status") or "").upper()
    conclusion = str(item.get("conclusion") or "").upper()
    state = str(item.get("state") or "").upper()
    if conclusion in CI_FAILURE_CONCLUSIONS or state in CI_FAILURE_CONCLUSIONS:
        rank = 0 if (conclusion in ("CANCELLED", "STALE") or state in ("CANCELLED", "STALE")) else 1
        return "fail", rank
    if (
        status in CI_PENDING_STATES
        or state in CI_PENDING_STATES
        or (status and status != "COMPLETED" and not conclusion)
    ):
        return "pending", 2
    return "pass", 3


def _ci_item_timestamp(item: dict[str, Any]) -> str:
    for key in ("completedAt", "completed_at", "startedAt", "started_at", "createdAt", "created_at"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def classify_ci_rollup(items: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Return (failed_names, pending_names) from GitHub check-run/status items.

    Deduplicates check runs by check name keeping the latest (when timestamps are
    present) or best state so an older superseded COMPLETED/CANCELLED run never
    triggers a false failure when a newer run for the same check succeeded.
    """
    best_by_name: dict[str, tuple[str, int, str]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("context") or "unnamed-check").strip()
        bucket, rank = _classify_single_ci_item(item)
        ts = _ci_item_timestamp(item)
        prev = best_by_name.get(name)
        if prev is None:
            best_by_name[name] = (bucket, rank, ts)
            continue
        prev_bucket, prev_rank, prev_ts = prev
        if ts and prev_ts and ts != prev_ts:
            if ts > prev_ts:
                best_by_name[name] = (bucket, rank, ts)
        elif rank > prev_rank:
            best_by_name[name] = (bucket, rank, ts or prev_ts)

    failed = [name for name, (bucket, _, _) in best_by_name.items() if bucket == "fail"]
    pending = [name for name, (bucket, _, _) in best_by_name.items() if bucket == "pending"]
    return failed, pending


def _fetch_pr_ci_via_gh(cwd: str) -> dict[str, Any] | None:
    try:
        proc = subprocess.run(
            ["gh", "pr", "view", "--json", "number,state,isDraft,headRefOid,statusCheckRollup"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            data = json.loads(proc.stdout)
            return data if isinstance(data, dict) else None
        except ValueError:
            return None
    stderr_low = (proc.stderr or "").lower()
    if "no pull requests found" in stderr_low or "could not resolve to a pullrequest" in stderr_low:
        return {"state": "NONE"}
    return None


def _fetch_commit_ci_via_public_rest(cwd: str, head_sha: str) -> list[dict[str, Any]] | None:
    remote_url = _run_git(cwd, ["remote", "get-url", "origin"])
    parsed = parse_github_repo_from_remote(remote_url)
    if not parsed:
        return None
    owner, repo = parsed
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fermix-trae-hook-guard/1.0",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"https://api.github.com/repos/{owner}/{repo}/commits/{head_sha}/check-runs"
    try:
        data = _default_fetch_json(url, headers, timeout=10.0)
        runs = data.get("check_runs") if isinstance(data, dict) else None
        if isinstance(runs, list):
            return [r for r in runs if isinstance(r, dict)]
    except (OSError, ValueError):
        return None
    return None


def check_pr_ci_status(
    cwd: str,
    *,
    block_on_pending: bool = True,
    poll_budget_seconds: float | None = None,
    poll_interval_seconds: float = 10.0,
) -> dict[str, Any]:
    """Query open PR CI checks via sandbox-passthrough `gh` (public read-only fallback)."""
    if (
        os.environ.get("TRAE_HOOK_SKIP_CI") == "1"
        or os.environ.get("TRAE_HOOK_SKIP_GITHUB") == "1"
    ):
        return {"ok": True}

    if poll_budget_seconds is None:
        raw_budget = os.environ.get("TRAE_HOOK_CI_POLL_SECONDS", "60")
        try:
            poll_budget_seconds = max(0.0, float(raw_budget))
        except ValueError:
            poll_budget_seconds = 60.0

    deadline = _time.monotonic() + (poll_budget_seconds if block_on_pending else 0.0)
    local_head = _run_git(cwd, ["rev-parse", "HEAD"])
    if len(local_head) < 40:
        local_head = ""

    while True:
        pr_data = _fetch_pr_ci_via_gh(cwd)
        pr_label = "当前提交"
        rollup: list[dict[str, Any]] | None = None

        pr_state = ""
        is_draft = False
        if pr_data is not None:
            state = str(pr_data.get("state") or "").upper()
            pr_state = state
            is_draft = bool(pr_data.get("isDraft", False))
            if state != "OPEN":
                return {"ok": True, "pr_state": state}
            pr_num = pr_data.get("number")
            pr_label = f"PR #{pr_num}"
            pr_head = str(pr_data.get("headRefOid") or "").strip()
            if local_head and pr_head and local_head != pr_head:
                return {
                    "ok": False,
                    "summary": (
                        f"{pr_label} 远端 HEAD ({pr_head[:12]}) 与本地 HEAD ({local_head[:12]}) 不一致，"
                        "请先推送最新提交并等待 CI 检查"
                    ),
                }
            raw_rollup = pr_data.get("statusCheckRollup")
            if isinstance(raw_rollup, list):
                rollup = [item for item in raw_rollup if isinstance(item, dict)]
        elif local_head:
            rollup = _fetch_commit_ci_via_public_rest(cwd, local_head)

        if rollup is None:
            return {"ok": True}

        failed, pending = classify_ci_rollup(rollup)
        if failed:
            names = ", ".join(failed[:5])
            extra = f" (+{len(failed) - 5} more)" if len(failed) > 5 else ""
            return {
                "ok": False,
                "summary": f"{pr_label} 有 {len(failed)} 项 CI 检查失败：{names}{extra}",
            }

        if pending and block_on_pending:
            remaining = deadline - _time.monotonic()
            if remaining > 0:
                _time.sleep(min(poll_interval_seconds, remaining))
                continue
            names = ", ".join(pending[:5])
            extra = f" (+{len(pending) - 5} more)" if len(pending) > 5 else ""
            return {
                "ok": False,
                "summary": f"{pr_label} 仍有 {len(pending)} 项 CI 检查运行/排队中：{names}{extra}",
            }

        ok_res: dict[str, Any] = {"ok": True}
        if pr_state:
            ok_res["pr_state"] = pr_state
            ok_res["is_draft"] = is_draft
        return ok_res


def evaluate_stop_hook(
    tracker_body: str,
    *,
    now: datetime | str | None = None,
    source: str = "",
    tracker_kind: str = "issue",
    git_state: dict[str, bool] | None = None,
    gate_result: dict[str, Any] | None = None,
    ci_state: dict[str, Any] | None = None,
    pr_state: str = "",
    is_draft: bool = False,
) -> dict[str, str]:
    resolved_now = resolve_hook_now(now)
    window = get_trae_schedule_window(resolved_now)
    if window["mode"] == "peak":
        return {"decision": "allow"}

    resolved_pr_state = (pr_state or "").strip().upper()
    if not resolved_pr_state and isinstance(ci_state, dict):
        resolved_pr_state = str(ci_state.get("pr_state") or "").strip().upper()
    resolved_is_draft = bool(
        is_draft or (isinstance(ci_state, dict) and bool(ci_state.get("is_draft")))
    )

    if resolved_pr_state in ("MERGED", "CLOSED"):
        return {"decision": "allow"}

    sync = git_state or {"dirty": False, "unpushed": False}
    if window["mode"] == "wrap_up":
        if sync.get("dirty") or sync.get("unpushed"):
            return {
                "decision": "block",
                "reason": (
                    f"即将进入 {window['next_peak']} 高峰时段（{window['label']}），"
                    "请立刻执行 git commit 与 git push（如尚未建 PR 请挂 Draft PR），"
                    "禁止提交本地 TODO.md，然后结束。"
                ),
            }
        if ci_state is not None and not ci_state.get("ok"):
            return {
                "decision": "block",
                "reason": (
                    f"远端 CI 检查未通过（{ci_state.get('summary') or 'CI 失败'}），"
                    "请本地复现修复并推送确认变绿后再暂停。"
                ),
            }
        return {"decision": "allow"}

    if gate_result is not None and not gate_result.get("ok"):
        return {
            "decision": "block",
            "reason": (
                f"本地门禁尚未通过（{gate_result.get('summary') or 'verify-governance/abi/unittest/bootstrap 失败'}），"
                "请修复后再结束当前轮次。"
            ),
        }

    if sync.get("dirty") or sync.get("unpushed"):
        return {
            "decision": "block",
            "reason": (
                "本地仍有未提交或未推送的改动，请先执行 git commit 与 git push"
                "（如尚未建 PR 请挂 Draft PR，禁止自合 PR），然后再结束。"
            ),
        }

    if ci_state is not None and not ci_state.get("ok"):
        return {
            "decision": "block",
            "reason": (
                f"CI/CD 监工拦截（{ci_state.get('summary') or 'CI 未通过'}），"
                "请复现修复、推送并确认 PR 检查全绿后再结束。"
            ),
        }

    pr_open_and_green = (
        resolved_pr_state == "OPEN"
        and not resolved_is_draft
        and not sync.get("dirty")
        and not sync.get("unpushed")
        and (gate_result is None or bool(gate_result.get("ok")))
        and bool(ci_state and ci_state.get("ok"))
    )
    if not pr_open_and_green:
        pending = extract_pending_tracker_tasks(tracker_body, tracker_kind)
        if pending:
            return {
                "decision": "block",
                "reason": (
                    f"{source or '关联 GitHub Issue/PR'} 仍有 {len(pending)} 项待办未完成"
                    f"（下一项：「{pending[0]}」），请继续完成、跑通验证并勾选进度后再结束。"
                ),
            }

    return {"decision": "allow"}


# ---------------------------------------------------------------------------
# Night Relay Mode (FERMIX_NIGHT_RELAY=1, opt-in Stop-hook DAG relay)
# ---------------------------------------------------------------------------

RELAY_BLOCKING_LABELS: frozenset[str] = frozenset(
    {"blocked", "needs-human", "do-not-merge", "wip", "hold"}
)
RELAY_AUTOMERGE_LABELS: frozenset[str] = frozenset(
    {"auto-merge", "automerge", "ci:auto-merge"}
)
DEPENDS_ON_RE = re.compile(
    r"(?:depends\s+on|blocked\s+by|requires)\s*:?\s*((?:#\d+(?:\s*,\s*|\s+and\s+|\s+)*)+)",
    re.IGNORECASE,
)
LINKED_ISSUE_RE = re.compile(
    r"(?:closes|fixes|resolves|refs?)\s*:?\s*#(\d+)",
    re.IGNORECASE,
)
ISSUE_NUM_RE = re.compile(r"#(\d+)")


def is_night_relay_enabled() -> bool:
    return os.environ.get("FERMIX_NIGHT_RELAY", "").strip() == "1"


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


def get_relay_state_path(cwd: str) -> str:
    override = os.environ.get("FERMIX_HOOK_STATE_FILE", "").strip()
    if override:
        return override
    session_key = (
        os.environ.get("TRAE_SESSION_ID")
        or os.environ.get("SESSION_ID")
        or str(os.getppid())
    ).strip()
    safe_cwd = re.sub(r"[^a-zA-Z0-9_.-]+", "_", os.path.abspath(cwd))[-40:]
    safe_sess = re.sub(r"[^a-zA-Z0-9_.-]+", "_", session_key)[:32]
    return os.path.join(tempfile.gettempdir(), f"fermix_night_relay_{safe_cwd}_{safe_sess}.json")


def load_relay_state(state_path: str) -> dict[str, Any]:
    default_state: dict[str, Any] = {
        "completed_issues": [],
        "attempted_issues": [],
        "last_head": "",
        "consecutive_retries": 0,
    }
    try:
        with open(state_path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return default_state
        return {
            "completed_issues": [int(x) for x in data.get("completed_issues", []) if str(x).isdigit()],
            "attempted_issues": [int(x) for x in data.get("attempted_issues", []) if str(x).isdigit()],
            "last_head": str(data.get("last_head") or ""),
            "consecutive_retries": max(0, int(data.get("consecutive_retries") or 0)),
        }
    except (OSError, ValueError, TypeError):
        return default_state


def save_relay_state(state_path: str, state: dict[str, Any]) -> None:
    try:
        parent = os.path.dirname(state_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _extract_label_names(item: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for lbl in item.get("labels") or []:
        if isinstance(lbl, dict):
            name = str(lbl.get("name") or "").strip().lower()
        else:
            name = str(lbl).strip().lower()
        if name:
            names.add(name)
    return names


def parse_issue_dependencies(body: str) -> list[int]:
    deps: list[int] = []
    seen: set[int] = set()
    for match in DEPENDS_ON_RE.finditer(body or ""):
        for num_match in ISSUE_NUM_RE.finditer(match.group(1)):
            num = int(num_match.group(1))
            if num not in seen:
                seen.add(num)
                deps.append(num)
    return deps


def extract_linked_issue_numbers(pr_data: dict[str, Any]) -> set[int]:
    linked: set[int] = set()
    body = str(pr_data.get("body") or "")
    for match in LINKED_ISSUE_RE.finditer(body):
        linked.add(int(match.group(1)))
    branch = str(pr_data.get("headRefName") or "")
    if branch:
        bmatch = re.search(r"(?:^|[/-])issue[/-]?(\d+)\b", branch, re.IGNORECASE)
        if bmatch:
            linked.add(int(bmatch.group(1)))
    return linked


def extract_claimed_issue_numbers(open_prs: list[dict[str, Any]]) -> set[int]:
    claimed: set[int] = set()
    for pr in open_prs:
        if isinstance(pr, dict):
            claimed.update(extract_linked_issue_numbers(pr))
    return claimed


def find_upstream_pr_for_issue(
    dep_issue: int, open_prs: list[dict[str, Any]]
) -> dict[str, Any] | None:
    for pr in open_prs:
        if not isinstance(pr, dict):
            continue
        if dep_issue in extract_linked_issue_numbers(pr):
            return pr
    return None


def evaluate_upstream_automerge_eligibility(pr_data: dict[str, Any]) -> dict[str, str]:
    """Classify an upstream PR as `merged`, `wait`, or `abort`."""
    state = str(pr_data.get("state") or "").strip().upper()
    if state == "MERGED":
        return {"status": "merged", "reason": "upstream PR already merged"}
    if state == "CLOSED":
        return {"status": "abort", "reason": "upstream PR closed without merge"}

    if bool(pr_data.get("isDraft")):
        return {"status": "abort", "reason": "upstream PR is draft"}

    labels = _extract_label_names(pr_data)
    blocking = sorted(labels & RELAY_BLOCKING_LABELS)
    if blocking:
        return {
            "status": "abort",
            "reason": f"upstream PR has blocking label(s): {', '.join(blocking)}",
        }

    merge_state = str(pr_data.get("mergeStateStatus") or "").strip().upper()
    mergeable = str(pr_data.get("mergeable") or "").strip().upper()
    if merge_state in ("DIRTY", "CONFLICTING") or mergeable == "CONFLICTING":
        return {"status": "abort", "reason": "upstream PR has merge conflicts"}

    has_auto_merge = bool(pr_data.get("autoMergeRequest")) or bool(
        labels & RELAY_AUTOMERGE_LABELS
    )
    if not has_auto_merge:
        return {"status": "abort", "reason": "upstream PR does not have auto-merge enabled"}

    rollup = pr_data.get("statusCheckRollup")
    if isinstance(rollup, list):
        failed, _pending = classify_ci_rollup([r for r in rollup if isinstance(r, dict)])
        if failed:
            return {
                "status": "abort",
                "reason": f"upstream PR has failing CI checks: {', '.join(failed[:3])}",
            }

    return {"status": "wait", "reason": "upstream PR eligible for auto-merge wait"}


def fetch_ready_issues(cwd: str) -> list[dict[str, Any]]:
    try:
        res = subprocess.run(
            [
                "gh",
                "issue",
                "list",
                "--label",
                "agent:ready",
                "--state",
                "open",
                "--json",
                "number,title,body,labels",
            ],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        data = json.loads(res.stdout)
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    except (subprocess.SubprocessError, ValueError, OSError):
        return []


def fetch_open_prs(cwd: str) -> list[dict[str, Any]]:
    try:
        res = subprocess.run(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "open",
                "--json",
                "number,title,body,headRefName,state,isDraft,autoMergeRequest,mergeStateStatus,labels,statusCheckRollup",
            ],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        data = json.loads(res.stdout)
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    except (subprocess.SubprocessError, ValueError, OSError):
        return []


def fetch_pr_by_number(cwd: str, pr_number: int) -> dict[str, Any] | None:
    try:
        res = subprocess.run(
            [
                "gh",
                "pr",
                "view",
                str(pr_number),
                "--json",
                "number,state,isDraft,autoMergeRequest,mergeStateStatus,mergeable,mergeCommit,labels,statusCheckRollup",
            ],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        data = json.loads(res.stdout)
        return data if isinstance(data, dict) else None
    except (subprocess.SubprocessError, ValueError, OSError):
        return None


def wait_for_upstream_pr_merge(
    cwd: str,
    pr_number: int,
    *,
    timeout_seconds: float | None = None,
    poll_interval_seconds: float | None = None,
    fetch_pr_fn: Callable[[str, int], dict[str, Any] | None] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    monotonic_fn: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """Poll an upstream PR in Python until MERGED, ineligible, or timeout."""
    timeout = (
        _env_float("FERMIX_HOOK_WAIT_TIMEOUT", 600.0)
        if timeout_seconds is None
        else max(0.0, timeout_seconds)
    )
    interval = (
        _env_float("FERMIX_HOOK_POLL_INTERVAL", 20.0)
        if poll_interval_seconds is None
        else max(0.0, poll_interval_seconds)
    )
    fetcher = fetch_pr_fn or fetch_pr_by_number
    sleeper = sleep_fn or _time.sleep
    clock = monotonic_fn or _time.monotonic
    deadline = clock() + timeout

    while True:
        pr_data = fetcher(cwd, pr_number)
        if not isinstance(pr_data, dict):
            return {"merged": False, "reason": f"unable to inspect upstream PR #{pr_number}"}

        elig = evaluate_upstream_automerge_eligibility(pr_data)
        if elig["status"] == "merged":
            merge_commit = pr_data.get("mergeCommit")
            merge_sha = ""
            if isinstance(merge_commit, dict):
                merge_sha = str(merge_commit.get("oid") or "").strip()
            return {
                "merged": True,
                "pr_number": pr_number,
                "merge_commit": merge_sha,
                "reason": elig["reason"],
            }
        if elig["status"] == "abort":
            return {"merged": False, "pr_number": pr_number, "reason": elig["reason"]}

        remaining = deadline - clock()
        if remaining <= 0:
            return {
                "merged": False,
                "pr_number": pr_number,
                "reason": f"timeout waiting for upstream PR #{pr_number} auto-merge ({timeout:.0f}s)",
            }
        sleeper(min(interval, remaining))


def sync_origin_main(cwd: str, merge_commit_sha: str = "") -> bool:
    """Fetch origin and optionally verify origin/main contains merge_commit_sha."""
    try:
        subprocess.run(
            ["git", "-C", cwd, "fetch", "origin"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        if merge_commit_sha:
            subprocess.run(
                ["git", "-C", cwd, "merge-base", "--is-ancestor", merge_commit_sha, "origin/main"],
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def select_next_relay_candidate(
    ready_issues: list[dict[str, Any]],
    open_prs: list[dict[str, Any]],
    *,
    excluded_issues: set[int] | None = None,
) -> dict[str, Any] | None:
    """Pick the best next `agent:ready` issue: immediate no-dep first, then wait-on-PR."""
    excluded = excluded_issues or set()
    claimed = extract_claimed_issue_numbers(open_prs)

    immediate: list[tuple[int, int, dict[str, Any]]] = []
    waiting: list[tuple[int, int, dict[str, Any], list[dict[str, Any]]]] = []

    for issue in ready_issues:
        num = issue.get("number")
        if not isinstance(num, int) or num in excluded or num in claimed:
            continue
        labels = _extract_label_names(issue)
        no_seed_priority = 0 if "track:no-seed" in labels else 1
        deps = parse_issue_dependencies(str(issue.get("body") or ""))
        upstream_prs: list[dict[str, Any]] = []
        for dep in deps:
            pr = find_upstream_pr_for_issue(dep, open_prs)
            if pr is not None:
                upstream_prs.append(pr)

        if not upstream_prs:
            immediate.append((no_seed_priority, num, issue))
        else:
            waiting.append((no_seed_priority, num, issue, upstream_prs))

    if immediate:
        immediate.sort(key=lambda item: (item[0], item[1]))
        return {"issue": immediate[0][2], "upstream_prs": []}

    if waiting:
        waiting.sort(key=lambda item: (item[0], item[1]))
        return {"issue": waiting[0][2], "upstream_prs": waiting[0][3]}

    return None


def _get_head_sha(cwd: str) -> str:
    try:
        return _run_git(cwd, ["rev-parse", "HEAD"])
    except (subprocess.SubprocessError, OSError):
        return ""


def evaluate_night_relay(
    cwd: str,
    *,
    git_state: dict[str, bool],
    current_issue: str = "",
    state_path: str | None = None,
    max_chain: int | None = None,
    max_retries: int | None = None,
    wait_timeout_seconds: float | None = None,
    poll_interval_seconds: float | None = None,
    ready_issues_fn: Callable[[str], list[dict[str, Any]]] | None = None,
    open_prs_fn: Callable[[str], list[dict[str, Any]]] | None = None,
    fetch_pr_fn: Callable[[str, int], dict[str, Any] | None] | None = None,
    sync_fn: Callable[[str, str], bool] | None = None,
    head_sha_fn: Callable[[str], str] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    monotonic_fn: Callable[[], float] | None = None,
) -> dict[str, str]:
    """Run opt-in night relay selection, optional auto-merge wait, and safety fuses."""
    if not is_night_relay_enabled():
        return {"decision": "allow"}

    if git_state.get("dirty") or git_state.get("unpushed"):
        return {"decision": "allow"}

    resolved_max_chain = (
        _env_int("FERMIX_HOOK_MAX_CHAIN", 2) if max_chain is None else max(0, max_chain)
    )
    resolved_max_retries = (
        _env_int("FERMIX_HOOK_MAX_RETRIES", 2) if max_retries is None else max(0, max_retries)
    )
    resolved_state_path = state_path or get_relay_state_path(cwd)
    state = load_relay_state(resolved_state_path)

    completed: list[int] = list(state["completed_issues"])
    attempted: list[int] = list(state["attempted_issues"])
    if current_issue and current_issue.isdigit():
        cur_num = int(current_issue)
        if cur_num not in completed:
            completed.append(cur_num)

    if len(completed) >= resolved_max_chain:
        state["completed_issues"] = completed
        save_relay_state(resolved_state_path, state)
        return {"decision": "allow"}

    current_head = (head_sha_fn or _get_head_sha)(cwd)
    if state["last_head"] and current_head and current_head == state["last_head"]:
        state["consecutive_retries"] += 1
        state["completed_issues"] = completed
        save_relay_state(resolved_state_path, state)
        if state["consecutive_retries"] >= resolved_max_retries or attempted:
            return {"decision": "allow"}

    if state["consecutive_retries"] >= resolved_max_retries:
        return {"decision": "allow"}

    ready_issues = (ready_issues_fn or fetch_ready_issues)(cwd)
    open_prs = (open_prs_fn or fetch_open_prs)(cwd)

    excluded = set(completed) | set(attempted)
    candidate = select_next_relay_candidate(ready_issues, open_prs, excluded_issues=excluded)
    if candidate is None:
        return {"decision": "allow"}

    next_issue = candidate["issue"]
    next_num = int(next_issue["number"])
    next_title = str(next_issue.get("title") or "").strip()
    upstream_prs: list[dict[str, Any]] = candidate["upstream_prs"]

    waited_notes: list[str] = []
    if upstream_prs:
        syncer = sync_fn or sync_origin_main
        for upr in upstream_prs:
            upr_num = upr.get("number")
            if not isinstance(upr_num, int):
                return {"decision": "allow"}
            wait_res = wait_for_upstream_pr_merge(
                cwd,
                upr_num,
                timeout_seconds=wait_timeout_seconds,
                poll_interval_seconds=poll_interval_seconds,
                fetch_pr_fn=fetch_pr_fn,
                sleep_fn=sleep_fn,
                monotonic_fn=monotonic_fn,
            )
            if not wait_res.get("merged"):
                return {"decision": "allow"}
            merge_sha = str(wait_res.get("merge_commit") or "")
            if not syncer(cwd, merge_sha):
                return {"decision": "allow"}
            waited_notes.append(f"PR #{upr_num}")

    if next_num not in attempted:
        attempted.append(next_num)
    state["completed_issues"] = completed
    state["attempted_issues"] = attempted
    state["last_head"] = current_head
    state["consecutive_retries"] = 0
    save_relay_state(resolved_state_path, state)

    branch_name = f"feat/issue-{next_num}"
    sync_note = (
        f"上游 {', '.join(waited_notes)} 已 MERGED 并已同步 origin/main。"
        if waited_notes
        else "当前工作区干净且无阻塞上游 PR。"
    )
    title_suffix = f"（{next_title}）" if next_title else ""
    return {
        "decision": "block",
        "reason": (
            f"[Night Relay] {sync_note} "
            f"请认领下一项 agent:ready Issue #{next_num}{title_suffix}，"
            f"基于最新 origin/main 切新分支（`git checkout -b {branch_name} origin/main`），"
            "完成后按正常门禁提 PR。"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fermix Trae unattended supervisor hook")
    parser.add_argument("--event", default="")
    args = parser.parse_args(argv)

    raw_stdin = ""
    if not sys.stdin.isatty():
        try:
            raw_stdin = sys.stdin.read()
        except OSError:
            raw_stdin = ""

    payload: dict[str, Any] = {}
    if raw_stdin.strip():
        try:
            parsed = json.loads(raw_stdin)
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            payload = {}

    event_name = (
        args.event
        or str(payload.get("hook_event_name") or "")
        or os.environ.get("TRAE_HOOK_EVENT", "")
    )

    if event_name == "SessionStart":
        sys.stdout.write(json.dumps(format_session_start_output(), ensure_ascii=False) + "\n")
        return 0

    if event_name == "Stop":
        now = resolve_hook_now()
        window = get_trae_schedule_window(now)
        if window["mode"] == "peak":
            sys.stdout.write(json.dumps(format_stop_output({"decision": "allow"})) + "\n")
            return 0

        cwd = os.getcwd()
        ctx = resolve_tracking_context(cwd)
        tracker = fetch_github_tracker(cwd)
        body = str(tracker.get("body") or "") if tracker else ""
        source = str(tracker.get("source") or "") if tracker else ""
        tracker_kind = str(tracker.get("tracker_kind") or "issue") if tracker else "issue"
        pr_state = str(tracker.get("state") or "").upper() if tracker else ""
        is_draft = bool(tracker.get("is_draft", False)) if tracker else False

        git_state = get_git_sync_state(cwd)

        if pr_state in ("MERGED", "CLOSED"):
            if window["mode"] == "off_peak" and is_night_relay_enabled():
                relay_verdict = evaluate_night_relay(
                    cwd,
                    git_state=git_state,
                    current_issue=ctx["issue_num"],
                )
                sys.stdout.write(json.dumps(format_stop_output(relay_verdict)) + "\n")
                return 0
            sys.stdout.write(json.dumps(format_stop_output({"decision": "allow"})) + "\n")
            return 0

        if window["mode"] == "wrap_up":
            ci_state = check_pr_ci_status(cwd, block_on_pending=False)
            verdict = evaluate_stop_hook(
                body,
                now=now,
                source=source,
                tracker_kind=tracker_kind,
                git_state=git_state,
                ci_state=ci_state,
                pr_state=pr_state,
                is_draft=is_draft,
            )
            sys.stdout.write(json.dumps(format_stop_output(verdict)) + "\n")
            return 0

        if pr_state != "OPEN" or is_draft or git_state["dirty"] or git_state["unpushed"]:
            pre_check = evaluate_stop_hook(
                body,
                now=now,
                source=source,
                tracker_kind=tracker_kind,
                git_state=git_state,
                pr_state=pr_state,
                is_draft=is_draft,
            )
            if pre_check["decision"] == "block":
                sys.stdout.write(json.dumps(format_stop_output(pre_check)) + "\n")
                return 0

        should_run_gate = os.environ.get("TRAE_HOOK_SKIP_LOCAL_GATE") != "1" and (
            git_state["dirty"] or git_state["unpushed"] or bool(tracker)
        )
        gate_result = run_local_gate(cwd) if should_run_gate else {"ok": True}
        ci_state = check_pr_ci_status(cwd, block_on_pending=True)
        final_verdict = evaluate_stop_hook(
            body,
            now=now,
            source=source,
            tracker_kind=tracker_kind,
            git_state=git_state,
            gate_result=gate_result,
            ci_state=ci_state,
            pr_state=pr_state,
            is_draft=is_draft,
        )
        if final_verdict["decision"] == "allow" and is_night_relay_enabled():
            final_verdict = evaluate_night_relay(
                cwd,
                git_state=git_state,
                current_issue=ctx["issue_num"],
            )
        sys.stdout.write(json.dumps(format_stop_output(final_verdict)) + "\n")
        return 0

    verdict = evaluate_pre_tool_use(payload)
    sys.stdout.write(json.dumps(format_pre_tool_use_output(verdict)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
