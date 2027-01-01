import pathlib
import re
import sys
import unittest

TESTS_DIR = pathlib.Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _stage1_harness import Stage1TestCase, run_cmd

REPO_ROOT = TESTS_DIR.parent
STAGE1_ENTRY = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
IR_CLOSURES_PATH = REPO_ROOT / "bootstrap" / "stage1" / "src" / "ir_closures.fmx"


def _extract_fn_body(source: str, fn_name: str) -> str:
    match = re.search(
        rf"^(?:pub\s+)?fn\s+{re.escape(fn_name)}\s*\(.*?^\}}",
        source,
        re.MULTILINE | re.DOTALL,
    )
    if match is None:
        raise AssertionError(f"Function {fn_name} not found in ir_closures.fmx")
    return match.group(0)


def _extract_c_block(text: str, marker: str) -> str:
    pos = 0
    while True:
        start = text.find(marker, pos)
        if start < 0:
            raise AssertionError(f"Could not find definition for marker in emitted C: {marker}")
        semi = text.find(";", start)
        brace = text.find("{", start)
        if brace < 0:
            raise AssertionError(f"Could not find opening brace after: {marker}")
        if semi >= 0 and semi < brace:
            pos = start + len(marker)
            continue
        depth = 0
        for idx in range(brace, len(text)):
            ch = text[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : idx + 1]
        raise AssertionError(f"Unterminated brace block after: {marker}")


class TestIrClosuresViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = IR_CLOSURES_PATH.read_text(encoding="utf-8")

    def test_view_structs_have_valid_bool_first(self) -> None:
        expected_structs = [
            "IrParamEntryView",
            "IrLocalEntryView",
            "IrDeclView",
            "IrConstEvalView",
        ]
        for struct_name in expected_structs:
            match = re.search(
                rf"pub struct {re.escape(struct_name)}\s*\{{\s*pub valid: bool,",
                self.source,
                re.DOTALL,
            )
            self.assertIsNotNone(
                match,
                f"{struct_name} must be pub struct with `pub valid: bool` as first field",
            )

    def test_view_accessors_fail_closed_with_sentinels(self) -> None:
        param_body = _extract_fn_body(self.source, "ir_param_entry_view")
        self.assertIn("if arena <= 0 || idx < 0 || idx >= count", param_body)
        self.assertIn("valid: false", param_body)
        self.assertIn("flags: 0", param_body)
        self.assertIn("name_pos: -1", param_body)
        self.assertIn("type_pos: -1", param_body)
        self.assertIn("end_pos: -1", param_body)

        local_body = _extract_fn_body(self.source, "ir_local_entry_view")
        self.assertIn("if arena <= 0 || idx < 0 || idx >= count", local_body)
        self.assertIn("valid: false", local_body)
        self.assertIn("flag: 0", local_body)
        self.assertIn("name_pos: -1", local_body)
        self.assertIn("type_pos: -1", local_body)

        decl_body = _extract_fn_body(self.source, "ir_decl_view")
        self.assertIn("if v2.decls <= 0 || idx < 0 || idx >= v2.n_decls", decl_body)
        self.assertIn("valid: false", decl_body)
        self.assertIn("kind: -1", decl_body)
        self.assertIn("pos_a: -1", decl_body)
        self.assertIn("name_pos: -1", decl_body)
        self.assertIn("flags: 0", decl_body)

        const_body = _extract_fn_body(self.source, "ir_const_eval_view")
        self.assertIn("if arena <= 0 || idx < 0 || idx >= fmx_ast_len(arena)", const_body)
        self.assertIn("valid: false", const_body)
        self.assertIn("ok_flag: 0", const_body)
        self.assertIn("val: 0", const_body)
        self.assertIn("end_pos: -1", const_body)

    def test_migrated_functions_have_no_raw_fmx_ast_reads(self) -> None:
        raw_read_re = re.compile(r"\bfmx_ast_(?:tag|a|b|c|get)\s*\(")
        migrated_fns = [
            "core_fn_type_param_at",
            "core_collect_closures_in_expr",
            "core_collect_closures_in_block",
            "core_collect_module_closures_v2",
            "core_v2_is_declared_struct",
            "core_validate_module_exprs",
            "core_validate_expr_span",
        ]
        for fn_name in migrated_fns:
            body = _extract_fn_body(self.source, fn_name)
            matches = raw_read_re.findall(body)
            self.assertEqual(
                matches,
                [],
                f"{fn_name} still contains raw fmx_ast_ reads: {matches}",
            )

    def test_migrated_functions_use_views(self) -> None:
        self.assertIn("ir_param_entry_view(", _extract_fn_body(self.source, "core_fn_type_param_at"))
        expr_body = _extract_fn_body(self.source, "core_collect_closures_in_expr")
        self.assertIn("ir_param_entry_view(", expr_body)
        self.assertIn("ir_local_entry_view(", expr_body)
        self.assertIn("ir_local_entry_view(", _extract_fn_body(self.source, "core_collect_closures_in_block"))
        self.assertIn("ir_param_entry_view(", _extract_fn_body(self.source, "core_collect_module_closures_v2"))
        self.assertIn("ir_decl_view(", _extract_fn_body(self.source, "core_v2_is_declared_struct"))
        validate_body = _extract_fn_body(self.source, "core_validate_module_exprs")
        self.assertIn("ir_param_entry_view(", validate_body)
        self.assertIn("ir_const_eval_view(", validate_body)
        self.assertIn("ir_param_entry_view(", _extract_fn_body(self.source, "core_validate_expr_span"))


