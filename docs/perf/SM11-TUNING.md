# SM11 tuning

Official requirements: [GGML_SM11_REQUIREMENTS.md](./GGML_SM11_REQUIREMENTS.md). This file is the measurement and repair log.

The remaining SM11 slowdowns are placement and data-movement bugs first, kernel bugs second. `SM11_GPU_OPS=SSM_CONV` is a workaround that recovered most of decode; it is not a finished GPU path.

### progress:

## What the measurements already say

Harness² coding-v1, lean servers, angel G84:

| Config | Median gen tok/s | vs CPU | median CPU % | CPU-s/tok |
|--------|------------------|--------|--------------|-----------|
| CPU only (2026-12-23) | **14.05** | 1.00 | — | — |
| Partial GPU + `SM11_GPU_OPS=SSM_CONV` | **12.69** | 0.90 | — | — |
| Partial GPU + `SM11_GPU_OPS=SSM_CONV` (2026-12-24 resident-cache fix) | **15.04** | 1.07 | — | — |
| Partial GPU + `SSM_CONV` (2026-12-24 staging pool + SSM_CONV skip-list) | **14.26** | 1.02 | — | — |
| Partial GPU + `SSM_CONV` (2026-12-24 SSM_CONV pin + `stage_d`) | **16.53** | 1.18 | — | — |
| Partial GPU + `SSM_CONV` + COPY island after PARAM fix | **13.46** | — | — | — |
| CPU only (paired 2026-12-24T061036) | **17.94** | 1.00 | **392.1** | **0.2497** |
| Partial GPU + `SSM_CONV`, COPY off (paired 2026-12-24T061036) | **16.48** | 0.92 | **391.0** | **0.2702** |
| CPU only (paired after HVVRAM batch, `/tmp/lfm3-coding/20261223T223408`, max_tokens=384) | **15.15** | 1.00 | **373.6** | **0.2805** |
| Partial GPU + `SSM_CONV` + HVVRAM batch (same run, max_tokens=384) | **13.87** | 0.92 | **372.3** | **0.3036** |
| CPU only (unprofiled, max_tokens=768, `/tmp/lfm3-coding/20261223T224124`) | **15.58** | 1.00 | **375.8** | **0.2757** |
| Partial GPU + `SSM_CONV` + risky batch/fence paths (same run, unprofiled, 768) | **12.93** | 0.83 | **366.2** | **0.3309** |
| Partial GPU + all SM11 kernels | **6.22** | 0.44 | — | — |
| Partial GPU, almost all compute on CPU | **6.25** | 0.45 | — | — |

Two facts follow:

1. Turning SM11 kernels on is still a **performance bug**, except `SSM_CONV`.
2. On the scored unprofiled 768-token paired run `/tmp/lfm3-coding/20261223T224124`, SSM_CONV is **neither** a latency win nor a CPU-offload win vs CPU-only: **12.93** vs **15.58** tok/s, and **0.3309** vs **0.2757** CPU-s/tok (5/6 each). Longer answers expose the gap: `rle-encode` hit the 768 cap on both sides (**9.38** vs **15.36** tok/s). SM11 prompt tok/s sat ~**33–48** vs CPU ~**47–59**. Server logs had no `GGML_SM11_PROFILE` dumps.

Fleet coder `:18200` is currently on the SSM_CONV workaround, but it still uses **128k ctx, tools, and DFlash2**. Those were not in the 12.69 coding run. Live fleet speed is unmeasured.

### 2026-12-24 checkpoint before the next test pass

LFM3-1.7B is dense, not MoE. The useful partial offload is the named shortconv island, not one expert.

Decode on the lean SSM_CONV path is still mostly CPU matmul. The first DTrace capture counted about **21.6 s** in `cpu_mul_mat` against about **0.37 s** in `sm11_backend_graph_compute`. Inside SM11, the remaining tax is host/GPU bounce: scheduler copies, per-op activation upload, and SSM_CONV D2H. Conv weights can stay in the resident cache. Activations cannot.

HVVRAM does not make GPU MUL_MAT viable by copying a weight only when the op asks. The model is about 1 GiB of mmap weights. The fleet arena is **32 MiB** and the resident cache defaults to **64 MiB**. LFM3 Q4_K_M 2D weights top out near **10.31 MiB**; `token_embd` is about **205 MiB** and stays a GET_ROWS table. Stream-ahead is now in the local `ggml-sm11` tree:

