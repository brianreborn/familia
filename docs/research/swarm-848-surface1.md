# Host-name decoupling: tags, capabilities, role names, and graph-type samples (PRs 1-7)

Issue: https://github.com/brianreborn/familia/issues/848
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 14:17 PST
Approved-content-sha256: 0c3d8b4342ebe059a41c0c69a6e0c2bf57431d95ac9e8d7242f7d2fe4d8e94d9

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

(a) What the Issue Asks
This work note outlines the requirements for decoupling host names from functionality within the Familia project. The goal is to ensure that graph types are sample templates (minimal through full), nodes are named by their role, and a host relates to a topology only as an operator's untracked local binding. This involves seven small PRs where the focus is on removing ties between node identity and machine/host name.

(b) Proposed Approach and Components
The approach focuses on changing how graph types are selected and how nodes are named during deployment. The key components involved are:

*   **Graph Type Selection:** Modify `generate_graph.py`, `start_graph.py`, and `catalog.py` to accept a type flag or binding instead of auto-loading `<hostname>.yaml`.
*   **Node Naming:** Remove `_DEFAULT_HOST_PREFIXES` tables from tracked code. Rename node IDs in graphs to match role names rather than host strings.
*   **Inventory Management:** Move fleet keys, registry files, and deploy lists into untracked overlay or binding files. Tracked code should read these instead of hardcoding them.
*   **Capabilities and Roles:** Ensure memcap is determined by capability tags (e.g., `protect-desktop`) rather than hardcoded host names.

(c) Risks and Test Ideas
Risks include breaking existing deployments if node IDs change unexpectedly or if fleet name literals remain in tracked code, which could cause security issues or deployment failures. If a new graph type is added without an existing binding file, it might fail to load correctly.

Test ideas:
*   Verify that no host name appears in role IDs within the tracked graphs.
*   Confirm that `generate_graph.py` writes the correct sample template based on the selected type flag rather than hostname.
*   Ensure that a missing enroll file results in a clean error rather than a built-in list of hosts.

(d) Open Questions
1.  How exactly does the binding mechanism map role names to node IDs?
2.  What is the expected behavior if a new graph type is added without an existing binding file?
3.  Are there specific security implications regarding removing host name prefixes from tracked code that require additional review?

-- swarm/surface1
