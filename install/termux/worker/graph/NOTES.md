# Android/Termux worker models, memory, swap, and evidence

The live policy is `install/lib/model-tier.sh` (catalog: `install/lib/models.tsv`). This file is the evidence and the arithmetic, not a second copy of the picker. Hostname logic is `install/lib/host-name.sh`. The same scripts run on the A57s and the Note9; only MemAvailable and the SoC change how many primaries stay resident.

## Memory policy (on-demand swap, not drop-tiers)

MiniCPM5-1B is the default text/coding model on every phone (`text_default=yes`). LFM3 text tends to loop, so the Note9 (and any larger-RAM Termux host) also defaults to MiniCPM5. LFM3 text, VL, and audio stay on disk and are swapped in for vision/audio requests or an explicit LFM3 ask.

Classes (`models.tsv` `class` column):

- **primary** — heavy work: MiniCPM5, LFM3 text, VL, audio. They share the swap pool and count toward `models-max`.
- **sidecar** — router, tuner, embedder, or classifier. Always resident on a separate small RAM budget, subtracted *before* the primary budget is computed. Never counted as primaries. Never evicted by a primary swap. A `sidecar-router` row is reserved (256 MiB) even though no weights ship on the phones yet.

Budgets (defaults):

- sidecar budget = max(`FW_SIDECAR_BUDGET_MIB` or 256, sum of sidecar `ram_est_mib`)
- headroom = `FW_STACK_HEADROOM_MIB` (default **512 MiB**)
- primary budget = MemAvailable − sidecar budget − headroom
- `models-max` = how many of (default text, VL, audio) fit in that budget. Default text is always started, even if slightly tight. LFM3 text is not preloaded.

Swap reuses familia's existing design, not a new one: llama.cpp router `--models-max` LRU eviction + `POST /models/load` (`scripts/proto_chat.sh`, DESIGN.md `MODELS_MAX`, `docs/research/small-models-research.md`). Graph `selection: default|fallback`. Because VL/audio need `--mmproj`, the worker applies the same LRU rules across separate loopback llama-server processes (`ensure-role.sh`). Escalation swap-in/swap-back is #39 (a session stuck on the heavier model) and is a different path — not replaced here.

These A57s have about 7430 MiB RAM with 5120 MiB reserved in the graph, leaving roughly 2.3 GiB. The three companions usually will not all stay resident; MiniCPM5 stays up and VL/audio swap in. The Note9 has more RAM (6 GiB class, Snapdragon 845; see `docs/hardware/note9-profile.md`) so `models-max` can be higher on the same scripts. Runtime RAM below is **estimated**, not measured on the phones.

## RAM per model

Disk sizes are exact (Hugging Face LFS). Runtime RAM is **estimated**, not measured on the phones.

| key | class | files | disk | ctx | runtime estimate | how the estimate was made |
|---|---|---|---|---|---|---|
| minicpm5 | primary | MiniCPM5-1B-Q4_K_M.gguf | 656 MiB (688065920 B) | 16384 | **1168 MiB** | weights 656 + KV 384 (computed from the GGUF: 24 layers, 2 KV heads, 128 dim, f16) + 128 server |
| lfm3 | primary | LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf | 1080 MiB (1132208000 B) | 16384 | **1847 MiB** | weights 1079 + KV 640 (estimate, not measured) + 128 server |
| lfm3vl | primary | LFM3-VL-2B-Q4_K_M.gguf + mmproj Q8_0 | 1242 MiB (1099627808 + 203031872 B) | 4096 | **1882 MiB** | weights+mmproj 1242 + KV 512 (scaled from 256 at 2048 when ctx went to 4096; unmeasured) + 128 server |
| lfm3audio | primary | LFM3-Audio-2B-Q4_K_M.gguf + mmproj Q8_0 | 1370 MiB (1099626016 + 337862080 B) | 2048 | **1754 MiB** | weights+mmproj 1370 + KV 256 (estimate at 2048) + 128 server |
| lfm25 | primary | LFM2.5-1.2B-Instruct-Q4_K_M.gguf | 697 MiB | 16384 | 900 MiB (rough) | optional text only (`--model lfm25`); not in the auto stack |
| sidecar-router | sidecar | — (reserved) | 0 | — | **256 MiB reserved** | no weights on the phones yet; still subtracts from MemAvailable before the primary budget |

