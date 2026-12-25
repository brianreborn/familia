# GGML SM11 requirements

Official contract for the GGML SM11 backend on G84-class hardware. Progress numbers, failed experiments, and repair notes live in [SM11-TUNING.md](./SM11-TUNING.md). This file is the requirement set that code, benches, and fleet defaults must match.

**Update rule:** any change that adds, drops, or reinterprets a requirement below must land in the same commit (or the same working set before commit) as this document. Stale requirements are a bug.

Companion docs:

- [SM11-TUNING.md](./SM11-TUNING.md) — measurements and repair order
- [PAGER.md](../vvram-ssd/PAGER.md) — HVVRAM mapping and nvso tiles
- `code-bootstraps-llama.cpp/llama.cpp/ggml/src/ggml-sm11/README.md` — build and launcher

## 1. Scope and host

| ID | Requirement |
|----|-------------|
| SM11-R001 | SM11 offload targets NVIDIA compute capability **1.1** (G84 / GeForce 8600 GT class, ~**255 MiB** VRAM, PTX 4.1). |
| SM11-R002 | Primary development host is **angel**: FreeBSD kernel, i5-4570, G84 as CUDA device 0 under `nv-sglrun`. Graph `main_gpu` must match that CUDA index (`-mg 0`). |
| SM11-R003 | Models larger than VRAM (LFM3 1.7B Q4_K_M and DFlash2 draft) run with **mmap + HVVRAM**, not a forced full-device mapping of the weight set. |
| SM11-R004 | Oversized SM11 buffers (draft allocations that exceed 255 MiB) stay **sparse host-backed**. Only touched pages or rows become GPU-resident. `get_max_size` while HVVRAM is enabled is `SIZE_MAX`. |

## 2. Build and launch

| ID | Requirement |
|----|-------------|
| SM11-R010 | Enable with CMake `-DGGML_SM11=ON`. Link only `${CMAKE_DL_LIBS}`. Do not link `-lcuda` or `-lcudart` at build time. |
| SM11-R011 | Runtime `dlopen` of `libcuda` (`SM11_LIBCUDA`) and `cuModuleLoadDataEx` of prebuilt PTX. `SM11_PTX` names `kernels_sm11.ptx` only; the loader appends extra, fattn, and kquant PTX from that directory. Pre-concatenated PTX is invalid. |
| SM11-R012 | On FreeBSD, CUDA userland runs inside **`nv-sglrun`**. `nv_sglrun` is a shell function from `gpu-legacy/scripts/nv-sglrun-env.sh`. Host `LD_PRELOAD` of `libc6-shim` is forbidden. |
| SM11-R013 | `NV_SGLRUN_ENV_GLOBS` passes `SM11_*`, `GGML_SM11_*`, `GGML_BACKEND_PATH`, `LD_LIBRARY_PATH`, `FAMILIA_BACKEND`, and `NVSO_*` into the executor. New profiler env vars use those globs rather than a hard-coded list. |
| SM11-R014 | llama-server binds require `--api-key-file` (mode 0600 instance key), including loopback. |
| SM11-R015 | System `python3` on angel is not a supported interpreter for benches. Use `/home/green/.pyenv/versions/3.11.15/bin/python3.11`. `curl` is not assumed; health and completions use Python `urllib`. |

## 3. Correctness gates