class TestIrClosuresViewsRuntime(Stage1TestCase):
    work_prefix = "fmx_ir_cl_views_"
    detect_c_std = True

    emitted_c_path: pathlib.Path
    emitted_c: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        out_c = cls.work / "stage1_ir_closures_views.c"
        proc = run_cmd([str(cls.fermix1), "emit", str(STAGE1_ENTRY), str(out_c)])
        if proc.returncode != 0:
            raise AssertionError(
                f"Stage-1 emit failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
            )
        cls.emitted_c_path = out_c
        cls.emitted_c = out_c.read_text(encoding="utf-8")

    def test_view_accessors_fail_closed_and_roundtrip_runtime(self) -> None:
        emitted_c = self.emitted_c

        param_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE IrParamEntryView ir_param_entry_view("
        )
        local_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE IrLocalEntryView ir_local_entry_view("
        )
        decl_kind_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE int64_t fc2_decl_kind_at("
        )
        decl_start_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE int64_t fc2_decl_start_pos("
        )
        decl_aux_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE int64_t fc2_decl_aux_pos("
        )
        decl_flags_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE int64_t fc2_decl_flags("
        )
        decl_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE IrDeclView ir_decl_view("
        )
        const_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE IrConstEvalView ir_const_eval_view("
        )

        self.assertIn("fmx_ast_len(", const_fn)

        harness_c = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include "fermix_std.h"

#ifndef FMX_MAYBE_UNUSED
#if defined(__GNUC__) || defined(__clang__)
#define FMX_MAYBE_UNUSED __attribute__((unused))
#else
#define FMX_MAYBE_UNUSED
#endif
#endif
#ifndef FMX_INLINE
#define FMX_INLINE inline
#endif
#ifndef FMX_RESTRICT
#define FMX_RESTRICT restrict
#endif

typedef struct {{
    bool valid;
    int64_t flags;
    int64_t name_pos;
    int64_t type_pos;
    int64_t end_pos;
}} IrParamEntryView;

typedef struct {{
    bool valid;
    int64_t flag;
    int64_t name_pos;
    int64_t type_pos;
}} IrLocalEntryView;

typedef struct {{
    bool valid;
    int64_t kind;
    int64_t pos_a;
    int64_t name_pos;
    int64_t flags;
}} IrDeclView;

typedef struct {{
    bool valid;
    int64_t ok_flag;
    int64_t val;
    int64_t end_pos;
}} IrConstEvalView;

typedef struct {{
    int64_t decls;
    int64_t n_decls;
}} FcoreV2Module;

FMX_MAYBE_UNUSED {param_fn}

FMX_MAYBE_UNUSED {local_fn}

FMX_MAYBE_UNUSED {decl_kind_fn}

FMX_MAYBE_UNUSED {decl_start_fn}

FMX_MAYBE_UNUSED {decl_aux_fn}

FMX_MAYBE_UNUSED {decl_flags_fn}

FMX_MAYBE_UNUSED {decl_fn}

FMX_MAYBE_UNUSED {const_fn}

