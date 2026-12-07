# Coupled CPU-GPU memory pool, fail-closed admission (#694) - WIP

Status: PARKED work in progress. `scripts/mempool.py` is a standalone model, not wired into any launcher, untested.

- Pool per host = ram_mib - reserve_mib, split into cpu, gpu_borrow and carveout slices.
- Claim = fixed bundle (ram, gpu, threads); CPU+GPU split debited all-or-nothing under one lock.
- Admit only if slice capacity, live MemAvailable minus claim >= reserve, and PSI below limit all pass.
- Unknown or malformed budget, MemAvailable, PSI, size or id = reject. psi_fn and avail_fn have no default.
- Over capacity: reject, or bounded strict-FIFO queue (queue_max, ttl). Queue holds no resources.
- Leaks: lease ttl, idempotent release, reap dead owners, check_invariants().
- DEVICE_LOST: GPU claims fall back to the CPU slice if it fits, else evicted.

TODO: tests (bad input, unknown budget, concurrency, leaks, DEVICE_LOST), ULE queue/claim mapping section,
integration with launch_status.py ledger (multi-process), PSI source for FreeBSD/Android.
