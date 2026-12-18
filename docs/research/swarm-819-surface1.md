# Stock graph has no Linux runtime for the documented b12359 prebuilt

Issue: https://github.com/brianreborn/familia/issues/819
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-10 15:14 PST
Approved-content-sha256: 71ae5b59a100945a2856c7894a0457de89026a1653b3f7a9ddf896dc79ba91bb

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Work Note: Issue #819 (Stock Graph Linux Runtime Fix)

## (a) What the issue asks
The `llama.cpp` project documentation states that a prebuilt Linux runtime (`b12359`, v1.0.0) is available via official `ggml-org`. However, the current stock graph configuration (`graph.yaml`) does not include this build. Existing runtimes point to older versions (e.g., `b11669`), preventing a fresh Linux install from using the documented prebuilt version. A hand-made runtime entry for `llama-b12359-linux-cpu` is required to align with the official pin and allow stock nodes to start correctly without manual configuration.

## (b) Proposed Approach
1.  **Add Runtime Entry:** Create or update a runtime definition in `graph.yaml` for `llama-b12359-linux-cpu`. Ensure it points to the correct build ID (`b12359`).
2.  **Fix FreeBSD/ID Mismatch:** If the existing FreeBSD runtime entry has an incorrect build ID, align it with the Linux prebuilt version.
3.  **Update Fallback Logic:** Modify `scripts/serve.sh` to include `b12359` in its fallback list when a specific CPU pack is missing.
4.  **Path Consistency:** Ensure bin paths are relative and do not rely on host-specific absolute paths (e.g., `/workspace/code-bootstraps-llama.cpp`).

## (c) Risks and Test Ideas
*   **Risk:** Introducing new runtimes could break existing nodes if the path or build ID changes unexpectedly.
*   **Test Idea:** Perform a fresh Linux install of `main` with no custom runtime configuration. Attempt to start a node using the stock graph. Verify that it loads the correct prebuilt version (`b12359`) instead of falling back to older builds.

## (d) Open Questions
*   Does the `llama-b12359-linux-cpu` build support Vulkan? If so, should a separate runtime entry be added for Vulkan as well?
*   Are there other architectures mentioned in the documentation that are missing from the stock graph?
*   How does the current fallback logic handle multiple CPU packs or specific GPU configurations?

-- swarm/surface1
