# v0.5.0: include an offlineable technical recipe for setting up a mesh Wi-Fi network

Issue: https://github.com/brianreborn/familia/issues/657
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 15:03 PST
Approved-content-sha256: 7b7d65894e5461d6fb63e3bd3de775bcf86234e95171fd90f72588900f3ea429

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Work Note #657: Mesh Wi-Fi Recipe for v0.5.0

## 1. What the Issue Asks
The requirement is to include an **offlineable technical recipe** in the `familia` repository for setting up a mesh Wi-Fi network within version 0.5.0. This recipe must be procedural (ordered steps), include inline code/commands/configs, and not require installing or running a service/app. It must be runnable on a minimal local model with no remote dependencies to ensure full offline operation.

## 2. Proposed Approach and Components
**Approach:**
1.  Create a new directory structure for recipes (e.g., `docs/recipes/mesh` or similar).
2.  Develop a shell script or Makefile that outlines the setup steps.
3.  Include inline configuration snippets (YAML, JSON, or config blocks) within the recipe file.
4.  Ensure the script does not rely on external services or network access during execution.

**Likely Files/Components:**
*   `docs/recipes/mesh/setup.sh` (or similar shell script).
*   `config/mesh.yaml` (configuration snippets to be included inline).
*   `README.md` (updating the recipe documentation section in this README or a separate one).
*   `tests/unit/test_mesh_recipe.py` (if applicable, though not explicitly requested as part of the note itself, but implied by "test ideas").

**Unknowns:**
*   Specific file naming conventions for the mesh project.
*   Exact format of configuration files used in the family network stack.
*   Whether existing CLI tools are sufficient or if a new script is required.

## 3. Risks and Test Ideas
**Risks:**
*   **Security:** If the recipe involves credentials, ensure they are not exposed in the public repository.
*   **Compatibility:** Mesh Wi-Fi hardware varies significantly; minimal local models may lack specific drivers or firmware versions.
*   **Offline Reliability:** A script that works offline might fail if network-dependent features (like auto-discovery) were partially implemented but not fully tested.

**Test Ideas:**
*   Run the recipe on a machine with no internet access to verify connectivity between nodes.
*   Verify that the recipe can be executed without external dependencies or remote services.
*   Check for any configuration errors when running the script in an offline environment.
*   Ensure the recipe is reproducible and deterministic (no randomization of steps).

## 4. Open Questions
*   What constitutes a "minimal local model" that can run this recipe? Is it just a bare OS or a specific container image?
*   Does the mesh setup require any pre-existing network configuration files to be present before running the script?
*   How should failure states (e.g., failed handshake) be handled within the recipe steps?

---
**Status:** Pending Review / Draft

-- swarm/surface1
