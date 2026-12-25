"""Regression tests for `@flatten` subtraction-form cursor bounds guards (OBS-1).

Verifies that `flatten_extract_cursor_windows` in `flatten_audit.fmx`:
1. Accepts subtraction-form cursor bounds guards when dominated by `pos <= s.len`:
   - `pos <= s.len && s.len - pos >= K` (e.g. `read_u32_le`, `read_u64_le`, loops)
   - `pos <= s.len && K <= s.len - pos`
   - Enclosing positive `if pos <= s.len { ... }` and early-return `if pos > s.len { return ...; }`
2. Rejects subtraction-form cursor bounds guards with `E6001` whenever NOT dominated
   by `pos <= s.len` (preventing unsigned underflow):
   - bare `s.len - pos >= 4` or `8 <= s.len - pos`
   - disjunction `pos <= s.len || s.len - pos >= 4`
   - reversed conjunct order `s.len - pos >= 4 && pos <= s.len`
   - `while s.len - pos >= 4` mutating `pos` inside an outer `if pos <= s.len`
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STAGE1_SRC = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
CC = os.environ.get("CC", "gcc")


def _resolve_stage1(work: Path) -> Path:
    env_bin = os.environ.get("FERMIX_STAGE1_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)

    seed_bin = work / "seed_fermix1"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(seed_bin)],
        cwd=ROOT,
        check=True,
    )
    stage1_c = work / "stage1_cur.c"
    subprocess.run(
        [str(seed_bin), "emit", str(STAGE1_SRC), str(stage1_c)],
        cwd=ROOT,
        check=True,
    )
    stage1_bin = work / "stage1_cur"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(stage1_c), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(stage1_bin)],
        cwd=ROOT,
        check=True,
    )
    return stage1_bin


class TestStage1FlattenObs1Guards(unittest.TestCase):
    _tmpdir: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_flatten_obs1_")
        cls.work = Path(cls._tmpdir.name)
        cls.stage1 = _resolve_stage1(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _run_check(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        fmx_path = self.work / name
        fmx_path.write_text(source, encoding="utf-8")
        return subprocess.run(
            [str(self.stage1), "check", str(fmx_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def _run_emit_tv_flatten(self, name: str, source: str) -> dict[str, Any]:
        fmx_path = self.work / name
        out_json = self.work / f"{name}.flatten.json"
        fmx_path.write_text(source, encoding="utf-8")
        res = subprocess.run(
            [str(self.stage1), "emit-tv", "--mode=flatten-audit", str(fmx_path), str(out_json)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"emit-tv --mode=flatten-audit failed for {name}:\nstdout={res.stdout}\nstderr={res.stderr}",
        )
        return json.loads(out_json.read_text(encoding="utf-8"))

    def test_positive_subtraction_cursor_guards_check_and_flatten_audit(self) -> None:
        source = """\
module flatten_obs1_pos;

@flatten
pub fn read_u32_le_ge(s: [u8], pos: usize) -> u32 {
    if pos <= s.len && s.len - pos >= 4 {
        let b0: u32 = s[pos] as u32;
        let b1: u32 = s[pos + 1] as u32;
        let b2: u32 = s[pos + 2] as u32;
        let b3: u32 = s[pos + 3] as u32;
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
    }
    return 0;
}

@flatten
pub fn read_u32_le_le(s: [u8], pos: usize) -> u32 {
    if pos <= s.len && 4 <= s.len - pos {
        let b0: u32 = s[pos] as u32;
        let b1: u32 = s[pos + 1] as u32;
        let b2: u32 = s[pos + 2] as u32;
        let b3: u32 = s[pos + 3] as u32;
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
    }
    return 0;
}

@flatten
pub fn read_u64_le_ge(s: [u8], pos: usize) -> u64 {
    if pos <= s.len && s.len - pos >= 8 {
        let b0: u64 = s[pos] as u64;
        let b1: u64 = s[pos + 1] as u64;
        let b2: u64 = s[pos + 2] as u64;
        let b3: u64 = s[pos + 3] as u64;
        let b4: u64 = s[pos + 4] as u64;
        let b5: u64 = s[pos + 5] as u64;
        let b6: u64 = s[pos + 6] as u64;
        let b7: u64 = s[pos + 7] as u64;
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
            | (b4 << 32) | (b5 << 40) | (b6 << 48) | (b7 << 56);
    }
    return 0;
}

@flatten
pub fn read_u64_le_le(s: [u8], pos: usize) -> u64 {
    if pos <= s.len && 8 <= s.len - pos {
        let b0: u64 = s[pos] as u64;
        let b1: u64 = s[pos + 1] as u64;
        let b2: u64 = s[pos + 2] as u64;
        let b3: u64 = s[pos + 3] as u64;
        let b4: u64 = s[pos + 4] as u64;
        let b5: u64 = s[pos + 5] as u64;
        let b6: u64 = s[pos + 6] as u64;
        let b7: u64 = s[pos + 7] as u64;
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
            | (b4 << 32) | (b5 << 40) | (b6 << 48) | (b7 << 56);
    }
    return 0;
}