| ID | Requirement |
|----|-------------|
| SM11-R020 | Greedy text on a short prompt is **byte-identical** to the CPU path (`-ngl 0`, same seed/temperature/top_k) before a hybrid **speed** claim. Two answers can both be qualitatively fine and still fail R020; record those in `HUMAN_EVAL.md` from `gpu-legacy/scripts/lfm3-greedy-equiv.sh`. |
| SM11-R021 | Harness² coding-v1 evolve panel stays **5/6** (rle-encode is the known fail). A pass-rate drop is a regression even if tok/s rises. |
| SM11-R022 | An op may join `SM11_GPU_OPS` only after isolated enablement matches CPU text **and** does not drop coding median vs the current SSM_CONV config. |
| SM11-R023 | Multidimensional `GET_ROWS` keeps the slice-offset path, including the host fallback for F32 and Q4_K/Q5_K/Q6_K rows. Indices outside `ne[1]` fail the op. |
| SM11-R024 | Recurrent conv state and other compute-buffer `OP_NONE` tensors stay out of the HVVRAM resident cache. Caching them produced stale shortconv results. |
| SM11-R025 | G84 `sm_11` has no hardware f64. `RMS_NORM`, `NORM`, and `SOFT_MAX` keep float math. Thread partial sums use Kahan compensation. `NORM` keeps the row mean across the variance pass and subtracts that saved mean on writeback. `SOFT_MAX` uses nearest range reduction and a degree-6 polynomial instead of `ex2.approx`. The host `NORM` fallback matches the CPU double sum, float mean, and float-stored variance. The host `SOFT_MAX` fallback includes attention sinks in the row max and the denominator. The host `ROPE` fallback matches `ggml_compute_forward_rope_flt` for `NORMAL` and `NEOX` (including YaRN when `ext_factor` is set). `SM11_ROPE_HOST=1`, `SM11_RMS_HOST=1`, `SM11_NORM_HOST=1`, and `SM11_SOFTMAX_HOST=1` force the matching host path and skip those PTX kernels for isolated bisects. The SSM_CONV PTX kernel runs only on contiguous tensors; a strided view uses the host fallback. `ADD`, `MUL`, `SUB`, `SCALE`, `CLAMP`, `UNARY`, `ROPE`, and `GET_ROWS` write packed rows, so a non-contiguous destination uses the host fallback. Masked `SOFT_MAX` keeps `max_bias` across rows while it refines the reciprocal. `ROPE` also requires the position tensor to cover `ne[2]` and any frequency factors to cover `n_dims/2`. GPU numeric checks stay blocked while a CUDA process exit can panic the host. |

## 4. Placement and ops

Fleet and scored benches default to `SM11_GPU_OPS=SSM_CONV` via `nv-sglrun-env.sh`. `FAMILIA_SM11_GPU_OPS` overrides that default; a bare `SM11_GPU_OPS` in the login environment does not. `SM11_SSM_CONV_HOST` defaults on in that launcher, so the shortconv kernel itself runs on the CPU while the surrounding cache copies stay on SM11.

| ID | Requirement |
|----|-------------|
| SM11-R030 | `GET_ROWS`, `SET_ROWS`, `FILL`, `CPY`, `CONT`, and `DUP` stay SM11-supported when their tensors live on SM11/HVVRAM buffers. Recurrent and KV state live on those buffers, and the CPU backend cannot run the copies. Forcing them through `SM11_CPU_OPS` leaves the scheduler without a backend for those buffers. |
| SM11-R031 | Default GPU compute on the current G84 path is **SSM_CONV** plus the mandatory ops in SM11-R030. `SM11_GPU_OPS=1` is a measured performance regression until kernels pass SM11-R022 and beat CPU. |
| SM11-R032 | **MUL_MAT stays on CPU** until `SM11_GPU_MULMAT=1` beats the i5-4570 on decode **and** prefill on the coding panel, host-backed Q4_K tiles stay inside the fleet arena, and DFlash2 acceptance matches the CPU draft path. |
| SM11-R033 | Named `.conv.` **SSM_CONV** may stay on SM11 (`SM11_SHORTCONV_PLACE` default on). CONCAT/PAD/CONT on that island (`SM11_SHORTCONV_COPY`) default **off**. |
| SM11-R034 | Layout ops (`NONE`, `RESHAPE`, `VIEW`, `PERMUTE`, `TRANSPOSE`) are buffer-only and always supported. |
| SM11-R035 | When `SM11_GPU_MULMAT=1`, named `.conv.` **MUL_MAT** nodes may be pinned to SM11 with the SSM_CONV island. Fleet and scored defaults leave `SM11_GPU_MULMAT` unset, so those matmuls stay on CPU. |
| SM11-R036 | LFM3-1.7B is a dense hybrid (shortconv and GQA attention, dense FFN). It is not an MoE. Selective offload means a named island or a layer slice, not one expert. |
| SM11-R037 | Host-backed LFM3 shortconv runs the CPU `SSM_CONV` kernel. `SM11_SSM_CONV_HOST` defaults on, including the fleet launcher. `SM11_SSM_CONV_HOST=0` restores the GPU kernel for a bisect. The GPU bounce lost at every measured shortconv shape on this host. |

## 5. HVVRAM pager

Library pager defaults and fleet defaults differ on purpose.