- record the decode MUL_MAT weight order and lock it after the sequence repeats
- at graph start, after each MUL_MAT, and at graph end, `madvise(WILLNEED)` and stage the next non-resident weight into a **16 MiB** ahead slot
- MUL_MAT uses a resident hit, then an ahead hit, then a cache insert, then an on-demand ahead stage so the tile loop can read one GPU span
- `SM11_STREAM_AHEAD=0` disables the predictor
- copies are still synchronous `cuMemcpyHtoD`

`ggml-sm11` and `llama-server` rebuilt successfully at **2026-12-24 07:01**. That binary has **not** had greedy equivalence or the unprofiled 768 paired bench yet. No new tok/s claim belongs in the table above until that pass finishes.

Clock: Coolbits **5** is loaded on `:0`, `xdpyinfo` lists **NV-CONTROL**, and idle clocks are still **540 / 702 MHz** at **54°C**. `sudo -n /usr/local/sbin/nvclock-x -n 550` returned success from the shell and printed `Can't switch to the Coolbits backend because the NV-CONTROL extension wasn't found.` The clock did not change. A Linux `nvidia-settings` install is not the next lever while that NV-CONTROL write fails. Do not treat overclock as measured speedup.

Next test passes, in order:

1. Greedy short prompt, CPU vs rebuilt SM11 SSM_CONV
2. Same greedy check with `SM11_GPU_MULMAT=1` and pager stats (`ahead_ops`, `ahead_hits`, `resident_hits`)
3. Unprofiled paired coding bench, `MAX_TOKENS=768`, `SPAWN=cpu_ngl0,sm11_hvvram1_main`
4. Risky-toggle bisect on that same protocol if the paired run is still behind CPU
5. MUL_MAT stays off the scored default until it matches CPU text and beats CPU on decode and prefill

### progress:

## Repair order

Work one lever at a time. Gate every change on: greedy text vs CPU, Harness² coding median, llama-server CPU-seconds per generated token, and DFlash2 acceptance if speculation is on. Keep MUL_MAT on CPU until a fused Q4_K path beats the i5-4570 on both decode and prefill.

CPU+GPU scoring has two win axes. A latency win is higher median gen tok/s. A CPU-offload win is lower llama-server CPU-seconds per generated token, with pass rate held and tok/s at least 95% of the CPU-only baseline. Either axis is a hybrid win. A tok/s collapse is not a CPU win, even if the CPU looks quieter.

### progress:

### 1. Instrument the remaining decode and CPU-offload gap before changing kernels

On the current SSM_CONV config, with the GPU idle:

- `GGML_SM11_PROFILE=1` for per-op wall time
- `GGML_SM11_PAGER_STATS=1` for H2D bytes, arena hits, staging time
- `GGML_SM11_DEBUG_FALLBACK=1` for host fallbacks and DtoH/HtoD

**DTrace (live, no rebuild):** attach to the running `llama-server` PID and aggregate counts + entry→return self-time on SM11 buffer paths, scheduler `tensor_get`/`tensor_copy`, and CPU `mul_mat`/`graph_compute`. Wildcard pid probes on `libggml-sm11.so` / `libggml-base.so.1.3.0` / `libggml-cpu-haswell.so` avoid listing the full 100k-probe table (ENOMEM).

```sh
# Baseline server on :18510 (see /tmp/sm11-profile/…); child PID, not the shell wrapper.
OUT=/tmp/sm11-profile/baseline-prebatch/dtrace-summary.txt \
  DURATION=50 PORT=18510 \
  scripts/perf/sm11_dtrace_hotpath.sh "$(pgrep -n llama-server)"
```

First pre-batching capture (96-token greedy completion, lean SSM_CONV profile server, 2026-12-24): **3648** `sm11_backend_graph_compute` (~**367 ms** sum self-time) vs **67584** `cpu_mul_mat` (~**21.6 s** sum self-time); **29090** `sm11_fence`; **1344** `sm11_buffer_get_tensor` (~**93 ms** sum, **1.4 ms** max); **2496** `sm11_upload_tensor` (~**40 ms**); scheduler **2509** `ggml_backend_tensor_get`, **3840** `tensor_copy`. Re-run the same script after batching/resident-cache fixes to diff aggregates without touching the binary beyond the intended code change.

