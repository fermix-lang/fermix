import os
import pathlib
import re
import sys
import unittest

TESTS_DIR = pathlib.Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _stage1_harness import EXE_SUFFIX, Stage1TestCase, run_cmd

REPO_ROOT = TESTS_DIR.parent
STAGE1_ENTRY = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
IR_INTERVALS = REPO_ROOT / "bootstrap" / "stage1" / "src" / "ir_intervals.fmx"
EMIT_C23_STMT = REPO_ROOT / "bootstrap" / "stage1" / "src" / "emit_c23_stmt.fmx"
FLATTEN_AUDIT = REPO_ROOT / "bootstrap" / "stage1" / "src" / "flatten_audit.fmx"

_SURVIVING_VIEWS = ("ir_match_view", "ir_interval_env_view", "ir_fn_view")
_PRUNED_SYMBOLS = (
    "IrIntervalView",
    "ir_interval_view",
    "IrContractView",
    "ir_contract_view",
    "IrExtraView",
    "ir_extra_view",
)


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


class TestIrIntervalsViewsContract(unittest.TestCase):
    def setUp(self):
        self.src = IR_INTERVALS.read_text(encoding="utf-8")

    def test_unused_views_are_pruned(self):
        for sym in _PRUNED_SYMBOLS:
            self.assertIsNone(
                re.search(rf"\b{re.escape(sym)}\b", self.src),
                f"Unused view symbol '{sym}' must be removed from ir_intervals.fmx",
            )

    def test_surviving_view_structs_have_valid_bool_first(self):
        expected_structs = {
            "IrMatchView": ["pub valid: bool", "pub lbrace_pos: i64", "pub match_kind: i64"],
            "IrIntervalEnvView": [
                "pub valid: bool",
                "pub name_pos: i64",
                "pub lo: i64",
                "pub hi: i64",
                "pub flags: i64",
            ],
            "IrFnView": ["pub valid: bool", "pub name_pos: i64"],
        }
        for name, fields in expected_structs.items():
            m = re.search(rf"pub struct {name}\s*\{{(.*?)\}}", self.src, re.DOTALL)
            self.assertIsNotNone(m, f"Missing struct {name}")
            body = m.group(1)
            for field in fields:
                self.assertIn(field, body, f"Missing field '{field}' in {name}")
            self.assertTrue(
                body.strip().startswith("pub valid: bool"),
                f"{name} must declare `pub valid: bool` first",
            )

    def test_view_accessors_fail_closed_with_le_zero_handle_check(self):
        accessors = [
            (
                "ir_match_view",
                "matches <= 0 || idx < 0 || idx >= n_matches",
                ["valid: false", "lbrace_pos: -1", "match_kind: -1"],
            ),
            (
                "ir_interval_env_view",
                "iv <= 0 || idx < 0 || idx >= n_iv",
                ["valid: false", "name_pos: -1", "lo: -1", "hi: -1", "flags: 0"],
            ),
            (
                "ir_fn_view",
                "itab.fns <= 0 || idx < 0 || idx >= itab.n_fns",
                ["valid: false", "name_pos: -1"],
            ),
        ]
        for fn_name, guard, sentinels in accessors:
            m = re.search(
                rf"pub fn {fn_name}\(.*?\)\s*->\s*\w+\s+using\s*\(FFI\)\s*\{{(.*?)\n\}}",
                self.src,
                re.DOTALL,
            )
            self.assertIsNotNone(m, f"Missing accessor {fn_name}")
            body = m.group(1)
            self.assertIn(guard, body, f"Missing <= 0 bounds guard in {fn_name}")
            for s in sentinels:
                self.assertIn(s, body, f"Missing OOB sentinel '{s}' in {fn_name}")

        lookup_m = re.search(
            r"fn core_lookup_match_kind\(.*?\)\s*->\s*i64\s+using\s*\(FFI\)\s*\{(.*?)\n\}",
            self.src,
            re.DOTALL,
        )
        self.assertIsNotNone(lookup_m, "Missing core_lookup_match_kind")
        self.assertIn(
            "matches <= 0 || n_matches <= 0",
            lookup_m.group(1),
            "core_lookup_match_kind must reject handle <= 0",
        )

    def test_migrated_callers_use_views_no_raw_reads(self):
        stripped = self.src
        for fn_name in _SURVIVING_VIEWS:
            stripped = re.sub(
                rf"pub fn {fn_name}\(.*?\)\s*->\s*\w+\s+using\s*\(FFI\)\s*\{{.*?\n\}}",
                "",
                stripped,
                flags=re.DOTALL,
            )

        raw_pattern = re.compile(
            r"fmx_ast_(?:tag|a|b|c)\(\s*(?:matches|iv|itab\.(?:matches|intervals|contracts|extras|fns))\s*,"
        )
        matches = raw_pattern.findall(stripped)
        self.assertEqual(matches, [], f"Found raw fmx_ast reads outside view accessors: {matches}")

        self.assertIn("ir_match_view(matches, n_matches, i)", self.src)
        self.assertIn("ir_interval_env_view(iv, n_iv, i)", self.src)
        self.assertIn("ir_interval_env_view(iv, n_iv, idx)", self.src)
        self.assertIn("ir_interval_env_view(iv, n_iv, ia)", self.src)
        self.assertIn("ir_interval_env_view(iv, n_iv, ib)", self.src)
        self.assertIn("ir_fn_view(itab, fi)", self.src)

    def test_external_callers_have_no_raw_itab_reads(self):
        raw_pattern = re.compile(
            r"fmx_ast_(?:tag|a|b|c)\(\s*(?:matches|intervals|contracts|extras|fns|itab\.\w+)\s*,"
        )
        for path in (EMIT_C23_STMT, FLATTEN_AUDIT):
            text = path.read_text(encoding="utf-8")
            self.assertEqual(
                raw_pattern.findall(text),
                [],
                f"Unexpected raw fmx_ast table read in {path.name}",
            )


