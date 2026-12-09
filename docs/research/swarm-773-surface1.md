# Flaky test: test_home_menu.py:448 hardcodes port 9931 and ignores returncode

Issue: https://github.com/brianreborn/familia/issues/773
Runner: surface1 (stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-12-09 13:03 PST
Approved-content-sha256: 61f4887b5a763be9451f8006fee012f76338f08e48fb17c5e0b3014e637f067a

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:9931); treat it as unverified until reviewed.

## 1. Read-only probe (measured on surface1)

stamp v=1 host=surface1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

```markdown
# Work Note: Issue #773

## Summary of Problem
The test `tests/test_home_menu.py:448` currently hardcodes a specific port number (9931) and ignores the return code from that check, leading to flaky failures when external routers like 'angel' are active. This results in incorrect behavior on hosts with live 9931 routers.

## Proposed Approach
Bind to localhost instead of hardcoded port, record actual OS-assigned port, and assert returncode. Files involved: `tests/test_home_menu.py`, `scripts/home_catalog.py`. Components: Port binding logic and test assertion.

## Risks and Test Ideas
Risk: Changing the port might break existing behavior if the gateway expects a specific address. Test idea: Run in controlled environment with known router states to verify stability.

## Open Questions
How does the 5-second wait interact with the new binding? Is there a race condition risk in the OS-assigned port check?
```

-- swarm/surface1
