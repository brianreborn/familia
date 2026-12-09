# Swarm projects, local jobs and the peer job transport

## Several projects per worker

`~/swarm/swarm-pull.conf` (a sh-sourceable KEY=VALUE file; no environment variables) may list the
projects a worker serves, each `owner/name` with an optional branch. The first is the default.

    SWARM_PROJECTS=owner/familia:main,owner/polyglos:main,owner/UMAssisted:beta

Workers round-robin across the entries at nice 19 / ionice idle with no API budget. A held claim
stays with its project. Pull requests target the entry's branch. Non-default projects are cloned
once under `<swarm home>/repos/`. With no list, the worker serves familia only, as before.
`scripts/swarm/swarm-bootstrap.sh --all-projects` makes one checkout per entry; `forge.sh` defaults
to the first entry.

## Local jobs (not GitHub issues)

`familia swarm [--project NAME] PROMPT` and `familia remote [--project NAME] COMMAND` write one file per
job into `<jobs dir>/pending/` and print where the result will appear. `SWARM_JOBS_DIR` in
`swarm-pull.conf` names the spool (default `~/swarm/jobs`). A worker claims a job with an atomic
rename to `running/`, runs it at low priority and writes `done/<id>.result` beside `done/<id>.job`.
A malformed job goes to `failed/` with an `.err` file and never runs. Command jobs run only when
`swarm-pull.conf` has `SWARM_JOBS_ALLOW_COMMAND=1`. `familia swarm list` shows the counts.

## Peer transport over OpenSSH

`familia swarm --to HOST ...` (or `familia remote --to HOST ...`) sends a job to a peer's spool.

* One multiplexed connection: `ControlMaster auto`, `ControlPersist 10m`, sockets in a 0700 per-user
  directory (default `~/.ssh/familia-ctl`). Key only, `StrictHostKeyChecking yes`, no agent or X11.
* Routing comes from the host graph (hosts plus the overlay file): direct when sender and peer share a
  `lan` label, otherwise `ProxyJump` through a `nexus` host. The graph may list two nexus hosts; the
  second is tried when the first cannot be reached.
* Host keys are pinned from the graph (`host_keys`, public keys only). A host with no pinned key is refused.

Graph or overlay section (addr, user, port come from the usual hosts overlay):

    swarm_jobs:
      me: angel
      identity: ~/.ssh/familia-job
      nexus: [hubA, hubB]
      lan: {angel: home, peer1: home}
      host_keys: {peer1: "ssh-ed25519 AAAA...", hubA: "ssh-ed25519 AAAA..."}

Receiver: one key per peer, locked to enqueueing. Generate the line and append it to the receiving
user's `authorized_keys`:

    python3 scripts/swarm_jobs.py authorized-key --peer angel --pubkey peer.pub --bin /path/to/scripts/familia-job
    -> restrict,command="/path/to/scripts/familia-job submit --peer angel" ssh-ed25519 AAAA...

`restrict` means no shell, no pty and no forwarding; `familia-job submit` ignores whatever command the
client asks for, validates one job on stdin and writes it to the spool (queue capped at 200).
sshd's forced command runs with a minimal PATH, so give an absolute `--bin` unless the script is on it.

`python3 scripts/swarm_jobs.py smoke --to HOST` sends a cold then a hot job and prints both latencies.

Next step (not built): a loopback job server on a forwarded Unix socket, so peers talk to a local
daemon instead of starting a forced command per job. Near-term hardening: confine this transport with
a per-bot SELinux policy (tracked as an issue).