@flatten
pub fn read_u32_le_nested_and_early_return(s: [u8], pos: usize) -> u32 {
    if pos > s.len {
        return 0;
    }
    if 4 <= s.len - pos {
        let b0: u32 = s[pos] as u32;
        let b1: u32 = s[pos + 1] as u32;
        let b2: u32 = s[pos + 2] as u32;
        let b3: u32 = s[pos + 3] as u32;
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
    }
    return 0;
}

@flatten
pub fn sum_u32_chunks_sub_guard(s: [u8]) -> u64 {
    var pos: usize = 0;
    var acc: u64 = 0;
    while pos <= s.len && s.len - pos >= 4 {
        let b0: u64 = s[pos] as u64;
        let b1: u64 = s[pos + 1] as u64;
        let b2: u64 = s[pos + 2] as u64;
        let b3: u64 = s[pos + 3] as u64;
        acc = @wrap_add.[u64](acc, b0 + b1 + b2 + b3);
        pos += 4;
    }
    return acc;
}
"""
        chk = self._run_check("pos_obs1.fmx", source)
        self.assertEqual(
            chk.returncode,
            0,
            f"Positive OBS-1 guards unexpectedly failed check:\nstdout={chk.stdout}\nstderr={chk.stderr}",
        )

        witness = self._run_emit_tv_flatten("pos_obs1.fmx", source)
        expected_fns = {
            "read_u32_le_ge",
            "read_u32_le_le",
            "read_u64_le_ge",
            "read_u64_le_le",
            "read_u32_le_nested_and_early_return",
            "sum_u32_chunks_sub_guard",
        }
        fns = witness.get("functions", [])
        by_name = {fn["name"]: fn for fn in fns}
        self.assertTrue(expected_fns.issubset(by_name.keys()), f"Missing functions in witness: {by_name.keys()}")
        for fn_name in sorted(expected_fns):
            entry = by_name[fn_name]
            self.assertTrue(entry.get("flattenAnnotated"), f"{fn_name}: expected flattenAnnotated=True")
            self.assertEqual(entry.get("escapeMax"), "NoEscape", f"{fn_name}: expected NoEscape, got {entry}")
            self.assertTrue(entry.get("aliasingDisjoint"), f"{fn_name}: expected aliasingDisjoint=True, got {entry}")
            self.assertEqual(entry.get("indirectCallCount"), 0, f"{fn_name}: expected indirectCallCount=0, got {entry}")
            self.assertEqual(entry.get("topIntervalCount"), 0, f"{fn_name}: expected topIntervalCount=0, got {entry}")
            self.assertEqual(
                entry.get("residualAssertCount"), 0, f"{fn_name}: expected residualAssertCount=0, got {entry}"
            )
            self.assertEqual(entry.get("effectMask"), 0, f"{fn_name}: expected effectMask=0, got {entry}")

    def test_negative_unguarded_subtraction_ge_rejected_with_e6001(self) -> None:
        source = """\
module flatten_obs1_neg_ge;

@flatten
pub fn bad_read_u32_le_ge(s: [u8], pos: usize) -> u32 {
    if s.len - pos >= 4 {
        let b0: u32 = s[pos] as u32;
        let b1: u32 = s[pos + 1] as u32;
        let b2: u32 = s[pos + 2] as u32;
        let b3: u32 = s[pos + 3] as u32;
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
    }
    return 0;
}
"""
        chk = self._run_check("neg_obs1_ge.fmx", source)
        self.assertNotEqual(chk.returncode, 0, "Expected E6001 rejection without `pos <= s.len`")
        combined = chk.stdout + chk.stderr
        self.assertIn("E6001", combined, f"Expected E6001 diagnostic, got:\n{combined}")

    def test_negative_unguarded_subtraction_le_rejected_with_e6001(self) -> None:
        source = """\
module flatten_obs1_neg_le;

@flatten
pub fn bad_read_u64_le_le(s: [u8], pos: usize) -> u64 {
    if 8 <= s.len - pos {
        let b0: u64 = s[pos] as u64;
        let b1: u64 = s[pos + 1] as u64;
        let b2: u64 = s[pos + 2] as u64;
        let b3: u64 = s[pos + 3] as u64;
        let b4: u64 = s[pos + 4] as u64;
        let b5: u64 = s[pos + 5] as u64;
        let b6: u64 = s[pos + 6] as u64;
        let b7: u64 = s[pos + 7] as u64;
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
            | (b4 << 32) | (b5 << 40) | (b6 << 48) | (b7 << 56);
    }
    return 0;
}
"""
        chk = self._run_check("neg_obs1_le.fmx", source)
        self.assertNotEqual(chk.returncode, 0, "Expected E6001 rejection without `pos <= s.len`")
        combined = chk.stdout + chk.stderr
        self.assertIn("E6001", combined, f"Expected E6001 diagnostic, got:\n{combined}")

    def test_negative_disjunction_and_reversed_order_rejected_with_e6001(self) -> None:
        disj_source = """\
