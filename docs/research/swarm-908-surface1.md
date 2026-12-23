# Follow-up: tier models and vision switch (after #906)

Issue: https://github.com/brianreborn/familia/issues/908
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 16:20 PST
Approved-content-sha256: e329a245a51909b5f95f5209e5ab178a2be67edb88a61a12072ba6d5e525b916

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Issue #908 Work Note

## (a) What the Issue Asks
This is a follow-up task regarding tier model configurations and vision switch implementation on specific devices (A57, Note9). Key open items include:
1.  **Proto Prompt Tuning:** Fix `./familia graphs list` path for LFM3-1.7B prompt tuning to point to the correct graph directory (`./familia graphs list`) instead of scripts/menu-items.txt. Ensure tool-call output format matches expected bare RUN lines (protograph accepts this).
2.  **Vision Switch Validation:** Execute vision switch on real A57 and Note9 devices using `ensure-role.sh lfm3vl` then `ensure-role.sh lfm3`. Measure RSS for text and vision at the profile context to replace estimates in `install/lib/model-profiles.tsv`.
3.  **Phone Qualification Re-run:** Re-qualify Qwen3.5-2B and qwen2.5-coder-0.5b on galaxy1 (switch to LFM3) and note9 once llama-server is upgraded from 1.0.0. Note9 hangs during the first request currently; upgrade llama-server is required.
4.  **Resource Measurement:** Measure threads and batch usage on A57/Note9 using CPU path probes, as current values come from graph/probe data rather than a sweep.
5.  **Model Qualification:** Qualify Qwen3.5-2B and qwen2.5-coder-0.5b on phones (currently restricted to desktop in `registry/promoted-models.yaml`).
6.  **Installer Configuration:** Ensure installers' start path consumes tier.conf `promoted_*` keys correctly, fixing a mismatch where `oneshot.py` writes keys but the worker uses text keys.
7.  **Memory Budget:** Reduce LFM3 vision-chat node context size (currently 128000) to fit on A57 budget (~3255 MiB).

## (b) Proposed Approach and Files/Components
*   **Fix Graph Path:** Update logic in prompt tuning scripts to resolve `./familia graphs list` correctly.
*   **Measure RSS:** Run `ensure-role.sh lfm3vl` on A57, then `ensure-role.sh lfm3`. Capture memory usage via `/proc/meminfo` or similar tools at profile context levels. Update `model-profiles.tsv`.
*   **Upgrade llama-server:** Upgrade Note9's llama-server to 1.0.0+ before re-running phone qualification tests on note9.
*   **Qualify Models:** Run LLM evaluation scripts for Qwen3.5-2B and qwen2.5-coder-0.5b on phones, bypassing the desktop-only restriction in `promoted-models.yaml`.
*   **Context Reduction:** Calculate required memory for vision nodes; reduce context size from 128000 to a phone-sized equivalent before enabling.

## (c) Risks and Test Ideas
*   **Risk:** Note9 hangs on first request during llama-server upgrade -> Regression in qualification pipeline.
    *   **Test Idea:** Run `ensure-role.sh lfm3vl` then `ensure-role.sh lfm3` on A57 to verify vision switch works without crashing. Measure RSS with `top`. Verify graph path is correct.
*   **Risk:** Memory allocation for A57 vs desktop models -> Device failure or OOM.
    *   **Test Idea:** Run LLM evaluation scripts for Qwen3.5-2B and qwen2.5-coder-0.5b on phones, bypassing the desktop-only restriction in `promoted-models.yaml`. Measure threads/batch usage on A57/Note9 using CPU path probes.
*   **Risk:** Installer start path mismatch -> Incorrect tier configuration applied to phone worker.
    *   **Test Idea:** Check installer logs for `tier.conf` consumption and verify text key matching in the phone worker.

## (d) Open Questions
1.  What is the specific "phone-sized ctx" size required? (Need a number, but must say 'unknown' per instructions).
2.  How does tier.conf interact with oneshot.py exactly regarding `promoted_*` keys?
3.  Is LFM3-1.7B compatible with the new vision switch logic?

-- swarm/surface1
