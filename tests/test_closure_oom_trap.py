"""Contract tests for deterministic OOM trapping in owned closure constructors."""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase, run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, run_cmd as _run


class ClosureOomTrapTests(Stage1TestCase):
    work_prefix = "fmx_closure_oom_trap_"

    def _emit_capturing_closure(self, name: str) -> tuple[str, str]:
        src = """module test_cl_oom_trap;

fn make_adder(k: i64) -> sink fn(i64) -> i64 using (Alloc) {
    return sink [k] fn(x: i64) -> i64 {
        return x + k;
    };
}

fn main() -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    let r: i64 = f(32);
    if r == 42 {
        return 0;
    }
    return 1;
}
"""
        fmx = self.work / f"{name}.fmx"
        c_file = self.work / f"{name}.c"
        fmx.write_text(src, encoding="utf-8")
        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"{chk.stdout}\n{chk.stderr}")
        em = _run([str(self.fermix1), "emit", str(fmx), str(c_file)])
        self.assertEqual(em.returncode, 0, f"{em.stdout}\n{em.stderr}")
        return str(c_file), c_file.read_text(encoding="utf-8")

    def test_mkocl_emits_oom_trap_and_runs_cleanly(self) -> None:
        c_path, c_text = self._emit_capturing_closure("cl_oom_ok")
        self.assertIn("__fmx_mkocl_", c_text)
        self.assertIn("if (__fmx_e == NULL) {", c_text)
        self.assertIn(
            'FMX_TRAP_MSG(FMX_TRAP_CONTRACT, "fermix trap: closure env allocation failed");',
            c_text,
        )
        self.assertNotIn("if (__fmx_e != NULL)", c_text)

        bin_file = self.work / "cl_oom_ok"
        cc_res = _run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-pipe",
                c_path,
                "-o",
                str(bin_file),
            ]
        )
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}")
        run_res = _run([str(bin_file)])
        self.assertEqual(run_res.returncode, 0, f"{run_res.stdout}\n{run_res.stderr}")

    def test_mkocl_traps_when_malloc_returns_null(self) -> None:
        c_path, c_text = self._emit_capturing_closure("cl_oom_fail")
        # Redirect malloc inside the emitted TU to deterministically simulate OOM.
        patched_c = self.work / "cl_oom_fail_oom.c"
        oom_shim = (
            "#include <stddef.h>\n"
            "static void *fmx_test_fail_malloc(size_t n) { (void)n; return NULL; }\n"
            "#define malloc fmx_test_fail_malloc\n"
        )
        patched_c.write_text(
            c_text.replace("#include <stdlib.h>\n", "#include <stdlib.h>\n" + oom_shim, 1),
            encoding="utf-8",
        )
        bin_file = self.work / "cl_oom_fail_oom"
        cc_res = _run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-pipe",
                str(patched_c),
                "-o",
                str(bin_file),
            ]
        )
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}")
        run_res: subprocess.CompletedProcess[str] = _run([str(bin_file)])
        self.assertNotEqual(run_res.returncode, 0, "Expected abort/trap on NULL malloc")
        self.assertIn(
            "fermix trap: closure env allocation failed",
            run_res.stderr,
        )


if __name__ == "__main__":
    unittest.main()
