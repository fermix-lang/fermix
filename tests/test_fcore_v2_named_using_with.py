"""Behavioral contract tests for first-class named `using(...)` capability params
and `with(...)` scope binding nodes in `FcoreV2Module` (Issue #834).

Runs Stage-1 `emit-fcore-v2` and checks named capability modes/TypeIds,
named & anonymous `with(...)` bindings, nested shadowing chains, and
capability-free zero regression.
"""

from __future__ import annotations

import re
import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class FcoreV2NamedUsingWithTests(Stage1TestCase):
    work_prefix = "fmx_fcore_v2_using_with_"
    detect_c_std = True

    def _emit_fcore_v2(self, name: str, source: str) -> str:
        fmx = self.write_file(f"{name}.fmx", source)
        out = self.work / f"{name}.fcore2"
        proc = self.run_fmx("emit-fcore-v2", str(fmx), str(out))
        combined = f"{proc.stdout}\n{proc.stderr}"
        self.assertEqual(proc.returncode, 0, f"[{name}] emit-fcore-v2 failed:\n{combined}")
        self.assertNotIn("warning", combined.lower(), f"[{name}] warnings:\n{combined}")
        text = out.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", text)
        return text

    def test_named_using_params_record_type_and_mode(self) -> None:
        src = """module using_params_contract;

struct Config {
    mul: i64,
}

struct Counter {
    val: i64,
}

fn read_only(c: Config) -> i64 using(cfg: Config) {
    return c.mul + cfg.mul;
}

fn bump(d: i64) -> i64 using(cfg: Config, inout ctr: Counter) {
    ctr.val = ctr.val + d * cfg.mul;
    return ctr.val;
}
"""
        text = self._emit_fcore_v2("named_using_params", src)

        cfg_match = re.search(
            r"using_param\[\d+\] = fn\[0\] cap=cfg : type\[(\d+)\] mode=read",
            text,
        )
        self.assertIsNotNone(cfg_match, text)
        self.assertIn(f"type[{cfg_match.group(1)}] = Struct(Config)", text)

        ctr_match = re.search(
            r"using_param\[\d+\] = fn\[1\] cap=ctr : type\[(\d+)\] mode=inout",
            text,
        )
        self.assertIsNotNone(ctr_match, text)
        self.assertIn(f"type[{ctr_match.group(1)}] = Struct(Counter)", text)

        read_cfg_match = re.search(
            r"using_param\[\d+\] = fn\[1\] cap=cfg : type\[(\d+)\] mode=read",
            text,
        )
        self.assertIsNotNone(read_cfg_match, text)
        self.assertEqual(read_cfg_match.group(1), cfg_match.group(1))

    def test_named_and_anonymous_with_bindings(self) -> None:
        src = """module using_with_bindings_contract;

struct Config {
    mul: i64,
}

struct Counter {
    val: i64,
}

fn add_mul(x: i64) -> i64 using(c: Config, inout ctr: Counter) {
    ctr.val = ctr.val + x * c.mul;
    return ctr.val;
}

fn main() -> i32 {
    let cfg: Config = Config.{ mul: 3 };
    var ctr: Counter = Counter.{ val: 10 };
    var out: i64 = 0;
    with(c = cfg, ctr = inout ctr) {
        out = add_mul(2);
    }
    with(cfg, inout ctr) {
        out = out + add_mul(1);
    }
    return 0;
}
"""
        text = self._emit_fcore_v2("named_and_anon_bindings", src)

        self.assertRegex(
            text,
            r"with_binding\[\d+\] = node\[0\] form=named cap=c target=cfg mode=read",
        )
        self.assertRegex(
            text,
            r"with_binding\[\d+\] = node\[0\] form=named cap=ctr target=ctr mode=inout",
        )
        self.assertRegex(
            text,
            r"with_binding\[\d+\] = node\[1\] form=anon target=cfg mode=read",
        )
        self.assertRegex(
            text,
            r"with_binding\[\d+\] = node\[1\] form=anon target=ctr mode=inout",
        )

    def test_nested_with_scope_parent_depth_and_shadowing(self) -> None:
        src = """module using_with_nested_shadow_contract;

struct Config {
    mul: i64,
}

fn read_mul() -> i64 using(cfg: Config) {
    return cfg.mul;
}

fn main() -> i32 {
    let outer_cfg: Config = Config.{ mul: 3 };
    let inner_cfg: Config = Config.{ mul: 5 };
    var out: i64 = 0;
    with(cfg = outer_cfg) {
        out = read_mul();
        with(cfg = inner_cfg) {
            out = out + read_mul();
            with(cfg = outer_cfg) {
                out = out + read_mul();
            }
        }
    }
    return 0;
}
"""
        text = self._emit_fcore_v2("nested_shadow", src)

        self.assertRegex(
            text,
            r"with_node\[0\] = fn\[\d+\] scope=\[\d+,\d+\) parent=-1 depth=0 bindings=1",
        )
        self.assertRegex(
            text,
            r"with_node\[1\] = fn\[\d+\] scope=\[\d+,\d+\) parent=0 depth=1 bindings=1",
        )
        self.assertRegex(
            text,
            r"with_node\[2\] = fn\[\d+\] scope=\[\d+,\d+\) parent=1 depth=2 bindings=1",
        )
        self.assertRegex(
            text,
            r"with_binding\[\d+\] = node\[1\] form=named cap=cfg target=inner_cfg mode=read shadows=\[0\]",
        )
        self.assertRegex(
            text,
            r"with_binding\[\d+\] = node\[2\] form=named cap=cfg target=outer_cfg mode=read shadows=\[1\]",
        )

    def test_capability_free_module_zero_regression(self) -> None:
        src = """module using_with_zero_cap_contract;

fn add(a: i64, b: i64) -> i64 {
    return a + b;
}

fn main() -> i32 {
    let x: i64 = add(1, 2);
    return 0;
}
"""
        text = self._emit_fcore_v2("zero_cap", src)

        self.assertNotIn("Table 5", text)
        self.assertNotIn("using_param", text)
        self.assertNotIn("with_node", text)
        self.assertNotIn("with_binding", text)
        self.assertRegex(
            text,
            r"fn_sig\[0\] = add\(a:let:type\[0\], b:let:type\[0\]\) -> type\[0\] err=none effects=none abi=INTERNAL",
        )
        self.assertRegex(
            text,
            r"fn_sig\[1\] = main\(\) -> type\[1\] err=none effects=none abi=INTERNAL",
        )


if __name__ == "__main__":
    unittest.main()
