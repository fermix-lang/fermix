#!/usr/bin/env python3
"""End-to-end tests for monomorphized generic payload enums and generic match."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"


def _resolve_stage1() -> Path:
    for env in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN", "FERMIX_STAGE1"):
        val = os.environ.get(env)
        if val and Path(val).is_file():
            return Path(val)
    for cand in (
        ROOT / "bootstrap" / "stage1" / "fermix1",
        ROOT / "build" / "fermix1",
        ROOT / "fermix1",
    ):
        if cand.is_file():
            return cand
    raise RuntimeError("No Stage-1 compiler binary found")


def _resolve_cc() -> str:
    env_cc = os.environ.get("CC")
    if env_cc and shutil.which(env_cc):
        return env_cc
    for cand in ("gcc", "clang", "cc"):
        if shutil.which(cand):
            return cand
    raise RuntimeError("No C23 compiler found")


class GenericPayloadEnumTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1()
        cls.cc = _resolve_cc()

    def _run_case(self, name: str, source: str) -> str:
        with tempfile.TemporaryDirectory(prefix=f"fmx_gen_enum_{name}_") as td:
            fp = Path(td) / f"{name}.fmx"
            cp = Path(td) / f"{name}.c"
            exe = Path(td) / (f"{name}.exe" if sys.platform == "win32" else name)
            fp.write_text(source, encoding="utf-8")

            chk = subprocess.run(
                [str(self.fermix), "check", str(fp)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(chk.returncode, 0, f"[{name}] check failed:\n{chk.stdout}\n{chk.stderr}")

            em = subprocess.run(
                [str(self.fermix), str(fp), str(cp)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(em.returncode, 0, f"[{name}] emit failed:\n{em.stdout}\n{em.stderr}")
            c_text = cp.read_text(encoding="utf-8", errors="replace")

            cc_cmd = [
                self.cc,
                "-std=c23",
                "-Wall",
                "-Wextra",
                "-pedantic-errors",
                "-Werror",
                f"-I{RUNTIME_DIR}",
                str(cp),
                str(RUNTIME_C),
                "-o",
                str(exe),
            ]
            if sys.platform != "win32":
                cc_cmd.insert(-2, "-lm")
            cc = subprocess.run(cc_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(cc.returncode, 0, f"[{name}] C compile failed:\n{cc.stderr}\n--- C ---\n{c_text}")

            rn = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(rn.returncode, 0, f"[{name}] runtime failed: rc={rn.returncode}\n{rn.stderr}")
            return c_text

    def test_generic_option_match_and_construct(self) -> None:
        src = """
enum MyOpt[T] {
    None,
    Some(T),
}

fn make_opt[T](ok: bool, val: T) -> MyOpt[T] {
    if ok {
        return MyOpt.Some(val);
    }
    return MyOpt.None;
}

fn unwrap_or[T](o: MyOpt[T], dflt: T) -> T {
    return match o {
        MyOpt.Some(v) => v,
        MyOpt.None => dflt,
    };
}

fn main() -> i32 {
    let a: MyOpt[i64] = MyOpt.[i64].Some(42);
    let b: MyOpt[i64] = MyOpt.[i64].None;
    let c: MyOpt[bool] = make_opt.[bool](true, true);
    let d: MyOpt[bool] = make_opt.[bool](false, true);
    if unwrap_or.[i64](a, 0) != 42 { return 1; }
    if unwrap_or.[i64](b, 99) != 99 { return 2; }
    if !unwrap_or.[bool](c, false) { return 3; }
    if unwrap_or.[bool](d, false) { return 4; }
    return 0;
}
"""
        c_text = self._run_case("myopt", src)
        self.assertIn("typedef struct MyOpt__i64", c_text)
        self.assertIn("typedef struct MyOpt__bool", c_text)

    def test_two_param_generic_payload_enum(self) -> None:
        src = """
enum Either[A, B] {
    Left(A),
    Right(B),
}

fn pick_left[A, B](e: Either[A, B], fallback: A) -> A {
    return match e {
        Either.Left(x) => x,
        Either.Right(_) => fallback,
    };
}

fn main() -> i32 {
    let l: Either[i64, bool] = Either.[i64, bool].Left(77);
    let r: Either[i64, bool] = Either.[i64, bool].Right(true);
    if pick_left.[i64, bool](l, 1) != 77 { return 1; }
    if pick_left.[i64, bool](r, 12) != 12 { return 2; }
    return 0;
}
"""
        c_text = self._run_case("either", src)
        self.assertIn("typedef struct Either__i64__bool", c_text)


if __name__ == "__main__":
    unittest.main()
