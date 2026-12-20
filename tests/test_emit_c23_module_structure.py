"""Structural verification tests for the modular emit_c23 decomposition."""

from pathlib import Path
import re
import unittest

SRC_DIR = Path(__file__).resolve().parent.parent / "bootstrap" / "stage1" / "src"
EMIT_C23_MODULES = (
    "emit_c23_bounds",
    "emit_c23_stmt",
    "emit_c23_types",
    "emit_c23",
)

_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][A-Za-z0-9_]*)\s*;", re.MULTILINE)
_FN_DEF_RE = re.compile(r"^(?:pub\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[\(<]", re.MULTILINE)
_CONST_DEF_RE = re.compile(r"^(?:pub\s+)?const\s+([A-Za-z_][A-Za-z0-9_]*)\s*[:=]", re.MULTILINE)


def _read_module(name: str) -> str:
    return (SRC_DIR / f"{name}.fmx").read_text(encoding="utf-8")


class TestEmitC23ModuleStructure(unittest.TestCase):
    def test_emit_c23_files_exist_and_headers_present(self) -> None:
        for name in EMIT_C23_MODULES:
            path = SRC_DIR / f"{name}.fmx"
            self.assertTrue(path.is_file(), f"Missing emit_c23 module: {path}")
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertTrue(
                any(line.startswith("//") for line in lines[:25]),
                f"{path.name} should include a module header comment near the top",
            )

    def test_emit_c23_root_size_and_submodule_imports(self) -> None:
        text = _read_module("emit_c23")
        line_count = len(text.splitlines())
        self.assertLessEqual(
            line_count,
            2000,
            f"emit_c23.fmx has {line_count} lines, expected <= 2000",
        )
        imports = set(_IMPORT_RE.findall(text))
        for sub in ("emit_c23_bounds", "emit_c23_stmt", "emit_c23_types"):
            self.assertIn(sub, imports, f"emit_c23.fmx must import {sub}")

    def test_emit_c23_submodule_line_ceilings(self) -> None:
        ceilings = {
            "emit_c23_bounds": 2000,
            "emit_c23_stmt": 2600,
            "emit_c23_types": 2000,
            "emit_c23": 2000,
        }
        for name, max_lines in ceilings.items():
            line_count = len(_read_module(name).splitlines())
            self.assertLessEqual(
                line_count,
                max_lines,
                f"{name}.fmx has {line_count} lines, expected <= {max_lines}",
            )

    def test_emit_c23_import_graph_is_acyclic(self) -> None:
        allowed = set(EMIT_C23_MODULES)
        graph: dict[str, list[str]] = {}
        for name in EMIT_C23_MODULES:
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

        for name in EMIT_C23_MODULES:
            dfs(name)

    def test_no_duplicate_top_level_definitions(self) -> None:
        seen_fns: dict[str, str] = {}
        seen_consts: dict[str, str] = {}

        for name in EMIT_C23_MODULES:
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
