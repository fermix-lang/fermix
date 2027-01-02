#!/usr/bin/env python3
"""Unit tests for standalone zero-dependency `scripts/abi_diff.py` and two-stage PR diff bot."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import abi_diff

CLI = SCRIPTS_DIR / "abi_diff.py"
SUMMARY_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "pr-abi-summary.yml"
COMMENT_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "pr-abi-comment.yml"
CI_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "ci.yml"


class AbiDiffUnitTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CLI), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_strip_provenance_header_block_and_line(self) -> None:
        src = (
            "/* fermix-provenance: compiler=fermix1 commit=abc123 */\n"
            "// fermix-provenance: target=x86_64-linux\n"
            "#pragma once\n"
            "int32_t foo(void);\n"
        )
        self.assertEqual(
            abi_diff.strip_provenance_header(src),
            "#pragma once\nint32_t foo(void);\n",
        )

    def test_strip_provenance_header_multiline_block(self) -> None:
        src = (
            "/* fermix-provenance:\n"
            " * tool: fermix1\n"
            " * hash: 0123456789abcdef\n"
            " */\n"
            "typedef struct S { int32_t x; } S;\n"
        )
        self.assertEqual(
            abi_diff.strip_provenance_header(src),
            "typedef struct S { int32_t x; } S;\n",
        )

    def test_strip_provenance_preserves_non_provenance_and_embedded(self) -> None:
        leading_comment = "/* Generated header license */\n// fermix-provenance: late\nint x;\n"
        self.assertEqual(abi_diff.strip_provenance_header(leading_comment), leading_comment)

        fmxi = '// fermix-module-interface v1.0\nabi_version = "FMX1";\n'
        self.assertEqual(abi_diff.strip_provenance_header(fmxi), fmxi)

        embedded = "int x = 1;\n/* fermix-provenance: embedded */\nint y = 2;\n"
        self.assertEqual(abi_diff.strip_provenance_header(embedded), embedded)

    def test_identical_files_and_dirs_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            f1 = base / "a.h"
            f2 = base / "b.h"
            content = "typedef struct Money { int64_t cents; } Money;\n"
            f1.write_text(content, encoding="utf-8")
            f2.write_text(content, encoding="utf-8")

            ok, out = abi_diff.diff_abi_paths(f1, f2)
            self.assertTrue(ok)
            self.assertEqual(out, "")

            proc = self._run_cli(str(f1), str(f2))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(proc.stdout, "")

            d1 = base / "d1"
            d2 = base / "d2"
            (d1 / "sub").mkdir(parents=True)
            (d2 / "sub").mkdir(parents=True)
            (d1 / "sub" / "api.h").write_text(content, encoding="utf-8")
            (d2 / "sub" / "api.h").write_text(content, encoding="utf-8")

            proc_dir = self._run_cli(str(d1), str(d2))
            self.assertEqual(proc_dir.returncode, 0, proc_dir.stdout + proc_dir.stderr)
            self.assertEqual(proc_dir.stdout, "")

    def test_provenance_only_difference(self) -> None:
        old = (
            "/* fermix-provenance: build=100 ts=2026-12-01 */\n"
            "// fermix-provenance: host=ci-1\n"
            "int64_t add(int64_t a, int64_t b);\n"
        )
        new = (
            "/* fermix-provenance: build=101 ts=2026-12-17 */\n"
            "// fermix-provenance: host=ci-2\n"
            "int64_t add(int64_t a, int64_t b);\n"
        )
        self.assertEqual(abi_diff.diff_abi_texts(old, new, ignore_provenance=True), [])
        strict_lines = abi_diff.diff_abi_texts(old, new, ignore_provenance=False)
        self.assertTrue(strict_lines)
        self.assertIn("-/* fermix-provenance: build=100", "".join(strict_lines))
        self.assertIn("+/* fermix-provenance: build=101", "".join(strict_lines))

        with tempfile.TemporaryDirectory() as tmp:
            p_old = Path(tmp) / "old.h"
            p_new = Path(tmp) / "new.h"
            p_old.write_text(old, encoding="utf-8")
            p_new.write_text(new, encoding="utf-8")

            proc_default = self._run_cli(str(p_old), str(p_new))
            self.assertEqual(proc_default.returncode, 0, proc_default.stdout + proc_default.stderr)

            proc_strict = self._run_cli(str(p_old), str(p_new), "--strict-provenance")
            self.assertEqual(proc_strict.returncode, 1)
            self.assertIn("fermix-provenance", proc_strict.stdout)

    def test_real_abi_difference_always_flagged(self) -> None:
        old = (
            "/* fermix-provenance: build=1 */\n"
            "typedef struct S { int32_t a; } S;\n"
        )
        new = (
            "/* fermix-provenance: build=2 */\n"
            "typedef struct S { int64_t a; } S;\n"
        )
        lines = abi_diff.diff_abi_texts(old, new, ignore_provenance=True)
        diff_str = "".join(lines)
        self.assertIn("-typedef struct S { int32_t a; } S;", diff_str)
        self.assertIn("+typedef struct S { int64_t a; } S;", diff_str)

        with tempfile.TemporaryDirectory() as tmp:
            p_old = Path(tmp) / "old.h"
            p_new = Path(tmp) / "new.h"
            p_old.write_text(old, encoding="utf-8")
            p_new.write_text(new, encoding="utf-8")

            proc = self._run_cli(str(p_old), str(p_new))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("---", proc.stdout)
            self.assertIn("+++", proc.stdout)
            self.assertIn("int64_t", proc.stdout)

    def test_directory_diff_missing_and_added_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            d_old = base / "old"
            d_new = base / "new"
            d_old.mkdir()
            d_new.mkdir()

            (d_old / "kept.h").write_text("int kept(void);\n", encoding="utf-8")
            (d_new / "kept.h").write_text("int kept(void);\n", encoding="utf-8")
            (d_old / "removed.h").write_text("int old_fn(void);\n", encoding="utf-8")
            (d_new / "added.h").write_text("int new_fn(void);\n", encoding="utf-8")

            proc = self._run_cli(str(d_old), str(d_new))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("removed.h", proc.stdout)
            self.assertIn("added.h", proc.stdout)
            self.assertNotIn("kept.h", proc.stdout)

    def test_non_provenance_leading_comment_difference_flagged(self) -> None:
        old = "/* ABI contract v1 */\nint f(void);\n"
        new = "/* ABI contract v2 */\nint f(void);\n"
        lines = abi_diff.diff_abi_texts(old, new, ignore_provenance=True)
        self.assertTrue(lines)
        diff_str = "".join(lines)
        self.assertIn("-/* ABI contract v1 */", diff_str)
        self.assertIn("+/* ABI contract v2 */", diff_str)

        with tempfile.TemporaryDirectory() as tmp:
            p_old = Path(tmp) / "old.h"
            p_new = Path(tmp) / "new.h"
            p_old.write_text(old, encoding="utf-8")
            p_new.write_text(new, encoding="utf-8")

            proc = self._run_cli(str(p_old), str(p_new))
            self.assertEqual(proc.returncode, 1)


class SemanticPrSummaryTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CLI), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_l1_classification_no_abi_change(self) -> None:
        diff_text = (
            "diff --git a/README.md b/README.md\n"
            "--- a/README.md\n"
            "+++ b/README.md\n"
            "@@ -1 +1,2 @@\n"
            "+Updated intro paragraph.\n"
            "diff --git a/tests/abi_v1_rc_golden/resilient_export.h b/tests/abi_v1_rc_golden/resilient_export.h\n"
            "--- a/tests/abi_v1_rc_golden/resilient_export.h\n"
            "+++ b/tests/abi_v1_rc_golden/resilient_export.h\n"
            "@@ -1 +1 @@\n"
            "-/* fermix-provenance: build=1 */\n"
            "+/* fermix-provenance: build=2 */\n"
        )
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(report.abi.classification, abi_diff.ABI_CLASS_NONE)
        self.assertEqual(report.abi.touched_files, ())
        self.assertEqual(report.high_risk_files, ())
        self.assertFalse(report.capability_tcb.red_team_recommended)
        self.assertEqual(report.subsystem_counts["docs"], 1)
        self.assertEqual(report.subsystem_counts["tests"], 1)

    def test_l1_classification_additive_exports_diags_and_cli(self) -> None:
        diff_text = (
            "diff --git a/tests/abi_v1_rc_golden/resilient_export.fmxi b/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "--- a/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "+++ b/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "@@ -12,0 +13 @@\n"
            '+@export("C") pub fn account_balance(acc: Account) -> Money;\n'
            "diff --git a/bootstrap/stage1/src/cli.fmx b/bootstrap/stage1/src/cli.fmx\n"
            "--- a/bootstrap/stage1/src/cli.fmx\n"
            "+++ b/bootstrap/stage1/src/cli.fmx\n"
            "@@ -40,0 +41,2 @@\n"
            '+    if cstr_eq(cmd, "explain-diff") { return 0; }\n'
            '+    emit_diag(out, "E9012", "new diagnostic");\n'
            "diff --git a/examples/demo.fmx b/examples/demo.fmx\n"
            "--- a/examples/demo.fmx\n"
            "+++ b/examples/demo.fmx\n"
            "@@ -5,0 +6,2 @@\n"
            "+@frozen pub struct Vec2 { pub x: f64, pub y: f64 }\n"
            "+export fn demo_helper(x: i64) -> i64 { return x; }\n"
        )
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(report.abi.classification, abi_diff.ABI_CLASS_ADDITIVE)
        self.assertEqual(report.abi.added_diagnostic_codes, ("E9012",))
        self.assertEqual(report.abi.added_cli_subcommands, ("explain-diff",))
        self.assertTrue(
            any("account_balance" in d for d in report.abi.added_declarations),
            report.abi.added_declarations,
        )
        self.assertTrue(
            any("Vec2" in d for d in report.abi.added_declarations),
            report.abi.added_declarations,
        )
        md = abi_diff.render_pr_summary_markdown(report)
        self.assertIn(abi_diff.STICKY_COMMENT_MARKER, md)
        self.assertIn("L1 · Contract & ABI Surface", md)
        self.assertIn("E9012", md)
        self.assertIn("explain-diff", md)

    def test_l1_classification_breaking_and_fail_on_breaking_flag(self) -> None:
        diff_text = (
            "diff --git a/tests/abi_v1_rc_golden/resilient_export.fmxi b/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "--- a/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "+++ b/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "@@ -10,2 +10 @@\n"
            '-@export("C") pub fn money_add(a: Money, b: Money) -> Money;\n'
            "-vwt fmx_vwt_resilient_export_Account {\n"
            "+vwt fmx_vwt_resilient_export_Account {\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            diff_path = Path(tmp) / "breaking.diff"
            json_path = Path(tmp) / "pr-diff-report.json"
            diff_path.write_text(diff_text, encoding="utf-8")

            # Default radar mode exits 0 even on breaking ABI changes.
            proc_radar = self._run_cli(
                "--pr-summary",
                "--diff-file",
                str(diff_path),
                "--json-out",
                str(json_path),
                "--markdown",
            )
            self.assertEqual(proc_radar.returncode, 0, proc_radar.stdout + proc_radar.stderr)
            self.assertIn(abi_diff.ABI_CLASS_BREAKING, proc_radar.stdout)

            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "fermix-pr-diff-v1")
            self.assertEqual(payload["l1_contract_abi"]["classification"], abi_diff.ABI_CLASS_BREAKING)

            # Optional hard-enforcement flag exits 1 on breaking ABI changes.
            proc_strict = self._run_cli(
                "--pr-summary",
                "--diff-file",
                str(diff_path),
                "--fail-on-breaking",
                "--markdown",
            )
            self.assertEqual(proc_strict.returncode, 1)

    def test_l2_raw_capabilities_and_high_risk_tcb(self) -> None:
        diff_text = (
            "diff --git a/bootstrap/stage1/src/checker.fmx b/bootstrap/stage1/src/checker.fmx\n"
            "--- a/bootstrap/stage1/src/checker.fmx\n"
            "+++ b/bootstrap/stage1/src/checker.fmx\n"
            "@@ -1 +1,3 @@\n"
            '+    emit_diag(out, "E2007", "`raw(Mem)` string literal should be ignored");\n'
            "+    raw(Mem, FFI) { memcpy(dst, src, n); }\n"
            "diff --git a/runtime/fermix_std.c b/runtime/fermix_std.c\n"
            "--- a/runtime/fermix_std.c\n"
            "+++ b/runtime/fermix_std.c\n"
            "@@ -1 +1,2 @@\n"
            "+/* runtime */\n"
            "diff --git a/tools/fermix-pkg/src/main.fmx b/tools/fermix-pkg/src/main.fmx\n"
            "--- a/tools/fermix-pkg/src/main.fmx\n"
            "+++ b/tools/fermix-pkg/src/main.fmx\n"
            "@@ -1 +1,2 @@\n"
            "+    raw(IO) { write_fd(1, buf); }\n"
        )
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(
            report.high_risk_files,
            (
                "bootstrap/stage1/src/checker.fmx",
                "runtime/fermix_std.c",
                "tools/fermix-pkg/src/main.fmx",
            ),
        )
        self.assertEqual(len(report.capability_tcb.added_raw_capabilities), 2)
        self.assertEqual(report.capability_tcb.added_raw_kinds, ("FFI", "IO", "Mem"))
        self.assertTrue(report.capability_tcb.red_team_recommended)

        md = abi_diff.render_pr_summary_markdown(report)
        self.assertIn("L2 · Capability & TCB Boundary", md)
        self.assertIn("Red-Team / Doc Tavern v4", md)
        self.assertIn("`raw(FFI)`", md)
        self.assertIn("`raw(IO)`", md)
        self.assertIn("`raw(Mem)`", md)

    def test_l3_assertions_and_test_naming_violations(self) -> None:
        diff_text = (
            "diff --git a/tests/test_issue_42_regression.py b/tests/test_issue_42_regression.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/tests/test_issue_42_regression.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+    self.assertEqual(1, 1)\n"
            "diff --git a/bootstrap/stage1/tests/rfc_99_edge_case.fmx b/bootstrap/stage1/tests/rfc_99_edge_case.fmx\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/bootstrap/stage1/tests/rfc_99_edge_case.fmx\n"
            "@@ -0,0 +1,2 @@\n"
            "+@assert(x > 0);\n"
            "diff --git a/tests/test_existing.py b/tests/test_existing.py\n"
            "--- a/tests/test_existing.py\n"
            "+++ b/tests/test_existing.py\n"
            "@@ -10,4 +10 @@\n"
            "-    self.assertEqual(a, b)\n"
            "-    self.assertRaises(RuntimeError, fn)\n"
            "-    assert ok\n"
            "-    FMX_TRAP(0)\n"
            "+    _Static_assert(1, \"ok\")\n"
        )
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(report.assertions.added, 3)
        self.assertEqual(report.assertions.removed, 4)
        self.assertEqual(report.assertions.net_delta, -1)
        self.assertEqual(len(report.test_entropy.naming_violations), 2)
        violated_files = [v.file for v in report.test_entropy.naming_violations]
        self.assertIn("tests/test_issue_42_regression.py", violated_files)
        self.assertIn("bootstrap/stage1/tests/rfc_99_edge_case.fmx", violated_files)

        payload = report.to_dict()
        self.assertTrue(payload["l3_test_entropy"]["assertion_delta"]["warning"])
        self.assertEqual(len(payload["l3_test_entropy"]["test_naming_violations"]), 2)

        md = abi_diff.render_pr_summary_markdown(report)
        self.assertIn("L3 · Test & Entropy Health", md)
        self.assertIn("WARNING: Net test assertions decreased (`-1`)", md)
        self.assertIn("test_issue_42_regression.py", md)

    def test_two_stage_minimal_tcb_workflows_structure(self) -> None:
        self.assertTrue(SUMMARY_WORKFLOW_PATH.is_file(), f"Missing: {SUMMARY_WORKFLOW_PATH}")
        self.assertTrue(COMMENT_WORKFLOW_PATH.is_file(), f"Missing: {COMMENT_WORKFLOW_PATH}")

        summary_yml = SUMMARY_WORKFLOW_PATH.read_text(encoding="utf-8")
        comment_yml = COMMENT_WORKFLOW_PATH.read_text(encoding="utf-8")
        ci_yml = CI_WORKFLOW_PATH.read_text(encoding="utf-8")

        # Stage 1: strictly read-only pull_request artifact producer.
        self.assertIn("name: PR ABI Diff Summary", summary_yml)
        self.assertIn("pull_request:", summary_yml)
        self.assertIn("types: [opened, synchronize, reopened]", summary_yml)
        self.assertNotIn("pull_request_target", summary_yml)
        self.assertIn("contents: read", summary_yml)
        self.assertNotIn("pull-requests: write", summary_yml)
        self.assertIn("pr-abi-summary-${{ github.event.pull_request.number }}", summary_yml)
        self.assertIn("cancel-in-progress: true", summary_yml)
        self.assertIn("timeout-minutes:", summary_yml)
        self.assertIn("persist-credentials: false", summary_yml)
        self.assertIn("--json-out pr-diff-report.json", summary_yml)
        self.assertIn("actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9", summary_yml)

        ci_checkout_m = re.search(r"uses:\s*(actions/checkout@[0-9a-f]{40})", ci_yml)
        self.assertIsNotNone(ci_checkout_m)
        assert ci_checkout_m is not None
        self.assertIn(ci_checkout_m.group(1), summary_yml)

        # Stage 2: minimal-TCB workflow_run commenter (never checks out PR code).
        self.assertIn("name: PR ABI Diff Commenter", comment_yml)
        self.assertIn("workflow_run:", comment_yml)
        self.assertIn('workflows: ["PR ABI Diff Summary"]', comment_yml)
        self.assertIn("pull-requests: write", comment_yml)
        self.assertIn("actions: read", comment_yml)
        self.assertIn("github.event.workflow_run.event == 'pull_request'", comment_yml)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", comment_yml)
        self.assertNotIn("actions/checkout", comment_yml)
        # Top-level permissions must be read-only; write permissions scoped to job level.
        top_section = comment_yml.split("jobs:", 1)[0]
        self.assertIn("contents: read", top_section)
        self.assertNotIn("pull-requests: write", top_section)
        self.assertNotIn("issues: write", top_section)
        job_section = comment_yml.split("jobs:", 1)[1]
        self.assertIn("pull-requests: write", job_section)
        self.assertIn("issues: write", job_section)
        self.assertIn("actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333", comment_yml)
        self.assertIn("^[0-9]+$", comment_yml)
        # Fail-closed workflow_run -> PR trust boundary verification before any write.
        self.assertIn("WORKFLOW_RUN_ID: ${{ github.event.workflow_run.id }}", comment_yml)
        self.assertIn("WORKFLOW_RUN_HEAD_SHA: ${{ github.event.workflow_run.head_sha }}", comment_yml)
        self.assertIn('gh api "repos/${REPO}/actions/runs/${WORKFLOW_RUN_ID}"', comment_yml)
        self.assertIn('gh api "repos/${REPO}/pulls/${PR_NUMBER}"', comment_yml)
        verify_idx = comment_yml.index('gh api "repos/${REPO}/actions/runs/${WORKFLOW_RUN_ID}"')
        write_idx = comment_yml.index("--method PATCH")
        self.assertLess(verify_idx, write_idx)
        self.assertIn(abi_diff.STICKY_COMMENT_MARKER, comment_yml)
        self.assertIn("--method PATCH", comment_yml)
        self.assertIn("--method POST", comment_yml)



    def test_review_and_impact_labels_and_comment_workflow_allowlist(self) -> None:
        docs_diff = """diff --git a/docs/guide.md b/docs/guide.md
