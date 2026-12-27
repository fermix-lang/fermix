import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GCC16 = Path("/home/spark/tools/gcc16/bin/gcc")
RUNTIME_C = REPO_ROOT / "runtime" / "fermix_std.c"


def _find_compiler() -> Path:
    env_bin = os.environ.get("FERMIX_BIN")
    if env_bin:
        p = Path(env_bin)
        if p.exists():
            return p
    for cand in [
        Path("/tmp/wt_seed_split/fermix2_single"),
        REPO_ROOT / "fermix2",
        REPO_ROOT / "bootstrap" / "fermix2",
    ]:
        if cand.exists():
            return cand
    raise FileNotFoundError("Set FERMIX_BIN to a Stage-2 fermix compiler binary")


FIXTURE_FMX = """
struct Pair {
    a: i64,
    b: i64,
}

enum Kind {
    Add,
    Mul,
}

const SCALE: i64 = 3;
static var g_counter: i64 = 10;

fn helper_add(x: i64, y: i64) -> i64 {
    return x + y;
}

fn helper_mul(x: i64, y: i64) -> i64 {
    return x * y;
}

fn helper_apply(k: Kind, p: Pair) -> i64 {
    return match k {
        Kind.Add => helper_add(p.a, p.b),
        Kind.Mul => helper_mul(p.a, p.b),
    };
}

fn helper_bump(delta: i64) -> i64 using (Mem) {
    raw(Mem) {
        g_counter = g_counter + delta;
        return g_counter;
    }
}

fn helper_fib(n: i64) -> i64 {
    if n <= 1 {
        return n;
    }
    return helper_fib(n - 1) + helper_fib(n - 2);
}

fn helper_sum_range(n: i64) -> i64 {
    var s: i64 = 0;
    var i: i64 = 1;
    while i <= n {
        s = helper_add(s, i);
        i += 1;
    }
    return s;
}

fn main() -> i32 using (Mem) {
    let p: Pair = Pair.{ a: 4, b: 5 };
    let r1: i64 = helper_apply(Kind.Add, p);
    let r2: i64 = helper_apply(Kind.Mul, p);
    let r3: i64 = helper_bump(SCALE);
    let r4: i64 = helper_fib(7);
    let r5: i64 = helper_sum_range(6);
    if r1 != 9 { return 1; }
    if r2 != 20 { return 2; }
    if r3 != 13 { return 3; }
    if r4 != 13 { return 4; }
    if r5 != 21 { return 5; }
    return (r1 + r2 + r3 + r4 + r5) as i32;
}
"""


def _dir_digests(d: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(d.iterdir()):
        if p.is_file():
            out[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


class TestC23MultiTuEmit(unittest.TestCase):
    def setUp(self) -> None:
        self.fermix = _find_compiler()
        self.assertTrue(GCC16.exists(), f"gcc16 not found at {GCC16}")

    def test_split_emit_matches_single_and_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "sample.fmx"
            src.write_text(FIXTURE_FMX, encoding="utf-8")

            single_c = root / "single.c"
            r = subprocess.run(
                [str(self.fermix), "emit", str(src), str(single_c)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r.returncode, 0, r.stderr)

            single_bin = root / "single_bin"
            r = subprocess.run(
                [
                    str(GCC16), "-std=c23", "-O2", "-pipe",
                    "-Wall", "-Wextra", "-Werror",
                    "-o", str(single_bin),
                    str(single_c), str(RUNTIME_C),
                    "-lm", "-lpthread",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            single_run = subprocess.run([str(single_bin)], capture_output=True, text=True, check=False)
            self.assertEqual(single_run.returncode, 76, single_run.stderr)

            split_a = root / "split_a"
            split_b = root / "split_b"
            for out_dir in (split_a, split_b):
                r = subprocess.run(
                    [
                        str(self.fermix), "emit",
                        "--emit-split-dir", str(out_dir),
                        "--split-tus", "4",
                        str(src),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(r.returncode, 0, r.stderr)

            # Deterministic byte-for-byte output across repeated runs.
            dig_a = _dir_digests(split_a)
            dig_b = _dir_digests(split_b)
            self.assertEqual(dig_a, dig_b)
            self.assertIn("fermix_split_internal.h", dig_a)
            self.assertIn("manifest.txt", dig_a)

            manifest_lines = [
                ln.strip()
                for ln in (split_a / "manifest.txt").read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            manifest_names = [ln.split()[0] for ln in manifest_lines]
            self.assertEqual(manifest_names[0], "fermix_split_internal.h")
            tu_names = [n for n in manifest_names if n.startswith("tu_") and n.endswith(".c")]
            self.assertGreaterEqual(len(tu_names), 2)
            self.assertLessEqual(len(tu_names), 4)
            self.assertEqual(tu_names, sorted(tu_names))

            # Compile each TU separately with -Wall -Wextra -Werror and link.
            objs: list[str] = []
            for tu in tu_names:
                obj = root / (tu + ".o")
                r = subprocess.run(
                    [
                        str(GCC16), "-std=c23", "-O2", "-pipe",
                        "-Wall", "-Wextra", "-Werror",
                        "-I", str(split_a),
                        "-c", str(split_a / tu),
                        "-o", str(obj),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(r.returncode, 0, f"failed compiling {tu}:\n{r.stderr}")
                objs.append(str(obj))

            split_bin = root / "split_bin"
            r = subprocess.run(
                [
                    str(GCC16), "-std=c23", "-O2", "-pipe",
                    "-o", str(split_bin),
                    *objs, str(RUNTIME_C),
                    "-lm", "-lpthread",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            split_run = subprocess.run([str(split_bin)], capture_output=True, text=True, check=False)
            self.assertEqual(split_run.returncode, single_run.returncode)
            self.assertEqual(split_run.stdout, single_run.stdout)


if __name__ == "__main__":
    unittest.main()