| Variable | Library default | Fleet / `sm11_llama_env` |
|----------|-----------------|--------------------------|
| `SM11_HVVVRAM` | `1` | `1` |
| `SM11_HVVVRAM_MAP` | `hybrid` | `hybrid` |
| `SM11_ARENA_MIB` | **192** | **32** (G84 ~255 MiB) |
| `SM11_ARENA_FROM_FREE` | 0 | inherit |
| `SM11_HVVVRAM_CACHE_MIB` | 64 | inherit |
| `SM11_STREAM_AHEAD_MIB` | 16 | inherit |
| `SM11_VRAM_RESERVE_MIB` | 16 | inherit |
| `SM11_PREDICT_PIN` | 0 | inherit |
| `SM11_PREDICT_SPANS` | 4 | inherit |
| `SM11_PAGER_PREFETCH` | 1 | inherit |
| `SM11_PAGER_TIMING_PAD` | 0 | inherit |

| ID | Requirement |
|----|-------------|
| SM11-R040 | Hybrid mapping: a buffer maps to device when it fits free VRAM after the reserve; otherwise it is host-backed. Tall tables (`ne[1] >= 32768`, at least 1 MiB) go host-first when the set does not fit, so unused `GET_ROWS` rows stay off the GPU. |
| SM11-R041 | The OS pager owns mmap, page cache, and swap. CUDA `cuMemcpyHtoD` moves bytes. nvso pins and accounts tiles; it does not DMA to the GPU on the current soft path. |
| SM11-R042 | The resident cache holds **immutable inference weights** only. Eligibility is `GGML_BACKEND_BUFFER_USAGE_WEIGHTS` on the `OP_NONE` leaf (same idea as `ggml_is_constant`), walking VIEW/RESHAPE/CONT/TRANSPOSE/PERMUTE. `GGML_TENSOR_FLAG_PARAM` is a training flag and is not the inference cache key. `GGML_TENSOR_FLAG_INPUT` is never cacheable. |
| SM11-R043 | Mutable activations use pooled staging (`stage_a` / `stage_b` / `stage_d`). Weight uploads that miss the resident cache use a dedicated H2D, not the activation ping-pong slots. |
| SM11-R044 | Host-backed storage leaves unused pages off the GPU. A write to a host-backed tensor drops overlapping resident spans. |
| SM11-R045 | Device and shared buffers dual-align to 256 bytes (`sm11_buft_get_alignment`). Reported `get_alloc_size` stays logical `ggml_nbytes`. |
| SM11-R046 | `/dev/nvso0` must be usable by the serve user (`root:video` `0660` is the required mode). `0600 root:root` makes tile pin a no-op and staging continues without pin. |
| SM11-R047 | Pager stats print only when `SM11_PAGER_STATS` or `GGML_SM11_PAGER_STATS` is set. Scored benches leave those unset. Stats include `ahead_ops` and `ahead_hits` when stream-ahead is compiled in, and `predict_holds` plus `predict_reuses` when predict-pin is compiled in. |
| SM11-R048 | HVVRAM on G84 is a performance path only if the next host weight moves before the op that needs it. On-demand tile copy is the correctness fallback. `SM11_PAGER_PREFETCH` only touches the next tile of the same op. Graph stream-ahead records the decode MUL_MAT weight order and stages the next whole weight into the ahead slot when that weight is not already resident. Until the multi-span predictor in SM11-R085 is the measured path, this one-weight slot remains the live contract. |
| SM11-R049 | The ahead slot holds one predicted weight. LFM3 Q4_K_M 2D weights are at most about 10.31 MiB, so the 16 MiB default covers them. A weight already in the resident cache does not consume the ahead slot. MUL_MAT uses a resident hit first, then an ahead hit, then a resident insert if the cache still has room, then an on-demand ahead stage so the tile loop can read one GPU span. Stream-ahead stays idle while MUL_MAT remains on the CPU under SM11-R032. |

## 5a. Predicted arenas and result-preserving reorder

HVVRAM uses two arenas. The virtual arena is the predicted host working set. The GPU arena is the streaming window that holds the tiles kernels are about to consume. The current 32 MiB fleet arena is a tile scratch. It stays the fleet default until the free-VRAM window is measured.

