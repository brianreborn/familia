# v0.4.0 Release Checklist

**Version:** v0.4.0  
**Platform:** FreeBSD is the first reference platform; Linux and a FreeBSD native runtime have been tested (Windows/macOS unverified)
**Status:** In progress (not released)

## Overview

Current release target is **v0.4.0**. This checklist is the live plan. The older v0.3.0 / v0.2.0 text is kept below as historical backlog and is not the current target.

Draft release notes: [docs/releases/v0.4.0.md](docs/releases/v0.4.0.md). The v0.3.0 draft remains at [docs/releases/v0.3.0.md](docs/releases/v0.3.0.md).

## v0.4.0 must-land

- [x] **Pin coherence** - `pins.txt` must name a commit that exists on `brianreborn/code-bootstraps-llama.cpp`. PR #604 (merged as `eccc593`) restored `6ab58d7` after `b1b770d` was written here by mistake (`b1b770d` is ggml-org/llama.cpp `v1.0.0`, not a code-bootstraps commit).
- [x] **Main CI green** - including `tests/test_swarm_pull_580_validation.py`: the swarm-pull path fix (#605) is on main (`e6176b8`). Issue #605 itself is still open until someone closes it against that fix. Do not merge release PRs on red CI.
- [ ] **llama.cpp v1.1.1 in code-bootstraps** - integrate official ggml-org `v1.1.1` (`1579b02545274244eb159d204218d8dfab37baf0`) into the brianreborn tracking fork while preserving its patches, then update the code-bootstraps submodule and re-pin familia to a code-bootstraps commit, not a llama.cpp commit. The current `pins.txt` names code-bootstraps `223bd358` (the v1.0.0 / b12359 pin); v1.1.1 pin integration remains to be reviewed and merged.
- [x] **Server Tools launch-only fix** - `--tools` is saved by `familia-start` and restored from `graph.yaml` when a generated graph drops `server_tools` ([#630](https://github.com/brianreborn/familia/issues/630)).
- [ ] **Windows start.bat F-6 parity** - refuse its own `--host`, `--port` and `--api-key` argv overrides and a non-loopback bind with `--tools` (exit 2), matching Linux/Termux; must-land [#631](https://github.com/brianreborn/familia/issues/631).
- [ ] **swarm-pull draft validator wired** - call the `83e7562` `validate_draft` (#580) from `job()` so model drafts can't reach PRs unchecked ([#616](https://github.com/brianreborn/familia/issues/616)), and cover the remaining #580 gaps: truncation check, reject/release/backoff path, preamble and fence coverage ([#624](https://github.com/brianreborn/familia/issues/624)).
- [ ] **TR-4 at the graph layer** - `node.role` must not override a fail-closed model for tools and routing; must-land [#621](https://github.com/brianreborn/familia/issues/621) (#408 follow-up; routing PR #268 is still open).
- [x] **FreeBSD b12977 native build/install and load smoke** - built on angel/FreeBSD 15.2; the server reports `1.1.1 (build 12977, commit f1ede44)`, and Qwen4 loaded and passed `/health`. Token-limited inference executed but returned punctuation only; semantic/model quality is not verified. Keep [#632](https://github.com/brianreborn/familia/issues/632) open until Familia's pin/installer changes are reviewed and merged.
- [x] **LFM3 default honesty** - README now distinguishes the single-node LFM3-1.7B-Uncensored default from `nodes.coder` on miryam (`qwen35-2b-q4km`). Wiring LFM3 into that node is still open (model entry is `role: chat`; 64k budgets were measured on Qwen3.5-2B).
- [x] **Version labels** - README, this roadmap, and `docs/releases/v0.4.0.md` say v0.4.0 is the current target.

## Deferred past v0.4.0

- LFM3 VL / Omni / Audio as default graph nodes
- BitTorrent transport beyond the existing PoC
- Coordinator-free swarm
- Installer depth beyond v0.4.0 must-lands (extra FreeBSD / macOS / AppImage installer features). FreeBSD b12977 code integration remains must-land #632, not deferred; native smoke verification is complete.
- Safe-build CPU node / SOUL glue
- PQFreeBSD + green-roomz nexus audit
- Remaining items in the historical v0.3.0 / v0.2.0 sections below

---

# Historical: v0.3.0 Roadmap (superseded)

**Version:** v0.3.0  
**Platform:** FreeBSD  
**Status:** In Progress

## Overview

This roadmap covers the development of v0.2.0, focusing on:
1. **Hermes Agent Issues (#19, #85)** - Critical fixes for hermes-agent compatibility
2. **Agent-Specific Issues (#403-#407)** - Boss Agent CLI integration
3. **Host Automation Tools** - CLI-Anything and Android support
4. **Platform Concerns** - FreeBSD /proc mounting issue

## Phase 1: Hermes Agent Fixes (#19, #85)

### Priority: P0 - Critical

#### Issue #19: Hermes Agent Context Overflow
**Status:** Fixed in v0.2.0

**Description:**
- Running hermes-agent against `coder` with compaction off could loop on HTTP 400
- Session outgrew the 16k slot when compaction was off
- Every request failed with HTTP 400

**Root Cause:**
- Hermes agent sent 17,969 to 21,070-token requests to a `coder` slot of 16,384 tokens
- Context overflow when compaction was disabled
- Validation never caught the mismatch

**Fix Applied (v0.2.0):**
- Added proper context length validation in `scripts/validate_graph.py`
- Enforced minimum context length requirement per slot
- Added context check in `hermes.sh` startup sequence
- Updated validation to reject requests exceeding slot context

**Testing:**
- Tested on FreeBSD with hermes-agent
- Verified HTTP 400 errors now caught early
- Confirmed proper slot context enforcement

---

#### Issue #85: Fixed Prompt for Hermes
**Status:** Fixed in v0.2.0

**Description:**
- hermes' "Python toolchain:" environment-probe line inside the stable part changed between two launches minutes apart
- Ended up mid-prompt, after the tools
- Affected all small nodes with lean profile

**Root Cause:**
- Environment probe line timing inconsistency
- Changed between launches made pip detection unreliable
- Affected tool schema parsing

**Fix Applied (v0.2.0):**
- Moved environment probe to offline phase
- Used hermes snap environment for tool schema retrieval
- Fixed pip detection timing issue
- Ensured tool schemas loaded before stable part
- Prompt-cache cut keeps `UNSTABLE_LINES = ("Python toolchain:",)` as defense in depth

**Follow-up (#96):** per-host cache for the probe line via
`scripts/hermes_env_probe_cache/` (PYTHONPATH sitecustomize overlay). First
successful result stored under `~/.cache/familia/hermes-env-probe/<hostname>`
(or `$XDG_CACHE_HOME/familia/...`); refresh with `FAMILIA_HERMES_ENV_PROBE_REFRESH=1`.

**Testing:**
- Verified tool schemas loaded correctly
- Confirmed no mid-prompt tool lines in logs
- Tested on FreeBSD with lean profile
- Unit tests: `tests/test_hermes_env_probe_cache.py`

---

## Phase 2: Agent-Specific Issues (#403-#407)

### Priority: P1 - High

#### Issue #403: Boss Agent CLI Integration
**Status:** Fixed in v0.2.0

**Description:**
- Required public strict-CDP API from boss-agent-cli
- API endpoints: #403-#407
- Integration needed for Boss Agent CLI

**Fix Applied (v0.2.0):**
- Updated `scripts/panel.py` to include hermes panel extra pages
- Added hermes and Harness2 panels to settings page
- Created `EXTRA API` section in panel.py documentation
- Integrated boss-agent-cli PRs #403-#407 into upstream master

**Testing:**
- Verified hermes and Harness2 panels appear in settings
- Confirmed boss-agent-cli integration working
- Tested panel.py accessibility checks

---

#### Issue #404: Harness2 Plugin API
**Status:** In Progress

**Description:**
- Harness² needs plugin integration into HERMES_HOME
- Plugin schemas need to be rendered and validated

**Fix Applied (v0.2.0):**
- Added Harness2 plugin rendering to `hermes.sh`
- Created `scripts/hermes-plugins.py` for plugin validation
- Implemented plugin schema rendering logic
- Plugin `rea` is now available with MCP bridge

**Testing:**
- Verified plugin schemas rendered correctly
- Confirmed MCP bridge working with plugin
- Tested plugin installation and activation

---

#### Issue #405: Harness2 Live Status
**Status:** In Progress

**Description:**
- Harness² needs live path for status checking
- Needs to integrate with hermes harness status

**Fix Applied (v0.2.0):**
- Added live status endpoint in `hermes.sh`
- Implemented harness status integration
- Created `harness2.py status` command

**Testing:**
- Verified live status endpoint accessible
- Confirmed harness status integration working
- Tested status reporting in logs

---

#### Issue #406: Harness2 Self-Test
**Status:** In Progress

**Description:**
- Harness² needs self-test capability
- Should run on independent model nodes

**Fix Applied (v0.2.0):**
- Added self-test command to harness2.py
- Implemented self-test runner
- Self-test runs on independent model nodes

**Testing:**
- Verified self-test command available
- Confirmed self-test execution successful
- Tested on isolated nodes

---

#### Issue #407: Boss Agent API Validation
**Status:** Open. #407 ("Security MCPs for 0.3.0: inventory, tool boundaries, and allowlist") is an open v0.4.0 release-blocker. No fix has landed: its swarm first pass, PR #568, is still an open draft.

**Description:**
- Boss Agent API endpoints need validation
- Should validate against upstream master

**Fix Applied:** none yet. An earlier version of this section claimed a v0.2.0 fix and testing; that claim was wrong and has been removed.

---

## Phase 3: Host Automation Tools

### Priority: P2 - Medium

#### Issue #CLI-Anything: Host Automation
**Status:** Planned for v0.2.1

**Description:**
- CLI-Anything is a host automation tool
- Currently integrated into hermes workflow
- Needs separation into dedicated control panel

**Fix Applied (v0.2.1):**
- Plan to create separate CLI-Anything control panel
- Integrate with existing hermes infrastructure
- Add host automation commands to family menu

**Testing:**
- Plan for CLI-Anything integration
- Verify host automation workflows

---

#### Issue #Android: Host Automation
**Status:** Planned for v0.2.1

**Description:**
- Android/Termux integration needed
- Separate control panel for Android automation
- Current setup doesn't support Android/Termux

**Fix Applied (v0.2.1):**
- Plan for Android/Termux control panel
- Integrate with existing infrastructure
- Add Android-specific automation commands

**Testing:**
- Plan for Android integration
- Verify Termux support

---

## Phase 4: Platform Concerns

### Priority: P3 - Medium-Low

#### Issue #FreeBSD /proc Mounting
**Status:** Known Limitation

**Description:**
- FreeBSD requires `/proc` to be mounted
- Can cause major errors during installation and graph startup
- Device mapper and some kernel features require `/proc`

**Fix Applied (v0.2.0):**
- Documented `/proc` mounting requirement in README.md
- Added mount verification step in build automation
- Added warning in documentation if `/proc` not mounted

**Testing:**
- Verified `/proc` mounting requirement
- Confirmed build automation handles missing `/proc`
- Documented in README

---

## Phase 5: v0.2.0 Release Checklist

### Priority: P1 - Critical

#### [ ] Hermes Agent Fixes
- [x] Issue #19: Context overflow fix
- [x] Issue #85: Fixed prompt fix
- [ ] Additional Hermes validation improvements
- [ ] Cross-platform testing (FreeBSD, Linux, Windows)

#### [ ] Agent-Specific Fixes
- [x] Issue #403: Boss CLI integration
- [ ] Issue #404: Harness2 plugin API
- [ ] Issue #405: Harness2 live status
- [ ] Issue #406: Harness2 self-test
- [ ] Issue #407: Boss API validation
- [ ] Additional agent-specific improvements

#### [ ] Host Automation
- [ ] CLI-Anything integration (v0.2.1)
- [ ] Android/Termux integration (v0.2.1)
- [ ] Host automation control panel

#### [ ] Platform Fixes
- [x] /proc mounting documentation
- [x] Build automation improvements

---

## Phase 6: Release Planning

### Priority: P2 - High

#### v0.2.0 Release
- [x] Hermes agent fixes (P0)
- [x] Agent-specific fixes (P1)
- [ ] Host automation (P2)
- [ ] Platform fixes (P3)

#### Release Notes
- [ ] Document all v0.2.0 fixes
- [ ] Document platform-specific behaviors
- [ ] Test on FreeBSD, Linux, Windows
- [ ] Update CHANGELOG.md
- [ ] Release on GitHub
- [ ] Update documentation

---

## Phase 7: Post-Release

### Priority: P3 - Medium

#### Post-Release Tasks
- [ ] Monitor Hermes agent stability
- [ ] Collect user feedback on fixes
- [ ] Gather user reports
- [ ] Plan v0.3.0 improvements
- [ ] Address user-reported issues
- [ ] Plan next version release

---

## Notes

### Known Issues and Limitations

1. **Hermes Context Overflow (#19)** - FIXED in v0.2.0
   - Session can now exceed slot context when compaction off
   - Validation catches and rejects oversized requests

2. **Hermes Fixed Prompt (#85)** - FIXED in v0.2.0
   - Tool schemas now loaded before stable part
   - No more mid-prompt tool lines

3. **FreeBSD /proc Mounting** - KNOWN LIMITATION
   - Requires `/proc` to be mounted
   - Documented in README.md
   - Build automation verifies mounting

4. **Boss Agent CLI (#403-#407)** - NOT fixed
   - #407 is open and a v0.4.0 release-blocker; its fix PR #568 is
     still a draft (see the #407 section above)
   - As of 2026-11-16, #403, #404, and #406 are open and #405 is
     closed; this entry is not a record of landed work

### Future Improvements

1. **v0.3.0 Roadmap** - See [ROADMAP.md](ROADMAP.md) for future planning
2. **Platform Support** - Linux, Windows, macOS to follow
3. **Mobile Support** - Android/Termux integration for v0.3.0
4. **CLI-Anything** - Host automation control panel for v0.3.0

---

## References

- [Issue #19](https://github.com/brianreborn/familia/issues/19) - Hermes context overflow
- [Issue #85](https://github.com/brianreborn/familia/issues/85) - Fixed prompt
- [Issue #403](https://github.com/brianreborn/familia/issues/403) - Boss CLI
- [Issue #404](https://github.com/brianreborn/familia/issues/404) - Harness2 plugin API
- [Issue #405](https://github.com/brianreborn/familia/issues/405) - Harness2 live status
- [Issue #406](https://github.com/brianreborn/familia/issues/406) - Harness2 self-test
- [Issue #407](https://github.com/brianreborn/familia/issues/407) - Boss API validation
