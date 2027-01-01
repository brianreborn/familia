# gpu-legacy: LLM inference on qodesh's GeForce 8600 GT (sm_11, 256 MiB, driver 341.92)

Status: **working, GPU gives the same answer but runs slower than the CPU.** Greedy output matches the CPU output exactly.

## How it works (no CUDA toolkit or MSVC needed)
- `matvec_sm11.ptx`: matvec kernel written by hand in PTX 4.1, `.target sm_11`. The driver's built-in compiler turns it into GPU code at runtime.
- `sm11_shim.c`: a plain C interface (`sm11_register`, `sm11_matmul`) that loads `nvcuda.dll` at runtime through the CUDA driver API. It keeps as much of the weight file in VRAM as fits and streams the rest through a 4 MiB staging buffer. If anything fails it falls back to the CPU. Any modern compiler can link it, so it is the planned hook for a ggml backend.
- `run.c` / `win.c`: karpathy/llama2.c with its `matmul` routed to the shim when `FAMILIA_GPU=1`. Setting `SM11_NO_STREAM=1` keeps the tensors that aren't in VRAM on the CPU. `SM11_RESIDENT_MIB` caps how much stays in VRAM.
- `sm11_shim.cu` + `build.bat`: the same interface for nvcc 6.5 + VS2013. **Not built**, because qodesh has no VS2013 `cl.exe` (the VS 12.0 folder is empty).
- Build: `build-gcc.bat` (portable WinLibs gcc 16.1 at `E:\temp\tools\mingw64`, sha256 verified).

The verified G84 runtime is the Windows `nvcuda.dll` path on qodesh. The POSIX
shim can load `libcuda` when a compatible driver API is installed. The operator
reports a CUDA 6.5/NVIDIA 341 support set, but it has not been validated as a
FreeBSD runtime on Angel; the current G84 entry is PCI-inventory-only and must
not be used for GPU offload. Building the POSIX tools on FreeBSD does not
establish a working GPU runtime.

The POSIX Makefile enables OpenMP by default for the CPU paths. FreeBSD clang
may require `pkg install devel/openmp`; use `make OPENMP=` to build without
OpenMP when that runtime is unavailable.

The event-polling async fence is bounded to five seconds. If completion does
not arrive, the shim returns an error, disables its GPU path, and leaves pinned
staging unreused rather than reporting completion or risking DMA buffer reuse.
`SM11_SYNC=1` remains the explicit legacy synchronous mode and is not covered
by that asynchronous fence bound.

## Results (stories15M fp32, greedy, 200 tokens, 2 threads, Athlon II X2 B24)
| runtime | tok/s |
|---|---|
| llama2.c CPU (this exe, FAMILIA_GPU=0) | 68–71 |
| GPU, 40 MiB in VRAM + 17 MiB streamed per token (56 MiB VRAM free) | 17.4 |
| GPU, all 57 MiB in VRAM (91 MiB free on that run) | 18.5 |
| llama.cpp b11540 win-cpu-x64, stories15M F32, tg128 | 68.5 |
| llama.cpp b11540 win-cpu-x64, stories15M Q4_0, tg128 / pp64 | 201 / 487 |

The bottleneck is overhead on each of the ~43 matmul calls per token: a blocking H2D copy, a launch, and a D2H copy under WDDM. Memory bandwidth is not the limit. Next steps: keep activations on the GPU (rmsnorm/rope/softmax/silu kernels) and copy back only the logits; batch the prompt (pp), where the GPU matvec becomes a matmul; then a ggml backend that uses this shim.

Only 56–91 MiB of the 256 MiB VRAM is free, because the card also drives the desktop.

## Quant + batch (2026-10-10)

See [BENCH-QUANT.md](BENCH-QUANT.md). Pipelined `sm11_matvec_batch`: 1.24x (N=3) to 1.39x (N=8) vs synced singles when W is resident.
Concurrency: [bench-concurrency/SUMMARY.md](bench-concurrency/SUMMARY.md) — concurrent CPU+GPU combined 91.6 t/s > max-alone 80.7.

## Decision model (#24)

See [DECISION-MODEL.md](DECISION-MODEL.md) and [bench-decision/SUMMARY.md](bench-decision/SUMMARY.md).


## nvso (FreeBSD research scaffold)

See [nvso/README.md](nvso/README.md) and `docs/vvram-ssd/`. In-tree soft domain bookkeeping plus a userspace `nvsoctl -n` smoke. SandForce firmware and peer DMA are not in this path, and sm11 does not use it.

## Angel (FreeBSD, ggml-sm11 + LFM3)

Operator loop on **angel** (GeForce 8600 GT, `cuda-sm11-ptx` in `graph.yaml`):

| Step | Command |
|------|---------|
| Env + `nv_sglrun` | `. gpu-legacy/scripts/nv-sglrun-env.sh && sm11_llama_env` |
| Quick inventory | `sh gpu-legacy/scripts/sm11-status.sh` |
| CUDA + LFM3 | `sh gpu-legacy/scripts/sm11-status.sh --probe --smoke` |
| Rebuild backend | `JOBS=4 sh gpu-legacy/scripts/sm11-rebuild.sh ggml-sm11` |
| Matrix bench | `CONFIGS=sm11_hvvram1_dflash2 sh gpu-legacy/scripts/lfm3-matrix-bench.sh` |
| Full post-boot | `sh gpu-legacy/scripts/post-reboot-validate.sh` |

Build tree: `code-bootstraps-llama.cpp/build-freebsd-amd64-sm11-b12977/`. Fork tracking: familia **#665**, llama.cpp `ggml-sm11` on `brianreborn/llama.cpp`.