Split the gap into: GET_ROWS staging, scheduler copies, SSM_CONV itself, and “everything else.” Do not start PTX work until this split exists.

#### progress:

- 2026-12-24 decode profile (idle GPU, lean server, 48-token completion, `SM11_GPU_OPS=SSM_CONV`): **SSM_CONV ~164 ms / ~480 ops** per graph batch; **SM11 wall inside graphs ~205 ms** vs **outside_ms ~2650 ms** (CPU + scheduler dominate). Opcode time on SM11 besides SSM_CONV: SET_ROWS ~15 ms, FILL ~14 ms, GET_ROWS ~8 ms.
- **stage H2D** (ephemeral `upload_tensor` + dest staging): **n≈518**, **~30 MiB**, **~69 ms** per graph dump. Before the resident-cache fix **`resident_hits=0`**; after **`resident_hits≈39`** per dump and **`stage` bytes drop ~60 MiB → ~30 MiB** — conv weights now hit `sm11_hvvram_resident`; activations (`bx` for shortconv) still re-upload every SSM_CONV.
- **Harness² coding-v1** median after resident fix: **15.04 tok/s** (run `/tmp/lfm3-coding/20261223T213817`, 5/6 tasks pass) vs **12.69** pre-fix and **14.05** CPU-only baseline → remaining gap is mostly activation H2D/D2H ping-pong, not conv weights.
- `ggml-sm11`: `sm11_tensor_immutable_weight()` treats VIEW/RESHAPE/CONT/TRANSPOSE chains into mmap weights as resident-cache eligible (not only `op==NONE`).
- `nv_sglrun-env.sh` passes `NV_SGLRUN_ENV_GLOBS` for profiler/pager env without hardcoded lists.

### HVVRAM resident cache (2026-12-24)

- **`sm11_tensor_immutable_weight()`** now keys off `GGML_BACKEND_BUFFER_USAGE_WEIGHTS` on the `OP_NONE` leaf (same rule as `ggml_is_constant`), not `GGML_TENSOR_FLAG_PARAM`. Compute-buffer `OP_NONE` tensors (recurrent conv state) stay uncached.
- **`upload_tensor`**: weights bypass the ephemeral ping-pong `stage_htod` slots when the resident cache cannot take a span; activations still use pooled staging.
- **GET_ROWS**: host/host gather for Q4_K/Q5_K/Q6_K (mmap dequant), packed `stage_htod` for missing quant rows (one H2D per op, not per row), `stage_d` instead of per-call `cuMemAlloc` for host destinations.
- **SET_ROWS**: row scatter directly on host-backed HVVRAM buffers (no whole-tensor D2H/H2D).
- **Live check** after rebuild: profile log `resident_hits=252` on a 96-token completion (was `0` with the PARAM gate); DTrace harness unchanged in `scripts/perf/sm11_dtrace_hotpath.{d,sh}`.

**Risky opts (compile-out + runtime):** CMake `GGML_SM11_RISKY_*` toggles (default ON in tree). Runtime `SM11_*=0` disables without rebuild: `SM11_FENCE_COALESCE`, `SM11_GET_TENSOR_N`, `SM11_SET_ROWS_HOST_INPLACE`, `SM11_GET_ROWS_BATCH`, `SM11_STREAM_AHEAD`. Scored coding baselines: `UNPROFILED=1 MAX_TOKENS=768 gpu-legacy/scripts/lfm3-coding-bench.sh` (strips `GGML_SM11_PROFILE` / pager stats on spawned servers). Use `PROFILED=1` or `--profiled` when you need SM11 profile dumps during a bench.
- **Harness² coding-v1** paired rerun still **neither** hybrid win: **13.87** vs **15.15** tok/s, **0.3036** vs **0.2805** CPU-s/tok (5/6 each, max_tokens=384). Resident cache is back; next HVVRAM lever is scheduler fence/D2H (`sm11_fence` ~8×/graph in DTrace), not more GET_ROWS row loops.
- **Unprofiled 768-token scored rerun** `/tmp/lfm3-coding/20261223T224124` after risky batch/fence switches: **12.93** vs **15.58** tok/s, **0.3309** vs **0.2757** CPU-s/tok, 5/6. Pass rate held; speed did not. Bisect the risky toggles (`SM11_FENCE_COALESCE=0`, `SM11_GET_ROWS_BATCH=0`, …) on this same unprofiled 768 protocol before treating those paths as a win.

