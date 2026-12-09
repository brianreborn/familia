# Swarm model server supervisor (opt-in)

The swarm loop (scripts/swarm/swarm-pull) talks to a local llama-server through
SWARM_MODEL_URL. Started by hand, that server does not come back after a crash
or reboot, and the loop then burns turns against a dead endpoint (seen
2026-12-03 to 2026-12-08). This adds a supervisor. Nothing installs, enables
or starts it; putting it on a fleet host needs the owner's explicit yes.

## Settings

Write `${XDG_CONFIG_HOME:-~/.config}/familia/swarm-model.env` (mode 600), KEY=VALUE lines.
The file is parsed, not sourced; only the names below are read. Environment
variables win over the file.

| Name | Meaning | Default |
|---|---|---|
| SWARM_MODEL_GGUF | model file | required |
| SWARM_LLAMA_SERVER | llama-server binary (CPU build) | required |
| SWARM_MODEL_KEY_FILE | API key file (`--api-key-file`), mode 600, the same key the loop uses | required |
| SWARM_MODEL_PORT | loopback port (bind is always 127.0.0.1) | 18114 |
| SWARM_MODEL_PURPOSE | which profile in config/model-serving.json gives every other flag (context, threads, reasoning); the qualification gate refuses a server started with other flags | pr-review |
| SWARM_MODEL_RESTART_MAX | plain loop: restarts before giving up (0 = unlimited) | 0 |
| SWARM_MODEL_BACKOFF_MAX | plain loop: longest wait between restarts, seconds | 60 |

## Run

    sh scripts/swarm/swarm-model-server.sh --dry-run   # print the command, start nothing
    sh scripts/swarm/swarm-model-server.sh             # plain supervisor: restart with 1,2,4..60 s backoff
    sh scripts/swarm/swarm-model-server.sh --once      # one run (systemd restarts it)

systemd --user, where available: `packaging/systemd-user/familia-swarm-model.service`
(Restart=on-failure, at most 10 starts in 10 minutes). Install steps are in the
unit's header.

## Safety

- Loopback only, CPU only (`-ngl 0`), always with a key file; a group- or
  world-readable key file is refused.
- If the port is already held (for example a hand-started server), it does not
  start a second one: `--once` exits 75 and the loop retries with backoff.
- TERM/INT/HUP stop the server once and exit.
