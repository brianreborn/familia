# Investigate intermittent network outages on Surface1

Issue: https://github.com/brianreborn/familia/issues/664
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 12:15 PST
Approved-content-sha256: fd64a8c87ee8f9d5226c71a39afe61b16719a785bc5a41d6b2f4ceb8fa99df43

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Work Note #664: Investigate Network Outages on Surface1

## (a) What the Issue Asks
The issue requests an investigation into intermittent network connectivity for the host tracked as `surface1` within the swarm inventory. The host is currently reachable via Miryam SSH, but there are recurring outages not identified by current read-only probes. The goal is to identify and reduce these outages without altering network topology or exposing new services.

The work note must capture outage timing (start/end), frequency, duration, and correlate this with host-side link, route, DNS, and runner status logs. It requires a proposed fix that includes verification and rollback steps before application. Private IP addresses, usernames, and credentials must remain redacted in the output.

## (b) Proposed Approach & Components
**Approach:**
1.  **Log Collection:** Capture read-only link, address, route, DNS, and kernel/network-manager logs immediately after host recovery to timestamp private values.
2.  **Reachability Comparison:** Compare Surface1 reachability from Miryam and other configured peers during outage windows to distinguish between host-offline and SSH/WAN/DNS failure.
3.  **Service Inspection:** Inspect existing runner/service supervision logs separately from network liveness checks; do not re-register the runner as part of diagnosis.

**Components Involved:**
*   Host OS: Linux (reported `surface7`, alias `surface1`)
*   Network Path: Miryam SSH path
*   Logs: `/var/log/` for kernel/network-manager, network interface stats
*   Runner Service: Existing service supervision configuration files (not re-registered)

## (c) Risks and Test Ideas
**Risks:**
*   **False Positives:** Outages might be transient or related to specific host-side services rather than the network path itself.
*   **Misdiagnosis:** Distinguishing between Wi-Fi association, DHCP, DNS, gateway/WAN, power management, or SSH availability requires careful log correlation.
*   **Security:** Re-reading logs after recovery could inadvertently expose sensitive data if not handled carefully (redaction).

**Test Ideas:**
*   Run a controlled read-only probe to capture state before/after outage.
*   Check network interface stats (`link up/down`) during outage windows.
*   Verify DNS resolution for `github.com` and other critical services independently of SSH connectivity.

## (d) Open Questions
*   **Timing:** Exact start/end times, frequency, and duration of outages are unknown.
*   **Failure Layer:** Whether failures are Wi-Fi association, DHCP/default route, DNS, gateway/WAN, power management, or SSH/service availability is unknown.
*   **Runner Status:** No runner process was reported by the initial read-only process check; whether it is installed and supervised on this host is unknown.
*   **Peer Observation:** Whether other LAN peers observed the same outage window during the investigation period is unknown.

**Note:** All private IP addresses, usernames, and credentials must be redacted in any output or logs generated for this issue.

-- swarm/surface1
