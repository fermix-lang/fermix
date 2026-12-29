"""Unit tests for scripts/verify_examples.py documentation code-block checks."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_examples() -> ModuleType:
    script = ROOT / "scripts" / "verify_examples.py"
    spec = importlib.util.spec_from_file_location("verify_examples_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


examples = _load_verify_examples()


class VerifyExamplesTests(unittest.TestCase):
    def test_extract_fermix_blocks_selects_only_fermix_fences(self) -> None:
        markdown = (
            "# Demo\n\n"
            "```bash\nfermix run hello.fmx\n```\n\n"
            "```fermix\nmodule a;\nfn main() -> i32 { return 0; }\n```\n\n"
            "```text\nnot code\n```\n\n"
            "```fermix\r\nmodule b;\r\n```\r\n"
        )
        blocks = examples.extract_fermix_blocks(markdown)
        self.assertEqual(len(blocks), 2)
        self.assertIn("module a;", blocks[0])
        self.assertIn("module b;", blocks[1])

    def test_repository_docs_contain_extractable_fermix_blocks(self) -> None:
        expected = {
            "README.md": 1,
            "README.zh-CN.md": 1,
            "docs/getting-started/quickstart.md": 2,
        }
        self.assertEqual(tuple(expected), examples.DEFAULT_DOCUMENTS)
        for rel, count in expected.items():
            blocks = examples.extract_fermix_blocks(
                (ROOT / rel).read_text(encoding="utf-8")
            )
            self.assertEqual(len(blocks), count, rel)
            for block in blocks:
                self.assertIn("module ", block, rel)

    def test_verify_documents_reports_check_results(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "README.md").write_text(
                "```fermix\nmodule good;\n```\n"
                "```fermix\nmodule bad;\n```\n",
                encoding="utf-8",
            )

            def fake_run(argv: list[str], **_kwargs: object) -> SimpleNamespace:
                source = Path(argv[-1])
                ok = "module good;" in source.read_text(encoding="utf-8")
                return SimpleNamespace(
                    returncode=0 if ok else 1,
                    stdout="" if ok else "line 1: error[E1007]",
                    stderr="",
                )

            with mock.patch.object(examples.subprocess, "run", side_effect=fake_run):
                checked, errors = examples.verify_documents(
                    root, Path("/nonexistent/fermix"), ("README.md",)
                )

        self.assertEqual(checked, 2)
        self.assertEqual(len(errors), 1)
        self.assertIn("README.md block 2", errors[0])
        self.assertIn("E1007", errors[0])

    def test_verify_documents_reports_missing_files_and_empty_docs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "empty.md").write_text("# no code blocks\n", encoding="utf-8")
            checked, errors = examples.verify_documents(
                root,
                Path("/nonexistent/fermix"),
                ("missing.md", "empty.md"),
            )
        self.assertEqual(checked, 0)
        self.assertEqual(len(errors), 2)
        self.assertTrue(any("missing.md" in err for err in errors))
        self.assertTrue(any("empty.md" in err for err in errors))

    def test_parse_args_accepts_stage1_alias_and_doc_override(self) -> None:
        args = examples.parse_args(
            ["--stage1", "/tmp/fermix1", "--doc", "README.md", "--doc", "README.zh-CN.md"]
        )
        self.assertEqual(args.compiler, Path("/tmp/fermix1"))
        self.assertEqual(args.documents, ["README.md", "README.zh-CN.md"])


if __name__ == "__main__":
    unittest.main()
