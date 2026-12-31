# HVVRAM device pager (ggml-sm11 + nvso)

**Policy:** On FreeBSD, weight tiles bound for the G84 arena are **pinned and accounted through `nvso(4)`** (`NVSO_TILE_PIN` / `UNPIN` / `STATS`, plus map/export/post). The OS pager owns mmap, page cache, and swap. CUDA `cuMemcpyHtoD` still moves bytes. Peer DMA is later.

This is **not** the proprietary NVIDIA kernel module. HVVRAM lives in the in-tree research module `gpu-legacy/nvso/` → `/dev/nvso0` (ABI 2).

### Hybrid architecture (angel)

Angel is **FreeBSD-first** for the kernel and operators (`nvso.ko`, mmap pager, serve scripts), but **CUDA userland is Linux/glibc**: NVIDIA’s `libcuda.so` and GGML SM11’s driver-API `dlopen` path run inside **`nv-sglrun`**, with **`libc6-shim`** when glibc symbols are required. Do not call `cuInit` from a plain FreeBSD-linked binary; use `nv_sglrun` from `gpu-legacy/scripts/nv-sglrun-env.sh` (or `scripts/serve.sh`, which sets `FAMILIA_LLAMA_WRAPPER=nv-sglrun`). **Do not** export `LIBC6_SHIM` via host `LD_PRELOAD` — the shim is Linux ELF and loads inside the executor only. Host compat copies live under `/compat/linux/…`; inside the executor, `SM11_LIBCUDA=/usr/lib/libcuda.so.1` is usual.

## Architecture (aligned with [HVVRAM-ARCHITECTURE.md](./HVVRAM-ARCHITECTURE.md))

```mermaid
flowchart TB
  subgraph stage0 [Stage 0 — host]
    GGUF[mmap GGUF on /hvvram]
    LAYER[swap + spill — LAYER.md]
  end
  subgraph stage1 [Stage 1 — nvso soft kmod]
    MAP[nvso_map NVSO_MAP_NVM]
    EXP[nvssd_queue_export geom]
    POST[nvgpu_dma_post descriptors]
  end
  subgraph sm11 [SM11 userspace]
    PAGER[sm11_hvvram stats + prefetch]
    NVCLI[nvso_client.c ioctl path]
    CUDA[cuMemcpyHtoD bounce until PEER DMA]
    PTX[k_q4 / k_matvec on arena]
  end
  GGUF --> MAP
  MAP --> POST
  PAGER --> NVCLI
  NVCLI --> POST
  NVCLI --> CUDA
  CUDA --> PTX
  POST -.->|Stage 3: hardware PEER| PTX
```

| Layer | Role today | Code |
|-------|------------|------|
| Host weights | mmap / page cache | graph `load_mode`, LAYER |
| **nvso** | Domain + NVM map + **DMA post bookkeeping** | `gpu-legacy/nvso/sys/*.c` |
| **nvso_client** | SM11 opens `/dev/nvso0`, posts per-tile H2D descs | `gpu-legacy/nvso_client.c` |
| **sm11_shim** | GPU arena + PTX; calls nvso then CUDA copy on soft path | `wmatvec_staged` |
| Future Stage 3 | Kernel/FW services `NVGPU_DMA_PEER` without host bounce | FIRMWARE-PLAN, DESCRIPTOR-FORMAT |

Reference simulator (no kmod): `gpu-legacy/nvso/tools/nvso_stage2_sim.c` implements map + post semantics against an in-memory LBA store.

## Mapping (hybrid)

An SM11 buffer is not required to be one full `cuMemAlloc`. Mapping is a strategy, not a single hard rule. `SM11_HVVVRAM_MAP` selects the strategy:

| Mode | Rule |
|------|------|
| `hybrid` (default) | Mix mappings. A size-only buffer is device-mapped when it fits free VRAM after `SM11_VRAM_RESERVE_MIB` (default 16); otherwise it is host-backed. `alloc_buffer_n` may split one weight set into a device buffer plus a host-backed HVVRAM buffer. |
| `device` | Every SM11 buffer is a full VRAM mapping, and alloc fails if that mapping does not fit. |
| `host` | Host-back SM11 buffers and stage touched spans. |

