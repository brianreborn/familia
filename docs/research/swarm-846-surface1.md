# Better defaults: context-shift on every node, /tokenize-first, escalate only on context-size 4xx

Issue: https://github.com/brianreborn/familia/issues/846
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 14:07 PST
Approved-content-sha256: 4686758d782fffc0f8082e664bede23a4367643197b058a0219734d8a8cf929c

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

```markdown
# Issue #846: Better defaults for context-shift on every node

## Summary
The familia project needs to land remaining better-defaults work from the overflow review (PRs #839 findings F1-F4). All nodes must emit `--context-shift`, `--keep`, and `--cache-reuse` flags by default. No new branches should be opened; rebase or supersede existing PRs (#841, #845) instead.

## Approach
- **Default behavior**: Emit all three context management flags on every node startup (including qwen35 coder). A skip must be explicit and visible at startup if a model refuses the flags.
- **Token counting**: Always count tokens first via `/tokenize`. Only fit text if `chars/3` estimate says so; reject dense text that exceeds token capacity.
- **Escalation**: Retry or escalate only on context-size 4xx (exceed_context_size or equivalent). Other 4xx responses must not trigger overflow relay paths.
- **Registry integration**: Confirm registry path for llama-builds/b12844.json exists and flags are listed at the pin level.

## Files/Components Involved
- `src/main.cpp` / `config.h`: Add default flag emission logic
- `cli/parser.c`: Handle `--context-shift`, `--keep`, `--cache-reuse` arguments
- `registry/llama-builds/b12844.json`: Ensure flags are listed at pin level
- `src/node/context_manager.cpp`: Implement context-shift on every node

## Risks & Test Ideas
- **Risk**: Regressing existing overflow handling from PR #839 (64K context floor, SSE error path). Must not regress.
- **Test Idea**: Run acceptance tests against current HEAD; verify CI is green on exact HEAD.
- **Test Idea**: Check that a request with `chars/3` estimate fitting but `/tokenize` count failing still fits or rejects correctly.
- **Test Idea**: Verify non-context-size 4xx responses do not trigger overflow relay paths (no retry, no missed failure count).

## Open Questions
- What is the exact registry path for llama-builds/b12844.json?
- How should default coder argv be constructed when flags are enabled vs skipped?
- Is there a documented skip mechanism if a model refuses context-shift flags?
```

-- swarm/surface1
