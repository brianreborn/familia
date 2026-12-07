# A57 swarm worker (galaxy1 / galaxy2)

Internet-only. The phones talk to GitHub and Hugging Face; llama servers stay on the phone (loopback). No LAN host is required.

The bootstrap and the worker scripts live in the familia source tree (`install/termux/`, `install/lib/`). The memory-tier picker is `install/lib/model-tier.sh` — a single lib for Termux and, later, Linux installers.

One-liner (paste in Termux; use galaxy2 on the other phone):

    curl -fsSL https://raw.githubusercontent.com/brianreborn/familia/deploy/a57-worker/install/termux/bootstrap.sh | sh -s -- --name galaxy1

Or unpack a tarball and run setup:

1. `tar -xzf ~/storage/downloads/a57-swarm-worker-20261207.tar.gz -C ~`   (run `termux-setup-storage` once if ~/storage is missing)
2. `sh ~/familia-worker/setup.sh --name galaxy1`   (galaxy2 on the other phone; answers its real prompts)
3. `sh ~/familia-worker/doctor.sh`

After setup: `sh ~/familia-worker/start.sh` and `sh ~/familia-worker/stop.sh`.

Notes
- Target stack, when MemAvailable fits with 512 MiB headroom: LFM3-1.7B text (port 18114, swarm-pull) + LFM3-VL vision + LFM3-Audio, each a separate loopback llama-server. Otherwise drop audio, then vision; bottom is MiniCPM5-1B alone. Setup and start both re-read MemAvailable. If LFM3 fails to load, start falls back to MiniCPM5. See `install/termux/worker/graph/NOTES.md`.
- Setup prints every model's download size before it fetches. It installs MiniCPM5, LFM3, VL and Audio when disk slack allows (~4350 MiB plus 1024 MiB slack). Optional smaller text: `--model lfm25`. Pin a tier: `--tier full|lfm3-vl|lfm3|minicpm5`.
- Idempotent: re-run setup any time. Local git work is stashed (never reset, never popped) and reported.
- Prompts you answer: `gh` device-flow login (swarm RUNNER account, not the repo owner), each new model license, "arm LIVE?" (default dry-run). Later: `sh setup.sh --mode live`.
- Self-update: every 30 minutes the worker fast-forwards `~/familia` from origin main and refreshes `install/lib` + `install/termux/worker` from `deploy/a57-worker`, then re-runs setup idempotently. That is the deploy channel. Same stash-never-reset rule.
- Gentle: 2 threads, nice 10, loopback + API key, wake lock, guard pauses the loop above 42 C or below 20% battery (not charging). `--cpu` forces CPU; default tries Vulkan.
- MiniCPM5-1B is architecture `llama`; LFM3 family is `lfm3`. Termux llama-cpp 1.1.1 already lists both; no source build is required.
- Audio evidence is only what #851 recorded (loads; audio reply untested). No coder quality claim for MiniCPM5 or LFM3 on the phones.
- `doctor.sh [--verify]` shows each server's on/off status, estimated RAM, rss if running, and why. Boot start is off; `setup.sh --enable-boot` (needs the Termux:Boot app).
- max_tokens 8192 (sprint override); truncated drafts are rejected, never posted. Load average on these phones idles at 13-17 (Android); no load gate is set.
