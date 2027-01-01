# Coupled CPU-GPU memory pool and per-host queues

Issue: #694. Design only. This note adds no code and does not edit graph.yaml.
It does not authorize a scheduler, a coordinator, or a second way to assign work.

An earlier draft (#711) is an unverified model pass and it includes a loopback
address. That draft should not land. This note is the design to review.

## What exists today

A host in the graph records `ram_mib`, `reserve_ram_mib`, and `gpus`.
`vram_mib: 0` means shared memory: the GPU spends host RAM. `vram_mib` null
means the GPU inventory is unknown. `docs/ram-safety.md` is the standing rule:
keep the reserve, do not aim for high RAM use, and on a host under 8 GiB keep
about 2 GiB free after the estimate.

`validate_graph` checks that estimate when the graph is compiled. It is not a
live pool. A GPU node and a CPU node on the same shared-memory host are not
one admission. Each can pass on its own and together they can eat the reserve.

Swarm work is an exclusive lease on the forge: claim, heartbeat, release.
There is no central dispatcher. An idle host gets work by claiming it.

## Pool

One pool per host, on that host. Nothing is summed across the fleet.

```
budget = ram_mib - reserve_ram_mib
```

The budget is split into three parts:

- `cpu-only`: RAM a CPU claim may use, and that a GPU claim may not.
- `gpu-borrowable`: RAM a GPU claim may borrow on a shared-memory host.
- `carve-out`: RAM held back so the GPU path cannot take the whole budget.

Discrete VRAM is not part of this RAM budget. A discrete GPU claim charges
its own `vram_mib` and charges host RAM only for the CPU side of the claim.
Shared memory (`vram_mib: 0`) charges the RAM budget, because there is no
separate VRAM.

How many MiB sit in each part is not decided here. Until that split is
chosen, admission uses the whole budget and still refuses anything that
would cross into the reserve. Inventing a ratio in this note would be a
product decision.

A worker slice is a fixed bundle: GPU on or off, RAM MiB, and CPU threads.
A claim asks for one bundle. It does not ask for an arbitrary byte count.
The bundle table (which profiles exist, and their sizes) is an open decision.
Profiles are per host class (shared-memory phone, discrete GPU, CPU only),
not one global table.

## Admission

Fail closed. Refuse the claim when either is true:

- budget already reserved, plus this claim, would pass `ram_mib` minus
  `reserve_ram_mib` (the reserve would be spent);
- the kernel reports memory pressure.

"High" pressure is not a number yet. Proposed default, until an owner sets
one: refuse when PSI memory is `some` or `full`. `none` is not pressure.
A missing PSI file is not pressure (the host cannot see it); the reserve
check still applies. Do not treat a missing sensor as a pass on the reserve.

A refused claim is not queued locally as if it were running. The host does
not take the forge lease.

## Paired CPU and GPU claim

Partial offload is one reservation, not two races:

1. Reserve the CPU bundle and the GPU bundle together, on this host.
2. If either side does not fit, release both. Do not keep a half claim.
3. Only then take the forge lease.
4. If the forge claim fails, drop the local reservation in the same step.

There is no forge lease the host cannot run, and no local hold that outlives
a failed claim.

## DEVICE_LOST

`DEVICE_LOST` marks that host's GPU slice unhealthy. New claims on that host
use the CPU slice only, until a later measurement clears the GPU slice.
Clearing it is an explicit local check, not a timer guessed here.

An in-flight paired claim does not get a new assigner. Whether it finishes
on the CPU slice or the lease is released is an open decision. Either way,
a replacement run is a new forge claim by whichever host takes it.

## Per-host queues (ULE)

FreeBSD ULE keeps a run queue per CPU, prefers interactive threads, and lets
an idle CPU pull work. Mapped onto this swarm:

| ULE | Familia |
| --- | --- |
| Per-CPU run queue | This host's `~/swarm/queue.json` |
| Interactive vs batch | Two lanes in that file: short and long |
| Idle CPU pulls work | An idle host claims through the forge |
| Work stealing | The same claim. No other path |

The queue file is local. It lists work this host has already leased, in
lane order. It is not a directory of other hosts' queues, and a host does
not read another host's file. That would be a second assignment path.

Lane rule, proposed until an owner replaces it: a job is short when it
declares a token cap at or below the swarm's existing short-token cap.
Anything else is long. When both lanes have work, run short first. Long
runs when short is empty. The formula is the open part; the two lanes are
the design.

Load balancing is the idle host claiming the next unclaimed job on the
forge. It does not receive an assignment from anywhere else. The owner
approval gate on claims stays as it is.

## What this note will not do

- No coordinator and no central queue.
- No second claim API beside the forge lease.
- No edit to graph.yaml, and no new required key, in this change.
- No host addresses, account names, ports, or keys in the design or in
  the queue file. The queue stores issue numbers, lane, and the lease
  deadline. It does not store endpoints.

## Open decisions

1. MiB in `cpu-only`, `gpu-borrowable`, and `carve-out`, per host class.
2. Whether PSI `some` is already "high", or only `full`.
3. The short-vs-long rule, if the token cap is the wrong signal.
4. On `DEVICE_LOST`, finish the current job on CPU, or release the lease.
5. The bundle table: which profiles exist, and their RAM and thread counts.
