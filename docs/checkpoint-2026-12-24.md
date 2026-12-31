# Checkpoint — 2026-12-24

Resume note for the fleet LFM3 baseline. Written so a later session can continue if this one stops. Live measurements below were taken on 2026-12-24 around 08:42 UTC.

Working branch for the uncommitted tree plus this note: `wip/fleet-checkpoint-20261224`. GitHub issue: https://github.com/brianreborn/familia/issues/1028

## Operator requirements still in force

- The offered default on the smaller systems is **AtomicChat LFM3-1.7B Uncensored AD-Q4_K_M**. LFM2.5-350M and LFM2.5-1.2B are below the agentic floor, even when they are faster.
- Next fleet goal: full baseline LFM3 graph, with VL and Omni staged for specialized work, each host on a real accelerator.
- After that graph is up: finer speed tuning, and keep unifying the install scripts.
- Phone processes must not be OOM-killed. A 64k LFM3 context is not safe on these phones.
- Angel SM11 speed claims stay gated on byte-identical greedy text versus CPU (SM11-R020). Human eval can accept a qualitative answer. See `docs/perf/SM11-TUNING.md`.
- Benchmarks must account for a non-idle host while agents are running. Hybrid SM11 wins need matched host load.
- `SM11_GPU_OPS` fleet default stays `SSM_CONV`. Do not treat a leaked `SM11_GPU_MULMAT=1` or `SM11_STREAM_AHEAD=0` in an agent shell as the fleet default.
- MUL_MAT stays off the SM11 fleet default until it beats the angel CPU.

## What is live

### galaxy1 `192.168.4.40:8022` and galaxy2 `192.168.4.20:8022`

Both phones are Samsung SM-A576U, Vulkan `Samsung Xclipse 550`.

- Resident server: `LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf`, `-ngl 99`, `-c 32768`, `-np 1`, `-t 4`, `-fa on`, `--jinja`, loopback `:18114`.
- Health on `:18114` was `ok` on both phones.
- Graph router `:18080` was down on both phones. Chat `:18115` was down.
- DFlash2 weights are on disk. The live servers are not started with `--spec-type draft-dflash2`.
- VL and Omni GGUF plus mmproj are present under `~/.local/share/gguf/models-optional/lfm3-vl` and `lfm3-omni`.
- galaxy1 `MemAvailable` about 1070 MiB. galaxy2 `MemAvailable` about 1308 MiB.
- Both phones report `SwapTotal` 12582908 kB (12 GiB). Developer RAM Plus was described as 8 GiB; the kernel figure is 12 GiB.
- Measured decode on galaxy2 after the LFM3 switch: about 12.7 tok/s. galaxy1 answered `red blue green`.
- Earlier the same day, LFM2.5-350M on the same Vulkan path decoded near 45 tok/s and is retired as the default.
- At `-c 65536`, galaxy2 fell to about 704 MiB available and the server had 62 MiB in swap. At 32768 both servers stayed at `VmSwap` 0.
- `oom_score_adj` of the live servers is 0. Termux cannot lower it below 0. `adb devices` was empty, so phantom-process and battery exemption settings were not applied.
- Wake locks were acquired with `termux-wake-lock`.
- Phone `llama-server` is the native build 13574, commit `d715e10`. Termux needs `~/familia/vulkan` on `LD_LIBRARY_PATH`.
- galaxy2 API key file has a comment on line 1. Use the last non-comment line.
- rsync into Termux: `rsync -rlptD --no-perms`. Do not write phone logs to `/tmp`.
- Generated graphs still say `ctx: 65536`. A later `start.sh` will not match the live 32768 servers until the graph or `FAMILIA_PHONE_CTX` is aligned, and 65536 needs a fresh memory check.

### angel

- No `llama-server` was listening at checkpoint time. Ports 18210 and 18080 were down. Earlier notes that put the fleet coder on `:18200` were not true of this probe.
- Weights present: LFM3 Uncensored Q4_K_M, DFlash2, VL, Omni. LFM3-Audio is not staged.
- G84 useful-work result: display/VDPAU is the current useful GPU job. SmolLM2-135M Q4_0 was about 161 tok/s on CPU and about 1.7 tok/s on SM11. Models that fit the ~140 MiB free after CUDA init are slower on this GPU than on the i5.
- SM11 paired benches still lose to CPU when the host is not starved. See `docs/perf/SM11-TUNING.md`.
- Agent shell on angel leaks SM11 environment (`GGML_BACKEND_PATH`, `SM11_GPU_MULMAT`, and similar). CPU benches need a clean environment.
- `/usr/bin/awk` and `/bin/python3` are unreliable in the agent shell. Use `/home/green/.pyenv/versions/3.11.15/bin/python3.11`.

