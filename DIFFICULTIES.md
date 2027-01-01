# Sprint difficulties

- Callo stays on think budget 0. Its own budget-64 self-test warns that the
  rendered prompt diverges at the tail `\n</think>`. Requests that ask for a
  think budget can be read from the wrong place. Budget 0 passed its self-tests.
- The published Nail think profile is for UD-Q4_K_M. It is not loaded on UD-IQ2_S.
- `text_roles` cannot include `vision`. The allowed views are chat, general,
  coder, and reasoning. Image requests work because the projector is on the
  launch, not because of a text-role view.
- llama-server MCP is stdio only. The HTTP listener on 8765 is for the
  browser. The next launch spawns `zword-mcp` from `PATH` via
  `config/mcp/zword.json`, which has no bearer token. The path is relative
  to the directory `serve.sh` is started in.


- `./familia help` cannot currently render because `familia-menu.sh` depends on
  `awk`, which is not installed or not on `PATH` in this environment. The
  documented CLI path is therefore blocked until the runtime dependency is
  restored or the supported fallback is identified.
- The running graph was launched from `/home/green/brianreborn/familia`, while
  this checkout is `/usr/home/green/brianreborn/familia-0.6.0/src/familia`.
  The relationship between those paths must be established before changing the
  active model configuration.
- The supported graph inspection commands currently stop on a syntax error in
  `scripts/security_levels.py`, so the repository cannot render `coder`
  parameters or complete `model check` until that parser error is resolved.
- The requested `UD_IQ2S` spelling does not match the repository's quantization
  naming or the Hugging Face repository layout. The available artifact is
  named `UD-IQ2_S` and is a two-part split GGUF; the fetch command rejected the
  requested spelling before downloading.
- The first full fetch stalled before creating a weight file, despite the
  Hugging Face endpoint returning a redirect. It was stopped so the companion
  projector requirement could be integrated and the transfer retried cleanly.
- The resumed fetch stopped with `No space left on device` while writing the
  first IQ2_S shard. The target filesystem needs cleanup or more capacity before
  the 26.44 GB required artifact set can be downloaded.
- The storage helper mirrored the full `.local/share/gguf/hf-meta` path below
  the `/hvvram` models root, producing unnecessarily deep paths. The helper now
  maps new HF downloads beneath `/hvvram/models/familia/models/hf-meta`; existing
  model files and symlinks are left untouched.
- The first actual `freebsd-coder` start used an equals-form chat-template kwargs
  argument that b12977 rejected. It was changed to the repository's established
  separate flag-and-JSON argument form before retry.
- A 32-token text completion was not received within 180 seconds on the CPU-only
  host. The server and mmproj loaded, but generation timing remains unmeasured and
  should not be reported as a passing quality or performance result.
- The server now includes `--image-min-tokens 1024`, derived from the base model
  card/runtime warning, and the direct split-GGUF registration smoke test confirmed
  that both shards are recorded in the manifest entry.
- The initial 256 MiB prompt cache was too small for this host. Prompt-cache sizing
  now derives from measured host RAM: Angel's 24 GiB host profile gets 4096 MiB.
  The model's final launch uses `-cmoe`, 512 batch/ubatch, 4 threads, 2 unified
  slots, and 131072 tokens per slot. The first 180-token prompt still took about
  187 seconds; generation timing remains host/model-data, not card benchmark data.
- The previous launch used one slot, 2 threads, 2048 MiB prompt cache, and
  separate/unified-off KV behavior. The tuned launch now uses 2 slots, 4 threads,
  131072 tokens per slot with a unified 262144-token pool, 4096 MiB prompt cache,
  512-token batches, CPU-MoE retention, and 2 HTTP threads.
- The formal opt-in `tests/test_e2e_model_answers.py` UAT passed after the fixture
  was corrected to use the registered 1M native context, 262K test context,
  Angel-sized 24 GiB host profile, 131072 per-slot unified KV, mmap, and matching
  agent context. The test started 2 slots, routed through Green-Roomz, received
  an authenticated PONG reply with `finish_reason=stop`, and passed in 499.69s.
- Two malformed/empty-JSON attempts produced HTTP 400 parse errors before model
  execution. The valid 32x32 vision probes used a data URL and
  `chat_template_kwargs.enable_thinking=false`, but both timed out after 300
  seconds and llama.cpp canceled the image tasks. No vision correctness result
  is claimed from those runs.
- The corrected streaming letter-vision request processed 185 prompt tokens,
  including image and text content, then was canceled by the 600-second client
  timeout before generation. The server log shows no JSON parse error for this
  request; the earlier HTTP 400 errors came from malformed/empty payload probes.
- MTP initialized against the target GGUF and emitted the speculative slot, but
  the final 30-minute letter-vision probe processed 185 prompt tokens and decoded
  0 tokens. MTP remains planned, not active, until the runtime produces a verified
  next-token result on this host.
- Vision returns a token when embedded MTP is left off. A 32x32 red PNG
  ("What is the dominant color? Answer with one word.") finished in 63s on
  the rebuilt server (commit d8bd163ad): 199 prompt tokens, completion
  "red", finish_reason stop. The mmproj is loaded. Grounding at
  --image-min-tokens 1024 is still untested. The draft-skip path was not
  exercised because this launch did not enable draft-mtp.
- Llama Chat left `ui_agent` false while `--tools all` was already on the
  server argv. b12977 enables agent mode in the UI only with `--ui-agent`
  (or `--agent`). A tools grant other than none now also passes `--ui-agent`.
  The coder on port 18200 was restarted from this checkout. `/props` now
  reports `ui_agent: true` with two slots. Vision is still false.
- Callo 0.3.2 is installed at `/tmp/callo-venv` (not on the default `PATH`).
  Attach mode also wants `--no-cache-idle-slots` and `--slot-save-path`.
  Those are now on the Nail model (`extra_args`) and `freebsd-coder`
  (`slot_save: true`). The process that just came up does not have them
  yet. The published think profile is for UD-Q4_K_M, and Callo refuses it
  on UD-IQ2_S, so it is not wired in.
