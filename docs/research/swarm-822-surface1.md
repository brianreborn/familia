# No box node meets hermes' 64K context floor

Issue: https://github.com/brianreborn/familia/issues/822
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 13:18 PST
Approved-content-sha256: 1e4859269f476a57259b51e36658c6241024b21177342f8f2a1e891048c9c582

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Issue #822 Work Note: No box node meets hermes' 64K context floor

## (a) What the issue asks
The current stock graph configuration lacks a `box` node that satisfies hermes-agent's minimum context requirement of 64000 tokens (context_length 65536). Existing stock boxes (`dogfood-decision`, `dogfood-coder`) have significantly lower context lengths. Consequently, no hermes agent can run on the stock graph from the box nodes. A workaround exists via local headless Linux installs with custom configurations, but this is not supported for standard use. The issue requests either a new stock box node meeting the floor or documentation confirming that `hermes` is unsupported on boxes until such a node is added.

## (b) Proposed approach and likely files/components involved
**Approach:** Add a new stock box node configuration with sufficient context length (>= 64000 tokens). If this is not feasible, document the limitation clearly. The fix should ensure `validate_graph --host box` reports the constraint explicitly if hermes is requested without the necessary node.

**Likely Files/Components:**
*   **Box Node Definition:** A new configuration file or node definition in the graph schema (e.g., `box.yaml`, `config.json`).
*   **Validation Logic:** Update validation scripts to check context length requirements before allowing hermes execution on box nodes.
*   **Documentation:** Add a note about supported contexts for boxes and hermes agent compatibility.

## (c) Risks and test ideas
**Risks:**
*   Breaking existing workflows if the fix is not applied correctly or if validation fails unexpectedly.
*   CI/CD failures if the new node definition does not pass validation checks in the build pipeline.
*   Potential confusion for users who rely on current stock graph configurations without knowing about the context floor requirement.

**Test Ideas:**
1.  Run `validate_graph --host box` with a hermes agent and verify it reports the constraint clearly if no suitable node exists.
2.  Attempt to run a hermes agent against an existing stock box node (e.g., `dogfood-decision`) and confirm execution fails as expected due to context length mismatch.
3.  Verify that adding a new box node with sufficient context allows successful hermes execution in a controlled environment.

## (d) Open questions
*   What is the exact minimum context length required for graph agents versus boxes? Is there a configurable parameter or override mechanism?
*   Does the stock file need to be updated globally, or can local overrides suffice if no new node exists?
*   How should `validate_graph --host box` report specific error messages regarding missing hermes support on box nodes without such a node?

-- swarm/surface1
