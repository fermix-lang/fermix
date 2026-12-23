"""Structural verification tests for the v1-free modular ir_* decomposition."""

from pathlib import Path
import re
import unittest

SRC_DIR = Path(__file__).resolve().parent.parent / "bootstrap" / "stage1" / "src"
IR_MODULES = (
    "ir_defs",
    "ir_const",
    "ir_closures",
    "ir_facts",
    "ir_intervals",
)
RETIRED_V1_FILES = (
    "core_ir.fmx",
    "lower_core.fmx",
    "lower_core_const.fmx",
    "lower_core_facts.fmx",
    "lower_core_closures.fmx",
    "lower_core_intervals.fmx",
)

_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][A-Za-z0-9_]*)\s*;", re.MULTILINE)
_FN_DEF_RE = re.compile(r"^(?:pub\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[\(<]", re.MULTILINE)
_CONST_DEF_RE = re.compile(r"^(?:pub\s+)?const\s+([A-Za-z_][A-Za-z0-9_]*)\s*[:=]", re.MULTILINE)
_STRUCT_DEF_RE = re.compile(
    r"^(?:pub\s+)?(?:(?:frozen|copy)\s+)?struct\s+([A-Za-z_][A-Za-z0-9_]*)\b",
    re.MULTILINE,
)


def _read_module(name: str) -> str:
    return (SRC_DIR / f"{name}.fmx").read_text(encoding="utf-8")


class TestLowerCoreModuleStructure(unittest.TestCase):
    def test_retired_v1_files_are_absent(self) -> None:
        for filename in RETIRED_V1_FILES:
            path = SRC_DIR / filename
            self.assertFalse(path.exists(), f"Retired F-Core v1 file must not exist: {path}")

    def test_ir_files_exist_and_headers_present(self) -> None:
        for name in IR_MODULES:
            path = SRC_DIR / f"{name}.fmx"
            self.assertTrue(path.is_file(), f"Missing v1-free IR module: {path}")
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertTrue(
                any(line.startswith("//") for line in lines[:25]),
                f"{path.name} should include a module header comment near the top",
            )

    def test_ir_import_graph_is_acyclic(self) -> None:
        allowed = set(IR_MODULES)
        graph: dict[str, list[str]] = {}
        for name in IR_MODULES:
            graph[name] = [
                dep for dep in _IMPORT_RE.findall(_read_module(name)) if dep in allowed
            ]

        visited: set[str] = set()
        visiting: set[str] = set()

        def dfs(node: str) -> None:
            if node in visiting:
                self.fail(f"Import cycle detected involving {node}")
            if node in visited:
                return
            visiting.add(node)
            for dep in graph[node]:
                dfs(dep)
            visiting.remove(node)
            visited.add(node)

        for name in IR_MODULES:
            dfs(name)

    def test_no_duplicate_top_level_definitions(self) -> None:
        seen_fns: dict[str, str] = {}
        seen_consts: dict[str, str] = {}
        seen_structs: dict[str, str] = {}

        for name in IR_MODULES:
            text = _read_module(name)
            for fn_name in _FN_DEF_RE.findall(text):
                self.assertNotIn(
                    fn_name,
                    seen_fns,
                    f"Duplicate fn {fn_name} in {name}.fmx and {seen_fns.get(fn_name)}.fmx",
                )
                seen_fns[fn_name] = name
            for const_name in _CONST_DEF_RE.findall(text):
                self.assertNotIn(
                    const_name,
                    seen_consts,
                    f"Duplicate const {const_name} in {name}.fmx and {seen_consts.get(const_name)}.fmx",
                )
                seen_consts[const_name] = name
            for struct_name in _STRUCT_DEF_RE.findall(text):
                self.assertNotIn(
                    struct_name,
                    seen_structs,
                    f"Duplicate struct {struct_name} in {name}.fmx and {seen_structs.get(struct_name)}.fmx",
                )
                seen_structs[struct_name] = name


if __name__ == "__main__":
    unittest.main()