Hybrid packing for `alloc_buffer_n`:

1. If the whole tensor set fits the device budget, every tensor may stay on device, including tall row tables.
2. If the set does not fit, tall tables (`ne[1] >= 32768`, at least 1 MiB) go host first. `GET_ROWS` then touches only selected rows, so unused rows stay off the GPU. DFlash2 selector tables are this shape.
3. Remaining tensors pack onto device until the budget is used; overflow host-backs.
4. A device-group `cuMemAlloc` miss falls back to host-backed HVVRAM for that group.

ggml still gives each buffer one base pointer, so mixed placement uses a multi-buffer. The SM11 buffer type stays a device buft; host-backed status is per buffer. Whole-tensor GPU upload is used only when that span fits free VRAM. Larger host tensors stay on the row or tile path.

Host-backed storage is an anonymous `mmap`. Load writes only the tensor bytes that exist. GPU residency is a cache of **touched** spans (`SM11_HVVVRAM_CACHE_MIB`, default 64): a `GET_ROWS` row, a `MUL_MAT` weight that fits, or another op's tensor. Unused pages and rows stay unmapped on the GPU. If a touched span does not fit the cache, that op stages through the arena.

`get_max_size` is `SIZE_MAX` while HVVRAM is enabled, so a 262 MiB draft allocation is not rejected for exceeding 255 MiB VRAM.

DEBUG builds (`NDEBUG` unset) account guard pages and one guard row after each tensor. Those guards are never allocated as usable storage: host mappings `mprotect` them `PROT_NONE`, and device packing counts them against the VRAM budget without `cuMemAlloc`. An overrun then faults or fails a range check instead of silently landing in the next tensor. Release builds omit the guards.

## Mechanism (per touched tile)

1. **Weights stay host- or NVM-mapped** when the buffer is HVVRAM-backed (Stage 0; see [LAYER.md](./LAYER.md)). Device-mapped tensors keep their VRAM pointers.
2. **`nvso_client`** ensures domain + queue export + NVM map (`SM11_NVSO=1` default on FreeBSD).
3. Each staged tile: **`NVSO_TILE_PIN`** wires the host pages, then **`NVGPU_DMA_POST`** records the H2D descriptor.
4. **Soft kmod today:** pin keeps pages resident; DMA post sets `NVSO_POST_SOFT`; **physical copy** is CUDA H2D. Then **`NVSO_TILE_UNPIN`**.
5. PTX runs on the resident span or the GPU arena (`SM11_ARENA_MIB`, default 192; fleet launcher sets 32). Host-backed `MUL_MAT`, `GET_ROWS`, and the other DFlash2 ops stage only the bytes they touch.
6. **Stream-ahead.** G84 cannot hold LFM3 weights in ~255 MiB. The resident cache keeps spans that fit and are reused. The next host MUL_MAT weight is predicted from graph order and the locked decode sequence, then copied into a one-weight ahead slot (`SM11_STREAM_AHEAD_MIB`, default 16) before that MUL_MAT runs. `SM11_PAGER_PREFETCH` only `__builtin_prefetch`es the next host tile of the same op. Copies remain synchronous `cuMemcpyHtoD`. Disable the predictor with `SM11_STREAM_AHEAD=0`. Stream-ahead stays idle while MUL_MAT remains on the CPU. The installed `libcuda.so.340.108` exports `cuMemcpyHtoDAsync_v2`, and SM11 does not bind it. Driver `cuMemcpyHtoDAsync` needs page-locked host memory. Earlier G84 probes returned CUDA 999 from `cuMemAllocHost` and `cuMemHostRegister`, so an async copy is not a live path until pinned staging works.

Read-only decompile of that driver, with no CUDA process started: `cuMemAllocHost_v2`, `cuMemHostRegister_v2`, and `cuMemcpyHtoDAsync_v2` initialize the result to 999. The host-alloc gate returns 3, 4, `0x320`, or `0xc9`, not 999. The allocation worker returns 1 on a bad descriptor and 2 when its `malloc` fails. One mapping branch builds `/cuda.shm.%x.%llx` with `shm_open`, `ftruncate`, and `mmap`; a failure there is returned as `0xcd`. That branch runs when bit 0 of the driver global at `+0x7a0` is set, and that bit was not read from a live process. The async fallback looks up both pointers in the driver allocation table and returns 1 when a lookup fails. These returns do not explain the earlier 999 probes.

