# Model classes: primary and sidecar

Every `models.<name>` entry in `graph.yaml` may carry a `class`:

| class | meaning | RAM accounting |
|---|---|---|
| `primary` (default when the key is absent) | heavyweight work models (coders, chat, vision) | share the swap pool and the resident limit; get what is left after the sidecar budget |
| `sidecar` | small always-resident helpers: router, tuner, embedder, classifier | their own small RAM budget, subtracted before the primary pool; never counted as primaries; never evicted by a primary swap |

```yaml
hosts:
  miryam:
    sidecar_ram_mib: 1536     # optional; default 1024 (or env FAMILIA_SIDECAR_BUDGET_MIB)
models:
  router-0.5b:
    class: sidecar
```

A graph without any `class` key behaves exactly as before: every model is a primary.

## Sidecar budget

Resolution order: `hosts.<h>.sidecar_ram_mib`, else `FAMILIA_SIDECAR_BUDGET_MIB`, else 1024 MiB
(about two small Q4 models of 1B parameters or less, with KV). Set it to 0 to forbid sidecars on a host.

## What is enforced today

* **Schema** (`scripts/graph_types.py`): `models.<m>.class` is `primary|sidecar`; `hosts.<h>.sidecar_ram_mib`
  is an integer of at least 0. Helpers: `model_class(graph, node)`, `sidecar_budget_mib(host)`.
* **validate_graph** (`scripts/validate_graph.py`): the per-host RAM estimate is unchanged (sidecars use real
  RAM, so they stay in the physical total and its reserve check). The sidecar subtotal per host must also fit
  the sidecar budget, otherwise validation fails with an error that names the host, the figures and the fix.
* **Launch admission** (`scripts/launch_status.py admit --class primary|sidecar`, or env
  `FAMILIA_MODEL_CLASS`): primaries are admitted against `MemTotal` minus reserve minus the live sidecar reservations (sidecar RAM
  comes off the pool first; sidecars are never counted as primaries and a primary never evicts one). A sidecar is admitted against the sidecar budget, the live `MemAvailable`
  check and the overall `MemTotal` minus reserve. Over budget returns `LF_OOM_CAP` with the reason.
  Ledger entries without a class are primaries.

## Not on main yet

There is no swap pool, resident limit or eviction code on main. That is the #694 memory-admission work. When it
lands it should treat `class: sidecar` as "never evictable, never counted in the resident limit", using
`graph_types.model_class` and `sidecar_budget_mib`. `scripts/serve.sh` does not pass the class to `admit` yet
and no model in `graph.yaml` is marked `sidecar` yet; both touch files owned by #854 and #700.

The worker stack on the Android phones (`deploy/a57-worker`, `install/lib/models.tsv`) uses the same `class`
key, values and default, and the same rule (sidecar budget subtracted before the primary budget). It sets
its own default of 256 MiB for phones; on a graph host that is `hosts.<h>.sidecar_ram_mib: 256`.
