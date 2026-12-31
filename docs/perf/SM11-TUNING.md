# SM11 tuning

Official requirements: [GGML_SM11_REQUIREMENTS.md](./GGML_SM11_REQUIREMENTS.md). This file is the measurement and repair log.

The remaining SM11 slowdowns are placement and data-movement bugs first, kernel bugs second. `SM11_GPU_OPS=SSM_CONV` is a workaround that recovered most of decode; it is not a finished GPU path.

## 2026-12-30 Angel deployment check

Isolated lean LFM3 Q4_K_M requests on Angel, 32 generated tokens after an eight-token warmup, showed SM11 with host shortconv at 10.20 tokens/s. Running the shortconv PTX kernel instead fell to 3.75 tokens/s and changed greedy text. Disabling named shortconv placement reached 7.60 tokens/s. The host shortconv path remains the best measured SM11 configuration in this small sample. The SM11 profile reported about 157 ms inside 1,584 graph calls and 8,529 ms outside them, so scheduling and CPU work still dominate this request.

The same lean prompt with DFlash2 `draft_max=15` reached 1.93 tokens/s on CPU and 2.36 tokens/s with SM11, with only about 8% draft acceptance. A separate CPU run at `draft_max=8` reached 1.36 tokens/s with 12% acceptance. The eight-token main-only CPU check reached 13.74 tokens/s. These short runs support keeping DFlash2 opt-in on Angel while longer coding and tool-use workloads are measured. Captures are in `/tmp/fam-bench.XJhLxt8j/matrix`, `/tmp/fam-profile.5dqI3Dbo/matrix`, `/tmp/fam-gpuconv.5FVMAz86/matrix`, `/tmp/fam-noisland.gJsGLuQb/matrix`, `/tmp/fam-specpair.Nhydwuy5/matrix`, and `/tmp/fam-draft8.JGlkUQJL/matrix`.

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
| CPU only (unprofiled 768, stream-ahead rebuild, `/tmp/lfm3-coding/20261223T230625`) | **15.07** | 1.00 | **372.9** | **0.2804** |
| Partial GPU + `SSM_CONV` + stream-ahead (same run, `dfeb10d` binary) | **13.98** | 0.93 | **370.6** | **0.3003** |
| CPU only (unprofiled 768, `SM11_STREAM_AHEAD=0` on hybrid only, `/tmp/lfm3-coding/20261224T0730-streamahead0`) | **13.19** | 1.00 | **331.1** | **0.3301** |
| Partial GPU + stream-ahead **off** (same run) | **13.46** | 1.02 | **361.4** | **0.3176** |
| CPU only (`SM11_FENCE_COALESCE=0` bisect, `/tmp/lfm3-coding/20261224T0735-fencecoalesce0`, **host contended**) | **3.53** | 1.00 | **203.2** | **0.6437** |
| Partial GPU + `SM11_FENCE_COALESCE=0` (same run, hybrid **after** CPU arm) | **12.79** | 3.62† | **359.4** | **0.3254** |
| Partial GPU + all SM11 kernels | **6.22** | 0.44 | — | — |
| Partial GPU, almost all compute on CPU | **6.25** | 0.45 | — | — |

† **20261224T0735-fencecoalesce0:** automated win label is **invalid** when the CPU-only arm is starved (median **3.53** tok/s vs ~15 on idle-ish paired runs).

Two facts follow:

1. Turning SM11 kernels on is still a **performance bug**, except `SSM_CONV`.
2. On the scored unprofiled 768-token paired run `/tmp/lfm3-coding/20261223T224124`, SSM_CONV is **neither** a latency win nor a CPU-offload win vs CPU-only: **12.93** vs **15.58** tok/s, and **0.3309** vs **0.2757** CPU-s/tok (5/6 each). Longer answers expose the gap: `rle-encode` hit the 768 cap on both sides (**9.38** vs **15.36** tok/s). SM11 prompt tok/s sat ~**33–48** vs CPU ~**47–59**. Server logs had no `GGML_SM11_PROFILE` dumps.