### miryam `192.168.4.29`

- Live coder is still CPU: `Qwen3.5-2B-Q4_K_M.gguf`, `-ngl 0`, port 9941, health `ok`. This is not the LFM3 graph default.
- `MemAvailable` about 2479 MiB while that coder and the Vulkan build were both running.
- Vulkan `llama-server` rebuild was in progress in `~/code-bootstraps-llama.cpp/build-linux-x86_64-vulkan-b12977`, about 65%, compiling `ggml-vulkan` shader sources. The previous attempt failed because `/home/green/opt/vulkan/include` had no `vk_video/` headers. Matching Vulkan-Headers v1.4.360 `vk_video` files were installed there. `glslc` is `/home/green/opt/glslc/usr/bin/glslc`. The build uses `JOBS=2` and `make`, because ninja is absent.
- After the binary exists: `llama-server --list-devices` must show the HD 620, then restart the coder with `ngl > 0`. `FAMILIA_MIRYAM_GPU_STRICT=1` refuses a silent CPU fallback.
- SSH to miryam timed out once during this checkpoint and succeeded on the next try.
- Cyber-Tiel on miryam was not started. Disk was about 19 GiB free earlier; recheck before downloading a ~14 GiB quant.

## Model choice

Default to offer: `AtomicChat/LFM3-1.7B-Uncensored-GGUF`, file `LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf`, sha256 `b22df65673b54ed326f18f74826d76f3b65dadc237ffd6306cd52be04544827d`, 1132208000 bytes, license LFM Open License v1.0.

Publisher card: harmful-prompt refusals 61.7% to 0%, MMLU unchanged at 41.0%, neutral delta KL 0.019.

Selector gaps, measured with `scripts/promoted_models.py`:

- Phone chat already selects `lfm3-17b-q4km`.
- Phone triage still selects `minicpm5-1b-q4km`. That model's own evidence says review failed.
- Laptop-small chat selects `qwen35-2b-q4km`, which is what miryam is serving.
- Laptop-small triage selects `qwen25-coder-05b-q8`, which failed review.

`install/lib/model-tier.sh` already returns `lfm3` as the text default on small, medium, and large tiers.

## Graph and install state

- `graph.yaml` and the generated host graphs already name LFM3 coder/chat plus VL and Omni nodes. Those nodes are not the live process set.
- Phone tier files already list stack `LFM3-coder,LFM3-chat,LFM3-DFlash2,LFM3-VL,LFM3-Omni` and `backend=vulkan`.
- Install unification already in the dirty tree, not yet on `main`: `install/bootstrap.sh`, `install/lib/preliminary-stock.sh`, and `install.sh` preflight moved to after checkout.
- `scripts/phone_ctx.py` defaults phone serve context to 65536. Live phones are on 32768 for swap safety.
- `config/host-overrides.yaml` is untracked and raises phone `parallel` to 2. Do not apply that on the phones until one resident server is stable. Two slots double KV pressure.
- `inference-optimisation-skill/` is a separate clone of `sybil-solutions/inference-optimisation-skill` at detached `fda968e`. It is not part of the familia commit.

## Resume order

1. Finish the miryam Vulkan build. Confirm `--list-devices` shows HD 620. Restart miryam on LFM3 Uncensored with `ngl > 0` if the graph coder is the intended default, or record why Qwen3.5-2B stays.
2. Bring the phone graph up without a second resident model: coder `:18114`, router `:18080`, VL and Omni on-demand. Keep context at 32768 until a measured 65536 load stays out of swap with at least about 1 GiB `MemAvailable`.
3. Add DFlash2 only after the single LFM3 server stays healthy. Draft stays on CPU (`draft_ngl 0`).
4. Stage the same LFM3 + VL + Omni set on angel and miryam. On angel, serve LFM3 on CPU until SM11 decode beats CPU on a matched-load paired bench.
5. Close the selector gap so triage on phones and small laptops cannot offer a model below LFM3 for agentic work.
6. Then tune threads, batch, ubatch, and context one lever at a time.
7. Keep install entry points on the shared bootstrap and preliminary-stock path.

## Do not commit

- `llama-server.core`
- `nail-qwen4-card-complete.*.session.txt`
- `*.orig` backups
- API key files

## Related issues

- #201 epic: entire LFM3 package out of the box
- #667 mini-sprint: default LFM3-family graph and contingency nodes
- #613 wire LFM3 Uncensored as miryam coder
- #203 small-device deployment
- #665 Angel G84 CUDA / SM11 runtime
- #847 official default model families
- #183 performance tests per host
- #307 miryam LFM3 thread endpoints
- #29 miryam memory-pressure hang
