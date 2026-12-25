"""Monotonic TokView ratchet gate and F-Core v2 statement IR unit tests (Slice 2).

Prevents C23 emitter modules from regressing back to token-view scanning while
Thin C23 Backend slices migrate statement and control-flow lowering onto
`bootstrap/stage1/src/fcore_v2_stmt.fmx`.
"""

from __future__ import annotations

import os
import re
import subprocess
import unittest

try:
    from tests._stage1_harness import REPO_ROOT, Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT, Stage1TestCase

SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"
STMT_IR_PATH = SRC_DIR / "fcore_v2_stmt.fmx"

# Exact baseline counts of `*TokView` references per C23 emitter module.
# Future Thin C23 Backend PRs may only lower these ceilings toward 0.
TOKVIEW_CEILINGS: dict[str, tuple[str, int]] = {
    "emit_c23.fmx": ("C23TokView", 0),
    "emit_c23_stmt.fmx": ("C23TokView", 0),
    "emit_c23_types.fmx": ("C23TokView", 0),
    "emit_c23_bounds.fmx": ("C23TokView", 0),
    "emit_async.fmx": ("AsyncTokView", 0),
}

EXPECTED_STMT_KINDS: dict[str, int] = {
    "FC2_STMT_LET": 1,
    "FC2_STMT_ASSIGN": 2,
    "FC2_STMT_IF": 3,
    "FC2_STMT_WHILE": 4,
    "FC2_STMT_RETURN": 5,
    "FC2_STMT_BREAK": 6,
    "FC2_STMT_CONTINUE": 7,
    "FC2_STMT_DEFER": 8,
    "FC2_STMT_EXPR": 9,
    "FC2_STMT_BLOCK": 10,
}

_TOKS_WORD_RE = re.compile(r"\btoks\b")
_ANY_TOKVIEW_RE = re.compile(r"\b\w*TokView\b")


def _count_symbol(filename: str, symbol: str) -> int:
    text = (SRC_DIR / filename).read_text(encoding="utf-8")
    return len(re.findall(rf"\b{re.escape(symbol)}\b", text))


class TestC23TokViewRatchet(unittest.TestCase):
    def test_c23_tokview_counts_do_not_increase(self) -> None:
        total = 0
        total_ceiling = 0
        for filename, (symbol, ceiling) in TOKVIEW_CEILINGS.items():
            path = SRC_DIR / filename
            self.assertTrue(path.is_file(), f"Missing emitter file: {path}")
            count = _count_symbol(filename, symbol)
            total += count
            total_ceiling += ceiling
            self.assertLessEqual(
                count,
                ceiling,
                (
                    f"`{symbol}` count increased in {filename}: "
                    f"{count} > ceiling {ceiling}. "
                    "Route new C23 lowering through fcore_v2_stmt / FcoreV2Module."
                ),
            )
        self.assertLessEqual(total, total_ceiling)

    def test_fcore_v2_stmt_kinds_and_purity(self) -> None:
        self.assertTrue(STMT_IR_PATH.is_file(), f"Missing {STMT_IR_PATH}")
        src = STMT_IR_PATH.read_text(encoding="utf-8")
        for name, expected_id in EXPECTED_STMT_KINDS.items():
            m = re.search(rf"^const {name}: i64 = (\d+);", src, re.MULTILINE)
            self.assertIsNotNone(m, f"Missing statement kind constant: {name}")
            self.assertEqual(int(m.group(1)), expected_id, f"ID mismatch for {name}")
        self.assertEqual(
            len(_TOKS_WORD_RE.findall(src)),
            0,
            "fcore_v2_stmt.fmx must contain zero raw `toks` references",
        )
        self.assertEqual(
            len(_ANY_TOKVIEW_RE.findall(src)),
            0,
            "fcore_v2_stmt.fmx must contain zero `*TokView` references",
        )


