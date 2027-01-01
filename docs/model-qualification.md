# Model qualification

A loop may only draft with a model that has passed a fixed, objective test
for that job on that host. `scripts/models/qualify.py` runs the test and
writes the result to `config/qualified-models.json`. swarm-pull checks that
file before it takes a lease or calls a model, and refuses when there is no
current PASS.

## Purposes and tasks

`scripts/models/qual_tasks.json` holds two tasks per purpose, built from real
repo material (`scripts/models/qual_fixtures/`):

| purpose | prompt | tasks |
|---|---|---|
| pr-review | swarm-pull's review prompt, think lead, fenced diff | reverse of 1513d76 (uint64 checks that wrap around); reverse of 0fe9a98 (serve.sh forwards a second stop signal) |
| triage | swarm-pull's triage prompt, fenced draft | a draft with no work (must be `hollow`); 52200c8, a small real test fix (must not be `hollow`) |
| chat | plain user message | a known fact; reading a real serve.sh comment |
| code | think lead, plain request | `range_ok` (port of sim_range_ok); `ascii_clean` |

Every answer is scored with objective checks only:

- non-empty content and `finish_reason=stop`, not thinking only
- no prompt echo: at most 30% of the answer's word 8-grams appear in the prompt
- no internal sentinel (swarm-pull `internal_sentinel`)
- length and latency inside the purpose bounds
- pr-review: is grounded in the diff (names a changed file, cites a changed
  line number, or quotes code from a changed line), names no file outside it,
  cites only changed lines, and names the known problem in its own prose
- triage: `class:` and `why:` lines in the swarm-pull format, expected class
- chat: states the known facts
- code: one python block, no imports or builtin escapes, passes the unit test
  inside the bubblewrap sandbox (see "Code sandbox" below)
  in an isolated python with CPU, memory and file limits

A purpose PASSes only when every task passes.

## Records

One record per host + model + purpose + server args: the model file sha256,
the quant, the canonical server args (binary, model path, bind, port, key and
log flags dropped) and their sha256, the llama.cpp build, the suite version
(sha256 of the task file and fixtures), the commit, the date (UTC), the
verdict, max latency, mean tokens/s, peak server RSS, and per-task results.
Full answers go only to the `--out` file.

## Gate

`gate_for_env(purpose)` (and `qualify.py gate --purpose P`, exit 0 or 3) is
fail closed. It refuses when:

- the model is a one-shot GGUF (no server to qualify) or not configured
- the server process cannot be seen and `SWARM_MODEL_FILE` plus
  `SWARM_MODEL_SERVER_ARGS` are not declared
- there is no record for this host (`SWARM_HOST`, else the hostname) and purpose
- the model file sha or the server args differ from the record
- the record is from an older task suite or older than
  `FAMILIA_QUAL_MAX_AGE_DAYS` (default 30)
- the record is a FAIL
- any of the last runs (up to 5, same identity and suite) is a FAIL: a model
  that passes now and then is not qualified by its luckiest run
- fewer than 2 recorded runs for this identity and suite: one run is not enough
- the record is dated more than 5 minutes in the future
- a server process is visible on the port but its argv or environment cannot
  be read, or its environment sets `LLAMA_ARG_*` (flags outside argv); the
  env-declared identity is used only when no server process is visible, and
  the gate line then says "identity declared in env"
- the registry has a malformed record (not an object, or a bad history)

`FAMILIA_QUAL_MAX_AGE_DAYS` can only shorten the 30-day default. The model
sha256 is always read from the model file; there is no sha cache.

swarm-pull never falls back from the HTTP server to llama-cli on
`SWARM_MODEL_GGUF`: a down server is a failed draft, not a different model.

## Code sandbox

The code purpose runs model code only inside bubblewrap (`bwrap`, user, net,
pid, ipc and uts namespaces). The sandbox sees `/usr` read-only, `/dev`, and a
private `/work` directory made with `mkdtemp` under umask 077 and removed
afterwards. No home directory, registry or `/proc` is mapped. If bwrap is
missing or cannot create namespaces, the code purpose is disabled.

Inside, a trusted supervisor (scripts/models/qual_code_sandbox.py) forks a
worker that loads the model code and then installs a seccomp filter (no fork,
clone, exec, ptrace, kill, socket or open) and a Python audit hook. The
supervisor runs the unit tests itself and asks the worker for each function
result, so the tests and expected values never enter the worker. It writes
`QUAL-PASS <token>` to `/work/result` only after every test passed, with a
random token for this run; qualify.py compares it exactly. The sandbox runs
in its own session and the whole process group is killed on timeout (20 s)
and at the end. Failure reasons use a fixed vocabulary (exception class
names); model output is not stored in the registry.

### FreeBSD jail sandbox

FreeBSD has no bubblewrap. There the code purpose uses one fixed jail, made by
two root-owned scripts that take no arguments (`scripts/models/jail/`):
`familia-jail-create` runs the code worker in the foreground inside the jail
and `familia-jail-remove` removes the jail and unmounts. Names, paths and
parameters are fixed in the scripts: no ip, no children, securelevel 3, not
persistent, runs as nobody, no exec hooks. The jail sees read-only nullfs
mounts of the system and python directories, a private devfs, and the work
directory read-only. Only the model code and the entry name go in; the unit
tests and the verdict stay outside in qualify.py, which talks to the worker
over stdin and stdout, so there is no token to steal. The gate uses the jail
only when bwrap is absent and `sudo -n` allows both scripts. See
`scripts/models/jail/README.md` for the install and the sudoers line.

On Linux the gate reads the live server argv from /proc for the loopback port,
so a server restarted with other flags goes stale by itself.

swarm-pull: `review` and `triage` log one line and return 3 before any lease;
the review and triage loops refuse to start; the live loop and `once` refuse
before a claim; `model_draft` refuses before any model call.

## Running it

One model at a time, CPU only, on a free loopback port of your own:

    python3 scripts/models/qualify.py serve --llama-server BIN --model GGUF \
        --port PORT --host box --out run.json -- -c 8192 -np 1 -t 3 -ngl 0 --reasoning-budget 0

`serve` refuses a busy port and too little free RAM, and stops its server
afterwards. To qualify a server that is already running with its production
flags, use `run --url URL` (it reads the server argv from /proc). Pass the
exact flags the loop's server will use: a PASS is only valid for those flags.

## One source of server flags

`config/model-serving.json` holds the llama-server flags and the request
fields (`client`: sampler, `chat_template_kwargs`) for each purpose, with
optional per-host overrides under `hosts`. It may not set bind, port, model
or key flags.

- `scripts/swarm/swarm-model-server.sh` takes every flag from the profile of
  `SWARM_MODEL_PURPOSE` (default pr-review); the old `SWARM_MODEL_CTX` and
  `SWARM_MODEL_THREADS` are refused.
- swarm-pull sends the profile's request fields and nothing else.
- `qualify.py serve` with no flags after `--` uses the profile, and records
  the request fields (`client_sha256`) with the result.
- The gate refuses a server whose live flags differ from the profile, and a
  record whose request fields or prompt (`prompt_profile`) differ.

`qualify.py profile --purpose P` prints the flags. `qualify.py rescore FILE`
scores saved answers again with the current checks (no model call); the
record keeps the measurement commit in `commit` and the scorer in `scored_by`.
A stray `<think>` or `</think>` left in an answer FAILS: swarm-pull would
publish the reasoning before it.
