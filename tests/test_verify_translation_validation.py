"""Unit tests for scripts/verify-translation-validation.py, fmx-tv-v2, and token-bypass retirement (Issue #106)."""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "verify-translation-validation.py"
CI_YML_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
STAGE1_SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"
SEED_C_PATH = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"


def load_tv_module() -> Any:
    spec = importlib.util.spec_from_file_location("verify_translation_validation", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestVerifyTranslationValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = load_tv_module()

    def test_pinned_formal_sha_format(self) -> None:
        sha = self.mod.FERMIX_FORMAL_SHA
        self.assertRegex(sha, re.compile(r"^[0-9a-f]{40}$"))
        manifest = json.loads((Path(__file__).resolve().parent.parent / "ssot" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(sha, manifest["pins"]["fermix_formal_sha"])

    def test_corpus_covers_six_required_scenarios(self) -> None:
        names = [case.name for case in self.mod.CORPUS]
        self.assertGreaterEqual(len(names), 6)
        self.assertIn("inline_defer_print", names)
        self.assertIn("block_defer_print", names)
        self.assertIn("nested_lifo_defer_errdefer_ret_err", names)
        self.assertIn("nested_lifo_defer_errdefer_ret_ok", names)
        self.assertIn("inout_sink_reinit_with_defer", names)
        self.assertIn("if_branch_assert_and_defer", names)

    def test_v2_corpuses_defined(self) -> None:
        drop_names = [case.name for case in self.mod.V2_DROP_CORPUS]
        bce_names = [case.name for case in self.mod.V2_BCE_CORPUS]
        self.assertGreaterEqual(len(drop_names), 2)
        self.assertGreaterEqual(len(bce_names), 2)
        for c in self.mod.V2_DROP_CORPUS:
            self.assertEqual(c.mode, "drop")
        for c in self.mod.V2_BCE_CORPUS:
            self.assertEqual(c.mode, "bce")

    def test_collect_ops_and_mutations(self) -> None:
        tree: dict[str, Any] = {
            "op": "seq",
            "s1": {"op": "builtinPrint", "val": 40},
            "s2": {
                "op": "seq",
                "s1": {"op": "builtinPrint", "val": 30},
                "s2": {"op": "retErr", "errCode": 7},
            },
        }
        self.assertEqual(self.mod.collect_ops(tree), {"seq", "builtinPrint", "retErr"})

        dropped = copy.deepcopy(tree)
        self.assertTrue(self.mod.mutate_drop_builtin_print(dropped, 40))
        self.assertEqual(dropped["s1"], {"op": "skip"})

        swapped = copy.deepcopy(tree)
        self.assertEqual(self.mod.mutate_swap_print_vals(swapped, 40, 30), 2)
        self.assertEqual(swapped["s1"]["val"], 30)
        self.assertEqual(swapped["s2"]["s1"]["val"], 40)

    def test_v2_witness_structural_validation_and_mutations(self) -> None:
        drop_witness: dict[str, Any] = {
            "schema": "fmx-tv-v2",
            "kind": "drop",
            "name": "main",
            "surface": {
                "op": "seq",
                "s1": {"op": "varDecl", "varId": 120},
                "s2": {
                    "op": "branch",
                    "cond": True,
                    "t": {"op": "sinkMove", "varId": 120},
                    "e": {"op": "overwrite", "varId": 120},
                },
            },
            "lowered": {
                "op": "seq",
                "s1": {"op": "flagSet", "varId": 120},
                "s2": {
                    "op": "branch",
                    "cond": True,
                    "t": {"op": "flagClear", "varId": 120},
                    "e": {"op": "ifFlagDrop", "varId": 120},
                },
            },
        }
        self.mod.validate_v2_witness_structure(drop_witness, "drop", "main")
        self.assertEqual(
            self.mod.collect_ops(drop_witness["lowered"]),
            {"seq", "flagSet", "branch", "flagClear", "ifFlagDrop"},
        )

        mut_drop = copy.deepcopy(drop_witness)
        self.assertTrue(self.mod.mutate_v2_drop_clear_to_nop(mut_drop["lowered"]))
        self.assertEqual(mut_drop["lowered"]["s2"]["t"], {"op": "nop"})

        bad_drop = copy.deepcopy(drop_witness)
        bad_drop["lowered"] = {"op": "varDecl", "varId": 120}
        with self.assertRaises(RuntimeError):
            self.mod.validate_v2_witness_structure(bad_drop, "drop", "main")

        bce_witness: dict[str, Any] = {
            "schema": "fmx-tv-v2",
            "kind": "bce",
            "name": "main",
            "surface": {
                "op": "seq",
                "s1": {"op": "guardedLoop", "bound": 5, "len": 8},
                "s2": {"op": "checkedIdx", "idx": 9, "len": 8},
            },
            "lowered": {
                "op": "seq",
                "s1": {"op": "guardedUncheckedLoop", "bound": 5, "len": 8},
                "s2": {"op": "checkedIdx", "idx": 9, "len": 8},
            },
        }
        self.mod.validate_v2_witness_structure(bce_witness, "bce", "main")

        mut_bce = copy.deepcopy(bce_witness)
        self.assertTrue(self.mod.mutate_v2_bce_oob_to_unchecked(mut_bce["lowered"]))
        self.assertEqual(mut_bce["lowered"]["s2"], {"op": "uncheckedIdx", "idx": 9})

        bad_bce = copy.deepcopy(bce_witness)
        bad_bce["lowered"] = {"op": "guardedLoop", "bound": 5, "len": 8}
        with self.assertRaises(RuntimeError):
            self.mod.validate_v2_witness_structure(bad_bce, "bce", "main")

    def test_v2_cursor_bce_structural_validation(self) -> None:
        good = {
            "schema": "fmx-tv-v2",
            "kind": "cursor-bce",
            "name": "lz4_loop",
            "guard": {"pos": 0, "margin": 16, "len": 64},
            "accesses": [
                {"op": "idx", "offset": 0, "width": 1, "elided": True},
                {"op": "load_u16_le", "offset": 2, "width": 2, "elided": True},
                {"op": "load_u32_le", "offset": 4, "width": 4, "elided": True},
                {"op": "load_u64_le", "offset": 8, "width": 8, "elided": True},
                {"op": "copy_8", "offset": 0, "width": 8, "elided": True},
                {"op": "copy_16", "offset": 0, "width": 16, "elided": True},
                {"op": "load_u16_le", "offset": 15, "width": 2, "elided": False},
            ],
        }
        self.mod.validate_v2_witness_structure(good, "cursor-bce", "lz4_loop")

        bad = copy.deepcopy(good)
        bad["accesses"][-1]["elided"] = True
        with self.assertRaises(RuntimeError):
            self.mod.validate_v2_witness_structure(bad, "cursor-bce", "lz4_loop")

    def test_parse_args_supports_check_v2(self) -> None:
        default_args = self.mod.parse_args([])
        self.assertTrue(default_args.check_v2)
        v2_args = self.mod.parse_args(["--check-v2"])
        self.assertTrue(v2_args.check_v2)
        no_v2_args = self.mod.parse_args(["--no-check-v2"])
        self.assertFalse(no_v2_args.check_v2)

    def test_legacy_emit_simple_stmt_inline_retired(self) -> None:
        for fmx_file in sorted(STAGE1_SRC_DIR.glob("*.fmx")):
            self.assertNotIn(
                "emit_simple_stmt_inline",
                fmx_file.read_text(encoding="utf-8"),
                f"Retired emit_simple_stmt_inline found in {fmx_file.name}",
            )
        self.assertNotIn(
            "emit_simple_stmt_inline",
            SEED_C_PATH.read_text(encoding="utf-8"),
            "Retired emit_simple_stmt_inline found in bootstrap/seed/fermix1.c",
        )

    def test_ci_wires_tv_gate_and_preserves_ruleset_names(self) -> None:
        ci_text = CI_YML_PATH.read_text(encoding="utf-8")
        self.assertIn("python3 scripts/verify-translation-validation.py --check-v2", ci_text)
        self.assertIn("name: Governance, Format & Clippy", ci_text)
        self.assertIn("name: Test Matrix (${{ matrix.os }})", ci_text)
        self.assertIn("name: Lean 4.36 Triple-Check Gate", ci_text)
        self.assertIn("python3 scripts/verify-stress.py", ci_text)
        self.assertIn("python3 scripts/verify-flatten-asm.py", ci_text)
        tv_text = SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertIn("17_lz4_cursor_bce_wildcopy.fmx", tv_text)
        self.assertIn("--mode=cursor-bce", tv_text)
        self.assertIn("18_hir_cfg_dataflow.fmx", tv_text)
        self.assertIn("--mode=cfg", tv_text)
        self.assertIn("enum_match.fmx", tv_text)
        self.assertIn("test_exhaustive_match_and_catch.fmx", tv_text)
        self.assertIn("--mode=core-ir", tv_text)
        self.assertIn("--mode=c23-refinement", tv_text)
        self.assertIn("negative_v3_c23_missing_wrapv", tv_text)
        self.assertIn("negative_v3_c23_unaligned_deref", tv_text)
        self.assertIn("negative_v3_c23_dangling_escape", tv_text)
        self.assertIn("19_flatten_zero_overhead.fmx", tv_text)
        self.assertIn("--mode=flatten-audit", tv_text)
        self.assertIn("negative_v3_flatten_escape_arg", tv_text)
        self.assertIn("negative_v3_flatten_residual_assert", tv_text)



    def test_v3_cfg_structural_validation_and_negative_mutations(self) -> None:
        cfg_witness: dict[str, Any] = {
            "schema": "fmx-tv-v3",
            "kind": "cfg",
            "source": "sample.fmx",
            "functions": [
                {
                    "name": "early_ret",
                    "entry": 0,
                    "symbols": [
                        {"id": 0, "name": "cond", "isDrop": False, "isUninitBuf": False, "bufLen": 0},
                        {"id": 1, "name": "x", "isDrop": True, "isUninitBuf": False, "bufLen": 0},
                        {"id": 2, "name": "b", "isDrop": False, "isUninitBuf": True, "bufLen": 2},
                    ],
                    "blocks": [
                        {
                            "id": 0,
                            "reachable": True,
                            "terminator": "branch",
                            "succs": [1, 2],
                            "moveIn": [1, 0, 0],
                            "moveOut": [1, 1, 1],
                            "initIn": [3, 3, 0],
                            "initOut": [3, 3, 1],
                            "ops": [
                                {"op": "decl", "sym": 1},
                                {"op": "decl", "sym": 2},
                                {"op": "use", "sym": 0},
                            ],
                        },
                        {
                            "id": 1,
                            "reachable": True,
                            "terminator": "return",
                            "succs": [],
                            "moveIn": [1, 1, 1],
                            "moveOut": [1, 2, 1],
                            "initIn": [3, 3, 1],
                            "initOut": [3, 3, 1],
                            "ops": [{"op": "move", "sym": 1}],
                        },
                        {
                            "id": 2,
                            "reachable": True,
                            "terminator": "return",
                            "succs": [],
                            "moveIn": [1, 1, 1],
                            "moveOut": [1, 1, 1],
                            "initIn": [3, 3, 1],
                            "initOut": [3, 3, 3],
                            "ops": [
                                {"op": "buf_fill", "sym": 2},
                                {"op": "buf_read", "sym": 2},
                                {"op": "use", "sym": 1},
                            ],
                        },
                    ],
                }
            ],
        }
        self.mod.validate_v3_cfg_witness(cfg_witness)

        mut_edge = copy.deepcopy(cfg_witness)
        self.assertTrue(self.mod.mutate_v3_cfg_edge_violation(mut_edge))
        with self.assertRaises(RuntimeError):
            self.mod.validate_v3_cfg_witness(mut_edge)

        mut_step = copy.deepcopy(cfg_witness)
        self.assertTrue(self.mod.mutate_v3_cfg_step_mismatch(mut_step))
        with self.assertRaises(RuntimeError):
            self.mod.validate_v3_cfg_witness(mut_step)

    def test_v3_core_ir_structural_validation_and_negative_mutations(self) -> None:
        core_ir_witness: dict[str, Any] = {
            "schema": "fmx-tv-v3",
            "kind": "core-ir",
            "source": "demo.fmx",
            "functions": [
                {
                    "name": "demo",
                    "isGenericInstance": False,
                    "mangledName": "demo",
                    "loweringSteps": [
                        {
                            "pass": "match_enum",
                            "enumName": "Opt",
                            "variantCount": 2,
                            "coveredVariants": 2,
                            "hasWildcard": False,
                            "exhaustive": True,
                        },
                        {
                            "pass": "try_catch",
                            "fallibleCalls": 1,
                            "catchHandlers": 1,
                            "errPropagations": 1,
                            "errDefersRunBeforeReturn": True,
                        },
                        {
                            "pass": "closure_env",
                            "closureName": "__closure_0",
                            "capturedSyms": ["x"],
                            "escaping": False,
                            "envStructFields": 1,
                        },
                        {
                            "pass": "monomorph",
                            "templateName": "id",
                            "typeArgs": ["i64"],
                            "instanceName": "id__i64",
                            "topoOrderIndex": 0,
                        },
                    ],
                    "surfaceOpCount": 5,
                    "coreOpCount": 5,
                }
            ],
        }
        self.mod.validate_v3_core_ir_witness(core_ir_witness)

        mut_exh = copy.deepcopy(core_ir_witness)
        self.assertTrue(self.mod.mutate_v3_core_ir_nonexhaustive(mut_exh))
        with self.assertRaises(RuntimeError):
            self.mod.validate_v3_core_ir_witness(mut_exh)

        mut_esc = copy.deepcopy(core_ir_witness)
        self.assertTrue(self.mod.mutate_v3_core_ir_escaping_closure(mut_esc))
        with self.assertRaises(RuntimeError):
            self.mod.validate_v3_core_ir_witness(mut_esc)

        bad_fields = copy.deepcopy(core_ir_witness)
        bad_fields["functions"][0]["loweringSteps"][2]["envStructFields"] = 99
        with self.assertRaises(RuntimeError):
            self.mod.validate_v3_core_ir_witness(bad_fields)


    def test_v3_core_ir_errdefer_skipped_mutation(self) -> None:
        w: dict[str, Any] = {
            "schema": "fmx-tv-v3",
            "kind": "core-ir",
            "source": "try_demo.fmx",
            "functions": [
                {
                    "name": "checked_divide",
                    "isGenericInstance": False,
                    "mangledName": "checked_divide",
                    "loweringSteps": [
                        {
                            "pass": "try_catch",
                            "fallibleCalls": 1,
                            "catchHandlers": 1,
                            "errPropagations": 0,
                            "errDefersRunBeforeReturn": True,
                        }
                    ],
                    "surfaceOpCount": 2,
                    "coreOpCount": 2,
                }
            ],
        }
        self.mod.validate_v3_core_ir_witness(w)
        mut = copy.deepcopy(w)
        self.assertTrue(self.mod.mutate_v3_core_ir_errdefer_skipped(mut))
        with self.assertRaises(RuntimeError):
            self.mod.validate_v3_core_ir_witness(mut)

    def test_v3_c23_refinement_structural_validation_and_negative_mutations(self) -> None:
        c23_witness: dict[str, Any] = {
            "schema": "fmx-tv-v3",
            "kind": "c23-refinement",
            "source": "kernel.fmx",
            "compilerFlags": ["-std=c23", "-fwrapv"],
            "functions": [
                {
                    "name": "sum_and_load",
                    "wrapvEnabled": True,
                    "stackFrames": [
                        {"slot": "a", "sizeBytes": 8, "alignBytes": 8, "initBeforeRead": True, "escapesFrame": False},
                        {"slot": "b", "sizeBytes": 8, "alignBytes": 8, "initBeforeRead": True, "escapesFrame": False},
                        {"slot": "x", "sizeBytes": 8, "alignBytes": 8, "initBeforeRead": True, "escapesFrame": False},
                    ],
                    "ops": [
                        {"kind": "arith_wrapv", "coreOp": "add_i64", "c23Expr": "(a + b)", "signedWrapDefined": True},
                        {"kind": "memcpy_fixed", "widthBytes": 8, "alignedRequired": False, "boundsGuarded": True, "nonOverlapping": True},
                        {"kind": "bounds_access", "checkedOrElided": True, "oobTraps": True},
                        {"kind": "stack_read", "slot": "x", "initialized": True},
                    ],
                    "rawUnalignedDerefCount": 0,
                    "signedOverflowUbCount": 0,
                    "uninitReadCount": 0,
                    "danglingEscapeCount": 0,
                }
            ],
        }
        self.mod.validate_v3_c23_refinement_witness(c23_witness)

        for mutator in (
            self.mod.mutate_v3_c23_missing_wrapv,
            self.mod.mutate_v3_c23_unaligned_deref,
            self.mod.mutate_v3_c23_uninit_stack_read,
            self.mod.mutate_v3_c23_dangling_escape,
        ):
            mut = copy.deepcopy(c23_witness)
            self.assertTrue(mutator(mut))
            with self.assertRaises(RuntimeError):
                self.mod.validate_v3_c23_refinement_witness(mut)



    def test_v3_flatten_audit_structural_validation_and_negative_mutations(self) -> None:
        flatten_witness: dict[str, Any] = {
            "schema": "fmx-tv-v3",
            "kind": "flatten-audit",
            "source": "tests/stress/19_flatten_zero_overhead.fmx",
            "functions": [
                {
                    "name": "helper",
                    "flattenAnnotated": False,
                    "escapeMax": "NoEscape",
                    "aliasingDisjoint": True,
                    "indirectCallCount": 0,
                    "topIntervalCount": 0,
                    "residualAssertCount": 0,
                    "effectMask": 0,
                    "symbols": [{"name": "x", "escape": "NoEscape"}],
                },
                {
                    "name": "flatten_sum_guarded",
                    "flattenAnnotated": True,
                    "escapeMax": "NoEscape",
                    "aliasingDisjoint": True,
                    "indirectCallCount": 0,
                    "topIntervalCount": 0,
                    "residualAssertCount": 0,
                    "effectMask": 0,
                    "symbols": [{"name": "buf", "escape": "NoEscape"}],
                },
            ],
        }
        self.mod.validate_v3_flatten_audit_witness(flatten_witness)

        for mutator in (
            self.mod.mutate_v3_flatten_escape_arg,
            self.mod.mutate_v3_flatten_aliasing_false,
            self.mod.mutate_v3_flatten_indirect_call,
            self.mod.mutate_v3_flatten_top_interval,
            self.mod.mutate_v3_flatten_effect_mask,
            self.mod.mutate_v3_flatten_residual_assert,
        ):
            mut = copy.deepcopy(flatten_witness)
            self.assertTrue(mutator(mut))
            with self.assertRaises(RuntimeError):
                self.mod.validate_v3_flatten_audit_witness(mut)


    def test_source_crosscheck_capability_detection(self) -> None:
        from unittest import mock

        with mock.patch.object(
            self.mod.subprocess,
            "run",
            return_value=mock.Mock(
                returncode=0,
                stdout="Usage: fmx-tv --check <witness.json> [--source <fmx>] [--c-out <c>]\n",
                stderr="",
            ),
        ):
            self.assertTrue(
                self.mod.fmx_tv_supports_source_crosscheck(Path("/usr/bin/lake"), Path("/tmp/formal"))
            )

        with mock.patch.object(
            self.mod.subprocess,
            "run",
            return_value=mock.Mock(
                returncode=0,
                stdout="Usage: fmx-tv --check <witness.json>\n",
                stderr="",
            ),
        ):
            self.assertFalse(
                self.mod.fmx_tv_supports_source_crosscheck(Path("/usr/bin/lake"), Path("/tmp/formal"))
            )

    def test_build_fmx_tv_check_cmd_wires_source_and_c_out(self) -> None:
        base_cmd = self.mod.build_fmx_tv_check_cmd(Path("/bin/lake"), Path("/tmp/w.json"))
        self.assertEqual(base_cmd, ["/bin/lake", "exe", "fmx-tv", "--check", "/tmp/w.json"])

        full_cmd = self.mod.build_fmx_tv_check_cmd(
            Path("/bin/lake"),
            Path("/tmp/w.json"),
            source_path=Path("/tmp/prog.fmx"),
            c_out_path=Path("/tmp/prog.c"),
        )
        self.assertEqual(
            full_cmd,
            [
                "/bin/lake",
                "exe",
                "fmx-tv",
                "--check",
                "/tmp/w.json",
                "--source",
                "/tmp/prog.fmx",
                "--c-out",
                "/tmp/prog.c",
            ],
        )

    def test_tamper_helpers_and_crosscheck_suite_wiring(self) -> None:
        import tempfile
        from unittest import mock

        sample_c = "uint64_t flatten_sum_guarded(const uint8_t *buf, size_t buf_len) {\n    return 0;\n}\n"
        sample_fmx = "module m;\n@flatten\nfn flatten_sum_guarded(buf: [u8]) -> u64 { return 0; }\n"

        t_idx = self.mod.tamper_c_inject_idx_check(sample_c, "flatten_sum_guarded")
        self.assertIn("fmx_idx_check(0, 1);", t_idx)
        with self.assertRaises(ValueError):
            self.mod.tamper_c_inject_idx_check(sample_c, "missing_fn")

        t_def = self.mod.tamper_c_inject_define_evasion(sample_c)
        self.assertIn("#define fmx_evade_trap fermix_trap", t_def)
        self.assertIn("#define fmx_evade_idx fmx_idx_check", t_def)

        t_omit = self.mod.tamper_source_add_omitted_flatten(sample_fmx)
        self.assertIn("@flatten\nfn omitted_flatten_fn()", t_omit)

        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            fmx_path = work / "prog.fmx"
            w_path = work / "prog.json"
            fmx_path.write_text(sample_fmx, encoding="utf-8")
            w_path.write_text('{"schema":"fmx-tv-v3","kind":"flatten-audit"}\n', encoding="utf-8")

            recorded_cmds: list[list[str]] = []

            def fake_run(cmd: list[str], **kwargs: object) -> mock.Mock:
                recorded_cmds.append(list(cmd))
                if len(cmd) >= 4 and cmd[1] == "emit":
                    Path(cmd[3]).write_text(sample_c, encoding="utf-8")
                    return mock.Mock(returncode=0, stdout="", stderr="")
                src_arg = Path(cmd[cmd.index("--source") + 1]).read_text(encoding="utf-8")
                c_arg = Path(cmd[cmd.index("--c-out") + 1]).read_text(encoding="utf-8")
                if "fmx_idx_check" in c_arg or "#define fmx_evade_trap" in c_arg or "omitted_flatten_fn" in src_arg:
                    return mock.Mock(returncode=1, stdout='{"status":"FAIL"}', stderr="")
                return mock.Mock(returncode=0, stdout='{"status":"PASS"}', stderr="")

            with mock.patch.object(self.mod.subprocess, "run", side_effect=fake_run):
                self.mod.run_source_crosscheck_suite(
                    Path("/bin/lake"),
                    work,
                    Path("/bin/fermix1"),
                    work,
                    fmx_path,
                    w_path,
                    "flatten_sum_guarded",
                )

            # 1 emit + 1 positive + 3 adversarial negatives = 5 subprocess calls
            self.assertEqual(len(recorded_cmds), 5)
            for check_cmd in recorded_cmds[1:]:
                self.assertIn("--source", check_cmd)
                self.assertIn("--c-out", check_cmd)

            # Verify suite raises if an adversarial tamper unexpectedly passes
            def fake_run_bad_pass(cmd: list[str], **kwargs: object) -> mock.Mock:
                if len(cmd) >= 4 and cmd[1] == "emit":
                    Path(cmd[3]).write_text(sample_c, encoding="utf-8")
                    return mock.Mock(returncode=0, stdout="", stderr="")
                return mock.Mock(returncode=0, stdout='{"status":"PASS"}', stderr="")

            with mock.patch.object(self.mod.subprocess, "run", side_effect=fake_run_bad_pass):
                with self.assertRaises(RuntimeError):
                    self.mod.run_source_crosscheck_suite(
                        Path("/bin/lake"),
                        work,
                        Path("/bin/fermix1"),
                        work,
                        fmx_path,
                        w_path,
                        "flatten_sum_guarded",
                    )


if __name__ == "__main__":
    unittest.main()
