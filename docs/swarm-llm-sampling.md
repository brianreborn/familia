# swarm-pull local model: sampler, thinking and loop guard

Why: LFM3 looped when swarm-pull forced `temperature: 0.3` and
`enable_thinking=true` while the server ran `--reasoning-budget 0`. The server
(or the GGUF's embedded sampling keys, or the model card recipe in the
registry) now owns the sampler. Research: the LFM3 loop board (rank 1-3).

## Sampler

swarm-pull sends no `temperature`, `top_p`, `top_k`, `min_p` or
`repeat_penalty`, and the llama-cli path passes no `--temp`. Set one only when
you mean to override the server:

| variable | request field | llama-cli flag |
|---|---|---|
| `SWARM_MODEL_TEMPERATURE` | `temperature` | `--temp` |
| `SWARM_MODEL_TOP_P` | `top_p` | `--top-p` |
| `SWARM_MODEL_TOP_K` | `top_k` | `--top-k` |
| `SWARM_MODEL_MIN_P` | `min_p` | `--min-p` |
| `SWARM_MODEL_REPEAT_PENALTY` | `repeat_penalty` | `--repeat-penalty` |

Non-numeric values are ignored. The only sampler fields swarm-pull adds by
itself are the DRY fields on the loop-guard retry below.

Server side, LFM3 text should run the vendor recipe (`--jinja --temp 0.1
--top-k 50 --top-p 1.0 --min-p 0.0 --repeat-penalty 1.1 --repeat-last-n 64`),
f16 K/V cache, and no `--reasoning-budget`. Those flags live in the install
catalog and serve scripts, not here.

## Thinking, per role

`SWARM_MODEL_THINK_MODE` = `server` (default) | `on` | `off`.

| mode | wire (`chat_template_kwargs`) | prompt | use when |
|---|---|---|---|
| `server` | nothing sent | no `<think>` request | default; server flags and chat template decide |
| `on` | `enable_thinking: true` | asks for a `<think>` block | server has no reasoning budget cap |
| `off` | `enable_thinking: false` | no `<think>` request | server is `--reasoning off` or `--reasoning-budget 0` and you want it explicit |

Role mapping (all swarm-pull roles share one mode; medium/high effort still
pass `thinking=True`, which only widens the token budget unless mode is `on`):

| role | default | notes |
|---|---|---|
| draft / critique / refine (work) | server | same mode on all three passes |
| triage, review | server | same |
| loop-guard retry | unchanged | adds DRY only; never flips thinking |
| tool turns (`run_tool_loop`) | server | caller's chat function decides |
| vision (VL) | server | a server with `--reasoning off` is consistent |
| audio | n/a | no thinking |

Never use `on` against a server started with `--reasoning-budget 0`.

## Loop guard

- Text: abort when a span of 40 or more chars occurs 3 times, without
  overlap, inside the last 1500 chars. Checked on the answer text and on
  `reasoning_content` separately. Cost is O(chunk) per streamed chunk; memory
  is bounded by the window. Whitespace-only spans are ignored.
- Tool calls: abort on the 3rd identical call in a row (same name, same
  canonical JSON args).
- On abort: retry once with DRY (`dry_multiplier 0.8`, `dry_base 1.75`,
  `dry_allowed_length 3`, `dry_penalty_last_n 512`), then fail cleanly with
  `DraftRejected("loop")`. Nothing partial is posted.
- Caps (`run_tool_loop`): 8 tool rounds, tool-turn `max_tokens` 2048. A caller
  can ask for less, never more.
- llama-cli has no stream; the finished text is checked, then retried once
  with the DRY flags.
- swarm-pull itself has no tool loop today; `run_tool_loop` is the bounded
  helper for agentic callers.

Fixtures: `tests/fixtures/lfm3_loop/` holds the request before the change and
after it, and a synthetic looping stream (no real captured transcript exists
yet).
