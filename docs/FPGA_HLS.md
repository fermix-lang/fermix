<h3>English | <a href="FPGA_HLS.zh-CN.md">简体中文</a></h3>

# FPGA SoC Firmware & Deterministic C99/C23 HLS Guide

Fermix provides a zero-UB, alias-free systems frontend that targets both **FPGA SoC firmware** (RISC-V soft-cores such as MicroBlaze/VexRiscv and hard-core ARM Cortex-A9/A53 PS on Zynq/ZynqMP) and **deterministic C-to-RTL High-Level Synthesis (HLS)** tools (AMD Vitis HLS, Bambu).

Because Fermix enforces local Mutable Value Semantics (non-aliasing `inout` parameters), explicit capability effects (`using (Mem)`), bounded loops (`loop(max = N)`), and three-state integer arithmetic (`@sat_*`, `@wrap_*`, `@checked_*`), its emitted ISO C99/C23 code avoids the pointer-aliasing and signed-overflow ambiguities that normally stall HLS pipelining or trigger silent RTL mismatches.

Reference example: [`examples/fpga_dsp_axis.fmx`](../examples/fpga_dsp_axis.fmx).

---

## 1. FPGA SoC Soft-Core & Hard-Core Firmware

When targeting bare-metal RISC-V soft-cores or Zynq ARM processors without an OS or heap, use `--lib --profile=freestanding`:

```bash
# Emit standalone C23 (or add --c-std=c99 for older embedded toolchains)
fermix emit --lib --profile=freestanding examples/fpga_dsp_axis.fmx build/fpga_dsp_axis
```

Key guarantees for freestanding firmware:

- **Zero stdlib & zero heap**: `--profile=freestanding` emits self-contained C99/C23 with no `malloc`, no `libc` runtime dependency, and deterministic stack frames (`@no_recursion`).
- **Bit-exact `@packed` and `@align(N)` layouts**: `@packed` emits paired `FMX_PACKED_BEGIN` / `FMX_PACKED_END` (`#pragma pack(push, 1)` / `#pragma pack(pop)` under `_MSC_VER`, and `__attribute__((packed))` on GCC/Clang) for DMA descriptors and AXI-Stream frames, while `@align(N)` aligns buffers to cache-line or DMA burst boundaries (for example `@align(64)`).
- **Typed MMIO & bitfields**: Hardware control/status registers use `@mmio(addr, RO|WO|RW)`, `@mmio_read`, and `@mmio_write` inside `raw(Mem)` blocks within functions explicitly marked `using (Mem)`. Bitfields (`@bitfield(u32)` with `@bits(offset, width)`, `@bf_get`, `@bf_set`) replace error-prone manual shift/mask macros.
- **Saturating control math**: `@sat_add`, `@sat_sub`, `@sat_mul`, and `@sat_clamp` clamp fixed-width integers deterministically instead of wrapping or invoking signed-overflow UB.

```fmx
module soc_axi_gpio;

@mmio(0x4000_0000, RO) const AXI_STATUS_REG: u32 = 0;
@mmio(0x4000_0004, RW) const AXI_CTRL_REG: u32 = 0;

@align(64)
@packed
pub frozen struct DmaDesc {
    pub src_addr: u32,
    pub len_bytes: u16,
    pub flags: u16,
}

@no_recursion
export "C" fn kick_dma_if_ready(gain: i16, offset: i16) -> i16 using (Mem) {
    let st: u32 = raw(Mem) { @mmio_read(AXI_STATUS_REG) };
    if (st & 1) == 0 {
        return 0;
    }
    raw(Mem) { @mmio_write(AXI_CTRL_REG, 1); }
    let scaled: i16 = @sat_mul.[i16](gain, 4);
    return @sat_add.[i16](scaled, offset);
}
```

---

## 2. Deterministic C-to-RTL HLS Frontend (Vitis HLS / Bambu)

HLS tools require predictable static bounds, alias-free memory interfaces, and strict C99/C23 compliance without undefined behavior.

### C99 / C23 Emission & `FMX_RESTRICT`

Emit strict C99 (widely supported by Vitis HLS and Bambu) or C23 with:

```bash
fermix emit --lib --profile=freestanding --c-std=c99 examples/fpga_dsp_axis.fmx build/fpga_dsp_axis_c99
gcc -std=c99 -Wall -Wextra -Werror -c build/fpga_dsp_axis_c99.c -o build/fpga_dsp_axis_c99.o
```