class TestIrIntervalsViewsRuntime(Stage1TestCase):
    work_prefix = "fmx_ir_iv_views_"
    detect_c_std = True

    emitted_c_path: pathlib.Path
    emitted_c: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        out_c = cls.work / "stage1_ir_views.c"
        proc = run_cmd([str(cls.fermix1), "emit", str(STAGE1_ENTRY), str(out_c)])
        if proc.returncode != 0:
            raise AssertionError(
                f"Stage-1 emit failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
            )
        cls.emitted_c_path = out_c
        cls.emitted_c = out_c.read_text(encoding="utf-8")

    def test_view_accessors_fail_closed_and_roundtrip_runtime(self):
        emitted_c = self.emitted_c

        for sym in _PRUNED_SYMBOLS:
            self.assertNotIn(sym, emitted_c, f"Pruned symbol '{sym}' leaked into emitted Stage-1 C")

        match_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE IrMatchView ir_match_view("
        )
        env_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE IrIntervalEnvView ir_interval_env_view("
        )
        lookup_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE int64_t core_lookup_match_kind("
        )
        fn_view_fn = _extract_c_block(
            emitted_c, "static FMX_INLINE IrFnView ir_fn_view("
        )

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

static FMX_INLINE int64_t fmx_wrap_add_i64(int64_t a, int64_t b) {{
    return (int64_t)((uint64_t)a + (uint64_t)b);
}}

static const int64_t CORE_MATCH_PLAIN = 0;

typedef struct {{
    bool valid;
    int64_t lbrace_pos;
    int64_t match_kind;
}} IrMatchView;

typedef struct {{
    bool valid;
    int64_t name_pos;
    int64_t lo;
    int64_t hi;
    int64_t flags;
}} IrIntervalEnvView;

typedef struct {{
    bool valid;
    int64_t name_pos;
}} IrFnView;

typedef struct {{
    int64_t fns;
    int64_t n_fns;
}} IrIntervalTables;

FMX_MAYBE_UNUSED {match_fn}

FMX_MAYBE_UNUSED {env_fn}

FMX_MAYBE_UNUSED {lookup_fn}

FMX_MAYBE_UNUSED {fn_view_fn}

