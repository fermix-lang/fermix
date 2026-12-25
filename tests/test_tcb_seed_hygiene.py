"""Verification tests for TCB surface budgets and bootstrap seed commit-noise hygiene."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import yaml  # type: ignore[import-untyped]
except ModuleNotFoundError:  # pragma: no cover - toolchain without PyYAML
    yaml = None

ROOT = Path(__file__).resolve().parent.parent
SEED_PATH = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_C_PATH = ROOT / "runtime" / "fermix_std.c"
RUNTIME_H_PATH = ROOT / "runtime" / "fermix_std.h"
SEED_REFRESH_WF = ROOT / ".github" / "workflows" / "seed-refresh.yml"
TCB_AUDIT_DOC = ROOT / "docs" / "TCB_AUDIT.md"

# Generous regression ceilings above the measured baseline so unintended TCB bloat is caught.
SEED_MAX_BYTES = 15 * 1024 * 1024  # 15 MiB ceiling (baseline ~4.01 MiB)
RUNTIME_C_MAX_LINES = 4000        # baseline 2,292 lines
RUNTIME_H_MAX_LINES = 800         # baseline 325 lines


def _file_metrics(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    return data.count(b"\n"), len(data)


class TcbSeedHygieneTests(unittest.TestCase):
    def test_tcb_surface_files_exist_and_stay_within_budgets(self) -> None:
        seed_lines, seed_bytes = _file_metrics(SEED_PATH)
        rt_c_lines, rt_c_bytes = _file_metrics(RUNTIME_C_PATH)
        rt_h_lines, rt_h_bytes = _file_metrics(RUNTIME_H_PATH)

        self.assertGreater(seed_lines, 0)
        self.assertGreater(seed_bytes, 0)
        self.assertLessEqual(seed_bytes, SEED_MAX_BYTES, f"seed exceeded {SEED_MAX_BYTES} bytes: {seed_bytes}")

        self.assertGreater(rt_c_lines, 0)
        self.assertGreater(rt_c_bytes, 0)
        self.assertLessEqual(rt_c_lines, RUNTIME_C_MAX_LINES, f"fermix_std.c exceeded {RUNTIME_C_MAX_LINES} lines")

        self.assertGreater(rt_h_lines, 0)
        self.assertGreater(rt_h_bytes, 0)
        self.assertLessEqual(rt_h_lines, RUNTIME_H_MAX_LINES, f"fermix_std.h exceeded {RUNTIME_H_MAX_LINES} lines")

    def test_gitattributes_marks_seed_generated_and_suppresses_diff(self) -> None:
        proc = subprocess.run(
            ["git", "check-attr", "-a", "bootstrap/seed/fermix1.c"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        attrs: dict[str, str] = {}
        for line in proc.stdout.splitlines():
            parts = [p.strip() for p in line.split(":", 2)]
            if len(parts) == 3:
                attrs[parts[1]] = parts[2]

        self.assertEqual(attrs.get("linguist-generated"), "true")
        self.assertEqual(attrs.get("diff"), "unset")
        self.assertEqual(attrs.get("text"), "set")
        self.assertEqual(attrs.get("eol"), "lf")

    def test_git_diff_quiet_still_detects_edits_with_diff_unset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)

            (repo / ".gitattributes").write_text(
                "bootstrap/seed/fermix1.c text eol=lf linguist-generated=true -diff\n",
                encoding="utf-8",
            )
            seed = repo / "bootstrap" / "seed" / "fermix1.c"
            seed.parent.mkdir(parents=True, exist_ok=True)
            seed.write_text("int seed = 1;\n", encoding="utf-8")

            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

            clean = subprocess.run(
                ["git", "diff", "--quiet", "bootstrap/seed/fermix1.c"],
                cwd=repo,
                check=False,
            )
            self.assertEqual(clean.returncode, 0, "Expected exit code 0 when seed is unchanged")

            seed.write_text("int seed = 2;\n", encoding="utf-8")
            dirty = subprocess.run(
                ["git", "diff", "--quiet", "bootstrap/seed/fermix1.c"],
                cwd=repo,
                check=False,
            )
            self.assertEqual(dirty.returncode, 1, "Expected exit code 1 when seed content changes")

    def test_seed_refresh_workflow_yaml_and_coalesced_triggers(self) -> None:
        raw = SEED_REFRESH_WF.read_text(encoding="utf-8")
        if yaml is not None:
            data = yaml.safe_load(raw)
            self.assertIsInstance(data, dict)

            # PyYAML parses top-level YAML 1.1 key `on:` as boolean True.
            on_cfg = data.get("on") if "on" in data else data.get(True)
            self.assertIsInstance(on_cfg, dict, "seed-refresh.yml must define an `on:` mapping")
            self.assertNotIn("push", on_cfg, "seed-refresh.yml must not trigger on every push to main")
            self.assertIn("schedule", on_cfg)
            self.assertIn("release", on_cfg)
            self.assertIn("workflow_dispatch", on_cfg)

            concurrency = data.get("concurrency")
            self.assertIsInstance(concurrency, dict)
            self.assertEqual(concurrency.get("group"), "seed-refresh-main")
            self.assertIs(concurrency.get("cancel-in-progress"), True)
        else:
            on_block = raw.split("concurrency:", 1)[0]
            self.assertIn("on:", on_block)
            self.assertNotIn("\n  push:", on_block)
            self.assertIn("\n  schedule:", on_block)
            self.assertIn("\n  release:", on_block)
            self.assertIn("\n  workflow_dispatch:", on_block)
            self.assertIn("group: seed-refresh-main", raw)
            self.assertIn("cancel-in-progress: true", raw)

        self.assertIn("git diff --quiet bootstrap/seed/fermix1.c", raw)

    def test_tcb_audit_doc_exists_and_references_tcb_surface(self) -> None:
        text = TCB_AUDIT_DOC.read_text(encoding="utf-8")
        for needle in (
            "bootstrap/seed/fermix1.c",
            "runtime/fermix_std.c",
            "runtime/fermix_std.h",
            "linguist-generated=true",
            "seed-refresh.yml",
            "ci.yml",
        ):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
