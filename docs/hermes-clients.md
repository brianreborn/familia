# Hermes frontend clients (CLI, Desktop, Webapp)

Familia treats these as **equal-tier frontend clients** against graph-backed
models. None of them is the backend; none is a flagship product track.

| Client | How familia launches it | Upstream surface |
|---|---|---|
| **CLI** (default) | `scripts/hermes.sh` → `hermes` / `hermes-agent` chat | Terminal CLI / TUI |
| **Desktop** | `scripts/hermes.sh --client desktop` → `hermes desktop` | Native Electron app (`apps/desktop/`) |
| **Webapp** | `scripts/hermes.sh --client webapp` → `hermes webapp` | Same Desktop renderer in a browser via the gateway |

Docs upstream: [Hermes Desktop](https://hermes-agent.nousresearch.com/docs/user-guide/desktop).

## familia wiring

`scripts/hermes.sh` still owns validate → licenses → render `HERMES_HOME` →
ensure llama-server → warm_prompt. Only the **final exec** changes with
`--client`:

```sh
scripts/hermes.sh --model coder --yes                    # CLI (default)
scripts/hermes.sh --model coder --client desktop --yes   # native Desktop
scripts/hermes.sh --model coder --client webapp --yes    # desktop-as-webapp
```

- `--client webapp` sets `webapp.enabled: true` in the rendered HERMES_HOME
  `config.yaml` (idempotent) before exec.
- Extra hermes flags still go after `--` (for example
  `… --client desktop -- --cwd /path/to/project`).
- If the resolved binary has no `desktop` / `webapp` subcommand, the launch
  refuses with an actionable message (probe skipped when
  `FAMILIA_HERMES_CLIENT_PROBE=0`).

Backend concerns (llama-server, graph nodes, angel warm, swap) stay on the
server side. Desktop and webapp talk to Hermes the same way the CLI does once
`HERMES_HOME` points at the familia-rendered profile.

## Sampler and thinking defaults (LFM3 and other card-driven models)

The server owns the sampler. For LFM3 the model card recipe (registry `card_defaults`:
`temp 0.1`, `top-k 50`, `repeat-penalty 1.1`; vendor docs also list `top-p 1.0`, `min-p 0.0`)
is applied through server flags or the GGUF's embedded sampling keys, never by a client. A
client `temperature`, `top_p` and the like beat the server, so frontends send none:

| Client | Default | How to override on purpose |
|---|---|---|
| Hermes CLI, Desktop, Webapp | familia renders no sampler, `extra_body`, `reasoning_effort` or `chat_template_kwargs` into `HERMES_HOME/config.yaml`; upstream Hermes sends no sampler without one | a matching `custom_providers` entry with `extra_body` in your own `~/.hermes/config.yaml` |
| llama-ui (llama-server web UI) | UI sampler fields stay unset on current llama.cpp UI builds, so the server values apply; do not preset them | `llama-server --ui-config '{"temperature":0.1,"top_k":50,"repeat_penalty":1.1}'` (same keys as the card) |

Thinking, per role:

| Role | Default | Why |
|---|---|---|
| Agent and tool turns (Hermes chat) | not sent; server flags and chat template decide (LFM3: on, no `--reasoning-budget`) | thinking-off is documented as inconsistent on LFM3; never mix a client "on" with a server budget of 0 |
| Quick one-shot calls (Hermes harness selftest probe) | `enable_thinking: false` | short, bounded answers; no `</think>` leakage into a summary |
| Vision (LFM3-VL) | server `--reasoning off` | supported without the warning |

`tests/test_client_sampler_defaults.py` keeps both rules from drifting. Research:
the LFM3 loop board (ranks 1, 2).

## familia AppImage ≠ Hermes Desktop

| Artifact | What it is |
|---|---|
| **familia** AppImage (`packaging/appimage/`, `docs/appimage.md`) | Single-file entry for **familia** (menu / CLI / settings). Not Hermes Desktop. |
| **Hermes Desktop** installers | Upstream Electron app from [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent) / the [Hermes Desktop product page](https://hermes-agent.nousresearch.com/). |

Do not vendor Electron into familia. Prefer:

1. Install Hermes per upstream (`hermes` CLI or Desktop installer), then
2. Launch through familia with `--client desktop` or `--client webapp` so the
   graph model wiring and `HERMES_HOME` stay familia-owned.

Linux upstream Desktop packaging includes AppImage/deb/rpm from the Hermes
checkout (`npm run dist:linux` in `apps/desktop`); published release legs may
vary — check upstream docs for the current matrix.

## FreeBSD (ordinary client port notes)

Native Hermes Desktop (Electron) targets **macOS / Windows / Linux**. FreeBSD
is not an Electron flagship for familia.

On FreeBSD today:

- **CLI** — `hermes-agent` via ports / `HERMES_BIN` (already resolved in
  `scripts/hermes_harness.py`; see #124).
- **Webapp** — when the installed Hermes build ships `webapp`, use
  `--client webapp` and open the one-use link in a browser (upstream documents
  BSD/illumos link-file behaviour for non-loopback open).

No familia FreeBSD Electron port is required for this track.

## Related

- `scripts/hermes.sh`, `scripts/hermes_modes.py`, `scripts/hermes_harness.py`
- [commands.md](commands.md) (Agents / hermes menu rows: `agents.hermes` CLI,
  `agents.hermes-desktop`, `agents.hermes-webapp`. These stay in the Agents
  (hermes) group so they do not collide with Continuity’s Front door.)
- [packaging/README.md](../packaging/README.md) (familia AppImage ≠ Hermes Desktop; FreeBSD port notes)
- [appimage.md](appimage.md), [escalation.md](escalation.md)
- Issue [#142](https://github.com/brianreborn/familia/issues/142)
