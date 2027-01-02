#!/usr/bin/env python3
"""New Syntax Gate: enforce strict non-increasing high-water marks on flat
token-stream scans (`tok_is_kw`, `skip_balanced`/`pb_skip_balanced`, `tok_kind`)
and source-to-source desugar passes (`desugar_*_src`) across all Stage-1
emitters (`emit_*.fmx`), checkers (`checker*.fmx`), `loader.fmx`, and the
7 downstream IR/lowering/audit modules (`abi_ir.fmx`, `flatten_audit.fmx`,
`ir_closures.fmx`, `ir_const.fmx`, `ir_facts.fmx`, `ir_intervals.fmx`,
`lowering.fmx`).

Anti-laundering enforcement (fail-closed):
- Blocks new raw token-stream `fmx_ast_tag(...)` calls beyond frozen legacy
  limits (`RAW_TOK_TAG_LIMITS`).
- Blocks raising call-site counts of legacy token-scan wrappers
  (`core_skip_balanced`, `cap_is_kw`, `cty_tok_is`, `cty_skip_group`,
  `ecb_is_kw`, `ec_tok_eq_cstr`) beyond frozen `LEGACY_WRAPPER_CALL_LIMITS`.
- Blocks defining any new local token-scan wrapper/alias (`fmx_ast_tag`
  passthrough, `tok_is_kw` re-implementation, `skip_balanced` loop clone, or
  direct single-call alias of a gated helper).

Frontend/IR builders and entrypoints (`fcore_v2.fmx`, `hir_cfg.fmx`,
`lexer.fmx`, `cli.fmx`) are intentionally excluded.

New language features and analysis checks must consume structured Core IR
(`FcoreV2 -> HirCfg` / `FcoreV2Module`) rather than adding new ad-hoc
token-stream scans or creating new unscoped emitter/checker files.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGE1_SRC_REL = Path("bootstrap/stage1/src")
GATED_GLOB_PATTERNS: tuple[str, ...] = (
    "emit_*.fmx",
    "checker*.fmx",
    "loader.fmx",
    "abi_ir.fmx",
    "flatten_audit.fmx",
    "ir_closures.fmx",
    "ir_const.fmx",
    "ir_facts.fmx",
    "ir_intervals.fmx",
    "lowering.fmx",
    "prescan*.fmx",
)

# Exact post-refactor high-water marks (future PRs may only decrease, never increase).
# Any file matching GATED_GLOB_PATTERNS not listed here defaults to all-zero quotas.
HIGH_WATER_MARKS: dict[str, dict[str, int]] = {
    "bootstrap/stage1/src/abi_ir.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_caps.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_effects.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_lowlevel.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_syntax.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_types.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/checker_v2.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_async.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23_bounds.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23_ir.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23_stmt.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_c23_types.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr_calls.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr_contracts.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr_infer.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_expr_types.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_lean.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/emit_tv.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/flatten_audit.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/ir_closures.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/ir_const.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/ir_facts.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/ir_intervals.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/loader.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/lowering.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/prescan.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/prescan_bounds.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/prescan_generics.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
    "bootstrap/stage1/src/prescan_types.fmx": {
        "tok_is_kw": 0,
        "skip_balanced": 0,
        "tok_kind": 0,
        "desugar_passes": 0,
    },
}

# Frozen anti-laundering limits for raw token-stream `fmx_ast_tag(...)` bypasses.
# Any gated file not listed here has a strict limit of 0.
RAW_TOK_TAG_LIMITS: dict[str, int] = {
    "bootstrap/stage1/src/checker_syntax.fmx": 1,
    "bootstrap/stage1/src/emit_c23_bounds.fmx": 9,
    "bootstrap/stage1/src/ir_const.fmx": 1,
    "bootstrap/stage1/src/prescan.fmx": 0,
    "bootstrap/stage1/src/prescan_bounds.fmx": 0,
    "bootstrap/stage1/src/prescan_generics.fmx": 0,
    "bootstrap/stage1/src/prescan_types.fmx": 0,
}

# Frozen per-file `fmx_str_slice_eq_cstr(...)` call baselines on gated files.
# Any unlisted gated file defaults to 0 so agents cannot launder `tok_is_kw`
# counts via raw `fmx_str_slice_eq_cstr` calls or local wrapper helpers (#774).
RAW_SLICE_EQ_LIMITS: dict[str, int] = {
    "bootstrap/stage1/src/checker_caps.fmx": 2,
    "bootstrap/stage1/src/checker_effects.fmx": 1,
    "bootstrap/stage1/src/checker_syntax.fmx": 1,
    "bootstrap/stage1/src/checker_types.fmx": 1,
    "bootstrap/stage1/src/emit_c23_bounds.fmx": 1,
    "bootstrap/stage1/src/emit_expr.fmx": 1,
    "bootstrap/stage1/src/emit_expr_calls.fmx": 47,
    "bootstrap/stage1/src/emit_expr_infer.fmx": 2,
    "bootstrap/stage1/src/emit_expr_types.fmx": 20,
    "bootstrap/stage1/src/emit_lean.fmx": 1,
    "bootstrap/stage1/src/emit_tv.fmx": 1,
    "bootstrap/stage1/src/ir_const.fmx": 6,
    "bootstrap/stage1/src/ir_intervals.fmx": 47,
}

# Passive anti-regression ceilings for non-prescan `fc2_(is_|skip_|scan_)*` cursor calls.
# `prescan*.fmx` are tracked separately in `PRESCAN_CURSOR_CALL_LIMITS` because lexical
# scanning is their primary job. Unlisted gated files default to 0.
FC2_CURSOR_CALL_RE = re.compile(r"\bfc2_(?:is_|skip_|scan_)\w*\s*\(")
FC2_CURSOR_CALL_LIMITS: dict[str, int] = {
    "bootstrap/stage1/src/abi_ir.fmx": 85,
    "bootstrap/stage1/src/checker_caps.fmx": 38,
    "bootstrap/stage1/src/checker_effects.fmx": 35,
    "bootstrap/stage1/src/checker_lowlevel.fmx": 157,
    "bootstrap/stage1/src/checker_syntax.fmx": 155,
    "bootstrap/stage1/src/checker_types.fmx": 113,
    "bootstrap/stage1/src/checker_v2.fmx": 4,
    "bootstrap/stage1/src/emit_c23_bounds.fmx": 2,
    "bootstrap/stage1/src/emit_c23_ir.fmx": 0,
    "bootstrap/stage1/src/emit_c23_stmt.fmx": 215,
    "bootstrap/stage1/src/emit_c23_types.fmx": 21,
    "bootstrap/stage1/src/emit_expr.fmx": 143,
    "bootstrap/stage1/src/emit_expr_calls.fmx": 89,
    "bootstrap/stage1/src/emit_expr_contracts.fmx": 0,
    "bootstrap/stage1/src/emit_expr_infer.fmx": 59,
    "bootstrap/stage1/src/emit_expr_types.fmx": 24,
    "bootstrap/stage1/src/emit_lean.fmx": 4,
    "bootstrap/stage1/src/emit_tv.fmx": 13,
    "bootstrap/stage1/src/flatten_audit.fmx": 49,
    "bootstrap/stage1/src/hir_cfg.fmx": 232,
    "bootstrap/stage1/src/ir_closures.fmx": 18,
    "bootstrap/stage1/src/ir_const.fmx": 59,
    "bootstrap/stage1/src/ir_facts.fmx": 0,
    "bootstrap/stage1/src/ir_intervals.fmx": 2,
}

# Separate passive ceiling for frontend `prescan*.fmx` scanner modules.
PRESCAN_CURSOR_CALL_LIMITS: dict[str, int] = {
    "bootstrap/stage1/src/prescan.fmx": 199,
    "bootstrap/stage1/src/prescan_bounds.fmx": 31,
    "bootstrap/stage1/src/prescan_generics.fmx": 149,
    "bootstrap/stage1/src/prescan_types.fmx": 431,
}

# Lightweight anti-regression caps on temporary re-parsing outside `fcore_v2.fmx`:
# `(fc2_module_new, fc2_parse_expr_*)`. Prevents shifting cursor counts into hidden reparses.
FC2_MODULE_NEW_RE = re.compile(r"\bfc2_module_new\s*\(")
FC2_PARSE_EXPR_RE = re.compile(r"\bfc2_parse_expr_\w*\s*\(")
FC2_REPARSE_LIMITS: dict[str, tuple[int, int]] = {
    "bootstrap/stage1/src/abi_ir.fmx": (4, 1),
    "bootstrap/stage1/src/checker.fmx": (5, 4),
    "bootstrap/stage1/src/checker_caps.fmx": (4, 5),
    "bootstrap/stage1/src/checker_effects.fmx": (12, 21),
    "bootstrap/stage1/src/checker_lowlevel.fmx": (11, 12),
    "bootstrap/stage1/src/checker_syntax.fmx": (13, 6),
    "bootstrap/stage1/src/checker_types.fmx": (21, 33),
    "bootstrap/stage1/src/checker_v2.fmx": (6, 11),
    "bootstrap/stage1/src/emit_async.fmx": (2, 2),
    "bootstrap/stage1/src/emit_c23_bounds.fmx": (24, 21),
    "bootstrap/stage1/src/emit_c23_ir.fmx": (1, 1),
    "bootstrap/stage1/src/emit_c23_stmt.fmx": (32, 30),
    "bootstrap/stage1/src/emit_c23_types.fmx": (9, 3),
    "bootstrap/stage1/src/emit_expr.fmx": (17, 17),
    "bootstrap/stage1/src/emit_expr_calls.fmx": (7, 8),
    "bootstrap/stage1/src/emit_expr_contracts.fmx": (4, 7),
    "bootstrap/stage1/src/emit_expr_infer.fmx": (10, 4),
    "bootstrap/stage1/src/emit_expr_types.fmx": (13, 9),
    "bootstrap/stage1/src/emit_lean.fmx": (1, 13),
    "bootstrap/stage1/src/emit_tv.fmx": (16, 24),
    "bootstrap/stage1/src/flatten_audit.fmx": (20, 29),
    "bootstrap/stage1/src/hir_cfg.fmx": (1, 1),
    "bootstrap/stage1/src/ir_closures.fmx": (6, 5),
    "bootstrap/stage1/src/ir_const.fmx": (7, 4),
    "bootstrap/stage1/src/ir_facts.fmx": (4, 4),
    "bootstrap/stage1/src/ir_intervals.fmx": (2, 8),
    "bootstrap/stage1/src/lowering.fmx": (1, 1),
}

# Frozen anti-laundering call-site limits for legacy token-scan wrapper helpers.
# Any (file, wrapper) pair not listed here has a strict limit of 0.
LEGACY_TOKEN_SCAN_WRAPPER_NAMES: tuple[str, ...] = (
    "core_skip_balanced",
    "cap_is_kw",
    "cap_slice_eq",
    "ce_tok_slice_is",
    "cty_tok_is",
    "cty_skip_group",
    "cty_slice_eq",
    "ecb_is_kw",
    "ee_slice_eq",
    "ec_tok_eq_cstr",
    "ei_slice_eq",
    "prl_slice_eq_cstr",
    "et_tok_slice_eq",
    "lean_slice_eq",
    "tv_find_top_tok",
    "tv_find_top_tok_or_neg1",
    "tv_tok_slice_is",
    "prescan_is_kw_str",
    "prescan_is_lbrace_tok",
    "prescan_skip_lbrace_tok",
    "prescan_dot_enum_closure_rp_end",
    "prescan_is_fat_arrow_tok",
    "prescan_trim_semi_end",
)

LEGACY_WRAPPER_CALL_LIMITS: dict[str, dict[str, int]] = {
    "bootstrap/stage1/src/checker_caps.fmx": {
        "core_skip_balanced": 24,
        "cap_is_kw": 6,
        "cap_slice_eq": 52,
    },
    "bootstrap/stage1/src/checker_effects.fmx": {
        "ce_tok_slice_is": 47,
    },
    "bootstrap/stage1/src/checker_types.fmx": {
        "cty_tok_is": 0,
        "cty_skip_group": 0,
        "cty_slice_eq": 1,
        "prescan_is_kw_str": 2,
        "prescan_is_lbrace_tok": 1,
        "prescan_skip_lbrace_tok": 1,
        "prescan_dot_enum_closure_rp_end": 1,
        "prescan_is_fat_arrow_tok": 1,
        "prescan_trim_semi_end": 1,
    },
    "bootstrap/stage1/src/checker_v2.fmx": {
        "prescan_is_kw_str": 47,
        "prescan_is_lbrace_tok": 11,
        "prescan_skip_lbrace_tok": 1,
        "prescan_dot_enum_closure_rp_end": 1,
    },
    "bootstrap/stage1/src/emit_c23_bounds.fmx": {
        "core_skip_balanced": 32,
        "ecb_is_kw": 34,
    },
    "bootstrap/stage1/src/emit_c23_types.fmx": {
        "core_skip_balanced": 23,
    },
    "bootstrap/stage1/src/emit_expr.fmx": {
        "core_skip_balanced": 18,
        "ee_slice_eq": 87,
    },
    "bootstrap/stage1/src/emit_expr_calls.fmx": {
        "core_skip_balanced": 41,
        "ec_tok_eq_cstr": 19,
    },
    "bootstrap/stage1/src/emit_expr_infer.fmx": {
        "core_skip_balanced": 27,
        "ei_slice_eq": 50,
    },
    "bootstrap/stage1/src/emit_expr_types.fmx": {
        "core_skip_balanced": 18,
        "prl_slice_eq_cstr": 138,
        "et_tok_slice_eq": 43,
    },
    "bootstrap/stage1/src/emit_lean.fmx": {
        "core_skip_balanced": 26,
        "lean_slice_eq": 67,
    },
    "bootstrap/stage1/src/emit_tv.fmx": {
        "tv_find_top_tok": 0,
        "tv_find_top_tok_or_neg1": 0,
        "tv_tok_slice_is": 97,
        "prescan_is_lbrace_tok": 4,
        "prescan_skip_lbrace_tok": 5,
        "prescan_dot_enum_closure_rp_end": 8,
    },
    "bootstrap/stage1/src/flatten_audit.fmx": {
        "prescan_is_kw_str": 126,
        "prescan_is_lbrace_tok": 7,
        "prescan_skip_lbrace_tok": 10,
        "prescan_dot_enum_closure_rp_end": 13,
    },
    "bootstrap/stage1/src/ir_closures.fmx": {
        "core_skip_balanced": 23,
    },
    "bootstrap/stage1/src/ir_const.fmx": {
        "core_skip_balanced": 23,
    },
    "bootstrap/stage1/src/ir_facts.fmx": {
        "core_skip_balanced": 24,
    },
    "bootstrap/stage1/src/ir_intervals.fmx": {
        "core_skip_balanced": 32,
    },
}

# Exact grandfathered legacy wrapper function definitions (no new ones permitted).
LEGACY_TOKEN_SCAN_WRAPPER_DEFS: dict[str, tuple[str, ...]] = {
    "bootstrap/stage1/src/checker_caps.fmx": (
        "cap_is_kw",
        "cap_slice_eq",
        "cap_is_fn_hdr_at",
        "cap_is_named_using_item",
    ),
    "bootstrap/stage1/src/checker_effects.fmx": (
        "ce_tok_slice_is",
        "ce_is_let_or_var",
        "ce_is_param_mod_kw",
        "ce_is_bool_lit_kw",
        "ce_is_asm_at",
    ),
    "bootstrap/stage1/src/checker_types.fmx": (
        "cty_tok_is",
        "cty_skip_group",
        "cty_slice_eq",
        "resolve_place_type_pos",
    ),
    "bootstrap/stage1/src/emit_c23_bounds.fmx": ("ecb_is_kw",),
    "bootstrap/stage1/src/emit_expr.fmx": (
        "ee_slice_eq",
        "signed_int_wrap_kind",
        "is_unsigned_infer_type",
        "is_float_infer_type",
        "fc2_is_plain_i64_or_bool_type",
        "anf_is_value_end_tok",
    ),
    "bootstrap/stage1/src/emit_expr_calls.fmx": (
        "ec_tok_eq_cstr",
        "ec_is_param_mod",
        "emit_atomic_order",
    ),
    "bootstrap/stage1/src/emit_expr_infer.fmx": (
        "ei_slice_eq",
        "ei_skip_param_qual",
        "is_fixed_arith_tok_or_infer",
        "find_infer_expr_end",
    ),
    "bootstrap/stage1/src/emit_expr_types.fmx": ("prl_slice_eq_cstr", "et_tok_slice_eq"),
    "bootstrap/stage1/src/emit_lean.fmx": (
        "lean_slice_eq",
        "lean_emit_ident",
    ),
    "bootstrap/stage1/src/emit_tv.fmx": (
        "tv_find_top_tok",
        "tv_tok_slice_is",
        "tv_intrinsic_width",
        "tv_count_surface_ops",
        "tv_c23_is_type_bracket_ident",
    ),
    "bootstrap/stage1/src/ir_const.fmx": ("core_skip_balanced",),
}

_COMMENT_OR_STRING_RE = re.compile(r'//[^\n]*|"(?:\\.|[^"\\])*"')
_HELPER_PATTERNS: dict[str, re.Pattern[str]] = {
    "tok_is_kw": re.compile(r"\btok_is_kw\s*\("),
    "skip_balanced": re.compile(r"\b(?:pb_)?skip_balanced\s*\("),
    "tok_kind": re.compile(r"\btok_kind\s*\("),
    "desugar_passes": re.compile(r"\bfn\s+desugar_\w+_src\s*\("),
}
ZERO_QUOTA_DEFAULTS: dict[str, int] = {name: 0 for name in _HELPER_PATTERNS}

_RAW_TOK_TAG_RE = re.compile(
    r"\bfmx_ast_tag\s*\(\s*(?:toks|stream|ts|tokens|tok_stream)\b"
    r"|\bfmx_ast_tag\s*\([^)]*\)\s*[!=]=\s*TOK_\w+"
    r"|\bTOK_\w+\s*[!=]=\s*fmx_ast_tag\s*\("
)
_LEGACY_WRAPPER_CALL_PATTERNS: dict[str, re.Pattern[str]] = {
    name: re.compile(rf"(?<!fn\s)\b{name}\s*\(")
    for name in LEGACY_TOKEN_SCAN_WRAPPER_NAMES
}
_FN_HEADER_RE = re.compile(r"\bfn\s+([A-Za-z_]\w*)\s*\(([^)]*)\)[^{;]*\{")
_TOKEN_STREAM_PARAM_NAMES = frozenset({"toks", "stream", "ts", "tokens", "tok_stream"})
_DIRECT_ALIAS_RETURN_RE = re.compile(
    r"return\s+(?:tok_kind|tok_is_kw|(?:pb_|core_)?skip_balanced)\s*\([^()]*\)\s*;"
)
_FMX_AST_TAG_PASSTHROUGH_RE = re.compile(
    r"return\s+fmx_ast_tag\s*\(\s*([A-Za-z_]\w*)\s*,\s*([A-Za-z_]\w*)\s*\)\s*;"
)
_RAW_SLICE_EQ_RE = re.compile(r"\bfmx_str_slice_eq_cstr\s*\(")
_FMX_SLICE_EQ_PASSTHROUGH_RE = re.compile(
    r"return\s+fmx_str_slice_eq_cstr\s*\([^;]*\)\s*(?:[!=]=\s*0\s*)?;"
)

# Anti-skinning / anti-pseudo-IR exemptions (genuine frontend/IR builders and non-keyword byte parsers).
ANTI_SKINNING_EXEMPT_IR_BUILDERS: frozenset[str] = frozenset(
    {
        "bootstrap/stage1/src/fcore_v2.fmx",
        "bootstrap/stage1/src/fcore_v2_stmt.fmx",
        "bootstrap/stage1/src/frontend_cursors.fmx",
        "bootstrap/stage1/src/hir_cfg.fmx",
        "bootstrap/stage1/src/lexer.fmx",
    }
)
ANTI_SKINNING_EXEMPT_ASCII_FILES: frozenset[str] = frozenset(
    {
        "bootstrap/stage1/src/lexer.fmx",
        "bootstrap/stage1/src/cli.fmx",
        "bootstrap/stage1/src/import_h.fmx",
    }
)
_ASCII_IDENT_BYTES: frozenset[int] = (
    frozenset(range(48, 58)) | frozenset(range(65, 91)) | frozenset(range(97, 123)) | {95}
)
_SHADOW_IR_NAME_RE = re.compile(
    r"^[A-Za-z_]\w*(?:_ir_build|_token_ir_build|_tok_table_build|_shadow_tok_\w*"
    r"|_ir_kind|_ir_kw|_ir_mend|_facts_kind|_facts_kw|_facts_mend|_ir_tok_\w*)$"
)
_SHADOW_TOK_BIND_RE = re.compile(
    r"\blet\s+([A-Za-z_]\w*)\s*(?::\s*i64\s*)?=\s*"
    r"(?:tok_kind|fmx_ast_tag)\s*\(\s*(?:toks|stream|ts|tokens|tok_stream)\b"
)
_LOCAL_ARENA_BIND_RE = re.compile(
    r"\blet\s+([A-Za-z_]\w*)\s*(?::\s*i64\s*)?=\s*fmx_ast_new\s*\(\s*\)"
)
_SHADOW_OFFSET_GETTER_RE = re.compile(
    r"^(?:if\s+[A-Za-z_]\w*\s*<\s*[A-Za-z_]\w*\s*\{\s*return\s+[^;]+;\s*\}\s*)?"
    r"return\s+fmx_ast_(?:tag|a|b)\s*\(\s*[A-Za-z_]\w*\s*,\s*[A-Za-z_]\w*\s*-\s*[A-Za-z_]\w*\s*\)\s*;$"
)
_BYTE_VAR_BIND_RE = re.compile(
    r"\blet\s+([A-Za-z_]\w*)\s*(?::\s*i64\s*)?=\s*fmx_str_byte_at\s*\("
)
_ASCII_BYTE_CHAIN_RE = re.compile(
    r"(?:[A-Za-z_]\w*|fmx_str_byte_at\s*\([^)]*\))\s*==\s*(?:0[xX][0-9A-Fa-f]+|\d+)"
    r"(?:\s*&&\s*(?:[A-Za-z_]\w*|fmx_str_byte_at\s*\([^)]*\))\s*==\s*(?:0[xX][0-9A-Fa-f]+|\d+))+"
)
_ASCII_BYTE_NE_RE = re.compile(r"\bfmx_str_byte_at\s*\([^)]*\)\s*!=\s*(0[xX][0-9A-Fa-f]+|\d+)")
_DELIM_TOKENS: tuple[str, ...] = (
    "TOK_LPAREN",
    "TOK_RPAREN",
    "TOK_LBRACKET",
    "TOK_RBRACKET",
    "TOK_LBRACE",
    "TOK_RBRACE",
)


def strip_comments_and_strings(source_text: str) -> str:
    """Remove `//` line comments and double-quoted string literals."""
    return _COMMENT_OR_STRING_RE.sub("", source_text)


def count_token_scan_calls(source_text: str) -> dict[str, int]:
    """Count token-stream scan calls and `desugar_*_src` passes in Fermix code."""
    code = strip_comments_and_strings(source_text)
    return {name: len(pattern.findall(code)) for name, pattern in _HELPER_PATTERNS.items()}


def count_raw_tok_tag_calls(source_text: str) -> int:
    """Count direct `fmx_ast_tag(...)` reads on token streams or compared with `TOK_*`."""
    code = strip_comments_and_strings(source_text)
    return len(_RAW_TOK_TAG_RE.findall(code))


def count_raw_slice_eq_calls(source_text: str) -> int:
    """Count `fmx_str_slice_eq_cstr(...)` calls in stripped Fermix code."""
    code = strip_comments_and_strings(source_text)
    return len(_RAW_SLICE_EQ_RE.findall(code))


def count_legacy_wrapper_calls(source_text: str) -> dict[str, int]:
    """Count call sites (excluding definitions) of legacy token-scan wrappers."""
    code = strip_comments_and_strings(source_text)
    return {
        name: len(pattern.findall(code))
        for name, pattern in _LEGACY_WRAPPER_CALL_PATTERNS.items()
    }


def _iter_functions(code: str) -> list[tuple[str, str, str]]:
    """Extract `(name, params_raw, body)` for every `fn` definition in stripped code."""
    functions: list[tuple[str, str, str]] = []
    n = len(code)
    for match in _FN_HEADER_RE.finditer(code):
        name = match.group(1)
        params = match.group(2)
        start = match.end()
        depth = 1
        idx = start
        while idx < n and depth > 0:
            ch = code[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            idx += 1
        functions.append((name, params, code[start : idx - 1]))
    return functions


def _extract_param_names(params_raw: str) -> list[str]:
    names: list[str] = []
    for part in params_raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        ident = cleaned.split(":", 1)[0].strip().split()[-1]
        names.append(ident)
    return names


def detect_token_scan_wrappers(source_text: str, rel_path: str = "") -> list[str]:
    """Detect newly introduced local token-scan wrapper/alias definitions (fail-closed)."""
    code = strip_comments_and_strings(source_text)
    allowed = set(LEGACY_TOKEN_SCAN_WRAPPER_DEFS.get(rel_path, ()))
    functions = _iter_functions(code)
    violations: list[str] = []

    # Collect local helpers that call `fmx_str_slice_eq_cstr` (directly or transitively)
    # so 2-hop wrappers like `core_kw_slice_eq` -> `core_is_kw_at` are caught.
    slice_eq_helpers: set[str] = {
        fn_name for fn_name, _, fn_body in functions if "fmx_str_slice_eq_cstr(" in fn_body
    }
    changed = True
    while changed:
        changed = False
        for fn_name, _, fn_body in functions:
            if fn_name in slice_eq_helpers:
                continue
            if any(re.search(rf"\b{re.escape(h)}\s*\(", fn_body) for h in slice_eq_helpers):
                slice_eq_helpers.add(fn_name)
                changed = True

    for name, params_raw, body in functions:
        if name in allowed:
            continue
        compact = " ".join(body.split())
        param_names = _extract_param_names(params_raw)

        # 1. Thin `fmx_ast_tag(p0, p1)` passthrough wrapper (e.g. `ct_tk`, `flatten_tok_kind`).
        tag_match = _FMX_AST_TAG_PASSTHROUGH_RE.fullmatch(compact)
        if tag_match is not None:
            arg0 = tag_match.group(1)
            compared_to_tok = bool(
                re.search(
                    rf"\b{re.escape(name)}\s*\([^)]*\)\s*[!=]=\s*TOK_\w+"
                    rf"|\bTOK_\w+\s*[!=]=\s*{re.escape(name)}\s*\(",
                    code,
                )
            )
            if arg0 in _TOKEN_STREAM_PARAM_NAMES or compared_to_tok:
                violations.append(
                    f"{rel_path}: anti-laundering violation: `{name}` is a thin "
                    "`fmx_ast_tag` token-kind wrapper/alias. Do not alias `tok_kind` "
                    "to bypass the syntax gate; consume Core IR (`FcoreV2 -> HirCfg`) instead."
                )
                continue

        # 1b. Thin `fmx_str_slice_eq_cstr(...)` passthrough wrapper (e.g. `core_kw_slice_eq`).
        if _FMX_SLICE_EQ_PASSTHROUGH_RE.fullmatch(compact):
            violations.append(
                f"{rel_path}: anti-laundering violation: `{name}` is a thin "
                "`fmx_str_slice_eq_cstr` wrapper/alias. Do not wrap string-slice "
                "comparison primitives to launder `tok_is_kw` counts; consume Core IR instead."
            )
            continue

        # 2. Direct single-call passthrough alias of a gated helper.
        if _DIRECT_ALIAS_RETURN_RE.fullmatch(compact):
            violations.append(
                f"{rel_path}: anti-laundering violation: `{name}` is a direct "
                "passthrough alias of a gated token-scan helper. Do not wrap "
                "`tok_kind`/`tok_is_kw`/`skip_balanced` to hide call counts."
            )
            continue

        # 3. Re-implemented `tok_is_kw` clone (1-hop or multi-hop, with or without `: str` param)
        # using `fmx_ast_a`/`fmx_ast_b` + `TOK_IDENT` + `fmx_str_slice_eq_cstr` (or a local wrapper).
        calls_slice_eq = "fmx_str_slice_eq_cstr(" in compact or any(
            h != name and re.search(rf"\b{re.escape(h)}\s*\(", compact)
            for h in slice_eq_helpers
        )
        if (
            len(compact) <= 600
            and calls_slice_eq
            and "fmx_ast_a(" in compact
            and "fmx_ast_b(" in compact
            and "TOK_IDENT" in compact
        ):
            violations.append(
                f"{rel_path}: anti-laundering violation: `{name}` re-implements "
                "`tok_is_kw` via `fmx_ast_a`/`fmx_ast_b`/`fmx_str_slice_eq_cstr` "
                "(directly or through a local slice-compare helper). "
                "Route keyword checks through Core IR instead of cloning `tok_is_kw`."
            )
            continue

        # 4. Re-implemented `skip_balanced` depth-counting loop clone (e.g. `ct_skip_bal`).
        if (
            len(param_names) == 4
            and len(compact) <= 600
            and "while " in compact
            and "TOK_EOF" in compact
            and "+= 1" in compact
            and "-= 1" in compact
        ):
            violations.append(
                f"{rel_path}: anti-laundering violation: `{name}` re-implements "
                "`skip_balanced` via a manual `TOK_EOF` depth loop. "
                "Consume structured Core IR instead of cloning `skip_balanced`."
            )

    return violations


def check_anti_laundering_for_file(rel_path: str, source_text: str) -> list[str]:
    """Run all anti-laundering checks on a single gated Stage-1 source file."""
    errors: list[str] = []

    raw_tag_actual = count_raw_tok_tag_calls(source_text)
    raw_tag_limit = RAW_TOK_TAG_LIMITS.get(rel_path, 0)
    if raw_tag_actual > raw_tag_limit:
        delta = raw_tag_actual - raw_tag_limit
        errors.append(
            f"{rel_path}: anti-laundering violation: raw token-stream `fmx_ast_tag` "
            f"count {raw_tag_actual} exceeds frozen limit {raw_tag_limit} (+{delta}). "
            "Do not replace `tok_kind` with raw `fmx_ast_tag` calls; route through Core IR."
        )

    raw_slice_eq_actual = count_raw_slice_eq_calls(source_text)
    raw_slice_eq_limit = RAW_SLICE_EQ_LIMITS.get(rel_path, 0)
    if raw_slice_eq_actual > raw_slice_eq_limit:
        delta = raw_slice_eq_actual - raw_slice_eq_limit
        errors.append(
            f"{rel_path}: anti-laundering violation: `fmx_str_slice_eq_cstr` "
            f"count {raw_slice_eq_actual} exceeds frozen limit {raw_slice_eq_limit} (+{delta}). "
            "Do not bypass `tok_is_kw` with raw `fmx_str_slice_eq_cstr` calls or local wrappers; "
            "route through Core IR."
        )

    wrapper_counts = count_legacy_wrapper_calls(source_text)
    wrapper_limits = LEGACY_WRAPPER_CALL_LIMITS.get(rel_path, {})
    for wrapper_name in LEGACY_TOKEN_SCAN_WRAPPER_NAMES:
        actual = wrapper_counts.get(wrapper_name, 0)
        max_allowed = wrapper_limits.get(wrapper_name, 0)
        if actual > max_allowed:
            delta = actual - max_allowed
            errors.append(
                f"{rel_path}: anti-laundering violation: legacy wrapper `{wrapper_name}` "
                f"call count {actual} exceeds frozen limit {max_allowed} (+{delta}). "
                "Do not swap gated token scans to legacy wrapper helpers."
            )

    errors.extend(detect_token_scan_wrappers(source_text, rel_path=rel_path))
    return errors


def detect_shadow_token_tables(source_text: str, rel_path: str = "") -> list[str]:
    """Detect pseudo-IR shadow token table builders and offset-getter wrappers."""
    if rel_path in ANTI_SKINNING_EXEMPT_IR_BUILDERS:
        return []
    code = strip_comments_and_strings(source_text)
    violations: list[str] = []
    guidance = (
        "Consume real `FcoreV2Mod` / `ExprId` / `StmtId` nodes instead of building a "
        "local token-mirror arena; if `FcoreV2` is missing a required node, record the "
        "missing node and mark the issue `status:blocked` instead of creating a fake IR shell."
    )

    for name, _params_raw, body in _iter_functions(code):
        compact = " ".join(body.split())

        if _SHADOW_IR_NAME_RE.match(name):
            violations.append(
                f"{rel_path}: anti-skinning violation (shadow token table): `{name}` matches "
                f"forbidden pseudo-IR mirror naming. {guidance}"
            )
            continue

        local_arenas = set(_LOCAL_ARENA_BIND_RE.findall(body))
        returns_local_arena = any(
            re.search(rf"\breturn\s+{re.escape(arena)}\s*;", body) for arena in local_arenas
        )

        if local_arenas and returns_local_arena and "fmx_ast_push(" in body:
            copied_var: str | None = None
            for bm in _SHADOW_TOK_BIND_RE.finditer(body):
                var = bm.group(1)
                if re.search(rf"\bfmx_ast_push\s*\(\s*[A-Za-z_]\w*\s*,\s*{re.escape(var)}\b", body):
                    copied_var = var
                    break
            if copied_var is not None:
                violations.append(
                    f"{rel_path}: anti-skinning violation (shadow token table): `{name}` copies "
                    f"flat token kind `{copied_var}` via `tok_kind`/`fmx_ast_tag` into a local "
                    f"`fmx_ast_new()` arena and returns it. {guidance}"
                )
                continue

            if (
                body.count("fmx_ast_new(") >= 3
                and body.count("fmx_ast_push(") >= 5
                and all(tok in body for tok in _DELIM_TOKENS)
            ):
                violations.append(
                    f"{rel_path}: anti-skinning violation (shadow delimiter table): `{name}` "
                    "allocates >=3 local `fmx_ast_new()` arenas to mirror delimiter match-ends "
                    f"for all 6 bracket tokens and returns the mirror arena. {guidance}"
                )
                continue

        if _SHADOW_OFFSET_GETTER_RE.fullmatch(compact):
            violations.append(
                f"{rel_path}: anti-skinning violation (shadow token getter): `{name}` is a thin "
                f"`fmx_ast_{{tag,a,b}}(arena, pos - base)` token-mirror wrapper. {guidance}"
            )

    return violations


def detect_ascii_byte_keywords(source_text: str, rel_path: str = "") -> list[str]:
    """Detect handwritten `fmx_str_byte_at` ASCII keyword matching bypassing `tok_is_kw`."""
    if rel_path in ANTI_SKINNING_EXEMPT_ASCII_FILES:
        return []
    code = strip_comments_and_strings(source_text)
    violations: list[str] = []
    guidance = (
        "Do not bypass `tok_is_kw` with handwritten `fmx_str_byte_at` ASCII byte comparisons. "
        "Consume real `FcoreV2Mod` / `ExprId` / `StmtId` nodes instead; if `FcoreV2` is missing "
        "a required node, record the missing node and mark the issue `status:blocked`."
    )

    for name, _params_raw, body in _iter_functions(code):
        if "fmx_str_byte_at(" not in body:
            continue
        byte_vars = set(_BYTE_VAR_BIND_RE.findall(body))
        flagged = False

        for cm in _ASCII_BYTE_CHAIN_RE.finditer(body):
            expr = cm.group(0)
            if "fmx_str_byte_at(" not in expr and not any(
                re.search(rf"\b{re.escape(v)}\b", expr) for v in byte_vars
            ):
                continue
            nums = [int(tok, 0) for tok in re.findall(r"==\s*(0[xX][0-9A-Fa-f]+|\d+)", expr)]
            if len(nums) >= 3 and all(n in _ASCII_IDENT_BYTES for n in nums):
                violations.append(
                    f"{rel_path}: anti-skinning violation (ASCII byte keyword match): `{name}` "
                    f"chains {len(nums)} `fmx_str_byte_at` comparisons ({nums}). {guidance}"
                )
                flagged = True
                break
            if (
                len(nums) == 2
                and all(n in _ASCII_IDENT_BYTES for n in nums)
                and not (nums[0] == 48 and nums[1] in {120, 88, 98, 66})
            ):
                violations.append(
                    f"{rel_path}: anti-skinning violation (ASCII byte keyword match): `{name}` "
                    f"chains 2-byte `fmx_str_byte_at` keyword comparison ({nums}). {guidance}"
                )
                flagged = True
                break

        if flagged:
            continue

        ne_nums = [int(tok, 0) for tok in _ASCII_BYTE_NE_RE.findall(body)]
        if len(ne_nums) >= 3 and all(n in _ASCII_IDENT_BYTES for n in ne_nums):
            violations.append(
                f"{rel_path}: anti-skinning violation (ASCII byte keyword match): `{name}` "
                f"performs {len(ne_nums)} `fmx_str_byte_at != <ascii>` checks ({ne_nums}). "
                f"{guidance}"
            )

    return violations


def check_anti_skinning_for_file(rel_path: str, source_text: str) -> list[str]:
    """Run shadow-token-table and ASCII-byte-keyword checks on a single Stage-1 file."""
    return [
        *detect_shadow_token_tables(source_text, rel_path=rel_path),
        *detect_ascii_byte_keywords(source_text, rel_path=rel_path),
    ]


def check_anti_skinning_all_stage1(root: Path = ROOT) -> list[str]:
    """Run anti-skinning checks across every `bootstrap/stage1/src/*.fmx` file."""
    src_dir = root / STAGE1_SRC_REL
    if not src_dir.is_dir():
        return []
    errors: list[str] = []
    for path in sorted(src_dir.glob("*.fmx")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(root).as_posix()
        source_text = path.read_text(encoding="utf-8")
        errors.extend(check_anti_skinning_for_file(rel_path, source_text))
    return errors


def discover_gated_files(root: Path = ROOT) -> list[str]:
    """Return sorted repo-relative paths for all Stage-1 files covered by glob gates."""
    src_dir = root / STAGE1_SRC_REL
    if not src_dir.is_dir():
        return []
    matched: set[str] = set()
    for pattern in GATED_GLOB_PATTERNS:
        for path in src_dir.glob(pattern):
            if path.is_file():
                matched.add(path.relative_to(root).as_posix())
    return sorted(matched)


def check_new_syntax_gate(
    root: Path = ROOT,
    limits: dict[str, dict[str, int]] | None = None,
) -> tuple[list[str], dict[str, dict[str, int]]]:
    """Verify every gated file (and any newly added matching file) stays at or below limits."""
    active_limits = HIGH_WATER_MARKS if limits is None else limits
    errors: list[str] = []
    measured: dict[str, dict[str, int]] = {}

    for rel_path, file_limits in active_limits.items():
        full_path = root / rel_path
        if not full_path.is_file():
            errors.append(f"{rel_path}: missing gated Stage-1 source file")
            continue
        source_text = full_path.read_text(encoding="utf-8")
        counts = count_token_scan_calls(source_text)
        measured[rel_path] = counts
        for helper, max_allowed in file_limits.items():
            actual = counts.get(helper, 0)
            if actual > max_allowed:
                delta = actual - max_allowed
                errors.append(
                    f"{rel_path}: `{helper}` call count {actual} exceeds high-water mark "
                    f"{max_allowed} (+{delta}). Route new analysis/lowering through Core IR "
                    "(`FcoreV2 -> HirCfg` / `FcoreV2Module`) instead of scanning flat token streams."
                )
        errors.extend(check_anti_laundering_for_file(rel_path, source_text))

    for rel_path in discover_gated_files(root):
        if rel_path in active_limits:
            continue
        full_path = root / rel_path
        source_text = full_path.read_text(encoding="utf-8")
        counts = count_token_scan_calls(source_text)
        measured[rel_path] = counts
        for helper, max_allowed in ZERO_QUOTA_DEFAULTS.items():
            actual = counts.get(helper, 0)
            if actual > max_allowed:
                errors.append(
                    f"{rel_path}: unlisted Stage-1 file has `{helper}` call count {actual} "
                    f"(zero-quota default {max_allowed}). New `emit_*.fmx`/`checker*.fmx`/"
                    "`loader.fmx` files must consume Core IR (`FcoreV2 -> HirCfg` / "
                    "`FcoreV2Module`) with zero flat token-stream scans."
                )
        errors.extend(check_anti_laundering_for_file(rel_path, source_text))

    errors.extend(check_anti_skinning_all_stage1(root))
    if limits is None:
        errors.extend(check_fc2_cursor_limits(root))
        errors.extend(check_fc2_reparse_limits(root))

    return errors, measured


def count_fc2_cursor_calls(source_text: str) -> int:
    """Count `fc2_(is_|skip_|scan_)*` lexical cursor calls outside comments and strings."""
    return len(FC2_CURSOR_CALL_RE.findall(strip_comments_and_strings(source_text)))


def count_fc2_reparse_calls(source_text: str) -> tuple[int, int]:
    """Count `(fc2_module_new, fc2_parse_expr_*)` calls outside comments and strings."""
    cleaned = strip_comments_and_strings(source_text)
    return (
        len(FC2_MODULE_NEW_RE.findall(cleaned)),
        len(FC2_PARSE_EXPR_RE.findall(cleaned)),
    )


def check_fc2_cursor_limits(
    root: Path = ROOT,
    cursor_limits: dict[str, int] | None = None,
    prescan_limits: dict[str, int] | None = None,
) -> list[str]:
    """Enforce passive anti-regression ceilings on `fc2_(is_|skip_|scan_)*` calls."""
    active = (
        {**FC2_CURSOR_CALL_LIMITS, **(PRESCAN_CURSOR_CALL_LIMITS if prescan_limits is None else prescan_limits)}
        if cursor_limits is None
        else cursor_limits
    )
    targets = set(discover_gated_files(root))
    hir_cfg = root / "bootstrap/stage1/src/hir_cfg.fmx"
    if hir_cfg.is_file():
        targets.add("bootstrap/stage1/src/hir_cfg.fmx")
    targets.update(active.keys())
    errors: list[str] = []
    for rel_path in sorted(targets):
        full_path = root / rel_path
        if not full_path.is_file():
            continue
        actual = count_fc2_cursor_calls(full_path.read_text(encoding="utf-8"))
        max_allowed = active.get(rel_path, 0)
        if actual > max_allowed:
            delta = actual - max_allowed
            errors.append(
                f"{rel_path}: `fc2_(is_|skip_|scan_)*` cursor call count {actual} exceeds "
                f"frozen limit {max_allowed} (+{delta}). Consume typed F-Core IR views "
                "instead of adding downstream lexical cursor calls (#1227)."
            )
    return errors


def check_fc2_reparse_limits(
    root: Path = ROOT,
    reparse_limits: dict[str, tuple[int, int]] | None = None,
) -> list[str]:
    """Enforce passive anti-regression ceilings on `fc2_module_new` / `fc2_parse_expr_*` outside `fcore_v2.fmx`."""
    active = FC2_REPARSE_LIMITS if reparse_limits is None else reparse_limits
    src_dir = root / "bootstrap" / "stage1" / "src"
    targets: set[str] = set(active.keys())
    if src_dir.is_dir():
        for path in sorted(src_dir.glob("*.fmx")):
            if path.name == "fcore_v2.fmx":
                continue
            targets.add(path.relative_to(root).as_posix())
    errors: list[str] = []
    for rel_path in sorted(targets):
        if rel_path == "bootstrap/stage1/src/fcore_v2.fmx":
            continue
        full_path = root / rel_path
        if not full_path.is_file():
            continue
        actual_new, actual_parse = count_fc2_reparse_calls(full_path.read_text(encoding="utf-8"))
        max_new, max_parse = active.get(rel_path, (0, 0))
        if actual_new > max_new:
            errors.append(
                f"{rel_path}: `fc2_module_new` count {actual_new} exceeds "
                f"FC2_REPARSE_LIMITS ceiling {max_new} (+{actual_new - max_new})."
            )
        if actual_parse > max_parse:
            errors.append(
                f"{rel_path}: `fc2_parse_expr_*` count {actual_parse} exceeds "
                f"FC2_REPARSE_LIMITS ceiling {max_parse} (+{actual_parse - max_parse})."
            )
    return errors


def _extract_dict_literal(source_text: str, name: str) -> dict | None:
    """Safely extract a top-level dict literal assignment by name via ast.literal_eval."""
    tree = ast.parse(source_text)
    for node in tree.body:
        target_name: str | None = None
        value_node: ast.expr | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            value_node = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(
            node.targets[0], ast.Name
        ):
            target_name = node.targets[0].id
            value_node = node.value
        if target_name == name and value_node is not None:
            data = ast.literal_eval(value_node)
            if not isinstance(data, dict):
                raise ValueError(f"{name} must be a dict literal")
            return data
    return None


def _extract_sequence_literal(source_text: str, name: str) -> tuple | list | None:
    """Safely extract a top-level tuple/list literal assignment by name via ast.literal_eval."""
    tree = ast.parse(source_text)
    for node in tree.body:
        target_name: str | None = None
        value_node: ast.expr | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            value_node = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(
            node.targets[0], ast.Name
        ):
            target_name = node.targets[0].id
            value_node = node.value
        if target_name == name and value_node is not None:
            data = ast.literal_eval(value_node)
            if not isinstance(data, (tuple, list)):
                raise ValueError(f"{name} must be a tuple/list literal")
            return data
    return None


def _extract_high_water_marks(source_text: str) -> dict[str, dict[str, int]]:
    """Safely extract HIGH_WATER_MARKS dict literal from a gate script via ast.literal_eval."""
    data = _extract_dict_literal(source_text, "HIGH_WATER_MARKS")
    if data is None:
        raise ValueError("HIGH_WATER_MARKS assignment not found in gate script")
    return data


def _load_gate_source_from_git(git_ref: str, root: Path = ROOT) -> str:
    proc = subprocess.run(
        ["git", "show", f"{git_ref}:scripts/verify-new-syntax-gate.py"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or "unknown git error"
        raise RuntimeError(f"Failed to load gate script from git ref '{git_ref}': {detail}")
    return proc.stdout


def load_high_water_marks_from_git(git_ref: str, root: Path = ROOT) -> dict[str, dict[str, int]]:
    """Load HIGH_WATER_MARKS from a git ref using `git show` and `ast.literal_eval`."""
    return _extract_high_water_marks(_load_gate_source_from_git(git_ref, root=root))


def load_file_counts_from_git(
    git_ref: str,
    rel_paths: list[str],
    root: Path = ROOT,
) -> dict[str, dict[str, int]]:
    """Measure token-scan counts for files that already existed at `git_ref`."""
    counts_by_path: dict[str, dict[str, int]] = {}
    for rel_path in rel_paths:
        proc = subprocess.run(
            ["git", "show", f"{git_ref}:{rel_path}"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            counts_by_path[rel_path] = count_token_scan_calls(proc.stdout)
    return counts_by_path


def check_watermark_ratchet(
    base_limits: dict[str, dict[str, int]],
    head_limits: dict[str, dict[str, int]],
    allow_gate_edit: bool = False,
    base_file_counts: dict[str, dict[str, int]] | None = None,
) -> list[str]:
    """Fail if any high-water mark increases, any tracked metric is removed, or a new file has non-zero limits."""
    if allow_gate_edit:
        return []

    errors: list[str] = []
    for rel_path, base_metrics in sorted(base_limits.items()):
        if rel_path not in head_limits:
            non_zero = {k: v for k, v in base_metrics.items() if v > 0}
            if non_zero:
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} was removed from HIGH_WATER_MARKS "
                    f"while holding non-zero limits {non_zero}."
                )
            continue

        head_metrics = head_limits[rel_path]
        for metric, base_val in sorted(base_metrics.items()):
            if metric not in head_metrics:
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} dropped tracked metric `{metric}` "
                    f"(was {base_val})."
                )
            elif head_metrics[metric] > base_val:
                head_val = head_metrics[metric]
                delta = head_val - base_val
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} raised `{metric}` high-water mark "
                    f"from {base_val} to {head_val} (+{delta})."
                )

    for rel_path, head_metrics in sorted(head_limits.items()):
        if rel_path in base_limits:
            continue
        existing_counts = (
            base_file_counts.get(rel_path) if base_file_counts is not None else None
        )
        for metric, head_val in sorted(head_metrics.items()):
            if head_val <= 0:
                continue
            if existing_counts is None:
                errors.append(
                    f"RATCHET VIOLATION: new file {rel_path} added to HIGH_WATER_MARKS "
                    f"with non-zero `{metric}` limit {head_val}. New files must start at 0."
                )
            else:
                base_actual = existing_counts.get(metric, 0)
                if head_val > base_actual:
                    delta = head_val - base_actual
                    errors.append(
                        f"RATCHET VIOLATION: newly gated file {rel_path} set `{metric}` "
                        f"limit {head_val} above base count {base_actual} (+{delta})."
                    )

    return errors


RELOCATION_GUARD_PREFIXES: tuple[str, ...] = (
    "prescan",
    "fcore_v2",
    "frontend_cursors",
    "hir_cfg",
)
RELOCATION_GUARD_METRICS: tuple[str, ...] = ("tok_is_kw", "skip_balanced", "tok_kind")


def discover_relocation_guard_files(root: Path = ROOT) -> list[str]:
    """Return Stage-1 exempt frontend/IR files guarded against token-scan relocation."""
    src_dir = root / "bootstrap" / "stage1" / "src"
    if not src_dir.is_dir():
        return []
    found: list[str] = []
    for path in sorted(src_dir.glob("*.fmx")):
        if any(path.name.startswith(prefix) for prefix in RELOCATION_GUARD_PREFIXES):
            found.append(path.relative_to(root).as_posix())
    return found


def check_relocation_guard_ratchet(
    git_ref: str,
    root: Path = ROOT,
    allow_gate_edit: bool = False,
) -> list[str]:
    """Fail if token-scan counts increase in exempt prescan*/fcore_v2*/hir_cfg* files."""
    if allow_gate_edit:
        return []

    rel_paths = discover_relocation_guard_files(root=root)
    if not rel_paths:
        return []

    base_counts_by_path = load_file_counts_from_git(git_ref, rel_paths, root=root)
    errors: list[str] = []
    for rel_path in rel_paths:
        head_path = root / rel_path
        head_counts = count_token_scan_calls(head_path.read_text(encoding="utf-8"))
        base_counts = base_counts_by_path.get(rel_path, {})
        for metric in RELOCATION_GUARD_METRICS:
            base_val = base_counts.get(metric, 0)
            head_val = head_counts.get(metric, 0)
            if head_val > base_val:
                delta = head_val - base_val
                errors.append(
                    f"RELOCATION GUARD VIOLATION: {rel_path} increased `{metric}` from "
                    f"{base_val} to {head_val} (+{delta}) vs {git_ref}. Do not relocate "
                    "token scans into exempt frontend/IR files; consume FcoreV2Mod / "
                    "ExprId / StmtId instead."
                )
    return errors


def check_anti_laundering_ratchet(
    base_source: str,
    allow_gate_edit: bool = False,
) -> list[str]:
    """Fail if any anti-laundering limit or grandfathered wrapper list is loosened."""
    if allow_gate_edit:
        return []

    errors: list[str] = []

    base_raw = _extract_dict_literal(base_source, "RAW_TOK_TAG_LIMITS")
    if base_raw is not None:
        for rel_path, head_val in sorted(RAW_TOK_TAG_LIMITS.items()):
            base_val = int(base_raw.get(rel_path, 0))
            if head_val > base_val:
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} raised RAW_TOK_TAG_LIMITS "
                    f"from {base_val} to {head_val} (+{head_val - base_val})."
                )

    base_slice_eq = _extract_dict_literal(base_source, "RAW_SLICE_EQ_LIMITS")
    if base_slice_eq is not None:
        for rel_path, head_val in sorted(RAW_SLICE_EQ_LIMITS.items()):
            base_val = int(base_slice_eq.get(rel_path, 0))
            if head_val > base_val:
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} raised RAW_SLICE_EQ_LIMITS "
                    f"from {base_val} to {head_val} (+{head_val - base_val})."
                )

    base_cursors = _extract_dict_literal(base_source, "FC2_CURSOR_CALL_LIMITS")
    if base_cursors is not None:
        for rel_path, head_val in sorted(FC2_CURSOR_CALL_LIMITS.items()):
            base_val = int(base_cursors.get(rel_path, 0))
            if head_val > base_val:
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} raised FC2_CURSOR_CALL_LIMITS "
                    f"from {base_val} to {head_val} (+{head_val - base_val})."
                )
        for rel_path, base_val in sorted(base_cursors.items()):
            if (
                rel_path not in FC2_CURSOR_CALL_LIMITS
                and rel_path not in PRESCAN_CURSOR_CALL_LIMITS
                and int(base_val) > 0
            ):
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} was removed from FC2_CURSOR_CALL_LIMITS "
                    f"while holding non-zero limit {base_val}."
                )

    base_prescan = _extract_dict_literal(base_source, "PRESCAN_CURSOR_CALL_LIMITS")
    if base_prescan is not None:
        for rel_path, head_val in sorted(PRESCAN_CURSOR_CALL_LIMITS.items()):
            base_val = int(base_prescan.get(rel_path, 0))
            if head_val > base_val:
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} raised PRESCAN_CURSOR_CALL_LIMITS "
                    f"from {base_val} to {head_val} (+{head_val - base_val})."
                )

    base_reparse = _extract_dict_literal(base_source, "FC2_REPARSE_LIMITS")
    if base_reparse is not None:
        for rel_path, (head_new, head_parse) in sorted(FC2_REPARSE_LIMITS.items()):
            base_new, base_parse = base_reparse.get(rel_path, (0, 0))
            if int(head_new) > int(base_new):
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} raised FC2_REPARSE_LIMITS[module_new] "
                    f"from {base_new} to {head_new} (+{int(head_new) - int(base_new)})."
                )
            if int(head_parse) > int(base_parse):
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} raised FC2_REPARSE_LIMITS[parse_expr] "
                    f"from {base_parse} to {head_parse} (+{int(head_parse) - int(base_parse)})."
                )

    base_legacy = _extract_dict_literal(base_source, "LEGACY_WRAPPER_CALL_LIMITS")
    if base_legacy is not None:
        for rel_path, head_map in sorted(LEGACY_WRAPPER_CALL_LIMITS.items()):
            base_map = base_legacy.get(rel_path, {})
            for wrapper_name, head_val in sorted(head_map.items()):
                base_val = int(base_map.get(wrapper_name, 0))
                if head_val > base_val:
                    errors.append(
                        f"RATCHET VIOLATION: {rel_path} raised LEGACY_WRAPPER_CALL_LIMITS"
                        f"[{wrapper_name}] from {base_val} to {head_val} (+{head_val - base_val})."
                    )

    base_names = _extract_sequence_literal(base_source, "LEGACY_TOKEN_SCAN_WRAPPER_NAMES")
    if base_names is not None:
        dropped_names = sorted(set(base_names) - set(LEGACY_TOKEN_SCAN_WRAPPER_NAMES))
        if dropped_names:
            errors.append(
                "RATCHET VIOLATION: dropped tracked legacy wrapper name(s) "
                f"{dropped_names} from LEGACY_TOKEN_SCAN_WRAPPER_NAMES."
            )

    base_defs = _extract_dict_literal(base_source, "LEGACY_TOKEN_SCAN_WRAPPER_DEFS")
    if base_defs is not None:
        for rel_path, head_names in sorted(LEGACY_TOKEN_SCAN_WRAPPER_DEFS.items()):
            base_set = set(base_defs.get(rel_path, ()))
            added = sorted(set(head_names) - base_set)
            if added:
                errors.append(
                    f"RATCHET VIOLATION: {rel_path} added grandfathered wrapper(s) "
                    f"{added} to LEGACY_TOKEN_SCAN_WRAPPER_DEFS."
                )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Enforce non-increasing high-water marks on tok_is_kw, skip_balanced, "
            "tok_kind, and desugar_*_src across Stage-1 emitters, checkers, and loader, "
            "plus fail-closed anti-laundering checks."
        )
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="Repository root directory (defaults to repo root).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary.",
    )
    parser.add_argument(
        "--ratchet-base",
        type=str,
        default=None,
        help="Git ref to compare HIGH_WATER_MARKS against (prevents raising watermarks).",
    )
    parser.add_argument(
        "--allow-gate-edit",
        action="store_true",
        help="Bypass the watermark ratchet check (also enabled via ALLOW_GATE_EDIT=1).",
    )
    args = parser.parse_args(argv)

    allow_edit = args.allow_gate_edit or os.environ.get("ALLOW_GATE_EDIT") == "1"
    errors, measured = check_new_syntax_gate(root=args.root)
    ratchet_errors: list[str] = []

    if args.ratchet_base:
        try:
            base_source = _load_gate_source_from_git(args.ratchet_base, root=args.root)
            base_limits = _extract_high_water_marks(base_source)
            newly_added = [p for p in HIGH_WATER_MARKS if p not in base_limits]
            base_file_counts = (
                load_file_counts_from_git(args.ratchet_base, newly_added, root=args.root)
                if newly_added
                else {}
            )
            ratchet_errors = check_watermark_ratchet(
                base_limits,
                HIGH_WATER_MARKS,
                allow_gate_edit=allow_edit,
                base_file_counts=base_file_counts,
            )
            ratchet_errors.extend(
                check_anti_laundering_ratchet(base_source, allow_gate_edit=allow_edit)
            )
            ratchet_errors.extend(
                check_relocation_guard_ratchet(
                    args.ratchet_base,
                    root=args.root,
                    allow_gate_edit=allow_edit,
                )
            )
        except (RuntimeError, ValueError, SyntaxError) as exc:
            ratchet_errors = [str(exc)]
        errors.extend(ratchet_errors)

    if args.json:
        payload: dict[str, object] = {
            "passed": not errors,
            "limits": HIGH_WATER_MARKS,
            "measured": measured,
            "errors": errors,
        }
        if args.ratchet_base:
            payload["ratchet_base"] = args.ratchet_base
            payload["ratchet_errors"] = ratchet_errors
        print(json.dumps(payload, indent=2, sort_keys=True))
    elif errors:
        print("New Syntax Gate FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
    else:
        parts: list[str] = []
        for rel_path, file_limits in HIGH_WATER_MARKS.items():
            counts = measured.get(rel_path, {})
            file_tag = Path(rel_path).name
            metrics = ", ".join(
                f"{helper}={counts.get(helper, 0)}/{limit}"
                for helper, limit in file_limits.items()
            )
            parts.append(f"{file_tag} ({metrics})")
        extra = f" | ratchet vs {args.ratchet_base}: OK" if args.ratchet_base else ""
        print(f"New Syntax Gate PASSED ({len(HIGH_WATER_MARKS)} files{extra}): {'; '.join(parts)}")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