The live angel coder on `:18200` is the CPU LFM3 plus DFlash2 server: `-ngl 0 -c 65536 -np 1 -t 4 -fa off`, draft on CPU. The angel relaunch graph now matches that resident. Chat, vision, and omni stay on-demand SM11 placements and were not started. Live fleet speed of the CPU resident is unmeasured.

### 2026-12-24 checkpoint before the next test pass

LFM3-1.7B is dense, not MoE. The useful partial offload is the named shortconv island, not one expert.

Decode on the lean SSM_CONV path is still mostly CPU matmul. The first DTrace capture counted about **21.6 s** in `cpu_mul_mat` against about **0.37 s** in `sm11_backend_graph_compute`. Inside SM11, the remaining tax is host/GPU bounce: scheduler copies, per-op activation upload, and SSM_CONV D2H. Conv weights can stay in the resident cache. Activations cannot.

HVVRAM does not make GPU MUL_MAT viable by copying a weight only when the op asks. The model is about 1 GiB of mmap weights. The fleet arena is **32 MiB** and the resident cache defaults to **64 MiB**. LFM3 Q4_K_M 2D weights top out near **10.31 MiB**; `token_embd` is about **205 MiB** and stays a GET_ROWS table. Stream-ahead is now in the local `ggml-sm11` tree:

- record the decode MUL_MAT weight order and lock it after the sequence repeats
- at graph start, after each MUL_MAT, and at graph end, `madvise(WILLNEED)` and stage the next non-resident weight into a **16 MiB** ahead slot
- MUL_MAT uses a resident hit, then an ahead hit, then a cache insert, then an on-demand ahead stage so the tile loop can read one GPU span
- `SM11_STREAM_AHEAD=0` disables the predictor
- copies are still synchronous `cuMemcpyHtoD`

`ggml-sm11` and `llama-server` rebuilt at **2026-12-24 07:01** (`code-bootstraps-llama.cpp` **`dfeb10d`**). Post-rebuild scoring below.

**Greedy equivalence (SM11-R020 vs human eval):** R020 is **byte identity** vs CPU for speed claims. Two answers can both be correct and still fail R020. Use `gpu-legacy/scripts/lfm3-greedy-equiv.sh` → `HUMAN_EVAL.md`.

**Retest 2026-12-24 (no warmup, `cache_n=0`, `/tmp/sm11-greedy-equiv-20261224T0720`, 64 tokens):** **2/3** panel prompts byte-identical (`iso-date`, `balanced-brackets-lead`). Only **`matrix-bullets`** diverges at char 4 (“Divide…” vs “How…”) — both explain binary search; see `HUMAN_EVAL.md` there. Earlier `/tmp/lfm3-greedy-streamahead-20261224T070500` mismatch on that prompt was **not** warmup KV pollution (`WARMUP_TOKENS=0` reproduces it in `/tmp/lfm3-greedy-nowarm-20261224`).

**`matrix-bullets` at `max_tokens=256`** (`/tmp/sm11-greedy-equiv-matrix256-20261224T0747`): still **FAIL** R020 (same char-4 fork). CPU **72** tokens (three short bullets, sha `162a7776…`); SM11 **110** tokens (three bullets, sha `f28ef7ec…`). Both completions finish under the cap — divergence is **greedy path / hybrid logits**, not 64-token truncation. Human panel: SM11 answer is factually fine and on-prompt but **not** byte-identical; fleet may accept quality for chat copy, **not** as an R020 pass until logits match or R020 documents a prompt exception (`HUMAN_EVAL.md` in that run dir).

**Logits (2026-12-24, `/tmp/sm11-logits-matrix-20261224/logits.json`):** first two generated tokens match (`- **`). Token 3 is a **near-tie**: CPU `Divide` logprob **−1.370** vs `How` **−1.656** (gap **0.286**); SM11 `How` **−1.646** vs `Divide` **−1.816** (gap **0.170**). Hybrid SSM_CONV numerics flip a close greedy choice; later tokens stay coherent. This is not a 64-token cap artifact.

