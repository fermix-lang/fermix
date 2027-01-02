"""Unit tests for P1-1 declarative stable ABI SSOT schema & generator."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GEN_SCRIPT = ROOT / "scripts" / "gen_abi_contract.py"
BUMP_SCRIPT = ROOT / "scripts" / "bump_formal_sha.py"
SCHEMA_PATH = ROOT / "schema" / "fmx_contract.json"
GEN_HEADER = ROOT / "runtime" / "fermix_abi_gen.h"
DOCS_TABLES = ROOT / "docs" / "abi_tables.md"
ABI_H = ROOT / "runtime" / "fermix_abi.h"
MANIFEST = ROOT / "ssot" / "manifest.json"


def _find_tool(env_var: str, preferred_name: str, *fallbacks: str) -> str | None:
    env_val = os.environ.get(env_var)
    if env_val:
        resolved = shutil.which(env_val) or (env_val if Path(env_val).is_file() else None)
        if resolved:
            return resolved
    custom = Path.home() / "tools" / "gcc16" / "bin" / preferred_name
    if custom.is_file():
        return str(custom)
    for name in (preferred_name, *fallbacks):
        found = shutil.which(name)
        if found:
            return found
    return None

TEST_C23 = r"""
#include "fermix_abi_gen.h"
#include <assert.h>
#include <stddef.h>
#include <stdint.h>

int main(void) {
    assert(FERMIX_ABI_MAGIC == 0x464D5831u);
    assert(FMX_ABI_VER_MAJOR == 1u);
    assert(FMX_ABI_VER_MINOR == 0u);
    assert(FMX_EXT_MAGIC == 0x45584D46u);
    assert(FMX_EXT_CRITICAL_BIT == 0x80000000u);
    assert(FMX_EXT_ID_SIMD_DISPATCH == 1u);
    assert(FMX_EXT_ID_TRAP_EX == 8u);
    assert(FERMIX_VWT_FLAG_BITWISE_TAKABLE == (1u << 1));
    assert(FMX_ABI_OK == 0);
    assert(FMX_ABI_ERR_UNKNOWN_CRIT == -8);
    assert(sizeof(FmxAbiHeader) == 16U);
    assert(sizeof(FmxPwtHeader) == 64U);
#if defined(UINTPTR_MAX) && UINTPTR_MAX == UINT64_MAX
    assert(sizeof(FmxExtHeader) == 24U);
#elif defined(UINTPTR_MAX) && UINTPTR_MAX == UINT32_MAX
    assert(sizeof(FmxExtHeader) == 20U);
#endif
    return 0;
}
"""

TEST_C23_BOTH = r"""
#include "fermix_abi.h"
#include "fermix_abi_gen.h"

int main(void) {
    FmxAbiHeader ah = { FERMIX_ABI_MAGIC, FERMIX_ABI_MAJOR, FMX_ABI_VER_MINOR, 16u, 0u };
    FmxPwtHeader ph = { ah, 0u, 0u, { 0u, 0u, 0u, 0u }, 0u };
    FmxExtHeader eh = { FMX_EXT_MAGIC, FMX_EXT_ID_SIMD_DISPATCH, sizeof(FmxExtHeader), 0u, NULL };
    return (ph.header.abi_magic == FERMIX_ABI_MAGIC &&
            eh.magic == FMX_EXT_MAGIC &&
            fmx_abi_validate_ext_chain(&eh, 0u) == FMX_ABI_OK) ? 0 : 1;
}
"""

TEST_CPP17 = r"""
#include "fermix_abi_gen.h"
#include <cassert>

static_assert(FERMIX_ABI_MAGIC == 0x464D5831u, "magic");
static_assert(sizeof(FmxPwtHeader) == 64U, "pwt header 64B");

