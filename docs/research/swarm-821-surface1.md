# Box model paths in the stock graph are user-specific

Issue: https://github.com/brianreborn/familia/issues/821
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 13:10 PST
Approved-content-sha256: ef86a94972785382693513ed92b93688e369daba180bdfb1ce9b1412216df82d

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

```markdown
# Work Note: Issue #821 - Box Model Paths in Stock Graph

## (a) What the issue asks
The stock graph model entries used by box nodes are currently bound to a specific user's home directory. This causes `validate_graph --host box` to fail for accounts that do not have the required files in their specific home directories, even if those files exist elsewhere on the same host. The runtime bin paths are also absolute and layout-specific, making validation unreliable across different users or hosts.

## (b) Proposed Approach
1.  **Path Standardization**: Point stock box models at a shareable, documented location (e.g., `/workspace/models/`) rather than user-specific home directories (`~/models`).
2.  **Runtime Path Relativization**: Keep runtime bin paths relative to the repo root or a configurable prefix instead of absolute host paths.
3.  **Validation Logic Update**: Modify `validate_graph` logic to check for files in the documented shared location, ensuring success for any account that has them there.

## (c) Files/Components Involved
*   `graph.yaml`: Contains model path definitions (needs update).
*   `stock_model_loader`: Internal component handling model paths (needs update).
*   `validate_graph`: Script logic (needs update).

## (d) Risks & Test Ideas
*   **Risk**: Existing workflows relying on specific home paths might break if not updated.
*   **Unknown**: Exact impact of path changes on existing installations without a shared location.
*   **Test Idea**: Run `validate_graph --host box` with different user accounts to confirm file presence in the new shared location and ensure validation succeeds for all.

## Open Questions
*   How to handle legacy configs or multiple graph versions?
*   What is the optimal balance between sharing model files and maintaining isolation per account?
```

-- swarm/surface1