**Speed snapshot (same bullet prompt, no warmup, not scored — CPU was ~1 tok/s while equiv+M11 contended):** `/tmp/lfm3-greedy-nowarm-20261224` matrix row is timing-noise only.

### 2026-12-24 SSM_CONV host path

Pinned host staging is unavailable on this G84 stack: `cuMemAllocHost_v2` and `cuMemHostAlloc(..., 0)` return CUDA 999, `cuMemHostAlloc` DEVICEMAP returns 801, and `cuMemHostRegister_v2` returns 999. `cuMemAlloc` and pageable HtoD succeed. Synchronous `cuMemcpyDtoH` already drains the default stream, so the scheduler, `get_tensor`, and host-dest copies now DtoH without a separate event fence.

LFM3-shaped microbench, `d_conv=6`, `n_embd=2048`, weights resident, CPU `-O2` single thread (`/tmp/sm11_ssm_shapes6`, `/tmp/sm11_ssm_mixed`):

| n_t | GPU bounce ms | GPU kernel ms | CPU ms | live mixed host ms |
|-----|---------------|---------------|--------|--------------------|
| 1 | 0.146 | 0.057 | 0.009 | 0.051 |
| 8 | 0.499 | 0.364 | 0.085 | 0.081 |
| 32 | 1.795 | 1.395 | 0.891 | 0.718 |
| 128 | 6.775 | 5.466 | 5.013 | 5.396 |
| 512 | 34.107 | 25.390 | 14.439 | 22.164 |

The GPU path lost at every measured shape. Live placement is activations on `SM11_Host`, conv weights and destination on the SM11 device. `SM11_SSM_CONV_HOST=1` now copies those small spans, caches the immutable weight host image, and runs the CPU kernel. `SM11_SSM_CONV_HOST=0` restores the GPU kernel.

`SM11_GPU_OPS=SSM_CONV` also has to keep cache `CPY`/`CONT`/`DUP` supported. Those ops write recurrent state on SM11 buffers the CPU backend cannot reach. Offload stays false so ordinary copies are not pulled onto the GPU. A whitelist server that omitted that claim aborted at load on `cache_r_l0` `CPY`.

Side probe `/tmp/sm11-hostconv-20261224/server6.err`, port 18510, `-ngl 99 -c 512`, `SM11_NVSO=0`: log `SSM_CONV host path ok dst_dev=1 sx_dev=0 c_dev=1`. The 48-token binary-search chat matched the CPU text byte for byte (`cpu-chat.txt` vs `sm11-chat6.txt`). That short chat is a correctness check, not a scored speed run. Angel `:18200` stayed on the CPU coder and was not restarted.

**`SM11_GPU_MULMAT=1` + pager stats** (`PROFILED=1`, one coding task, 64 tokens, `/tmp/lfm3-mulmat-pager-20261224T071200`): server completed; end-of-run summary line `ahead_ops=0 ahead_hits=0 prefetch_ops=0 resident_hits=172 blocks_staged=86`. Stream-ahead did not record MUL_MAT overlap on this path. Harness 0/1 is from the 64-token cap (truncated answer), not an HTTP 500. Keep MUL_MAT off the fleet default.

