"""End-to-end Stage-1 tests for stackless async control-flow lowering,
zero-heap nested child futures, and fallible error propagation.
"""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, run_cmd


class AsyncStateMachineLoweringTests(Stage1TestCase):
    work_prefix = "fmx_async_sm_"

    def _compile_emit_run(
        self, name: str, source: str, harness_c: str
    ) -> tuple[str, subprocess.CompletedProcess[str]]:
        return self.check_emit_compile_run(
            name,
            source,
            link_runtime=True,
            extra_c_harness=harness_c,
        )

    def test_if_else_branch_await_lowering(self) -> None:
        src = r"""
async fn branch_pick(flag: i64, x: i64) -> i64 {
    var acc: i64 = 0;
    if flag == 1 {
        let a: i64 = (x + 10).await;
        acc = a * 2;
    } else if flag == 2 {
        let b: i64 = (x + 20).await;
        acc = b + 5;
    } else {
        acc = x - 1;
    }
    return acc;
}
"""
        harness = r"""
#include <assert.h>
#include <stdio.h>

int main(void) {
    /* flag == 1 -> takes then-branch await */
    FmxContext cx1 = { .poll_count = 0, .step_ready_on_poll = {2}, .step_err = {0} };
    FmxFuture_branch_pick f1 = fmx_future_branch_pick_init(1, 5);
    assert(fmx_future_branch_pick_poll(&f1, &cx1).tag == FMX_POLL_PENDING);
    FmxPollI64 r1 = fmx_future_branch_pick_poll(&f1, &cx1);
    assert(r1.tag == FMX_POLL_READY_OK && r1.value == 30);

    /* flag == 2 -> takes else-if await */
    FmxContext cx2 = { .poll_count = 0, .step_ready_on_poll = {0, 2}, .step_err = {0, 0} };
    FmxFuture_branch_pick f2 = fmx_future_branch_pick_init(2, 7);
    assert(fmx_future_branch_pick_poll(&f2, &cx2).tag == FMX_POLL_PENDING);
    FmxPollI64 r2 = fmx_future_branch_pick_poll(&f2, &cx2);
    assert(r2.tag == FMX_POLL_READY_OK && r2.value == 32);

    /* flag == 0 -> else branch without await completes on first poll */
    FmxContext cx3 = { .poll_count = 0, .step_ready_on_poll = {99, 99}, .step_err = {0, 0} };
    FmxFuture_branch_pick f3 = fmx_future_branch_pick_init(0, 9);
    FmxPollI64 r3 = fmx_future_branch_pick_poll(&f3, &cx3);
    assert(r3.tag == FMX_POLL_READY_OK && r3.value == 8);

    puts("async_if_else_ok");
    return 0;
}
"""
        emitted_c, run_res = self._compile_emit_run("branch_pick", src, harness)
        self.assertIn("typedef struct FmxFuture_branch_pick", emitted_c)
        self.assertIn("async_if_else_ok", run_res.stdout)

    def test_while_and_loop_await_with_break_continue(self) -> None:
        src = r"""
async fn loop_sum(n: i64) -> i64 {
    var i: i64 = 0;
    var sum: i64 = 0;
    while i < n {
        i = i + 1;
        if i == 2 {
            continue;
        }
        let v: i64 = (i * 10).await;
        sum = sum + v;
    }
    loop {
        let extra: i64 = (3).await;
        sum = sum + extra;
        break;
    }
    return sum;
}
"""
        harness = r"""
#include <assert.h>
#include <stdio.h>

int main(void) {
    /* n=4 skips i=2, adds 10+30+40=80 in while, plus 3 in loop = 83 */
    FmxContext cx = { .poll_count = 0, .step_ready_on_poll = {2, 3}, .step_err = {0, 0} };
    FmxFuture_loop_sum f = fmx_future_loop_sum_init(4);
    assert(fmx_future_loop_sum_poll(&f, &cx).tag == FMX_POLL_PENDING); /* poll 1: pending in while */
    assert(fmx_future_loop_sum_poll(&f, &cx).tag == FMX_POLL_PENDING); /* poll 2: while ready, loop pending */
    FmxPollI64 r = fmx_future_loop_sum_poll(&f, &cx);                   /* poll 3: loop ready */
    assert(r.tag == FMX_POLL_READY_OK && r.value == 83);
    puts("async_loop_ok");
    return 0;
}
"""
        emitted_c, run_res = self._compile_emit_run("loop_sum", src, harness)
        self.assertIn("typedef struct FmxFuture_loop_sum", emitted_c)
        self.assertIn("async_loop_ok", run_res.stdout)

    def test_match_arm_await_lowering(self) -> None:
        src = r"""
async fn dispatch_op(op: i64, x: i64) -> i64 {
    var out: i64 = 0;
    match op {
        1 => {
            let v: i64 = (x + 100).await;
            out = v;
        }
        2 => {
            let w: i64 = (x * 3).await;
            out = w + 1;
        }
        _ => {
            out = -1;
        }
    }
    return out;
}
"""
        harness = r"""
#include <assert.h>
#include <stdio.h>

int main(void) {
    FmxContext cx1 = { .poll_count = 0, .step_ready_on_poll = {2, 0}, .step_err = {0, 0} };
    FmxFuture_dispatch_op f1 = fmx_future_dispatch_op_init(1, 7);
    assert(fmx_future_dispatch_op_poll(&f1, &cx1).tag == FMX_POLL_PENDING);
    FmxPollI64 r1 = fmx_future_dispatch_op_poll(&f1, &cx1);
    assert(r1.tag == FMX_POLL_READY_OK && r1.value == 107);

    FmxContext cx2 = { .poll_count = 0, .step_ready_on_poll = {0, 2}, .step_err = {0, 0} };
    FmxFuture_dispatch_op f2 = fmx_future_dispatch_op_init(2, 5);
    assert(fmx_future_dispatch_op_poll(&f2, &cx2).tag == FMX_POLL_PENDING);
    FmxPollI64 r2 = fmx_future_dispatch_op_poll(&f2, &cx2);
    assert(r2.tag == FMX_POLL_READY_OK && r2.value == 16);

    FmxContext cx3 = { .poll_count = 0, .step_ready_on_poll = {99, 99}, .step_err = {0, 0} };
    FmxFuture_dispatch_op f3 = fmx_future_dispatch_op_init(9, 5);
    FmxPollI64 r3 = fmx_future_dispatch_op_poll(&f3, &cx3);
    assert(r3.tag == FMX_POLL_READY_OK && r3.value == -1);

    puts("async_match_ok");
    return 0;
}
"""
        emitted_c, run_res = self._compile_emit_run("dispatch_op", src, harness)
        self.assertIn("typedef struct FmxFuture_dispatch_op", emitted_c)
        self.assertIn("async_match_ok", run_res.stdout)

    def test_nested_zero_heap_child_future_and_cascading_cancel(self) -> None:
        src = r"""
extern "C" fn record_ev(code: i64);

async fn child_work(x: i64) -> i64 ! i64 using (FFI) {
    defer { record_ev(1); }
    errdefer { record_ev(2); }
    let v: i64 = (x + 40).await;
    return v * 2;
}

@max_future_bytes(256)
async fn parent_work(base: i64) -> i64 ! i64 using (FFI) {
    defer { record_ev(10); }
    errdefer { record_ev(20); }
    let c: i64 = child_work(base).await?;
    return c + 5;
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
    /* Normal nested completion: child ready on poll 2 */
    reset_ev();
    FmxContext cx = { .poll_count = 0, .step_ready_on_poll = {2}, .step_err = {0} };
    FmxFuture_parent_work p = fmx_future_parent_work_init(2);
    assert(fmx_future_parent_work_poll(&p, &cx).tag == FMX_POLL_PENDING);
    FmxPollI64 res = fmx_future_parent_work_poll(&p, &cx);
    assert(res.tag == FMX_POLL_READY_OK && res.value == (42 * 2) + 5);
    assert(g_ev_n == 2 && g_ev[0] == 1 && g_ev[1] == 10);

    /* Child error propagates to parent errdefer + defer in LIFO order */
    reset_ev();
    FmxContext cx_err = { .poll_count = 0, .step_ready_on_poll = {1}, .step_err = {77} };
    FmxFuture_parent_work pe = fmx_future_parent_work_init(2);
    FmxPollI64 er = fmx_future_parent_work_poll(&pe, &cx_err);
    assert(er.tag == FMX_POLL_READY_ERR && er.err == 77);
    assert(g_ev_n == 4 && g_ev[0] == 2 && g_ev[1] == 1 && g_ev[2] == 20 && g_ev[3] == 10);

    /* Mid-flight cancel cascades into embedded child future first, then parent */
    reset_ev();
    FmxContext cx_can = { .poll_count = 0, .step_ready_on_poll = {5}, .step_err = {0} };
    FmxFuture_parent_work pc = fmx_future_parent_work_init(2);
    assert(fmx_future_parent_work_poll(&pc, &cx_can).tag == FMX_POLL_PENDING);
    fmx_future_parent_work_cancel(&pc);
    fmx_future_parent_work_cancel(&pc);
    assert(pc.state == 0xFFFFFFFFU);
    assert(g_ev_n == 4 && g_ev[0] == 2 && g_ev[1] == 1 && g_ev[2] == 20 && g_ev[3] == 10);

    puts("async_nested_ok");
    return 0;
}
"""
        emitted_c, run_res = self._compile_emit_run("nested_parent", src, harness)
        self.assertIn("FmxFuture_child_work _sub_0;", emitted_c)
        self.assertNotIn("malloc(", emitted_c)
        self.assertNotIn("calloc(", emitted_c)
        self.assertIn("async_nested_ok", run_res.stdout)

    def test_fallible_fail_and_try_propagation_lifo(self) -> None:
        src = r"""
extern "C" fn record_ev(code: i64);

fn check_pos(x: i64) -> i64 ! i64 {
    if x < 0 {
        fail 42;
    }
    return x + 1;
}

async fn fallible_flow(x: i64) -> i64 ! i64 using (FFI) {
    defer { record_ev(100); }
    errdefer { record_ev(200); }
    let a: i64 = check_pos(x)?;
    let b: i64 = (a * 2).await;
    if b > 100 {
        fail 99;
    }
    return b;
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
    /* Sync ? failure triggers errdefer(200) then defer(100) */
    reset_ev();
    FmxContext cx1 = { .poll_count = 0, .step_ready_on_poll = {1}, .step_err = {0} };
    FmxFuture_fallible_flow f1 = fmx_future_fallible_flow_init(-5);
    FmxPollI64 r1 = fmx_future_fallible_flow_poll(&f1, &cx1);
    assert(r1.tag == FMX_POLL_READY_ERR && r1.err == 42);
    assert(g_ev_n == 2 && g_ev[0] == 200 && g_ev[1] == 100);

    /* Explicit fail after await triggers errdefer(200) then defer(100) */
    reset_ev();
    FmxContext cx2 = { .poll_count = 0, .step_ready_on_poll = {2}, .step_err = {0} };
    FmxFuture_fallible_flow f2 = fmx_future_fallible_flow_init(60);
    assert(fmx_future_fallible_flow_poll(&f2, &cx2).tag == FMX_POLL_PENDING);
    FmxPollI64 r2 = fmx_future_fallible_flow_poll(&f2, &cx2);
    assert(r2.tag == FMX_POLL_READY_ERR && r2.err == 99);
    assert(g_ev_n == 2 && g_ev[0] == 200 && g_ev[1] == 100);

    /* Normal path runs only defer(100) */
    reset_ev();
    FmxContext cx3 = { .poll_count = 0, .step_ready_on_poll = {1}, .step_err = {0} };
    FmxFuture_fallible_flow f3 = fmx_future_fallible_flow_init(10);
    FmxPollI64 r3 = fmx_future_fallible_flow_poll(&f3, &cx3);
    assert(r3.tag == FMX_POLL_READY_OK && r3.value == 22);
    assert(g_ev_n == 1 && g_ev[0] == 100);

    puts("async_fallible_ok");
    return 0;
}
"""
        _, run_res = self._compile_emit_run("fallible_flow", src, harness)
        self.assertIn("async_fallible_ok", run_res.stdout)

    def test_soundness_gates_reject_invalid_futures(self) -> None:
        e5003_src = """
async fn bad_borrow(inout buf: i64) -> i64 {
    let x: i64 = (1).await;
    return buf + x;
}
"""
        r3 = self.check_fmx("neg_e5003", e5003_src)
        self.assertNotEqual(r3.returncode, 0)
        self.assertIn("E5003", r3.stdout + r3.stderr)

        e5004_src = """
@max_future_bytes(16)
async fn too_big(a: i64, b: i64, c: i64) -> i64 {
    let x: i64 = (a + b).await;
    return x + c;
}
"""
        r4 = self.check_fmx("neg_e5004", e5004_src)
        self.assertNotEqual(r4.returncode, 0)
        self.assertIn("E5004", r4.stdout + r4.stderr)

        e5005_src = """
@no_await
struct LockGuard {
    held: i64,
}

async fn bad_guard(g: LockGuard) -> i64 {
    let x: i64 = (1).await;
    return g.held + x;
}
"""
        r5 = self.check_fmx("neg_e5005", e5005_src)
        self.assertNotEqual(r5.returncode, 0)
        self.assertIn("E5005", r5.stdout + r5.stderr)

    def test_cleanup_mask_supports_over_32_defers_and_caps_at_64(self) -> None:
        defers_40 = "\n".join(f"    defer bump({i});" for i in range(40))
        src_40 = f"""
fn bump(x: i64) -> i64 {{
    return x;
}}

async fn many_defers(n: i64) -> i64 {{
{defers_40}
    let v: i64 = (n + 1).await;
    return v;
}}
"""
        harness_40 = r"""
#include <assert.h>
#include <stdio.h>

int main(void) {
    FmxContext cx = { .poll_count = 0, .step_ready_on_poll = {2}, .step_err = {0} };
    FmxFuture_many_defers f = fmx_future_many_defers_init(41);
    assert(fmx_future_many_defers_poll(&f, &cx).tag == FMX_POLL_PENDING);
    FmxPollI64 r = fmx_future_many_defers_poll(&f, &cx);
    assert(r.tag == FMX_POLL_READY_OK && r.value == 42);
    puts("async_40_defers_ok");
    return 0;
}
"""
        emitted_40, run_40 = self._compile_emit_run("many_defers_40", src_40, harness_40)
        self.assertIn("uint64_t cleanup_mask;", emitted_40)
        self.assertIn("UINT64_C(1) << 39", emitted_40)
        self.assertIn("async_40_defers_ok", run_40.stdout)

        defers_65 = "\n".join(f"    defer bump({i});" for i in range(65))
        src_65 = f"""
fn bump(x: i64) -> i64 {{
    return x;
}}

async fn too_many_defers(n: i64) -> i64 {{
{defers_65}
    let v: i64 = (n + 1).await;
    return v;
}}
"""
        fmx_65 = self.write_file("too_many_defers_65.fmx", src_65)
        out_65 = self.work / "too_many_defers_65.c"
        emit_res = run_cmd([str(self.stage1), "emit", str(fmx_65), str(out_65)])
        if emit_res.returncode == 0 and out_65.is_file():
            emitted_65 = out_65.read_text(encoding="utf-8")
            self.assertIn("#error", emitted_65)
            self.assertIn("64", emitted_65)
            self.assertNotIn("<< 64", emitted_65)
        else:
            self.assertNotEqual(emit_res.returncode, 0)


if __name__ == "__main__":
    unittest.main()