int main(void) {{
    /* Arena handle 0 and negative handles must fail closed */
    IrMatchView m0 = ir_match_view(0, 1, 0);
    assert(!m0.valid && m0.lbrace_pos == -1 && m0.match_kind == -1);
    IrMatchView mn = ir_match_view(-3, 1, 0);
    assert(!mn.valid && mn.lbrace_pos == -1 && mn.match_kind == -1);

    IrIntervalEnvView e0 = ir_interval_env_view(0, 1, 0);
    assert(!e0.valid && e0.name_pos == -1 && e0.lo == -1 && e0.hi == -1 && e0.flags == 0);
    IrIntervalEnvView en = ir_interval_env_view(-1, 1, 0);
    assert(!en.valid && en.name_pos == -1 && en.lo == -1 && en.hi == -1 && en.flags == 0);

    IrIntervalTables t0 = {{ .fns = 0, .n_fns = 1 }};
    IrFnView f0 = ir_fn_view(&t0, 0);
    assert(!f0.valid && f0.name_pos == -1);
    IrIntervalTables tn = {{ .fns = -2, .n_fns = 1 }};
    IrFnView fn_neg = ir_fn_view(&tn, 0);
    assert(!fn_neg.valid && fn_neg.name_pos == -1);

    /* core_lookup_match_kind fails closed on handle 0 and negative handle */
    assert(core_lookup_match_kind(0, 1, 10) == CORE_MATCH_PLAIN);
    assert(core_lookup_match_kind(-1, 1, 10) == CORE_MATCH_PLAIN);

    /* Live arena round-trip + OOB index checks */
    int64_t matches = fmx_ast_new();
    assert(matches > 0);
    fmx_ast_push(matches, 42, 7, 0, 0);
    IrMatchView mv_ok = ir_match_view(matches, 1, 0);
    assert(mv_ok.valid && mv_ok.lbrace_pos == 42 && mv_ok.match_kind == 7);
    IrMatchView mv_lo = ir_match_view(matches, 1, -1);
    assert(!mv_lo.valid && mv_lo.lbrace_pos == -1 && mv_lo.match_kind == -1);
    IrMatchView mv_hi = ir_match_view(matches, 1, 1);
    assert(!mv_hi.valid && mv_hi.lbrace_pos == -1 && mv_hi.match_kind == -1);
    assert(core_lookup_match_kind(matches, 1, 42) == 7);
    assert(core_lookup_match_kind(matches, 1, 99) == CORE_MATCH_PLAIN);

    int64_t iv = fmx_ast_new();
    assert(iv > 0);
    fmx_ast_push(iv, 11, 2, 10, 3);
    IrIntervalEnvView ev_ok = ir_interval_env_view(iv, 1, 0);
    assert(ev_ok.valid && ev_ok.name_pos == 11 && ev_ok.lo == 2 && ev_ok.hi == 10 && ev_ok.flags == 3);
    IrIntervalEnvView ev_hi = ir_interval_env_view(iv, 1, 1);
    assert(!ev_hi.valid && ev_hi.name_pos == -1 && ev_hi.lo == -1 && ev_hi.hi == -1 && ev_hi.flags == 0);

    int64_t fns = fmx_ast_new();
    assert(fns > 0);
    fmx_ast_push(fns, 55, 0, 0, 0);
    IrIntervalTables itab = {{ .fns = fns, .n_fns = 1 }};
    IrFnView fv_ok = ir_fn_view(&itab, 0);
    assert(fv_ok.valid && fv_ok.name_pos == 55);
    IrFnView fv_hi = ir_fn_view(&itab, 1);
    assert(!fv_hi.valid && fv_hi.name_pos == -1);

    return 0;
}}
"""
        c_path = self.write_file("ir_intervals_views_harness.c", harness_c)
        self.compile_and_run_c(
            "ir_intervals_views_harness",
            c_path,
            link_runtime=True,
            sanitize=None,
            extra_cflags=("-pipe", "-Wno-unused-const-variable", "-Wno-unused-function"),
            expected_rc=0,
        )

    def _ensure_rebuilt_stage1(self) -> pathlib.Path:
        rebuilt_bin = self.work / f"fermix1_rebuilt{EXE_SUFFIX}"
        if rebuilt_bin.is_file():
            return rebuilt_bin
        out_c = self.emitted_c_path
        cmd = [
            self.cc,
            self.c_std,
            "-O2",
            "-pipe",
            "-fwrapv",
            f"-I{REPO_ROOT / 'runtime'}",
            str(out_c),
            str(REPO_ROOT / "runtime" / "fermix_std.c"),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(rebuilt_bin),
        ]
        cc_res = run_cmd(cmd)
        self.assertEqual(
            cc_res.returncode,
            0,
            f"Rebuilt Stage-1 compile failed:\n{cc_res.stdout}\n{cc_res.stderr}",
        )
        return rebuilt_bin

    def test_rebuilt_stage1_compiles_interval_and_const_match_program(self):
        # Compile the emitted Stage-1 C into a live compiler binary and run it
        # on a representative interval-guard + const-match program.
        rebuilt_bin = self._ensure_rebuilt_stage1()

        prog_src = """
