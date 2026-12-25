"""Contract tests for BCE across compound || early-exit guards and equal-length slices."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_stage1_bin() -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    candidate = ROOT / "target/fermix1"
    if candidate.is_file():
        return candidate
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


def _extract_fn_body(c_src: str, fn_name: str) -> str:
    m = re.search(rf"\b{re.escape(fn_name)}\s*\([^)]*\)\s*\{{", c_src)
    if not m:
        raise AssertionError(f"function {fn_name!r} not found in emitted C")
    depth = 0
    i = m.end() - 1
    while i < len(c_src):
        ch = c_src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return c_src[m.start() : i + 1]
        i += 1
    raise AssertionError(f"unterminated body for {fn_name!r}")


class TestBceOrGuardAndEqLen(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = os.environ.get("CC", "gcc")

    def _emit_c(self, fmx_path: Path, out_c: Path) -> str:
        res = subprocess.run(
            [str(self.fermix), "emit", str(fmx_path), str(out_c)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"emit failed:\n{res.stderr}\n{res.stdout}")
        return out_c.read_text(encoding="utf-8")

    def _compile_and_run(self, c_path: Path, bin_path: Path, opt: str = "-O2") -> subprocess.CompletedProcess[str]:
        comp = subprocess.run(
            [
                self.cc,
                "-pipe",
                "-std=c23",
                opt,
                "-Wall",
                "-Wextra",
                "-Wno-sign-compare",
                "-Werror",
                "-I",
                str(ROOT / "runtime"),
                str(c_path),
                str(ROOT / "runtime/fermix_std.c"),
                *([] if os.name == "nt" else ["-pthread"]),
                "-lm",
                "-o",
                str(bin_path),
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(comp.returncode, 0, f"C compile failed:\n{comp.stderr}\n{comp.stdout}")
        return subprocess.run([str(bin_path)], cwd=ROOT, check=False, capture_output=True, text=True)

    def test_or_guard_and_eq_len_eliminate_idx_checks(self) -> None:
        src = """module bce_or_guard_eq_len_pos;

export fn apply_transfer(
    inout accounts: Slice[i64],
    inout buckets: Slice[i64],
    from_idx: usize,
    to_idx: usize
) -> i64
    where requires(accounts.len == buckets.len)
{
    if from_idx >= accounts.len || to_idx >= accounts.len || from_idx == to_idx {
        return -1;
    }
    let a: i64 = accounts[from_idx];
    let b: i64 = accounts[to_idx];
    let c: i64 = buckets[from_idx];
    return a + b + c;
}

export fn apply_transfer_reversed_cmp(
    in accounts: Slice[i64],
    in buckets: Slice[i64],
    from_idx: usize,
    to_idx: usize
) -> i64
    where requires(accounts.len == buckets.len)
{
    if accounts.len <= from_idx || accounts.len <= to_idx || from_idx == to_idx {
        return -1;
    }
    return accounts[from_idx] + accounts[to_idx] + buckets[from_idx];
}

fn main() -> i32 {
    var acc: [i64; 4] = [10, 20, 30, 40];
    var bkt: [i64; 4] = [1, 2, 3, 4];
    let r1: i64 = apply_transfer(inout acc, inout bkt, 1, 2);
    let r2: i64 = apply_transfer(inout acc, inout bkt, 4, 2);
    let r3: i64 = apply_transfer(inout acc, inout bkt, 2, 2);
    let r4: i64 = apply_transfer_reversed_cmp(in acc, in bkt, 0, 3);
    if r1 == 52 && r2 == -1 && r3 == -1 && r4 == 51 {
        return 0;
    }
    return 1;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_bce_or_pos_") as td:
            fmx_path = Path(td) / "pos.fmx"
            c_path = Path(td) / "pos.c"
            bin_path = Path(td) / "pos_bin"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)
            for fn_name in ("apply_transfer", "apply_transfer_reversed_cmp"):
                body = _extract_fn_body(c_src, fn_name)
                self.assertNotIn("fmx_idx_check", body, f"unexpected fmx_idx_check in {fn_name}:\n{body}")

            run = self._compile_and_run(c_path, bin_path, opt="-O2")
            self.assertEqual(run.returncode, 0, f"unexpected rc={run.returncode}: {run.stderr}")

    def test_soundness_negative_retains_idx_checks(self) -> None:
        src = """module bce_or_guard_eq_len_neg;

export fn non_exiting_guard(
    in accounts: Slice[i64],
    in buckets: Slice[i64],
    from_idx: usize,
    to_idx: usize
) -> i64
    where requires(accounts.len == buckets.len)
{
    var flag: i64 = 0;
    if from_idx >= accounts.len || to_idx >= accounts.len {
        flag = 1;
    }
    return flag + accounts[from_idx] + buckets[from_idx];
}

export fn mutated_idx_after_guard(
    in accounts: Slice[i64],
    in buckets: Slice[i64],
    mut_idx: usize,
    to_idx: usize
) -> i64
    where requires(accounts.len == buckets.len)
{
    var idx: usize = mut_idx;
    if idx >= accounts.len || to_idx >= accounts.len {
        return -1;
    }
    idx += 1;
    return accounts[idx] + buckets[idx];
}

export fn signed_idx_without_nonneg(
    in accounts: Slice[i64],
    in buckets: Slice[i64],
    from_idx: i64,
    to_idx: i64
) -> i64
    where requires(accounts.len == buckets.len)
{
    if from_idx >= accounts.len || to_idx >= accounts.len {
        return -1;
    }
    return accounts[from_idx] + buckets[from_idx];
}

export fn and_guard_not_disjunctive(
    in accounts: Slice[i64],
    in buckets: Slice[i64],
    from_idx: usize,
    to_idx: usize
) -> i64
    where requires(accounts.len == buckets.len)
{
    if from_idx >= accounts.len && to_idx >= accounts.len {
        return -1;
    }
    return accounts[from_idx] + buckets[from_idx];
}

fn main() -> i32 {
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_bce_or_neg_") as td:
            fmx_path = Path(td) / "neg.fmx"
            c_path = Path(td) / "neg.c"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)
            for fn_name in (
                "non_exiting_guard",
                "mutated_idx_after_guard",
                "signed_idx_without_nonneg",
                "and_guard_not_disjunctive",
            ):
                body = _extract_fn_body(c_src, fn_name)
                self.assertIn("fmx_idx_check", body, f"expected fmx_idx_check in {fn_name}:\n{body}")


if __name__ == "__main__":
    unittest.main()
