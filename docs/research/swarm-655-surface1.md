# rt-idea: measure FP8 KV cache (llama.cpp #28392) and add KV dtype to #319 header

Issue: https://github.com/brianreborn/familia/issues/655
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 14:50 PST
Approved-content-sha256: 9936f1c3bd63e31e0295f10e383697fa2df25bf84eacedb58c0fd150f04fa052

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

```markdown
# Work Note - Issue #655

## (a) What the issue asks
The goal is to measure the performance and memory footprint of FP8 KV cache introduced in upstream llama.cpp PR #28392, alongside updating the header definitions related to `#319` to explicitly record this dtype information. This involves verifying that the new implementation does not introduce regressions or unexpected behavior compared to existing implementations (FP16).

## (b) Proposed approach and files/components
- **Measurement:** Run benchmarking scripts on the CPU backend to compare memory usage and throughput between FP8 and FP16 configurations.
- **Header Update:** Modify header definitions in `#319` to include a field for KV dtype information.
- **Import Logic:** Ensure import logic enforces type safety, specifically refusing to mix FP8/FP16 at the import stage.
- **Support Check:** Verify FreeBSD and Android support before defaulting per-host configurations.

## (c) Risks and test ideas
- **Risk:** Precision loss in FP8 may affect model accuracy compared to FP16.
- **Test Idea:** Run a small benchmark on CPU backend with both FP8 and FP16, measure latency and memory footprint.
- **Risk:** Import logic might reject valid configurations incorrectly if not tested thoroughly.
- **Test Idea:** Create test cases for specific dtype combinations (FP8 + per-tensor scales) to ensure the import logic handles them correctly without crashing or silently failing.

## (d) Open questions
- What is the exact commit hash required for testing? (Currently unknown).
- Does the header field name need to be updated in `#319` specifically, or can it be added via a separate configuration file?
- Are there specific constraints on per-tensor scales that must be enforced during import?
```

-- swarm/surface1
