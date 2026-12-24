# Miryam coder perf — Race seatbelts (#83 / #82)

Partner: Platform `swarm/platform/vulkan-cuda-miryam` → `docs/platform/gpu-path-layout.md`
(on that branch; box mirror: `/workspace/reviews/gpu-path-layout-miryam.md` until it lands on main).

Race owns spawn races on `swarm/race/miryam-perf`. Platform owns discover order, RPATH /
`LD_LIBRARY_PATH` / ICD, Termux `PREFIX`, and `refuse_soname_skew`. **Win** empty-env /
`serve.ps1` is out of this cut. Live llama restarts only with `DETACH_MODE=screen-attached`.

## #83 — Vulkan build + `-ngl 0` tanks TTFT (~4.7×)

Measured 2026-10-19 (`docs/perf/2026-10-19-tuning-2.md`): Vulkan prebuilt with `-ngl 0`
still op-offloads to HD 620; TTFT 7.29 s vs 1.56 s on a native CPU build.

**Policy (per child process, never login-shell):**

1. Prefer a **CPU pack** `runtimes.*.bin` when `offload.ngl == 0` or `backend: cpu`
   (`scripts/miryam_perf_seatbelts.prefer_cpu_runtime_bin`, wired from
   `validate_graph.server_args`).
2. If only a Vulkan pack is available: keep empty `GGML_VK_VISIBLE_DEVICES` via
   `server_env` / `serve.sh` (L-vkshm) **and** pass `--no-op-offload`.
3. Do **not** unset `VK_ICD_FILENAMES` or wipe Mesa ICD in the user profile — same host
   may run decision `ngl: 99` beside coder `ngl: 0`.

`serve.sh` also adds `--no-op-offload` on the Vulkan→CPU failure retry and when `-ngl 0`
args still point at a `*vulkan*` binary.

## #82 — `ngram-simple` can make generation ~6.8× slower

On mixed / non-repetitive turns, rejected drafts on Qwen3.5 recurrent layers cost rollbacks.
The earlier 2.2× gain was full-file echo edits only.

**Policy:**

- `speculative.coder-ngram` is **`status: planned`** (opt-in). No silent default on mixed turns.
- When enabling, prefer **`spec_type: ngram-mod`** (graph default) over `ngram-simple`.
- `server_args` only emits `--spec-type …` when status ≠ `planned` (unchanged rule).

## GPU auto-selection (Vulkan throughput)

Graph nodes on **miryam** with `offload.ngl > 0` and `backend: vulkan` must launch a **Vulkan**
`llama-server`, not an x64 CPU prebuilt with accidental op-offload.

| Step | Behaviour |
|------|-----------|
| `server_args` | `prefer_vulkan_runtime_bin` scans native `build-linux-x86_64-vulkan-*` and prebuilt `*vulkan*` packs, keeps the highest-scoring binary that passes `vulkan_backend_present` (`libggml-vulkan` or `--list-devices`) |
| `ensure_gpu_ngl_argv` | Rewrites `-ngl 0` → `99` when the graph still requests GPU layers |
| `serve.sh` | Same Vulkan bin / `-ngl 99` fixups when `FAMILIA_MIRYAM_GPU` ≠ 0 |
| Strict mode | `FAMILIA_MIRYAM_GPU_STRICT=1` disables the Vulkan-failure → CPU retry (no silent `-ngl 0` fallback) |

Probe on miryam:

```sh
sh gpu-legacy/scripts/miryam-gpu-probe.sh
python3 scripts/validate_graph.py --host miryam --args coder 2>&1 | head -1
```

Build when probe lists nothing:

```sh
GPU=vulkan BUILD=1 sh code-bootstraps-llama.cpp/scripts/build-linux.sh
```

## Hooks

| Hook | Where |
|------|--------|
| `server_env` empty VK devices | `scripts/validate_graph.py` |
| CPU prefer + `--no-op-offload` | `scripts/miryam_perf_seatbelts.py` → `server_args` |
| Vulkan prefer + `-ngl` fixup | `prefer_vulkan_runtime_bin`, `ensure_gpu_ngl_argv` → `server_args` |
| `check_soname_skew` | Soft→hard Race refuse: Platform `refuse_soname_skew` `{ok:false}` hard-refuses; ImportError soft-skips. `start_graph` / `serve.sh` / `harness2` |
| `capture_spawn_fingerprint` + `assert_fingerprint_stable` | Race TOCTOU: capture after first refuse; re-stat `fingerprint(bin)` late before Popen/exec; compare `bin` + `libs[]` `ino`/`mtime_ns`/`size`/`dev` directly (no `fingerprints_equal`); refuse `soname_fingerprint_drift`. Platform SHA compose target: `e49bce1` |
| Thread budget | Keep `with-host-lock` / fleet admission; soft note if CPU node `-t` > 4 beside same-host active Vulkan peer (resident 4 / sprint 6) |

## Deferred

- Live miryam re-measure after merge (DETACH_MODE=screen-attached).
- angel / fam-gpu CUDA path (Platform + measured NVIDIA).
- Win CPU empty-env / PS 5.1.
- Live compose once Platform `refuse_soname_skew` (`e49bce1`) lands on main; Race already soft-imports.
