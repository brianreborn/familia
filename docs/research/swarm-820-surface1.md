# PR #806 did not move the llama.cpp pin to b12844

Issue: https://github.com/brianreborn/familia/issues/820
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 19:13 PST
Approved-content-sha256: 7915f4f13adf889bf231250aa985efdd8ace1c0bdbfa599fedc6a0631cb91a89

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

```markdown
# Work Note: PR #806 Version Pinning Issue (Issue #820)

## (a) What the issue asks
PR #806 was intended to fix a version pin for `llama.cpp` on main, but only updated documentation (`LESSONS-LEARNED.md`) and configuration files within a separate branch. The actual codebase on main still references an older prebuilt binary (`b12359`). This creates a mismatch between the installed binaries (which expect `b12359`) and the version pinned in the docs (`b12844`), causing potential runtime errors or compatibility issues for users relying on the current installer.

## (b) Proposed Approach & Involved Files
**Approach:** Revert the documentation claim that the pin was moved to `b12844`. Instead, update the actual configuration files in `familya` and `code-bootstraps-llama.cpp` to use `b12844`, matching what is pinned in the installer.

**Files/Components:**
*   **LESSONS-LEARNED.md**: Update L15 entry to reflect that the pin was *not* moved on main, or remove it if it's no longer relevant.
*   **code-bootstraps-llama.cpp/config/llama-pin.env**: Update `LLAMA_TAG` and `source URL`.
*   **code-bootstraps-llama.cpp/config/llama-release.json**: Update tag to match the new version.
*   **install.sh / README**: Ensure they reference the correct SHA256 for the current pin (`b12844`).
*   **familya/install-familia.sh**: Update `LLAMA_TAG` from `b12359` to `b12844`.
*   **pins.txt (code-bootstraps)**: Verify it matches the new version.

## (c) Risks & Test Ideas
**Risks:**
*   **Binary Compatibility**: If `b12844` is not ABI compatible with current familya, installation may fail silently or crash.
*   **CI/CD Confusion**: CI passes if it uses the pinned version in docs but fails on actual binaries if they are mismatched.
*   **Documentation Drift**: Users might follow old instructions (e.g., `README`) that point to a different binary than what is installed.

**Test Ideas:**
1.  Run `install.sh` and verify the `llama.cpp` version in `/usr/local/bin/llama-cpp`.
2.  Compare `LLAMA_TAG` value against the pinned tag on GitHub.
3.  Check if the installer binary matches the expected SHA256 hash for `b12844`.

## (d) Open Questions
*   Does `b12844` represent a stable release or an unstable branch?
*   What is the impact of switching from `b12359` to `b12844` on existing users' installations?
*   Is there a specific commit hash for `b12844` that should be used in the installer instead of just the tag name?

```

-- swarm/surface1