**MUL_MAT whitelist probe** (`/tmp/sm11-mulmat-whitelist-20261224`, 16-token chat, `GGML_SM11_PROFILE=1`):
- `SM11_GPU_OPS=SSM_CONV` + `SM11_GPU_MULMAT=1`: MUL_MAT stayed off SM11 (`has_mul_mat` false), **13.86** tok/s, `ahead_ops=0`. The flag alone does not beat the `SM11_GPU_OPS` whitelist. `nv-sglrun-env.sh` also overwrites shell `SM11_GPU_OPS` from `FAMILIA_SM11_GPU_OPS` (default `SSM_CONV`).
- `FAMILIA_SM11_GPU_OPS=SSM_CONV,MUL_MAT` + `SM11_GPU_MULMAT=1`: MUL_MAT ran on SM11 (`n=1538`, **206003.5** ms). Request **timed out**. Pager `blocks_staged=1462 bytes_staged=10127680848 stall_ms=3739.88 resident_hits=196 cache_used=67107584 ahead_ops=0 ahead_hits=0`. Profile paths were only `tiled-resident` and `tiled-whost`; every MUL_MAT had host activations (`xH`) and a device dest (`dD`), so the fast device kernel never ran. Sample kernels: q4_K `k=2048 m=6144 n=2` **140 ms**; q5_K `k=2048 m=7680` **371 ms**.
- Same whitelist with `SM11_GPU_MULMAT=0`: MUL_MAT stayed on CPU, **10.79** tok/s.
- `ahead_ops=0` on that GPU MUL_MAT run is **not** a stream-ahead bug: the probe copied the agent shell, which still had `SM11_STREAM_AHEAD=0` from the earlier streamahead0 bisect.
- Reprobe with `SM11_STREAM_AHEAD=1` (`/tmp/sm11-mulmat-ahead-reprobe-20261224`, 1-token chat): stream-ahead **did** fire. Pager `ahead_ops=2420 ahead_hits=759 blocks_staged=2469 bytes_staged=15049882224 stall_ms=4735.29 resident_hits=79 cache_used=772352`. MUL_MAT still lost: `n=769` **159186.3** ms. Prompt eval **17** tokens in **129309** ms (**0.13** tok/s). The mmprof label `tiled-resident` also covers ahead-slot hits, not only the 64 MiB resident cache. Host activations (`xH`) still keep every MUL_MAT on the tiled path. Keep MUL_MAT off the fleet default.

**Unprofiled 768 paired bench** (`/tmp/lfm3-coding/20261223T230625`): **15.07** vs **13.98** median tok/s, **0.2804** vs **0.3003** CPU-s/tok, **5/6** pass each (`rle-encode` fails on both). **Neither** latency nor CPU-offload win vs CPU on this rebuild.

Clock: Coolbits **5** is loaded on `:0`, `xdpyinfo` lists **NV-CONTROL**, and idle clocks are still **540 / 702 MHz** at **54°C**. `sudo -n /usr/local/sbin/nvclock-x -n 550` returned success from the shell and printed `Can't switch to the Coolbits backend because the NV-CONTROL extension wasn't found.` The clock did not change. Do not treat overclock as measured speedup.

Next levers:

1. **`matrix-bullets`:** cut-off ruled out at 256 tokens; chase **logits** on this prompt only (or write an R020 exception with both full outputs). Human eval accepts SM11 **qualitatively**; byte gate still **fail**.
2. Risky-toggle bisect: **`SM11_STREAM_AHEAD=0`** unprofiled 768 → `/tmp/lfm3-coding/20261224T0730-streamahead0` (**13.46** vs **13.19** tok/s, **0.3176** vs **0.3301** CPU-s/tok, 5/6; **neither** scored win; CPU baseline depressed vs prior paired run). **`SM11_FENCE_COALESCE=0`** → `/tmp/lfm3-coding/20261224T0735-fencecoalesce0`: harness printed **both** wins but **CPU median 3.53 tok/s** (Grok/active-host contention on the first spawn); **do not treat as scored** — rerun with idle host or matched `median_host_nonidle_pct` before admitting fence-coalesce off. Next: other risky toggles on an idle or cordoned CPU set.
3. `ahead_ops=0` closed: MUL_MAT was not on SM11 under the `SSM_CONV` whitelist, and the later whitelist probe inherited `SM11_STREAM_AHEAD=0`. With stream-ahead on, `ahead_ops=2420` / `ahead_hits=759`, and GPU MUL_MAT is still ~0.13 prompt tok/s. Keep MUL_MAT on CPU.
4. MUL_MAT stays off the scored default until greedy matches CPU and decode+prefill beat CPU

### progress:

## Repair order

