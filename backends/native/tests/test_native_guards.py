#!/usr/bin/env python3
"""Standalone fail-closed regression checks for the pure-Fermix native backends.

Verifies negative guard paths without external runtime dependencies:
CORE_ASSERT, CORE_DROP, capacity overflow, unwritable ELF64 output paths,
and ELF64 direct-emitter buffer overflow fail-closed behavior.
"""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"

MINIMAL_ENV = {
    "PATH": "/nonexistent",
    **{k: v for k, v in os.environ.items() if k in ("HOME", "LANG", "LC_ALL")},
}


def _load_build_module():
    spec = importlib.util.spec_from_file_location("fermix_native_build", NATIVE_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(cmd: list[str], *, input_text: str | None = None, env: dict[str, str] | None = None):
    import subprocess

    return subprocess.run(
        cmd,
        cwd=ROOT,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
        env=env or MINIMAL_ENV,
    )


class TestNativeGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_native_guards_")
        cls.work = Path(cls._tmp.name)
        build = _load_build_module()
        cls.build = build
        cc = build.find_cc()
        cls.cc = cc
        cls.stage1 = build.resolve_stage1(cc=cc, work=cls.work)
        cls.native_bin = build.resolve_native_bin(
            "FERMIX_NATIVE_BIN",
            cls.stage1,
            NATIVE_DIR / "fermix_native.fmx",
            cls.work / "fermix-native",
            cc=cc,
            work=cls.work,
        )
        cls.n1_bin = build.resolve_native_bin(
            "FERMIX_N1_BIN",
            cls.stage1,
            NATIVE_DIR / "fcore_to_x86_64.fmx",
            cls.work / "fcore_to_x86_64",
            cc=cc,
            work=cls.work,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _write_fcore(self, name: str, body: str) -> Path:
        path = self.work / name
        path.write_text(body, encoding="utf-8")
        return path

    def _assert_backend_fails_closed(self, fcore: Path, needle: str) -> None:
        n1 = _run([str(self.n1_bin)], input_text=fcore.read_text(encoding="utf-8"))
        self.assertNotEqual(n1.returncode, 0, "fcore_to_x86_64 must fail closed")
        self.assertIn(needle, n1.stderr)

        out_elf = self.work / (fcore.stem + ".elf")
        native = _run([str(self.native_bin), str(fcore), "-o", str(out_elf)])
        self.assertNotEqual(native.returncode, 0, "fermix-native must fail closed")
        self.assertIn(needle, native.stderr)
        self.assertFalse(out_elf.exists(), "fermix-native must not emit ELF output on failure")

    def test_core_assert_fails_closed(self) -> None:
        fcore = self._write_fcore(
            "assert.fcore2",
            "fn main() {\n  CORE_ASSERT x\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        self._assert_backend_fails_closed(fcore, "CORE_ASSERT")

    def test_core_drop_fails_closed(self) -> None:
        fcore = self._write_fcore(
            "drop.fcore2",
            "fn main() {\n  CORE_DROP[defer] x\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        self._assert_backend_fails_closed(fcore, "CORE_DROP")

    def test_capacity_overflow_fails_closed(self) -> None:
        lines = ["fn main() {"]
        lines.extend(f"  CORE_VALUE id{i}" for i in range(4200))
        lines.append("  CORE_TAGGED_RET[plain] const_i64(0)")
        lines.append("}")
        fcore = self._write_fcore("overflow.fcore2", "\n".join(lines) + "\n")
        self._assert_backend_fails_closed(fcore, "capacity overflow")

    def test_unwritable_output_path_fails_closed(self) -> None:
        fcore = self._write_fcore(
            "minimal.fcore2",
            "fn main() {\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        out_elf = self.work / "missing_dir" / "out.elf"
        proc = _run([str(self.native_bin), str(fcore), "-o", str(out_elf)])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("failed to write ELF64 file", proc.stderr)
        self.assertFalse(out_elf.exists())

    def test_elf64_direct_overflow_fails_closed(self) -> None:
        out_dir = self.work / "elf64_out"
        out_dir.mkdir()
        src = (NATIVE_DIR / "elf64_direct.fmx").read_text(encoding="utf-8")
        src = src.replace("const BUF_INIT_CAP: i64 = 4096;", "const BUF_INIT_CAP: i64 = 64;")
        src = src.replace("const BUF_MAX_CAP: i64 = 16777216;", "const BUF_MAX_CAP: i64 = 128;")
        src = src.replace("/tmp/fermix-verify", str(out_dir))
        src_path = self.work / "elf64_direct_overflow.fmx"
        src_path.write_text(src, encoding="utf-8")
        binary = self.build.emit_and_build(
            self.stage1,
            src_path,
            self.work / "elf64_direct_overflow",
            cc=self.cc,
            work=self.work,
            opt_flag="-O0",
        )
        proc = _run([str(binary)])
        self.assertNotEqual(proc.returncode, 0, "elf64_direct must fail closed on overflow")
        self.assertIn("overflow", proc.stderr.lower())
        self.assertEqual(list(out_dir.iterdir()), [], "no ELF artifact may be written on overflow")

    def test_negative_guard_binaries_do_not_need_path_tools(self) -> None:
        # Re-run a normal guard check with an explicitly empty PATH to prove
        # the host binaries invoke no external assembler/linker/toolchain.
        fcore = self._write_fcore(
            "assert_path.fcore2",
            "fn main() {\n  CORE_ASSERT x\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        proc = _run([str(self.native_bin), str(fcore), "-o", str(self.work / "x.elf")])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("CORE_ASSERT", proc.stderr)

    def _run_elf64_direct_variant(self, name: str, patch_fn) -> tuple[int, str, Path]:
        out_dir = self.work / f"elf64_{name}"
        out_dir.mkdir(exist_ok=True)
        src = (NATIVE_DIR / "elf64_direct.fmx").read_text(encoding="utf-8")
        src = src.replace("/tmp/fermix-verify", str(out_dir))
        src = patch_fn(src)
        src_path = self.work / f"elf64_direct_{name}.fmx"
        src_path.write_text(src, encoding="utf-8")
        binary = self.build.emit_and_build(
            self.stage1,
            src_path,
            self.work / f"elf64_direct_{name}",
            cc=self.cc,
            work=self.work,
            opt_flag="-O0",
        )
        proc = _run([str(binary)])
        return proc.returncode, proc.stderr, out_dir

    def _assert_valid_elf64_header(self, data: bytes, *, expected_phnum: int) -> None:
        import struct

        self.assertGreaterEqual(len(data), 64)
        self.assertEqual(data[:4], b"\x7fELF")
        self.assertEqual(data[4], 2)  # ELFCLASS64
        self.assertEqual(data[5], 1)  # ELFDATA2LSB
        self.assertEqual(data[6], 1)  # EV_CURRENT
        e_type, e_machine, e_version, e_entry, e_phoff, _e_shoff, _e_flags, e_ehsize, e_phentsize, e_phnum = (
            struct.unpack_from("<HHIQQQIHHH", data, 16)
        )
        self.assertEqual(e_type, 2)  # ET_EXEC
        self.assertEqual(e_machine, 62)  # EM_X86_64
        self.assertEqual(e_version, 1)
        self.assertEqual(e_ehsize, 64)
        self.assertEqual(e_phentsize, 56)
        self.assertEqual(e_phnum, expected_phnum)
        self.assertEqual(e_phoff, 64)
        self.assertLessEqual(e_phoff + e_phnum * e_phentsize, len(data))

        text_end = 0
        for idx in range(e_phnum):
            p_type, _p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align = struct.unpack_from(
                "<IIQQQQQQ", data, e_phoff + idx * e_phentsize
            )
            self.assertEqual(p_type, 1)  # PT_LOAD
            self.assertEqual(p_vaddr, p_paddr)
            self.assertLessEqual(p_filesz, p_memsz)
            self.assertLessEqual(p_offset + p_filesz, len(data))
            self.assertGreater(p_align, 0)
            self.assertEqual(p_align & (p_align - 1), 0)
            self.assertEqual(p_offset % p_align, p_vaddr % p_align)
            if idx == 0:
                text_end = p_vaddr + p_filesz
                self.assertGreaterEqual(e_entry, p_vaddr + e_phoff + e_phnum * e_phentsize)
                self.assertLess(e_entry, text_end)

    def test_elf64_direct_valid_output_and_execution(self) -> None:
        rc, stderr, out_dir = self._run_elf64_direct_variant("valid", lambda s: s)
        self.assertEqual(rc, 0, stderr)
        sum_elf = out_dir / "out_sum45"
        arith_elf = out_dir / "out_arith42"
        self.assertTrue(sum_elf.is_file())
        self.assertTrue(arith_elf.is_file())
        self._assert_valid_elf64_header(sum_elf.read_bytes(), expected_phnum=1)
        self._assert_valid_elf64_header(arith_elf.read_bytes(), expected_phnum=1)
        self.assertEqual(_run([str(sum_elf)]).returncode, 45)
        self.assertEqual(_run([str(arith_elf)]).returncode, 42)

    def test_elf64_direct_dynamic_growth_above_4096(self) -> None:
        def _patch(src: str) -> str:
            nop_sled = (
                "    for _pad in 0..5000 {\n"
                "        emit_u8(inout b, 144); // x86_64 NOP (0x90)\n"
                "    }\n"
            )
            # Emit >4096 bytes in build_arith_elf so it grows past the initial 4 KiB
            # page and exercises multiple doubling reallocations from BUF_INIT_CAP=64.
            src = src.replace("const BUF_INIT_CAP: i64 = 4096;", "const BUF_INIT_CAP: i64 = 64;")
            target = "    x64_mov_r64_imm64(inout b, RAX, 10);\n"
            self.assertIn(target, src)
            return src.replace(target, nop_sled + target, 1)

        rc, stderr, out_dir = self._run_elf64_direct_variant("large_buf", _patch)
        self.assertEqual(rc, 0, stderr)
        arith_elf = out_dir / "out_arith42"
        self.assertTrue(arith_elf.is_file())
        data = arith_elf.read_bytes()
        self.assertGreater(len(data), 4096, "emitted ELF64 payload must exceed 4096 bytes")
        self._assert_valid_elf64_header(data, expected_phnum=1)
        self.assertEqual(_run([str(arith_elf)]).returncode, 42)

    def test_elf64_direct_rel8_overflow_fails_closed(self) -> None:
        def _patch(src: str) -> str:
            return src.replace(
                "patch_rel8(inout b, jge_disp, loop_end);",
                "patch_rel8(inout b, jge_disp, loop_end + 130);",
            )

        rc, stderr, out_dir = self._run_elf64_direct_variant("rel8_ovf", _patch)
        self.assertNotEqual(rc, 0, "rel8 displacement overflow must fail closed")
        self.assertIn("overflow", stderr.lower())
        self.assertEqual(list(out_dir.iterdir()), [])

    def test_elf64_direct_rel32_oob_fails_closed(self) -> None:
        def _patch(src: str) -> str:
            return src.replace(
                "patch_rel32(inout b, call_disp, fn_start);",
                "patch_rel32(inout b, call_disp + 1000, fn_start);",
            )

        rc, stderr, out_dir = self._run_elf64_direct_variant("rel32_oob", _patch)
        self.assertNotEqual(rc, 0, "out-of-bounds rel32 patch must fail closed")
        self.assertIn("overflow", stderr.lower())
        self.assertEqual(list(out_dir.iterdir()), [])

    def test_elf64_direct_invalid_phdr_align_fails_closed(self) -> None:
        def _patch(src: str) -> str:
            return src.replace(
                "emit_u64_le(inout b, 4096);       // p_align = 0x1000",
                "emit_u64_le(inout b, 3000);       // invalid non-power-of-two p_align",
            )

        rc, stderr, out_dir = self._run_elf64_direct_variant("bad_align", _patch)
        self.assertNotEqual(rc, 0, "invalid p_align must fail closed")
        self.assertIn("validation", stderr.lower())
        self.assertEqual(list(out_dir.iterdir()), [])

    def test_fermix_native_valid_elf64_layout_and_execution(self) -> None:
        fcore = self._write_fcore(
            "ret42.fcore2",
            "fn main() {\n  CORE_TAGGED_RET[plain] const_i64(42)\n}\n",
        )
        out_elf = self.work / "ret42.elf"
        proc = _run([str(self.native_bin), str(fcore), "-o", str(out_elf)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(out_elf.is_file())
        self._assert_valid_elf64_header(out_elf.read_bytes(), expected_phnum=3)
        self.assertEqual(_run([str(out_elf)]).returncode, 42)

    def test_fermix_native_missing_main_fails_closed(self) -> None:
        fcore = self._write_fcore(
            "no_main.fcore2",
            "fn helper() {\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        out_elf = self.work / "no_main.elf"
        proc = _run([str(self.native_bin), str(fcore), "-o", str(out_elf)])
        self.assertNotEqual(proc.returncode, 0, "unresolved call to main must fail closed")
        self.assertFalse(out_elf.exists(), "no ELF artifact may be written on unresolved call")

    def test_fermix_native_compiled_fn_table_overflow_fails_closed(self) -> None:
        lines = []
        for idx in range(260):
            lines.append(f"fn f{idx}() {{\n  CORE_TAGGED_RET[plain] const_i64(0)\n}}")
        lines.append("fn main() {\n  CORE_TAGGED_RET[plain] const_i64(0)\n}")
        fcore = self._write_fcore("many_fns.fcore2", "\n".join(lines) + "\n")
        out_elf = self.work / "many_fns.elf"
        proc = _run([str(self.native_bin), str(fcore), "-o", str(out_elf)])
        self.assertNotEqual(proc.returncode, 0, "compiled function table overflow must fail closed")
        self.assertIn("capacity overflow", proc.stderr)
        self.assertFalse(out_elf.exists())


if __name__ == "__main__":
    unittest.main()
