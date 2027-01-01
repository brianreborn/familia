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

Receiver: one key per submitting host, locked to enqueueing. The key id in the forced command is
the submitter identity; it is never taken from the client's command or the job body. Generate the
line and append it to the job account's root-owned authorized keys file:

    python3 scripts/swarm_jobs.py authorized-key --key-id peer1 --pubkey peer.pub --bin /path/to/scripts/familia-job [--from PATTERNS]
    -> restrict,from="...",command="/path/to/scripts/familia-job submit --key-id peer1" ssh-ed25519 AAAA...

sshd's forced command runs with a minimal PATH, so give an absolute `--bin`. What `submit` does:

* argv is exactly `submit --key-id K` (legacy `--peer K`); anything else is refused. The client's
  requested command is ignored.
* stdin is capped at 64 KiB in bytes before parsing; strict UTF-8 JSON with only `project`, `kind`,
  `prompt`, `context_key`, `request_id`. Peers may send prompt jobs only; command jobs are refused.
* The receiver assigns the job id and file name. Spool directories must be real directories owned by
  the user (no symlinks), mode 0700; files are created O_EXCL|O_NOFOLLOW, 0600, fsync then rename.
* `context_key` is stored as `<key id>/<key>`, so one submitter can never reach another's context.
  Remote jobs carry `tools: none`; a worker refuses a remote job that asks for more.
* Limits from `swarm-pull.conf`: `SWARM_JOBS_PER_SUBMITTER` pending jobs (default 20),
  `SWARM_JOBS_BURST` / `SWARM_JOBS_PER_MIN` token bucket (default 10 / 10), global queue 200.
* A repeated `request_id` from the same key within 24 hours returns the first job id (sender retries
  never run twice).
* Refusals are coarse: `refused: bad-request`, `refused: busy` (exit 3, retry later with jitter) or
  `refused: policy`. Detail goes only to the local `<jobs dir>/submit.log`, which records key id,
  job id, size and outcome, never the payload.

Worker side: a claim is an atomic rename to `running/` plus host, pid and a claim epoch (fencing
token). A job whose claiming pid is gone, or whose one-hour lease ran out, is requeued; after three
attempts it fails. The result is written only if the claim epoch still matches, via temp + fsync +
rename. A job id already in `done/` never runs again. Pending jobs are taken round-robin across
submitters, at most one per remote submitter per pass.

Nexus (jump host): use a separate nexus-only key, never the job key, so the job account keeps
forwarding off:

    python3 scripts/swarm_jobs.py nexus-key --pubkey peer.pub --permitopen TARGET:SSHPORT [--permitopen ...]
    -> restrict,port-forwarding,permitopen="TARGET:SSHPORT",command="false" ssh-ed25519 AAAA...

Revocation: remove the key from the graph and add it to the sshd `RevokedKeys` file so it stops at
once. Rotation: add the new key with the same key id, switch the sender, remove the old line, revoke it.

`python3 scripts/swarm_jobs.py smoke --to HOST` sends a cold then a hot job and prints both latencies.

Host affinity and per-key leases. `familia swarm --to auto --context KEY ...` picks the peer by
rendezvous hashing of the namespaced key `<me>/<KEY>` over the eligible hosts (`swarm_jobs.workers`,
else every pinned host that is not a nexus), so a join or leave moves about 1/N of the keys. An
unreachable peer falls through to the next host in that order; a key then stays on the host it last
went to until it has been idle for SWARM_JOBS_AFFINITY_IDLE_SEC (default 900), even if the
preferred host returns. On the worker, a job with a context_key also takes that key's lease in
`<jobs dir>/.leases`; each take bumps the key's epoch (fencing token). The result is written only
while the job still holds the current epoch; a stale epoch drops the result and requeues the job.
A lease timeout or a dead worker pid requeues the job; the third attempt fails it with the reason.

RAM-based admission. Before each claim the worker checks measured MemAvailable against one slot's
KV cache plus headroom. KV per slot is the context per slot (`-c` / `-np`) at the K and V cache
types (`-ctk`, `-ctv`; f16 when unset or unknown), all read from the purpose's serving profile in
config/model-serving.json. Set the served model's measured f16 K+V size as SWARM_KV_MIB_PER_1K
(MiB per 1024 tokens, default 128) and the free margin as SWARM_ADMIT_HEADROOM_MIB (default 512) in
swarm-pull.conf. A job that does not fit stays pending. Where MemAvailable cannot be read, a fixed
cap of one job per pass applies.

Final design and the deferred list: issue #952 (signed graph, per-key sequence numbers, KV
slot pinning and handoff, per-OS health signals, loopback job server over a
forwarded Unix socket, Windows and Termux specifics, SELinux confinement).
