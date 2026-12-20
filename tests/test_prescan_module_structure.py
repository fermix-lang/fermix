"""Structural verification tests for the modular prescan decomposition."""

from pathlib import Path
import re
import unittest

SRC_DIR = Path(__file__).resolve().parent.parent / "bootstrap" / "stage1" / "src"
PRESCAN_MODULES = (
    "prescan_types",
    "prescan_bounds",
    "prescan_generics",
    "prescan",
)

_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][A-Za-z0-9_]*)\s*;", re.MULTILINE)
_FN_DEF_RE = re.compile(r"^(?:pub\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[\(<]", re.MULTILINE)
_CONST_DEF_RE = re.compile(r"^(?:pub\s+)?const\s+([A-Za-z_][A-Za-z0-9_]*)\s*[:=]", re.MULTILINE)


def _read_module(name: str) -> str:
    return (SRC_DIR / f"{name}.fmx").read_text(encoding="utf-8")


class TestPrescanModuleStructure(unittest.TestCase):
    def test_prescan_files_exist_and_headers_present(self) -> None:
        for name in PRESCAN_MODULES:
            path = SRC_DIR / f"{name}.fmx"
            self.assertTrue(path.is_file(), f"Missing prescan module: {path}")
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertTrue(
                any(line.startswith("//") for line in lines[:25]),
                f"{path.name} should include a module header comment near the top",
            )

    def test_prescan_root_size_and_submodule_imports(self) -> None:
        text = _read_module("prescan")
        line_count = len(text.splitlines())
        self.assertLessEqual(
            line_count,
            2000,
            f"prescan.fmx has {line_count} lines, expected <= 2000",
        )
        imports = set(_IMPORT_RE.findall(text))
        for sub in ("prescan_types", "prescan_bounds", "prescan_generics"):
            self.assertIn(sub, imports, f"prescan.fmx must import {sub}")

    def test_prescan_import_graph_is_acyclic(self) -> None:
        allowed = set(PRESCAN_MODULES)
        graph: dict[str, list[str]] = {}
        for name in PRESCAN_MODULES:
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

        for name in PRESCAN_MODULES:
            dfs(name)

    def test_no_duplicate_top_level_definitions(self) -> None:
        seen_fns: dict[str, str] = {}
        seen_consts: dict[str, str] = {}

        for name in PRESCAN_MODULES:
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


if __name__ == "__main__":
    unittest.main()
