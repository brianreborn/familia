# Android/Termux swarm worker (one tree for every arm64 phone)

Internet-only. The phone talks to GitHub and Hugging Face; the llama servers stay on the phone (loopback). No LAN host is needed. RAM and SoC decide how many primary models stay resident; there is no per-device fork.

This is separate from the normal graph installer (`install/termux/install.sh`). The normal installer sets up the full familia graph. This one sets up a swarm worker, and nothing else.

## One-shot command

Download, then run (#178: never pipe to a shell). Same two lines on every phone, no `--name`:

    curl -fsSLo familia-phone-bootstrap.sh https://raw.githubusercontent.com/brianreborn/familia/main/install/termux/bootstrap.sh
    sh ./familia-phone-bootstrap.sh

It installs `curl`, `git` and `tar` if they are missing, fetches this tree, copies `install/lib` and `install/termux/worker` into `~/familia-worker`, and runs `setup.sh`. Prompts stay on the terminal. Re-running is safe.

Afterwards: `sh ~/familia-worker/doctor.sh`, `sh ~/familia-worker/start.sh`, `sh ~/familia-worker/stop.sh`. Swap a companion in with `sh ~/familia-worker/ensure-role.sh lfm3vl` (or `lfm3audio`, or `lfm3` for an explicit LFM3 text ask).

## Name

The phone resolves its own name (`install/lib/host-name.sh`); `--name` is an optional override only. Order: a saved name (familia or worker pin) is reused; otherwise `{model}-{suffix}`, the device model plus the first 6 hex characters of a sha256 of a non-secret stable id (Android ID, else a first-run install token). Never a serial or IMEI, never the bare model prefix. If a public `swarm/<name>/` branch already uses the name, the next free index (`-2`, `-3`, ...) is used. The name is stored in `$XDG_STATE_HOME/familia/hostname` (default `~/.local/state/familia/hostname`). The same resolver serves `install/linux` and `install/unix`. Nodes in `graph.yaml` are named by role, and nothing is selected by host name.

## Models

- Default text/coding model: MiniCPM5-1B (`text_default=yes` in `install/lib/models.tsv`), on every phone. LFM3 text, VL and audio stay on disk and swap in on demand, or stay resident when the primary budget allows.
- Classes (`class` column here and on each model in `graph.yaml`): `primary` models (MiniCPM5, LFM3 text, VL, audio) share the swap pool and count toward `models-max`. `sidecar` models (router, tuner, embedder, classifier) are always resident on a separate small RAM budget that is subtracted first. They are never counted as primaries and never evicted by a primary swap. A `sidecar-router` row is reserved; no weights ship yet. A model without a class is `primary`.
- The picker is `install/lib/model-tier.sh`. `install/termux/install.sh`, `install/linux/install.sh` and `install/unix/install.sh` source it to print a read-only worker model plan; there is one copy of the picker.
- Swap reuses familia's llama.cpp `--models-max` LRU and `POST /models/load` semantics (`scripts/proto_chat.sh`, DESIGN.md `MODELS_MAX`). Because VL and audio need their own `--mmproj`, the worker applies those rules across separate loopback llama-server processes (`ensure-role.sh`). Escalation (#39) is a different path and is not replaced.
- Setup prints every model's size and class before it downloads anything. It fetches the stack when disk slack allows (about 4350 MiB plus 1024 MiB slack). Optional smaller text model: `--model lfm25`.
- Sampler flags come from `models.tsv` and are applied by the server. Clients do not override them (`swarm-pull` no longer forces a temperature or thinking). LFM3 text uses the card values with thinking on and no `--reasoning-budget`; VL and audio run with reasoning off. MiniCPM5 samplers are not researched, so only the f16 K/V cache type is set. Details and evidence: `install/termux/worker/graph/NOTES.md`.
- Estimates are not measurements. No coder-quality claim is made for MiniCPM5 or LFM3 on phones. Audio evidence is only that the model loads.

## Updates

Every 30 minutes the worker fast-forwards `~/familia` from origin and refreshes `install/lib` and `install/termux/worker` from the same repository (`FW_OVERLAY_BRANCH`, default `main`), then re-runs setup idempotently. Local work in the checkout is stashed, never reset and never popped, and the stash is reported. A merge to `main` is the deploy channel.

## Behaviour

- Prompts you answer: `gh` device-flow login (the swarm RUNNER account, not the repo owner), each new model license, and "arm LIVE?" (default dry-run). Later: `sh setup.sh --mode live`.
- Gentle: 2 threads, nice 10, loopback bind with an API key, wake lock; the guard pauses the loop above 42 C or below 20% battery when not charging. `--cpu` forces CPU; the default tries Vulkan.
- Boot start is off. `sh setup.sh --enable-boot` turns it on (needs the Termux:Boot app, opened once).
- Ports are loopback only, identical on every phone, and skip a reserved set. A port that is already bound is never killed. Override with `FW_PORT`, `FW_VISION_PORT` and `FW_AUDIO_PORT`; defaults are in `install/lib/model-tier.sh`.
- `max_tokens` is 8192; truncated drafts are rejected, never posted.
- `doctor.sh [--verify]` shows each server's state, class, estimated RAM, rss when running, the sidecar and primary budgets, `models-max` and the reason.
- MiniCPM5-1B is architecture `llama`; the LFM3 family is `lfm3`. Termux llama-cpp 1.1.1 lists both, so no source build is needed.
