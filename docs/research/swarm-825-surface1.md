# hermes render writes api_key placeholder when the instance key does not exist yet

Issue: https://github.com/brianreborn/familia/issues/825
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 13:29 PST
Approved-content-sha256: cbb02d687d86bd6dc8aeec344dd7524c90edf6c57a05aad00c1c8839af277acd

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

### Work Note: Issue #825 - Hermes Render API Key Placeholder

**(a) Summary of Issue**
The `hermes` render process currently writes an empty or placeholder string for the `api_key` configuration when no instance key file exists yet. This causes subsequent operations to fail with HTTP 401 errors because the node requires a valid API key, but the fallback logic silently uses "local" instead of failing closed as expected. The issue affects both the main render path and auxiliary paths in `scripts/hermes_harness.py`.

**(b) Proposed Approach & Components**
*   **Approach:** Implement fail-closed behavior for missing keys during render operations. If a required key is not present, the system should either reject the operation with a clear error message (similar to `familia_auth`'s MissingKey handling) or warn at render time rather than proceeding silently.
*   **Files/Components Involved:**
    *   `scripts/hermes_harness.py`: Specifically lines 1469, 1479, and 1484 where the fallback logic resides.
    *   `familia_auth`: To align error messages with existing key validation patterns.
    *   Configuration files: Check for instance key file existence in the config directory before rendering.

**(c) Risks & Test Ideas**
*   **Risks:** Changing behavior might break workflows that rely on the "local" fallback to proceed without explicit configuration errors if they are not aware of the security implications of missing keys. Security-wise, forcing a specific error message is safer than silent failures.
*   **Tests:**
    1.  Run `hermes.sh --render-only` with no instance key file present in the config directory. Verify that the system returns an HTTP 401 or similar failure indicating invalid API key instead of silently using "local".
    2.  Check logs for warning messages during render to ensure they are emitted when keys are missing.

**(d) Open Questions**
*   How should `familia_auth`'s MissingKey error message be integrated with the current render flow?
*   Does the fallback logic at lines 1479 and 1484 need similar changes to prevent "local" placeholder usage in auxiliary paths?
*   What is the exact definition of "Fail Closed" for this specific API key requirement?

-- swarm/surface1
