# Finish the menu sprint: automatic scripts, thin wrappers over install.sh, menu as front end

Issue: https://github.com/brianreborn/familia/issues/849
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 14:32 PST
Approved-content-sha256: 2d87efbb6bc0b835adf3324b9d1cbf1ab739d4a93db9070eb7319d7b53aeb81e

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Work Note: Finish the menu sprint (Issue #849)

## (a) What is asked & Proposed Approach / Files/Components

**Goal:** Remove partial auto-configuration paths and ensure scripts perform work automatically via thin wrappers over `install.sh`. The menu serves as a front-end to these same scripts. Legacy entry points must remain callable the same way but act as thin wrappers, not requiring new circuitous paths.

**Proposed Approach:**
1.  **Refactor Scripts:** Identify legacy installer flags (`--prefix`, `--uninstall`, etc.) and ensure they are accepted by `install.sh` or forwarded via a wrapper with equivalent semantics.
2.  **Auto-Configuration Removal:** Remove interactive prompts for configuration (except license confirmation if required). Detect hardware, pick official family tier (small LFM / medium GPT / large Nemotron), fetch/build runtime/model, write config, start, and health-check in non-interactive mode.
3.  **Legacy Compatibility:** Ensure legacy entry points (`start.sh`, menu verbs) remain callable the same way but invoke the new logic via thin wrappers over `install.sh`.
4.  **Decoupling:** Ensure host IDs do not drive start/install/pick decisions; only graph type, role, flags, env, or untracked local binding matters.

**Likely Files/Components:**
*   `install.sh` (core installer logic)
*   Wrapper scripts (`start.sh`, menu entry points)
*   Tier selection logic (hardware detection)
*   Runtime/model fetch/build functions
*   Config writing and startup logic

## (b) Risks & Test Ideas

**Risks:**
*   **Legacy Compatibility:** Breaking existing command-line usage patterns or argument parsing.
*   **Security/Compliance:** Removing interactive prompts might hide license acknowledgments if not handled carefully via environment variables or flags.
*   **Decoupling Complexity:** Ensuring host ID decoupling doesn't break current operational paths where host IDs were previously used for path selection.

**Test Ideas:**
*   Run `install.sh --yes` in non-interactive mode (or equivalent documented flag) to verify it completes detect -> tier pick -> build -> start -> health-check without tty prompts.
*   Verify legacy flags (`--prefix`, `--uninstall`, etc.) are accepted by the new wrapper and do not diverge from defaults.
*   Run CI green on exact HEAD (non-interactive mode).

## (c) Open Questions

1.  **License Acknowledgment:** How to handle license confirmation in non-interactive mode without prompting? Is it via env var or a specific flag override?
2.  **Host ID Decoupling:** What is the current behavior of host IDs driving start/install/pick decisions, and how do we ensure they don't drive these paths anymore?
3.  **Menu Front-end:** How does the menu interact with the new thin wrappers to avoid reimplementing install/start logic?

-- swarm/surface1