### 2. Fix GET_ROWS as the main data-path bug

Partial offload **must** run GET_ROWS on SM11, because embedding weights sit on HVVRAM buffers the CPU backend cannot read. The current path is a serial per-row loop:

- DtoH or memcpy of indices
- pager `stage_block` H2D of one Q4_K row
- dequant kernel
- DtoD into the destination
- DtoH if the destination is host-backed

That is cheap for one decode token only if the row stays resident. It is expensive for prefill, and it is the tax paid on every token when the destination is not already on the same buffer as the next op.

Repair:

- Batch-stage all needed rows in one H2D, then one dequant launch
- Keep immutable embedding rows in the resident cache
- If the destination is host-backed, gather on the host from mmap and skip the GPU round trip
- Open `/dev/nvso0` as `root:video` 0660 so tile pin actually runs; today it is `0600 root:root`, so staging continues without pin

Success: SSM_CONV config decode ≥ 13.5 tok/s, prefill within ~5% of CPU, and CPU-s/tok recorded against the CPU-only baseline.

#### progress:

- GET_ROWS row cache already works (pager `resident_hits` on embedding rows). Remaining GET_ROWS cost is small in the SSM_CONV profile (~8 ms); batching is **deferred** until a fleet/DFlash2 profile shows it on the critical path.

### 3. Fix placement locality, not just individual kernels

The 6.25 → 12.47 jump from enabling only `SSM_CONV` is too large to be “the conv kernel is 2× faster.” The likely bug is **buffer ping-pong**: GET_ROWS writes SM11 memory, CPU SSM_CONV then copies activations back, and later ops copy again.

Repair:

- Keep a producer and its consumer on the same backend when the tensor lives on an SM11 buffer
- Stop bulk-uploading whole host tensors for ops that are not in the skip list (`MUL_MAT`, `FLASH_ATTN_EXT`, `GET_ROWS`, `SET_ROWS`)
- Treat scheduler split copies as a first-class profile counter

Success: `cpu_all` plus mandatory GET_ROWS should land near CPU speed. If it does not, GET_ROWS/placement is still the bug, and more GPU kernels will not help.

#### progress:

- **2026-12-24 phase 3 (placement):** `GGML_OP_SSM_CONV` is on the bulk-upload skip list (no whole-tensor H2D + D2H wrap). Ephemeral activations use a two-slot `stage_a`/`stage_b` pool in `sm11_upload_tensor` instead of `cuMemAlloc` per op; SSM_CONV stages `sx`/weights via `sm11_upload_tensor` (resident conv weights) and host destinations via stage slot + single D2H after the kernel.
- Lean coding-v1 re-bench after rebuild: **14.26** median tok/s (5/6 pass), same panel as prior rows; within noise vs **15.04** resident-only fix — confirm with `GGML_SM11_PAGER_STATS=1` that `stage H2D` alloc count drops vs ~518/graph.
- **2026-12-24 scheduler island:** `SM11_SHORTCONV_PLACE` defaults on and pins named `.conv.` **SSM_CONV** to the SM11 backend. Dest staging uses `stage_d` so `bx` uploads are not overwritten. Enabling CONCAT/PAD/CONT on that island (`SM11_SHORTCONV_COPY=1`) produced **0/6** Harness passes (looping garbage); those copy kernels stay off until they match CPU. Lean coding-v1 after the SSM_CONV-only pin: **16.53** median tok/s, 5/6 pass, 62.7 s wall (`/tmp/lfm3-coding/20261224T060352`).
- After the PARAM resident-cache fix, COPY=1 recovered **5/6** (rle-encode still fails the same unterminated-string check as the 16.53 run) but median fell to **13.46** tok/s, wall **101.12 s** (`/tmp/lfm3-coding/20261224T060642`). COPY stays default off.

### 4. Correctness-gate each remaining SM11 kernel before speed work

These already changed LFM3 greedy tokens when enabled alone:

- **RMS_NORM / NORM** — output can match CPU within ~1e-6 and logits still move; placement, not just arithmetic
- **SOFT_MAX** — same token flip
- **ROPE** — NEOX path was a wild-store bug; it has not been re-benched on the current binary
- **ADD / MUL / SUB** — flat modulo broadcast does not match LFM3 attention gating shapes
- **GET_ROWS** — multidimensional gathers were wrong before; keep the slice-offset path under test