fn classify(x: i64) -> i64 {
    return match x {
        0 => 10,
        1 => 20,
        _ => 30,
    };
}

fn clamp_idx(i: i64, n: i64) -> i64 {
    if n <= 0 {
        return 0;
    }
    if i < 0 {
        return 0;
    }
    if i >= n {
        return n - 1;
    }
    return i;
}

pub fn main() -> i32 {
    let a: i64 = classify(0);
    let b: i64 = classify(1);
    let c: i64 = classify(5);
    let idx: i64 = clamp_idx(7, 4);
    if a == 10 && b == 20 && c == 30 && idx == 3 {
        return 0;
    }
    return 1;
}
"""
        fmx_path = self.write_file("interval_match_sample.fmx", prog_src)
        chk = run_cmd([str(rebuilt_bin), "check", str(fmx_path)])
        self.assertEqual(
            chk.returncode,
            0,
            f"rebuilt stage1 check failed:\n{chk.stdout}\n{chk.stderr}",
        )
        em_c = self.work / "interval_match_sample.c"
        em = run_cmd([str(rebuilt_bin), "emit", str(fmx_path), str(em_c)])
        self.assertEqual(
            em.returncode,
            0,
            f"rebuilt stage1 emit failed:\n{em.stdout}\n{em.stderr}",
        )
        self.compile_and_run_c(
            "interval_match_sample",
            em_c,
            link_runtime=True,
            sanitize=None,
            extra_cflags=("-pipe",),
            expected_rc=0,
        )

    def test_slice_len_le_int64_max_does_not_wrap(self):
        self.assertIn(
            "else if cop == TOK_LE && n5 >= 0 && n5 < CORE_BV64_MAX",
            IR_INTERVALS.read_text(encoding="utf-8"),
            "ir_assume_early_exit_disj_eid must guard n5 < CORE_BV64_MAX before computing n5 + 1",
        )
        rebuilt_bin = self._ensure_rebuilt_stage1()
        prog_src = """\
fn check_max_le(s: [i64]) -> i64 {
    if s.len <= 9223372036854775807 {
        return 0;
    }
    return s[0];
}

pub fn main() -> i32 {
    let arr: [i64; 1] = [42];
    if check_max_le(arr[0..1]) == 0 {
        return 0;
    }
    return 1;
}
"""
        fmx_path = self.write_file("interval_le_max.fmx", prog_src)
        chk = run_cmd([str(rebuilt_bin), "check", str(fmx_path)])
        self.assertEqual(
            chk.returncode,
            0,
            f"rebuilt stage1 check failed:\n{chk.stdout}\n{chk.stderr}",
        )
        em_c = self.work / "interval_le_max.c"
        em = run_cmd([str(rebuilt_bin), "emit", str(fmx_path), str(em_c)])
        self.assertEqual(
            em.returncode,
            0,
            f"rebuilt stage1 emit failed:\n{em.stdout}\n{em.stderr}",
        )
        self.compile_and_run_c(
            "interval_le_max",
            em_c,
            link_runtime=True,
            sanitize=None,
            extra_cflags=("-pipe",),
            expected_rc=0,
        )


if __name__ == "__main__":
    unittest.main()
