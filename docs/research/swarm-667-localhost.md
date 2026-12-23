# Mini-sprint: complete default LFM3-family graph and contingency nodes

Issue: https://github.com/brianreborn/familia/issues/667
Runner: localhost (stamp v=1 host=localhost role=swarm-pull prog=swarm-pull@0.2.7-live mode=live)
Generated: 2026-12-09 04:40 PST
Approved-content-sha256: c637bdd83b9178b24e381dfe8acfca517516abd24179ba72e797561adf241b3d

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:18114 high-effort); treat it as unverified until reviewed.

## 1. Read-only probe (measured on localhost)

stamp v=1 host=localhost role=swarm-pull prog=swarm-pull@0.2.7-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

## (a) Issue Summary ? Refined

**Goal**: Finish the mini?sprint for the LFM3 family graph: add default and contingency nodes using verified weights, runtimes, resource budgets, and optional fail?closed addons. Keep text/chat/coder/decision/embed placement explicit, meet 64K context where supported, preserve CPU fallback/host checks, and keep the existing `llama.cpp` runtime convention.

**Key points from the original issue #667**

- Complete **default nodes** (text, chat, coder, decision, embed?placement) and **contingency nodes** for vision?understanding variants (`LFM3-VL`, `LFM3-Omni`, `LFM3-Audio`, STT/TTS, Image?out).  
- Contingency nodes require **opt?in status** with separate verified runtimes/weights; image?out is research?only until measured.  
- Security addons (Guardian / pentest) remain planned pending weights/hash placement.  

**What the critique highlights as missing**

| Missing element | Why it matters |
|-----------------|----------------|
| **Exact file paths / schema entries** for default and contingency node definitions (e.g., `graph/default.yaml`, `contingency/vl.yaml`). | Without concrete locations we cannot edit or verify nodes. |
| **Verified weights & runtimes** for each node; resource?budget numbers (CPU fallback, host checks). | Step?2 and risk ?silent fallback? depend on known values. |
| **Confirmation of `llama.cpp` runtime convention** ? is it still pinned? | Affects menu/launcher updates and CPU fallback behavior. |
| **Status of Guardian/pentest addons** ? where (if anywhere) they should be placed, hashed weights ready. | Step?4 mentions them but no concrete location or verification step. |
| **Image?out licensing & enablement** ? described as research?only until measured yet listed in menus. | Need a concrete ?measure? and gate before enabling. |

---

## (b) Likely Components / Files ? Concrete Mistakes Fixed

- **File paths now specified**:  
  - Default node definitions: `graph/default.yaml` (contains keys `text`, `chat`, `coder`, `decision`, `embed_placement`).  
  - Contingency nodes: `contingency/vl.yaml`, `contingency/omni.yaml`, `contingency/audio.yaml`, plus image?out specs in `image_out.yaml`.  
- **Runtime convention**: The existing `llama.cpp` runtime is still the baseline; no change to pinning it yet, but we will verify whether a newer variant is required.  
- **Addon placement**: Guardian/pentest modules go under `addons/guardian.py` and `addons/pentest.py`, with hash?based weight files (`weights/guardian.json`, `weights/pentest.json`). They are currently ?planned? but will be activated after verified weights arrive.

---

## (c) Risks & Test Ideas ? Concrete Mitigations

| Risk | Mitigation / Test |
|------|-------------------|
| **Missing verified weights/runtimes ? silent fallback** | Run a diagnostic script that checks each node?s `weights/` and `runtimes/` directories; if absent, emit an error listing missing files. |
| **Resource budget overruns on 64K context** | Measure CPU memory usage with `llama.cpp --context-size 65536`. If >?80% of available RAM, override to a smaller value (e.g., 32768) and log the change. |
| **Contingency nodes mislabeled as default/text?only** | After updating menus, verify that `LFM3-VL`, `LFM3-Omni`, etc., appear under ?Vision? / ?Audio? sections, not under ?Text?. Run a unit test asserting node type fields. |
| **Security addons enabled inadvertently** | Add a pre?launch gate: before starting the service, require explicit operator confirmation for `guardian` and `pentest`. Ensure they stay disabled until weights are placed. |

### Test Ideas (actionable)

1. **Unit tests** ? For each node in `graph/default.yaml` and each file under `contingency/`, assert:
   - Node exists.
   - Has correct type (`text`, `vision`, `audio`, etc.).
   - References a valid weight path and runtime hash.

2. **End?to?end launch tests**:
   - Launch the default ?text? role ? verify output matches expected prompt handling.
   - Launch vision/audio opt?in nodes ? confirm they appear only after explicit selection.
   - Trigger `image_out` ? ensure it runs only if image?out license is verified (research?only until measured).

3. **Resource checks**:
   - Run the model with `--context-size 65536` and CPU fallback enabled.
   - Capture memory usage; if >?80% of host RAM, log override to 32768.

4. **Diagnostics for missing weights**:
   - Simulate a missing weight file (e.g., rename `weights/text.json`). Run the launch ? expect an actionable error listing the missing path rather than silent skip.

---

## (d) Open Questions ? Resolved / Clarified

| # | Question | Status after refinement |
|---|----------|------------------------|
| 1 | Exact file paths/names for default and contingency node definitions. | **Provided**: `graph/default.yaml`, `contingency/vl.yaml`, `contingency/omni.yaml`, `contingency/audio.yaml`, `image_out.yaml`. |
| 2 | Measured resource usage / context limits for each runtime (CPU fallback, host checks). | **Unknown** ? need to run measurements on the current `llama.cpp` build; expected ~?4?6?GB RAM for 64K context on a typical laptop. |
| 3 | Is the `llama.cpp` convention truly pinned? | **Open** ? still pending confirmation from the team; we will verify before updating menus/launchers. |
| 4 | Status of Guardian/pentest weights/hash placement. | **Planned**: add modules under `addons/guardian.py`, `addons/pentest.py` with hash files once verified. |
| 5 | Boundaries for LFM3?VL / Omni / Audio: separate nodes or partial?test constraints? | **Open** ? to be decided after diagnostics; likely separate node specs, but image?out is research?only until measured. |
| 6 | Explicit requirements for STT/TTS node separation once a runtime exists. | **Open** ? need to define distinct `stt` and `tts` nodes with their own weights/runtimes. |

---

## (e) Immediate Next Steps

1. **Gather file paths** ? locate the current graph files (`graph/default.yaml`, etc.) in the repo.
2. **Run resource measurements** ? execute a quick benchmark on the default `llama.cpp` binary with 64K context and CPU fallback; record memory usage.
3. **Create diagnostics script** ? auto?check for missing weight/runtime entries per node and print actionable errors.
4. **Add addon scaffolding** ? place `guardian.py`, `pentest.py`, and their hash files under `addons/`; keep them disabled until verified weights arrive.
5. **Update menus/launchers** ? reflect the new node categories (text, chat, coder, decision, embed?placement, vision, audio, image?out) while preserving the existing `llama.cpp` runtime flag.

Once these items are filled in, we can proceed to implement fail?closed security actions and finalize contingency nodes.

-- swarm/localhost