--- a/docs/guide.md
+++ b/docs/guide.md
@@ -1 +1,2 @@
 # Guide
+Extra line
"""
        fast_report = abi_diff.analyze_pr_diff(docs_diff)
        self.assertEqual(fast_report.review_label, "review:fast")
        self.assertEqual(fast_report.impact_labels, ())
        self.assertEqual(fast_report.to_dict()["labels"]["all"], ["review:fast"])

        seed_tcb_diff = """diff --git a/runtime/fermix_std.c b/runtime/fermix_std.c
--- a/runtime/fermix_std.c
+++ b/runtime/fermix_std.c
@@ -1 +1,2 @@
+raw(Mem) { int x = 1; }
diff --git a/bootstrap/seed/fermix1.c b/bootstrap/seed/fermix1.c
--- a/bootstrap/seed/fermix1.c
+++ b/bootstrap/seed/fermix1.c
@@ -1 +1,2 @@
+/* seed */
"""
        deep_report = abi_diff.analyze_pr_diff(seed_tcb_diff)
        self.assertEqual(deep_report.review_label, "review:deep")
        self.assertIn("impact:tcb", deep_report.impact_labels)
        self.assertIn("impact:seed", deep_report.impact_labels)
        md = abi_diff.render_pr_summary_markdown(deep_report)
        self.assertIn("`review:deep`", md)
        self.assertIn("`impact:tcb`", md)
        self.assertIn("`impact:seed`", md)

        wf_text = (Path(__file__).resolve().parents[1] / ".github/workflows/pr-abi-comment.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("issues: write", wf_text)
        for lbl in ("review:fast", "review:standard", "review:deep", "impact:abi", "impact:tcb", "impact:seed"):
            self.assertIn(lbl, wf_text)

    def test_pure_core_internal_refactor_is_not_review_deep(self) -> None:
        refactor_diff = """diff --git a/bootstrap/stage1/src/checker.fmx b/bootstrap/stage1/src/checker.fmx
