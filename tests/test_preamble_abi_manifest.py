#!/usr/bin/env python3
"""Offline and Stage-1 regression tests for `fermix emit-preamble-abi` (#484).

Validates the deterministic `FMX_PREAMBLE_ABI` v1 JSON manifest contract consumed
by `fermix-formal`'s `SourceCrossCheck.lean` (`fermix-formal#97` / `#104`):
- Exact JSON schema, field types, canonical tokenization, and FNV-1a-32 checksum.
- Single-source-of-truth parity with the `#define` macros emitted by
  `bootstrap/stage1/src/emit_expr_types.fmx` (drift detection across hosted,
  freestanding, and volatile MMIO C23 output).
- Determinism across stdout, `-o`, `--out`, and `--out=`, plus forbidden-name
  exclusion and invalid CLI argument exit codes.
"""

from __future__ import annotations

import ast
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any

try:
    from tests._stage1_harness import MANIFEST_PATH, REPO_ROOT, Stage1TestCase, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import MANIFEST_PATH, REPO_ROOT, Stage1TestCase, run_cmd

EMIT_EXPR_TYPES = REPO_ROOT / "bootstrap" / "stage1" / "src" / "emit_expr_types.fmx"
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"

PREAMBLE_ABI_SCHEMA = "FMX_PREAMBLE_ABI"
PREAMBLE_ABI_VERSION = 1
FNV1A_32_OFFSET = 0x811C9DC5
FNV1A_32_PRIME = 0x01000193
U32_MASK = 0xFFFFFFFF

# Expected checksums matching `fermix-formal` (`fermix-formal#104`):
# - 8-entry full manifest: `SourceCrossCheck.fermix62fd733PreambleManifest`
# - 3-entry freestanding snapshot: `tools/seam1_and_preamble.py:build_fermix_62fd733_reference_manifest()`
EXPECTED_FULL_CHECKSUM = "5f0884ac"
EXPECTED_REF3_CHECKSUM = "c5a9db7f"

FORBIDDEN_DEFINE_NAMES: frozenset[str] = frozenset(
    {
        "fmx_idx_check",
        "fermix_trap",
        "fermix_trap_code",
        "abort",
        "__builtin_trap",
        "exit",
        "_Exit",
    }
)

FORBIDDEN_DEFINE_RHS_IDENTS: frozenset[str] = frozenset(
    {
        "fmx_idx_check",
        "fermix_trap",
        "fermix_trap_code",
        "abort",
        "__builtin_trap",
        "FMX_TRAP",
        "FMX_TRAP_MSG",
        "asm",
        "__asm",
        "__asm__",
        "goto",
    }
)

SSOT_MACRO_FUNCTIONS: tuple[str, ...] = (
    "preamble_macro_link_name",
    "preamble_macro_trap_freestanding",
    "preamble_macro_trap_hosted",
    "preamble_macro_trap_msg_freestanding",
    "preamble_macro_trap_msg_hosted",
    "preamble_macro_unreachable_fallback",
    "preamble_macro_mmio_barrier",
    "preamble_macro_define_volatile_rw",
)

Token = tuple[str, ...]


def fnv1a_32_hex(data: bytes) -> str:
    h = FNV1A_32_OFFSET
    for b in data:
        h = (h ^ b) & U32_MASK
        h = (h * FNV1A_32_PRIME) & U32_MASK
    return f"{h:08x}"


def lex_c_source(src: str) -> list[Token]:
    """Mirror `FermixFormal.SourceCrossCheck.lexSource` token-for-token."""
    toks: list[Token] = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != "\n":
                i += 1
        elif c == "/" and i + 1 < n and src[i + 1] == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                i += 1
            i += 2
        elif c in ('"', "'"):
            quote = c
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                elif src[i] == quote:
                    i += 1
                    break
                else:
                    i += 1
            toks.append(("strLit",) if quote == '"' else ("charLit",))
        elif c == "\\" and i + 1 < n and src[i + 1] == "\n":
            i += 2
        elif c == "\\" and i + 2 < n and src[i + 1] == "\r" and src[i + 2] == "\n":
            i += 3
        elif c == "\n":
            toks.append(("newline",))
            i += 1
        elif c in " \t\r":
            i += 1
        elif c.isalpha() or c == "_":
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            toks.append(("ident", src[i:j]))
            i = j
        elif c.isdigit():
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            toks.append(("num", src[i:j]))
            i = j
        else:
            toks.append(("sym", c))
            i += 1
    return toks


