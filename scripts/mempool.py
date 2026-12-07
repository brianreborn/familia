#!/usr/bin/env python3
"""mempool.py: coupled CPU-GPU host memory pool with fail-closed admission (#694).

Design: docs/design/memory-pool.md. Stdlib only. Not yet wired into any launcher; the
existing launch_status.py admit/release ledger stays the live gate until the design is accepted.

One pool per host = ram_mib - reserve_mib, split into three slices:
  cpu          CPU-only claims
  gpu_borrow   host RAM a shared-memory GPU may borrow
  carveout     fixed GPU-dedicated memory (never given to CPU claims)
A claim is a fixed bundle (ram_mib from cpu, gpu_mib from carveout then gpu_borrow, threads).
A CPU+GPU split claim is debited all-or-nothing under one lock.

Fail closed: any unknown or malformed input (budget, live MemAvailable, PSI, sizes, ids) is a
rejection, never an admission. Nothing here allocates in proportion to a request: claims, queue
and ids are all bounded.
"""
import threading
import time

ADMIT, QUEUED = "ADMIT", "QUEUED"
REJ_BAD_REQUEST = "REJ_BAD_REQUEST"
REJ_UNKNOWN_BUDGET = "REJ_UNKNOWN_BUDGET"
REJ_NO_RESERVE = "REJ_NO_RESERVE"
REJ_NO_CAPACITY = "REJ_NO_CAPACITY"
REJ_PSI = "REJ_PSI"
REJ_PSI_UNKNOWN = "REJ_PSI_UNKNOWN"
REJ_GPU_UNHEALTHY = "REJ_GPU_UNHEALTHY"
REJ_DUPLICATE = "REJ_DUPLICATE"
REJ_POOL_FULL = "REJ_POOL_FULL"
REJ_QUEUE_FULL = "REJ_QUEUE_FULL"

PSI_UNSUPPORTED = object()  # explicit host declaration: no PSI here (avail gate only)
MAX_ID_LEN = 128
MAX_MIB = 1 << 24  # 16 TiB; anything larger is malformed, not "big"


class Decision(object):
    __slots__ = ("code", "detail", "claim_id")

    def __init__(self, code, detail="", claim_id=None):
        self.code, self.detail, self.claim_id = code, detail, claim_id

    @property
    def ok(self):
        return self.code == ADMIT

    def __repr__(self):
        return "Decision(%s, %r)" % (self.code, self.detail)


def _num(v, lo=0):
    """Strict non-negative int MiB/threads; bool, float, None, str and out-of-range are rejected."""
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= MAX_MIB


def read_mem_available_mib(path="/proc/meminfo"):
    """MemAvailable in MiB, or None when unreadable/unparseable (callers fail closed)."""
    try:
        with open(path) as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def read_psi_some_avg10(path="/proc/pressure/memory"):
    """PSI memory 'some' avg10 percent, or None when unavailable/unparseable."""
    try:
        with open(path) as f:
            for line in f:
                if line.startswith("some "):
                    for tok in line.split():
                        if tok.startswith("avg10="):
                            v = float(tok[6:])
                            return v if v == v and v >= 0 else None  # NaN/negative -> unknown
    except (OSError, ValueError):
        pass
    return None


class Bundle(object):
    """Fixed worker profile (MIG-style): host RAM, GPU memory, CPU threads."""
    __slots__ = ("ram_mib", "gpu_mib", "threads")

    def __init__(self, ram_mib=0, gpu_mib=0, threads=0):
        self.ram_mib, self.gpu_mib, self.threads = ram_mib, gpu_mib, threads

    def valid(self):
        return (_num(self.ram_mib) and _num(self.gpu_mib) and _num(self.threads)
                and (self.ram_mib + self.gpu_mib) > 0)


class _Claim(object):
    __slots__ = ("cid", "owner", "cpu", "carve", "borrow", "threads", "expires", "fallback")

    def __init__(self, cid, owner, cpu, carve, borrow, threads, expires, fallback=False):
        self.cid, self.owner, self.cpu, self.carve = cid, owner, cpu, carve
        self.borrow, self.threads, self.expires, self.fallback = borrow, threads, expires, fallback