--- a/bootstrap/stage1/src/checker.fmx
+++ b/bootstrap/stage1/src/checker.fmx
@@ -10,3 +10,4 @@
-fn helper_old(x: i64) -> i64 {
+fn helper_new(x: i64) -> i64 {
     return x + 1;
 }
diff --git a/runtime/fermix_std.c b/runtime/fermix_std.c
--- a/runtime/fermix_std.c
+++ b/runtime/fermix_std.c
@@ -1,2 +1,3 @@
+// internal formatting tweak
 static int fmx_internal_tmp = 0;
"""
        report = abi_diff.analyze_pr_diff(refactor_diff)
        self.assertEqual(report.review_label, "review:standard")
        self.assertEqual(report.impact_labels, ())
        self.assertFalse(report.capability_tcb.red_team_recommended)
        self.assertFalse(report.capability_tcb.tcb_substantive)
        self.assertFalse(report.capability_tcb.seed_changed)
        self.assertEqual(report.assertions.contract_drops, ())

    def test_core_contract_and_assertion_drops_trigger_review_deep(self) -> None:
        for removed_line in (
            "-    @assert(x > 0);\n",
            "-    where requires(x > 0)\n",
            "-    where ensures(ret >= 0)\n",
            "-    fmx_trap(1);\n",
        ):
            diff_text = (
                "diff --git a/bootstrap/stage1/src/checker.fmx b/bootstrap/stage1/src/checker.fmx\n"
                "--- a/bootstrap/stage1/src/checker.fmx\n"
                "+++ b/bootstrap/stage1/src/checker.fmx\n"
                "@@ -20,2 +20,1 @@\n"
                + removed_line
                + "     return x;\n"
            )
            with self.subTest(removed_line=removed_line.strip()):
                report = abi_diff.analyze_pr_diff(diff_text)
                self.assertEqual(report.review_label, "review:deep")
                self.assertEqual(len(report.assertions.contract_drops), 1)
                self.assertEqual(report.assertions.contract_drops[0][0], "bootstrap/stage1/src/checker.fmx")
                self.assertTrue(report.to_dict()["l3_test_entropy"]["assertion_delta"]["warning"])
                md = abi_diff.render_pr_summary_markdown(report)
                self.assertIn("Source assertion/contract checks decreased", md)

    def test_substantive_l1_abi_change_triggers_review_deep(self) -> None:
        diff_text = """diff --git a/bootstrap/stage1/src/runtime_api.fmx b/bootstrap/stage1/src/runtime_api.fmx
--- a/bootstrap/stage1/src/runtime_api.fmx
+++ b/bootstrap/stage1/src/runtime_api.fmx
@@ -5,0 +6,1 @@
+@export("C") pub fn fmx_public_entry(x: i64) -> i64;
"""
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(report.review_label, "review:deep")
        self.assertIn("impact:abi", report.impact_labels)
        self.assertNotIn("impact:tcb", report.impact_labels)

    def test_substantive_l2_governance_and_workflow_permission_trigger_review_deep(self) -> None:
        gov_diff = """diff --git a/scripts/verify-governance.py b/scripts/verify-governance.py
--- a/scripts/verify-governance.py
+++ b/scripts/verify-governance.py
@@ -1,1 +1,2 @@
 CHECK_ENABLED = True
+ALLOW_SKIP = False
"""
        gov_report = abi_diff.analyze_pr_diff(gov_diff)
        self.assertEqual(gov_report.review_label, "review:deep")
        self.assertIn("impact:tcb", gov_report.impact_labels)
        self.assertTrue(gov_report.capability_tcb.tcb_substantive)
        self.assertTrue(gov_report.capability_tcb.red_team_recommended)

        wf_perm_diff = """diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml
--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
@@ -5,1 +5,2 @@
 permissions:
+  issues: write
"""
        wf_report = abi_diff.analyze_pr_diff(wf_perm_diff)
        self.assertEqual(wf_report.review_label, "review:deep")
        self.assertIn("impact:tcb", wf_report.impact_labels)
        self.assertTrue(wf_report.capability_tcb.tcb_substantive)

        # Pure workflow comment or non-permission step edit stays review:standard.
        wf_benign_diff = """diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml
--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
@@ -50,1 +50,2 @@
       - name: Run tests
+        run: echo ok
"""
        wf_benign = abi_diff.analyze_pr_diff(wf_benign_diff)
        self.assertEqual(wf_benign.review_label, "review:standard")
        self.assertNotIn("impact:tcb", wf_benign.impact_labels)

    def test_test_naming_violation_alone_does_not_force_review_deep(self) -> None:
        diff_text = """diff --git a/tests/test_issue_99_regression.py b/tests/test_issue_99_regression.py
new file mode 100644
--- /dev/null
+++ b/tests/test_issue_99_regression.py
@@ -0,0 +1,2 @@
+def test_ok(self):
+    self.assertEqual(1, 1)
"""
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(report.review_label, "review:fast")
        self.assertEqual(len(report.test_entropy.naming_violations), 1)

    def test_render_pr_summary_has_collapsible_zh_i18n(self) -> None:
        report = abi_diff.analyze_pr_diff(
            "diff --git a/docs/guide.md b/docs/guide.md\n--- a/docs/guide.md\n+++ b/docs/guide.md\n@@ -1 +1 @@\n-a\n+b\n",
            base_ref="origin/main",
            head_ref="HEAD",
        )
        md = abi_diff.render_pr_summary_markdown(report)
        self.assertIn("<details>\n<summary>简体中文</summary>", md)
        self.assertIn("</details>", md)
        self.assertIn("无 ABI 变更", md)
        self.assertIn("L1 · 契约与 ABI 面", md)
        self.assertIn("L2 · 能力与 TCB 边界", md)
        self.assertIn("L3 · 测试与熵健康", md)
        self.assertLess(md.index("<details>"), md.index("## Fermix PR ABI & Structured Diff Summary"))

    def test_parse_unified_diff_ignores_header_prefixes_inside_hunk(self) -> None:
        diff_text = (
            "diff --git a/bootstrap/stage1/src/checker.fmx b/bootstrap/stage1/src/checker.fmx\n"
            "--- a/bootstrap/stage1/src/checker.fmx\n"
            "+++ b/bootstrap/stage1/src/checker.fmx\n"
            "@@ -10,2 +10,3 @@\n"
            "--- /dev/null\n"
            "--- old_val\n"
            "+++ /dev/null\n"
            "+++ counter;\n"
            "@@ -20,1 +21,1 @@\n"
            "+++ second_hunk;\n"
            "diff --git a/runtime/fermix_std.c b/runtime/fermix_std.c\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/runtime/fermix_std.c\n"
            "@@ -0,0 +1 @@\n"
            "+int ok = 1;\n"
            "diff --git a/docs/old.md b/docs/new.md\n"
            "rename from docs/old.md\n"
            "rename to docs/new.md\n"
            "--- a/docs/old.md\n"
            "+++ b/docs/new.md\n"
            "@@ -1 +1 @@\n"
            "-old\n"
            "+new\n"
            "diff --git a/docs/removed.md b/docs/removed.md\n"
            "deleted file mode 100644\n"
            "--- a/docs/removed.md\n"
            "+++ /dev/null\n"
            "@@ -1 +0,0 @@\n"
            "-bye\n"
        )
        records = abi_diff.parse_unified_diff(diff_text)
        self.assertEqual(len(records), 4)

        first = records[0]
        self.assertEqual(first.path, "bootstrap/stage1/src/checker.fmx")
        self.assertEqual(first.status, "modified")
        self.assertEqual(first.old_path, "bootstrap/stage1/src/checker.fmx")
        self.assertEqual(first.new_path, "bootstrap/stage1/src/checker.fmx")
        self.assertEqual(
            first.added_lines,
            ("++ /dev/null", "++ counter;", "++ second_hunk;"),
        )
        self.assertEqual(first.removed_lines, ("-- /dev/null", "-- old_val"))

        added = records[1]
        self.assertEqual(added.path, "runtime/fermix_std.c")
        self.assertEqual(added.status, "added")
        self.assertEqual(added.old_path, "/dev/null")
        self.assertEqual(added.new_path, "runtime/fermix_std.c")
        self.assertEqual(added.added_lines, ("int ok = 1;",))

        renamed = records[2]
        self.assertEqual(renamed.path, "docs/new.md")
        self.assertEqual(renamed.status, "renamed")
        self.assertEqual(renamed.old_path, "docs/old.md")
        self.assertEqual(renamed.new_path, "docs/new.md")
        self.assertEqual(renamed.removed_lines, ("old",))
        self.assertEqual(renamed.added_lines, ("new",))

        deleted = records[3]
        self.assertEqual(deleted.path, "docs/removed.md")
        self.assertEqual(deleted.status, "deleted")
        self.assertEqual(deleted.old_path, "docs/removed.md")
        self.assertEqual(deleted.new_path, "/dev/null")
        self.assertEqual(deleted.removed_lines, ("bye",))



class SemanticFmxiDiffTests(unittest.TestCase):
    """Semantic `.fmxi` monotonic-prefix ABI compatibility tests (#264)."""

    BASE_FMXI = """// fermix-module-interface v1.0
abi_version = "FMX1";
abi_magic = "FMX1";
abi_major = 1;
endian = "little";
interface_hash = "0x11223344556677889900aabbccddeeff00112233445566778899aabbccddeeff";

@frozen pub struct Money {
    pub cents: i64,
    pub currency_code: u32,
}

@resilient pub struct Account;

@export("C") pub fn money_add(a: Money, b: Money) -> Money;

vwt fmx_vwt_demo_Account {
    type = Account;
    magic = "FMX1";
    symbol = "fmx_vwt_demo_Account";
}

pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {
    slot[0]: read(buf: [u8]) -> i64;
    slot[1]: close() -> i32;
}
"""

    def test_identical_and_provenance_only_is_compatible(self) -> None:
        with_prov = "// fermix-provenance commit=deadbeef\n" + self.BASE_FMXI
        res = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, with_prov)
        self.assertTrue(res.is_compatible)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_NONE)
        self.assertEqual(res.breaking_reasons, ())

    def test_pwt_trailing_slot_append_is_additive_and_compatible(self) -> None:
        evolved = self.BASE_FMXI.replace(
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "}",
            "pwt fmx_pwt_demo_Reader abi_minor=1 slots=3 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "    slot[2]: flush() -> i32 default;\n"
            "}",
        )
        res = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, evolved)
        self.assertTrue(res.is_compatible, res.breaking_reasons)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_ADDITIVE)
        self.assertTrue(any("slot[2]" in r for r in res.additive_reasons))

    def test_interface_hash_drift_with_additive_append_is_breaking(self) -> None:
        drifted_pwt = self.BASE_FMXI.replace(
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "}",
            "pwt fmx_pwt_demo_Reader abi_minor=1 slots=3 hash=0xcccc2222dddd3333eeee4444ffff55556666777788889999aaaa0000bbbb1111 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "    slot[2]: flush() -> i32 default;\n"
            "}",
        )
        res_pwt = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, drifted_pwt)
        self.assertFalse(res_pwt.is_compatible)
        self.assertEqual(res_pwt.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(any("interface_hash changed" in r for r in res_pwt.breaking_reasons), res_pwt.breaking_reasons)

        drifted_top = self.BASE_FMXI.replace(
            'interface_hash = "0x11223344556677889900aabbccddeeff00112233445566778899aabbccddeeff";',
            'interface_hash = "0x99887766554433221100ffeeddccbbaa00112233445566778899aabbccddeeff";',
        ).replace(
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "}",
            "pwt fmx_pwt_demo_Reader abi_minor=1 slots=3 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "    slot[2]: flush() -> i32 default;\n"
            "}",
        )
        res_top = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, drifted_top)
        self.assertFalse(res_top.is_compatible)
        self.assertEqual(res_top.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(any("interface_hash changed" in r for r in res_top.breaking_reasons), res_top.breaking_reasons)

    def test_pwt_duplicate_slot_and_declared_count_mismatch_are_breaking(self) -> None:
        dup_slot = self.BASE_FMXI.replace(
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "}",
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=3 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "    slot[1]: close_v2() -> i32;\n"
            "}",
        )
        res_dup = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, dup_slot)
        self.assertFalse(res_dup.is_compatible)
        self.assertTrue(any("duplicate slot[1]" in r for r in res_dup.breaking_reasons), res_dup.breaking_reasons)

        bad_count = self.BASE_FMXI.replace(
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {",
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=5 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {",
        )
        res_cnt = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, bad_count)
        self.assertFalse(res_cnt.is_compatible)
        self.assertTrue(any("declared slot count mismatch" in r for r in res_cnt.breaking_reasons), res_cnt.breaking_reasons)

        # Newly added PWT with mismatched declared slots must also fail.
        new_bad_pwt = self.BASE_FMXI + (
            "\npwt fmx_pwt_demo_Writer abi_minor=0 slots=2 hash=0x00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff {\n"
            "    slot[0]: write(buf: [u8]) -> i64;\n"
            "}\n"
        )
        res_new = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, new_bad_pwt)
        self.assertFalse(res_new.is_compatible)
        self.assertTrue(any("declared slot count mismatch" in r for r in res_new.breaking_reasons), res_new.breaking_reasons)

    def test_packed_frozen_structs_pub_fn_and_generic_comma_fields(self) -> None:
        base_ext = (
            self.BASE_FMXI
            + "\n@packed @frozen pub struct WireHdr { pub flags: BitSet[E, u32], pub next: i64 }\n"
            + "@frozen @packed pub struct WireTail {\n"
            + "    pub mask: BitSet[E, u64], pub crc: u32,\n"
            + "}\n"
            + "pub fn plain_helper(x: i32) -> i32;\n"
        )
        parsed = abi_diff.parse_fmxi(base_ext)
        self.assertIn("WireHdr", parsed.structs)
        self.assertTrue(parsed.structs["WireHdr"].packed)
        self.assertEqual(parsed.structs["WireHdr"].layout_kind, "frozen")
        self.assertEqual(
            parsed.structs["WireHdr"].fields,
            (("flags", "BitSet[E, u32]"), ("next", "i64")),
        )
        self.assertIn("WireTail", parsed.structs)
        self.assertTrue(parsed.structs["WireTail"].packed)
        self.assertEqual(
            parsed.structs["WireTail"].fields,
            (("mask", "BitSet[E, u64]"), ("crc", "u32")),
        )
        self.assertEqual(parsed.functions.get("plain_helper"), "(x: i32) -> i32")

        # Mutating generic field inside @packed @frozen struct is breaking.
        changed_field = base_ext.replace("BitSet[E, u32]", "BitSet[E, u64]")
        res_field = abi_diff.compare_fmxi_semantic(base_ext, changed_field)
        self.assertFalse(res_field.is_compatible)
        self.assertTrue(any("WireHdr" in r and "layout changed" in r for r in res_field.breaking_reasons), res_field.breaking_reasons)

        # Dropping @packed is breaking.
        dropped_packed = base_ext.replace("@packed @frozen pub struct WireHdr", "@frozen pub struct WireHdr")
        res_pack = abi_diff.compare_fmxi_semantic(base_ext, dropped_packed)
        self.assertFalse(res_pack.is_compatible)
        self.assertTrue(any("changed @packed contract" in r for r in res_pack.breaking_reasons), res_pack.breaking_reasons)

        # Mutating plain `pub fn` signature is breaking.
        changed_fn = base_ext.replace("pub fn plain_helper(x: i32) -> i32;", "pub fn plain_helper(x: i64) -> i64;")
        res_fn = abi_diff.compare_fmxi_semantic(base_ext, changed_fn)
        self.assertFalse(res_fn.is_compatible)
        self.assertTrue(any("plain_helper" in r and "signature changed" in r for r in res_fn.breaking_reasons), res_fn.breaking_reasons)

    def test_pwt_existing_slot_signature_change_is_breaking(self) -> None:
        broken = self.BASE_FMXI.replace(
            "slot[1]: close() -> i32;",
            "slot[1]: close() -> i64;",
        )
        res = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, broken)
        self.assertFalse(res.is_compatible)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(any("signature changed" in r for r in res.breaking_reasons))

    def test_pwt_slot_removal_is_breaking(self) -> None:
        broken = self.BASE_FMXI.replace(
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "}",
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=1 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "}",
        )
        res = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, broken)
        self.assertFalse(res.is_compatible)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(any("removed" in r for r in res.breaking_reasons))

    def test_pwt_slot_reordering_is_breaking(self) -> None:
        broken = self.BASE_FMXI.replace(
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;",
            "    slot[0]: close() -> i32;\n"
            "    slot[1]: read(buf: [u8]) -> i64;",
        )
        res = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, broken)
        self.assertFalse(res.is_compatible)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(any("reordered" in r for r in res.breaking_reasons))

    def test_frozen_resilient_switches_and_frozen_field_mutation_are_breaking(self) -> None:
        # frozen -> resilient
        f2r = self.BASE_FMXI.replace("@frozen pub struct Money", "@resilient pub struct Money")
        res1 = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, f2r)
        self.assertFalse(res1.is_compatible)
        self.assertTrue(any("@frozen -> @resilient" in r for r in res1.breaking_reasons))

        # resilient -> frozen
        r2f = self.BASE_FMXI.replace("@resilient pub struct Account;", "@frozen pub struct Account { pub id: u64, }")
        res2 = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, r2f)
        self.assertFalse(res2.is_compatible)
        self.assertTrue(any("@resilient -> @frozen" in r for r in res2.breaking_reasons))

        # frozen struct field change
        fmod = self.BASE_FMXI.replace("pub currency_code: u32,", "pub currency_code: u64,")
        res3 = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, fmod)
        self.assertFalse(res3.is_compatible)
        self.assertTrue(any("@frozen struct `Money` layout changed" in r for r in res3.breaking_reasons))

    def test_abi_magic_major_and_interface_hash_regressions_are_breaking(self) -> None:
        # abi_magic change
        res_magic = abi_diff.compare_fmxi_semantic(
            self.BASE_FMXI,
            self.BASE_FMXI.replace('abi_magic = "FMX1";', 'abi_magic = "FMX2";'),
        )
        self.assertFalse(res_magic.is_compatible)
        self.assertTrue(any("abi_magic" in r for r in res_magic.breaking_reasons))

        # abi_major change
        res_major = abi_diff.compare_fmxi_semantic(
            self.BASE_FMXI,
            self.BASE_FMXI.replace("abi_major = 1;", "abi_major = 2;"),
        )
        self.assertFalse(res_major.is_compatible)
        self.assertTrue(any("abi_major" in r for r in res_major.breaking_reasons))

        # PWT interface_hash drift without trailing slot append
        res_pwt_hash = abi_diff.compare_fmxi_semantic(
            self.BASE_FMXI,
            self.BASE_FMXI.replace(
                "hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999",
                "hash=0xdeadbeefcafebabe000000000000000011111111111111112222222222222222",
            ),
        )
        self.assertFalse(res_pwt_hash.is_compatible)
        self.assertTrue(any("interface_hash" in r for r in res_pwt_hash.breaking_reasons))

        # Top-level interface_hash drift without additive changes
        res_top_hash = abi_diff.compare_fmxi_semantic(
            self.BASE_FMXI,
            self.BASE_FMXI.replace(
                'interface_hash = "0x11223344556677889900aabbccddeeff00112233445566778899aabbccddeeff";',
                'interface_hash = "0x0000000000000000000000000000000000000000000000000000000000000000";',
            ),
        )
        self.assertFalse(res_top_hash.is_compatible)
        self.assertTrue(any("interface_hash" in r for r in res_top_hash.breaking_reasons))

    def test_pwt_non_tail_slot_insertion_is_breaking(self) -> None:
        broken = self.BASE_FMXI.replace(
            "pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "}",
            "pwt fmx_pwt_demo_Reader abi_minor=1 slots=3 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
            "    slot[0]: read(buf: [u8]) -> i64;\n"
            "    slot[1]: close() -> i32;\n"
            "    slot[3]: flush() -> i32 default;\n"
            "}",
        )
        res = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, broken)
        self.assertFalse(res.is_compatible)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("non-trailing slot[3] inserted" in r for r in res.breaking_reasons),
            res.breaking_reasons,
        )

    def test_exported_function_signature_change_and_removal_are_breaking(self) -> None:
        sig_changed = self.BASE_FMXI.replace(
            "@export(\"C\") pub fn money_add(a: Money, b: Money) -> Money;",
            "@export(\"C\") pub fn money_add(a: Money, b: Money) -> i64;",
        )
        res_sig = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, sig_changed)
        self.assertFalse(res_sig.is_compatible)
        self.assertEqual(res_sig.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("exported function `money_add` signature changed" in r for r in res_sig.breaking_reasons),
            res_sig.breaking_reasons,
        )

        removed = self.BASE_FMXI.replace(
            '@export("C") pub fn money_add(a: Money, b: Money) -> Money;\n',
            "",
        )
        res_rm = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, removed)
        self.assertFalse(res_rm.is_compatible)
        self.assertEqual(res_rm.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("exported function `money_add` removed" in r for r in res_rm.breaking_reasons),
            res_rm.breaking_reasons,
        )

    def test_frozen_struct_field_reorder_is_breaking(self) -> None:
        reordered = self.BASE_FMXI.replace(
            "    pub cents: i64,\n    pub currency_code: u32,",
            "    pub currency_code: u32,\n    pub cents: i64,",
        )
        res = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, reordered)
        self.assertFalse(res.is_compatible)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("@frozen struct `Money` layout changed" in r for r in res.breaking_reasons),
            res.breaking_reasons,
        )

    def test_cli_semantic_fmxi_exit_codes_and_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_p = Path(td) / "old.fmxi"
            ok_p = Path(td) / "ok.fmxi"
            bad_p = Path(td) / "bad.fmxi"
            json_p = Path(td) / "report.json"

            old_p.write_text(self.BASE_FMXI, encoding="utf-8")
            ok_p.write_text(
                self.BASE_FMXI.replace(
                    "    slot[1]: close() -> i32;\n}",
                    "    slot[1]: close() -> i32;\n    slot[2]: sync() -> i32 default;\n}",
                ).replace("slots=2", "slots=3").replace("abi_minor=0", "abi_minor=1"),
                encoding="utf-8",
            )
            bad_p.write_text(
                self.BASE_FMXI.replace("abi_major = 1;", "abi_major = 2;"),
                encoding="utf-8",
            )

            proc_ok = subprocess.run(
                [sys.executable, str(Path(abi_diff.__file__)), "--semantic", str(old_p), str(ok_p), "--json-out", str(json_p)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stdout + proc_ok.stderr)
            payload = json.loads(json_p.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "fermix-fmxi-semantic-diff-v1")
            self.assertTrue(payload["is_compatible"])
            self.assertEqual(payload["classification"], abi_diff.ABI_CLASS_ADDITIVE)

            proc_bad = subprocess.run(
                [sys.executable, str(Path(abi_diff.__file__)), "--semantic", str(old_p), str(bad_p)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_bad.returncode, 1, proc_bad.stdout + proc_bad.stderr)
            self.assertIn("abi_major changed", proc_bad.stdout)

            breaking_cases = {
                "sig_changed.fmxi": (
                    self.BASE_FMXI.replace(
                        "slot[1]: close() -> i32;",
                        "slot[1]: close() -> i64;",
                    ),
                    "signature changed",
                ),
                "non_tail_insert.fmxi": (
                    self.BASE_FMXI.replace(
                        "pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
                        "    slot[0]: read(buf: [u8]) -> i64;\n"
                        "    slot[1]: close() -> i32;\n"
                        "}",
                        "pwt fmx_pwt_demo_Reader abi_minor=1 slots=3 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
                        "    slot[0]: read(buf: [u8]) -> i64;\n"
                        "    slot[1]: close() -> i32;\n"
                        "    slot[3]: flush() -> i32 default;\n"
                        "}",
                    ),
                    "non-trailing slot[3] inserted",
                ),
                "slot_removed.fmxi": (
                    self.BASE_FMXI.replace(
                        "pwt fmx_pwt_demo_Reader abi_minor=0 slots=2 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
                        "    slot[0]: read(buf: [u8]) -> i64;\n"
                        "    slot[1]: close() -> i32;\n"
                        "}",
                        "pwt fmx_pwt_demo_Reader abi_minor=0 slots=1 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {\n"
                        "    slot[0]: read(buf: [u8]) -> i64;\n"
                        "}",
                    ),
                    "removed",
                ),
                "fn_sig_changed.fmxi": (
                    self.BASE_FMXI.replace(
                        '@export("C") pub fn money_add(a: Money, b: Money) -> Money;',
                        '@export("C") pub fn money_add(a: Money, b: Money) -> i64;',
                    ),
                    "exported function `money_add` signature changed",
                ),
            }
            for name, (content, needle) in breaking_cases.items():
                case_p = Path(td) / name
                case_p.write_text(content, encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, str(Path(abi_diff.__file__)), "--semantic", str(old_p), str(case_p)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(proc.returncode, 0, f"{name} should fail:\n{proc.stdout}\n{proc.stderr}")
                self.assertIn(needle, proc.stdout, f"{name} diagnostic missing `{needle}`")



    def test_top_level_abi_minor_removal_is_breaking(self) -> None:
        base_with_minor = self.BASE_FMXI.replace(
            "abi_major = 1;\n",
            "abi_major = 1;\nabi_minor = 2;\n",
        )
        dropped = base_with_minor.replace("abi_minor = 2;\n", "")
        res = abi_diff.compare_fmxi_semantic(base_with_minor, dropped)
        self.assertFalse(res.is_compatible)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("abi_minor removed: 2 -> None" in r for r in res.breaking_reasons),
            res.breaking_reasons,
        )

    def test_pwt_abi_minor_and_declared_slots_removal_are_breaking(self) -> None:
        dropped_minor = self.BASE_FMXI.replace(" abi_minor=0", "")
        res_minor = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, dropped_minor)
        self.assertFalse(res_minor.is_compatible)
        self.assertEqual(res_minor.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("abi_minor removed: 0 -> None" in r for r in res_minor.breaking_reasons),
            res_minor.breaking_reasons,
        )

        dropped_slots = self.BASE_FMXI.replace(" slots=2", "")
        res_slots = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, dropped_slots)
        self.assertFalse(res_slots.is_compatible)
        self.assertEqual(res_slots.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("declared slots removed: 2 -> None" in r for r in res_slots.breaking_reasons),
            res_slots.breaking_reasons,
        )

    def test_vwt_extra_field_mutation_and_removal_are_breaking(self) -> None:
        base_with_extra = self.BASE_FMXI.replace(
            '    symbol = "fmx_vwt_demo_Account";\n}',
            '    symbol = "fmx_vwt_demo_Account";\n    size = 16;\n    align = 8;\n}',
        )
        mutated = base_with_extra.replace("    size = 16;\n", "    size = 24;\n")
        res_mut = abi_diff.compare_fmxi_semantic(base_with_extra, mutated)
        self.assertFalse(res_mut.is_compatible)
        self.assertEqual(res_mut.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("field `size` changed" in r for r in res_mut.breaking_reasons),
            res_mut.breaking_reasons,
        )

        removed = base_with_extra.replace("    align = 8;\n", "")
        res_rm = abi_diff.compare_fmxi_semantic(base_with_extra, removed)
        self.assertFalse(res_rm.is_compatible)
        self.assertEqual(res_rm.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("field `align` removed" in r for r in res_rm.breaking_reasons),
            res_rm.breaking_reasons,
        )

    def test_vwt_extra_field_addition_is_additive(self) -> None:
        added = self.BASE_FMXI.replace(
            '    symbol = "fmx_vwt_demo_Account";\n}',
            '    symbol = "fmx_vwt_demo_Account";\n    layout = "resilient";\n}',
        )
        res = abi_diff.compare_fmxi_semantic(self.BASE_FMXI, added)
        self.assertTrue(res.is_compatible, res.breaking_reasons)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_ADDITIVE)
        self.assertEqual(res.breaking_reasons, ())
        self.assertTrue(
            any("field `layout` added" in r for r in res.additive_reasons),
            res.additive_reasons,
        )

    def test_docs_abi_banner_only_exempt_from_breaking_deep(self) -> None:
        banner_diff = """diff --git a/docs/abi.md b/docs/abi.md
--- a/docs/abi.md
+++ b/docs/abi.md
@@ -1,4 +1,4 @@
 # Fermix ABI 1.0.0-beta.2 Specification
-> **Note / 说明**: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.
+> **Note / 说明** *(last synced at commit `d4c7ae8` / 最后同步基线：`d4c7ae8`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.
 > 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。
"""
        banner_report = abi_diff.analyze_pr_diff(banner_diff)
        self.assertEqual(banner_report.review_label, "review:fast")
        self.assertEqual(banner_report.impact_labels, ())
        self.assertEqual(banner_report.abi.touched_files, ())

        normative_diff = """diff --git a/docs/abi.md b/docs/abi.md
--- a/docs/abi.md
+++ b/docs/abi.md
@@ -10,1 +10,1 @@
-`FmxPwtHeader` is 40 bytes.
+`FmxPwtHeader` is 48 bytes.
"""
        norm_report = abi_diff.analyze_pr_diff(normative_diff)
        self.assertEqual(norm_report.review_label, "review:deep")
        self.assertIn("impact:abi", norm_report.impact_labels)
        self.assertIn("docs/abi.md", norm_report.abi.touched_files)


    def test_fmxi_closing_brace_semicolon_and_inline_comment(self) -> None:
        base_fmxi = """// fermix-module-interface v1.0
abi_version = "FMX1";
abi_magic = "FMX1";
abi_major = 1;
endian = "little";
interface_hash = "0x11223344556677889900aabbccddeeff00112233445566778899aabbccddeeff";

@frozen pub struct Point {
    pub x: i32,
    pub y: i32,
};

pub enum Color {
    Red = 0,
    Blue = 1,
} // end Color

vwt fmx_vwt_demo_Point {
    type = Point;
    magic = "FMX1";
    symbol = "fmx_vwt_demo_Point";
}; // end vwt

pwt fmx_pwt_demo_Drawable abi_minor=0 slots=1 hash=0xaaaa0000bbbb1111cccc2222dddd3333eeee4444ffff55556666777788889999 {
    slot[0]: draw() -> i32;
} // end pwt

@export("C") pub fn after_blocks(a: i32) -> i32;
"""
        parsed = abi_diff.parse_fmxi(base_fmxi)
        self.assertIn("Point", parsed.structs)
        self.assertIn("Color", parsed.enums)
        self.assertIn("fmx_vwt_demo_Point", parsed.vwts)
        self.assertIn("fmx_pwt_demo_Drawable", parsed.pwts)
        self.assertIn("after_blocks", parsed.functions)

        mutated_fn = base_fmxi.replace(
            '@export("C") pub fn after_blocks(a: i32) -> i32;',
            '@export("C") pub fn after_blocks(a: i64) -> i32;',
        )
        res = abi_diff.compare_fmxi_semantic(base_fmxi, mutated_fn)
        self.assertFalse(res.is_compatible)
        self.assertEqual(res.classification, abi_diff.ABI_CLASS_BREAKING)
        self.assertTrue(
            any("after_blocks" in r for r in res.breaking_reasons),
            res.breaking_reasons,
        )

    def test_analyze_abi_surface_skips_line_and_block_comments(self) -> None:
        comment_only_diff = """\
diff --git a/bootstrap/stage1/src/sample.fmx b/bootstrap/stage1/src/sample.fmx
--- a/bootstrap/stage1/src/sample.fmx
+++ b/bootstrap/stage1/src/sample.fmx
@@ -1,3 +1,11 @@
+// export fn fake_line_comment(a: i32) -> i32;
+/* export fn fake_single_block(a: i32) -> i32; */
+/*
+ * export fn fake_multiline_block(a: i32) -> i32;
+ */
+fn internal_helper() -> i32 {
+    return 1;
+}
"""
        report = abi_diff.analyze_pr_diff(comment_only_diff)
        self.assertEqual(report.abi.added_declarations, ())
        self.assertEqual(report.abi.removed_declarations, ())
        self.assertEqual(report.abi.modified_declarations, ())
        self.assertEqual(report.abi.touched_files, ())
        self.assertEqual(report.abi.classification, abi_diff.ABI_CLASS_NONE)

        mixed_diff = """\
diff --git a/runtime/demo.h b/runtime/demo.h
--- a/runtime/demo.h
+++ b/runtime/demo.h
@@ -1,2 +1,4 @@
+export fn real_exported(a: i32) -> i32; // export fn fake_trailing(a: i32) -> i32;
+const char *note = "http://not-a-comment /* still-string */";
+/*
+ * export fn fake_in_header_block(void);
+ */
"""
        mixed_report = abi_diff.analyze_pr_diff(mixed_diff)
        self.assertIn("export fn `real_exported` (runtime/demo.h)", mixed_report.abi.added_declarations)
        self.assertFalse(
            any("fake_" in d for d in mixed_report.abi.added_declarations),
            mixed_report.abi.added_declarations,
        )

        # String literal containing comment markers must not corrupt subsequent block comment stripping
        stripped, in_blk = abi_diff._strip_c_style_comments(
            'const char *u = "https://example.com /* x */"; // export fn fake();',
            False,
        )
        self.assertFalse(in_blk)
        self.assertEqual(stripped.strip(), 'const char *u = "https://example.com /* x */";')


if __name__ == "__main__":
    unittest.main()
