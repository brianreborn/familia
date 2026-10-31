# Graph recipes: which shape, which keys

Copyable, validated examples live in `examples/graphs/` (kept green by `tests/test_example_graphs.py`).
Validate any of them with `python3 scripts/validate_graph.py examples/graphs/<file>.yaml --no-files`
and preview what `familia start` would do with
`python3 scripts/start_graph.py --graph <file> --host h1 --dry-run --fleet`.

| Shape | Example | Keys that make it work | Routed by | Status today |
|---|---|---|---|---|
| Single node | `single-node.yaml` | `nodes`, one `aliases` entry, `gateways` | green-roomz graph-proxy (alias = model name) | works |
| Specialists fan-out | `fanout-specialists.yaml` | one alias per node | client picks alias; no auto-classifier | works (manual pick only) |
| Light -> heavy chain | `escalation-chain.yaml` | `escalates_to`, `escalation.mode` | `scripts/escalation_proxy.py` (`hermes.sh --escalate`) | suggest/auto works with mock upstreams; green-roomz hookup planned (#39) |
| Tools on a node | `explicit-tools.yaml` | `server_tools` (list or `all`), `tool_route` + `tool_capable: false` | llama-server `--tools`; nexus forward is PR #251 | works; set `server_tools` explicitly (#264 changes the implicit default to read-only) |
| Two hosts | `two-host.yaml` | second host, runtime `hosts`, a non-local `transports` entry | each host's own `familia start` | per-host only; aliases to another host are omitted, never proxied |
| Fallback when a node is down | `escalation-chain.yaml` | `escalates_to` | escalation proxy falls back to the light node (tests/test_escalation_proxy.py) | unreachable targets are dropped; no target -> `decision: none` |

## Gotchas the validator now warns about
- An alias to a node whose role (`nodes.<n>.role`, else the model role) is not chat, coder, general or reasoning (e.g. `vision`) validates but
  `familia start` refuses it. chat, coder, general and reasoning nodes are routed as chat.
- `tool_route` on a node that is itself tool-capable does nothing for tools; add `tool_capable: false`.

## Not available yet (SPEC in docs/config/routing-spec.md)
- An alias naming several nodes with a policy (`competing | tandem | escalate | first-active`), CFG-SPEC-ALIAS-001.
- A pipeline (output of node A fed to node B). `councils: mode: cascade` validates but nothing runs it.

## Graph UI: `familia graph show|validate|hosts|nodes|routes|plan|start|status|stop|set|ui`

`scripts/graph_ui.py` puts a command-line and an interactive face on any graph file. It reuses
`validate_graph` (load, validate, `tool_route`, `explain`), `start_graph` (`local_topology`,
`--dry-run`) and `familia_yaml` (comment-safe edits); it has no extra dependencies.

```sh
familia graph show   examples/graphs/unencumbered.yaml          # ASCII network view
familia graph show   examples/graphs/unencumbered.yaml --json   # same data as JSON
familia graph validate examples/graphs/unencumbered.yaml        # --no-files by default; --files checks GGUFs
familia graph hosts|nodes|routes|plan examples/graphs/unencumbered.yaml [--json]
familia graph start  examples/graphs/unencumbered.yaml [--host H]   # DRY RUN per host (default)
familia graph start  examples/graphs/unencumbered.yaml --host angel --launch   # really starts, on THIS machine
familia graph status examples/graphs/unencumbered.yaml --host angel # /health of local nodes; remote rows say skip
familia graph stop   examples/graphs/unencumbered.yaml --host angel [--yes]  # lists local llama-server; --yes SIGTERMs
familia graph set    examples/graphs/unencumbered.yaml --node math --host angel [--write]
familia graph set    examples/graphs/unencumbered.yaml --node math --alias tools=toolbox | --alias-target secops=math
familia graph ui     examples/graphs/unencumbered.yaml          # interactive menu (also menu item adv.graph-ui)
```

`show` draws each host as a box (gateway first, then nodes with size, port and extra aliases;
`*` = fans out via `escalates_to`, `T` = tool-capable), then the router fan-out with each hop marked
`local`, `=ssh=` (a declared `transports:` ssh link) or `NO LINK`, then the ssh links and tool routes.
RAM shows `est n/a` unless the GGUFs are present (the estimate is validate_graph's, not a measurement).

`set` (and the interactive edit) changes one node's `host`, renames an alias, or points an alias at
another node, then re-runs `validate` and `validate_transports` on the edited text; an invalid result
is refused. It prints the diff and writes only with `--write` (interactive: after `y`).
`start` never launches without `--launch --host H`; `familia graph edit` stays modify_graph's model assign.

The interactive `ui` is a plain numbered prompt: 1 diagram, 2 hosts, 3 nodes, 4 node detail
(+ `explain`), 5 routes, 6 validate, 7 move a node to another host, 8 rename an alias, 9 point an alias
at a node, p plan, s dry-run start, q quit.
