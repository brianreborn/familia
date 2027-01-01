# Oversized prompts: read in chunks, not cut

When a request does not fit the routed node's context window (`context_tokens`, from the graph
`ctx / parallel` or routes.yaml), the graph router reads the input in chunks on that same node
before the #839/#845 window runs. Code: `scripts/context_chunker.py`, wired in
`graph_router._chunk_input`. Tests: `tests/test_context_chunking.py`.

| Situation | main before | now |
|---|---|---|
| Last user message larger than the window | 400 `exceed_context_size_error` | read in chunks (map), notes merged (reduce) until they fit; the message head and tail stay verbatim |
| Tool output in the last turn too large | middle-cut with a nonce marker | read in chunks; falls back to the cut if chunking fails |
| Old history must leave the window | oldest turns dropped | dropped turns summarized into a carry on the system prompt; falls back to the plain drop if that fails |
| Fits, or only `max_tokens` needs a clamp | unchanged | unchanged (no extra calls) |

Sizes come from the node's `/tokenize` (UTF-8 bytes/2 when it is down). Chunk reads are
non-streamed, `temperature 0`, `cache_prompt false`, no tools, and each one fits the window. The
final answer streams exactly as before. `X-Familia-Context-Warning` lists what was read and how
many model calls it took.

Refused with 400 `exceed_context_size_error` plus a `reason` only when chunking is impossible:

- `window_too_small`: no room for one chunk plus its instructions and reply.
- `system_too_large`: the system messages alone fill the window.
- `not_text`: the oversized content has image or audio parts.
- `max_calls`: more than `FAMILIA_CHUNK_MAX_CALLS` (default 48) reads would be needed; checked before any read.
- `no_convergence`: merged notes stopped shrinking.
- `chunk_read_failed`: the node refused a chunk read (a down node raises the usual fallback skip).

Off switches: `FAMILIA_ROUTER_CHUNKING=0` for the process, or `chunking: false` on a node.
