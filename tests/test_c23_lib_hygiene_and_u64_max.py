"""Contract tests for C23 `--lib` hygiene and unsigned u64 literal emission."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"


def _find_compiler() -> str:
    env_cc = os.environ.get("CC")
    if env_cc and Path(env_cc).is_file():
        return env_cc
    if env_cc and shutil.which(env_cc):
        return env_cc
    gcc16 = Path("/home/spark/tools/gcc16/bin/gcc")
    if gcc16.is_file():
        return str(gcc16)
    for candidate in ("gcc", "clang"):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("No C compiler found")


def _resolve_stage1(work: Path, cc: str) -> Path:
    for env_key in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN", "FERMIX_COMPILER"):
        env_bin = os.environ.get(env_key)
        if env_bin and Path(env_bin).is_file():
            return Path(env_bin)
    stage1_bin = work / "fermix1"
    subprocess.run(
        [
            cc,
            "-pipe",
            "-std=c23",
            "-O1",
            "-fwrapv",
            "-pthread",
            f"-I{RUNTIME_INC}",
            str(SEED_C),
            str(RUNTIME_C),
            "-o",
            str(stage1_bin),
        ],
        cwd=ROOT,
        check=True,
    )
    return stage1_bin


class TestC23LibHygieneAndU64Max(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fmx_c23_lib_hyg_")
        cls.work = Path(cls._tmp.name)
        cls.cc = _find_compiler()
        cls.fermix = _resolve_stage1(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_emit_lib_omits_main_and_links_with_host_driver(self) -> None:
        src = self.work / "lib_with_main.fmx"
        src.write_text(
            """export "C" fn add_scaled(a: i64, b: i64) -> i64 {
    return a + b * 2;
}

fn main() -> i32 {
    return 42;
}
""",
            encoding="utf-8",
        )
        prefix = self.work / "lib_with_main_out"
        res = subprocess.run(
            [str(self.fermix), "emit", "--lib", str(src), str(prefix)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=f"emit --lib failed:\n{res.stderr}\n{res.stdout}")
        c_path = Path(f"{prefix}.c")
        h_path = Path(f"{prefix}.h")
        self.assertTrue(c_path.is_file())
        self.assertTrue(h_path.is_file())
        c_text = c_path.read_text(encoding="utf-8")
        self.assertNotIn("int main(", c_text)

        driver = self.work / "host_driver.c"
        driver.write_text(
            f"""#include <stdint.h>
#include "{h_path.name}"

int main(void) {{
    return (add_scaled(10, 5) == 20) ? 0 : 1;
}}
""",
            encoding="utf-8",
        )
        exe = self.work / "host_driver"
        comp = subprocess.run(
            [
                self.cc,
                "-pipe",
                "-std=c23",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{self.work}",
                str(c_path),
                str(driver),
                "-o",
                str(exe),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(comp.returncode, 0, msg=f"link failed:\n{comp.stderr}\n{c_text}")
        run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, msg=f"driver returned {run.returncode}")

    def test_emit_lib_header_prunes_unexported_types_and_result_wrappers(self) -> None:
        src = self.work / "prune_internal.fmx"
        src.write_text(
            """struct Clock {
    tick: i64
}

struct AuditLog {
    entries: i64
}

enum SettleErr {
    Empty,
    Overflow
}

frozen struct PublicSummary {
    total: i64
}

fn internal_settle(c: Clock) -> i64 ! SettleErr {
    return c.tick;
}

export "C" fn summarize(v: i64) -> PublicSummary {
    let c: Clock = Clock.{ tick: v };
    let settled: i64 = internal_settle(c) catch {
        SettleErr.Empty => 0,
        SettleErr.Overflow => 1,
    };
    return PublicSummary.{ total: settled + 1 };
}
""",
            encoding="utf-8",
        )
        prefix = self.work / "prune_internal_out"
        res = subprocess.run(
            [str(self.fermix), "emit", "--lib", str(src), str(prefix)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=f"emit --lib failed:\n{res.stderr}\n{res.stdout}")
        h_text = Path(f"{prefix}.h").read_text(encoding="utf-8")
        c_text = Path(f"{prefix}.c").read_text(encoding="utf-8")

        self.assertIn("typedef struct PublicSummary", h_text)
        self.assertIn("FMX_EXPORT PublicSummary summarize(int64_t v);", h_text)
        for leaked in ("SettleErr", "Clock", "AuditLog", "__fmx_res_i64_SettleErr"):
            self.assertNotIn(leaked, h_text, msg=f"{leaked} leaked into header:\n{h_text}")

        # Internal types stay in .c where needed.
        self.assertIn("SettleErr", c_text)
        self.assertIn("Clock", c_text)
        self.assertIn("__fmx_res_i64_SettleErr", c_text)

    def test_u64_max_and_high_hex_literals_compile_without_sign_conversion(self) -> None:
        src = self.work / "u64_max_demo.fmx"
        src.write_text(
            """fn main() -> i32 {
    let max_u64: u64 = 18446744073709551615;
    let hi_hex: u64 = 0x8000000000000000u64;
    let max_hex: u64 = 0xFFFFFFFFFFFFFFFFu64;
    if max_u64 != max_hex {
        return 1;
    }
    if max_u64 - hi_hex != 9223372036854775807 {
        return 2;
    }
    if hi_hex <= 9223372036854775807 {
        return 3;
    }
    return 0;
}
""",
            encoding="utf-8",
        )
        c_out = self.work / "u64_max_demo.c"
        res = subprocess.run(
            [str(self.fermix), "emit", str(src), str(c_out)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=f"emit failed:\n{res.stderr}\n{res.stdout}")
        c_text = c_out.read_text(encoding="utf-8")
        self.assertIn("UINT64_C(18446744073709551615)", c_text)
        self.assertIn("UINT64_C(9223372036854775808)", c_text)
        self.assertNotIn("max_u64 = -1;", c_text)

        exe = self.work / "u64_max_demo"
        comp = subprocess.run(
            [
                self.cc,
                "-pipe",
                "-std=c23",
                "-Wall",
                "-Wextra",
                "-Wsign-conversion",
                "-Werror",
                "-fwrapv",
                f"-I{RUNTIME_INC}",
                str(c_out),
                str(RUNTIME_C),
                "-pthread",
                "-o",
                str(exe),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(comp.returncode, 0, msg=f"strict compile failed:\n{comp.stderr}\n{c_text}")
        run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, msg=f"binary returned {run.returncode}")


if __name__ == "__main__":
    unittest.main()
