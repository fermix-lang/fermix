#!/usr/bin/env python3
"""Tests for Track D4 (#342): elf64_direct.fmx -O0 fast path & multi-section relocs.

Verifies:
  - Multi-section ELF64 headers, 3 PT_LOAD segments (R|X, R, R|W), and 5 section
    headers (NULL, .text, .rodata, .data, .shstrtab).
  - Forward & backward PC-relative relocations (RELOC_PC32, RELOC_REL8) and
    absolute pointer relocation (RELOC_ABS64) patched directly in pure Fermix.
  - Standalone execution of out_sum45 (45), out_arith42 (42), and
    out_o0_multisec56 (56) with empty PATH.
  - Fail-closed rejection of unresolved symbols, duplicate symbols, out-of-range
    rel8/pc32 relocations, cross-section rel8, OOB patch offsets, invalid/missing
    entry symbols, malformed ELF64 headers/alignment, and section buffer overflow.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"
RUNTIME_DIR = ROOT / "runtime"
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STD_C = RUNTIME_DIR / "fermix_std.c"
ELF64_SRC = NATIVE_DIR / "elf64_direct.fmx"

MINIMAL_ENV = {
    "PATH": "/nonexistent",
    **{k: v for k, v in os.environ.items() if k in ("HOME", "LANG", "LC_ALL")},
}


def _find_cc() -> str:
    env_cc = os.environ.get("CC")
    if env_cc:
        return env_cc
    for cand in ("gcc", "clang"):
        if shutil.which(cand):
            return cand
    raise RuntimeError("No C compiler (CC/clang/gcc) found on PATH")


def _compile_c(cc: str, args: list[str]) -> None:
    for std in ("-std=c23", "-std=c2x"):
        extra = ["-Wno-parentheses-equality"] if "clang" in Path(cc).name else []
        cmd = [cc, std, *args, *extra]
        proc = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, check=False)
        if proc.returncode == 0:
            return
        if "c23" in proc.stderr and (
            "unrecognized command-line option" in proc.stderr
            or "invalid argument" in proc.stderr
            or "invalid value" in proc.stderr
        ):
            continue
        raise RuntimeError(
            f"C compiler failed:\n{' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    raise RuntimeError(f"C compiler failed for all C2x/C23 flags: {cc}")


def _resolve_stage1(cc: str, work: Path) -> Path:
    cand = (
        os.environ.get("FERMIX1_BIN")
        or os.environ.get("FERMIX_STAGE1_BIN")
        or os.environ.get("FERMIX1")
        or shutil.which("fermix1")
    )
    if cand and Path(cand).is_file():
        return Path(cand)
    out = work / "fermix1_stage1"
    _compile_c(
        cc,
        [
            "-O2",
            "-fno-asynchronous-unwind-tables",
            "-ffunction-sections",
            "-fdata-sections",
            "-Wall",
            "-Wextra",
            "-Werror",
            str(SEED_C),
            str(STD_C),
            f"-I{RUNTIME_DIR}",
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(out),
        ],
    )
    return out


def _run(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        env=env or MINIMAL_ENV,
    )


class TestElf64O0Reloc(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    stage1: Path
    base_src: str

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_elf64_o0_")
        cls.work = Path(cls._tmp.name)
        cls.cc = _find_cc()
        cls.stage1 = _resolve_stage1(cls.cc, cls.work)
        cls.base_src = ELF64_SRC.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _run_variant(
        self,
        name: str,
        patch_fn: Callable[[str], str],
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        out_dir = self.work / f"out_{name}"
        out_dir.mkdir(exist_ok=True)
        src = self.base_src.replace("/tmp/fermix-verify", str(out_dir))
        patched = patch_fn(src)
        fmx_path = self.work / f"elf64_{name}.fmx"
        c_path = self.work / f"elf64_{name}.c"
        bin_path = self.work / f"elf64_{name}"
        fmx_path.write_text(patched, encoding="utf-8")

        emit_proc = subprocess.run(
            [str(self.stage1), "emit", str(fmx_path), str(c_path)],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        if emit_proc.returncode != 0:
            raise RuntimeError(
                f"stage1 emit failed for {name}:\n{emit_proc.stdout}\n{emit_proc.stderr}"
            )
        _compile_c(
            self.cc,
            [
                "-O0",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(c_path),
                str(STD_C),
                f"-I{RUNTIME_DIR}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ],
        )
        return _run([str(bin_path)]), out_dir

    def _assert_fail_closed(self, name: str, patch_fn: Callable[[str], str]) -> None:
        proc, out_dir = self._run_variant(name, patch_fn)
        self.assertNotEqual(proc.returncode, 0, f"{name} must fail closed")
        self.assertEqual(list(out_dir.iterdir()), [], f"{name} must not emit ELF artifacts")

    def test_o0_multisec_elf64_headers_sections_and_relocs(self) -> None:
        proc, out_dir = self._run_variant("valid", lambda s: s)
        self.assertEqual(proc.returncode, 0, proc.stderr)

        elf_path = out_dir / "out_o0_multisec56"
        self.assertTrue(elf_path.is_file())
        data = elf_path.read_bytes()

        # Elf64_Ehdr
        self.assertEqual(data[:4], b"\x7fELF")
        self.assertEqual(data[4:7], bytes([2, 1, 1]))
        (
            e_type,
            e_machine,
            e_version,
            e_entry,
            e_phoff,
            e_shoff,
            _e_flags,
            e_ehsize,
            e_phentsize,
            e_phnum,
            e_shentsize,
            e_shnum,
            e_shstrndx,
        ) = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)
        self.assertEqual(e_type, 2)
        self.assertEqual(e_machine, 62)
        self.assertEqual(e_version, 1)
        self.assertEqual(e_entry, 0x4000E8)
        self.assertEqual(e_phoff, 64)
        self.assertEqual(e_ehsize, 64)
        self.assertEqual(e_phentsize, 56)
        self.assertEqual(e_phnum, 3)
        self.assertEqual(e_shentsize, 64)
        self.assertEqual(e_shnum, 5)
        self.assertEqual(e_shstrndx, 4)
        self.assertLessEqual(e_shoff + e_shnum * e_shentsize, len(data))

        # PT_LOAD[3]: R|X (.text), R (.rodata), R|W (.data)
        expected_flags = [5, 4, 6]
        expected_vaddrs = [0x400000, 0x401000, 0x402000]
        for idx in range(3):
            p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align = (
                struct.unpack_from("<IIQQQQQQ", data, e_phoff + idx * 56)
            )
            self.assertEqual(p_type, 1)
            self.assertEqual(p_flags, expected_flags[idx])
            self.assertEqual(p_vaddr, expected_vaddrs[idx])
            self.assertEqual(p_paddr, p_vaddr)
            self.assertLessEqual(p_filesz, p_memsz)
            self.assertLessEqual(p_offset + p_filesz, len(data))
            self.assertEqual(p_align, 0x1000)
            self.assertEqual(p_offset % p_align, p_vaddr % p_align)

        # Parse Elf64_Shdr[5] and .shstrtab
        shdrs = [
            struct.unpack_from("<IIQQQQIIQQ", data, e_shoff + i * 64) for i in range(e_shnum)
        ]
        shstr_off = shdrs[e_shstrndx][4]
        shstr_sz = shdrs[e_shstrndx][5]
        shstr = data[shstr_off : shstr_off + shstr_sz]

        def _sec_name(name_off: int) -> str:
            end = shstr.index(b"\x00", name_off)
            return shstr[name_off:end].decode("ascii")

        names = [_sec_name(s[0]) for s in shdrs]
        self.assertEqual(names, ["", ".text", ".rodata", ".data", ".shstrtab"])

        # .text = SHF_ALLOC | SHF_EXECINSTR (6)
        self.assertEqual(shdrs[1][1], 1)
        self.assertEqual(shdrs[1][2], 6)
        self.assertEqual(shdrs[1][3], 0x4000E8)
        # .rodata = SHF_ALLOC (2)
        self.assertEqual(shdrs[2][1], 1)
        self.assertEqual(shdrs[2][2], 2)
        self.assertEqual(shdrs[2][3], 0x401000)
        # .data = SHF_WRITE | SHF_ALLOC (3)
        self.assertEqual(shdrs[3][1], 1)
        self.assertEqual(shdrs[3][2], 3)
        self.assertEqual(shdrs[3][3], 0x402000)

        # Verify patched contents in .rodata and .data (including RELOC_ABS64)
        ro_off = shdrs[2][4]
        data_off = shdrs[3][4]
        ro_base = struct.unpack_from("<Q", data, ro_off)[0]
        ro_step = data[ro_off + 8]
        g_acc = struct.unpack_from("<Q", data, data_off)[0]
        ro_ptr = struct.unpack_from("<Q", data, data_off + 8)[0]
        self.assertEqual(ro_base, 30)
        self.assertEqual(ro_step, 7)
        self.assertEqual(g_acc, 5)
        self.assertEqual(ro_ptr, 0x401000)

        # Verify forward call rel32 at entry (0x4000E8) targets compute (0x4000F7)
        text_off = shdrs[1][4]
        self.assertEqual(data[text_off], 0xE8)
        call_rel32 = struct.unpack_from("<i", data, text_off + 1)[0]
        self.assertEqual(0x4000E8 + 5 + call_rel32, 0x4000F7)

        # Execute all emitted binaries with empty PATH
        self.assertEqual(_run([str(out_dir / "out_sum45")]).returncode, 45)
        self.assertEqual(_run([str(out_dir / "out_arith42")]).returncode, 42)
        self.assertEqual(_run([str(elf_path)]).returncode, 56)

    def test_unresolved_symbol_reloc_fails_closed(self) -> None:
        self._assert_fail_closed(
            "unresolved_sym",
            lambda s: s.replace(
                "reloc_add(inout ctx, RELOC_PC32, SEC_TEXT, call_disp, SYM_COMPUTE, -4);",
                "reloc_add(inout ctx, RELOC_PC32, SEC_TEXT, call_disp, 999, -4);",
            ),
        )

    def test_duplicate_symbol_fails_closed(self) -> None:
        target = "let _d5: i32 = sym_define(inout ctx, SYM_COMPUTE, SEC_TEXT, compute_off);"
        repl = (
            target + "\n    let _dup: i32 = sym_define(inout ctx, SYM_COMPUTE, SEC_TEXT, 0);"
        )
        self._assert_fail_closed("dup_sym", lambda s: s.replace(target, repl))

    def test_rel8_out_of_range_fails_closed(self) -> None:
        self._assert_fail_closed(
            "rel8_range",
            lambda s: s.replace(
                "reloc_add(inout ctx, RELOC_REL8, SEC_TEXT, jge_disp, SYM_LOOP_END, -1);",
                "reloc_add(inout ctx, RELOC_REL8, SEC_TEXT, jge_disp, SYM_LOOP_END, 200);",
            ),
        )

    def test_rel8_cross_section_fails_closed(self) -> None:
        self._assert_fail_closed(
            "rel8_xsec",
            lambda s: s.replace(
                "reloc_add(inout ctx, RELOC_REL8, SEC_TEXT, jge_disp, SYM_LOOP_END, -1);",
                "reloc_add(inout ctx, RELOC_REL8, SEC_TEXT, jge_disp, SYM_RO_BASE, -1);",
            ),
        )

    def test_pc32_out_of_range_fails_closed(self) -> None:
        self._assert_fail_closed(
            "pc32_range",
            lambda s: s.replace(
                "reloc_add(inout ctx, RELOC_PC32, SEC_TEXT, call_disp, SYM_COMPUTE, -4);",
                "reloc_add(inout ctx, RELOC_PC32, SEC_TEXT, call_disp, SYM_COMPUTE, 3000000000);",
            ),
        )

    def test_reloc_oob_patch_offset_fails_closed(self) -> None:
        self._assert_fail_closed(
            "reloc_oob",
            lambda s: s.replace(
                "reloc_add(inout ctx, RELOC_PC32, SEC_TEXT, call_disp, SYM_COMPUTE, -4);",
                "reloc_add(inout ctx, RELOC_PC32, SEC_TEXT, call_disp + 999, SYM_COMPUTE, -4);",
            ),
        )

    def test_missing_entry_symbol_fails_closed(self) -> None:
        self._assert_fail_closed(
            "missing_entry",
            lambda s: s.replace("ctx.entry_sym_id = SYM_START;", "ctx.entry_sym_id = 999;"),
        )

    def test_entry_symbol_wrong_section_fails_closed(self) -> None:
        self._assert_fail_closed(
            "bad_entry_sec",
            lambda s: s.replace("ctx.entry_sym_id = SYM_START;", "ctx.entry_sym_id = SYM_RO_BASE;"),
        )

    def test_malformed_multi_elf64_shnum_fails_closed(self) -> None:
        self._assert_fail_closed(
            "bad_shnum",
            lambda s: s.replace(
                "mimg_u16_le(inout m, MULTI_SHNUM as u16);      // e_shnum = 5",
                "mimg_u16_le(inout m, 99);                      // malformed e_shnum",
            ),
        )

    def test_malformed_multi_elf64_align_fails_closed(self) -> None:
        self._assert_fail_closed(
            "bad_multi_align",
            lambda s: s.replace(
                "mimg_u64_le(inout m, ELF_PAGE_ALIGN);",
                "mimg_u64_le(inout m, 3000);",
                1,
            ),
        )

    def test_section_overflow_fails_closed(self) -> None:
        self._assert_fail_closed(
            "sec_overflow",
            lambda s: s.replace("const SEC_CAP: i64 = 2048;", "const SEC_CAP: i64 = 16;"),
        )


if __name__ == "__main__":
    unittest.main()