## Sampler and thinking (server-side must win)

Values are from `/workspace/reviews/lfm3-loops-20261207.md` and are written into the serve scripts by `sampler_flags`. `-` means the flag is omitted. DRY stays off (`dry_multiplier` 0). K/V cache is `f16` (`-ctk/-ctv f16`); never q4_0.

| key | flags | notes |
|---|---|---|
| lfm3 | `--jinja --temp 0.1 --top-k 50 --top-p 1.0 --min-p 0.0 --repeat-penalty 1.1 --repeat-last-n 64 --reasoning on --no-reasoning-preserve -ctk f16 -ctv f16` | Vendor recipe. Thinking on for agent turns. **No `--reasoning-budget 0`.** |
| lfm3vl | same sampler, `--reasoning off`, ctx 4096 | Thinking off is supported on VL. |
| lfm3audio | `--temp 0.0 --top-k 128 --repeat-penalty 1.1 --repeat-last-n 64 --reasoning off -ctk f16 -ctv f16` | Card greedy values (registry, Nov 29 checkout). |
| minicpm5 | `--jinja -ctk f16 -ctv f16` | Sampler and thinking unresearched. `--jinja` is set because the MiniCPM5 chat template is what formats tool calls. |
| lfm25 | `-ctk f16 -ctv f16` only | Sampler, thinking, and jinja unresearched. Not invented here. Not a default serve script. |

## Device tiers (install/lib/model-profiles.tsv, 2026-12-08)

`device_tier` reads MemTotal: small under 4096 MiB, medium under 6656 MiB (Note9 class), large above (A57 class). `FW_DEVICE_TIER` overrides; setup.sh saves it. The tier's profile sets `-c -b -ub -t` and replaces the catalog `--reasoning` value. The catalog rows above stay as they are, for agent turns started outside the worker.

| tier | key | ctx | batch/ubatch | threads | think | need MiB |
|---|---|---|---|---|---|---|
| small | minicpm5 (default text) | 16384 | 256/128 | 2 | off | 1297 |
| small | lfm3 (review, swap-in) | 16384 | 256/128 | 2 | off | 1528 |
| medium | lfm3 (default text) | 16384 | 512/256 | 2 | off | 1528 |
| medium | minicpm5 (triage) | 16384 | 512/256 | 2 | off | 1297 |
| medium | lfm3vl | 4096 | 512/256 | 2 | off | 1803 |
| large | lfm3 (default text) | 16384 | 512/256 | 3 | off | 1528 |
| large | minicpm5 (triage) | 16384 | 512/256 | 3 | off | 1297 |
| large | lfm3vl | 8192 | 512/512 | 3 | off | 1851 |

Thinking is off on the worker because both GGUF templates default to thinking and the swarm review, triage and chat probes passed with it off (galaxy2 LFM3, galaxy1 MiniCPM5). The off switch is `--reasoning off`. llama-server 1.1.1 on the phones has no `--reasoning-budget`. The default text key per tier is the promoted review model in `registry/promoted-models.yaml`.

Vision switch: `sh ensure-role.sh lfm3vl` runs `vision_switch_check` first. It stops the text primary and starts the vision server on the vision port, and refuses (exit 1, nothing stopped) when the tier has no vision profile, when vision plus the other kept primaries exceed MemTotal minus the tier reserve (A57 5120) minus the sidecar budget, or when MemAvailable plus the stopped text is under `FW_VISION_MIN_AVAIL_MIB` (1024). `sh ensure-role.sh lfm3` switches back. The graph's opt-in lfm3-vision-chat nodes (ctx 128000) would need about 3255 MiB and do not fit an A57 budget of 2055.

`write_serve` must not append `--reasoning-budget 0`. Server-side values must win. `scripts/swarm/swarm-pull` `model_http()` does not send a sampler override, `tools`, or `tool_choice`. A bare completion therefore never asks for a tool call. Llama Chat sends server tools only after the process is started with a tools grant (that is what enables agent mode).