module flatten_obs1_neg_disj;

@flatten
pub fn bad_disjunction(s: [u8], pos: usize) -> u32 {
    if pos <= s.len || s.len - pos >= 4 {
        let b0: u32 = s[pos] as u32;
        let b1: u32 = s[pos + 1] as u32;
        let b2: u32 = s[pos + 2] as u32;
        let b3: u32 = s[pos + 3] as u32;
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
    }
    return 0;
}
"""
        chk_disj = self._run_check("neg_obs1_disj.fmx", disj_source)
        self.assertNotEqual(chk_disj.returncode, 0, "Expected E6001 rejection on disjunction")
        self.assertIn("E6001", chk_disj.stdout + chk_disj.stderr)

        rev_source = """\
module flatten_obs1_neg_rev;

@flatten
pub fn bad_reversed(s: [u8], pos: usize) -> u32 {
    if s.len - pos >= 4 && pos <= s.len {
        let b0: u32 = s[pos] as u32;
        let b1: u32 = s[pos + 1] as u32;
        let b2: u32 = s[pos + 2] as u32;
        let b3: u32 = s[pos + 3] as u32;
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
    }
    return 0;
}
"""
        chk_rev = self._run_check("neg_obs1_rev.fmx", rev_source)
        self.assertNotEqual(chk_rev.returncode, 0, "Expected E6001 rejection when `pos <= s.len` does not dominate")
        self.assertIn("E6001", chk_rev.stdout + chk_rev.stderr)

    def test_negative_while_mutating_pos_with_only_outer_guard_rejected_with_e6001(self) -> None:
        source = """\
module flatten_obs1_neg_while;

@flatten
pub fn bad_while_outer_guard(s: [u8]) -> u64 {
    var pos: usize = 0;
    var acc: u64 = 0;
    if pos <= s.len {
        while s.len - pos >= 4 {
            let b0: u64 = s[pos] as u64;
            let b1: u64 = s[pos + 1] as u64;
            let b2: u64 = s[pos + 2] as u64;
            let b3: u64 = s[pos + 3] as u64;
            acc = @wrap_add.[u64](acc, b0 + b1 + b2 + b3);
            pos += 8;
        }
    }
    return acc;
}
"""
        chk = self._run_check("neg_obs1_while.fmx", source)
        self.assertNotEqual(chk.returncode, 0, "Expected E6001 rejection for while loop mutating pos under outer guard")
        self.assertIn("E6001", chk.stdout + chk.stderr)

    def test_negative_off_by_one_subtraction_guards_rejected_with_e6001(self) -> None:
        cases = [
            (
                "neg_obs1_off_by_one_4_le.fmx",
                """\
module flatten_obs1_neg_obo4_le;

@flatten
pub fn bad_obo_u32_le(s: [u8], pos: usize) -> u32 {
    if pos <= s.len && 3 <= s.len - pos {
        return (s[pos] as u32) | ((s[pos + 3] as u32) << 24);
    }
    return 0;
}
""",
            ),
            (
                "neg_obs1_off_by_one_4_ge.fmx",
                """\
module flatten_obs1_neg_obo4_ge;

@flatten
pub fn bad_obo_u32_ge(s: [u8], pos: usize) -> u32 {
    if pos <= s.len && s.len - pos >= 3 {
        return (s[pos] as u32) | ((s[pos + 3] as u32) << 24);
    }
    return 0;
}
""",
            ),
            (
                "neg_obs1_off_by_one_8_le.fmx",
                """\
module flatten_obs1_neg_obo8_le;

@flatten
pub fn bad_obo_u64_le(s: [u8], pos: usize) -> u64 {
    if pos <= s.len && 7 <= s.len - pos {
        return (s[pos] as u64) | ((s[pos + 7] as u64) << 56);
    }
    return 0;
}
""",
            ),
        ]
        for fname, source in cases:
            with self.subTest(case=fname):
                chk = self._run_check(fname, source)
                self.assertNotEqual(chk.returncode, 0, f"Expected E6001 rejection for {fname}")
                combined = chk.stdout + chk.stderr
                self.assertIn("E6001", combined, f"Expected E6001 diagnostic for {fname}, got:\n{combined}")


if __name__ == "__main__":
    unittest.main()