int main(void) {{
    /* Arena handle 0 and negative handles must fail closed */
    IrParamEntryView p0 = ir_param_entry_view(0, 1, 0);
    assert(!p0.valid && p0.flags == 0 && p0.name_pos == -1 && p0.type_pos == -1 && p0.end_pos == -1);
    IrParamEntryView pn = ir_param_entry_view(-3, 1, 0);
    assert(!pn.valid && pn.flags == 0 && pn.name_pos == -1 && pn.type_pos == -1 && pn.end_pos == -1);

    IrLocalEntryView l0 = ir_local_entry_view(0, 1, 0);
    assert(!l0.valid && l0.flag == 0 && l0.name_pos == -1 && l0.type_pos == -1);
    IrLocalEntryView ln = ir_local_entry_view(-2, 1, 0);
    assert(!ln.valid && ln.flag == 0 && ln.name_pos == -1 && ln.type_pos == -1);

    FcoreV2Module v2_0 = {{ .decls = 0, .n_decls = 1 }};
    IrDeclView d0 = ir_decl_view(&v2_0, 0);
    assert(!d0.valid && d0.kind == -1 && d0.pos_a == -1 && d0.name_pos == -1 && d0.flags == 0);
    FcoreV2Module v2_n = {{ .decls = -1, .n_decls = 1 }};
    IrDeclView dn = ir_decl_view(&v2_n, 0);
    assert(!dn.valid && dn.kind == -1 && dn.pos_a == -1 && dn.name_pos == -1 && dn.flags == 0);

    IrConstEvalView c0 = ir_const_eval_view(0, 0);
    assert(!c0.valid && c0.ok_flag == 0 && c0.val == 0 && c0.end_pos == -1);
    IrConstEvalView cn = ir_const_eval_view(-5, 0);
    assert(!cn.valid && cn.ok_flag == 0 && cn.val == 0 && cn.end_pos == -1);

    /* Live arena round-trip + negative idx + OOB checks */
    int64_t params = fmx_ast_new();
    assert(params > 0);
    fmx_ast_push(params, 7, 10, 12, 15);
    IrParamEntryView pv_ok = ir_param_entry_view(params, 1, 0);
    assert(pv_ok.valid && pv_ok.flags == 7 && pv_ok.name_pos == 10 && pv_ok.type_pos == 12 && pv_ok.end_pos == 15);
    IrParamEntryView pv_lo = ir_param_entry_view(params, 1, -1);
    assert(!pv_lo.valid && pv_lo.flags == 0 && pv_lo.name_pos == -1 && pv_lo.type_pos == -1 && pv_lo.end_pos == -1);
    IrParamEntryView pv_hi = ir_param_entry_view(params, 1, 1);
    assert(!pv_hi.valid && pv_hi.flags == 0 && pv_hi.name_pos == -1 && pv_hi.type_pos == -1 && pv_hi.end_pos == -1);
    fmx_ast_free(params);

    int64_t locals = fmx_ast_new();
    assert(locals > 0);
    fmx_ast_push(locals, 1, 20, 22, 0);
    IrLocalEntryView lv_ok = ir_local_entry_view(locals, 1, 0);
    assert(lv_ok.valid && lv_ok.flag == 1 && lv_ok.name_pos == 20 && lv_ok.type_pos == 22);
    IrLocalEntryView lv_lo = ir_local_entry_view(locals, 1, -1);
    assert(!lv_lo.valid && lv_lo.flag == 0 && lv_lo.name_pos == -1 && lv_lo.type_pos == -1);
    IrLocalEntryView lv_hi = ir_local_entry_view(locals, 1, 1);
    assert(!lv_hi.valid && lv_hi.flag == 0 && lv_hi.name_pos == -1 && lv_hi.type_pos == -1);
    fmx_ast_free(locals);

    int64_t decls = fmx_ast_new();
    assert(decls > 0);
    fmx_ast_push(decls, 3, 30, 31, 9);
    FcoreV2Module v2 = {{ .decls = decls, .n_decls = 1 }};
    IrDeclView dv_ok = ir_decl_view(&v2, 0);
    assert(dv_ok.valid && dv_ok.kind == 3 && dv_ok.pos_a == 30 && dv_ok.name_pos == 31 && dv_ok.flags == 9);
    IrDeclView dv_lo = ir_decl_view(&v2, -1);
    assert(!dv_lo.valid && dv_lo.kind == -1 && dv_lo.pos_a == -1 && dv_lo.name_pos == -1 && dv_lo.flags == 0);
    IrDeclView dv_hi = ir_decl_view(&v2, 1);
    assert(!dv_hi.valid && dv_hi.kind == -1 && dv_hi.pos_a == -1 && dv_hi.name_pos == -1 && dv_hi.flags == 0);
    fmx_ast_free(decls);

    /* IrConstEvalView must fail closed at idx == fmx_ast_len(arena) so -1 from fmx_ast_tag never looks valid */
    int64_t const_arena = fmx_ast_new();
    assert(const_arena > 0);
    assert(fmx_ast_len(const_arena) == 0);
    IrConstEvalView cv_empty = ir_const_eval_view(const_arena, 0);
    assert(!cv_empty.valid && cv_empty.ok_flag == 0 && cv_empty.ok_flag != -1 && cv_empty.val == 0 && cv_empty.end_pos == -1);

    fmx_ast_push(const_arena, 1, 42, 99, 0);
    assert(fmx_ast_len(const_arena) == 1);
    IrConstEvalView cv_ok = ir_const_eval_view(const_arena, 0);
    assert(cv_ok.valid && cv_ok.ok_flag == 1 && cv_ok.val == 42 && cv_ok.end_pos == 99);
    IrConstEvalView cv_lo = ir_const_eval_view(const_arena, -1);
    assert(!cv_lo.valid && cv_lo.ok_flag == 0 && cv_lo.ok_flag != -1 && cv_lo.val == 0 && cv_lo.end_pos == -1);
    IrConstEvalView cv_oob = ir_const_eval_view(const_arena, fmx_ast_len(const_arena));
    assert(!cv_oob.valid && cv_oob.ok_flag == 0 && cv_oob.ok_flag != -1 && cv_oob.val == 0 && cv_oob.end_pos == -1);
    assert(fmx_ast_tag(const_arena, fmx_ast_len(const_arena)) == -1);
    fmx_ast_free(const_arena);

    return 0;
}}
"""
        c_path = self.write_file("ir_closures_views_harness.c", harness_c)
        self.compile_and_run_c(
            "ir_closures_views_harness",
            c_path,
            link_runtime=True,
            sanitize=None,
            extra_cflags=("-pipe", "-Wno-unused-const-variable", "-Wno-unused-function"),
            expected_rc=0,
        )


if __name__ == "__main__":
    unittest.main()
