# ggml-sm11

Minimal ggml / llama.cpp hook for the `sm11_shim` legacy-GPU path.

## Integration plan (feat/qodesh-legacy-gpu)
1. Build llama.cpp with WinLibs gcc (CPU, no AVX required — Athlon II).
2. Link `sm11_shim.c` + load `kernels.ptx`.
3. In the CPU `MUL_MAT` / `MUL_MAT_ID` forward (F32 weights), call `ggml_sm11_try_mul_mat` when
   `SM11_OFFLOAD=1` and the weight tensor is contiguous F32.
4. For always-active decision models: prefer the llama2.c full-forward path (already faster to iterate).
5. For **partial offload of a larger active model**: leave the graph on CPU, send selected large
   `MUL_MAT`s (FFN up/down, output) through sm11. Activations bounce once per offloaded op —
   still useful when the CPU is busy with another model.

## Status
Scaffolding. Next commit on qodesh: wire into b11540 `ggml-cpu` mul_mat and measure stories15M Q4_0
(dequant on CPU, F32 accumulate offload) vs F32.

## FreeBSD (angel) launch stack
- **`nv-sglrun`** around `llama-server` when using Linux-compat **`libcuda`** (required for `-lcuda` links; still required for SM11 `dlopen`).
- **`libc6-shim`** beside nv-sglrun for glibc symbols — set `LIBC6_SHIM` when using `scripts/serve.sh` (see `docs/vvram-ssd/PAGER.md`).

## HVVRAM pager + quants (gpu-legacy)
Copy into `ggml/src/ggml-cpu/` when applying `llama.cpp-b11540-sm11.patch`:
`sm11_shim.c`, `sm11_hvvram.c`, `sm11_q4k.c`, `nvso_client.c`, `sm11_kind.h`, `sm11_hvvram.h`, `sm11_q4k.h`, `nvso_client.h`, `sm11_compat.h`, `ggml_sm11_bridge.c`, plus `nvso/include/*.h` or `-I` to `gpu-legacy/nvso/include`.

**HVVRAM policy:** tile accounting through **`/dev/nvso0`** (`nvso_client.c`); load `nvso.ko` on angel. CUDA H2D remains the soft-path data mover until Stage 3 — see `docs/vvram-ssd/PAGER.md`.

- **`SM11_NVSO=1`** (default FreeBSD): ioctl `nvgpu_dma_post` per tile.
- **`SM11_HVVVRAM=1`**: staged weights through GPU arena (`SM11_ARENA_MIB`).
- **`SM11_W_Q4_K`**: LFM3 `MUL_MAT` via row dequant + `k_matvec`.