| ID | Requirement |
|----|-------------|
| SM11-R083 | The virtual arena may be larger than VRAM. mmap pages, the usage predictor, and nvso tile pins decide which host spans stay wired. ABI 2 pins and accounts those pages and does not move bytes to the GPU. A pin lasts until the CUDA copy of that span finishes. |
| SM11-R084 | The GPU window is sized from free VRAM after the display allocation, the 8 MiB SM11 scratch, `SM11_VRAM_RESERVE_MIB`, the resident cache, the ahead slot, and other live buffers. A blind 192 MiB `cuMemAlloc` is rejected on G84 when that much is not free. `SM11_ARENA_MIB` remains an explicit override. `SM11_ARENA_FROM_FREE` defaults off until a paired measurement accepts the sizer. When it is on and `SM11_ARENA_MIB` is unset, the pager allocates the ahead slot and scratch first, then takes the remaining free window. |
| SM11-R085 | The predictor names every upcoming host span the next consumer group will read, not only the next MUL_MAT weight. Prediction may page in and pin those spans before the consumer even while copies stay synchronous `cuMemcpyHtoD`. The SM11 binding has no async copy entry yet. `SM11_PREDICT_PIN` defaults off. When it is on, the pager WILLNEED-pins up to `SM11_PREDICT_SPANS` (default 4) upcoming host immutable weights, skips spans larger than 64 MiB, reuses a covering hold during `stage_block`, and releases holds that leave the window or the graph. |
| SM11-R086 | A reorder is legal only when tensor values stay the same. The new order must repeat from token to token so the decode predictor can lock. The gate is SM11-R020 byte identity, Harness 5/6, and unchanged logits at the known `matrix-bullets` near-tie. The path ships with compile-out `GGML_SM11_RISKY_REORDER` and runtime switch `SM11_REORDER`. `SM11_REORDER` defaults off until that gate passes. After compute, including a failed graph, SM11 restores the caller node order so a reused graph keeps its original order. The restore writes only the saved node count. |
| SM11-R087 | Safe LFM3 locality groups, when SM11-R086 is on: FFN `up` and `gate` share `ffn_norm_out` and meet at the later multiply; attention `q`, `k`, and `v` share `cur_in`, and `wqkv_gate` reads only `cur_in`, so the gate may move up beside QKV and join at the later multiply; shortconv `c` stays unused until after the convolution, and the recurrent-state read is independent of `bx = b * x` until the concat; uses of the same mmap weight stay adjacent when no intervening consumer depends on the unrelated op. |
| SM11-R088 | These stay in the original order: a norm before its consumer; Q and K norms before RoPE; a residual add after both inputs exist; recurrent and KV writes against later reads of the same state; a view with its source buffer; an in-place op after every earlier reader of that storage. |

## 6. Data-path batching

These paths exist in tree. Risky members also have compile-out and runtime off switches (section 8).

| ID | Requirement |
|----|-------------|
| SM11-R050 | `GET_ROWS` on host-backed weights with a host-backed dest gathers and dequants on the host from mmap (F32 / Q4_K / Q5_K / Q6_K) and skips the GPU round trip. |
| SM11-R051 | Otherwise `GET_ROWS` packs missing quantized rows into one staging H2D, then dequants each dest row. Resident hits skip the pack. Host dest uses `stage_d`, not a per-op `cuMemAlloc`. |
| SM11-R052 | `SET_ROWS` on host-backed src0/src1/dst scatters touched rows in place and drops resident spans on the dest view. It does not D2H/H2D the whole cache tensor for that case. |
| SM11-R053 | Scheduler D2H of several tensors from the same SM11 buffer uses `get_tensor_n` with one fence when that interface is compiled in and enabled. |
| SM11-R054 | After `graph_compute` already fenced, idle `get_tensor` / `synchronize` must not pay a second event poll when fence coalescing is compiled in and enabled. A device-side H2D, D2D, memset, or kernel launch marks the GPU pending again. |
| SM11-R055 | SSM_CONV and tiled MUL_MAT host destinations use `stage_d` and one `cuMemcpyDtoH`. That copy is synchronous, so those paths do not add a separate event fence before the D2H. The single `stage_d` slot means the next op cannot start until that D2H finishes. |

## 7. Scoring and benches

CPU+GPU scoring has two win axes. Either axis is a hybrid win. A tok/s collapse is not a CPU win.

| Axis | Win |
|------|-----|
| Latency | Higher median gen tok/s than the paired CPU-only baseline |
| CPU-offload | Lower llama-server CPU-seconds per generated token, pass rate held, tok/s at least **95%** of the CPU-only baseline |

