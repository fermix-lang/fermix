"""Stage-1 contract tests for async/await syntax and context gates.

Covers:
1. Prefix `await <expr>` rejection (`E1005`) with hint pointing to postfix `.await`,
   both inside `async fn` and inside non-`async` `fn`.
2. Postfix `<expr>.await` rejection (`E5006`) outside `async fn`.
3. Valid postfix `<expr>.await` inside `async fn` still passes `check`.
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class AsyncAwaitSyntaxAndContextGatesTests(Stage1TestCase):
    work_prefix = "fmx_await_gates_"

    def test_prefix_await_rejected_in_async_fn(self) -> None:
        src = r"""
async fn bad_prefix(x: i64) -> i64 {
    let a: i64 = await (x + 1);
    return a;
}
"""
        res = self.check_fmx("prefix_in_async", src)
        self.assertNotEqual(res.returncode, 0)
        out = res.stdout + res.stderr
        self.assertIn("E1005", out)
        self.assertIn(".await", out)

    def test_prefix_await_rejected_in_sync_fn(self) -> None:
        src = r"""
fn bad_prefix_sync(x: i64) -> i64 {
    let a: i64 = await (x + 1);
    return a;
}
"""
        res = self.check_fmx("prefix_in_sync", src)
        self.assertNotEqual(res.returncode, 0)
        out = res.stdout + res.stderr
        self.assertIn("E1005", out)
        self.assertIn(".await", out)

    def test_postfix_await_rejected_in_sync_fn(self) -> None:
        src = r"""
fn not_async(x: i64) -> i64 {
    let a: i64 = (x + 1).await;
    return a;
}
"""
        res = self.check_fmx("postfix_in_sync", src)
        self.assertNotEqual(res.returncode, 0)
        out = res.stdout + res.stderr
        self.assertIn("E5006", out)
        self.assertIn("async fn", out)

    def test_postfix_await_rejected_in_sync_fn_control_flow(self) -> None:
        src = r"""
fn not_async_branch(flag: bool, x: i64) -> i64 {
    if flag {
        return (x + 2).await;
    }
    return x;
}
"""
        res = self.check_fmx("postfix_in_sync_branch", src)
        self.assertNotEqual(res.returncode, 0)
        out = res.stdout + res.stderr
        self.assertIn("E5006", out)
        self.assertIn("async fn", out)

    def test_valid_postfix_await_in_async_fn_passes_check(self) -> None:
        src = r"""
async fn good_async(x: i64) -> i64 {
    let a: i64 = (x + 1).await;
    return a;
}
"""
        res = self.check_fmx("valid_postfix_async", src)
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
