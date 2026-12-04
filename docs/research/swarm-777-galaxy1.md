# Android engine: make MLC LLM the first-class A57 backend

Issue: https://github.com/brianreborn/familia/issues/777
Runner: galaxy1 (stamp v=1 host=galaxy1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-11-30 05:00 PST
Approved-content-sha256: 72389e7a0d6d3813f21fc6315d989130cf0452183faaefb1020af769e91fb7f0

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:18080); treat it as unverified until reviewed.

## 1. Read-only probe (measured on galaxy1)

stamp v=1 host=galaxy1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Issue #777 ? Android engine: make MLC LLM the first?class A57 backend

## (a) What the issue asks
The project wants **MLC LLM** to become the primary inference engine for Android on the A57 devices, replacing or augmenting the existing `llama.cpp` service.  
Key points:

- Preserve every contract that the current *Green?Roomz* backend provides (model identity, capabilities, modalities, context limit, streaming, tool support, health checks, error semantics).  
- Build and run MLC?s compiled **Android/Vulkan** path; keep a CPU fallback only if host policy measures it as acceptable.  
- Keep the model?s required context size unchanged.  
- Treat the engine identity as administrative ? graph roles and user?facing routes stay ontology based.  
- Record metadata for each deployment (artifact, compiler/runtime revision, target ABI/GPU backend, context config, memory reserve, prompt?template hash, task?suite results).  
- Compare MLC against the current `llama.cpp` service on two A57 devices with identical model, prompts, output limits and watchdog behavior.  
- If an MLC build fails or is unsupported, the existing healthy `llama.cpp` service must stay up and a ledger entry explaining the failure should be produced.

In short: **integrate MLC LLM as a normal Familia backend for A57 Android phones**, while keeping the Green?Roomz contract intact and providing a head?to?head benchmark against the baseline `llama.cpp`.

---

## (b) Proposed approach & likely files/components
1. **Build MLC for Android/Vulkan**  
   - Use the pinned revision of MLC source that yields a reproducible build (`unknown` exact commands).  
   - Target the A57?s GPU/ABI; record target ABI/GPU backend in a config file (e.g., `target_abiset.txt`).  

2. **Model package**  
   - Bundle the selected model artifact alongside MLC binaries.  
   - Record artifact hash and metadata (`model_artifact.json`).

3. **Engine integration into Familia**  
   - Create / extend a backend module that implements the same interface as existing backends: routing, health endpoint, watchdog, error semantics.  
   - Keep engine identity administrative; graph roles/routes remain ontology?based (no new user?facing changes).  

4. **Fallback & CPU path**  
   - If host policy measures a CPU fallback as acceptable, add a thin wrapper that falls back to the MLC Android binary when Vulkan is unavailable or unsupported.

5. **Metadata collection**  
   - Write configuration files for: compiler/runtime revision, ABI/GPU target, context limit, memory reserve, prompt?template hash, task?suite results (unknown specifics).  

6. **Ledger & failure handling**  
   - Implement a simple ledger entry generator that logs build failures and explains why MLC is unsupported.

7. **Existing baseline**  
   - Keep the `llama.cpp` service untouched on the second A57 for head?to?head comparison.

---

## (c) Risks & test ideas
| Area | Unknown / to verify |
|------|---------------------|
| **Build steps** | Exact commands, compiler/runtime versions, whether a pre?built Android/Vulkan binary exists. |
| **Context limit** | Must not be reduced; current documented limit is unknown. |
| **Memory reserve** | Size/allocation for MLC engine ? to be measured after build. |
| **Health endpoint & watchdog** | No details on how MLC reports health or triggers a watchdog; need simple `/health` and periodic checks. |
| **CPU fallback threshold** | Undetermined ? decide after host policy review. |

### Test ideas (high?level)
- **Build reproduction**: Pinned revision ? Android/Vulkan binary + model package ? run on an A57, confirm the selected model serves correctly.
- **Health endpoint**: Deploy a `/health` route that returns status (`ok/unhealthy`) and verify a watchdog script detects crashes or timeouts (behavior unknown).
- **Side?by?side benchmark**: Run one A57 with MLC, another with `llama.cpp` baseline; compare outputs for the same prompt set and output limits.
- **Routing & contract**: Use Familia admin UI to route a request to either backend via the same contract; confirm Green?Roomz can resolve both.
- **Failure ledger**: Force a build failure (e.g., wrong revision) and ensure an entry is logged while the existing `llama.cpp` service stays healthy.

---

## (d) Open questions
- Exact steps / commands to compile MLC for Android/Vulkan on A57; is there a ready binary?  
- Required compiler/runtime revision for target ABI/GPU backend.  
- Current model?s documented context limit and whether it can be reduced ? must stay unchanged.  
- Memory reserve allocation size for the MLC engine (unknown).  
- How to record artifact, compiler/revision, etc., in a ledger entry on failure.  
- Specifics of health endpoint format and watchdog timing/behavior.

*All items marked ?unknown? should be researched or measured before implementation.*

-- swarm/galaxy1