## Two arenas

The virtual arena is the predicted host working set. It may be larger than the 255 MiB framebuffer. mmap, the predictor, and nvso `NVSO_TILE_PIN` decide which spans stay wired. The pin lasts until the CUDA copy finishes. ABI 2 does not DMA those bytes to the GPU.

The GPU arena is the streaming window. Predicted tiles land there, kernels consume them, and the window is reused. The window has to hold the next predicted tiles. Size it from free VRAM after the display allocation, the 8 MiB SM11 scratch, the 16 MiB reserve, the resident cache, the ahead slot, and other live buffers. Do not allocate the 192 MiB library default when `cuMemGetInfo` shows that much is not free. An explicit `SM11_ARENA_MIB` still wins. `SM11_ARENA_FROM_FREE` stays off until a paired measurement accepts it. When it is on and `SM11_ARENA_MIB` is unset, `nv-sglrun-env.sh` leaves the arena size unset and the pager takes the window from free VRAM. Fleet `SM11_ARENA_MIB=32` remains the launcher default until then.

The predictor names upcoming host immutable weights, up to `SM11_PREDICT_SPANS` (default 4). `SM11_PREDICT_PIN` defaults off. When it is on, those spans are WILLNEED-advised and nvso-pinned until the window moves past them. A covering hold is reused by `stage_block` instead of a second pin. Spans larger than 64 MiB are skipped. The live GPU predictor still stages one MUL_MAT weight into the ahead slot.

## Result-preserving reorder

`ggml_build_forward_expand` records nodes in build order. The backend scheduler and SM11 execute that order, and stream-ahead predicts from it. A reorder may change locality and the predicted stream only when tensor values stay the same and the new order repeats on every decode token. The gate is byte-identical greedy text, Harness 5/6, and unchanged `matrix-bullets` near-tie logits. `SM11_REORDER` stays off until that gate passes. When it is on, SM11 bubbles independent `MUL_MAT` and `GET_ROWS` nodes left and leaves norms, RoPE, residual adds, state writes, views, and in-place readers in place. After compute, including a failed graph, SM11 restores the caller node order and writes only the saved node count.

Safe LFM3 groups: FFN `up` with `gate`; attention QKV with `wqkv_gate`, which reads only `cur_in`; shortconv `c` and the recurrent-state read, which join later; repeated uses of the same mmap weight when no intervening consumer depends on the unrelated op. Norms, RoPE inputs, residual adds, recurrent and KV state order, views, and in-place readers keep their current order.

## nvso reload

The loaded module is the Dec 24 domain-close build. It releases owned domains when the creating fd closes. New SM11 probes may use nvso. CUDA process exit remains unsafe until the NVIDIA 340 close path is fixed, so do not start a CUDA process that exits.

Pager counters (stderr on `SM11_PAGER_STATS=1` or `GGML_SM11_PAGER_STATS=1`):

| Field | Meaning |
|-------|---------|
| `blocks_staged` | Tiles staged to GPU arena |
| `bytes_staged` | Bytes copied (CUDA path) |
| `prefetch_hits` | Software prefetch hits |
| `resident_hits` | Touched spans already in the GPU cache |
| `cache_used` | Bytes currently held for touched spans |
| `stall_ms` | Host/SSD wait before copy |
| `ahead_ops` | Predicted weights copied into the ahead slot |
| `ahead_hits` | MUL_MAT used the ahead slot because the resident cache missed |
| `predict_holds` | Host spans pinned by the predict window |
| `predict_reuses` | `stage_block` copies that reused a covering predict hold |

Kernel soft summaries: `nvso` softc `dma_sum` after each post (see `nvso_gpu.c`).

## Environment

