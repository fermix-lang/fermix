#!/usr/bin/env python3
"""Contract tests for P1-5 compile-time structural IR encapsulation (@sealed_fields / @opaque_ir / @sealed)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _find_fermix1() -> str:
    candidates = [
        os.environ.get("FERMIX1_BIN"),
        os.environ.get("FERMIX_STAGE1_BIN"),
        os.environ.get("FERMIX1"),
        shutil.which("fermix1"),
        str(Path.home() / "tools" / "bin" / "fermix1"),
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    raise RuntimeError("No fermix1 binary found; set FERMIX1=/path/to/fermix1")


def _run_fermix1(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    compiler = _find_fermix1()
    return subprocess.run(
        [compiler, *args],
        cwd=str(cwd),
        text=True,
        capture_output=True,
        check=False,
    )


def _write_fixture(root: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root / "main.fmx"


OWNER_MOD = """\
@sealed_fields
pub struct FakeFc2Body {
    pub nodes: i64,
}

@sealed_fields
pub struct FakeFcoreV2Module {
    pub nodes: i64,
    pub body: FakeFc2Body,
}

pub struct PartialIr {
    @sealed
    pub types: i64,
    pub version: i64,
}

pub fn make_fake_v2(n: i64) -> FakeFcoreV2Module {
    return FakeFcoreV2Module.{
        nodes: n,
        body: FakeFc2Body.{ nodes: n + 1 },
    };
}

pub fn make_partial(t: i64, v: i64) -> PartialIr {
    return PartialIr.{ types: t, version: v };
}

pub fn view_nodes(m: FakeFcoreV2Module) -> i64 {
    return m.nodes;
}

pub fn view_body_nodes(m: FakeFcoreV2Module) -> i64 {
    return m.body.nodes;
}

pub fn view_partial_types(p: PartialIr) -> i64 {
    return p.types;
}
"""


class TestIrOpaqueEncapsulation(unittest.TestCase):
    def test_renamed_param_sealed_field_read_rejected_check_and_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entry = _write_fixture(
                root,
                {
                    "ir_owner.fmx": OWNER_MOD,
                    "main.fmx": (
                        'import "ir_owner.fmx";\n'
                        "\n"
                        "fn bypass(x: FakeFcoreV2Module) -> i64 {\n"
                        "    return x.nodes;\n"
                        "}\n"
                        "\n"
                        "fn main() -> i64 {\n"
                        "    let a = make_fake_v2(42);\n"
                        "    return bypass(a);\n"
                        "}\n"
                    ),
                },
            )
            chk = _run_fermix1(["check", str(entry)], root)
            self.assertNotEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            self.assertIn("E2040", chk.stdout + chk.stderr)
            self.assertIn("nodes", chk.stdout + chk.stderr)
            self.assertIn("FakeFcoreV2Module", chk.stdout + chk.stderr)

            bld = _run_fermix1(["build", str(entry), "-o", str(root / "out")], root)
            self.assertNotEqual(bld.returncode, 0, bld.stdout + bld.stderr)
            self.assertIn("E2040", bld.stdout + bld.stderr)

    def test_aliased_local_sealed_field_read_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entry = _write_fixture(
                root,
                {
                    "ir_owner.fmx": OWNER_MOD,
                    "main.fmx": (
                        'import "ir_owner.fmx";\n'
                        "\n"
                        "fn main() -> i64 {\n"
                        "    let a = make_fake_v2(7);\n"
                        "    let y = a;\n"
                        "    return y.nodes;\n"
                        "}\n"
                    ),
                },
            )
            chk = _run_fermix1(["check", str(entry)], root)
            self.assertNotEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            self.assertIn("E2040", chk.stdout + chk.stderr)
            self.assertIn("nodes", chk.stdout + chk.stderr)

    def test_chained_sealed_body_field_read_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entry = _write_fixture(
                root,
                {
                    "ir_owner.fmx": OWNER_MOD,
                    "main.fmx": (
                        'import "ir_owner.fmx";\n'
                        "\n"
                        "fn read_body(x: FakeFcoreV2Module) -> i64 {\n"
                        "    return x.body.nodes;\n"
                        "}\n"
                        "\n"
                        "fn main() -> i64 {\n"
                        "    let a = make_fake_v2(10);\n"
                        "    return read_body(a);\n"
                        "}\n"
                    ),
                },
            )
            chk = _run_fermix1(["check", str(entry)], root)
            self.assertNotEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            self.assertIn("E2040", chk.stdout + chk.stderr)

    def test_per_field_sealed_rejects_sealed_and_allows_public(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_entry = _write_fixture(
                root,
                {
                    "ir_owner.fmx": OWNER_MOD,
                    "main.fmx": (
                        'import "ir_owner.fmx";\n'
                        "\n"
                        "fn read_types(p: PartialIr) -> i64 {\n"
                        "    return p.types;\n"
                        "}\n"
                        "\n"
                        "fn main() -> i64 {\n"
                        "    let p = make_partial(3, 1);\n"
                        "    return read_types(p);\n"
                        "}\n"
                    ),
                },
            )
            chk_bad = _run_fermix1(["check", str(bad_entry)], root)
            self.assertNotEqual(chk_bad.returncode, 0, chk_bad.stdout + chk_bad.stderr)
            self.assertIn("E2040", chk_bad.stdout + chk_bad.stderr)
            self.assertIn("types", chk_bad.stdout + chk_bad.stderr)
            self.assertIn("PartialIr", chk_bad.stdout + chk_bad.stderr)

            good_entry = _write_fixture(
                root,
                {
                    "ir_owner.fmx": OWNER_MOD,
                    "main.fmx": (
                        'import "ir_owner.fmx";\n'
                        "\n"
                        "fn read_version(p: PartialIr) -> i64 {\n"
                        "    return p.version;\n"
                        "}\n"
                        "\n"
                        "fn main() -> i64 {\n"
                        "    let p = make_partial(3, 1);\n"
                        "    return read_version(p) + view_partial_types(p);\n"
                        "}\n"
                    ),
                },
            )
            chk_good = _run_fermix1(["check", str(good_entry)], root)
            self.assertEqual(chk_good.returncode, 0, chk_good.stdout + chk_good.stderr)

    def test_public_view_api_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entry = _write_fixture(
                root,
                {
                    "ir_owner.fmx": OWNER_MOD,
                    "main.fmx": (
                        'import "ir_owner.fmx";\n'
                        "\n"
                        "fn main() -> i64 {\n"
                        "    let x = make_fake_v2(42);\n"
                        "    return view_nodes(x) + view_body_nodes(x);\n"
                        "}\n"
                    ),
                },
            )
            chk = _run_fermix1(["check", str(entry)], root)
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)


if __name__ == "__main__":
    unittest.main()
