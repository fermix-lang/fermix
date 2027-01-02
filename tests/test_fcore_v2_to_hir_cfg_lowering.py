"""Tests for the canonical FcoreV2Module -> HirCfg lowering seam and typed CFG handles."""

from __future__ import annotations

import os
import subprocess
import unittest

from tests._stage1_harness import REPO_ROOT, RUNTIME_C, RUNTIME_DIR, Stage1TestCase

FCORE_V2_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "fcore_v2.fmx"
HIR_CFG_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "hir_cfg.fmx"


class FcoreV2ToHirCfgLoweringTests(Stage1TestCase):
    work_prefix = "fmx_v2_hir_cfg_"
    need_stage1 = True
    detect_c_std = True

    def test_seam_and_typed_cfg_handles_declared(self) -> None:
        fcore_src = FCORE_V2_FMX.read_text(encoding="utf-8")
        for marker in (
            "pub fn_spans: IrTableHandle,",
            "fn fc2_fn_param_name_sym(m: FcoreV2Module, fid: FnId, pi: i64) -> SymId",
            "fn fc2_fn_lparen_pos(m: FcoreV2Module, fid: FnId) -> i64",
            "fn fc2_fn_body_start(m: FcoreV2Module, fid: FnId) -> i64",
            "fn fc2_fn_body_end(m: FcoreV2Module, fid: FnId) -> i64",
            "fn fc2_fn_has_body(m: FcoreV2Module, fid: FnId) -> bool",
        ):
            self.assertIn(marker, fcore_src)

        hir_src = HIR_CFG_FMX.read_text(encoding="utf-8")
        for marker in (
            "import fcore_v2;",
            "pub struct HirBlockId {",
            "pub struct HirSymId {",
            "pub struct HirStmtId {",
            "fn hir_block_id_new(v: i64) -> HirBlockId",
            "fn hir_block_id_none() -> HirBlockId",
            "fn hir_block_id_is_valid(id: HirBlockId) -> bool",
            "fn hir_sym_id_new(v: i64) -> HirSymId",
            "fn hir_sym_id_none() -> HirSymId",
            "fn hir_sym_id_is_valid(id: HirSymId) -> bool",
            "fn hir_cfg_alloc_bb_id(inout g: HirCfg) -> HirBlockId",
            "fn hir_cfg_start_bb_id(inout g: HirCfg, bb: HirBlockId)",
            "fn hir_cfg_add_edge_id(inout g: HirCfg, from_bb: HirBlockId, to_bb: HirBlockId, edge_kind: i64)",
            "fn hir_cfg_init_from_fcore_v2(",
            "fn hir_cfg_bind_fn_params_from_fcore_v2(",
            "fn hir_cfg_lower_fn_from_fcore_v2(",
            "fn hir_cfg_lower_module_from_fcore_v2(",
            "fn hir_cfg_validate_fcore_v2_module(",
        ):
            self.assertIn(marker, hir_src)

    def test_branches_loops_inout_and_sink_compile_and_run(self) -> None:
        src_path = self.write_file(
            "cfg_flow_ok.fmx",
            """module cfg_flow_ok;

struct Token {
    val: i64,
}

fn consume_token(sink tok: Token) -> i64 {
    return tok.val * 2;
}

fn accumulate(inout total: i64, limit: i64) -> i64 {
    var i: i64 = 0;
    while i < limit {
        i += 1;
        if i % 2 == 0 {
            continue;
        }
        total += i;
        if total > 20 {
            break;
        }
    }
    return total;
}

fn main() -> i32 {
    var acc: i64 = 0;
    let sum: i64 = accumulate(inout acc, 10);
    let t: Token = Token.{ val: 7 };
    let moved_val: i64 = consume_token(t);
    if sum != 25 || acc != 25 || moved_val != 14 {
        return 1;
    }
    return 0;
}
""",
        )
        c_path = self.work / "cfg_flow_ok.c"
        bin_path = self.work / "cfg_flow_ok"

        emit = subprocess.run(
            [str(self.fermix1), str(src_path), str(c_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(emit.returncode, 0, msg=emit.stderr or emit.stdout)

        cc_proc = subprocess.run(
            [
                self.cc,
                self.c_std,
                "-O2",
                f"-I{RUNTIME_DIR}",
                str(c_path),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(cc_proc.returncode, 0, msg=cc_proc.stderr or cc_proc.stdout)

        run_proc = subprocess.run([str(bin_path)], capture_output=True, text=True)
        self.assertEqual(run_proc.returncode, 0, msg=run_proc.stderr or run_proc.stdout)

    def test_use_after_sink_rejected_in_branch(self) -> None:
        src_path = self.write_file(
            "cfg_sink_bad.fmx",
            """module cfg_sink_bad;

struct Resource {
    id: i64,
}

impl Drop for Resource {
    fn drop(sink self: Resource) {
        let _ = self.id;
    }
}

fn drop_res(sink r: Resource) -> i64 {
    return r.id;
}

fn bad_branch(flag: bool) -> i64 {
    let r: Resource = Resource.{ id: 9 };
    if flag {
        let _ = drop_res(r);
    }
    return drop_res(r);
}

fn main() -> i32 {
    let v: i64 = bad_branch(true);
    return if v == 9 { 0 } else { 1 };
}
""",
        )
        check = subprocess.run(
            [str(self.fermix1), "check", str(src_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(check.returncode, 0, msg="Expected use-after-sink diagnostic")


if __name__ == "__main__":
    unittest.main()