| ID | Requirement |
|----|-------------|
| SM11-R060 | Scored coding runs use `gpu-legacy/scripts/lfm3-coding-bench.sh` with `SPAWN=cpu_ngl0,sm11_hvvram1_main` unless a document says otherwise. |
| SM11-R061 | Scored runs are **unprofiled**: `UNPROFILED=1` (default). Spawned servers must not inherit `GGML_SM11_PROFILE`, `GGML_SM11_PAGER_STATS`, `SM11_PAGER_STATS`, or `GGML_SM11_DEBUG_FALLBACK`. Profile dumps and DTrace captures are a separate pass (`PROFILED=1` or `--profiled`). |
| SM11-R062 | Default decode cap is **768** tokens (`MAX_TOKENS` / `--max-tokens`). Shorter caps under-represent a typical coding answer. Record `max_tokens` and `unprofiled` in `SUMMARY.md`. |
| SM11-R063 | Paired runs record median gen tok/s, median CPU %, CPU-s/tok, pass rate, prompt tok/s when available, and the run directory. Per-task rows also record `host_nonidle_pct`, load averages, `cpu_pct_adj` (idle-equivalent tree CPU%), and `host_contended` when outside load (Grok, agents, SSH) steals wall time. Treat unequal host-busy medians as an X-factor: tok/s drops for both arms; CPU-s/tok stays comparable but latency wins need similar `median_host_nonidle_pct`. |
| SM11-R064 | DTrace attaches to the live `llama-server` PID (the binary, not the wrapper). Full `dtrace -l -P pid…` is avoided (ENOMEM on this binary). Use module-scoped pid probes in `scripts/perf/sm11_dtrace_hotpath.{d,sh}`. |
| SM11-R065 | Unprivileged DTrace requires the `dtrace` device nodes usable by the operator (`root:green` `0660` is the documented mode). |
| SM11-R066 | Do not enable DFlash2, 128k context, or fleet tools as a scored substitute for the lean coding panel. Those stay a separate qualify step after the lean hybrid path wins. |

## 8. Risky optimizations (compile-out)

Risky paths default **on** in this tree so they can be measured. Each path is compile-out-able and runtime-disableable without deleting the code.

| CMake option | Runtime env (unset = on) | What it gates |
|--------------|--------------------------|---------------|
| `GGML_SM11_RISKY_FENCE_COALESCE` | `SM11_FENCE_COALESCE` | Skip idle GPU event polls (SM11-R054) |
| `GGML_SM11_RISKY_GET_TENSOR_N` | `SM11_GET_TENSOR_N` | Batched `get_tensor_n` (SM11-R053) |
| `GGML_SM11_RISKY_SET_ROWS_HOST_INPLACE` | `SM11_SET_ROWS_HOST_INPLACE` | Host-buffer `SET_ROWS` scatter (SM11-R052) |
| `GGML_SM11_RISKY_GET_ROWS_BATCH` | `SM11_GET_ROWS_BATCH` | Packed / host `GET_ROWS` (SM11-R050, SM11-R051) |
| `GGML_SM11_RISKY_STREAM_AHEAD` | `SM11_STREAM_AHEAD` | Predict and stage the next HVVRAM MUL_MAT weight (SM11-R048, SM11-R049) |
| `GGML_SM11_RISKY_REORDER` | `SM11_REORDER` | Result-preserving left bubble of independent MUL_MAT and GET_ROWS (SM11-R086). Runtime default off. |

| ID | Requirement |
|----|-------------|
| SM11-R070 | CMake `OFF` compiles the risky path out. Runtime `0` / `false` / `off` / `no` disables a compiled-in path without rebuild. |
| SM11-R071 | A risky path that drops Harness pass rate or greedy text vs CPU is turned off (runtime first, then CMake) and recorded in SM11-TUNING.md. |
| SM11-R072 | New experimental SM11/HVVRAM speed paths ship with the same two-level switch before they become a default. |

## 9. Out of scope for the current iteration

These stay out until the lean SSM_CONV hybrid path is a paired win under SM11-R061 and SM11-R062:

- Remaining kernel correctness bisect as a speed project
- `SM11_GPU_OPS=1`
- GPU MUL_MAT as a fleet or scored default (`SM11_GPU_MULMAT=1` is an experiment until SM11-R032 passes)
- Re-enabling `SM11_SHORTCONV_COPY`
- DFlash2 / 128k fleet qualify
- GPU overclock as a fleet default. A measured Coolbits ramp may be tried on angel; it is not a scored SM11 win until the clock actually changes and a paired bench is rerun.
- GPU-to-SSD peer DMA (nvso remains pin + account; CUDA still copies)

## 10. Document maintenance

| ID | Requirement |
|----|-------------|
| SM11-R080 | [SM11-TUNING.md](./SM11-TUNING.md) records measurements. This file records the contract. Do not move scored tables here except when a number becomes a gate (for example the 5/6 pass rule). |
| SM11-R081 | After a requirement, default, env name, bench flag, or risky toggle changes, update this file in the same working set. |
| SM11-R082 | PAGER.md remains the HVVRAM mechanism doc. If a pager default or cache rule changes, update both PAGER.md and section 5 here. |
