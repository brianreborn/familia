# Android/Termux worker models, memory, swap, and evidence

The live policy is `install/lib/model-tier.sh` (catalog: `install/lib/models.tsv`). This file is the evidence and the arithmetic, not a second copy of the picker. Hostname logic is `install/lib/host-name.sh`. The same scripts run on every phone (A57, Note 9, ...); only MemAvailable and the SoC change how many primaries stay resident.

## Memory policy (on-demand swap, not drop-tiers)

MiniCPM5-1B is the default text/coding model on every phone (`text_default=yes`). LFM3 text tends to loop, so any larger-RAM Termux host also defaults to MiniCPM5. LFM3 text, VL, and audio stay on disk and are swapped in for vision/audio requests or an explicit LFM3 ask.

Classes (`models.tsv` `class` column):

- **primary** — heavy work: MiniCPM5, LFM3 text, VL, audio. They share the swap pool and count toward `models-max`.
- **sidecar** — router, tuner, embedder, or classifier. Always resident on a separate small RAM budget, subtracted *before* the primary budget is computed. Never counted as primaries. Never evicted by a primary swap. A `sidecar-router` row is reserved (256 MiB) even though no weights ship on the phones yet.

Budgets (defaults):

- sidecar budget = max(`FW_SIDECAR_BUDGET_MIB` or 256, sum of sidecar `ram_est_mib`)
- headroom = `FW_STACK_HEADROOM_MIB` (default **512 MiB**)
- primary budget = MemAvailable − sidecar budget − headroom
- `models-max` = how many of (default text, VL, audio) fit in that budget. Default text is always started, even if slightly tight. LFM3 text is not preloaded.

Swap reuses familia's existing design, not a new one: llama.cpp router `--models-max` LRU eviction + `POST /models/load` (`scripts/proto_chat.sh`, DESIGN.md `MODELS_MAX`, `docs/research/small-models-research.md`). Graph `selection: default|fallback`. Because VL/audio need `--mmproj`, the worker applies the same LRU rules across separate loopback llama-server processes (`ensure-role.sh`). Escalation swap-in/swap-back is #39 (a session stuck on the heavier model) and is a different path — not replaced here.

A 7.4 GiB phone with 5120 MiB reserved in the graph leaves roughly 2.3 GiB. The three companions usually will not all stay resident; MiniCPM5 stays up and VL/audio swap in. A phone with more MemAvailable gets a higher `models-max` from the same scripts. Runtime RAM below is **estimated**, not measured on the phones.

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

Values follow the LFM3 model cards (see `docs/swarm-llm-sampling.md` where present) and are written into the serve scripts by `sampler_flags`. `-` means the flag is omitted. DRY stays off (`dry_multiplier` 0). K/V cache is `f16` (`-ctk/-ctv f16`); never q4_0.

| key | flags | notes |
|---|---|---|
| lfm3 | `--jinja --temp 0.1 --top-k 50 --top-p 1.0 --min-p 0.0 --repeat-penalty 1.1 --repeat-last-n 64 --reasoning on --no-reasoning-preserve -ctk f16 -ctv f16` | Vendor recipe. Thinking on for agent turns. **No `--reasoning-budget 0`.** |
| lfm3vl | same sampler, `--reasoning off`, ctx 4096 | Thinking off is supported on VL. |
| lfm3audio | `--temp 0.0 --top-k 128 --repeat-penalty 1.1 --repeat-last-n 64 --reasoning off -ctk f16 -ctv f16` | Card greedy values (registry, Nov 29 checkout). |
| minicpm5, lfm25 | `-ctk f16 -ctv f16` only | **Sampler and thinking unresearched**; no card defaults recorded. Not invented here. |

`write_serve` must not append `--reasoning-budget 0`. Server-side values win: `scripts/swarm/swarm-pull` `model_http()` no longer sends a temperature or forces `enable_thinking`.

Pins (official or already-used HF revisions, sha256 = LFS oid):

- MiniCPM5-1B-Q4_K_M: `openbmb/MiniCPM5-1B-GGUF` @ `195bf3e132f23992a3966fa716c4937f17f5d860`, sha256 `81b64d05a23b17b34c475f42b3e72fbde62d4b92cc34541f7a8031d0752deafa`, Apache-2.0. GGUF `general.architecture=llama`.
- LFM3-1.7B: `AtomicChat/LFM3-1.7B-Uncensored-GGUF` @ `8851ef23eecf16f8d1bae46408cccd4249284bad` (already in main).
- LFM3-VL-2B + mmproj: `LiquidAI/LFM3-VL-2B-GGUF` @ `017b19da2dcffadb41d67745941f3d785f0d162f` (main #851).
- LFM3-Audio-2B + mmproj: `LiquidAI/LFM3-Audio-2B-GGUF` @ `642697a5597a675cb819ed236ac415c1e60a4f6f` (main #851). Audio, not Omni: VL already covers vision; Omni would duplicate it. Omni remains documented in main's graph.yaml.

## Runtime support (Termux llama-cpp)

Graph runtime `termux-llama-cpp-1.1.1` lists `supported_archs: [llama, qwen2, lfm3]`. MiniCPM5-1B is architecture `llama` (read from the GGUF header). LFM3 / VL / Audio are `lfm3`. The Termux `llama-cpp` package the setup installs already covers this stack. **No source build or forced upgrade is required.** If a server log says `unknown model architecture`, `pkg upgrade llama-cpp` is the first step (the MiniCPM5 *MoE* arch `minicpm5_moe` is a different model and is not used here).

## Evidence (do not over-claim)

MiniCPM5-1B was benchmarked once with llama-bench (Q4_K_M, pp128/tg32, 2 repetitions, nice 5) on a desktop-class x86_64 CPU, 2026-11-22. Flash-attn on won both prompt processing and generation; 4 threads were best for prompt and 3 for generation. **It was not measured on any phone. No coder evaluation exists for MiniCPM5 or for LFM3 on the phones; do not claim coder quality.** MiniCPM5 is the default because LFM3 tends to loop, not because it was scored as a better coder.

LFM3-1.7B on an x86_64 CPU (8 threads, build b11944): pp512 184, tg128 22 t/s (#183).

From #851, unchanged here:

- LFM3-VL: "Tested b11944: image prompt answered."
- LFM3-Audio: "PARTIAL TESTED: loads, audio reply untested."
- LFM3-Omni: "PARTIAL TESTED: image OK, audio reply untested." (not the default audio server)

The audio server is swapped in (or preloaded when the primary budget allows) so it can be used; this adds no evidence that an audio reply works.

Ports are loopback only and the same on every phone (see `install/lib/model-tier.sh`; override with `FW_PORT`, `FW_VISION_PORT`, `FW_AUDIO_PORT`). Reserved ports are not taken, and an already-bound port is never killed.