Work one lever at a time. Gate every change on: greedy text vs CPU, Harness² coding median, llama-server CPU-seconds per generated token, and DFlash2 acceptance if speculation is on. Keep MUL_MAT on CPU until a fused Q4_K path beats the i5-4570 on both decode and prefill.

CPU+GPU scoring has two win axes. A latency win is higher median gen tok/s. A CPU-offload win is lower llama-server CPU-seconds per generated token, with pass rate held and tok/s at least 95% of the CPU-only baseline. Either axis is a hybrid win. A tok/s collapse is not a CPU win, even if the CPU looks quieter.

**X-factor — host not idle:** While Grok, Cursor agents, or other shell work runs on angel, scored runs are not on an idle box. Outside load stretches wall time for both CPU-only and hybrid arms, so median tok/s falls for the whole paired run. `scripts/perf/proc_cpu.py` now samples host non-idle CPU during each task; `SUMMARY.md` lists `median_host_nonidle_pct` and how many tasks were flagged contended. Raw tree `cpu_pct` understates demand under contention; use `cpu_pct_adj` for “how hard was llama trying” and keep **CPU-s/tok** for offload wins. Do not compare a run taken under heavy Grok use to an earlier idle snapshot without noting host busy %.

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
- Keep `/dev/nvso0` at `root:video` 0660, and export a queue with nonzero `sq_entry_bytes`, so tile pin actually runs. A zero entry size makes queue export fail and staging continues without pin

Success: SSM_CONV config decode ≥ 13.5 tok/s, prefill within ~5% of CPU, and CPU-s/tok recorded against the CPU-only baseline.

#### progress:

