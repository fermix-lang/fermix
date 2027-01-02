"""Verify every ```fermix snippet in docs/AI_PRIMER.md passes fermix1 check."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PRIMER_PATH = REPO_ROOT / "docs" / "AI_PRIMER.md"
_FENCE_RE = re.compile(r"```fermix\r?\n(.*?)\r?\n```", re.DOTALL)


def _find_fermix1() -> str:
    for env_key in ("FERMIX1_BIN", "FERMIX_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key)
        if val and Path(val).is_file() and os.access(val, os.X_OK):
            return val
    for name in ("fermix1", "fermix"):
        found = shutil.which(name)
        if found:
            return found
    for cand in (REPO_ROOT / "build" / "fermix1", REPO_ROOT / "fermix1"):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    raise RuntimeError("could not locate fermix1 binary (set FERMIX1_BIN)")


def _extract_fermix_blocks(md_text: str) -> list[str]:
    return [m.group(1) for m in _FENCE_RE.finditer(md_text)]


class TestAiPrimerSnippets(unittest.TestCase):
    """Ensure docs/AI_PRIMER.md code blocks stay compiler-verified."""

    def test_primer_line_budget_and_block_count(self) -> None:
        text = PRIMER_PATH.read_text(encoding="utf-8")
        line_count = len(text.splitlines())
        self.assertGreaterEqual(line_count, 200, f"AI_PRIMER.md too short: {line_count} lines")
        self.assertLessEqual(line_count, 300, f"AI_PRIMER.md too long: {line_count} lines")
        blocks = _extract_fermix_blocks(text)
        self.assertGreaterEqual(len(blocks), 5, f"expected >=5 fermix blocks, found {len(blocks)}")
        self.assertLessEqual(len(blocks), 8, f"expected <=8 fermix blocks, found {len(blocks)}")

    def test_all_fermix_snippets_pass_fermix1_check(self) -> None:
        fermix1 = _find_fermix1()
        text = PRIMER_PATH.read_text(encoding="utf-8")
        blocks = _extract_fermix_blocks(text)
        self.assertTrue(blocks, "no ```fermix blocks found in docs/AI_PRIMER.md")

        with tempfile.TemporaryDirectory(prefix="fmx_ai_primer_") as td:
            for idx, code in enumerate(blocks, start=1):
                src_path = Path(td) / f"snippet_{idx}.fmx"
                src_path.write_text(code + "\n", encoding="utf-8")
                with self.subTest(snippet=idx):
                    proc = subprocess.run(
                        [fermix1, "check", "--format=json", str(src_path)],
                        text=True,
                        capture_output=True,
                        timeout=30,
                        check=False,
                    )
                    self.assertEqual(
                        proc.returncode,
                        0,
                        msg=f"snippet #{idx} failed fermix1 check:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}\nCODE:\n{code}",
                    )


if __name__ == "__main__":
    unittest.main()
