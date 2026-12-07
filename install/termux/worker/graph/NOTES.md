# Galaxy A57 worker models, memory tiers, and evidence

The live policy is `install/lib/model-tier.sh` (catalog: `install/lib/models.tsv`). This file is the evidence and the threshold arithmetic, not a second copy of the picker.

## Memory policy

Start the full stack only when MemAvailable fits the estimated runtime of every member plus headroom. Otherwise degrade in steps: drop audio, then vision. At the bottom run MiniCPM5-1B alone (preferred when memory is tight). Setup.sh and start.sh both re-read MemAvailable. If LFM3 text fails to load, start.sh falls back to MiniCPM5 and drops vision and audio.

Headroom is `FW_STACK_HEADROOM_MIB` (default **512 MiB**). Thresholds (estimated runtime + headroom):

| tier | servers | need (MiB) |
|---|---|---|
| full | LFM3 text + LFM3-VL + LFM3-Audio | 5738 |
| lfm3-vl | LFM3 text + LFM3-VL | 3984 |
| lfm3 | LFM3 text | 2359 |
| minicpm5 | MiniCPM5-1B text | 1680 |

These phones have about 7430 MiB RAM with 5120 MiB reserved in the graph, leaving roughly 2.3 GiB. The full stack will not usually fit; the picker will often land on MiniCPM5 or LFM3 text. It still starts the larger stack when MemAvailable allows.

## RAM per model

Disk sizes are exact (Hugging Face LFS). Runtime RAM is **estimated**, not measured on the phones.

| key | files | disk | ctx | runtime estimate | how the estimate was made |
|---|---|---|---|---|---|
| minicpm5 | MiniCPM5-1B-Q4_K_M.gguf | 656 MiB (688065920 B) | 16384 | **1168 MiB** | weights 656 + KV 384 (computed from the GGUF: 24 layers, 2 KV heads, 128 dim, f16) + 128 server |
| lfm3 | LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf | 1080 MiB (1132208000 B) | 16384 | **1847 MiB** | weights 1079 + KV 640 (estimate, not measured) + 128 server |
| lfm3vl | LFM3-VL-2B-Q4_K_M.gguf + mmproj Q8_0 | 1242 MiB (1099627808 + 203031872 B) | 2048 | **1625 MiB** | weights+mmproj 1242 + KV 256 (estimate at 2048) + 128 server |
| lfm3audio | LFM3-Audio-2B-Q4_K_M.gguf + mmproj Q8_0 | 1370 MiB (1099626016 + 337862080 B) | 2048 | **1754 MiB** | weights+mmproj 1370 + KV 256 (estimate at 2048) + 128 server |
| lfm25 | LFM2.5-1.2B-Instruct-Q4_K_M.gguf | 697 MiB | 16384 | 900 MiB (rough) | optional text only (`--model lfm25`); not in the auto stack |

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

Finding on angel: flash-attn on wins both pp and tg; 4 threads best for prompt, 3 best for generation (candidate flags `-fa on -t 3 -tb 4`). **Not measured on the A57 phones. No coder evaluation exists for MiniCPM5 or for LFM3 on the phones; do not claim coder quality.**

LFM3-1.7B on the box (existing graph note): llama-bench b11944 x86_64 CPU 8t, pp512 184, tg128 22 t/s (#183). Swarm first-pass PRs from the phones exist but the draft model was not recorded.

#851 / main graph notes, unchanged here:

- LFM3-VL: "Tested b11944: image prompt answered."
- LFM3-Audio: "PARTIAL TESTED: loads, audio reply untested."
- LFM3-Omni: "PARTIAL TESTED: image OK, audio reply untested." (not the default audio server)

The audio path is started as a companion server when memory allows so it can be used; this does not add new evidence that audio reply works.

Ports (loopback): text 18114 (swarm-pull); vision 18110 (galaxy1) / 18112 (galaxy2), matching the #851 excerpt; audio 18116 (galaxy1) / 18118 (galaxy2).
