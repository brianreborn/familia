# angel / Uriel — fleet coordinator bring-up

**Role:** FreeBSD host `angel` (aka **Uriel**) is the fleet coordinator and SSH hub for benches (see `docs/vvram-ssd/BENCH.md`). The former large-model deployment is retired.

**Reachability (miryam SSH config):** `Host angel gabriel` → `192.168.4.25`  
**Status 2026-10-26 9:30 PM PT:** LAN IP **192.168.4.25** (was 192.168.1.3). Reachable from miryam; `~/familia` on `main` @ `02c45f2`.

## Golden path once online

1. Power + network on Uriel/angel; confirm `ping 192.168.4.25` and `ssh angel`.
2. On angel: `git clone`/`pull` brianreborn/familia → tip `8273c5a`+; spill dirs + swap per `docs/vvram-ssd/LAYER.md`.
3. Confirm the model file for the active `freebsd-coder` node (formerly `angel-coder`, #848) in the resolved graph.
4. The native FreeBSD 15.2 llama-server v1.1.1 / b12977 build (`llama-b12977-freebsd`) is installed on angel. Its version check and local Qwen4 load/health checks passed; a token-limited inference request returned punctuation only, so model quality is unverified. The multimodal projector was not tested.
5. After resolving the graph and checking its runtime path, review `sh start.sh --host angel --dry-run` before starting with `sh start.sh --host angel`.
6. Health: `curl -sS http://127.0.0.1:18200/health`
7. From miryam: use `ssh angel` as coordinator for fleet smokes (phones when up, miryam Vulkan, qodesh via Worker).

## Graph

- `hosts.angel.local_names` includes `uriel` / `Uriel`
- Main's `nodes.freebsd-coder` is active on port **18200**; confirm the resolved graph before starting.
