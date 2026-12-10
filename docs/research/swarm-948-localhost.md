# Move all llama.cpp pins to fork 1.1.1 (f1ede44c)

Issue: https://github.com/brianreborn/familia/issues/948
Runner: localhost (stamp v=1 host=localhost role=swarm-pull prog=swarm-pull@0.2.7-live mode=live)
Generated: 2026-12-09 16:31 PST
Approved-content-sha256: 51278ff8f5185eb35be910b5be9ad74ebc50a1081891bbd46dc6b1d5c3542e17

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:18114 high-effort); treat it as unverified until reviewed.

## 1. Read-only probe (measured on localhost)

stamp v=1 host=localhost role=swarm-pull prog=swarm-pull@0.2.7-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

**Fenced Answer (refined with critique)**  

```markdown
**(a) Issue summary**

Issue #948 asks to **update every `llama.cpp` pin in the *familia* fork** (`branch integrate/v1.1.1-b12977`, commit `f1ede44c`) so that they point to upstream v1.1.1 release **`b12977`**.  
The change list is split into small PRs (B6, A, B, C).  

- **PR?B6** ? optional fork fields in docs/README/comments.  
- **Familia PR?A** ? legacy installers: default pins for F3,?F5,?F7 ? `b12977`; FreeBSD clone pin ? `f1ede44c`; add SHA?256 rows (`F8`); update `docs/install.md`.  
- **Familia PR?B** ? graph work: add Linux runtime `b12977`, repoint old Linux nodes, regenerate graphs, update tests that assert runtime ids.  
- **Familia PR?C** ? documentation fixes (F15,?F16?,?F17) and CI check for pin consistency.  

**Decision (Brian)** ? Termux builds will use the fork at `1.1.1` (`f1ede44c`) instead of `pkg install llama-cpp`. This resolves items **F12/F13** (Termux runtime).  
**Open**: **F6** ? the Linux installer?s `--channel stable` currently follows upstream releases; it should be capped at the pinned version or documented as *upstream only*.

Verification steps: build from `f1ede44c`, confirm binary reports 1.1.1 (build?12977, commit `f1ede44c2`), and check stored SHA?256 of downloaded binaries without using `curl|sh`.

---

**(b) Proposed approach & likely files/components**

1. **Locate every pin reference** in the repo that currently points to upstream v1.0.0 or earlier:  
   - `pins.txt` (or similar).  
   - `familyia/llama.cpp` submodule / checkout at `f1ede44c`.  
   - Installer scripts (`install.sh`, Termux installers, etc.) containing `--channel stable` or `pip install llama-cpp`.  
   - Graph generation code (graph.yaml, node definitions) that reference runtime ids.

2. **Update each affected file** to use the fork commit **`f1ede44c`** and tag it as **`b12977`**:  
   - Replace upstream version numbers with `v1.1.1` / build `12977`.  
   - FreeBSD clone: set its pin to **`f1ede44c`** (not a separate tag).  
   - Add SHA?256 rows for new pins (F8) ? likely in a CSV/markdown table inside `docs/install.md`.  
   - Adjust Termux build configs (`graph.yaml`, installer scripts) so they reference the fork at `f1ede44c` rather than `llama-cpp`.

3. **PR organization**:  
   - Small PRs for each change (B6, A, B, C).  
   - Keep a literal fallback equal to the original upstream pin file if a new checkout fails.

4. **Verification**:  
   - Build from the fork commit and confirm binary SHA?256 matches expected value.  
   - Run CI checks that validate pin consistency (`F17` ROADMAP tick, `F16` L15 correction).

**Likely files/components (by name)**  

- `pins.txt` ? central pins list.  
- `familyia/llama.cpp` directory / submodule checkout (branch `integrate/v1.1.1-b12977`).  
- Installer scripts: `install.sh`, Termux installers (`Termux/install`, `Termux/graph.yaml`).  
- Graph generation code: graph definitions, node repointing logic.  
- Documentation: `docs/install.md`, README examples (B7).  
- CI configuration for pin?consistency check.

---

**(c) Risks & test ideas**

| Risk | Why it matters | Mitigation / Test idea |
|------|----------------|-----------------------|
| **Branch/commit mismatch** ? Forking at `f1ede44c` may diverge from upstream v1.1.1 in other ways (build scripts, graph logic). | Could break graph generation or Termux builds. | Build exactly from commit `f1ede44c`, run full test suite; verify binary SHA?256 matches expected value. |
| **Channel stable vs pinned version** ? `--channel stable` currently follows upstream releases. | May install older binaries instead of 1.1.1, breaking new features. | Fix **F6**: cap `--channel` to the pinned commit or document that *stable* now means *only v1.1.1 (b12977)*. Add a test asserting channel resolves to `f1ede44c`. |
| **FreeBSD clone** ? Different upstream branch (`f1ede44c`) vs mainline. | Pinning FreeBSD to the fork could cause it to diverge from other platforms. | Verify that FreeBSD installer uses `f1ede44c` and not default stable; run a separate build on FreeBSD and check SHA?256. |
| **Documentation drift** ? F15,?F16,?F17 involve corrections of `docs/install.md` and ROADMAP. | Inconsistent docs may confuse users or fail CI checks. | Update `docs/install.md` with a literal fallback equal to the original pin file; run the *pin?consistency* CI check (F17). |
| **Test assertions on runtime ids** ? F14,?F10 repoint graph nodes. | Old tests may expect old runtime IDs; they need regeneration. | After regenerating graphs, add new assertions for `b12977` runtime id in `graph.yaml` and related scripts. |
| **Termux builds** ? Decided to use fork at 1.1.1 on phone instead of `pkg install llama-cpp`. Existing Termux configs may still reference the distro package. | Could cause wrong binary or missing features. | Update `graph.yaml`, installer scripts, and any CI steps that invoke Termux; verify build from `f1ede44c` produces expected binary (SHA?256). |
| **CI pipeline** ? F13 mentions *Termux runtime* in graph.yaml but gives no concrete steps for CI (env vars, commit hash checks). | Pipeline may still pull wrong version. | Ensure CI uses the fork checkout and pins versions; add explicit commit hash references. |

---

**(d) Open questions**

1. **Exact content of `pins.txt`** ? Need current pin entries for F3,?F5,?F7,?F4 (FreeBSD), etc., to know which lines must change from upstream to `b12977` or `f1ede44c`.  
2. **Termux build configuration** ? How does the Termux install script invoke `llama-cpp`? Via package manager (`pkg install llama-cpp`) or direct binary download? Identify affected files (e.g., `Termux/install.sh`, `graph.yaml`).  
3. **FreeBSD clone branch** ? What is the upstream v1.1.1 tag/commit for FreeBSD? Is it also `b12977` or a different commit (`f1ede44c`)? Clarify to avoid mixing branches.  
4. **SHA?256 verification method** ? No `curl|sh` allowed; we must obtain binaries and compute SHA?256 manually (e.g., `sha256sum`). Need to know where binary artifacts live in CI or local files.  
5. **CI checks for pin consistency** ? What exactly does F17?s *ROADMAP tick* and pins.txt value check? Is it a specific script validating all pins against upstream tags? Details needed to avoid breaking it.  
6. **Impact of capping `--channel stable` at the pinned version** ? Should `stable` now mean *only v1.1.1 (b12977)* or still refer to upstream?s stable channel? Clarify expected behavior.

---

**(e) Next steps**

- Run a quick `grep -R "llama-cpp|v1\.0\.0|stable"` across the repo to inventory affected lines.  
- For each hit: decide whether it belongs to **pins.txt**, submodule checkout, installer scripts (`install.sh`, Termux files), or graph definitions.  
- Apply changes: replace upstream versions/commits with `v1.1.1` / build `12977`; set FreeBSD pin to **`f1ede44c`**; add SHA?256 rows (F8) in the appropriate markdown table inside `docs/install.md`.  
- Keep a literal fallback copy of the original upstream pin file for rollback.  
- Create PRs B6, A, B, C as described.  
- Build from commit **`f1ede44c`**, compute SHA?256 with `sha256sum`, and run full CI (including F17 ROADMAP check).  

**Result**: All pins will point to upstream v1.1.1 (`b12977`) for the main fork, FreeBSD clone will use its own commit (`f1ede44c`), Termux configs will reference the fork, graph nodes will be repointed to runtime id `b12977`, and documentation will match the new pins.

```

-- swarm/localhost