class TestFcoreV2StmtExecution(Stage1TestCase):
    work_prefix = "fermix_fcore_v2_stmt_"

    def test_lower_verify_and_emit_c23_structured_stmts(self) -> None:
        harness = self.write_file(
            "stmt_ir_driver.fmx",
            r"""module stmt_ir_driver;

import runtime;
import fcore_v2_stmt;

fn main() -> i32 using (FFI) {
    var a: Fc2StmtArena = fc2_stmt_arena_new();

    let s_acc: StmtSymId = fc2_stmt_intern_sym(inout a, "acc");
    let s_i: StmtSymId = fc2_stmt_intern_sym(inout a, "i");
    let s_lim: StmtSymId = fc2_stmt_intern_sym(inout a, "lim");
    let t_i64: StmtTypeRef = fc2_stmt_intern_type(inout a, "int64_t");

    let e_zero: StmtExprRef = fc2_stmt_intern_expr(inout a, "0");
    let e_five: StmtExprRef = fc2_stmt_intern_expr(inout a, "5");
    let e_lt: StmtExprRef = fc2_stmt_intern_expr(inout a, "i < lim");
    let e_inc: StmtExprRef = fc2_stmt_intern_expr(inout a, "i + 1");
    let e_even: StmtExprRef = fc2_stmt_intern_expr(inout a, "i == 2");
    let e_stop: StmtExprRef = fc2_stmt_intern_expr(inout a, "i == 4");
    let e_add: StmtExprRef = fc2_stmt_intern_expr(inout a, "acc + i");
    let e_acc: StmtExprRef = fc2_stmt_intern_expr(inout a, "acc");
    let e_noop: StmtExprRef = fc2_stmt_intern_expr(inout a, "(void)acc");

    // if (i == 2) { i = i + 1; continue; }
    let s_inc_i: StmtId = fc2_stmt_push_assign(inout a, s_i, e_inc);
    let s_cont: StmtId = fc2_stmt_push_continue(inout a);
    let b_cont_start: i64 = fc2_stmt_block_begin(a);
    fc2_stmt_block_add(inout a, s_inc_i);
    fc2_stmt_block_add(inout a, s_cont);
    let b_cont: BlockId = fc2_stmt_block_commit(inout a, b_cont_start);
    let s_if_cont: StmtId = fc2_stmt_push_if(inout a, e_even, b_cont, block_id_none());

    // if (i == 4) { break; } else { acc = acc + i; }
    let s_brk: StmtId = fc2_stmt_push_break(inout a);
    let b_brk_start: i64 = fc2_stmt_block_begin(a);
    fc2_stmt_block_add(inout a, s_brk);
    let b_brk: BlockId = fc2_stmt_block_commit(inout a, b_brk_start);

    let s_add_acc: StmtId = fc2_stmt_push_assign(inout a, s_acc, e_add);
    let b_else_start: i64 = fc2_stmt_block_begin(a);
    fc2_stmt_block_add(inout a, s_add_acc);
    let b_else: BlockId = fc2_stmt_block_commit(inout a, b_else_start);
    let s_if_brk: StmtId = fc2_stmt_push_if(inout a, e_stop, b_brk, b_else);

    // while (i < lim) { if_cont; if_brk; i = i + 1; }
    let b_loop_start: i64 = fc2_stmt_block_begin(a);
    fc2_stmt_block_add(inout a, s_if_cont);
    fc2_stmt_block_add(inout a, s_if_brk);
    fc2_stmt_block_add(inout a, s_inc_i);
    let b_loop: BlockId = fc2_stmt_block_commit(inout a, b_loop_start);
    let s_while: StmtId = fc2_stmt_push_while(inout a, e_lt, b_loop);

    // Top-level statements lowered via fc2_stmt_lower_block
    let s_let_acc: StmtId = fc2_stmt_push_let(inout a, s_acc, t_i64, e_zero, true);
    let s_let_i: StmtId = fc2_stmt_push_let(inout a, s_i, t_i64, e_zero, true);
    let s_let_lim: StmtId = fc2_stmt_push_let(inout a, s_lim, t_i64, e_five, false);
    let s_expr: StmtId = fc2_stmt_push_expr(inout a, e_noop);
    let s_defer: StmtId = fc2_stmt_push_defer(inout a, s_expr);
    let s_ret: StmtId = fc2_stmt_push_return(inout a, e_acc);

    let src_list: i64 = fmx_ast_new();
    fmx_ast_push(src_list, s_let_acc.idx, 0, 0, 0);
    fmx_ast_push(src_list, s_let_i.idx, 0, 0, 0);
    fmx_ast_push(src_list, s_let_lim.idx, 0, 0, 0);
    fmx_ast_push(src_list, -1, 0, 0, 0);
    fmx_ast_push(src_list, s_while.idx, 0, 0, 0);
    fmx_ast_push(src_list, s_defer.idx, 0, 0, 0);
    fmx_ast_push(src_list, s_ret.idx, 0, 0, 0);

    let root_blk: BlockId = fc2_stmt_lower_block(inout a, src_list, 0, 7);
    fmx_ast_free(src_list);

    if !fc2_stmt_verify(a) {
        puts("VERIFY_FAILED");
        fc2_stmt_arena_free(a);
        return 1;
    }

    let out: i64 = fmx_str_new();
    fmx_str_push_cstr(out, "#include <stdint.h>\nint64_t demo(void) {\n");
    if !fc2_stmt_emit_block_c23(a, root_blk, out, 1, 0) {
        puts("EMIT_FAILED");
        fmx_str_free(out);
        fc2_stmt_arena_free(a);
        return 2;
    }
    fmx_str_push_cstr(out, "}\n");
    puts(fmx_str_as_cstr(out));
    fmx_str_free(out);
    fc2_stmt_arena_free(a);
    return 0;
}
""",
        )
        # Copy fcore_v2_stmt.fmx and runtime.fmx alongside the driver so Stage-1 resolves imports.
        (self.work / "runtime.fmx").write_text(
            (SRC_DIR / "runtime.fmx").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        (self.work / "fcore_v2_stmt.fmx").write_text(
            STMT_IR_PATH.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        out_c = self.work / "stmt_ir_driver.c"
        out_bin = self.work / "stmt_ir_driver"
        p_emit = self.run_fmx("emit", str(harness), str(out_c))
        self.assertEqual(
            p_emit.returncode, 0, f"Stage-1 emit failed:\n{p_emit.stdout}\n{p_emit.stderr}"
        )
        cc = os.environ.get("CC", "gcc")
        std_c = REPO_ROOT / "runtime" / "fermix_std.c"
        p_cc = subprocess.run(
            [cc, "-std=c23", "-O2", *([] if os.name == "nt" else ["-pthread"]), "-o", str(out_bin), str(out_c), str(std_c)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p_cc.returncode, 0, f"C23 compile failed:\n{p_cc.stderr}")
        p_run = subprocess.run([str(out_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(p_run.returncode, 0, f"driver failed:\n{p_run.stdout}\n{p_run.stderr}")
        emitted_c = p_run.stdout
        for snippet in (
            "int64_t acc = 0;",
            "int64_t i = 0;",
            "const int64_t lim = 5;",
            "while (i < lim) {",
            "if (i == 2) {",
            "continue;",
            "} else {",
            "break;",
            "acc = acc + i;",
            "i = i + 1;",
            "/* defer */",
            "(void)acc;",
            "return acc;",
        ):
            self.assertIn(snippet, emitted_c, f"Missing {snippet!r} in:\n{emitted_c}")

        # Compile and execute the emitted C23 demo() function:
        # i=0 -> acc=0; i=1 -> acc=1; i=2 -> continue; i=3 -> acc=4; i=4 -> break => returns 4.
        wrapper_c = self.work / "emitted_demo.c"
        wrapper_bin = self.work / "emitted_demo"
        wrapper_c.write_text(
            emitted_c + "\nint main(void) { return (int)(demo() == 4 ? 0 : 1); }\n",
            encoding="utf-8",
        )
        p_wcc = subprocess.run(
            [cc, "-std=c23", "-Wall", "-Wextra", "-Werror", "-o", str(wrapper_bin), str(wrapper_c)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p_wcc.returncode, 0, f"Emitted C23 failed -Werror:\n{p_wcc.stderr}")
        p_wrun = subprocess.run([str(wrapper_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(p_wrun.returncode, 0, "Emitted C23 demo() returned unexpected result")


if __name__ == "__main__":
    unittest.main()