int main() {
    assert(FMX_ABI_INCOMPAT_REQUIRES_SIMD == (1u << 16));
    assert(FMX_ABI_INCOMPAT_REQ_EXT_CHAIN == (1u << 20));
    assert(FMX_TRAP_RANGE_EXP_BASE == 0x8000u);
    assert(FMX_TRAP_RANGE_EXP_END == 0xFFFFu);
    return 0;
}
"""


class TestAbiContractGen(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="fmx_abi_gen_")
        self.scratch_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_check_passes_on_generated_artifacts(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(GEN_SCRIPT), "--check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)

    def test_lean_output_generate_and_check(self) -> None:
        lean_out = self.scratch_dir / "AbiSchema.lean"
        write_proc = subprocess.run(
            [sys.executable, str(GEN_SCRIPT), "--write", "--lean-out", str(lean_out)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(write_proc.returncode, 0, msg=write_proc.stderr + write_proc.stdout)
        self.assertTrue(lean_out.is_file())
        lean_text = lean_out.read_text(encoding="utf-8")
        self.assertIn("namespace FermixFormal.AbiSchema", lean_text)
        self.assertIn("def FERMIX_ABI_MAGIC : UInt32 := 0x464D5831", lean_text)
        self.assertIn("theorem fmx_pwt_header_is_cache_line", lean_text)

        check_proc = subprocess.run(
            [sys.executable, str(GEN_SCRIPT), "--check", "--lean-out", str(lean_out)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(check_proc.returncode, 0, msg=check_proc.stderr + check_proc.stdout)

        # Mutate Lean output -> --check must fail with exit 1
        lean_out.write_text(lean_text.replace("0x464D5831", "0xDEADBEEF"), encoding="utf-8")
        drift_proc = subprocess.run(
            [sys.executable, str(GEN_SCRIPT), "--check", "--lean-out", str(lean_out)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(drift_proc.returncode, 1)

    def test_drift_detection_on_mutated_schema_constant(self) -> None:
        tmp_schema = self.scratch_dir / "fmx_contract.json"
        data = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        data["magic_and_version"][0]["value"] = "0x464D5832"
        tmp_schema.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, str(GEN_SCRIPT), "--check", "--schema", str(tmp_schema)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FERMIX_ABI_MAGIC", proc.stderr)

    def test_drift_detection_on_mutated_header(self) -> None:
        tmp_hdr = self.scratch_dir / "fermix_abi_gen.h"
        tmp_hdr.write_text(
            GEN_HEADER.read_text(encoding="utf-8").replace("0x464D5831u", "0x464D5839u"),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, str(GEN_SCRIPT), "--check", "--header-out", str(tmp_hdr)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Drift detected", proc.stderr)

    def test_drift_detection_on_mutated_docs(self) -> None:
        tmp_docs = self.scratch_dir / "abi_tables.md"
        tmp_docs.write_text(
            DOCS_TABLES.read_text(encoding="utf-8") + "\n<!-- drift -->\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, str(GEN_SCRIPT), "--check", "--docs-out", str(tmp_docs)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Drift detected", proc.stderr)

    def test_compile_c23_and_cpp17_static_asserts(self) -> None:
        cc = _find_tool("CC", "gcc", "clang", "cc")
        cxx = _find_tool("CXX", "g++", "clang++", "c++")
        if not cc or not cxx:
            self.skipTest("C/C++ compiler not available")

        c_src = self.scratch_dir / "test_gen.c"
        c_bin = self.scratch_dir / "test_gen_c"
        c_src.write_text(TEST_C23, encoding="utf-8")
        res = subprocess.run(
            [cc, "-pipe", "-std=c23", "-Wall", "-Wextra", "-Werror",
             f"-I{ROOT / 'runtime'}", str(c_src), "-o", str(c_bin)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        run_c = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(run_c.returncode, 0)

        # Include both fermix_abi.h and fermix_abi_gen.h together
        cb_src = self.scratch_dir / "test_both.c"
        cb_bin = self.scratch_dir / "test_both_c"
        cb_src.write_text(TEST_C23_BOTH, encoding="utf-8")
        res_b = subprocess.run(
            [cc, "-pipe", "-std=c23", "-Wall", "-Wextra", "-Werror",
             f"-I{ROOT / 'runtime'}", str(cb_src), "-o", str(cb_bin)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(res_b.returncode, 0, msg=res_b.stderr)
        run_cb = subprocess.run([str(cb_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(run_cb.returncode, 0)

        # C++17 compile & run
        cpp_src = self.scratch_dir / "test_gen.cpp"
        cpp_bin = self.scratch_dir / "test_gen_cpp"
        cpp_src.write_text(TEST_CPP17, encoding="utf-8")
        res_cpp = subprocess.run(
            [cxx, "-pipe", "-std=c++17", "-Wall", "-Wextra", "-Werror",
             f"-I{ROOT / 'runtime'}", str(cpp_src), "-o", str(cpp_bin)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(res_cpp.returncode, 0, msg=res_cpp.stderr)
        run_cpp = subprocess.run([str(cpp_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(run_cpp.returncode, 0)

    def test_bump_formal_sha_on_temp_manifest(self) -> None:
        tmp_manifest = self.scratch_dir / "manifest.json"
        shutil.copy2(MANIFEST, tmp_manifest)
        original = json.loads(tmp_manifest.read_text(encoding="utf-8"))
        orig_sha = original["pins"]["fermix_formal_sha"]
        new_sha = "a" * 40

        # Skew check matches original
        ok_skew = subprocess.run(
            [sys.executable, str(BUMP_SCRIPT), "--manifest", str(tmp_manifest),
             "--check-skew", "--sha", orig_sha],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(ok_skew.returncode, 0, msg=ok_skew.stderr)

        # Skew check rejects mismatched SHA
        bad_skew = subprocess.run(
            [sys.executable, str(BUMP_SCRIPT), "--manifest", str(tmp_manifest),
             "--check-skew", "--sha", new_sha],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(bad_skew.returncode, 1)

        # Reject invalid SHA
        inv = subprocess.run(
            [sys.executable, str(BUMP_SCRIPT), "--manifest", str(tmp_manifest),
             "--sha", "not-a-sha"],
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(inv.returncode, 0)

        # Atomic update succeeds and preserves other fields
        upd = subprocess.run(
            [sys.executable, str(BUMP_SCRIPT), "--manifest", str(tmp_manifest),
             "--sha", new_sha],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(upd.returncode, 0, msg=upd.stderr)
        updated = json.loads(tmp_manifest.read_text(encoding="utf-8"))
        self.assertEqual(updated["pins"]["fermix_formal_sha"], new_sha)
        self.assertEqual(
            updated["pins"]["org_github_workflow_sha"],
            original["pins"]["org_github_workflow_sha"],
        )
        self.assertEqual(updated["abi_version"], original["abi_version"])


if __name__ == "__main__":
    unittest.main()
