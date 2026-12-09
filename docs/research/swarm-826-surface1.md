# Default card_set ignores thinking mode on Qwen3.5-2B, which yields wrong numeric answers

Issue: https://github.com/brianreborn/familia/issues/826
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 13:36 PST
Approved-content-sha256: 1ab981f4061f761f9fdf9ca34935d03907a6e503673d0cd795f29b68aaef688b

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Work Note #826

## A) What the Issue Asks
The issue reports that Qwen3.5-2B models default to a "non-thinking" sampling configuration when `card_set` is not provided, even though the model has thinking enabled by default. This mismatch causes incorrect memory reporting (e.g., free -m shows ~795 bytes instead of correct values) and leads to wrong numeric answers in tasks requiring precision. The fix requires ensuring the default card set matches the template's thinking mode or adding validation logic to warn when a non-thinking sampling set is selected while thinking is enabled.

## B) Proposed Approach and Components
**Proposed Fix:**
1.  **Registry Update:** Ensure registry entries for Qwen3.5-2B explicitly define `card_default_set` as "Thinking mode for VL or precise coding" rather than "Non-thinking mode".
2.  **Validation Logic:** Modify `validate_graph` to detect when a node selects a non-default card set but the effective sampling is non-thinking, and either fail validation or warn with an override reason.

**Likely Files/Components:**
*   Registry definitions (e.g., `Qwen3.5-2B-GGUF`).
*   Model loading logic (`family/model_loader.py` or equivalent).
*   Sampling configuration handling (`sampling_config.py`).
*   Validation logic (`validate_graph.py`).

## C) Risks and Test Ideas
**Risks:**
*   Breaking existing workflows that rely on the current default behavior (which may be intentional for some use cases).
*   Potential regression if other nodes behave similarly but are not affected by this specific card set.

**Test Ideas:**
1.  **JSA Re-test:** Run JSA with the default `card_set` and verify memory values match expected figures when using a "Thinking mode" card set.
2.  **Override Test:** Create a node that selects a non-thinking card set without overriding reasons; verify it fails validation or warns appropriately in production.
3.  **Memory Check:** Confirm free -m output is consistent with the registry's thinking mode settings across different sampling configurations.

## D) Open Questions
1.  Does `free -m` require specific units for memory reporting, and should the CLI tool handle this conversion? (Refer to Prompting Note).
2.  Are there other nodes or registries that might have similar default mismatches with thinking enabled but non-thinking sampling sets?
3.  Should the fix be applied globally across all models or only for Qwen3.5-2B specifically, given potential version differences in model behavior?

-- swarm/surface1
