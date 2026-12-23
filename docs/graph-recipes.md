# Graph recipes: which shape, which keys

Copyable, validated examples live in `examples/graphs/` (kept green by `tests/test_example_graphs.py`).
Validate any of them with `python3 scripts/validate_graph.py examples/graphs/<file>.yaml --no-files`
and preview what `familia start` would do with
`python3 scripts/start_graph.py --graph <file> --host h1 --dry-run --fleet`.

| Shape | Example | Keys that make it work | Routed by | Status today |
|---|---|---|---|---|
| 8600 GT decision | generated/graph-angel.yaml `decision` | model `smollm2-135m-q8`, runtime `llama-b13450-freebsd`, offload `cuda-sm11-ptx` ngl 99 main_gpu 1 | `scripts/generate_graph.py angel` | planned until the G84 context create succeeds |
| Single node | `single-node.yaml` | `nodes`, one `aliases` entry, `gateways` | `scripts/graph_router.py` (alias = model name); `router: false` -> green-roomz graph-proxy | works |
| Specialists fan-out | `fanout-specialists.yaml` | one alias per node | client picks alias; no auto-classifier | works (manual pick only) |
| Light -> heavy chain | `escalation-chain.yaml` | `escalates_to`, `escalation.mode` | `scripts/escalation_proxy.py` (`hermes.sh --escalate`) | suggest/auto works with mock upstreams; green-roomz hookup planned (#39) |
| Tools on a node | `explicit-tools.yaml` | `server_tools` (list or `all`), `tool_route` + `tool_capable: false` | llama-server `--tools`; nexus forward is PR #251 | transport works; model tool calls require the probe below |
| Two hosts | `two-host.yaml` | second host, runtime `hosts`, a non-local `transports` entry | each host's own `familia start` | per-host only; aliases to another host are omitted, never proxied |
| Fallback when a node is down | `fallback-list.yaml` | `aliases.<a>.node: [first, backup, ...]` | `scripts/graph_router.py` (the default gateway) | works; a node is skipped only when unreachable or 502/503 |
| Escalate light -> heavy | `escalation-chain.yaml` | `escalates_to` | escalation proxy falls back to the light node (tests/test_escalation_proxy.py) | unreachable targets are dropped; no target -> `decision: none` |
| Remote node in an alias | `two-host.yaml` + `remote: true` | `aliases.<a>.remote: true`, `hosts.<h>.addr`, node `bind` not loopback | `scripts/graph_router.py` | opt-in only; without all three the alias is omitted |
| Cascade council (A's reply -> B) | `councils.<c>: {mode: cascade, agents: [a, b]}` | each agent's `main` alias, in order | `scripts/graph_router.py` chain route named `<c>` | works when every agent's main alias is on the same local gateway, else `familia start` refuses |
| Qwen4-35B-A3B abliterated (direct build, or stock UD + LoRA bolt-on) | `qwen4-abliterated.yaml` | `models.<m>.ple` (separate shard 2), `models.<m>.loras: [{path, sha256?, scale?}]` -> `--ple`, `--lora` / `--lora-scaled PATH:SCALE`; download steps in the file header | `validate_graph.server_args` / `familia start` | nodes ship `planned` until the files are fetched; no automatic fetch pick yet |
| Classifier, chain, tool keys | `router/*.yaml` | graph_router routes file (below) | `scripts/graph_router.py` by hand | works; not expressible in graph.yaml yet |

## Gotchas the validator now warns about
- An alias to a node whose role (`nodes.<n>.role`, else the model role) is not chat, coder, general or reasoning (e.g. `vision`) validates but
  `familia start` refuses it. chat, coder, general and reasoning nodes are routed as chat.
- `tool_route` on a node that is itself tool-capable does nothing for tools; add `tool_capable: false`.

## Which gateway process `familia start` runs
- Default: `scripts/graph_router.py` on the gateway port for every gateway. `--dry-run` prints
  `via graph_router (caller auth: <key file>; /health public)`.
- `gateways.<g>.router: false`: green-roomz `graph-proxy` instead (dry-run: `via graph-proxy`), as long as every
  alias is one local node. Aliases with a fallback list or a remote member still need graph_router.
- Caller auth (everything except `/health`): `Authorization: Bearer <key>` or `X-Api-Key: <key>`, else 401.
  The key is the per-port instance key `~/.config/familia/instances/<port>/api-keys` (Windows: under `%APPDATA%`),
  created 0600 on first start and never rotated; unreadable -> the router refuses to start. On 9931 that is the
  file familia clients already read (`familia_auth.api_key()`), so they keep working. The caller key is never
  forwarded to nodes; tool nodes get their own key.
- Node servers follow the same rule (DESIGN.md Security, CFG-GRAPH-NODES-112): `validate_graph.py --args`
  always includes `--api-key-file`, tools or not. Auth is not a graph.yaml field. Localhost without a
  key is only for the named exceptions in DESIGN.md; a recipe or example graph must not assume an open
  listener. New graphs (including a protograph recipe when that skill lands, #399) start from this rule.
- The graph router sends each local node's key for every request. This is
  independent of `server_tools`; a runtime without built-in tools can still
  serve authenticated chat through the gateway. `server_tools` only declares
  the server tool registry and must not be used as an authentication signal.
- Down node: graph_router answers 503 within the 3 s connect bound (`FAMILIA_ROUTER_CONNECT_S`; a refused
  port measured 0.001 s on :9931). graph-proxy (`router: false`) retries ECONNREFUSED for 180 s before a 502
  (measured 181.4 s, green-roomz b2a8eac; fixed in its graph-proxy, not settable from the manifest).

## Tool-call protocol gate

`server_tools` exposes a server tool registry; it does not establish that the
loaded model can emit a structured tool call. Check the canonical gateway route
with a synthetic receipt tool before assigning tool-dependent work:

```sh
python3 scripts/probe_tool_roundtrip.py \
  --base-url http://127.0.0.1:18080 --model coder
```

The probe reads the caller key from that port's local instance file by default;
use `--api-key-file FILE` for an imported caller credential. It never prints the
key or model output. Exit 0 means the route emitted a structured call and used
the synthetic tool result; exit 2 means the model/protocol failed the round trip;
exit 3 means the request or configuration failed. The probe sends the key in an
Authorization header, so it never follows a redirect and refuses plain `http://`
to a non-loopback host (use `https://`, or `--allow-cleartext-http` to accept
the exposure). The probe does not execute a
host tool. Full dogfood acceptance also requires a harness to execute an
approved read-only tool and return its result through the same route. Keep
unverified routes available for chat, but exclude them from tool-dependent
swarm tasks.

## graph_router routes files (`examples/graphs/router/`)

```sh
python3 scripts/graph_router.py examples/graphs/router/fallback.yaml --check   # validate + print routes
python3 scripts/graph_router.py examples/graphs/router/fallback.yaml --port 9940
# key: first non-comment line of ~/.config/familia/instances/9940/api-keys
curl -s 127.0.0.1:9940/v1/chat/completions -H "Authorization: Bearer $KEY" \
  -d '{"model":"chat","messages":[{"role":"user","content":"hi"}]}'
```

```yaml
version: 1
graph: ../../../graph.yaml   # optional: node names resolve from graph.yaml; its aliases become routes
nodes:                       # name -> url, or a map
  a: http://127.0.0.1:8081
  t: {url: http://127.0.0.1:8082, tools: true}                       # sends t's own key
  r: {url: http://10.0.0.5:8080, remote: true, key_file: ~/.config/familia/remote-keys/r}
  e: {url: http://127.0.0.1:8083, kind: embedding}
routes:                      # omit entirely: every node is its own route
  single: a
  fallback: [a, t]                                  # or {fallback: [...]}
  chain: {chain: [a, {node: t, prompt: "fix: {input}"}, a]}
  ask: {router: a, routes: {code: t, far: r}, default: a}   # default optional
```

Defaults: `kind: chat`, `tools: false`, `remote: false`, router `slash: true`. A route may share a
name only with the node it targets. A chat + reasoning pair is just two routes (or two graph aliases).

| shape | what happens | refused with |
|---|---|---|
| single | forwards to the node | 503 unreachable/loading, 504 read timeout |
| fallback | tries in order; skips a node only if unreachable or 502/503 | 503 `no node reachable` + `tried[]`; a 4xx is returned from the node that sent it |
| chain | step N's reply is step N+1's user message (`prompt` wraps `{input}`) | 503/502 naming the step; `stream: true` streams only the final step (earlier steps run non-streamed) |
| router | `/label text` picks directly; else the router node must answer one exact label | unknown label without `default` -> 502; specialist down -> 503 |
| remote | any non-loopback url; requires `remote: true` | config error without it |
| tools | `Authorization: Bearer <node key>`: `key_file`, else the node port's instance key | 503 if no key; nothing is sent |
| remote + key | the bearer key travels over plain `http://` (L14, #304); startup prints a WARNING per such node | warning only; tunnel it (SSH) or keep the node loopback |

Always: no/wrong caller key -> 401; unknown route -> 404 listing routes; chat vs embeddings
mismatch -> 400; a graph alias to a planned or slash-only node -> 409 naming the node. Replies carry
`X-Familia-Route` and `X-Familia-Node`; chains add `X-Familia-Chain`, routers `X-Familia-Route-Label`.
Timeouts: `FAMILIA_ROUTER_CONNECT_S` (3), `FAMILIA_ROUTER_TIMEOUT_S` (600). Binds 127.0.0.1 only.

Upstream read timeout from the config file: set `options.router.upstream_timeout_s`
in the host graph. start_graph copies it into the generated routes config as the
top-level key `upstream_timeout_s`, which the router reads at startup. A routes
config given to graph_router.py by hand can carry the same key. Precedence: the
config key, then the deprecated environment variable `FAMILIA_ROUTER_TIMEOUT_S`,
then 600 s. Slow hosts (for example a CPU-only thinking coder) can need 1800.

    options:
      router:
        upstream_timeout_s: 1800


### Agentic nodes: `agent_loop` (server-side tool loop)

A llama-server started with `--tools` only lists and runs its Server Tools; a plain client (curl,
Talk, the Green-Roomz gateway) gets raw `tool_calls` nobody executes. Set `agent_loop` on a node in
the routes file and graph_router runs the loop itself (`scripts/tool_loop.py`):

```yaml
nodes:
  coder:
    agent_loop:
      allow: [read_file, grep_search]   # required, explicit names; "all" is refused
      max_iterations: 4                 # tool rounds, 1..8 (default 4); then one final call without tools
      result_chars: 8000                # per tool result fed back, 256..65536 (default 8000)
```

- Offered and executed: only names in `allow` that the node lists as type `server`. Any other
  name, bad arguments or a tool failure is sent back to the model as the tool result, never run.
- Loopback chat nodes only (config error otherwise); uses the node's own key like `tools: true`.
- A client that sends its own `tools`/`functions`, or `tool_choice: "none"`, is passed through
  untouched (it runs its own loop). The router's classifier call never gets tools.
- `stream: true` gets the final answer as SSE after the loop. Replies carry `X-Familia-Tool-Loop`
  (`final`, `capped`, `no-tools`, `tools-unavailable`, `upstream-error`, `bad-reply`, `loop`),
  `X-Familia-Tool-Iterations` and `X-Familia-Tool-Calls`.
- If the node drops after a tool has run, the route answers 502 instead of re-running on a fallback.
- Loop guard (`scripts/loop_guard.py`): tool rounds are capped at 8 and a tool-offering call asks
  for at most 2048 completion tokens (the final answer keeps the client's `max_tokens`). A reply
  that repeats a 40+ char span 3 times in its last 1500 chars (answer or `reasoning_content`), or
  the 3rd identical tool call (same name and args) in a row, aborts the round; the call is not run.
  The round is retried once per request with the DRY sampler (`dry_multiplier`, `dry_base`,
  `dry_allowed_length`, `dry_penalty_last_n`); a second trip answers 502 with
  `X-Familia-Tool-Loop: loop` and no partial text. No other sampler field is ever added by the router.

## Pair mode (#980)

`routes: {code: {pair: {model: m, max_rounds: 3}}}` (or `mode: pair` on a graph node, giving route
`<node>.pair`): one model, a writer (thinking off) and a reviewer (thinking on, per request via
`chat_template_kwargs.enable_thinking`). Roles are a list (`roles: [{name, count, thinking, sampling,
system, max_rounds}]`); only one writer and one reviewer for now. The router plans the topology from the
graph: `single` (one host, `-np 2`), `split` (two linked hosts), or `best-fit`; it re-plans when a host
drops out. Both roles read one shared transcript; each reply (content and reasoning) passes verbatim.
Reviewer default: `max_tokens: 4096` (serve it with `--reasoning-budget 2048`). If its reasoning hits the cap, only its verdict is passed on; with no verdict the writer's answer is returned (`X-Familia-Pair-Note`). `python3 scripts/pair_mode.py graph.yaml --model m` prints the plan. Reply headers:
`X-Familia-Pair-Topology`, `X-Familia-Pair-Rounds`, `X-Familia-Pair-Approved`.

## Not available yet (SPEC in docs/config/routing-spec.md)
- Alias policies other than ordered fallback (`competing | tandem | escalate`), CFG-SPEC-ALIAS-001.
  An ordered list (= `first-active`) works today.
- Classifier routes and chains declared in graph.yaml (use a router/ routes file).
- Streaming through chain/router routes.
- `councils: mode: quorum` validates but nothing runs it.

The 340.108 kernel module patch for this shape is [freebsd15-kmod.patch](https://github.com/brianreborn/angel-freebsd/blob/master/Projects/cuda-8600gt/freebsd15-kmod.patch) in brianreborn/angel-freebsd.
