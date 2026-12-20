"""Structural verification tests for the modular emit_expr decomposition."""

from pathlib import Path
import re
import unittest

SRC_DIR = Path(__file__).resolve().parent.parent / "bootstrap" / "stage1" / "src"
EMIT_EXPR_MODULES = (
    "emit_expr_types",
    "emit_expr_contracts",
    "emit_expr_infer",
    "emit_expr_calls",
    "emit_expr",
)

_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][A-Za-z0-9_]*)\s*;", re.MULTILINE)
_FN_DEF_RE = re.compile(r"^(?:pub\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[\(<]", re.MULTILINE)
_CONST_DEF_RE = re.compile(r"^(?:pub\s+)?const\s+([A-Za-z_][A-Za-z0-9_]*)\s*[:=]", re.MULTILINE)


def _read_module(name: str) -> str:
    return (SRC_DIR / f"{name}.fmx").read_text(encoding="utf-8")


class TestEmitExprModuleStructure(unittest.TestCase):
    def test_emit_expr_files_exist_and_headers_present(self) -> None:
        for name in EMIT_EXPR_MODULES:
            path = SRC_DIR / f"{name}.fmx"
            self.assertTrue(path.is_file(), f"Missing emit_expr module: {path}")
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertTrue(
                any(line.startswith("//") for line in lines[:25]),
                f"{path.name} should include a module header comment near the top",
            )

    def test_emit_expr_module_size_ceilings_and_submodule_imports(self) -> None:
        for name in EMIT_EXPR_MODULES:
            line_count = len(_read_module(name).splitlines())
            self.assertLessEqual(
                line_count,
                2000,
                f"{name}.fmx has {line_count} lines, expected <= 2000",
            )
        imports = set(_IMPORT_RE.findall(_read_module("emit_expr")))
        for sub in (
            "emit_expr_types",
            "emit_expr_contracts",
            "emit_expr_infer",
            "emit_expr_calls",
        ):
            self.assertIn(sub, imports, f"emit_expr.fmx must import {sub}")

    def test_emit_expr_import_graph_is_acyclic(self) -> None:
        allowed = set(EMIT_EXPR_MODULES)
        graph: dict[str, list[str]] = {}
        for name in EMIT_EXPR_MODULES:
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

        for name in EMIT_EXPR_MODULES:
            dfs(name)

    def test_no_duplicate_top_level_definitions(self) -> None:
        seen_fns: dict[str, str] = {}
        seen_consts: dict[str, str] = {}

        for name in EMIT_EXPR_MODULES:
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



    def test_u_arith_macro_no_sign_compare_warnings(self) -> None:
        """FMX_DEF_U_ARITH must cast overflow comparisons to uint64_t so GCC 12 -Werror=sign-compare passes on u8/u16."""
        contracts = (SRC_DIR / "emit_expr_contracts.fmx").read_text(encoding="utf-8")
        self.assertIn("((uint64_t)a > ((uint64_t)(UMAX) - (uint64_t)b))", contracts)
        self.assertIn("(uint64_t)a <= ((uint64_t)(UMAX) - (uint64_t)b)", contracts)
        self.assertIn("(uint64_t)b > ((uint64_t)(UMAX) / (uint64_t)a)", contracts)
        self.assertIn("(uint64_t)b <= ((uint64_t)(UMAX) / (uint64_t)a)", contracts)


if __name__ == "__main__":
    unittest.main()