- GET_ROWS row cache already works (pager `resident_hits` on embedding rows). Remaining GET_ROWS cost is small in the SSM_CONV profile (~8 ms); batching is **deferred** until a fleet/DFlash2 profile shows it on the critical path.
- 2026-12-24 host fallback now gathers F32 and Q4_K/Q5_K/Q6_K `GET_ROWS` with the CPU slice offsets. RMS_NORM/NORM host fallback matches the CPU float-square / float-sum formulas. SM11 RMS_NORM, NORM, and SOFT_MAX PTX keep approx div/sqrt/rcp, then one Newton step. GPU numeric check stays blocked while a CUDA process exit can panic the host. Fleet `SM11_GPU_OPS` stays `SSM_CONV`.
- Later the same day: `sm11_norm_f32` subtracted the variance from each element because the variance pass reused the mean register. Writeback now subtracts a saved mean. G84 has no f64, so RMS_NORM, NORM, and SOFT_MAX thread sums use Kahan compensation. SOFT_MAX replaces `ex2.approx` with nearest reduction and a degree-6 polynomial; a host float check of that polynomial stayed within about `7e-9` of libm softmax on rows up to 2048. Host NORM now uses the CPU double sum and double variance. PTX was not loaded on the GPU. Fleet `SM11_GPU_OPS` stays `SSM_CONV`.
- Host NORM now stores the double variance in a float before `sqrtf`, matching `ggml_compute_forward_norm_f32`. The SSM_CONV GPU kernel now refuses a non-contiguous tensor so a strided view uses the host fallback. PTX was still not loaded on the GPU. Fleet `SM11_GPU_OPS` stays `SSM_CONV`.
- Re-read of the current kernels: LFM3 `MUL` of `[head, heads, tokens]` by a `[1, heads, tokens]` gate uses the per-dimension broadcast kernels, not the old flat modulo. A host index model of that gate shape had 0 mismatches. LFM3 RoPE is NEOX, and the NEOX kernel pairs `i` with `i + n_dims/2` and reads `pos[ne2]`. The NEOX exponent formula matches the CPU `base^(-2*pair/n_dims)` path; the PTX `lg2`/`ex2`/`sin`/`cos` approximations were not measured. `ADD`/`MUL`/`SUB`/`ROPE` now refuse a non-contiguous destination because those kernels write packed rows. The host softmax fallback now includes sinks; the host check matched the CPU sink formula within `1.5e-8`. PTX was still not loaded on the GPU. Fleet `SM11_GPU_OPS` stays `SSM_CONV`.
- **2026-12-24 RoPE host:** `sm11_host_fallback` now implements `NORMAL`/`NEOX` RoPE with the same cache and pair rotation as `ggml_compute_forward_rope_flt`. `SM11_ROPE_HOST=1` skips the PTX kernel so `SM11_GPU_OPS=ROPE` bisects can chase `matrix-bullets` logits without loading RoPE on the card. PTX RoPE is still unmeasured on G84 while CUDA exit is unsafe.
- **2026-12-24 packed dest + host bisect flags:** `SCALE`, `CLAMP`, and `UNARY` PTX kernels write packed rows, so a strided destination now falls back to the host. Host fallback covers SILU, GELU, RELU, SIGMOID, TANH, and CLAMP. `SM11_RMS_HOST`, `SM11_NORM_HOST`, and `SM11_SOFTMAX_HOST` skip those PTX kernels the same way `SM11_ROPE_HOST` does. Host check vs CPU: NEOX/NORMAL RoPE `1.2e-7`, RMS_NORM `0`, softmax sinks `1.5e-8`, SILU `1.2e-7`, CLAMP `0`. Fleet `SM11_GPU_OPS` stays `SSM_CONV`. PTX was not loaded on the GPU. Angel `:18200` stayed on PID 65469.
- **2026-12-25 host check and GET_ROWS dest:** Extended host check vs CPU also passed YaRN NEOX RoPE `1.2e-7`, freq-factor NORMAL RoPE `1.2e-7`, NORM `0`, masked softmax `1.5e-8`, multidimensional F32 GET_ROWS `0`, and Q4_K GET_ROWS `0`. GET_ROWS writes packed rows, so a strided destination now falls back to the host. Masked softmax reciprocal refinement no longer overwrites `max_bias`. PTX was assembled with `ptxas -arch=sm_11` and was not loaded on the GPU. Fleet `SM11_GPU_OPS` stays `SSM_CONV`. Angel `:18200` stayed on PID 65469.
- **2026-12-25 REPEAT, TOP_K, cast, CONCAT, PAD:** Host fallback now matches CPU `REPEAT` byte strides, including a strided source view, and `TOP_K` row strides plus the `k > 1` swap of the first two indices. Contiguous and strided host checks matched CPU with 0 mismatches. `CONCAT` dims 0/1/2, zero pad, and circular pad also matched. Type-changing `CPY` (`I32`→`F32` on a strided view, `F32`→`I32`, `F32`→`F16`, `F16`→`F32`) and strided `TANH` matched. `CONCAT` and `PAD` PTX still write packed rows, so a strided destination falls back to the host. `libggml-sm11.so` rebuilt. Resident servers were not restarted. PTX was not loaded on the GPU. Fleet `SM11_GPU_OPS` stays `SSM_CONV`.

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
- **ADD / MUL / SUB** — the same-shape kernels still use a flat repeat, and the broadcast kernels index each dimension separately. The LFM3 gate shape is the broadcast case.
- **GET_ROWS** — multidimensional gathers were wrong before; keep the slice-offset path under test

Rule: an op may join `SM11_GPU_OPS` only if isolated enablement matches CPU text **and** does not drop coding median. Speed without that gate is not a win. After that gate, a CPU-offload win counts even when tok/s is flat.

#### progress:

- **2026-12-25:** Host checks now cover `REPEAT`, `TOP_K`, `CONCAT`, `PAD`, type-changing `CPY`, and strided `TANH` against the CPU path. Those host paths match CPU, including the DFlash2 `TOP_K` index swap. Isolated GPU enablement is still blocked while a CUDA process exit can panic the host. Fleet `SM11_GPU_OPS` stays `SSM_CONV`.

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

The 12.69 number is ctx 8192, no tools, no DFlash2. The live coder is CPU LFM3 plus DFlash2 at ctx 65536, `-ngl 0 -np 1 -t 4 -fa off`. After each repair, rerun:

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
