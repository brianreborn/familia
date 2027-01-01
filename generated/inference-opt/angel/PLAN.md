# Angel (G84 / sm11) — inference optimisation log

## Fleet lever (approved 2026-12-24)

- Default **`SM11_GPU_OPS=SSM_CONV`** in `gpu-legacy/scripts/nv-sglrun-env.sh`; `scripts/serve.sh` sources it for nv-sglrun launches.
- Override: `SM11_GPU_OPS=1` (all kernels) or `SM11_GPU_OPS=ROPE` (single-op experiments).

## Per-op bisect (`/tmp/sm11-op-bisect/20261223T172409`)

| case | median tok/s |
|------|----------------|
| ngl0 (CPU weights) | 13.85 |
| partial GPU, cpu_all default | 6.25 |
| SM11_GPU_OPS=1 | 6.27 |
| **SM11_GPU_OPS=SSM_CONV** | **12.47** |

## Coding harness² (`/tmp/lfm3-coding/20261223T170916`)

Median 14.0 tok/s CPU vs 6.2 SM11 vs 3.5 SM11+DFlash2.

## Next

- Restart angel graph so :18200/:18210 pick up SSM_CONV default; A/B coding_bench vs previous run.
- Re-run `OPS=ROPE,RMS_NORM,SOFT_MAX` bisect when G84 is idle (arena failures under contention).