Text, vision, and audio keys get the full server tool set from `launch_flags` (including shell and write), baked into each serve script. Swapping LFM3 text in starts its own script and keeps the grant. Audio also passes `--no-jinja`. Enable MCP is on via `llama-chat.json`. The worker does not read `FAMILIA_NODE_TYPE`. `familia-start` grants the same full set on loopback when that variable is unset. decision, embed, and guardian types stay without the grant.


Pins (official or already-used HF revisions, sha256 = LFS oid):

- MiniCPM5-1B-Q4_K_M: `openbmb/MiniCPM5-1B-GGUF` @ `195bf3e132f23992a3966fa716c4937f17f5d860`, sha256 `81b64d05a23b17b34c475f42b3e72fbde62d4b92cc34541f7a8031d0752deafa`, Apache-2.0. GGUF `general.architecture=llama`.
- LFM3-1.7B: `AtomicChat/LFM3-1.7B-Uncensored-GGUF` @ `8851ef23eecf16f8d1bae46408cccd4249284bad` (already in main).
- LFM3-VL-2B + mmproj: `LiquidAI/LFM3-VL-2B-GGUF` @ `017b19da2dcffadb41d67745941f3d785f0d162f` (main #851).
- LFM3-Audio-2B + mmproj: `LiquidAI/LFM3-Audio-2B-GGUF` @ `642697a5597a675cb819ed236ac415c1e60a4f6f` (main #851). Audio, not Omni: VL already covers vision; Omni would duplicate it. Omni remains documented in main's graph.yaml.

## Runtime support (Termux llama-cpp)

Graph runtime `termux-llama-cpp-1.1.1` lists `supported_archs: [llama, qwen2, lfm3]`. MiniCPM5-1B is architecture `llama` (read from the GGUF header). LFM3 / VL / Audio are `lfm3`. The Termux `llama-cpp` package the setup installs already covers this stack. **No source build or forced upgrade is required.** If a server log says `unknown model architecture`, `pkg upgrade llama-cpp` is the first step (the MiniCPM5 *MoE* arch `minicpm5_moe` is a different model and is not used here).

## Evidence (do not over-claim)

MiniCPM5-1B speed, angel only, 2026-11-22 7:14 PM PT (`/workspace/reviews/angel-selfperf/LOG.md`): llama-bench MiniCPM5-1B Q4_K_M, pp128/tg32, r=2, nice 5:

| t | fa | pp128 t/s | tg32 t/s |
|---|----|-----------|----------|
| 3 | 0 | 84.19±4.52 | 24.91±0.79 |
| 4 | 0 | 92.68±7.08 | 19.84±3.30 |
| 3 | 1 | 94.87±3.86 | 28.06±0.71 |
| 4 | 1 | 108.47±2.16 | 23.68±2.13 |

Finding on angel: flash-attn on wins both pp and tg; 4 threads best for prompt, 3 best for generation (candidate flags `-fa on -t 3 -tb 4`). **Not measured on the A57 phones or the Note9. No coder evaluation exists for MiniCPM5 or for LFM3 on the phones; do not claim coder quality.** The MiniCPM5 default on larger phones is because LFM3 tends to loop, not because MiniCPM5 was scored as a better coder.

LFM3-1.7B on the box (existing graph note): llama-bench b11944 x86_64 CPU 8t, pp512 184, tg128 22 t/s (#183). Swarm first-pass PRs from the phones exist but the draft model was not recorded.

#851 / main graph notes, unchanged here:

- LFM3-VL: "Tested b11944: image prompt answered."
- LFM3-Audio: "PARTIAL TESTED: loads, audio reply untested."
- LFM3-Omni: "PARTIAL TESTED: image OK, audio reply untested." (not the default audio server)

The audio path is swapped in (or preloaded when the primary budget allows) so it can be used; this does not add new evidence that audio reply works.

Ports (loopback): text 18114 (swarm-pull); vision 18110 (galaxy1 / default) / 18112 (galaxy2), matching the #851 excerpt; audio 18116 (default) / 18118 (galaxy2). Reserved ports are not taken, and an already-bound port is not killed (Polyglos has no ports listed in familia).
