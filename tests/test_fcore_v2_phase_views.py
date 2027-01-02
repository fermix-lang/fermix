"""Contract tests for disjoint immutable phase-boundary views over FcoreV2Module (#1227)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FC2_PATH = ROOT / "bootstrap" / "stage1" / "src" / "fcore_v2.fmx"
SUB_CONTAINER_FIELDS = frozenset({"has_body", "body", "has_stmt_arena", "stmt_arena"})


def _extract_struct_fields(text: str, name: str) -> dict[str, tuple[bool, str]]:
    m = re.search(rf"^pub struct {re.escape(name)}\s*\{{(.*?)^\}}", text, re.MULTILINE | re.DOTALL)
    if m is None:
        raise AssertionError(f"Missing struct {name}")
    fields: dict[str, tuple[bool, str]] = {}
    for raw in m.group(1).splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        fm = re.match(r"^(@sealed\s+)?pub\s+(\w+)\s*:\s*([^,]+),?$", line)
        if fm is None:
            raise AssertionError(f"Unparseable field in {name}: {raw!r}")
        fields[fm.group(2)] = (bool(fm.group(1)), fm.group(3).strip())
    return fields


class TestFcoreV2PhaseViews(unittest.TestCase):
    def setUp(self) -> None:
        self.text = FC2_PATH.read_text(encoding="utf-8")

    def test_phase_views_partition_fcore_v2_module_disjointly(self) -> None:
        mod_fields = _extract_struct_fields(self.text, "FcoreV2Module")
        expected_fields = {
            k: v for k, v in mod_fields.items() if k not in SUB_CONTAINER_FIELDS
        }

        views = {
            "SyntaxIndex": _extract_struct_fields(self.text, "SyntaxIndex"),
            "TypedCoreIr": _extract_struct_fields(self.text, "TypedCoreIr"),
            "AnalysisFacts": _extract_struct_fields(self.text, "AnalysisFacts"),
        }

        seen: dict[str, str] = {}
        for vname, vfields in views.items():
            self.assertTrue(vfields, f"{vname} must not be empty")
            for fname, (v_sealed, v_ty) in vfields.items():
                self.assertNotIn(fname, seen, f"Field {fname} duplicated in {seen.get(fname)} and {vname}")
                seen[fname] = vname
                self.assertIn(fname, expected_fields, f"Unknown field {fname} in {vname}")
                m_sealed, m_ty = expected_fields[fname]
                self.assertEqual(v_ty, m_ty, f"Type mismatch for {vname}.{fname}: {v_ty} != {m_ty}")
                self.assertEqual(
                    v_sealed,
                    m_sealed,
                    f"@sealed mismatch for {vname}.{fname}: {v_sealed} != {m_sealed}",
                )

        missing = sorted(set(expected_fields) - set(seen))
        self.assertEqual(missing, [], f"FcoreV2Module fields missing from phase views: {missing}")

    def test_constructors_declared(self) -> None:
        for fn_sig in (
            "pub fn fc2_syntax_index(m: FcoreV2Module) -> SyntaxIndex",
            "pub fn fc2_typed_core_ir(m: FcoreV2Module) -> TypedCoreIr",
            "pub fn fc2_analysis_facts(m: FcoreV2Module) -> AnalysisFacts",
        ):
            self.assertIn(fn_sig, self.text)


if __name__ == "__main__":
    unittest.main()
