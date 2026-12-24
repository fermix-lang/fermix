"""Tests for emit-tv --mode=cfg consuming the FcoreV2Module -> HirCfg lowering seam."""

from __future__ import annotations

import json
import subprocess
import unittest

from tests._stage1_harness import REPO_ROOT, Stage1TestCase

EMIT_TV_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "emit_tv.fmx"
HIR_CFG_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "hir_cfg.fmx"


class EmitTvFcoreV2CfgTests(Stage1TestCase):
    work_prefix = "fmx_emit_tv_v2_cfg_"
    need_stage1 = True

    def test_cfg_mode_routes_through_fcore_v2_lowering_seam(self) -> None:
        emit_tv_src = EMIT_TV_FMX.read_text(encoding="utf-8")
        self.assertIn("if mode == TV_MODE_CFG {", emit_tv_src)
        self.assertIn("emit_hir_cfg_tv_v3_module(tok_stream, src, ctx, in_path, out);", emit_tv_src)

        hir_src = HIR_CFG_FMX.read_text(encoding="utf-8")
        fn_start = hir_src.index("fn emit_hir_cfg_tv_v3_module(")
        fn_body = hir_src[fn_start : hir_src.index("\n}\n", fn_start) + 3]

        for marker in (
            "fcore_v2_build(toks, src, ctx)",
            "fc2_fn_has_body(v2, fid)",
            "hir_cfg_lower_fn_from_fcore_v2(",
            "hir_cfg_solve_and_emit_tv(inout g, out);",
            "hir_cfg_free(g);",
            "fc2_module_free(v2);",
        ):
            self.assertIn(marker, fn_body)
        self.assertNotIn("hir_bind_fn_params(inout g,", fn_body)
        self.assertNotIn("while tok_kind(toks, p) != TOK_EOF", fn_body)

    def test_emit_tv_cfg_json_branches_loops_deterministic(self) -> None:
        src_path = self.write_file(
            "cfg_witness_sample.fmx",
            """module cfg_witness_sample;

fn branch_and_loop(limit: i64, pick_fast: bool) -> i64 {
    var acc: i64 = 0;
    if pick_fast {
        return limit + 1;
    }
    var i: i64 = 0;
    while i < limit {
        i += 1;
        if i % 2 == 0 {
            continue;
        }
        acc += i;
    }
    return acc;
}

fn main() -> i32 {
    let v: i64 = branch_and_loop(6, false);
    return if v == 9 { 0 } else { 1 };
}
""",
        )

        def run_emit_cfg() -> tuple[str, dict]:
            proc = subprocess.run(
                [str(self.fermix1), "emit-tv", "--mode=cfg", str(src_path)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
            payload = json.loads(proc.stdout)
            return proc.stdout, payload

        raw_first, doc = run_emit_cfg()
        raw_second, _ = run_emit_cfg()

        self.assertEqual(raw_first, raw_second)
        self.assertEqual(doc.get("schema"), "fmx-tv-v3")
        self.assertEqual(doc.get("kind"), "cfg")

        fns = doc.get("functions", [])
        fn_names = [f.get("name") for f in fns]
        self.assertIn("branch_and_loop", fn_names)
        self.assertIn("main", fn_names)

        target = next(f for f in fns if f.get("name") == "branch_and_loop")
        self.assertEqual(target.get("entry"), 0)
        blocks = target.get("blocks", [])
        edges = [(b["id"], succ) for b in blocks for succ in b.get("succs", [])]
        self.assertGreaterEqual(len(blocks), 3, msg=f"Expected branch/loop blocks, got: {blocks}")
        self.assertGreaterEqual(len(edges), 2, msg=f"Expected branch/loop edges, got: {edges}")
        self.assertTrue(any(b.get("terminator") == "branch" for b in blocks))


if __name__ == "__main__":
    unittest.main()