- **`FMX_RESTRICT` on slice/reference parameters**: Fermix's Pauli-exclusion rule guarantees that an `inout` parameter never aliases another `inout` or borrowed parameter. Codegen emits `FMX_RESTRICT` (`restrict` in C99/C23) on pointer parameters, giving HLS schedulers alias-free BRAM/AXI-Master ports without manual `#pragma HLS` disambiguation.
- **Explicit `loop(max = N)`**: Lowers to `CORE_BOUNDED_LOOP` with a compile-time trip-count ceiling (`N`). HLS tools can synthesize predictable FSM state counts, unroll factors, and worst-case latency bounds even when runtime `taps <= N` varies dynamically.
- **Dominated interval-guard BCE & `@copy_slice`**: Guarding a slice loop with `if base >= 0 && count > 0 && base + count <= (samples.len as i64)` eliminates runtime `fmx_idx_check` traps inside `for i in 0..count`, producing clean C loops over `samples[base + i]`. `@copy_slice` bulk-stages input windows into local BRAM scratchpads.
- **Zero-UB tri-state arithmetic**: `@sat_*`, `@wrap_*`, and `@checked_*` lower to explicit branch/mask/wide-integer C helpers with zero signed-overflow UB, ensuring C-simulation (`csim`), C/RTL co-simulation (`cosim`), and synthesized RTL agree bit-for-bit.
- **`@packed frozen struct` AXI-Stream frames**: `AxisSample` packs `raw_adc: i16`, `gain: i16`, and `valid: bool` into a deterministic layout suitable for AXI-Stream (`hls::stream`) transport.
- **Pure F-Core vs. `using (Mem)` isolation**: Pure DSP kernels (such as `dsp_clamp_gain` and `fir_window_mac`) omit `using (Mem)`, making it statically explicit that they touch no global MMIO/AXI-Lite state and can be pipelined as pure datapath blocks.

---

## 3. Pre-Synthesis Formal Verification (`where` + `ghost` + `emit-lean`)

Running HLS synthesis and place-and-route takes minutes to hours. Fermix lets you verify fixed-point bounds, loop termination, and FIFO/slice index safety **in seconds** before synthesis:

1. Attach `where requires(...)` / `where ensures(...)` contracts and `ghost` / `observe` assertions to your kernel.
2. Run `fermix emit-lean` to extract pure functions, bounded-loop termination variants, and contract obligations into a standalone Lean 4 file (`fmx-lean-v2`, zero external Lean dependencies).

```bash
# 1. Static type, MVS borrow, capability, and contract check
fermix check examples/fpga_dsp_axis.fmx

# 2. Host self-test execution
fermix run examples/fpga_dsp_axis.fmx

# 3. Extract Lean 4 proof obligations for pre-synthesis verification
fermix emit-lean examples/fpga_dsp_axis.fmx /tmp/fpga_dsp_axis.lean
```

In `examples/fpga_dsp_axis.fmx`, `emit-lean` generates:
- Output-range theorems for `dsp_clamp_gain` (`result >= -2048`, `result <= 2047`, and `i16` overflow freedom `[-32768, 32767]`).
- Bounded-loop termination obligations for `loop(max = 64)` in `fir_window_mac`.
- `observe` invariant obligations (`taps >= 1 && taps <= 64`) discharged from `where requires(...)`.

---

## 4. Roadmap (`fermix-lang/fermix#97`)

Route 1 (this guide + `examples/fpga_dsp_axis.fmx`) establishes the verified C99/C23 HLS and SoC firmware workflow today. Planned Route 2 milestones tracked in [`fermix-lang/fermix#97`](https://github.com/fermix-lang/fermix/issues/97) include:

- **`fermix emit-verilog`**: Direct Verilog-2001 / SystemVerilog RTL backend consuming `CoreModule` IR (`CORE_BOUNDED_LOOP` → FSM/unrolled pipelines, `@sat_*` → DSP48 saturation units, `@packed frozen struct` → AXI-Stream interfaces, pure vs `using (Mem)` → combinational vs BRAM modules).
- **Arbitrary-width narrow integers (`u1..u12`, `i1..i12`)**: Native bit-accurate LUT/DSP sizing without padding to 16/32 bits.
- **`pipeline(II = 1)`**: Explicit Initiation Interval directives lowered to HLS pragmas and native RTL pipeline stages.
- **`@clock` & `using (CDC)`**: Type-checked clock-domain crossing isolation to prevent metastability across asynchronous FPGA clock domains.
