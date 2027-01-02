"""Contract tests for comma-separated awaited async fn call arguments.

Ensures `fmx_future_<cname>_init(...)` separates multiple arguments with `, `
while `defer`/`errdefer` cleanup bodies continue to separate statements with `; `.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )


class AsyncAwaitArgSepContractTests(unittest.TestCase):
    """Verify async await argument separation vs cleanup statement separation."""

    def _emit_compile_run(
        self, name: str, source: str, harness_c: str
    ) -> tuple[str, subprocess.CompletedProcess[str]]:
        cc = find_cc()
        with tempfile.TemporaryDirectory(prefix=f"fmx_async_arg_sep_{name}_") as td:
            work = Path(td)
            fermix1 = resolve_stage1_compiler(work, cc)
            fmx_path = work / f"{name}.fmx"
            out_c = work / f"{name}.c"
            harness_path = work / f"{name}_harness.c"
            bin_path = work / f"{name}{EXE_SUFFIX}"

            fmx_path.write_text(source, encoding="utf-8")
            emit_res = run_cmd([str(fermix1), "emit", str(fmx_path), str(out_c)])
            self.assertEqual(
                emit_res.returncode,
                0,
                f"emit failed for {name}:\n{emit_res.stdout}\n{emit_res.stderr}",
            )
            emitted_c = out_c.read_text(encoding="utf-8")
            harness_path.write_text(f"{emitted_c}\n{harness_c}\n", encoding="utf-8")

            compile_cmd = [
                cc,
                "-std=c2x",
                "-O2",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(harness_path),
                str(RUNTIME_C),
                "-pthread",
                "-o",
                str(bin_path),
            ]
            comp_res = run_cmd(compile_cmd)
            self.assertEqual(
                comp_res.returncode,
                0,
                f"C compile failed for {name}:\n{comp_res.stdout}\n{comp_res.stderr}\n"
                f"--- emitted C ---\n{emitted_c}",
            )
            run_res = run_cmd([str(bin_path)])
            self.assertEqual(
                run_res.returncode,
                0,
                f"binary failed for {name}:\n{run_res.stdout}\n{run_res.stderr}",
            )
            return emitted_c, run_res

    def test_multi_arg_and_expr_arg_awaited_calls(self) -> None:
        src = r"""
async fn add2(a: i64, b: i64) -> i64 {
    let r: i64 = (a + b).await;
    return r;
}

async fn mix3(a: i64, b: i64, c: i64) -> i64 {
    let s: i64 = (a * 100 + b * 10 + c).await;
    return s;
}

async fn caller(x: i64, y: i64) -> i64 {
    let p: i64 = add2(x + 1, y * 2).await;
    let q: i64 = mix3(x, y + 3, p - 4).await;
    return p + q;
}
"""
        harness = r"""
#include <assert.h>
#include <stdio.h>

int main(void) {
    /* x=2, y=5 -> p = add2(3, 10) = 13; q = mix3(2, 8, 9) = 289; return 302 */
    FmxContext cx = { .poll_count = 0, .step_ready_on_poll = {1, 2, 3, 4}, .step_err = {0, 0, 0, 0} };
    FmxFuture_caller f = fmx_future_caller_init(2, 5);
    FmxPollI64 res = { .tag = FMX_POLL_PENDING, .value = 0, .err = 0 };
    for (int i = 0; i < 16 && res.tag == FMX_POLL_PENDING; i++) {
        res = fmx_future_caller_poll(&f, &cx);
    }
    assert(res.tag == FMX_POLL_READY_OK);
    assert(res.value == 302);
    puts("multi_arg_await_ok");
    return 0;
}
"""
        emitted_c, run_res = self._emit_compile_run("multi_arg", src, harness)
        self.assertIn("fmx_future_add2_init(", emitted_c)
        self.assertIn("fmx_future_mix3_init(", emitted_c)
        self.assertNotIn("fmx_future_add2_init(self->x + 1; ", emitted_c)
        self.assertNotIn("fmx_future_mix3_init(self->x; ", emitted_c)
        self.assertIn("multi_arg_await_ok", run_res.stdout)

    def test_zero_arg_and_one_arg_awaited_calls(self) -> None:
        src = r"""
