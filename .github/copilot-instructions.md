# Copilot instructions for familia

## Repository shape and architecture

`familia` is a shell/Python topology coordinator, not an inference engine. The
top-level `graph.yaml` declares hosts, runtimes, models, nodes, gateways,
aliases, agents, and meshes. `scripts/validate_graph.py` and
`scripts/graph_types.py` validate the graph; `start.sh` and
`scripts/start_graph.py` select the local host, validate it, sync the pinned
projects, start local model nodes, wait for health, and start the local
Green-Roomz gateway. Remote nodes are described and reported but are not
contacted without explicit user action.

The main user entry point is `./familia`, which dispatches to the menu/CLI in
`familia-menu.sh` and the command tables under `scripts/`. Keep command
metadata in the table that owns it (especially `scripts/menu-items.txt`) rather
than duplicating menu logic. The graph data plane connects model/agent/room/store
nodes; the control plane addresses nodes directly. `green-roomz` provides alias
routing, `code-bootstraps-llama.cpp` provides llama-server/model tooling,
`green-agentz` provides the agent fleet, and `agent-reach` provides optional
external reach tools. These are independent checkouts managed from `pins.txt`,
not vendored code.

Model/runtime and hardware facts are also represented in `registry/` and
`config/`. Generated graph files under `generated/` should be treated as
derived outputs. Read `docs/graph-types.md`, `docs/config/`, and `DESIGN.md`
before changing graph fields, routing, transports, listeners, or storage.

## Build, test, and lint

The canonical local test runner is:

```sh
sh scripts/run-tests.sh
```

It accepts normal pytest arguments, so run one file or one test with:

```sh
sh scripts/run-tests.sh tests/test_graph_router.py
sh scripts/run-tests.sh tests/test_graph_router.py::test_name
```

The runner may sync pinned projects and installs pytest into `.cache/pylib`.
The CI-equivalent direct command, after installing `pytest`, `pyyaml`, and
`pexpect`, is:

```sh
python -m pytest -q -p no:cacheprovider -rfE tests
```

Run the warning/lint gate with:

```sh
sh .ci/lint-warnings.sh
```

It checks tracked shell scripts and Makefiles with ShellCheck, compiles tracked
Python with warnings as errors, and checks pytest collection. The gate compares
ShellCheck results with `.ci/warnings-baseline.txt`; do not silently broaden
that baseline. `pytest.ini` excludes pinned subprojects and marks
fleet/environment-dependent tests as `proving_ground`; run those explicitly
only when the host/fleet is available.

The `agent-reach/` checkout has its own instructions and test lifecycle in
`agent-reach/CLAUDE.md`; changes confined there should follow that file.

## Conventions and invariants

- Configuration is a contract. When changing a config file, its schema, or a
  consumer, update `docs/config/` and `docs/config/requirement-ids.yaml`;
  use `python3 scripts/config_docs.py --write` or `--register` as appropriate,
  and preserve the config-doc test.
- `pins.txt` revisions identify minimum-compatible source baselines, not upper
  bounds; validation must not reject a newer compatible revision. Pinned
  projects are synchronized by scripts rather than committed as submodules.
- Keep secrets, credentials, IPs, usernames, ports, and keys out of tracked
  files. Network listeners require an API key unless the documented security
  exception applies; new listeners must be loopback-only unless explicitly
  designed otherwise.
- Preserve the graph's explicit-consent model: environment variables, command
  flags, and saved settings win; do not make remote connections, open edges,
  or start undeclared nodes implicitly.
- Use the repository's ASCII/ANSI console policy from `CONTRIBUTING.md`:
  terminal chrome needs runtime encoding tiers, color only on suitable TTYs,
  reset ANSI state, and keep logs free of decorative Unicode. User/model text
  remains UTF-8.
- Preserve fail-closed behavior around tools and routing. Explicit graph
  settings override inferred defaults, and tool-capable services must remain
  loopback-bound unless the security design and tests are updated together.
- For graph changes, update the relevant examples/generated artifacts only when
  they are intended outputs, and add or adjust focused tests that cite the
  applicable requirement ID.
