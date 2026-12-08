# Auto-tester optimisation results

*Model*: `/home/green/.local/share/gguf/hf-meta/xCloudinfo--Nemotron-3.5-Lightning-30B-A3B-Uncensored-xCloud-GGUF/e18faa4e15497dec817a2c32729191b29c5589f0/Nemotron-3.5-Lightning-30B-A3B-Uncensored-xCloud-IQ4_XS.gguf` (17.43 GiB)
*Host*: `angel` (FreeBSD, 24 GiB RAM, 4 CPUs, 24 GiB SSD swap)
*Best configuration*: `--threads 2 --threads-batch 2 --no-repack --load-mode mmap` (5.80 t/s on `pp8+tg8`)

## Critical Memory / Swap Finding: Disable Weight Repacking (`--no-repack`)

For large models relative to system RAM (17.43 GiB model on a 24 GiB host), **disabling weight repacking (`--no-repack` / `--repack 0` / `REPACK=off`) is critical**:
- **With `--repack 1` (default):** `llama.cpp` allocates an additional ~16.4 GiB anonymous `CPU_REPACK` buffer in writable RAM, pushing total memory demand past 24 GiB, causing heavy SSD swap writes (`33M+` pages paged out) and OOM kills (exit 255).
- **With `--no-repack --load-mode mmap`:** Model weights remain in read-only file-backed `mmap`, so clean pages are dropped and re-read from the GGUF file on pressure instead of being written to SSD swap.

## Thread Sweep (`--repack 0 -pg 8,8 -r 1 --no-warmup`)

| Threads | Batch | `pp512` (t/s) | `tg128` (t/s) | `pp8+tg8` (t/s) |
|--------:|------:|--------------:|--------------:|----------------:|
| 1 | 1 | 3.08 | 1.45 | 2.42 |
| 2 | 2 | 5.66 | 4.74 | **5.80** |
| 4 | 4 | 9.31 | 0.67 | 1.04 |

## End-to-End `familia-start` Verification

- Startup (`familia-start` + `angel-nemotron.env`): ready in **7s** (`n_threads = 2`, `--no-repack`, `--load-mode mmap`).
- `/v1/chat/completions` (`prompt_n=21`, `predicted_n=16`): `1.48 t/s` prompt, `1.45 t/s` generation.

## `llama-server` `(threads, threads_batch)` Permutation Benchmark (`--no-repack --load-mode mmap`)

| `threads` | `threads_batch` | Prompt (`pp` t/s) | Generation (`tg` t/s) |
|----------:|----------------:|------------------:|----------------------:|
| 1 | 2 | 7.97 | 1.73 |
| 1 | 4 | 7.77 | 2.59 |
| **2** | **2** | **8.12** | **6.22** |
| 2 | 4 | 7.16 | 5.36 |
| 4 | 4 | 7.71 | 3.32 |

`threads=2, threads_batch=2` wins on both prompt processing (`8.12 t/s`) and token generation (`6.22 t/s`).
