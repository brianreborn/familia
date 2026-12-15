# Requirement: Multi-enterprise fleets, multi-swarm membership, and controlled fan-out

Issue: https://github.com/brianreborn/familia/issues/684
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 12:23 PST
Approved-content-sha256: 88a8d775ace900ecf6fbf3b981cdd154b37f4eeb5bd0b82e9cb46b871f4b4566

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

Work Note: Issue #684 - Multi-Enterprise Topology and Execution Contract

(a) Summary of Requirements
The issue requires defining a secure, maintainable organizational topology for multiple enterprises, fleets, swarms, and hosts within the familia project. The core goal is to establish an execution contract that supports reliable work fan-out across overlapping host memberships while preventing unauthorized access or privilege escalation between entities. Key constraints include explicit membership relationships, bilateral cross-enterprise federation, and a separate identity/authorization lifecycle independent of task execution.

(b) Proposed Approach and Components
**Approach:** Implement a layered federation model where trust is explicitly granted via pluggable providers (e.g., X.509 certificates or OpenPGP signatures). The system will use a policy engine to enforce fan-out rules before tasks are dispatched, ensuring that host-level execution logic respects scope boundaries.

**Likely Files/Components:**
1.  **Identity Provider Service:** Handles credential enrollment, rotation, and revocation (e.g., pluggable AAA providers).
2.  **Federation Manager:** Manages explicit trust grants between enterprises and fleets/swarms.
3.  **Topology Registry:** Maintains membership graphs for hosts, swarms, and fleets to enforce scope boundaries.
4.  **Task Executor/Runner:** Implements fan-out policies (e.g., broadcast, best-N) and concurrency control.
5.  **Audit Log Service:** Records task identity, policy decisions, and execution status for compliance.

(c) Risks and Test Ideas
**Risks:**
*   Cross-tenant data leakage if trust grants are too broad or not properly scoped.
*   Fan-out conflicts where multiple tasks target the same host without proper concurrency control.
*   Credential expiration causing unexpected task failures during provider outages.

**Test Ideas:**
1.  **Federation Simulation:** Simulate cross-enterprise federation failure to verify isolation of trust grants.
2.  **Fan-Out Conflict:** Run two concurrent tasks on overlapping hosts with different policies and verify execution order or idempotency handling.
3.  **Credential Lifecycle:** Test revocation scenarios to ensure new work is blocked after credential expiration.

(d) Open Questions
*   How should stateful task results be aggregated when a host fails multiple times during fan-out?
*   What are the specific boundaries for "explicit membership" vs. implicit authority in cross-enterprise contexts?
*   Are there defined standards for retry/backoff policies that differ from standard Kubernetes behavior?

End of Work Note

-- swarm/surface1
