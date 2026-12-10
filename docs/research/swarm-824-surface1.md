# hermes pm install can fail with SSL WRONG_VERSION_NUMBER behind a transparent TLS proxy

Issue: https://github.com/brianreborn/familia/issues/824
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 19:34 PST
Approved-content-sha256: 993229b7377e3dd6fbbfd7177a80acd4f7bbf0ea482e526985abd7be1b458dfd

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Work Note: Issue #824 - hermes pm install SSL WRONG_VERSION_NUMBER

## (a) What the issue asks
The user reports that running `hermes-agent f0d94882e8` via `hermes-install.sh` fails during Python and ffmpeg download. The error is `[SSL: WRONG_VERSION_NUMBER]`. This happens intermittently when using a transparent TUN proxy with DNS returning fake IPs for github.com and assets hosts. Node/npm work fine in the same run, but urllib fails during parallel connection bursts (up to 8 connections per package).

## (b) Proposed Approach
1. **Modify pm.network.is_transient**: Treat SSL errors like `WRONG_VERSION_NUMBER` or `UNEXPECTED_EOF` as transient rather than fatal. This allows retry logic to kick in before failing the whole install.
2. **Add Environment Knob**: Introduce a variable (e.g., `HERMES_PM_DOWNLOAD_CONNECTIONS=1`) to limit concurrent downloads and reduce exposure during high-parallelism bursts.

## Files/Components Involved
*   `pm/network`: Handle SSL error classification.
*   `hermes-install.sh`: Script execution context.
*   `hermes-assets.nousresearch.com` (Mirror): Working as fallback, indicates proxy affects direct connections but not all traffic.

## Risks and Test Ideas
*   **Risks**: Changing SSL error handling might mask other transient issues or hide real failures if the proxy behavior changes unexpectedly. Security implications of allowing retries on potentially malicious TLS handshake errors are minimal here since it's a known proxy issue, but we must ensure the fallback doesn't introduce new vulnerabilities.
*   **Tests**: Run `hermes-install.sh` in an environment where DNS returns fake IPs and TUN proxy is active. Verify that retry logic succeeds with the pinned mirror instead of failing on the first attempt.

## Open Questions
*   What specific TLS handshake sequence triggers this? (e.g., version negotiation).
*   Is there a way to detect if the proxy is actually malicious or just returning non-TLS bytes for other purposes?

-- swarm/surface1