async fn zero_arg() -> i64 {
    let v: i64 = (40).await;
    return v + 2;
}

async fn one_arg(x: i64) -> i64 {
    let v: i64 = (x * 3).await;
    return v + 1;
}

async fn entry(n: i64) -> i64 {
    let a: i64 = zero_arg().await;
    let b: i64 = one_arg(n).await;
    return a + b;
}
"""
        harness = r"""
#include <assert.h>
#include <stdio.h>

int main(void) {
    /* a = 42, b = 5*3+1 = 16 -> 58 */
    FmxContext cx = { .poll_count = 0, .step_ready_on_poll = {1, 2, 3, 4}, .step_err = {0, 0, 0, 0} };
    FmxFuture_entry f = fmx_future_entry_init(5);
    FmxPollI64 res = { .tag = FMX_POLL_PENDING, .value = 0, .err = 0 };
    for (int i = 0; i < 16 && res.tag == FMX_POLL_PENDING; i++) {
        res = fmx_future_entry_poll(&f, &cx);
    }
    assert(res.tag == FMX_POLL_READY_OK);
    assert(res.value == 58);
    puts("zero_one_arg_await_ok");
    return 0;
}
"""
        emitted_c, run_res = self._emit_compile_run("zero_one_arg", src, harness)
        self.assertIn("fmx_future_zero_arg_init()", emitted_c)
        self.assertIn("fmx_future_one_arg_init(self->n)", emitted_c)
        self.assertIn("zero_one_arg_await_ok", run_res.stdout)

    def test_multi_stmt_defer_and_errdefer_preserve_semicolon(self) -> None:
        src = r"""
extern "C" fn record_ev(code: i64);

async fn cleanup_case(x: i64) -> i64 ! i64 using (FFI) {
    defer { record_ev(1); record_ev(2); }
    errdefer { record_ev(10); record_ev(20); }
    let r: i64 = (x + 1).await;
    return r;
}
"""
        harness = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>

static int g_ev[16];
static int g_ev_n = 0;

static void reset_ev(void) {
    g_ev_n = 0;
    memset(g_ev, 0, sizeof(g_ev));
}

void record_ev(int64_t code) {
    assert(g_ev_n < 16);
    g_ev[g_ev_n++] = (int)code;
}

int main(void) {
    /* Normal exit: defer runs both statements (1, 2); errdefer skipped */
    reset_ev();
    FmxContext cx_ok = { .poll_count = 0, .step_ready_on_poll = {1}, .step_err = {0} };
    FmxFuture_cleanup_case f_ok = fmx_future_cleanup_case_init(41);
    FmxPollI64 r_ok = fmx_future_cleanup_case_poll(&f_ok, &cx_ok);
    assert(r_ok.tag == FMX_POLL_READY_OK && r_ok.value == 42);
    assert(g_ev_n == 2 && g_ev[0] == 1 && g_ev[1] == 2);

    /* Error exit: errdefer runs (10, 20) then defer runs (1, 2) in LIFO order */
    reset_ev();
    FmxContext cx_err = { .poll_count = 0, .step_ready_on_poll = {1}, .step_err = {77} };
    FmxFuture_cleanup_case f_err = fmx_future_cleanup_case_init(9);
    FmxPollI64 r_err = fmx_future_cleanup_case_poll(&f_err, &cx_err);
    assert(r_err.tag == FMX_POLL_READY_ERR && r_err.err == 77);
    assert(g_ev_n == 4 && g_ev[0] == 10 && g_ev[1] == 20 && g_ev[2] == 1 && g_ev[3] == 2);

    puts("multi_stmt_defer_ok");
    return 0;
}
"""
        emitted_c, run_res = self._emit_compile_run("multi_stmt_defer", src, harness)
        self.assertIn("record_ev(1); record_ev(2);", emitted_c)
        self.assertIn("record_ev(10); record_ev(20);", emitted_c)
        self.assertIn("multi_stmt_defer_ok", run_res.stdout)


if __name__ == "__main__":
    unittest.main()