class MemPool(object):
    """Thread-safe pool. avail_fn() -> MiB or None; psi_fn() -> percent or None, or PSI_UNSUPPORTED.
    Both are required (no silent default): an omitted gate would be a fail-open path."""

    def __init__(self, ram_mib, reserve_mib, cpu_mib, gpu_borrow_mib, carveout_mib, threads,
                 avail_fn, psi_fn, psi_max=10.0, max_claims=64, queue_max=0,
                 lease_s=3600.0, queue_ttl_s=300.0, clock=time.monotonic):
        ints = (ram_mib, reserve_mib, cpu_mib, gpu_borrow_mib, carveout_mib, threads)
        if not all(_num(v) for v in ints):
            raise ValueError("pool budget unknown or malformed: fail closed")
        if cpu_mib + gpu_borrow_mib + carveout_mib > ram_mib - reserve_mib:
            raise ValueError("slices exceed ram_mib - reserve_mib")
        if not callable(avail_fn) or not (callable(psi_fn) or psi_fn is PSI_UNSUPPORTED):
            raise ValueError("avail_fn and psi_fn are required (psi_fn=PSI_UNSUPPORTED to declare no PSI)")
        if not (isinstance(max_claims, int) and 1 <= max_claims <= 4096
                and isinstance(queue_max, int) and 0 <= queue_max <= 4096):
            raise ValueError("max_claims/queue_max out of bounds")
        if not (isinstance(lease_s, (int, float)) and lease_s > 0 and queue_ttl_s > 0):
            raise ValueError("lease_s/queue_ttl_s must be positive")
        self.reserve = reserve_mib
        self.size = {"cpu": cpu_mib, "borrow": gpu_borrow_mib, "carve": carveout_mib, "threads": threads}
        self.used = {"cpu": 0, "borrow": 0, "carve": 0, "threads": 0}
        self.avail_fn, self.psi_fn, self.psi_max = avail_fn, psi_fn, psi_max
        self.max_claims, self.queue_max = max_claims, queue_max
        self.lease_s, self.queue_ttl_s, self.clock = lease_s, queue_ttl_s, clock
        self.gpu_healthy = True
        self._claims = {}
        self._queue = []  # FIFO of (cid, owner, bundle, deadline, allow_fallback); holds no resources
        self._lock = threading.Lock()

    # ---- gates -------------------------------------------------------------------------
    def _gate(self, need_mib):
        """None if live gates pass, else a rejecting Decision."""
        try:
            avail = self.avail_fn()
        except Exception:
            avail = None
        if not _num(avail):
            return Decision(REJ_UNKNOWN_BUDGET, "MemAvailable unknown")
        if avail - need_mib < self.reserve:
            return Decision(REJ_NO_RESERVE, "need %d MiB, avail %d, reserve %d" % (need_mib, avail, self.reserve))
        if self.psi_fn is not PSI_UNSUPPORTED:
            try:
                psi = self.psi_fn()
            except Exception:
                psi = None
            if not isinstance(psi, (int, float)) or isinstance(psi, bool) or psi != psi or psi < 0:
                return Decision(REJ_PSI_UNKNOWN, "PSI unknown")
            if psi >= self.psi_max:
                return Decision(REJ_PSI, "memory pressure %.1f >= %.1f" % (psi, self.psi_max))
        return None

    def _plan(self, b, allow_fallback):
        """(cpu, carve, borrow, fallback) debit plan or a rejecting Decision. Never mutates."""
        ram, gpu = b.ram_mib, b.gpu_mib
        fallback = False
        if gpu and not self.gpu_healthy:
            if not allow_fallback:
                return Decision(REJ_GPU_UNHEALTHY, "GPU slice unhealthy")
            ram, gpu, fallback = ram + gpu, 0, True  # DEVICE_LOST: weights live in the CPU slice
        carve = min(gpu, self.size["carve"] - self.used["carve"])
        borrow = gpu - carve
        if (ram > self.size["cpu"] - self.used["cpu"]
                or borrow > self.size["borrow"] - self.used["borrow"]
                or b.threads > self.size["threads"] - self.used["threads"]):
            return Decision(REJ_NO_CAPACITY, "slice capacity exceeded")
        return ram, carve, borrow, fallback

    def _fits_ever(self, b):
        return (b.ram_mib <= self.size["cpu"] and b.threads <= self.size["threads"]
                and b.gpu_mib <= self.size["carve"] + self.size["borrow"])

    def _debit(self, cid, owner, b, plan, ttl=None):
        cpu, carve, borrow, fb = plan
        self.used["cpu"] += cpu
        self.used["carve"] += carve
        self.used["borrow"] += borrow
        self.used["threads"] += b.threads
        self._claims[cid] = _Claim(cid, owner, cpu, carve, borrow, b.threads,
                                   self.clock() + (ttl or self.lease_s), fb)

    # ---- API ---------------------------------------------------------------------------
    def claim(self, cid, bundle, owner="", allow_cpu_fallback=False):
        """Atomic CPU+GPU claim. Returns Decision; ADMIT only when every gate and slice passes."""
        if not (isinstance(cid, str) and 0 < len(cid) <= MAX_ID_LEN and isinstance(owner, str)
                and len(owner) <= MAX_ID_LEN and isinstance(bundle, Bundle) and bundle.valid()):
            return Decision(REJ_BAD_REQUEST, "malformed claim")
        with self._lock:
            self._reap_locked()
            if cid in self._claims or any(q[0] == cid for q in self._queue):
                return Decision(REJ_DUPLICATE, "claim id in use", cid)
            if len(self._claims) >= self.max_claims:
                return Decision(REJ_POOL_FULL, "max_claims reached")
            plan = self._plan(bundle, allow_cpu_fallback)
            if isinstance(plan, Decision):
                if plan.code == REJ_NO_CAPACITY and self._fits_ever(bundle):
                    return self._enqueue(cid, owner, bundle, allow_cpu_fallback)
                return plan
            if self._queue:  # strict FIFO: never let a newcomer jump a waiting claim
                return self._enqueue(cid, owner, bundle, allow_cpu_fallback)
            gate = self._gate(plan[0] + plan[1] + plan[2])
            if gate:
                return gate
            self._debit(cid, owner, bundle, plan)
            return Decision(ADMIT, "admitted", cid)

    def _enqueue(self, cid, owner, bundle, fb):
        if len(self._queue) >= self.queue_max:
            return Decision(REJ_QUEUE_FULL if self.queue_max else REJ_NO_CAPACITY,
                            "no capacity and queue full/disabled")
        self._queue.append((cid, owner, bundle, self.clock() + self.queue_ttl_s, fb))
        return Decision(QUEUED, "queued", cid)

    def release(self, cid):
        """Idempotent: a second release (or unknown id) credits nothing. Returns True if freed."""
        with self._lock:
            freed = self._release_locked(cid)
            self._drain_locked()
            return freed

    def _release_locked(self, cid):
        c = self._claims.pop(cid, None)
        if c is None:
            return False
        self.used["cpu"] -= c.cpu
        self.used["carve"] -= c.carve
        self.used["borrow"] -= c.borrow
        self.used["threads"] -= c.threads
        return True

    def cancel(self, cid):
        with self._lock:
            n = len(self._queue)
            self._queue = [q for q in self._queue if q[0] != cid]
            return len(self._queue) != n

    def _reap_locked(self, alive_fn=None):
        now = self.clock()
        dead = [c.cid for c in self._claims.values()
                if c.expires <= now or (alive_fn is not None and not self._alive(alive_fn, c.owner))]
        for cid in dead:
            self._release_locked(cid)
        self._queue = [q for q in self._queue if q[3] > now]
        return dead

    @staticmethod
    def _alive(fn, owner):
        try:
            return bool(fn(owner))
        except Exception:
            return True  # liveness unknown: keep the lease; the ttl still bounds it

    def reap(self, alive_fn=None):
        """Free expired leases (and dead owners when alive_fn is given). Returns freed ids."""
        with self._lock:
            dead = self._reap_locked(alive_fn)
            self._drain_locked()
            return dead

    def renew(self, cid):
        with self._lock:
            c = self._claims.get(cid)
            if c is None or c.expires <= self.clock():
                return False
            c.expires = self.clock() + self.lease_s
            return True

    def drain(self):
        """Admit queued claims in FIFO order while the head fits. Returns admitted ids."""
        with self._lock:
            return self._drain_locked()

    def _drain_locked(self):
        out = []
        while self._queue and len(self._claims) < self.max_claims:
            cid, owner, b, deadline, fb = self._queue[0]
            plan = self._plan(b, fb)
            if isinstance(plan, Decision):
                if plan.code == REJ_NO_CAPACITY:
                    break  # head must wait; strict FIFO
                self._queue.pop(0)  # unhealthy GPU w/o fallback: drop, caller re-claims
                continue
            if self._gate(plan[0] + plan[1] + plan[2]):
                break  # unknown/pressure: stay queued, never admit
            self._queue.pop(0)
            self._debit(cid, owner, b, plan)
            out.append(cid)
        return out

    def device_lost(self):
        """GPU slice unhealthy. Existing GPU claims fall back to the CPU slice if it fits,
        else are evicted (returned so the caller stops them). New GPU claims need fallback."""
        with self._lock:
            self.gpu_healthy = False
            evicted = []
            for c in list(self._claims.values()):
                g = c.carve + c.borrow
                if not g or c.fallback:
                    continue
                self.used["carve"] -= c.carve
                self.used["borrow"] -= c.borrow
                if self.used["cpu"] + g <= self.size["cpu"]:
                    self.used["cpu"] += g
                    c.cpu += g
                    c.carve = c.borrow = 0
                    c.fallback = True
                else:
                    self.used["cpu"] -= c.cpu
                    self.used["threads"] -= c.threads
                    del self._claims[c.cid]
                    evicted.append(c.cid)
            self._drain_locked()
            return evicted

    def device_restored(self):
        with self._lock:
            self.gpu_healthy = True

    def check_invariants(self):
        """Raises AssertionError on any accounting drift (used != sum of claims, or out of range)."""
        with self._lock:
            tot = {"cpu": 0, "borrow": 0, "carve": 0, "threads": 0}
            for c in self._claims.values():
                tot["cpu"] += c.cpu
                tot["borrow"] += c.borrow
                tot["carve"] += c.carve
                tot["threads"] += c.threads
            assert tot == self.used, "leak: %r != %r" % (tot, self.used)
            for k, v in self.used.items():
                assert 0 <= v <= self.size[k], "%s out of range: %d" % (k, v)
            assert len(self._claims) <= self.max_claims and len(self._queue) <= self.queue_max
            return True

    def snapshot(self):
        with self._lock:
            return {"used": dict(self.used), "size": dict(self.size), "claims": len(self._claims),
                    "queued": len(self._queue), "gpu_healthy": self.gpu_healthy}
