# v0.5.0 blocker: system must operate entirely over established mesh Wi-Fi networks (no other connectivity)

Issue: https://github.com/brianreborn/familia/issues/658
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 15:14 PST
Approved-content-sha256: 331a1ad9a4ad6d2ca24e8e5ae8cc891f6b8d2a0adb48d8b478301066924ad8da

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Work Note: Issue #658 (v0.5.0 Mesh Wi-Fi Blocker)

### (a) What the issue asks
The v0.5.0 release is blocked because the system must run **entirely over established mesh Wi-Fi networks** with no external connectivity assumed. This includes removing any reliance on internet uplinks, cellular data, remote DNS, or API endpoints. The test environment must be a closed mesh network (referencing #657) where all core functions operate offline.

### (b) Proposed approach and files/components
*   **Approach:** Implement the `mesh` configuration logic from #657 to ensure the system operates within the local Wi-Fi topology. Disable telemetry, license checks, and update mechanisms in the build environment until verified.
*   **Components:**
    *   **Mesh Logic:** Ensure transport layer only uses established mesh nodes (unknown specific file path).
    *   **Agent/Graph Selection:** Verify agent selection logic works without external model dependencies.
    *   **Transport Layer:** Implement egress logging to confirm no packets leave the local subnet during testing.
*   **Files/Components:** Likely `mesh_config.py`, `agent_runner.py`, and network interface modules. Specific file paths are unknown; use generic naming conventions.

### (c) Risks and test ideas
*   **Risk:** If a function requires external connectivity but fails to document the failure mode, it may hang or crash without clear error handling.
*   **Test Idea:** Run end-to-end tests on at least two hosts linked only by mesh. Capture egress logs to confirm no packets leave the local network during operation. Use `tcpdump` or similar tools if available in the test environment.

### (d) Open questions
*   What is the specific topology required for mesh connectivity?
*   How should the system handle host discovery and addressing without upstream DNS or DHCP from outside the mesh?
*   Are there any fallback mechanisms needed if a node fails within the mesh?

-- swarm/surface1