| Variable | Default | Role |
|----------|---------|------|
| `SM11_NVSO` | `1` on FreeBSD, else `0` | Use `/dev/nvso0` ioctl path for tiles |
| `NVSO_DEVICE` | `/dev/nvso0` | nvso control device |
| `NVSO_LBA_COUNT` | large | Exported queue window (bytes/512 LBA geometry) |
| `SM11_HVVVRAM` | `1` | Hybrid HVVRAM mapping and staged ops when a span is not device-resident |
| `SM11_HVVVRAM_MAP` | `hybrid` | `hybrid`, `device`, or `host` |
| `SM11_HVVVRAM_CACHE_MIB` | `64` | GPU cache of touched host spans |
| `SM11_STREAM_AHEAD` | on | Predict and stage the next host MUL_MAT weight. `0` disables. |
| `SM11_STREAM_AHEAD_MIB` | `16` | One-weight ahead slot. `0` leaves host `WILLNEED` only. Fleet arena is 32 MiB so this slot plus the 64 MiB cache still fit G84. |
| `SM11_VRAM_RESERVE_MIB` | `16` | Free VRAM kept for compute when deciding a device mapping |
| `SM11_ARENA_MIB` | `192` | GPU arena size. `nv-sglrun-env.sh` defaults fleet G84 to **32**. An explicit value wins over the free-VRAM sizer. |
| `SM11_ARENA_FROM_FREE` | `0` | When `1` and `SM11_ARENA_MIB` is unset, size the GPU window from free VRAM. `0`, `false`, `no`, and `off` keep it off. Stays off until measured. |
| `SM11_PREDICT_PIN` | `0` | When `1`, WILLNEED and nvso-pin upcoming host immutable weights. `off` keeps it off. |
| `SM11_PREDICT_SPANS` | `4` | Maximum predicted host spans held at once. |
| `SM11_REORDER` | `0` | Result-preserving left bubble of independent MUL_MAT and GET_ROWS. Stays off until the SM11-R086 gate. |
| `SM11_PAGER_PREFETCH` | `1` | `__builtin_prefetch` on next host tile of the same op |
| `SM11_PAGER_TIMING_PAD` | `0` | Research timing pad |
| `SM11_PAGER_STATS` | `0` | Userspace pager stats at exit |

**Operator:** the Dec 24 domain-close module is loaded. `nvsoctl` soft round-trip (no `-n`) is available before `ngl>0` serve. Do not start a CUDA process that exits until the NVIDIA 340 close path is fixed.

**FreeBSD launcher:** `nv-sglrun` + optional `LIBC6_SHIM` — see `scripts/serve.sh`.

## Validation checklist (design vs tree)

| Claim | Status |
|-------|--------|
| HVVRAM device spine is nvso ioctls | **Yes** — ABI 2 in `include/nvso.h` |
| SM11 pager uses nvso for tiles | **Yes** — pin + post + CUDA H2D; nvso does not move GPU bytes |
| nvso performs real GPU↔SSD DMA | **No** — Stage 1 soft only; `NVSO_POST_SOFT` |
| Stage 0 mmap works without nvso | **Yes** — LAYER / named large model |
| Live angel `kldload` recorded in repo | **No** — build note `c3d9834`; host round-trip still operator-verified |
| Graph stream-ahead of the next MUL_MAT weight | **Scored 2026-12-24 (`dfeb10d`)** — unprofiled 768 **13.98** vs CPU **15.07** tok/s (5/6); greedy text ≠ CPU (SM11-R020); `SM11_GPU_MULMAT=1` run **`ahead_ops=0`** — see SM11-TUNING.md |

## Latency variation, emergent behavior, and timing side-channels

(Unchanged — see prior revision.) Pager + mmap + future PEER DMA introduce variable latency; treat stall histograms as sensitive on shared hosts. See [SPARSE-GATHER.md](./SPARSE-GATHER.md), [BENCH.md](./BENCH.md).

## Related

- [HVVRAM-ARCHITECTURE.md](./HVVRAM-ARCHITECTURE.md) — stages 0–4
- [G84-BRIDGE.md](./G84-BRIDGE.md) — nvso ↔ sm11_shim
- [GGML_SM11_REQUIREMENTS.md](../perf/GGML_SM11_REQUIREMENTS.md) — official SM11/HVVRAM contract
- [SM11-TUNING.md](../perf/SM11-TUNING.md) — measurements
- `gpu-legacy/nvso/README.md` — build, smoke, evidence split