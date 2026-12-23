# v0.5.0 desired: operate over any baseband radio on open hardware (incl. self-provisioned cell network)

Issue: https://github.com/brianreborn/familia/issues/659
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 15:33 PST
Approved-content-sha256: 20acc7957e7b87ccdc8e5e817dc924a4c5e9245632a3262dbdc99bb5cde390e5

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

(a) **Issue Summary**
The `familia` project v0.5.0 requires support for cellular baseband radios on open hardware platforms, extending beyond Wi-Fi mesh connectivity. Specifically, the system must be able to operate over any available radio interface (e.g., SDR-based LTE/5G core/RAN stacks) and potentially self-provision a private cellular network. This involves regulatory compliance for spectrum usage and maintaining an abstraction layer that does not depend on specific hardware radios but rather on the transport protocol itself.

(b) **Proposed Approach & Components**
*   **Approach:** Implement a generic radio transport abstraction layer (similar to mesh path logic) that handles any baseband protocol (LTE, 5G, etc.). This includes managing spectrum licensing and ensuring regulatory compliance before transmission begins. The system should remain agnostic to the underlying hardware while providing a consistent interface for cellular connectivity.
*   **Components:**
    *   `transport_layer`: Abstracts radio links independent of specific baseband protocols.
    *   `radio_driver`: Handles communication with open hardware radios (SDR, etc.).
    *   `license_service`: Manages regulatory compliance and spectrum licensing checks.
    *   `recipe_generator`: Creates offline provisioning steps for cellular network setup (aligned with #657).

(c) **Risks & Test Ideas**
*   **Risks:** Regulatory approval is required for cellular transmission, which may not be available in open labs. Custom firmware or microcode on hardware could introduce security vulnerabilities if not strictly controlled. Performance overhead of cellular radios vs Wi-Fi must be considered.
*   **Test Ideas:**
    *   Run a simulation using an SDR device in a licensed or shielded lab environment to verify protocol handling without default transmission.
    *   Verify the transport abstraction works with different baseband protocols (LTE/5G) on open hardware.
    *   Ensure no unauthorized data is transmitted during testing phases.

(d) **Open Questions**
*   What specific regulatory standards apply to the chosen hardware and radio bands?
*   How does the mesh path abstraction handle different baseband protocol characteristics (e.g., latency, packet size)?
*   Are there existing open-source recipes for cellular provisioning that can be adapted or modified?

-- swarm/surface1
