"""Smoke test for the HVVRAM Stage 2/3 userspace simulator (no nvso.ko, no device)."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from safe_temp import safe_temp_parent

ROOT = Path(__file__).resolve().parents[1]
NVSO = ROOT / "gpu-legacy" / "nvso"
SIM = NVSO / "tools" / "nvso_stage2_sim.c"
CC = shutil.which("cc") or shutil.which("gcc")


def test_makefile_builds_and_cleans_sim():
    makefile = (NVSO / "Makefile").read_text()
    assert "tools: tools/nvsoctl tools/nvso_stage2_sim" in makefile
    assert "tools/nvso_stage2_sim: tools/nvso_stage2_sim.c include/nvso.h" in makefile
    assert "rm -f tools/nvsoctl tools/nvso_stage2_sim" in makefile
    assert "tools/nvso_stage2_sim" in (NVSO / ".gitignore").read_text().splitlines()


@pytest.mark.skipif(CC is None, reason="needs a C compiler")
def test_sim_builds_strict_and_round_trips():
    work = Path(tempfile.mkdtemp(prefix="nvso-sim-", dir=safe_temp_parent()))
    try:
        exe = work / "nvso_stage2_sim"
        subprocess.run(
            [CC, "-O2", "-Wall", "-Wextra", "-Werror", "-Wmissing-prototypes",
             "-I", str(NVSO / "include"), "-o", str(exe), str(SIM)],
            check=True, capture_output=True, text=True, timeout=120,
        )
        p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        assert p.returncode == 0, p.stderr
        assert p.stdout.strip() == "nvso-stage2-sim: ok (lba_window=64*512B posted=2 bytes=8192)"
    finally:
        shutil.rmtree(work)


# Regression harness: includes the simulator source with its main() renamed, then calls
# the static bounds-checked functions with values whose sums wrap around uint64_t.
# A naive "a + b > limit" check accepts these; the memcpy that follows would then touch
# memory far outside the buffers (the sanitizer build, or a plain crash, shows it).
_HARNESS = r"""
#define main nvso_sim_main_unused
#include "nvso_stage2_sim.c"
#undef main

static int fails;
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)

static void setup(struct sim_domain *dom, uint64_t lba_count)
{
        struct nvssd_queue_export_req q;
        memset(dom, 0, sizeof(*dom));
        dom->domain_id = 1;
        memset(&q, 0, sizeof(q));
        q.domain_id = 1;
        q.geom.depth = 64;
        q.geom.raw_lba_count = lba_count;
        CHECK(sim_queue_export(dom, &q) == 0);
}

static int map(struct sim_domain *dom, uint64_t off, uint64_t size)
{
        struct nvso_map_req m;
        memset(&m, 0, sizeof(m));
        m.domain_id = 1;
        m.flags = NVSO_MAP_READ | NVSO_MAP_WRITE | NVSO_MAP_NVM;
        m.va = 0x10000000ULL;
        m.size = size;
        m.nvm_off = off;
        return sim_map(dom, &m);
}

int main(void)
{
        static uint8_t nvm[SIM_LBA_COUNT * SIM_LBA_BYTES];
        static uint8_t gpu[4096];
        struct sim_domain dom;
        struct nvgpu_dma_desc d;
        const uint64_t va = 0x10000000ULL;

        /* sim_map: nvm_off + size wraps to 512 and used to be accepted */
        setup(&dom, SIM_LBA_COUNT);
        CHECK(map(&dom, UINT64_MAX - 511, 1024) != 0);
        CHECK(map(&dom, 0, UINT64_MAX) != 0);
        /* edge cases still behave: exact window ok, one byte more refused */
        CHECK(map(&dom, 0, SIM_LBA_COUNT * SIM_LBA_BYTES) == 0);
        CHECK(map(&dom, 1, SIM_LBA_COUNT * SIM_LBA_BYTES) != 0);
        CHECK(map(&dom, SIM_LBA_COUNT * SIM_LBA_BYTES, 1) != 0);
        /* lba_count * 512 would wrap: refused, not a tiny wrapped window */
        setup(&dom, (1ULL << 55) + 1);
        CHECK(map(&dom, 0, 512) != 0);

        /* PEER/H2D: src + len wraps */
        setup(&dom, SIM_LBA_COUNT);
        CHECK(map(&dom, 0, 8192) == 0);
        memset(&d, 0, sizeof(d));
        d.src = UINT64_MAX - 15; d.dst = va; d.len = 64; d.dir = NVGPU_DMA_PEER;
        CHECK(sim_dma_post(&dom, nvm, gpu, sizeof(gpu), &d) == -EFAULT);
        d.dir = NVGPU_DMA_H2D;
        CHECK(sim_dma_post(&dom, nvm, gpu, sizeof(gpu), &d) == -EFAULT);

        /* D2H: dst + len wraps */
        memset(&d, 0, sizeof(d));
        d.src = va; d.dst = UINT64_MAX - 15; d.len = 64; d.dir = NVGPU_DMA_D2H;
        CHECK(sim_dma_post(&dom, nvm, gpu, sizeof(gpu), &d) == -EFAULT);

        /* in-window offsets whose sum wraps */
        memset(&d, 0, sizeof(d));
        d.src = 0; d.dst = va + UINT64_MAX - 15; d.len = 64; d.dir = NVGPU_DMA_PEER;
        CHECK(sim_dma_post(&dom, nvm, gpu, sizeof(gpu), &d) == -EFAULT);

        /* last byte ok, one past the end refused */
        memset(&d, 0, sizeof(d));
        d.src = sizeof(gpu) - 1; d.dst = va + 8192 - 1; d.len = 1; d.dir = NVGPU_DMA_PEER;
        CHECK(sim_dma_post(&dom, nvm, gpu, sizeof(gpu), &d) == 0);
        d.len = 2;
        CHECK(sim_dma_post(&dom, nvm, gpu, sizeof(gpu), &d) == -EFAULT);
        memset(&d, 0, sizeof(d));
        d.src = va + 8192 - 1; d.dst = sizeof(gpu) - 1; d.len = 1; d.dir = NVGPU_DMA_D2H;
        CHECK(sim_dma_post(&dom, nvm, gpu, sizeof(gpu), &d) == 0);
        d.len = 2;
        CHECK(sim_dma_post(&dom, nvm, gpu, sizeof(gpu), &d) == -EFAULT);

        puts(fails ? "harness: FAILED" : "harness: ok");
        return fails ? 1 : 0;
}
"""


@pytest.mark.skipif(CC is None, reason="needs a C compiler")
def test_sim_bounds_checks_do_not_wrap():
    work = Path(tempfile.mkdtemp(prefix="nvso-sim-wrap-", dir=safe_temp_parent()))
    try:
        (work / "harness.c").write_text(_HARNESS)
        exe = work / "harness"
        base = [CC, "-O1", "-g", "-Wall", "-Wextra", "-I", str(NVSO / "include"),
                "-I", str(SIM.parent)]
        san = base + ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
        cmd = san + ["-o", str(exe), str(work / "harness.c")]
        if subprocess.run(cmd, capture_output=True, text=True, timeout=120).returncode != 0:
            # no sanitizer runtime on this host: still checks the return codes
            cmd = base + ["-o", str(exe), str(work / "harness.c")]
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120)
        p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        assert p.returncode == 0, p.stdout + p.stderr
        assert p.stdout.strip() == "harness: ok"
    finally:
        shutil.rmtree(work)
