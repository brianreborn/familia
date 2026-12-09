# Design: where alternate inference engines plug in (runtime kind, adapter, declarations)

Issue: https://github.com/brianreborn/familia/issues/737
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 12:33 PST
Approved-content-sha256: 33509cafb3b601b23b4f96de8d29a9608f32f99b9c11d60fba5df4a2f6846eeb

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

(a) what the issue asks:
A design specification is needed to define where alternate inference engines integrate into the familia system. This requires clarifying the runtime graph structure (specifically `runtime` kind), defining start paths, health check mechanisms, and backend adapter connections. It also requires establishing a standard declaration protocol for engines (protocols served, modalities, context/KV behavior, model formats, platform support, license gates). Additionally, it needs to identify candidate open issues (#78, #632) with one line each on platform and expected gain, enforcing a routing contract where nodes are named by role rather than engine or host identity.

(b) proposed approach and files/components likely involved:
**Approach:** Implement an adapter pattern where engines register via a `runtime` kind in the graph. Each engine must provide a declaration file specifying capabilities (protocols, modalities, etc.). The routing contract will be enforced at the node level using role names only.

**Files/Components:**
*   `src/runtime/kinds/engine_adapter.rs`: Defines how an engine adapter is registered and connected to the runtime graph.
*   `src/adapter/declarations.jsonl`: Stores engine capability declarations (protocols, modalities, etc.).
*   `docs/design/engine_integration.md`: High-level design document for this integration strategy.
*   `src/graph/routing_contract.rs`: Defines the routing logic ensuring nodes stay named by role only.

(c) risks and test ideas:
**Risks:**
*   Breaking existing node naming conventions if engines are not explicitly named by role in the graph.
*   Engine-specific logic leaking into the routing layer, causing inconsistencies across different hosts or platforms.
*   License gate validation failing for new engine types without clear rules.

**Test Ideas:**
*   Run a health check simulation on an engine adapter to verify it returns expected status without affecting other nodes in the graph.
*   Verify that node names remain consistent regardless of which engine is active, ensuring role-based routing works correctly.
*   Test license gate validation logic against various engine declaration formats (unknown specific format).

(d) open questions:
*   What is the exact boundary between "role" and "engine"? Is it a string match or a semantic check?
*   How should KV behavior be defined for different modalities without explicit specification per engine?
*   Are there specific protocol definitions required that are not yet standardized in the issue description?

-- swarm/surface1
