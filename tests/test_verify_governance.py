"""Unit tests for scripts/verify-governance.py SHA-1 and SHA-256 commit pinning."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_governance() -> ModuleType:
    script = ROOT / "scripts" / "verify-governance.py"
    spec = importlib.util.spec_from_file_location("verify_governance_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gov = _load_verify_governance()


class VerifyGovernanceShaPinTests(unittest.TestCase):
    def test_sha_pin_regex_accepts_sha1_and_sha256_and_rejects_invalid(self) -> None:
        sha1 = "a" * 40
        sha256 = "0123456789abcdef" * 4
        self.assertIsNotNone(gov.SHA_PIN_RE.match(f"actions/checkout@{sha1}"))
        self.assertIsNotNone(gov.SHA_PIN_RE.match(f"actions/checkout@{sha256}"))

        for bad in (
            "actions/checkout@v7",
            f"actions/checkout@{'a' * 7}",
            f"actions/checkout@{'a' * 39}",
            f"actions/checkout@{'a' * 41}",
            f"actions/checkout@{'a' * 63}",
            f"actions/checkout@{'a' * 65}",
            f"actions/checkout@{'A' * 40}",
            f"actions/checkout@{'A' * 64}",
            f"actions/checkout@{'g' * 40}",
            f"actions/checkout@{'g' * 64}",
            "actions/checkout",
        ):
            self.assertIsNone(gov.SHA_PIN_RE.match(bad), f"expected rejection for {bad}")

    def test_check_actions_sha_pinning_accepts_sha1_and_sha256_workflows(self) -> None:
        sha1 = "a" * 40
        sha256 = "b" * 64
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "valid.yml").write_text(
                "permissions:\n"
                "  contents: read\n"
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                "      - uses: ./.github/actions/local\n"
                f"      - uses: actions/checkout@{sha1}\n"
                "        with:\n"
                "          persist-credentials: false\n"
                f"      - uses: astral-sh/setup-uv@{sha256}\n",
                encoding="utf-8",
            )
            self.assertEqual(gov.check_actions_sha_pinning(root), [])

            (wf_dir / "invalid.yml").write_text(
                "permissions:\n"
                "  contents: read\n"
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                f"      - uses: actions/checkout@{'c' * 41}\n"
                f"      - uses: actions/checkout@{'d' * 63}\n",
                encoding="utf-8",
            )
            errors = gov.check_actions_sha_pinning(root)
            self.assertEqual(len(errors), 2)

    def test_repo_workflows_pass_sha_pinning(self) -> None:
        self.assertEqual(gov.check_actions_sha_pinning(ROOT), [])

    def test_repo_workflows_hardening_invariants(self) -> None:
        wf_dir = ROOT / ".github" / "workflows"
        # Redundant branch cleanup workflow must stay removed (delete_branch_on_merge is enabled).
        self.assertFalse((wf_dir / "pr-cleanup.yml").exists())

        # Top-level permissions must be read-only across workflows that write in jobs.
        for name in ("pr-abi-comment.yml", "sync-agent-labels.yml", "sync-issue-checklist.yml", "seed-refresh.yml"):
            wf_text = (wf_dir / name).read_text(encoding="utf-8")
            top = wf_text.split("jobs:", 1)[0]
            self.assertIn("contents: read", top, name)
            self.assertNotIn(": write", top, name)

        # ci.yml: pinned elan-init.sh + sha256sum and env-scoped ROUTE_MODE.
        ci_text = (wf_dir / "ci.yml").read_text(encoding="utf-8")
        self.assertNotIn("leanprover/elan/master/elan-init.sh", ci_text)
        self.assertIn("leanprover/elan/a39a93da45933cf1244b1cda1a300b5804366a15/elan-init.sh", ci_text)
        self.assertIn("4e745b036b1b79a11c88efd607032cf10bf81ed51eada7a8428078975cb26727  elan-init.sh", ci_text)
        self.assertIn("sha256sum -c -", ci_text)
        self.assertIn("ROUTE_MODE: ${{ needs.route.outputs.mode }}", ci_text)
        self.assertNotIn("mode=${{ needs.route.outputs.mode }}", ci_text)

        # release.yml: pinned @vscode/vsce version and Windows execution smoke test.
        rel_text = (wf_dir / "release.yml").read_text(encoding="utf-8")
        self.assertRegex(rel_text, r"npx --yes @vscode/vsce@\d+\.\d+\.\d+")
        self.assertIn("stage-windows/fermix.exe --version", rel_text)


    def test_doc_ssot_invariants_pass_on_repo(self) -> None:
        self.assertEqual(gov.check_doc_ssot_invariants(ROOT), [])

    def test_doc_ssot_invariants_catches_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bootstrap" / "stage1").mkdir(parents=True)
            (root / "bootstrap" / "stage1" / "fermix1.fmx").write_text(
                'if cstr_eq(cmd, "build") {}\nif cstr_eq(cmd, "emit") {}\n',
                encoding="utf-8",
            )
            (root / "bootstrap" / "stage1" / "stdlib_generic.fmx").write_text(
                "// generic containers\n",
                encoding="utf-8",
            )
            (root / "README.md").write_text(
                "# Fermix (v0.2 Stage-0 Compiler)\n"
                "fermix build\n"
                "[broken](docs/does_not_exist.md)\n",
                encoding="utf-8",
            )
            (root / "README.zh-CN.md").write_text(
                "# Fermix 编程语言（v0.2 Stage-0 编译器）\nfermix build\n",
                encoding="utf-8",
            )
            (root / "AGENTS.md").write_text("锁定 40 位完整 Commit SHA\n", encoding="utf-8")
            (root / "SPEC.md").write_text(
                "### 3.12 ABI v1.0.0-beta.1 (`1.0.0-beta.1`) Contract Specification\n",
                encoding="utf-8",
            )

            errors = gov.check_doc_ssot_invariants(root)
            self.assertTrue(any("README.md" in e and "stale Stage-0" in e for e in errors))
            self.assertTrue(any("README.zh-CN.md" in e and "stale Stage-0" in e for e in errors))
            self.assertTrue(any("`emit`" in e and "README.md" in e for e in errors))
            self.assertTrue(any("AGENTS.md" in e and "40-char-only" in e for e in errors))
            self.assertTrue(any("broken local markdown link" in e for e in errors))
            self.assertTrue(any("ABI version drifted from SPEC.md" in e and "README.md" in e for e in errors))
            self.assertTrue(any("ABI version drifted from SPEC.md" in e and "README.zh-CN.md" in e for e in errors))
            self.assertTrue(any("stdlib_generic.fmx" in e and "README.md" in e for e in errors))
            self.assertTrue(any("stdlib_generic.fmx" in e and "README.zh-CN.md" in e for e in errors))


    def test_workflow_supply_chain_hygiene_rejects_violations(self) -> None:
        sha1 = "a" * 40
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "bad.yml").write_text(
                "# permissions: read-all\n"
                "on:\n"
                "  pull_request_target:\n"
                "jobs:\n"
                "  test:\n"
                "    runs-on: ubuntu-latest\n"
                "    steps:\n"
                f"      - uses: actions/checkout@{sha1} # v7\n",
                encoding="utf-8",
            )
            errors = gov.check_actions_sha_pinning(root, skip_pin_check=True)
            self.assertTrue(any("permissions:" in e for e in errors), errors)
            self.assertTrue(any("timeout-minutes:" in e for e in errors), errors)
            self.assertTrue(any("pull_request_target" in e for e in errors), errors)
            self.assertTrue(any("persist-credentials: false" in e for e in errors), errors)

    def test_verify_action_tag_pins_catches_mismatch_and_handles_offline(self) -> None:
        fake_fetcher = lambda _repo: (
            {"v7": "a" * 40, "v4": "b" * 40},
            {"a" * 40: "v7", "b" * 40: "v4"},
        )
        errors, warnings = gov.verify_action_tag_pins(
            [(".github/workflows/ci.yml", 10, "actions/checkout", "b" * 40, "v7")],
            fetcher=fake_fetcher,
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("mismatching major", errors[0])
        self.assertEqual(warnings, [])

        offline_errors, offline_warnings = gov.verify_action_tag_pins(
            [(".github/workflows/ci.yml", 10, "actions/checkout", "a" * 40, "v7")],
            fetcher=lambda _repo: None,
        )
        self.assertEqual(offline_errors, [])
        self.assertEqual(len(offline_warnings), 1)

    def test_stage1_runtime_abi_contract_passes_on_repo_and_catches_missing_symbol(self) -> None:
        self.assertEqual(gov.check_stage1_runtime_abi_contract(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bootstrap" / "stage1" / "src").mkdir(parents=True)
            (root / "runtime").mkdir(parents=True)
            (root / "bootstrap" / "stage1" / "src" / "emit_c23.fmx").write_text(
                'emit("fmx_str_new(); fmx_ghost_runtime_fn();")\n',
                encoding="utf-8",
            )
            (root / "runtime" / "fermix_std.h").write_text(
                "void fmx_str_new(void);\n",
                encoding="utf-8",
            )
            errors = gov.check_stage1_runtime_abi_contract(root)
            self.assertEqual(len(errors), 1)
            self.assertIn("fmx_ghost_runtime_fn", errors[0])

    def test_stage1_runtime_abi_contract_catches_missing_symbol_in_emit_expr(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (root / "runtime").mkdir(parents=True)
            (src_dir / "emit_c23.fmx").write_text(
                'emit("fmx_str_new();")\n',
                encoding="utf-8",
            )
            (src_dir / "emit_expr.fmx").write_text(
                'emit("FMX_MAYBE_UNUSED static FMX_INLINE uint64_t fmx_inline_a(uint64_t x) { return x; }\\n'
                'FMX_MAYBE_UNUSED static FMX_INLINE uint64_t fmx_inline_b(uint64_t x) { return fmx_inline_a(x); }\\n")\n'
                'emit("fmx_inline_b(1); fmx_missing_expr_helper(2);")\n',
                encoding="utf-8",
            )
            (root / "runtime" / "fermix_std.h").write_text(
                "void fmx_str_new(void);\n",
                encoding="utf-8",
            )
            errors = gov.check_stage1_runtime_abi_contract(root)
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("emit_expr.fmx", errors[0])
            self.assertIn("fmx_missing_expr_helper", errors[0])


    def test_binary_size_budget_doc_passes_on_repo_and_catches_drift(self) -> None:
        self.assertEqual(gov.check_binary_size_budget_doc(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(len(gov.check_binary_size_budget_doc(root)), 1)
            (root / "docs").mkdir()
            (root / "docs" / "BINARY_SIZE_BUDGET.md").write_text("# Budget\n", encoding="utf-8")
            errors = gov.check_binary_size_budget_doc(root)
            self.assertEqual(len(errors), 1)
            self.assertIn("FERMIX1_SIZE_LIMIT_BYTES", errors[0])
            (root / "docs" / "BINARY_SIZE_BUDGET.md").write_text(
                "# Budget\nTracks `FERMIX1_SIZE_LIMIT_BYTES`.\n", encoding="utf-8"
            )
            self.assertEqual(gov.check_binary_size_budget_doc(root), [])

    def test_spec_diagnostic_codes_covers_checker_and_stress(self) -> None:
        self.assertEqual(gov.check_spec_diagnostic_codes(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "crates" / "fermix-check" / "src").mkdir(parents=True)
            (root / "bootstrap" / "stage1" / "src").mkdir(parents=True)
            (root / "scripts").mkdir(parents=True)
            (root / "SPEC.md").write_text("E1001 E1002\n", encoding="utf-8")
            (root / "crates" / "fermix-check" / "src" / "diag.rs").write_text(
                'const A: &str = "E1001";\n', encoding="utf-8"
            )
            (root / "bootstrap" / "stage1" / "src" / "checker.fmx").write_text(
                'emit_diag("E9991");\n', encoding="utf-8"
            )
            (root / "scripts" / "verify-stress.py").write_text(
                'EXPECTED = "E9992"\n', encoding="utf-8"
            )
            errors = gov.check_spec_diagnostic_codes(root)
            self.assertEqual(len(errors), 2)
            self.assertTrue(any("E9991" in e and "checker.fmx" in e for e in errors))
            self.assertTrue(any("E9992" in e and "verify-stress.py" in e for e in errors))


    def test_ssot_manifest_sync_passes_on_repo_and_catches_drift(self) -> None:
        self.assertEqual(gov.check_ssot_manifest_sync(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ssot").mkdir(parents=True)
            (root / "bootstrap" / "stage1" / "src").mkdir(parents=True)
            (root / "scripts").mkdir(parents=True)
            (root / ".github" / "workflows").mkdir(parents=True)

            formal_sha = "a" * 40
            org_sha = "b" * 40
            manifest = {
                "compiler_version": "1.0.0-beta.1",
                "abi_version": "1.0.0-beta.1",
                "abi_protocol": "FMX1",
                "lean_schema": "fmx-lean-v2",
                "tv_schema": "fmx-tv-v3",
                "pins": {
                    "fermix_formal_sha": formal_sha,
                    "org_github_workflow_sha": org_sha,
                },
                "ecosystem": {"fermix_wheels_count": 42},
            }
            (root / "ssot" / "manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )
            (root / "bootstrap" / "stage1" / "src" / "cli.fmx").write_text(
                'puts("{\\"compiler\\":\\"fermix\\",\\"version\\":\\"0.9.0\\",\\"abi\\":\\"0.9.0\\"}");\n'
                'puts("fermix 0.9.0 (ABI 0.9.0)");\n',
                encoding="utf-8",
            )
            (root / "SPEC.md").write_text(
                "### 3.12 ABI v0.9.0 (`0.9.0`) Contract Specification\n",
                encoding="utf-8",
            )
            (root / "scripts" / "verify-translation-validation.py").write_text(
                f'FERMIX_FORMAL_SHA = "{"c" * 40}"\n',
                encoding="utf-8",
            )
            (root / ".github" / "workflows" / "ci.yml").write_text(
                f"uses: fermix-lang/.github/.github/actions/ci-route@{'d' * 40}\n",
                encoding="utf-8",
            )
            for wf in (
                "ci-refresh-open-prs.yml",
                "domino-leaf-batch.yml",
                "pr-auto-merge.yml",
                "pr-governance.yml",
                "sync-agent-labels.yml",
                "sync-issue-checklist.yml",
            ):
                (root / ".github" / "workflows" / wf).write_text(
                    f"uses: fermix-lang/.github/.github/workflows/{wf}@{'d' * 40}\n"
                    f"  control_plane_ref: {'d' * 40}\n",
                    encoding="utf-8",
                )
            (root / "README.md").write_text(
                "<!-- SSOT:fermix_wheels_count -->20<!-- /SSOT --> wheels\n",
                encoding="utf-8",
            )
            (root / "README.zh-CN.md").write_text(
                "20 个轮子\n",
                encoding="utf-8",
            )

            errors = gov.check_ssot_manifest_sync(root)
            self.assertTrue(any("cli.fmx" in e and "compiler_version" in e for e in errors), errors)
            self.assertTrue(any("cli.fmx" in e and "abi_version" in e for e in errors), errors)
            self.assertTrue(any("SPEC.md" in e and "§3.12" in e for e in errors), errors)
            self.assertTrue(any("FERMIX_FORMAL_SHA" in e for e in errors), errors)
            self.assertTrue(any("ci.yml" in e and "reusable workflow pin" in e for e in errors), errors)
            self.assertTrue(any("sync-agent-labels.yml" in e and "reusable workflow pin" in e for e in errors), errors)
            self.assertTrue(any("pr-governance.yml" in e and "reusable workflow pin" in e for e in errors), errors)
            self.assertTrue(any("pr-governance.yml" in e and "control_plane_ref" in e for e in errors), errors)
            self.assertTrue(any("README.md" in e and "fermix_wheels_count" in e for e in errors), errors)
            self.assertTrue(any("README.zh-CN.md" in e and "SSOT:fermix_wheels_count" in e for e in errors), errors)

    def test_spec_consistency_passes_on_repo_and_catches_drift(self) -> None:
        self.assertEqual(gov.check_spec_consistency(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bootstrap" / "stage1" / "src").mkdir(parents=True)
            (root / "SPEC.md").write_text(
                "### 2.2 Keywords\n"
                "`let`, `inout`, `sink`, `comptime`\n"
                "### 2.3 Literals\n"
                "## 4. Formal Context-Free Grammar (EBNF)\n"
                'ParamMode = "let" | "inout" | "sink" | "comptime" ;\n'
                "## 5. Diagnostic Format & Canonical Code Registry\n"
                "| `E1001` | MVS | test |\n",
                encoding="utf-8",
            )
            (root / "bootstrap" / "stage1" / "src" / "hir_cfg.fmx").write_text(
                'emit_diag("E6001");\n',
                encoding="utf-8",
            )

            errors = gov.check_spec_consistency(root)
            self.assertTrue(any("ParamMode" in e and "`in`" in e for e in errors), errors)
            self.assertTrue(any("§2.2" in e and "`errdefer`" in e for e in errors), errors)
            self.assertTrue(any("§2.2" in e and "`ghost`" in e for e in errors), errors)
            self.assertTrue(any("§2.2" in e and "`observe`" in e for e in errors), errors)
            self.assertTrue(any("§5" in e and "`E6001`" in e for e in errors), errors)

    def test_active_doc_drift_and_schema_sync_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ssot").mkdir(parents=True)
            (root / "docs").mkdir(parents=True)
            manifest = {
                "compiler_version": "1.0.0-beta.1",
                "abi_version": "1.0.0-beta.1",
                "abi_protocol": "FMX1",
                "lean_schema": "fmx-lean-v2",
                "tv_schema": "fmx-tv-v3",
                "pins": {
                    "fermix_formal_sha": "a" * 40,
                    "org_github_workflow_sha": "b" * 40,
                },
                "ecosystem": {"fermix_wheels_count": 42},
            }
            (root / "ssot" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (root / "README.md").write_text("# Fermix (v0.2)\n", encoding="utf-8")
            (root / "SPEC.md").write_text(
                "# Fermix v0.2 Language Specification\n"
                "### 3.12 ABI v1.0.0-beta.1 (`1.0.0-beta.1`) Contract Specification\n"
                "bool is_err;\n"
                "fmx-lean-v1\n",
                encoding="utf-8",
            )
            (root / "CHANGELOG.md").write_text(
                "fermix1 emit-core and `fermix_trap` C ABI\n",
                encoding="utf-8",
            )
            (root / "docs" / "STAGE0_FREEZE.md").write_text("ABI 1.0-rc1\n", encoding="utf-8")
            (root / "docs" / "FPGA_HLS.md").write_text("schema fmx-lean-v1\n", encoding="utf-8")
            (root / "docs" / "FPGA_HLS.zh-CN.md").write_text(
                "fermix1 emit-lean lean_obligation_schema fmx-lean-v1 and lean_bridge_schema fmx-lean-v2\n",
                encoding="utf-8",
            )

            doc_errors = gov.check_doc_ssot_invariants(root)
            self.assertTrue(any("README.md" in e and "v0.2" in e for e in doc_errors), doc_errors)
            self.assertTrue(any("SPEC.md" in e and "bool is_err;" in e for e in doc_errors), doc_errors)
            self.assertTrue(any("CHANGELOG.md" in e and "fermix1 emit-" in e for e in doc_errors), doc_errors)
            self.assertTrue(any("CHANGELOG.md" in e and "fermix_trap_code" in e for e in doc_errors), doc_errors)
            self.assertTrue(any("STAGE0_FREEZE.md" in e and "1.0-rc1" in e for e in doc_errors), doc_errors)
            self.assertTrue(any("FPGA_HLS.md" in e and "fmx-lean-v1" in e for e in doc_errors), doc_errors)
            self.assertFalse(any("FPGA_HLS.zh-CN.md" in e and "fmx-lean-v1" in e for e in doc_errors), doc_errors)

            ssot_errors = gov.check_ssot_manifest_sync(root)
            self.assertTrue(any("README.md" in e and "compiler_version" in e for e in ssot_errors), ssot_errors)
            self.assertTrue(any("README.md" in e and "lean_schema" in e for e in ssot_errors), ssot_errors)
            self.assertTrue(any("README.md" in e and "tv_schema" in e for e in ssot_errors), ssot_errors)
            self.assertTrue(any("FPGA_HLS.md" in e and "lean_schema" in e for e in ssot_errors), ssot_errors)

    def test_crates_hygiene_rejects_hardcoded_host_paths_in_scripts_and_tests(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts").mkdir(parents=True)
            (root / "tests").mkdir(parents=True)
            (root / "scripts" / "sample_gate.py").write_text(
                'CC = "/tmp/tools/gcc15/bin/gcc"\n',
                encoding="utf-8",
            )
            (root / "tests" / "test_sample.py").write_text(
                'RUSTC = "/usr/local/cargo/bin/rustc"\n',
                encoding="utf-8",
            )
            errors = gov.check_crates_hygiene(root)
            self.assertTrue(any("scripts/sample_gate.py" in e and "sandbox gcc15" in e for e in errors), errors)
            self.assertTrue(any("tests/test_sample.py" in e and "/usr/local/cargo/bin" in e for e in errors), errors)

    def test_crates_hygiene_rejects_issue_or_wave_numbered_test_filenames(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tests").mkdir(parents=True)
            (root / "bootstrap" / "stage1" / "tests").mkdir(parents=True)
            (root / "tests" / "test_abi_fix_142.py").write_text("# dummy\n", encoding="utf-8")
            (root / "bootstrap" / "stage1" / "tests" / "test_issue999_patch.fmx").write_text(
                "module m;\n", encoding="utf-8"
            )
            (root / "tests" / "test_contract_clean.py").write_text("# clean\n", encoding="utf-8")
            errors = gov.check_crates_hygiene(root)
            self.assertTrue(any("tests/test_abi_fix_142.py" in e for e in errors), errors)
            self.assertTrue(any("test_issue999_patch.fmx" in e for e in errors), errors)
            self.assertFalse(any("test_contract_clean.py" in e for e in errors), errors)

    def test_workflow_deleted_paths_passes_on_repo_and_rejects_crates_refs(self) -> None:
        self.assertEqual(gov.check_workflow_deleted_paths(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "clean.yml").write_text(
                "# crates/ was archived in Stage-0\n"
                "jobs:\n"
                "  build:\n"
                "    steps:\n"
                "      - run: tar -czf dist/seed.tar.gz -C stage-seed bootstrap runtime LICENSE\n"
                "      - run: echo https://crates.io/crates/serde\n",
                encoding="utf-8",
            )
            self.assertEqual(gov.check_workflow_deleted_paths(root), [])

            (wf_dir / "broken.yml").write_text(
                "jobs:\n"
                "  build:\n"
                "    steps:\n"
                "      - run: tar -czf dist/seed.tar.gz -C stage-seed bootstrap crates LICENSE\n"
                "      - run: cp -r crates/fermix-std stage/\n",
                encoding="utf-8",
            )
            errors = gov.check_workflow_deleted_paths(root)
            self.assertEqual(len(errors), 2, errors)
            self.assertTrue(any("broken.yml:4" in e and "crates/" in e for e in errors), errors)
            self.assertTrue(any("broken.yml:5" in e and "crates/" in e for e in errors), errors)

    def test_test_naming_hygiene_rejects_violations_with_empty_allowlist(self) -> None:
        self.assertEqual(gov.LEGACY_TEST_FILENAME_ALLOWLIST, frozenset())
        self.assertEqual(gov.check_test_naming_hygiene(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tests").mkdir(parents=True)
            (root / "tests" / "test_contract_clean.py").write_text("# clean\n", encoding="utf-8")
            bad_names = (
                "test_rfc_98_lowering_abi.py",
                "test_stage1_issue_190_regressions.py",
                "test_fcore_v2_wave2_lowering.py",
                "test_stage1_phase3_abi.py",
                "test_issue_205_fix.py",
                "test_rfc_101_abi.py",
                "test_adr_12_check.py",
                "test_parser_regression.py",
                "test_lexer_edge_case.py",
            )
            for bad_name in bad_names:
                (root / "tests" / bad_name).write_text("# bad\n", encoding="utf-8")

            errors = gov.check_test_naming_hygiene(root)
            self.assertEqual(len(errors), len(bad_names), errors)
            for bad_name in bad_names:
                self.assertTrue(any(bad_name in e for e in errors), f"expected {bad_name} in {errors}")
            self.assertFalse(any("test_contract_clean.py" in e for e in errors), errors)


    def test_ssot_manifest_sync_enforces_agents_abi_version_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ssot").mkdir(parents=True)
            manifest = {
                "compiler_version": "1.0.0-beta.2",
                "abi_version": "1.0.0-beta.2",
                "abi_protocol": "FMX1",
                "lean_schema": "fmx-lean-v2",
                "tv_schema": "fmx-tv-v3",
                "pins": {
                    "fermix_formal_sha": "a" * 40,
                    "org_github_workflow_sha": "b" * 40,
                },
                "ecosystem": {"fermix_wheels_count": 59},
            }
            (root / "ssot" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            # Positive: AGENTS.md matches current abi_version and ignores 2-part versions like Apache-2.0 / ## 1.5
            (root / "AGENTS.md").write_text(
                "## 1.5 Governance\n"
                "ABI v1.0.0-beta.2 (`1.0.0-beta.2` / `\"FMX1\"`)\n"
                "Apache-2.0 and MulanPSL-2.0\n",
                encoding="utf-8",
            )
            agents_errors = [e for e in gov.check_ssot_manifest_sync(root) if "AGENTS.md" in e]
            self.assertEqual(agents_errors, [], agents_errors)

            # Negative: partial update leaving a stale semver reference
            (root / "AGENTS.md").write_text(
                "ABI v1.0.0-beta.2 (`1.0.0-beta.2`)\n"
                "Legacy ABI v1.0.0-beta.1 (`1.0.0-beta.1`)\n",
                encoding="utf-8",
            )
            agents_errors = [e for e in gov.check_ssot_manifest_sync(root) if "AGENTS.md" in e]
            self.assertTrue(
                any("AGENTS.md:2" in e and "stale semver `1.0.0-beta.1`" in e for e in agents_errors),
                agents_errors,
            )

            # Negative: only stale semver present (missing current abi_version)
            (root / "AGENTS.md").write_text(
                "ABI v1.0.0-beta.1 (`1.0.0-beta.1`)\n",
                encoding="utf-8",
            )
            agents_errors = [e for e in gov.check_ssot_manifest_sync(root) if "AGENTS.md" in e]
            self.assertTrue(
                any("missing ssot/manifest.json abi_version `ABI v1.0.0-beta.2`" in e for e in agents_errors),
                agents_errors,
            )
            self.assertTrue(
                any("stale semver `1.0.0-beta.1`" in e for e in agents_errors),
                agents_errors,
            )

            # Negative: missing abi_version completely
            (root / "AGENTS.md").write_text("# AGENTS.md\nNo version listed.\n", encoding="utf-8")
            agents_errors = [e for e in gov.check_ssot_manifest_sync(root) if "AGENTS.md" in e]
            self.assertEqual(len(agents_errors), 1, agents_errors)
            self.assertIn("missing ssot/manifest.json abi_version", agents_errors[0])

    def test_ssot_manifest_sync_dynamically_checks_new_org_workflows_and_mirror_cn(self) -> None:
        org_sha = "b" * 40
        wrong_sha = "d" * 40
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ssot").mkdir(parents=True)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            manifest = {
                "compiler_version": "1.0.0-beta.2",
                "abi_version": "1.0.0-beta.2",
                "abi_protocol": "FMX1",
                "lean_schema": "fmx-lean-v2",
                "tv_schema": "fmx-tv-v3",
                "pins": {
                    "fermix_formal_sha": "a" * 40,
                    "org_github_workflow_sha": org_sha,
                },
                "ecosystem": {"fermix_wheels_count": 59},
            }
            (root / "ssot" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            (wf_dir / "mirror-cn.yml").write_text(
                f"uses: fermix-lang/.github/.github/workflows/_reusable-mirror-cn.yml@{wrong_sha}\n"
                f"  control_plane_ref: {wrong_sha}\n",
                encoding="utf-8",
            )
            (wf_dir / "new-unpinned.yml").write_text(
                "uses: fermix-lang/.github/.github/workflows/new-reusable.yml@main\n"
                "  control_plane_ref: main\n",
                encoding="utf-8",
            )
            (wf_dir / "new-drifted.yml").write_text(
                f"uses: fermix-lang/.github/.github/workflows/new-reusable.yml@{wrong_sha}\n",
                encoding="utf-8",
            )
            (wf_dir / "new-valid.yml").write_text(
                f"uses: fermix-lang/.github/.github/workflows/new-reusable.yml@{org_sha}\n"
                f"  control_plane_ref: {org_sha}\n",
                encoding="utf-8",
            )

            errors = gov.check_ssot_manifest_sync(root)
            self.assertTrue(
                any("mirror-cn.yml" in e and "reusable workflow pin" in e for e in errors),
                errors,
            )
            self.assertTrue(
                any("mirror-cn.yml" in e and "control_plane_ref" in e for e in errors),
                errors,
            )
            self.assertTrue(
                any("new-unpinned.yml" in e and "must be pinned" in e for e in errors),
                errors,
            )
            self.assertTrue(
                any("new-unpinned.yml" in e and "control_plane_ref" in e for e in errors),
                errors,
            )
            self.assertTrue(
                any("new-drifted.yml" in e and "reusable workflow pin" in e for e in errors),
                errors,
            )
            self.assertFalse(any("new-valid.yml" in e for e in errors), errors)

    def test_check_pr_metadata_enforces_collapsible_details_zh_only(self) -> None:
        from unittest import mock

        valid_body = (
            "<details>\n"
            "<summary>简体中文</summary>\n\n"
            "测试中文摘要。\n\n"
            "</details>\n\n"
            "## Summary\n\n"
            "Test English summary.\n\n"
            "## Verification\n\n"
            "- [x] `python3 scripts/verify-governance.py`\n"
        )
        with mock.patch.dict(
            "os.environ",
            {
                "PR_TITLE": "feat(governance): enforce collapsible zh summary",
                "PR_BODY": valid_body,
                "PR_CHANGED_FILES": "",
                "PR_LABELS": "lane:agent-1",
                "PR_HEAD_REF": "",
                "PR_AUTHOR": "",
            },
            clear=False,
        ):
            self.assertEqual(gov.check_pr_metadata(), [])

        legacy_body = (
            "## 简体中文\n\n"
            "旧版标题格式。\n\n"
            "## Summary\n\n"
            "Test English summary.\n\n"
            "## Verification\n\n"
            "- [x] `python3 scripts/verify-governance.py`\n"
        )
        with mock.patch.dict(
            "os.environ",
            {
                "PR_TITLE": "feat(governance): enforce collapsible zh summary",
                "PR_BODY": legacy_body,
                "PR_CHANGED_FILES": "",
                "PR_LABELS": "lane:agent-1",
                "PR_HEAD_REF": "",
                "PR_AUTHOR": "",
            },
            clear=False,
        ):
            errors = gov.check_pr_metadata()
            self.assertTrue(
                any("<details><summary>简体中文</summary>...</details>" in e for e in errors),
                errors,
            )
            self.assertFalse(any("legacy" in e.lower() for e in errors), errors)

        after_summary_body = (
            "## Summary\n\n"
            "Test English summary.\n\n"
            "<details><summary>简体中文</summary>\n\n"
            "顺序错误。\n\n"
            "</details>\n\n"
            "## Verification\n\n"
            "- [x] `python3 scripts/verify-governance.py`\n"
        )
        with mock.patch.dict(
            "os.environ",
            {
                "PR_TITLE": "feat(governance): enforce collapsible zh summary",
                "PR_BODY": after_summary_body,
                "PR_CHANGED_FILES": "",
                "PR_LABELS": "lane:agent-1",
                "PR_HEAD_REF": "",
                "PR_AUTHOR": "",
            },
            clear=False,
        ):
            errors = gov.check_pr_metadata()
            self.assertTrue(
                any("before `## Summary`" in e for e in errors),
                errors,
            )

    def test_check_pr_metadata_dual_lane_human_vs_agent(self) -> None:
        import io
        from contextlib import redirect_stdout
        from unittest import mock

        # Minimal human PR passes with advisory hints on stdout.
        buf = io.StringIO()
        with mock.patch.dict(
            "os.environ",
            {
                "PR_TITLE": "Fix typo in README",
                "PR_BODY": "Just fixed a spelling typo.",
                "PR_CHANGED_FILES": "README.md",
                "PR_LABELS": "",
                "PR_HEAD_REF": "fix-typo",
                "PR_AUTHOR": "contributor",
            },
            clear=False,
        ), redirect_stdout(buf):
            self.assertEqual(gov.check_pr_metadata(), [])
        self.assertIn("PR governance notice (human lane):", buf.getvalue())

        # Empty title or body fails even in human lane.
        with mock.patch.dict(
            "os.environ",
            {
                "PR_TITLE": "",
                "PR_BODY": "   ",
                "PR_CHANGED_FILES": "",
                "PR_LABELS": "",
                "PR_HEAD_REF": "human-branch",
                "PR_AUTHOR": "alice",
            },
            clear=False,
        ):
            errors = gov.check_pr_metadata()
            self.assertTrue(any("non-empty" in e and "title" in e.lower() for e in errors), errors)
            self.assertTrue(any("non-empty" in e and "body" in e.lower() for e in errors), errors)

        # Protected-path guard still applies in human lane.
        with mock.patch.dict(
            "os.environ",
            {
                "PR_TITLE": "Update seed",
                "PR_BODY": "Refreshed seed locally.",
                "PR_CHANGED_FILES": "bootstrap/seed/fermix1.c",
                "PR_LABELS": "",
                "PR_HEAD_REF": "seed-update",
                "PR_AUTHOR": "alice",
            },
            clear=False,
        ):
            errors = gov.check_pr_metadata()
            self.assertTrue(any("seed-break-glass" in e for e in errors), errors)

        # dependabot[bot] stays in human lane.
        self.assertFalse(gov.is_agent_pr(set(), pr_head_ref="dependabot/pip/foo", pr_author="dependabot[bot]"))

        # Agent lane triggers on label, branch prefix, or non-dependabot bot author.
        for env_overrides in (
            {"PR_LABELS": "agent:codex", "PR_HEAD_REF": "", "PR_AUTHOR": "human"},
            {"PR_LABELS": "lane:agent-2", "PR_HEAD_REF": "", "PR_AUTHOR": "human"},
            {"PR_LABELS": "", "PR_HEAD_REF": "night/2026-12-29", "PR_AUTHOR": "human"},
            {"PR_LABELS": "", "PR_HEAD_REF": "agent/cleanup", "PR_AUTHOR": "human"},
            {"PR_LABELS": "", "PR_HEAD_REF": "main-fix", "PR_AUTHOR": "fermix-factory[bot]"},
        ):
            with mock.patch.dict(
                "os.environ",
                {
                    "PR_TITLE": "Fix typo",
                    "PR_BODY": "Short body without template.",
                    "PR_CHANGED_FILES": "",
                    **env_overrides,
                },
                clear=False,
            ):
                errors = gov.check_pr_metadata()
                self.assertTrue(any("Conventional Commits" in e for e in errors), (env_overrides, errors))
                self.assertTrue(any("<details><summary>简体中文</summary>...</details>" in e for e in errors), (env_overrides, errors))


if __name__ == "__main__":
    unittest.main()
