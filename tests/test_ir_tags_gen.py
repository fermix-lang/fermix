"""Unit tests for Declarative IR Tags SSOT (schema/fmx_ir_tags.json + scripts/gen_ir_tags.py)."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "gen_ir_tags.py"
SCHEMA = REPO_ROOT / "schema" / "fmx_ir_tags.json"
GEN_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "ir_tags_gen.fmx"


def run_gen(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(REPO_ROOT),
        text=True,
        capture_output=True,
        check=False,
    )


class TestIrTagsGen(unittest.TestCase):
    def test_check_passes_on_repo(self) -> None:
        res = run_gen("--check")
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn("OK:", res.stdout)
        self.assertIn("346 tags", res.stdout)

    def test_mutated_schema_value_fails_check(self) -> None:
        data = json.loads(SCHEMA.read_text(encoding="utf-8"))
        # Mutate FC2_DECL_STRUCT from 1 -> 999.
        mutated = False
        for table in data["tables"]:
            for tag in table["tags"]:
                if tag["name"] == "FC2_DECL_STRUCT":
                    tag["value"] = 999
                    mutated = True
                    break
        self.assertTrue(mutated)
        with tempfile.TemporaryDirectory() as tmp:
            bad_schema = pathlib.Path(tmp) / "bad_schema.json"
            bad_schema.write_text(json.dumps(data, indent=2), encoding="utf-8")
            res = run_gen("--schema", str(bad_schema), "--out", str(GEN_FMX), "--check")
            self.assertEqual(res.returncode, 1)
            self.assertIn("value drift for FC2_DECL_STRUCT", res.stderr)

    def test_missing_tag_in_schema_fails_check(self) -> None:
        data = json.loads(SCHEMA.read_text(encoding="utf-8"))
        for table in data["tables"]:
            if table["name"] == "abi_prim":
                table["tags"] = [t for t in table["tags"] if t["name"] != "ABI_PRIM_CSTR"]
        with tempfile.TemporaryDirectory() as tmp:
            bad_schema = pathlib.Path(tmp) / "missing_tag.json"
            bad_schema.write_text(json.dumps(data, indent=2), encoding="utf-8")
            res = run_gen("--schema", str(bad_schema), "--out", str(GEN_FMX), "--check")
            self.assertEqual(res.returncode, 1)
            self.assertIn("ABI_PRIM_CSTR", res.stderr)

    def test_mutated_generated_file_fails_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_fmx = pathlib.Path(tmp) / "ir_tags_gen.fmx"
            text = GEN_FMX.read_text(encoding="utf-8")
            bad_fmx.write_text(
                text.replace("const FC2_TY_PRIM: i64 = 0;", "const FC2_TY_PRIM: i64 = 42;", 1),
                encoding="utf-8",
            )
            res = run_gen("--out", str(bad_fmx), "--check")
            self.assertEqual(res.returncode, 1)
            self.assertIn("out of date", res.stderr)

    def test_lean_out_generates_valid_definitions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lean_path = pathlib.Path(tmp) / "IrTagsSchema.lean"
            res = run_gen("--lean-out", str(lean_path))
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertTrue(lean_path.is_file())
            content = lean_path.read_text(encoding="utf-8")
            self.assertIn("namespace Fermix.IrTagsSchema", content)
            self.assertIn("def FC2_DECL_STRUCT : Int := 1", content)
            self.assertIn("def FC2_STMT_LET : Int := 1", content)
            self.assertIn("def FC2_EXPR_CONST_INT : Int := 1", content)
            self.assertIn("def FC2_TY_PRIM : Int := 0", content)
            self.assertIn("def ABI_PRIM_VOID : Int := 0", content)
            self.assertIn("inductive AbiTypeKind where", content)
            self.assertIn("def abiTypeKindId : AbiTypeKind → Int", content)
            self.assertIn("example : FC2_PRIM_I64 = ABI_PRIM_I64 := rfl", content)
            self.assertIn("end Fermix.IrTagsSchema", content)

            # Checking with --lean-out passes when unchanged.
            chk = run_gen("--check", "--lean-out", str(lean_path))
            self.assertEqual(chk.returncode, 0, msg=chk.stderr)

            # Checking with --lean-out fails if Lean file is mutated.
            lean_path.write_text(content + "\n-- drift\n", encoding="utf-8")
            chk_bad = run_gen("--check", "--lean-out", str(lean_path))
            self.assertEqual(chk_bad.returncode, 1)
            self.assertIn("lean file out of date", chk_bad.stderr)


if __name__ == "__main__":
    unittest.main()
