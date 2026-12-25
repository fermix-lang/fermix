"""Offline F-Core and translation-validation witness schema contract tests.

Builds the pure-Fermix Stage-1 compiler from `bootstrap/seed/fermix1.c` and
validates `fermix emit-core` plus every `fermix emit-tv --mode=*` output
(v1/v2/v3) for schema shape, field types, non-empty invariants, determinism,
and negative malformed-payload rejection.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
FIXTURE_REL = "tests/stress/19_flatten_zero_overhead.fmx"
FIXTURE = REPO_ROOT / FIXTURE_REL

TV_MODES: tuple[tuple[str, str, str], ...] = (
    ("defer", "fmx-tv-v1", ""),
    ("drop", "fmx-tv-v2", "drop"),
    ("bce", "fmx-tv-v2", "bce"),
    ("cursor-bce", "fmx-tv-v2", "cursor-bce"),
    ("cfg", "fmx-tv-v3", "cfg"),
    ("core-ir", "fmx-tv-v3", "core-ir"),
    ("c23-refinement", "fmx-tv-v3", "c23-refinement"),
    ("flatten-audit", "fmx-tv-v3", "flatten-audit"),
)

V2_DROP_SURFACE = frozenset({"nop", "varDecl", "sinkMove", "overwrite", "seq", "branch"})
V2_DROP_CORE = frozenset({"nop", "flagSet", "flagClear", "ifFlagDrop", "seq", "branch"})
V2_BCE_SURFACE = frozenset({"nop", "checkedIdx", "guardedLoop", "seq"})
V2_BCE_CORE = frozenset(
    {"nop", "checkedIdx", "uncheckedIdx", "guardedUncheckedLoop", "uncheckedLoop", "seq"}
)
V2_CURSOR_OPS = frozenset({"idx", "load_u16_le", "load_u32_le", "load_u64_le", "copy_8", "copy_16"})
V3_CFG_TERMINATORS = frozenset(
    {"jump", "branch", "switch", "return", "break", "continue", "unreachable"}
)
V3_CORE_PASSES = frozenset({"match_enum", "try_catch", "closure_env", "monomorph", "anf_seq"})
V3_C23_ALIGNS = frozenset({1, 2, 4, 8, 16})
V3_C23_OPS = frozenset({"arith_wrapv", "memcpy_fixed", "bounds_access", "stack_read"})
V3_C23_COUNTERS = (
    "rawUnalignedDerefCount",
    "signedOverflowUbCount",
    "uninitReadCount",
    "danglingEscapeCount",
)
V3_ESCAPES = frozenset({"NoEscape", "ArgEscape", "GlobalEscape"})


def _find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found (set CC or install gcc/clang)")


def _build_stage1(work: Path) -> Path:
    cc = _find_cc()
    exe = ".exe" if os.name == "nt" else ""
    out = work / f"fermix1{exe}"
    common = [
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        str(SEED_C),
        str(RUNTIME_C),
        f"-I{RUNTIME_DIR}",
        *([] if os.name == "nt" else ["-pthread"]),
        "-o",
        str(out),
    ]
    last_err = ""
    for std in ("c23", "c2x"):
        proc = subprocess.run(
            [cc, f"-std={std}", *common],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and out.is_file():
            return out
        last_err = (proc.stderr or proc.stdout).strip()
    raise RuntimeError(f"Failed to build Stage-1 seed with {cc}: {last_err[:500]}")


def _run(stage1: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(stage1), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _as_dict(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{label} must be an object")
    return value


def _as_list(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{label} must be a list")
    return value


def _as_str(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    if not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _as_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{label} must be a boolean")
    return value


def _as_int(value: Any, label: str, *, minimum: int | None = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"{label} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label} must be >= {minimum}")
    return value


def _collect_ops(node: Any, out: set[str]) -> None:
    if isinstance(node, dict):
        if "op" in node:
            op = node["op"]
            if not isinstance(op, str) or not op:
                raise ValueError(f"IR node op must be a non-empty string, got {op!r}")
            out.add(op)
        for val in node.values():
            _collect_ops(val, out)
    elif isinstance(node, list):
        for item in node:
            _collect_ops(item, out)


def _validate_v1(witness: dict[str, Any]) -> None:
    _as_str(witness.get("name"), "v1.name")
    surface = _as_dict(witness.get("surface"), "v1.surface")
    lowered = _as_dict(witness.get("lowered"), "v1.lowered")
    for label, node in (("v1.surface", surface), ("v1.lowered", lowered)):
        if "op" not in node:
            raise ValueError(f"{label} root node missing `op`")
        ops: set[str] = set()
        _collect_ops(node, ops)
        if not ops:
            raise ValueError(f"{label} has no operations")


def _validate_v2(witness: dict[str, Any]) -> None:
    kind = _as_str(witness.get("kind"), "v2.kind")
    _as_str(witness.get("name"), "v2.name")
    if kind == "cursor-bce":
        guard = _as_dict(witness.get("guard"), "v2.cursor.guard")
        pos = _as_int(guard.get("pos"), "v2.cursor.guard.pos", minimum=0)
        margin = _as_int(guard.get("margin"), "v2.cursor.guard.margin", minimum=0)
        length = _as_int(guard.get("len"), "v2.cursor.guard.len", minimum=0)
        if pos + margin > length:
            raise ValueError("v2 cursor guard invariant pos + margin <= len violated")
        accesses = _as_list(witness.get("accesses"), "v2.cursor.accesses")
        for idx, raw in enumerate(accesses):
            acc = _as_dict(raw, f"v2.cursor.accesses[{idx}]")
            op = acc.get("op")
            if op not in V2_CURSOR_OPS:
                raise ValueError(f"v2 cursor invalid access op: {op!r}")
            off = _as_int(acc.get("offset"), f"v2.cursor.accesses[{idx}].offset", minimum=0)
            width = _as_int(acc.get("width"), f"v2.cursor.accesses[{idx}].width", minimum=1)
            elided = _as_bool(acc.get("elided"), f"v2.cursor.accesses[{idx}].elided")
            if elided and off + width > margin:
                raise ValueError("v2 cursor unsound elision beyond guard margin")
        return

    if kind not in ("drop", "bce"):
        raise ValueError(f"v2 unsupported kind: {kind!r}")
    surface = _as_dict(witness.get("surface"), "v2.surface")
    lowered = _as_dict(witness.get("lowered"), "v2.lowered")
    surf_ops: set[str] = set()
    core_ops: set[str] = set()
    _collect_ops(surface, surf_ops)
    _collect_ops(lowered, core_ops)
    if not surf_ops or not core_ops:
        raise ValueError("v2 surface/lowered ops must be non-empty")
    if kind == "drop":
        bad_surf = surf_ops - V2_DROP_SURFACE
        bad_core = core_ops - V2_DROP_CORE
    else:
        bad_surf = surf_ops - V2_BCE_SURFACE
        bad_core = core_ops - V2_BCE_CORE
    if bad_surf or bad_core:
        raise ValueError(f"v2 {kind} invalid ops: {sorted(bad_surf)} / {sorted(bad_core)}")


def _validate_v3_cfg_fn(fn: dict[str, Any], fname: str) -> None:
    if fn.get("entry") != 0:
        raise ValueError(f"v3 cfg {fname}: entry must be 0")
    symbols = _as_list(fn.get("symbols"), f"v3.cfg.{fname}.symbols")
    for idx, raw in enumerate(symbols):
        sym = _as_dict(raw, f"v3.cfg.{fname}.symbols[{idx}]")
        if sym.get("id") != idx:
            raise ValueError(f"v3 cfg {fname}: symbol id mismatch at {idx}")
        _as_str(sym.get("name"), f"v3.cfg.{fname}.symbols[{idx}].name")
        _as_bool(sym.get("isDrop"), f"v3.cfg.{fname}.symbols[{idx}].isDrop")
        _as_bool(sym.get("isUninitBuf"), f"v3.cfg.{fname}.symbols[{idx}].isUninitBuf")
        _as_int(sym.get("bufLen"), f"v3.cfg.{fname}.symbols[{idx}].bufLen", minimum=0)

    blocks = _as_list(fn.get("blocks"), f"v3.cfg.{fname}.blocks")
    if not blocks:
        raise ValueError(f"v3 cfg {fname}: blocks must be non-empty")
    for idx, raw in enumerate(blocks):
        blk = _as_dict(raw, f"v3.cfg.{fname}.blocks[{idx}]")
        if blk.get("id") != idx:
            raise ValueError(f"v3 cfg {fname}: block id mismatch at {idx}")
        _as_bool(blk.get("reachable"), f"v3.cfg.{fname}.blocks[{idx}].reachable")
        term = blk.get("terminator")
        if term not in V3_CFG_TERMINATORS:
            raise ValueError(f"v3 cfg {fname}: invalid terminator {term!r}")
        for field in ("moveIn", "moveOut", "initIn", "initOut"):
            vec = _as_list(blk.get(field), f"v3.cfg.{fname}.blocks[{idx}].{field}")
            if len(vec) != len(symbols):
                raise ValueError(f"v3 cfg {fname}: {field} length mismatch")
            for val in vec:
                if not isinstance(val, int) or isinstance(val, bool) or val < 0 or val > 3:
                    raise ValueError(f"v3 cfg {fname}: {field} value out of 0..3")
        _as_list(blk.get("ops"), f"v3.cfg.{fname}.blocks[{idx}].ops")
        for succ in _as_list(blk.get("succs", []), f"v3.cfg.{fname}.blocks[{idx}].succs"):
            if not isinstance(succ, int) or isinstance(succ, bool):
                raise TypeError(f"v3 cfg {fname}: succ must be integer")


def _validate_v3_core_fn(fn: dict[str, Any], fname: str) -> None:
    _as_bool(fn.get("isGenericInstance"), f"v3.core.{fname}.isGenericInstance")
    _as_str(fn.get("mangledName"), f"v3.core.{fname}.mangledName")
    _as_int(fn.get("surfaceOpCount"), f"v3.core.{fname}.surfaceOpCount", minimum=0)
    _as_int(fn.get("coreOpCount"), f"v3.core.{fname}.coreOpCount", minimum=0)
    steps = _as_list(fn.get("loweringSteps"), f"v3.core.{fname}.loweringSteps")
    for idx, raw in enumerate(steps):
        step = _as_dict(raw, f"v3.core.{fname}.steps[{idx}]")
        pkind = step.get("pass")
        if pkind not in V3_CORE_PASSES:
            raise ValueError(f"v3 core-ir {fname}: unknown lowering pass {pkind!r}")
        if pkind == "monomorph":
            _as_str(step.get("templateName"), f"{fname}.monomorph.templateName")
            _as_str(step.get("instanceName"), f"{fname}.monomorph.instanceName")
            targs = _as_list(step.get("typeArgs"), f"{fname}.monomorph.typeArgs")
            if not targs or not all(isinstance(t, str) and t for t in targs):
                raise ValueError(f"v3 core-ir {fname}: invalid monomorph typeArgs")
            _as_int(step.get("topoOrderIndex"), f"{fname}.monomorph.topoOrderIndex", minimum=0)
        elif pkind == "match_enum":
            _as_str(step.get("enumName"), f"{fname}.match_enum.enumName")
            vc = _as_int(step.get("variantCount"), f"{fname}.match_enum.variantCount", minimum=1)
            cv = _as_int(step.get("coveredVariants"), f"{fname}.match_enum.coveredVariants", minimum=0)
            has_wild = _as_bool(step.get("hasWildcard"), f"{fname}.match_enum.hasWildcard")
            exhaustive = _as_bool(step.get("exhaustive"), f"{fname}.match_enum.exhaustive")
            if not exhaustive or not (has_wild or cv >= vc):
                raise ValueError(f"v3 core-ir {fname}: non-exhaustive match_enum")
        elif pkind == "try_catch":
            for key in ("fallibleCalls", "catchHandlers", "errPropagations"):
                _as_int(step.get(key), f"{fname}.try_catch.{key}", minimum=0)
            if step.get("errDefersRunBeforeReturn") is not True:
                raise ValueError(f"v3 core-ir {fname}: errDefersRunBeforeReturn must be true")
        elif pkind == "closure_env":
            _as_str(step.get("closureName"), f"{fname}.closure_env.closureName")
            caps = _as_list(step.get("capturedSyms"), f"{fname}.closure_env.capturedSyms")
            if not all(isinstance(c, str) for c in caps):
                raise ValueError(f"v3 core-ir {fname}: capturedSyms must be strings")
            if step.get("escaping") is not False:
                raise ValueError(f"v3 core-ir {fname}: escaping closure rejected")
            if step.get("envStructFields") != len(caps):
                raise ValueError(f"v3 core-ir {fname}: envStructFields mismatch")
        elif pkind == "anf_seq":
            if step.get("evalOrder") != "left-to-right":
                raise ValueError(f"v3 core-ir {fname}: anf_seq evalOrder must be 'left-to-right'")
            _as_int(step.get("bindingCount"), f"{fname}.anf_seq.bindingCount", minimum=1)


def _validate_v3_c23_fn(fn: dict[str, Any], fname: str) -> None:
    if fn.get("wrapvEnabled") is not True and fn.get("wrappingHelpersEnabled") is not True:
        raise ValueError(f"v3 c23 {fname}: either wrapvEnabled or wrappingHelpersEnabled must be true")
    for counter in V3_C23_COUNTERS:
        val = _as_int(fn.get(counter), f"v3.c23.{fname}.{counter}", minimum=0)
        if val != 0:
            raise ValueError(f"v3 c23 {fname}: {counter} must be 0")
    slot_names: set[str] = set()
    for idx, raw in enumerate(_as_list(fn.get("stackFrames"), f"v3.c23.{fname}.stackFrames")):
        frame = _as_dict(raw, f"v3.c23.{fname}.stackFrames[{idx}]")
        slot = _as_str(frame.get("slot"), f"v3.c23.{fname}.frames[{idx}].slot")
        slot_names.add(slot)
        _as_int(frame.get("sizeBytes"), f"v3.c23.{fname}.frames[{idx}].sizeBytes", minimum=1)
        align = _as_int(frame.get("alignBytes"), f"v3.c23.{fname}.frames[{idx}].alignBytes")
        if align not in V3_C23_ALIGNS:
            raise ValueError(f"v3 c23 {fname}: invalid alignment {align}")
        if frame.get("initBeforeRead") is not True or frame.get("escapesFrame") is not False:
            raise ValueError(f"v3 c23 {fname}: invalid frame lifetime flags")

    for idx, raw in enumerate(_as_list(fn.get("ops"), f"v3.c23.{fname}.ops")):
        op = _as_dict(raw, f"v3.c23.{fname}.ops[{idx}]")
        kind = op.get("kind")
        if kind not in V3_C23_OPS:
            raise ValueError(f"v3 c23 {fname}: unknown op kind {kind!r}")
        if kind == "arith_wrapv":
            _as_str(op.get("coreOp"), f"v3.c23.{fname}.arith.coreOp")
            _as_str(op.get("c23Expr"), f"v3.c23.{fname}.arith.c23Expr")
            if op.get("signedWrapDefined") is not True:
                raise ValueError(f"v3 c23 {fname}: signedWrapDefined must be true")
        elif kind == "memcpy_fixed":
            if op.get("widthBytes") not in (2, 4, 8, 16):
                raise ValueError(f"v3 c23 {fname}: invalid memcpy width")
            if op.get("alignedRequired") is not False:
                raise ValueError(f"v3 c23 {fname}: memcpy must not require alignment")
            if op.get("boundsGuarded") is not True or op.get("nonOverlapping") is not True:
                raise ValueError(f"v3 c23 {fname}: memcpy must be guarded and non-overlapping")
        elif kind == "bounds_access":
            if op.get("checkedOrElided") is not True or op.get("oobTraps") is not True:
                raise ValueError(f"v3 c23 {fname}: bounds access flags must be true")
        elif kind == "stack_read":
            read_slot = op.get("slot")
            if not isinstance(read_slot, str) or read_slot not in slot_names:
                raise ValueError(f"v3 c23 {fname}: stack_read slot missing from frames")
            if op.get("initialized") is not True:
                raise ValueError(f"v3 c23 {fname}: stack_read must be initialized")


def _validate_v3_flatten_fn(fn: dict[str, Any], fname: str) -> bool:
    annotated = _as_bool(fn.get("flattenAnnotated"), f"v3.flatten.{fname}.flattenAnnotated")
    esc = fn.get("escapeMax")
    if esc not in V3_ESCAPES:
        raise ValueError(f"v3 flatten-audit {fname}: invalid escapeMax {esc!r}")
    disjoint = _as_bool(fn.get("aliasingDisjoint"), f"v3.flatten.{fname}.aliasingDisjoint")
    counters: dict[str, int] = {}
    for key in ("indirectCallCount", "topIntervalCount", "residualAssertCount", "effectMask"):
        counters[key] = _as_int(fn.get(key), f"v3.flatten.{fname}.{key}", minimum=0)
    for idx, raw in enumerate(_as_list(fn.get("symbols"), f"v3.flatten.{fname}.symbols")):
        sym = _as_dict(raw, f"v3.flatten.{fname}.symbols[{idx}]")
        _as_str(sym.get("name"), f"v3.flatten.{fname}.symbols[{idx}].name")
        if sym.get("escape") not in V3_ESCAPES:
            raise ValueError(f"v3 flatten-audit {fname}: invalid symbol escape")
    if annotated:
        if esc != "NoEscape" or not disjoint:
            raise ValueError(f"v3 flatten-audit {fname}: @flatten requires no-escape disjointness")
        for key, val in counters.items():
            if val != 0:
                raise ValueError(f"v3 flatten-audit {fname}: @flatten {key} must be 0")
    return annotated


def _validate_v3(witness: dict[str, Any]) -> None:
    kind = _as_str(witness.get("kind"), "v3.kind")
    _as_str(witness.get("source"), "v3.source")
    functions = _as_list(witness.get("functions"), "v3.functions")
    if not functions:
        raise ValueError("v3 functions must be non-empty")
    if kind == "c23-refinement":
        flags = _as_list(witness.get("compilerFlags"), "v3.c23.compilerFlags")
        has_wrap_helpers = all(
            isinstance(fn, dict) and fn.get("wrappingHelpersEnabled") is True
            for fn in functions
        )
        if "-std=c23" not in flags or ("-fwrapv" not in flags and not has_wrap_helpers):
            raise ValueError("v3 c23 compilerFlags must include -std=c23 and (-fwrapv or wrappingHelpersEnabled)")

    flatten_count = 0
    for idx, raw in enumerate(functions):
        fn = _as_dict(raw, f"v3.functions[{idx}]")
        fname = _as_str(fn.get("name"), f"v3.functions[{idx}].name")
        if kind == "cfg":
            _validate_v3_cfg_fn(fn, fname)
        elif kind == "core-ir":
            _validate_v3_core_fn(fn, fname)
        elif kind == "c23-refinement":
            _validate_v3_c23_fn(fn, fname)
        elif kind == "flatten-audit":
            if _validate_v3_flatten_fn(fn, fname):
                flatten_count += 1
        else:
            raise ValueError(f"v3 unsupported kind: {kind!r}")
    if kind == "flatten-audit" and flatten_count == 0:
        raise ValueError("v3 flatten-audit witness has zero @flatten functions")


def validate_witness(witness: dict[str, Any]) -> None:
    schema = _as_str(witness.get("schema"), "schema")
    if schema == "fmx-tv-v1":
        _validate_v1(witness)
    elif schema == "fmx-tv-v2":
        _validate_v2(witness)
    elif schema == "fmx-tv-v3":
        _validate_v3(witness)
    else:
        raise ValueError(f"unsupported witness schema: {schema!r}")


class FcoreTvSchemaOfflineTests(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path

    @classmethod
    def setUpClass(cls) -> None:
        if not SEED_C.is_file():
            raise RuntimeError(f"Missing Stage-1 seed source: {SEED_C}")
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_fcore_tv_")
        cls.work = Path(cls._tmp.name)
        cls.stage1 = _build_stage1(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _emit_tv(self, mode: str, out_name: str) -> tuple[bytes, dict[str, Any]]:
        out_path = self.work / out_name
        proc = _run(
            self.stage1,
            ["emit-tv", f"--mode={mode}", FIXTURE_REL, str(out_path)],
        )
        self.assertEqual(proc.returncode, 0, f"emit-tv --mode={mode} failed: {proc.stderr}")
        raw = out_path.read_bytes()
        parsed = json.loads(raw.decode("utf-8"))
        return raw, _as_dict(parsed, f"emit-tv --mode={mode} root")

    def test_emit_core_schema_stats_and_determinism(self) -> None:
        opt_a = self.work / "core_opt_a.fcore"
        opt_b = self.work / "core_opt_b.fcore"
        raw_out = self.work / "core_raw.fcore"
        for target, extra in ((opt_a, []), (opt_b, []), (raw_out, ["--no-opt"])):
            proc = _run(
                self.stage1,
                ["emit-core", *extra, FIXTURE_REL, str(target)],
            )
            self.assertEqual(proc.returncode, 0, f"emit-core failed: {proc.stderr}")

        opt_a_text = opt_a.read_text(encoding="utf-8")
        self.assertEqual(opt_a_text, opt_b.read_text(encoding="utf-8"))
        if opt_a_text.startswith("; F-Core IR v2"):
            self.assertIn("; verifier: ok", opt_a_text)
            stats_re = re.compile(
                r"^; stats: fns=(\d+) nodes=(\d+) types=(\d+) layouts=(\d+) fn_sigs=(\d+) "
                r"exprs=(\d+) loads=(\d+) stores=(\d+) globals=(\d+) data_blob=(\d+) "
                r"folded_consts=(\d+) eliminated_asserts=(\d+) intervals=(\d+) contracts=(\d+) "
                r"ghosts=(\d+) abi_mode=(static|resilient)$",
                re.MULTILINE,
            )
            opt_match = stats_re.search(opt_a_text)
            self.assertIsNotNone(opt_match, "emit-core v2 stats header missing or malformed")
            assert opt_match is not None
            self.assertGreater(int(opt_match.group(1)), 0)
            self.assertGreater(int(opt_match.group(2)), 0)
            self.assertGreater(int(opt_match.group(11)), 0)
            self.assertEqual(opt_match.group(16), "static")
            raw_match = stats_re.search(raw_out.read_text(encoding="utf-8"))
            self.assertIsNotNone(raw_match, "emit-core --no-opt v2 stats header missing")
            assert raw_match is not None
            self.assertGreaterEqual(int(opt_match.group(11)), int(raw_match.group(11)))
        else:
            self.assertTrue(opt_a_text.startswith("; F-Core IR v1"))
            stats_re = re.compile(
                r"^; stats: fns=(\d+) nodes=(\d+) folded_consts=(\d+) eliminated_asserts=(\d+) "
                r"intervals=(\d+) contracts=(\d+) ghosts=(\d+) abi_mode=(static|resilient)$",
                re.MULTILINE,
            )
            opt_match = stats_re.search(opt_a_text)
            self.assertIsNotNone(opt_match, "emit-core stats header missing or malformed")
            assert opt_match is not None
            self.assertGreater(int(opt_match.group(1)), 0)
            self.assertGreater(int(opt_match.group(2)), 0)
            self.assertGreater(int(opt_match.group(3)), 0)
            self.assertEqual(opt_match.group(8), "static")
            raw_match = stats_re.search(raw_out.read_text(encoding="utf-8"))
            self.assertIsNotNone(raw_match, "emit-core --no-opt stats header missing")
            assert raw_match is not None
            self.assertGreaterEqual(int(opt_match.group(3)), int(raw_match.group(3)))
        self.assertIn("CORE_BRANCH", opt_a_text)
        self.assertIn("CORE_VALUE", opt_a_text)

    def test_emit_tv_all_modes_schema_and_determinism(self) -> None:
        for mode, expected_schema, expected_kind in TV_MODES:
            with self.subTest(mode=mode):
                raw_a, parsed_a = self._emit_tv(mode, f"tv_{mode}_a.json")
                raw_b, _ = self._emit_tv(mode, f"tv_{mode}_b.json")
                self.assertEqual(raw_a, raw_b, f"emit-tv --mode={mode} not deterministic")
                self.assertEqual(parsed_a.get("schema"), expected_schema)
                if expected_schema == "fmx-tv-v3":
                    self.assertEqual(parsed_a.get("kind"), expected_kind)
                    self.assertEqual(parsed_a.get("source"), FIXTURE_REL)
                    names = {fn.get("name") for fn in parsed_a["functions"]}
                    self.assertIn("flatten_sum_guarded", names)
                    self.assertIn("main", names)
                else:
                    self.assertEqual(parsed_a.get("name"), "main")
                    if expected_kind == "cursor-bce":
                        self.assertIn("guard", parsed_a)
                        self.assertIn("accesses", parsed_a)
                    else:
                        self.assertIn("surface", parsed_a)
                        self.assertIn("lowered", parsed_a)
                    if expected_kind:
                        self.assertEqual(parsed_a.get("kind"), expected_kind)
                validate_witness(parsed_a)

    def test_negative_malformed_witness_payloads_rejected(self) -> None:
        samples: dict[str, dict[str, Any]] = {}
        for mode, _, _ in TV_MODES:
            _, parsed = self._emit_tv(mode, f"tv_neg_{mode}.json")
            samples[mode] = parsed

        invalid_payloads: list[tuple[str, dict[str, Any]]] = [
            ("empty-object", {}),
            ("unknown-schema", {"schema": "fmx-tv-v9"}),
            ("v1-missing-name", {**copy.deepcopy(samples["defer"]), "name": ""}),
            ("v1-non-object-surface", {**copy.deepcopy(samples["defer"]), "surface": []}),
            ("v2-drop-invalid-op", copy.deepcopy(samples["drop"])),
            ("v2-bad-kind", {**copy.deepcopy(samples["bce"]), "kind": "unknown"}),
            ("v2-cursor-guard-overflow", copy.deepcopy(samples["cursor-bce"])),
            ("v3-empty-functions", {**copy.deepcopy(samples["cfg"]), "functions": []}),
            ("v3-wrong-kind", {**copy.deepcopy(samples["core-ir"]), "kind": "nope"}),
            ("v3-cfg-entry-nonzero", copy.deepcopy(samples["cfg"])),
            ("v3-core-bad-pass", copy.deepcopy(samples["core-ir"])),
            ("v3-c23-missing-wrapv", copy.deepcopy(samples["c23-refinement"])),
            ("v3-c23-ub-counter", copy.deepcopy(samples["c23-refinement"])),
            ("v3-flatten-escape", copy.deepcopy(samples["flatten-audit"])),
            ("v3-flatten-indirect-call", copy.deepcopy(samples["flatten-audit"])),
        ]

        drop_surface = invalid_payloads[4][1]["surface"]
        drop_surface["op"] = "bogusOp"
        invalid_payloads[6][1]["guard"]["margin"] = samples["cursor-bce"]["guard"]["len"] + 1
        invalid_payloads[9][1]["functions"][0]["entry"] = 3
        core_fn = invalid_payloads[10][1]["functions"][0]
        core_fn["loweringSteps"] = [{"pass": "bogus-pass"}]
        invalid_payloads[11][1]["compilerFlags"] = ["-std=c23"]
        for fn in invalid_payloads[11][1]["functions"]:
            fn["wrappingHelpersEnabled"] = False
        invalid_payloads[12][1]["functions"][0]["rawUnalignedDerefCount"] = 1
        flat_fn = next(
            fn
            for fn in invalid_payloads[13][1]["functions"]
            if fn.get("flattenAnnotated") is True
        )
        flat_fn["escapeMax"] = "ArgEscape"
        flat_fn_indirect = next(
            fn
            for fn in invalid_payloads[14][1]["functions"]
            if fn.get("flattenAnnotated") is True
        )
        flat_fn_indirect["indirectCallCount"] = 1

        for label, payload in invalid_payloads:
            with self.subTest(label=label), self.assertRaises((ValueError, TypeError)):
                validate_witness(payload)


def _load_tv_verifier_module() -> Any:
    script_path = REPO_ROOT / "scripts" / "verify-translation-validation.py"
    spec = importlib.util.spec_from_file_location(
        "verify_translation_validation_anf_seq_test", script_path
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_core_ir_witness(step: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": "fmx-tv-v3",
        "kind": "core-ir",
        "source": "anf_seq_unit.fmx",
        "functions": [
            {
                "name": "demo",
                "isGenericInstance": False,
                "mangledName": "demo",
                "loweringSteps": [step],
                "surfaceOpCount": 2,
                "coreOpCount": 2,
            }
        ],
    }


class V3CoreIrAnfSeqSchemaTests(unittest.TestCase):
    """Pure-Python schema checks for `anf_seq` (no Stage-1 C build required)."""

    tv_mod: Any

    @classmethod
    def setUpClass(cls) -> None:
        cls.tv_mod = _load_tv_verifier_module()

    def test_valid_anf_seq_accepted(self) -> None:
        for binding_count in (1, 5):
            with self.subTest(binding_count=binding_count):
                witness = _make_core_ir_witness(
                    {
                        "pass": "anf_seq",
                        "evalOrder": "left-to-right",
                        "bindingCount": binding_count,
                    }
                )
                validate_witness(witness)
                self.tv_mod.validate_v3_core_ir_witness(witness)

    def test_invalid_anf_seq_rejected(self) -> None:
        cases: tuple[tuple[str, dict[str, Any]], ...] = (
            ("missing-eval-order", {"pass": "anf_seq", "bindingCount": 2}),
            ("wrong-eval-order", {"pass": "anf_seq", "evalOrder": "right-to-left", "bindingCount": 2}),
            ("non-str-eval-order", {"pass": "anf_seq", "evalOrder": 1, "bindingCount": 2}),
            ("missing-binding-count", {"pass": "anf_seq", "evalOrder": "left-to-right"}),
            ("bool-true-binding-count", {"pass": "anf_seq", "evalOrder": "left-to-right", "bindingCount": True}),
            ("bool-false-binding-count", {"pass": "anf_seq", "evalOrder": "left-to-right", "bindingCount": False}),
            ("zero-binding-count", {"pass": "anf_seq", "evalOrder": "left-to-right", "bindingCount": 0}),
            ("negative-binding-count", {"pass": "anf_seq", "evalOrder": "left-to-right", "bindingCount": -3}),
            ("string-binding-count", {"pass": "anf_seq", "evalOrder": "left-to-right", "bindingCount": "2"}),
            ("float-binding-count", {"pass": "anf_seq", "evalOrder": "left-to-right", "bindingCount": 2.0}),
        )
        for label, step in cases:
            with self.subTest(label=label):
                witness = _make_core_ir_witness(step)
                with self.assertRaises((ValueError, TypeError)):
                    validate_witness(witness)
                with self.assertRaises(RuntimeError):
                    self.tv_mod.validate_v3_core_ir_witness(witness)


if __name__ == "__main__":
    unittest.main()
