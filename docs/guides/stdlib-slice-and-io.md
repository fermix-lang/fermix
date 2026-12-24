# Ergonomic Slice Views & Minimal Formatted I/O (`std/slice.fmx` & `std/io.fmx`)

> **Note / 说明** *(last synced at commit `d4c7ae8` / 最后同步基线：`d4c7ae8`)*: The implementation covered by this document is evolving rapidly; the source code in this repository is the source of truth.  
> 文件涉及的相关代码正在快速演化中，一切以仓库内的实际代码为准。

This guide shows how `std/slice.fmx` (pure Fermix, zero-UB, freestanding-safe) and `std/io.fmx` (`FmtBuf` + RAII `FileWriter` with typed `IoErr`) eliminate repetitive manual index loops, `w0..w2` endian unrolling, and verbose string/file boilerplate.

## 1. Freestanding Slice Views, Windows & Chunks (`std/slice.fmx`)

`std/slice.fmx` has zero `extern "C"`, zero `raw(...)`, and zero heap allocation—it compiles directly with `--freestanding` and pairs with Stage-1's native sub-slice syntax (`buf[lo..hi]`, `buf[..hi]`, `buf[lo..]`, `buf[..]`).

### Before: Manual Index Math & Unrolled Word Reads

```fermix
// Repetitive manual bounds checks, window arithmetic, and byte shifts:
fn decode_frames_manual(buf: [u8], inout out_xors: [u8]) -> usize {
    var pos: usize = 0;
    var count: usize = 0;
    while pos + 4 <= buf.len && count < out_xors.len {
        let b0: u8 = buf[pos];
        let b1: u8 = buf[pos + 1];
        let b2: u8 = buf[pos + 2];
        let b3: u8 = buf[pos + 3];
        out_xors[count] = b0 ^ b1 ^ b2 ^ b3;
        pos += 4;
        count += 1;
    }
    return count;
}
```

### After: `std/slice.fmx` Views, Endian Helpers & Reductions

```fermix
import "../../std/slice.fmx";

// One-line chunk XOR reduction, endian word decoding, and sliding-window sums:
fn decode_and_summarize(
    pkt: [u8],
    samples: [i64],
    inout chunk_xors: [u8],
    inout win_sums: [i64]
) -> u32 ! SliceErr
    where requires(pkt.len >= 4)
{
    let header: u32 = slice_u8_read_u32_be(pkt, 0);
    let _nc: usize = slice_u8_chunk_xor(pkt, 4, inout chunk_xors)?;
    let _nw: usize = slice_i64_window_sums(samples, 3, inout win_sums)?;
    return header;
}
```

### Key `std/slice.fmx` APIs

- **Contract-preserving spans (`SliceSpan`)**: `span_new`, `span_end`, `span_is_empty`, `span_contains`, `span_subspan` (`where requires(...)`), `span_try_subspan` (`! SliceErr`), `span_head`, `span_tail`.
- **Sliding windows (`WindowIter`)**: `windows_new`, `windows_with_step`, `windows_count`, `windows_has_next`, `windows_next` — yields `SliceSpan` values for `let w: [T] = view[sp.start..sp.start + sp.len];`.
- **Chunks (`ChunkIter`)**: `chunks_new`, `chunks_count`, `chunks_exact_count`, `chunks_has_next`, `chunks_has_exact_next`, `chunks_next`, `chunks_next_exact`, `chunks_remainder`.
- **Byte slice ops**: `slice_u8_eq`, `slice_u8_starts_with`, `slice_u8_ends_with`, `slice_u8_find_byte`, `slice_u8_count_byte`, `slice_u8_contains`, `slice_u8_copy_range`, `slice_u8_fill_range`, `slice_u8_xor`, `slice_u8_chunk_xor`.
- **Endian word loads/stores** (static contract `where requires(off <= buf.len && buf.len - off >= N)`): `slice_u8_read_u32_le/be`, `slice_u8_read_u64_le/be`, `slice_u8_write_u32_le/be`, `slice_u8_write_u64_le/be`.
- **Numeric reductions**: `slice_i64_sum`, `slice_i64_min`, `slice_i64_max`, `slice_i64_window_sums`, `slice_i64_chunk_sums`, `slice_f64_sum`, `slice_f64_dot`, `slice_f64_window_means`.

## 2. Buffered Formatted Output & RAII File Writing (`std/io.fmx`)

`std/io.fmx` provides move-only, non-`Send` RAII wrappers (`FmtBuf` and `FileWriter`) with deterministic `impl Drop` cleanup and typed `IoErr` errors (`InvalidPath`, `OpenFailed`, `WriteFailed`, `FlushFailed`, `CloseFailed`, `AlreadyClosed`).

```fermix
import "../../std/io.fmx";

fn write_metrics_report(path: str, total: i64, mean: f64) -> usize ! IoErr using (IO, FFI) {
    // Buffered formatting into a single reusable RAII buffer:
    var fmt: FmtBuf = fmt_new();
    fmt_kv_str(inout fmt, "status", "ok");
    fmt_kv_i64(inout fmt, "total", total);
    fmt_kv_f64(inout fmt, "mean", mean, 3);

    // Flush formatted lines to stdout, or write straight to disk via RAII FileWriter:
    var writer: FileWriter = file_writer_create(path)?;
    let written: usize = file_write_fmt(inout writer, inout fmt)?;
    let _closed: bool = file_close(inout writer)?;
    // Even if an early `?` error occurs before `file_close`, `impl Drop for FileWriter`
    // flushes buffered bytes, closes the OS file handle, and frees memory deterministically.
    return written;
}
```

### Runnable End-to-End Example

See [examples/slice_and_io_ergonomics.fmx](../../examples/slice_and_io_ergonomics.fmx) for a complete runnable program combining `std/slice.fmx` and `std/io.fmx`:

```bash
fermix build --std examples/slice_and_io_ergonomics.fmx -o /tmp/slice_io_demo
/tmp/slice_io_demo
```