def extract_c_defines(c_src: str) -> list[tuple[str, tuple[Token, ...]]]:
    """Mirror `FermixFormal.SourceCrossCheck.extractCDefines`."""
    toks = lex_c_source(c_src)
    lines: list[list[Token]] = []
    cur: list[Token] = []
    for tok in toks:
        if tok == ("newline",):
            lines.append(cur)
            cur = []
        else:
            cur.append(tok)
    lines.append(cur)
    defines: list[tuple[str, tuple[Token, ...]]] = []
    for line in lines:
        if (
            len(line) >= 3
            and line[0] == ("sym", "#")
            and line[1] == ("ident", "define")
            and len(line[2]) == 2
            and line[2][0] == "ident"
        ):
            defines.append((line[2][1], tuple(line[3:])))
    return defines


def serialize_manifest(
    version: int, compiler_abi: str, macros: list[tuple[str, tuple[Token, ...]]]
) -> bytes:
    """Mirror `FermixFormal.SourceCrossCheck.serializePreambleManifest`."""
    parts = [f"FMX_PREAMBLE_ABI\nv={version}\nabi={compiler_abi}\n"]
    for name, rhs in macros:
        parts.append(f"M:{name}\n")
        for tok in rhs:
            if len(tok) == 2 and tok[0] == "ident":
                parts.append(f"I:{tok[1]}\n")
            elif len(tok) == 2 and tok[0] == "num":
                parts.append(f"N:{tok[1]}\n")
            elif len(tok) == 2 and tok[0] == "sym" and len(tok[1]) == 1:
                parts.append(f"S:{tok[1]}\n")
            elif tok == ("strLit",):
                parts.append("Q\n")
            elif tok == ("charLit",):
                parts.append("C\n")
            elif tok == ("newline",):
                parts.append("L\n")
            else:
                raise ValueError(f"Unsupported token: {tok!r}")
        parts.append("E\n")
    return "".join(parts).encode("utf-8")


def extract_ssot_macros_from_stage1() -> list[tuple[str, tuple[Token, ...]]]:
    text = EMIT_EXPR_TYPES.read_text(encoding="utf-8")
    extracted: list[tuple[str, tuple[Token, ...]]] = []
    for fn_name in SSOT_MACRO_FUNCTIONS:
        pat = re.compile(
            rf"fn\s+{re.escape(fn_name)}\(\)\s*->\s*str\s*\{{\s*return\s+(\"(?:\\.|[^\"\\])*\");\s*\}}",
            re.DOTALL,
        )
        match = pat.search(text)
        if match is None:
            raise AssertionError(f"Missing SSOT macro helper {fn_name}() in {EMIT_EXPR_TYPES}")
        c_def = ast.literal_eval(match.group(1))
        defs = extract_c_defines(c_def)
        if len(defs) != 1:
            raise AssertionError(f"{fn_name}() must return exactly one #define, got {defs!r}")
        extracted.append(defs[0])
    return extracted