Rule: an op may join `SM11_GPU_OPS` only if isolated enablement matches CPU text **and** does not drop coding median. Speed without that gate is not a win. After that gate, a CPU-offload win counts even when tok/s is flat.

#### progress:

### 5. Repair kernels only after they are correct, and only if they beat CPU

G84 is sm_11, PTX 4.1, ~255 MiB, no shuffles. The i5-4570 AVX path is a strong baseline. After correctness:

- Re-bisect `ROPE`, `RMS_NORM`, `SOFT_MAX`, `ADD`, `MUL` one at a time on an idle GPU (the last attempt died on pager arena / VRAM contention)
- Keep any op whose isolated median is within noise of SSM_CONV
- Keep any op that holds tok/s and cuts CPU-s/tok versus the SSM_CONV config
- Leave any op that drops below ~12 tok/s on CPU, even if the kernel is “implemented”

`SM11_GPU_OPS=1` at 6.22 tok/s is the current proof that “more GPU” is still a regression.

#### progress:

### 6. MUL_MAT stays on CPU until the Q4_K path is actually faster

LFM3 is Q4_K_M. SM11 MUL_MAT is off unless `SM11_GPU_MULMAT=1`, and the last isolated MUL_MAT bisect returned HTTP 500. G84 cannot hold the model in VRAM, so GPU matmul needs stream-ahead plus the resident cache. It is not a resident GEMM of the whole model.

2026-12-24: stream-ahead and ahead-slot MUL_MAT lookup are in the rebuilt library. They are unmeasured. When `SM11_GPU_MULMAT=1`, `.conv.` MUL_MAT may be pinned with the SSM_CONV island so in_proj/out_proj do not bounce activations back to the CPU between the two GPU ops.

Do not enable it for fleet serving until:

- host-backed Q4_K tiles stay inside the 32 MiB arena without alloc failures
- decode **and** prefill beat CPU MUL_MAT on the coding panel
- DFlash2 acceptance matches the CPU draft path

Until then, CPU MUL_MAT is the correct placement, not a missing feature.

#### progress:

### 7. Treat DFlash2 as a separate performance bug

Earlier SM11+DFlash2 coding/matrix runs fell to ~2–3.5 tok/s with ~8% acceptance. Fleet coder still launches:

`--spec-type draft-dflash2 --spec-draft-n-max 15`

Skill rule: if the draft costs more than the accepted length, speculation loses. Measure three configs on the live 128k/tools argv:

- SSM_CONV, no draft
- SSM_CONV, DFlash2 on CPU (`-ngld 0`)
- CPU-only, DFlash2 on CPU

Keep DFlash2 on the fleet coder only if it beats no-draft on coding wall time **and** acceptance matches CPU.

#### progress:

### 8. Pager and arena after the GET_ROWS path is batched

Once GET_ROWS is not a serial H2D loop:

- Sweep `SM11_ARENA_MIB` 16 / 32 / 64 against pager stats
- Confirm prefetch helps decode and does not thrash the 255 MiB card
- Re-enable nvso tile pin after the device ACL fix

Arena size is a tuning lever. It is not the current 2× regression.

#### progress:

### 9. Qualify on fleet argv, not only the lean bench

The 12.69 number is ctx 8192, no tools, no DFlash2. The live coder is ctx 128000, tools, DFlash2, `-t 2`. After each repair, rerun:

- lean coding bench (compare tok/s and CPU-s/tok to CPU-only 14.05 and the current SSM_CONV pin)
- one fleet-shaped coder request on `:18200`
- greedy CPU equivalence

A lean win that disappears at 128k is not a fleet win.

#### progress:

## What not to do

- Do not turn `SM11_GPU_OPS=1` back on for serving.
- Do not chase MUL_MAT GPU offload before GET_ROWS and placement are fixed.
- Do not score a clock speedup until `nvclock-x -n` actually changes the reported MHz.
- Do not treat SSM_CONV as “SM11 is done.” It is the only op that currently pays for the hybrid tax.
- Do not mix installer/graph work into these measurements; one GPU job, one lever.

### progress:

## Expected outcome

SSM_CONV serving should keep the decode latency win and cut llama-server CPU-s/tok versus CPU-only, then stop losing prefill. Further GPU ops are optional accelerators, admitted one at a time when they win on tok/s or CPU offload. MUL_MAT on G84 is a later project, gated on beating CPU with Q4_K tiles, not on kernel completeness.

### progress:
