# Android/Termux swarm worker (A57, Note9, same scripts)

Internet-only. The phone talks to GitHub and Hugging Face; llama servers stay on the phone (loopback). No LAN host is required. One tree covers every arm64 Termux phone; RAM and SoC decide how many primaries stay resident. There is no device-specific fork.

The bootstrap and the worker scripts live in the familia source tree (`install/termux/`, `install/lib/`). The picker (`install/lib/model-tier.sh`) and the hostname pin (`install/lib/host-name.sh`) are a single lib for Termux and, later, Linux installers.

One-liner (same command on every phone; `--name` is an optional override only):

    f=bootstrap.sh && curl -fsSLo "$f" https://raw.githubusercontent.com/brianreborn/familia/main/install/termux/bootstrap.sh && sh "./$f"

The name is reused from any earlier familia or worker pin (existing `galaxy1` / `galaxy2` pins stay). A fresh phone is `{model}-{suffix}` — model prefix (`note9`, `a57`, …) plus the first 6 hex chars of sha256 of a non-secret stable id (Android ID, else a first-run install token). Never the bare prefix, never a serial or IMEI. If a public `swarm/<name>/` branch already uses that name, the next free index (`-2`, `-3`, …) is pinned instead. Canonical path: `$XDG_STATE_HOME/familia/hostname` or `~/.local/state/familia/hostname`. The same `install/lib/host-name.sh` is what install/linux and install/unix will source.

Or unpack a tarball and run setup:

1. `tar -xzf ~/storage/downloads/a57-swarm-worker-20261207.tar.gz -C ~`   (run `termux-setup-storage` once if ~/storage is missing)
2. `sh ~/familia-worker/setup.sh`   (answers its real prompts; `--name` only to override)
3. `sh ~/familia-worker/doctor.sh`

After setup: `sh ~/familia-worker/start.sh` and `sh ~/familia-worker/stop.sh`. Swap a companion in with `sh ~/familia-worker/ensure-role.sh lfm3vl` (or `lfm3audio`, or `lfm3` for an explicit LFM3 text ask).

Notes
- Default text/coding model is LFM3 (`text_default=yes` in `install/lib/models.tsv`) on every phone tier, small included (Brian 2026-12-09). MiniCPM5-1B is an option (`setup.sh --model minicpm5`). LFM3 text, VL and audio stay on disk and swap in on demand (or stay resident when the primary budget allows). See `install/termux/worker/graph/NOTES.md`.
- Classes: `primary` (MiniCPM5, LFM3 text, VL, audio) share the swap pool and count toward models-max. `sidecar` (router, tuner, embedder, classifier) is always resident on a separate small RAM budget subtracted before the primary budget; it is never counted as a primary and is never evicted by a primary swap. A `sidecar-router` row is reserved even though no weights ship on the phones yet.
- Swap reuses familia's llama.cpp `--models-max` LRU + `POST /models/load` semantics (`scripts/proto_chat.sh`, DESIGN.md `MODELS_MAX`). Because VL/audio need `--mmproj`, the worker applies those rules across separate loopback llama-server processes (`ensure-role.sh`). Escalation #39 is a different path (mid-session swap-back) and is not replaced.
- Setup prints every model's download size and class before it fetches. It installs MiniCPM5, LFM3, VL and Audio when disk slack allows (~4350 MiB plus 1024 MiB slack). Optional smaller text: `--model lfm25`. Sampler flags in `models.tsv` are applied server-side (LFM3 text: jinja, temp 0.1, top_k 50, top_p 1.0, min_p 0.0, repeat 1.1 / last 64, thinking on, f16 K/V, no `--reasoning-budget`; VL/audio: `--reasoning off`). MiniCPM5 samplers are unresearched; its serve script does pass `--jinja`. Text, vision, and audio servers get the full server-tools grant (shell and write included) and Enable MCP. Audio passes `--no-jinja`. No manual name is required. **Server-side values must win.** swarm-pull sends that tool list to a loopback server and does not send a sampler override.
- Idempotent: re-run setup any time. Local git work is stashed (never reset, never popped) and reported.
- Prompts you answer: `gh` device-flow login (swarm RUNNER account, not the repo owner), each new model license, "arm LIVE?" (default dry-run). Later: `sh setup.sh --mode live`.
- Self-update: every 30 minutes the worker fast-forwards `~/familia` from origin main and refreshes `install/lib` + `install/termux/worker` from the same branch (main by default; `FW_OVERLAY_BRANCH` overrides), then re-runs setup idempotently. That is the deploy channel. Same stash-never-reset rule.
- Gentle: 2 threads, nice 10, loopback + API key, wake lock, guard pauses the loop above 42 C or below 20% battery (not charging). `--cpu` forces CPU; default tries Vulkan.
- MiniCPM5-1B is architecture `llama`; LFM3 family is `lfm3`. Termux llama-cpp 1.1.1 already lists both; no source build is required.
- Audio evidence is only what #851 recorded (loads; audio reply untested). No coder quality claim for MiniCPM5 or LFM3 on the phones.
- `doctor.sh [--verify]` shows each server's on/off status, class, estimated RAM, rss if running, sidecar vs primary budgets, models-max, and why. Boot start is off; `setup.sh --enable-boot` (needs the Termux:Boot app).
- Ports 18114 (text), 18110/18112 (vision), 18116/18118 (audio) skip the reserved set (22, 8022, 8080, 9931, 9941, 9951, 18100, 18101, 18111, 18120, 18121, 18200–18203, 6969) and do not kill an occupant already bound (Polyglos / other familia services). Override with `FW_PORT` / `FW_VISION_PORT` / `FW_AUDIO_PORT`.
- max_tokens 8192 (sprint override); truncated drafts are rejected, never posted. Load average on the A57s idles at 13-17 (Android); no load gate is set.