def validate_manifest_json(raw: str, expected_abi: str) -> list[tuple[str, tuple[Token, ...]]]:
    data: Any = json.loads(raw)
    if not isinstance(data, dict):
        raise TypeError("Manifest root must be a JSON object")
    expected_keys = {"schema", "version", "compilerAbi", "checksum", "macros"}
    if set(data.keys()) != expected_keys:
        raise AssertionError(
            f"Unexpected manifest keys: {sorted(data.keys())} != {sorted(expected_keys)}"
        )
    if data["schema"] != PREAMBLE_ABI_SCHEMA:
        raise AssertionError(f"Bad schema: {data['schema']!r}")
    if type(data["version"]) is not int or data["version"] != PREAMBLE_ABI_VERSION:
        raise AssertionError(f"Bad version: {data['version']!r}")
    if data["compilerAbi"] != expected_abi:
        raise AssertionError(f"Bad compilerAbi: {data['compilerAbi']!r} != {expected_abi!r}")
    checksum = data["checksum"]
    if not isinstance(checksum, str) or re.fullmatch(r"[0-9a-f]{8}", checksum) is None:
        raise AssertionError(f"Checksum must be 8 lowercase hex chars, got {checksum!r}")
    raw_macros = data["macros"]
    if not isinstance(raw_macros, list) or not raw_macros:
        raise AssertionError("macros must be a non-empty list")

    macros: list[tuple[str, tuple[Token, ...]]] = []
    for item in raw_macros:
        if not isinstance(item, dict) or set(item.keys()) != {"name", "rhs"}:
            raise AssertionError(f"Invalid macro entry: {item!r}")
        name = item["name"]
        rhs_list = item["rhs"]
        if not isinstance(name, str) or not name or "\n" in name or "\r" in name:
            raise AssertionError(f"Invalid macro name: {name!r}")
        if name in FORBIDDEN_DEFINE_NAMES:
            raise AssertionError(f"Forbidden macro name in manifest: {name!r}")
        if not isinstance(rhs_list, list) or not rhs_list:
            raise AssertionError(f"Macro {name!r} must have non-empty rhs")
        parsed_rhs: list[Token] = []
        for raw_tok in rhs_list:
            if not isinstance(raw_tok, list) or len(raw_tok) not in (1, 2):
                raise AssertionError(f"Invalid token {raw_tok!r} in macro {name!r}")
            if not all(isinstance(x, str) for x in raw_tok):
                raise AssertionError(f"Non-string token element {raw_tok!r} in macro {name!r}")
            tok = tuple(raw_tok)
            if len(tok) == 2 and tok[0] == "sym" and len(tok[1]) != 1:
                raise AssertionError(f"sym token must be 1 char, got {tok!r}")
            parsed_rhs.append(tok)
        macros.append((name, tuple(parsed_rhs)))

    computed = fnv1a_32_hex(serialize_manifest(data["version"], data["compilerAbi"], macros))
    if checksum != computed:
        raise AssertionError(f"Checksum mismatch: declared={checksum!r}, computed={computed!r}")
    return macros


class TestPreambleAbiManifestStatic(unittest.TestCase):
    """Offline static drift checks that require no C compiler."""

    def test_ssot_helpers_match_formal_reference_checksums(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        abi = str(manifest["abi_version"])
        macros = extract_ssot_macros_from_stage1()
        self.assertEqual(len(macros), 8)
        for name, rhs in macros:
            self.assertNotIn(name, FORBIDDEN_DEFINE_NAMES)
            self.assertTrue(rhs)

        full_csum = fnv1a_32_hex(serialize_manifest(PREAMBLE_ABI_VERSION, abi, macros))
        self.assertEqual(full_csum, EXPECTED_FULL_CHECKSUM)

        ref3 = [macros[0], macros[1], macros[3]]
        self.assertEqual([n for n, _ in ref3], ["FMX_LINK_NAME", "FMX_TRAP", "FMX_TRAP_MSG"])
        ref3_csum = fnv1a_32_hex(serialize_manifest(PREAMBLE_ABI_VERSION, abi, ref3))
        self.assertEqual(ref3_csum, EXPECTED_REF3_CHECKSUM)

    def test_emit_portable_macros_reuses_ssot_helpers(self) -> None:
        text = EMIT_EXPR_TYPES.read_text(encoding="utf-8")
        for fn_name in SSOT_MACRO_FUNCTIONS:
            self.assertGreaterEqual(
                text.count(f"{fn_name}()"),
                3,
                f"{fn_name}() should be defined, dispatched, and called by C emitter",
            )


class TestPreambleAbiManifestRuntime(Stage1TestCase):
    """Runtime tests executing `fermix emit-preamble-abi` against Stage-1."""

    work_prefix = "fmx_preamble_abi_"
    need_stage1 = True

    @classmethod
    def setUpClass(cls) -> None:
        env_bin = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
        if not env_bin:
            if SEED_C.is_file() and "emit-preamble-abi" not in SEED_C.read_text(
                encoding="utf-8", errors="ignore"
            ):
                raise unittest.SkipTest(
                    "Pre-refresh bootstrap/seed/fermix1.c does not yet include emit-preamble-abi; "
                    "pass FERMIX_STAGE1_BIN pointing to a Stage-1 build from src/"
                )
            super().setUpClass()
            return
        bin_path = Path(env_bin)
        if not bin_path.is_file():
            raise RuntimeError(f"Configured Stage-1 compiler binary does not exist: {bin_path}")
        cls.work_dir = tempfile.TemporaryDirectory(prefix=cls.work_prefix)
        cls.work = Path(cls.work_dir.name)
        cls.fermix1 = bin_path
        cls.stage1 = bin_path

    def test_manifest_schema_checksum_and_determinism(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        abi = str(manifest["abi_version"])

        p1 = run_cmd([str(self.stage1), "emit-preamble-abi"])
        self.assertEqual(p1.returncode, 0, p1.stderr)
        p2 = run_cmd([str(self.stage1), "emit-preamble-abi"])
        self.assertEqual(p2.returncode, 0, p2.stderr)
        self.assertEqual(p1.stdout, p2.stdout)

        out_dash_o = self.work / "m_o.json"
        out_flag = self.work / "m_out.json"
        out_eq = self.work / "m_eq.json"
        for label, args, path in (
            ("-o", ["-o", str(out_dash_o)], out_dash_o),
            ("--out", ["--out", str(out_flag)], out_flag),
            ("--out=", [f"--out={out_eq}"], out_eq),
        ):
            with self.subTest(flag=label):
                proc = run_cmd([str(self.stage1), "emit-preamble-abi", *args])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(path.read_text(encoding="utf-8"), p1.stdout)

        macros = validate_manifest_json(p1.stdout, abi)
        data = json.loads(p1.stdout)
        self.assertEqual(data["checksum"], EXPECTED_FULL_CHECKSUM)
        self.assertEqual(macros, extract_ssot_macros_from_stage1())

    def test_manifest_covers_all_sensitive_emitted_c_defines(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        abi = str(manifest["abi_version"])
        proc = run_cmd([str(self.stage1), "emit-preamble-abi"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        authorized = set(validate_manifest_json(proc.stdout, abi))

        fmx_plain = self.write_file("plain.fmx", "module plain;\nfn main() -> i32 { return 0; }\n")
        fmx_link_trap = self.write_file(
            "link_trap.fmx",
            "module link_trap;\n"
            '@link_name("fmx_manifest_sym")\n'
            "pub fn tagged_idx(in xs: [i64], i: i64) -> i64 {\n"
            "    @assert(i >= 0);\n"
            "    return xs[i];\n"
            "}\n"
            "fn main() -> i32 { return 0; }\n",
        )
        fmx_vol = self.write_file(
            "vol.fmx",
            "module vol;\n"
            "fn mmio(addr: usize) -> u32 using (Mem) {\n"
            "    raw(Mem) {\n"
            "        return @volatile_read.[u32](addr);\n"
            "    }\n"
            "}\n"
            "fn main() -> i32 { return 0; }\n",
        )
        # Tier-2 exact dead-prelude pruning (#526): a trivial module emits zero sensitive macros.
        plain_c = self.work / "plain_pruned.c"
        em_plain = run_cmd([str(self.stage1), "emit", str(fmx_plain), str(plain_c)])
        self.assertEqual(em_plain.returncode, 0, em_plain.stdout + em_plain.stderr)
        plain_defs = extract_c_defines(plain_c.read_text(encoding="utf-8"))
        for name, rhs in plain_defs:
            has_sensitive = any(
                len(t) == 2 and t[0] == "ident" and t[1] in FORBIDDEN_DEFINE_RHS_IDENTS
                for t in rhs
            )
            self.assertFalse(has_sensitive, f"plain.fmx leaked unused sensitive #define {name}")

        cases = (
            ("hosted_c23", ["emit", str(fmx_link_trap), str(self.work / "lt_hosted.c")]),
            ("hosted_c99", ["emit", "--c-std=c99", str(fmx_link_trap), str(self.work / "lt_c99.c")]),
            (
                "freestanding",
                ["emit", "--freestanding", str(fmx_link_trap), str(self.work / "lt_free.c")],
            ),
            (
                "freestanding_volatile",
                ["emit", "--freestanding", str(fmx_vol), str(self.work / "vol_free.c")],
            ),
        )
        saw_link_name = False
        saw_trap_free = False
        saw_trap_hosted = False
        saw_trap_msg_free = False
        saw_trap_msg_hosted = False
        saw_mmio = False
        saw_vol_rw = False
        for label, args in cases:
            with self.subTest(emit_mode=label):
                out_c = Path(args[-1])
                em = run_cmd([str(self.stage1), *args])
                self.assertEqual(em.returncode, 0, em.stdout + em.stderr)
                defines = extract_c_defines(out_c.read_text(encoding="utf-8"))
                self.assertTrue(defines)
                for name, rhs in defines:
                    self.assertNotIn(name, FORBIDDEN_DEFINE_NAMES)
                    has_sensitive = any(
                        len(t) == 2 and t[0] == "ident" and t[1] in FORBIDDEN_DEFINE_RHS_IDENTS
                        for t in rhs
                    )
                    if has_sensitive:
                        self.assertIn(
                            (name, rhs),
                            authorized,
                            f"[{label}] Unmanifested sensitive #define {name}: {rhs!r}",
                        )
                        if name == "FMX_LINK_NAME":
                            saw_link_name = True
                        elif name == "FMX_TRAP" and label == "freestanding":
                            saw_trap_free = True
                        elif name == "FMX_TRAP" and label == "hosted_c23":
                            saw_trap_hosted = True
                        elif name == "FMX_TRAP_MSG" and label == "freestanding":
                            saw_trap_msg_free = True
                        elif name == "FMX_TRAP_MSG" and label == "hosted_c23":
                            saw_trap_msg_hosted = True
                        elif name == "FMX_MMIO_BARRIER":
                            saw_mmio = True
                        elif name == "FMX_DEFINE_VOLATILE_RW":
                            saw_vol_rw = True

        self.assertTrue(saw_link_name)
        self.assertTrue(saw_trap_free)
        self.assertTrue(saw_trap_hosted)
        self.assertTrue(saw_trap_msg_free)
        self.assertTrue(saw_trap_msg_hosted)
        self.assertTrue(saw_mmio)
        self.assertTrue(saw_vol_rw)

    def test_capabilities_and_cli_error_codes(self) -> None:
        caps_proc = run_cmd([str(self.stage1), "capabilities"])
        self.assertEqual(caps_proc.returncode, 0, caps_proc.stderr)
        caps = json.loads(caps_proc.stdout)
        self.assertIn("emit-preamble-abi", caps["commands"])
        self.assertIn("emit_preamble_abi", caps["features"])

        help_proc = run_cmd([str(self.stage1), "emit-preamble-abi", "--help"])
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        self.assertIn("Usage: fermix emit-preamble-abi", help_proc.stdout)

        for bad_args in (
            ["emit-preamble-abi", "--bogus"],
            ["emit-preamble-abi", "--out"],
            ["emit-preamble-abi", "-o"],
            ["emit-preamble-abi", "--out="],
            ["emit-preamble-abi", "unexpected.json"],
        ):
            with self.subTest(args=bad_args):
                proc = run_cmd([str(self.stage1), *bad_args])
                self.assertEqual(proc.returncode, 2, f"{bad_args} returned rc={proc.returncode}")


if __name__ == "__main__":
    unittest.main()
