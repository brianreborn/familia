# Router R&D findings (#199)

Status: catalogue + offline test suite, 2026-10-30 (PT). Tests/plans only; no product code changed.
Suite: `tests/test_router_199.py` (fake loopback node servers + a fake gateway that serves the exact
manifest `scripts/start_graph.py` builds for green-roomz graph-proxy). Known no-op cases are
`xfail(strict=True)` with `#199` in the reason, so a fix turns them XPASS and the marker must be removed.
Hosts are graph.yaml keys only; no addresses, logins, ports or keys.

Run: `python3 -m pytest -q tests/test_router_199.py -rxX` → **8 passed, 18 xfailed**.

## 1. Expected routing per node TYPE (host = placement only)

| Request type (alias/model) | Must land on | Fallback | Never |
|---|---|---|---|
| `chat` | active node, role chat | none (refuse) | coder/decision |
| `coder` | active node, role coder (any engine; #150 instances by policy) | none | chat-only node |
| `general` | role general | role chat | coder (today it does) |
| `decision` | role decision (light, small) | none | heavy nodes |
| `reasoning` | role reasoning | none (refuse) | default node |
| `embed` | role embed with `--embeddings` | none | chat nodes |
| `guardian` / `pentest` | role guardian/pentest, launch-test-only | refuse loudly | any other |
| unknown | refuse (404) | — | silent default |

#150: a role alias may target ≥2 same-role instances (different engines); routing picks per
policy (competing / tandem / specialized / escalate). Matches the #119 suite's `multi_engine` tasks.

## 2. No-op catalogue

| # | Case (shape) | Expected | Actual | Root cause |
|---|---|---|---|---|
| 1 | graph mode, gateway host, `model=general` | general/chat node | coder node | `graph.yaml` aliases.general → coder (~l.927) |
| 2 | graph mode, gateway host, `model=chat` | chat node | 404 (no alias, no active chat node) | graph.yaml (angel-chat planned; phone8-general planned) |
| 3 | graph mode, `model=decision` | decision node | unroutable; graph-proxy refuses role | `scripts/start_graph.py:168-172` (only chat+embed) |
| 4 | alias → planned node (`safe-build`, `guardian`, `pentest`, `defender`) | route or loud error | silently omitted, warn only | `scripts/start_graph.py:147-149` |
| 5 | host with active nodes but no gateway (`box`, `angel`) | type routing | port-only; no router at all | graph.yaml gateways (one, on miryam) |
| 6 | hermes graph mode (agents hermes, hermes-lab) | per-task type routing | main+auxiliary pinned to one alias (`coder`) | graph.yaml agents.*.aliases; `scripts/hermes_harness.py:230` (owns `smart_model_routing`), `:488-500` |
| 7 | hermes single mode `--model NODE` | that node | that node (by design, no router) | `scripts/hermes_modes.py:8-10` — OK |
| 8 | escalation proxy auto-on for graph mode | proxy when main can escalate | never: main node `coder` has no `escalates_to` | `scripts/hermes_modes.py:218-221` + graph.yaml |
| 9 | escalation anywhere | ≥1 active escalating node | only planned nodes escalate | graph.yaml (qodesh-smol-cpu, miryam-gpu-decision planned) |
| 10 | escalation proxy `--escalate` with stuck signal | suggest/auto | suggest — OK | `scripts/escalation.py:160` |
| 11 | #150 two coder engines on one host | both reachable by role | alias is 1:1 → second instance unreachable by role | `scripts/graph_types.py` aliases (`node` ref single) |
| 12 | self-launched llama-server (installer `familia-start` / Termux launcher) | joins graph routing | standalone, single model, no alias, no gateway | `install/linux/install.sh:281`, `install/termux/install.sh:225` |
| 13 | code-bootstraps router mode (`start.sh --bootstrap`, models-preset.ini) | per-role model | not verified offline (pinned repo not checked out here); proto_chat treats router as 1 model | `scripts/proto_chat.sh:203-243`; see code-bootstraps-llama.cpp#26 |

**13 cases, 9 no-op** (1-6, 8, 9, 11; plus 12 is routing-absent by design and 13 unverified).

## 3. `--tools` on llama-server launch paths

`--tools` is only emitted when a node sets `server_tools` (`scripts/validate_graph.py:418-423`).

| Path | Explicit `--tools`? |
|---|---|
| `serve.sh` / `start_graph.py` → `validate_graph.py --args` for **angel-coder** | yes (`all`) |
| same, for **coder, embed, box-coder, box-decision, qodesh-resident** (all other active llama-server nodes) | **no** |
| `install/linux/install.sh:281` familia-start exec (also the systemd unit) | **no** |
| `install/termux/install.sh:225` launcher | **no** |
| `scripts/serve.sh` CPU fallback re-exec | inherits node args (same as above) |
| `scripts/launch_matrix.py`, `scripts/perf/spec_bench.py` (bench only) | no (bench; acceptable but should be explicit `--tools` none/"" when supported) |
| code-bootstraps router + children | not checked here (pinned repo; router-child-no-tools patch was dropped per #199) |

Note: for `embed` an explicit empty/none tools setting is the right answer, not `all`.

## 4. Hook into #119

These cases are routing acceptance for #119 (`docs/testing/task-suite-acceptance.md`): a router or
alias change is a radical change; the strict xfails must flip to pass before promotion.

## 5. Status update (slice 1, router layer)

`scripts/graph_router.py` (the gateway behind `familia router`) now routes a graph without aliases
for every node and TYPE (suite: `tests/test_router_199_graph_router.py`). Rules, only when the config
declares no `routes:` of its own:

- a route named like each routable node that no alias targets;
- a route named like each TYPE (role) for its routable nodes: a `fallback` list when there are
  several same-kind nodes (#150: first reachable answers, so every engine of a role stays reachable);
- explicit aliases, routes and refusals always win a name; slash-only TYPEs and planned nodes are
  never routed; a node whose tool grant exceeds read-only is refused (409, with how to enable it) unless `allow_elevated_tools` is on (section 6) or an
  operator routes it explicitly.

| Case | Status after slice 1 |
|---|---|
| 2 `chat`, 3 `decision` (router layer) | fixed in graph_router (no alias needed); graph-proxy in `start_graph.py` still refuses `decision` |
| 4 alias to planned node | graph_router already answers 409 loudly; graph-proxy omission in `start_graph.py:147` open |
| 5 host with active nodes, no gateway alias | fixed in graph_router (node-name + TYPE routes); the manifest/gateway in `graph.yaml` open |
| 11 #150 two same-role engines | fixed in graph_router (fallback by role); graph alias schema 1:1 open |
| alias refused on this host (target on another host) | falls back to a local node of the same TYPE (owner decision above); 409 only when none is eligible |
| `--tools` on graph-launched nodes | not a gap: `validate_graph.tool_policy` grants per TYPE (read-only default, none for decision/embed/guardian); the stale `server_tools` xfails are replaced by a policy test |

Still open (files changing in other PRs, deliberately untouched): cases 1, 6, 8, 9 (`graph.yaml`
aliases/escalation), graph-proxy `decision`/planned handling and manifest (`start_graph.py`),
code-bootstraps router and
children (case 13).

Decided (owner, 2026-12-06): an alias refused on this host because its target runs on another host
falls back to an active local node of the same TYPE and kind (host is placement only). Never to a
guardian/pentest/defender or planned node, never to a node whose tool grant exceeds the alias target's.
The 409 stays only when no eligible local node exists. Which node served is in `X-Familia-Node`, in
`/v1/models` (`familia.fallback_for`) and in the router log at startup. Installer launchers
(`familia-start` on Linux and Termux) now pass the same explicit read-only `--tools` grant graph launches
get, through the `tools_persist.py` hook that runs before exec: `FAMILIA_NODE_TYPE`
picks the TYPE; chat/coder/general/reasoning get read-only on a loopback bind. Unset, empty,
decision/embed/guardian and unknown TYPEs get no tools (security review N1: the standalone launcher
cannot tell what model `FAMILIA_MODEL` points at, so there is no default TYPE; it prints a hint naming
the variable). Set `FAMILIA_NODE_TYPE=chat` next to `FAMILIA_MODEL` to get the read-only grant.
`--tools none` opts out and is remembered.

## 6. Elevated-tool nodes: explicit opt-in (`allow_elevated_tools`)

Nodes whose tool grant goes beyond read-only (server_tools `all`, or any tool that can run commands or
write files) are refused (409) by the implicit routes by default. The owner's rule: allow them only by an
explicit menu option with ample warning. Setting `allow_elevated_tools`, on when any of:

- the file `${XDG_CONFIG_HOME:-~/.config}/familia/allow_elevated_tools` exists (the menu writes it, mode 0600);
- `FAMILIA_ALLOW_ELEVATED_TOOLS=1` in the environment;
- `allow_elevated_tools: true` (boolean) in routes.yaml.

Menu entry (key `adv.router-elevated-tools`, runs `python3 scripts/elevated_tools.py toggle`):

- label: `Router: allow nodes with elevated tools (off by default; asks for confirmation)`
- warning shown before enabling (exact text, `scripts/elevated_tools.py` `WARNING`):

```
WARNING: ELEVATED TOOLS.
Some nodes are launched with tools that can RUN COMMANDS or WRITE FILES on this host.
If you turn this on, the router will route requests to those nodes.
Anything that can reach the router with a valid key, and any text a model reads, can then
trigger those tools on this host. Only turn this on for a host and network you fully trust.
It is off by default and stays off until you confirm here.
```

- confirmation: type `ENABLE` exactly at a real terminal; anything else cancels; no bypass flag; no terminal means nothing changes.
- while on, every router start and every route compile logs a loud `WARNING: allow_elevated_tools is ON ...`
  and each elevated node routed is listed. It never widens an alias fallback past the alias's own grant.
- an elevated node is routed by its own node name only. It is never part of a TYPE route or its failover
  list, so a read-only node going down can never be answered by an exec-capable one (Systems review R2).
- the 409 for a refused node says how to enable it and that the tools can run commands or write files.

## 7. Implicit routes need a known host

Implicit TYPE and node routes are compiled only when the router knows which graph host it runs on
(`host:` in the routes config, or `--host-id`). With no host, every node would be mapped to one loopback
address and a TYPE route could span hosts, answered by whatever unrelated server owns that port. In that
case the router logs `implicit TYPE/node routes skipped: this host is unknown ...` and routes only the
graph's explicit aliases (and the old one-route-per-node default when there are none) (Systems review R1).
