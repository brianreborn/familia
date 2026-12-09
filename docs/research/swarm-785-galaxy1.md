# Note9 graph router LAN bind and canonical gateway entrypoint

Issue: https://github.com/brianreborn/familia/issues/785
Runner: galaxy1 (stamp v=1 host=galaxy1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live)
Generated: 2026-11-30 06:41 PST
Approved-content-sha256: fba8c4ef965fdda8d1a12f9a69030f6b5487dd7dfe1ab6a2f9daf201638af635

Status: rough first pass by the swarm pull worker. Section 1 is a read-only
probe run on the runner host (measured). Section 2 is a draft from a small
local open model (http http://127.0.0.1:18080); treat it as unverified until reviewed.

## 1. Read-only probe (measured on galaxy1)

stamp v=1 host=galaxy1 role=swarm-pull prog=swarm-pull@0.2.9.3-live mode=live

No specialized probe for this issue.

## 2. Local model draft (unverified)

# Issue #785 ? Note9 graph router LAN bind and canonical gateway entrypoint

## (a) What the issue asks
Make the Android **Note9** ?Green RoomZ? router reachable as the *canonical* LAN entrypoint on the local network, while still allowing the existing direct coder node to continue working as an operational fallback.  
The change must be expressed declaratively in the graph/protograph recipe and involve startup that owns both processes (no ad?hoc port forwarding).  Non?loopback router binds need a generated per?port API key, but `/health` may stay unauthenticated.  The goal is to validate reachability from another swarm host and record the new gateway and direct?node ports.

---

## (b) Proposed approach & likely components
1. **Update the graph schema / protograph** ? add a new bind for the router?s LAN interface, marking it as a *gateway* and declaring it in a declarative way.  
   - File: unknown path under `graph/` or `protograph/` (e.g., `schema.yaml`, `protograph/green-roomz.yaml`).  

2. **Generate per?port API keys for non?loopback router binds** ? run a startup script that creates the keys and makes them available to the router process.  
   - Script: unknown location, but likely something like `router/generate_keys.sh` or part of `startup/run_graph.sh`.  

3. **Keep `/health` unauthenticated** ? no need to set tokens for that endpoint; just ensure it isn?t tied to a bind that requires auth.  

4. **Graph startup spawns both processes** ? use the existing *graph startup* mechanism (e.g., `startup/run_graph.sh`) so that when the graph starts, it launches the router process and also the direct coder node as separate PIDs.  
   - Command: unknown exact command; probably something like `graph start --name green-roomz` or a wrapper in `startup/`.  

5. **Record ports** ? after startup, note which port numbers are assigned to the new gateway bind and to the direct coder node?s bind.

---

## (c) Risks and test ideas
| Risk | Why it matters | Suggested test |
|------|----------------|----------------|
| Binding conflict with existing gateway | Could break routing or cause loopback confusion. | After changes, run `graph startup` and verify that the router?s LAN address appears as the canonical entrypoint from an external host (ping/curl). |
| Missing per?port API keys for non?loopback binds | Routes may fail if they need a key to authenticate. | Check environment variables or config files after start; test `/health` both unauthenticated and with a token. |
| Direct coder node still needed as fallback | If its binding is removed, traffic might be lost. | From another swarm member, ping/connect to **both** the new router IP and the old direct?node IP; ensure both respond. |
| Graph startup may only launch one process | Requirement: ?Graph startup owns both processes?. | Inspect `ps` after launching; confirm two PIDs are running. |

*Test ideas (unknown specifics)*  
- Use a simple HTTP GET on `/health` from an external host and note whether it requires authentication.  
- Perform reachability checks (`nc -zv <router_ip> 80`, etc.) and also from another swarm member.  
- Record the port numbers assigned to the new gateway bind and the direct node?s bind.

---

## (d) Open questions
- Exact file paths for the graph schema, protograph definition, and router scripts (unknown).  
- How per?port API keys are generated/issued for non?loopback router binds.  
- Whether ?canonical LAN entrypoint? is defined by a specific field in the graph or by network routing tables; need clarification from the team.  
- The precise command that invokes graph startup and spawns both processes (e.g., `graph start --name green-roomz`? unknown).  
- If `/health` remains unauthenticated, does any other service also rely on it for health checks?

*All details above are inferred from the issue title, goal, and requirements; exact file contents or results are unknown.*

-- swarm/galaxy1
