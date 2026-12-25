from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"


def _find_fermix1_bin() -> Path:
    env_bin = os.environ.get("FERMIX1_BIN")
    if env_bin:
        return Path(env_bin)
    candidate = ROOT / "fermix1"
    if candidate.exists():
        return candidate
    raise RuntimeError("FERMIX1_BIN is not set and ./fermix1 does not exist")


class TestInterfaceDefaultMethodCodegen(unittest.TestCase):
    def _compile_and_run(self, source: str, stem: str) -> None:
        fermix1 = _find_fermix1_bin()
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            fmx_path = tmp / f"{stem}.fmx"
            c_path = tmp / f"{stem}.c"
            fmx_path.write_text(source, encoding="utf-8")

            emit = subprocess.run(
                [str(fermix1), str(fmx_path), str(c_path)],
                capture_output=True,
                text=True,
                cwd=ROOT,
            )
            self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")

            compilers: list[tuple[str, str]] = [("gcc", "-std=c23")]
            if shutil.which("clang"):
                compilers.append(("clang", "-std=c2x"))

            for cc, std_flag in compilers:
                if not shutil.which(cc):
                    continue
                exe_path = tmp / f"{stem}_{cc}"
                comp = subprocess.run(
                    [
                        cc,
                        std_flag,
                        "-O2",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        str(c_path),
                        str(RUNTIME_C),
                        f"-I{RUNTIME_INC}",
                        "-o",
                        str(exe_path),
                        *([] if os.name == "nt" else ["-pthread"]),
                        "-lm",
                    ],
                    capture_output=True,
                    text=True,
                    cwd=ROOT,
                )
                self.assertEqual(
                    comp.returncode,
                    0,
                    f"{cc} compile failed:\n{comp.stdout}\n{comp.stderr}",
                )
                run = subprocess.run([str(exe_path)], capture_output=True, text=True)
                self.assertEqual(
                    run.returncode,
                    0,
                    f"{cc} binary exited {run.returncode}:\n{run.stdout}\n{run.stderr}",
                )

    def test_generic_bound_calls_default_method_and_override(self) -> None:
        src = """module iface_default_generic;

interface Priced {
    fn subtotal(self: Self) -> i64;
    fn bonus(self: Self, extra: i64) -> i64 {
        return self.subtotal() + extra;
    }
}

frozen struct Order {
    pub price: i64,
}

impl Priced for Order {
    fn subtotal(self: Order) -> i64 {
        return self.price;
    }
}

frozen struct Discounted {
    pub price: i64,
}

impl Priced for Discounted {
    fn subtotal(self: Discounted) -> i64 {
        return self.price;
    }
    fn bonus(self: Discounted, extra: i64) -> i64 {
        return extra * 3;
    }
}

fn total[T: Priced](item: T, extra: i64) -> i64 {
    return item.subtotal() + item.bonus(extra);
}

fn main() -> i32 {
    let o: Order = Order.{ price: 10 };
    let d: Discounted = Discounted.{ price: 20 };
    let r_default: i64 = total(o, 7);
    let r_override: i64 = total(d, 5);
    if r_default == 27 && r_override == 35 {
        return 0;
    }
    return 1;
}
"""
        self._compile_and_run(src, "iface_default_generic")

    def test_unused_self_in_impl_and_default_method_under_werror(self) -> None:
        src = """module iface_unused_self;

interface Tagged {
    fn tag(self: Self) -> i64;
    fn version(self: Self) -> i64 {
        return 42;
    }
}

frozen struct Marker {
    pub id: i64,
}

impl Tagged for Marker {
    fn tag(self: Marker) -> i64 {
        return 100;
    }
}

fn inspect[T: Tagged](item: T) -> i64 {
    return item.tag() + item.version();
}

fn main() -> i32 {
    let m: Marker = Marker.{ id: 1 };
    if inspect(m) == 142 {
        return 0;
    }
    return 1;
}
"""
        self._compile_and_run(src, "iface_unused_self")

    def test_chained_default_methods_across_multiple_types(self) -> None:
        src = """module iface_default_chained;

interface Scorable {
    fn base_score(self: Self) -> i64;
    fn weighted(self: Self, weight: i64) -> i64 {
        return self.base_score() * weight;
    }
    fn adjusted(self: Self, weight: i64, offset: i64) -> i64 {
        return self.weighted(weight) + offset;
    }
}

frozen struct MetricA {
    pub points: i64,
}

impl Scorable for MetricA {
    fn base_score(self: MetricA) -> i64 {
        return self.points;
    }
}

frozen struct MetricB {
    pub points: i64,
}

impl Scorable for MetricB {
    fn base_score(self: MetricB) -> i64 {
        return self.points + 2;
    }
    fn weighted(self: MetricB, weight: i64) -> i64 {
        return self.base_score() * weight + 1;
    }
}

fn eval[T: Scorable](item: T, weight: i64, offset: i64) -> i64 {
    return item.adjusted(weight, offset);
}

fn main() -> i32 {
    let a: MetricA = MetricA.{ points: 10 };
    let b: MetricB = MetricB.{ points: 5 };
    if eval(a, 3, 4) == 34 && eval(b, 2, 10) == 25 {
        return 0;
    }
    return 1;
}
"""
        self._compile_and_run(src, "iface_default_chained")


if __name__ == "__main__":
    unittest.main()
