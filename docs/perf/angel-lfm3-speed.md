# Angel LFM3 speed settings

The Angel graph uses 3 threads for both resident LFM3 coder and on-demand LFM3
chat. DFlash2 remains enabled with `draft_max: 15`.

## Short decode comparison

Same 96-token completion workload, same LFM3 and DFlash2 files, temperature 0,
and seeds 3100–3102. Requests were run sequentially on Angel's 4-CPU host.

| Threads | DFlash max | Sample tok/s | Mean tok/s |
|---:|---:|---|---:|
| 2 | 15 | 6.79, 7.41, 6.00 | 6.73 |
| 4 | 15 | 8.79, 7.07, 5.67 | 7.18 |
| 4 | 8 | 7.07, 6.51, 5.17 | 6.25 |
| 3 | 15 | 9.72, 7.69, 6.35 | 7.92 |
| 3, after graph restart | 15 | 9.69, 10.96, 8.71 | 9.79 |

Another benchmark workload was running on the host, so absolute rates varied.
Three threads beat four threads in each matched sample, and lowering DFlash's
draft limit to eight was slower. Keep three threads and the existing draft limit;
repeat the comparison on an otherwise idle host before treating the percentages
as stable.

## SM11 status

Angel's G84 has about 255 MiB of VRAM, far below the 1.1 GB LFM3 target. Current
Angel nodes use CPU placement (`ngl: 0`). The SM11 tuning record shows a narrow
SSM_CONV-only speedup in some short coding runs, but later paired results ranged
from slightly slower to an 8% regression, and longer decode was slower. Other
SM11 op sets regressed more sharply; MUL_MAT remains disabled. Existing correctness
checks also found greedy text differences from CPU. Keep SM11 off for this graph
until a current paired speed and correctness run supports enabling it.
