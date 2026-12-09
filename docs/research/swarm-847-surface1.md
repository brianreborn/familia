# Official default model families on every platform: small LFM, medium GPT, large Nemotron

Issue: https://github.com/brianreborn/familia/issues/847
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 15:47 PST
Approved-content-sha256: f30d8faf06b37bbd607fdec94b9cfe579afe4808b10ad5c6a7df604e4575ff2c

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

```markdown
# Work Note: Issue #847 - Default Model Families

## Summary
Goal is to standardize default model families across all platforms for the familia project. This requires selecting specific official model versions based on tier (Small = LFM3 1.7B Q4_K_M, Medium = GPT-oss-20b MXFP4, Large = Nemotron 30B-A3B IQ4_XS), pinning the runtime version to `b12844`, and enforcing a minimum context token floor of 64K on default nodes. This supersedes previous larger-tier defaults without inventing new families.

## Approach
To achieve this, the following steps are proposed:
1. **Manifest Updates**: Update `/workspace/reviews/chief-scientist/default-families-20261203.md` to include SHA256 hashes for the specified model picks (LFM3 1.7B Q4_K_M, GPT-oss-20b MXFP4, Nemotron 30B-A3B IQ4_XS).
2. **Runtime Pinning**: Ensure `supported_archs` includes `lfm3`, `gpt-oss`, `nemotron_h`, and `nemotron_h_moe`. Update the runtime registry entry to pin version `b12844` on all platforms where official assets exist; otherwise, use source-build paths.
3. **Fit Logic**: Implement host class eligibility checks that calculate available budget (RAM - reserve + KV/state + overhead). Refuse placement for tiers exceeding this budget without measurement.
4. **Node Configuration**: Ensure default nodes utilize the 65536 context token floor requirement.

## Risks & Tests
*   **Risks**:
    *   Memory constraints on large-tier hosts (e.g., 30B-A3B) may exceed available RAM reserves, potentially causing crashes or OOMs if not handled by host class budgeting.
    *   Context floor enforcement might impact performance for models with smaller context requirements than the default 64K floor.
*   **Test Ideas**:
    *   **CI Green**: Verify that `b12844` runtime entry exists in registry and matches `supported_archs`.
    *   **Budget Fixture**: Create a test fixture simulating host class budget constraints to ensure tier refusal logic works correctly (e.g., 4B large alternative offered only if 30B does not fit).
    *   **Graph Validation**: Verify that `validate_graph` uses attention-layer KV for the 64K fit calculation, not dense-only formulas.

## Open Questions
*   What are the exact reserved memory amounts for each tier (Small/Medium/Large) on different platforms?
*   How does the "source-build path" fallback logic interact with the `supported_archs` list if an official asset is missing?
*   Does the 64K context floor apply to all nodes or only default ones, and are there exceptions for specific use cases?

## Notes
*   Do not invent measurements or file contents. Use "unknown" for unknown values.
*   No new host-name branches should be introduced; selection is by graph type/role/capability.
```

-- swarm/surface1
