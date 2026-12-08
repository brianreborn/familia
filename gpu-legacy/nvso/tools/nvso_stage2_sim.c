/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Stage 2/3 userspace simulator for HVVRAM (nvssd_queue_export + nvgpu_dma_post).
 * Exercises LBA-window export, NVM-backed domain mapping, and posted peer DMA
 * against an in-memory/file-backed LBA store without requiring nvso.ko.
 */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "nvso.h"

#define SIM_LBA_BYTES 512u
#define SIM_LBA_COUNT 64u

struct sim_domain {
        uint32_t domain_id;
        struct nvssd_queue_geom geom;
        int queue_exported;
        struct nvso_map_req map;
        int mapped;
        uint64_t dma_posted;
        uint64_t dma_bytes;
};

/*
 * sim_range_ok: [off, off + len) lies inside [0, limit). Written without adding
 * off and len, because that sum can wrap around uint64_t and pass a naive check.
 */
static int sim_range_ok(uint64_t off, uint64_t len, uint64_t limit)
{
        return len <= limit && off <= limit - len;
}

static int sim_queue_export(struct sim_domain *dom, struct nvssd_queue_export_req *req)
{
        if (req->domain_id != dom->domain_id || req->geom.depth == 0 ||
            req->geom.raw_lba_count == 0) {
                req->status = EINVAL;
                return -1;
        }
        dom->geom = req->geom;
        dom->queue_exported = 1;
        req->status = 0;
        return 0;
}

static int sim_map(struct sim_domain *dom, struct nvso_map_req *req)
{
        uint64_t window_bytes;
        if (req->domain_id != dom->domain_id || req->size == 0) {
                req->status = EINVAL;
                return -1;
        }
        if ((req->flags & NVSO_MAP_NVM) != 0) {
                if (!dom->queue_exported) {
                        req->status = ENXIO;
                        return -1;
                }
                if (dom->geom.raw_lba_count > UINT64_MAX / SIM_LBA_BYTES) {
                        req->status = ERANGE;
                        return -1;
                }
                window_bytes = dom->geom.raw_lba_count * SIM_LBA_BYTES;
                if (!sim_range_ok(req->nvm_off, req->size, window_bytes)) {
                        req->status = ERANGE;
                        return -1;
                }
        }
        dom->map = *req;
        dom->mapped = 1;
        req->status = 0;
        return 0;
}

static int sim_dma_post(struct sim_domain *dom, uint8_t *nvm_store,
                        uint8_t *gpu_buf, size_t gpu_buf_len,
                        const struct nvgpu_dma_desc *desc)
{
        if (!dom->mapped || desc->len == 0)
                return -EINVAL;
        if (desc->dir == NVGPU_DMA_PEER || desc->dir == NVGPU_DMA_H2D) {
                if (!sim_range_ok(desc->src, desc->len, gpu_buf_len) ||
                    desc->dst < dom->map.va ||
                    !sim_range_ok(desc->dst - dom->map.va, desc->len, dom->map.size))
                        return -EFAULT;
                memcpy(nvm_store + dom->map.nvm_off + (desc->dst - dom->map.va),
                       gpu_buf + desc->src, desc->len);
        } else if (desc->dir == NVGPU_DMA_D2H) {
                if (desc->src < dom->map.va ||
                    !sim_range_ok(desc->src - dom->map.va, desc->len, dom->map.size) ||
                    !sim_range_ok(desc->dst, desc->len, gpu_buf_len))
                        return -EFAULT;
                memcpy(gpu_buf + desc->dst,
                       nvm_store + dom->map.nvm_off + (desc->src - dom->map.va),
                       desc->len);
        } else {
                return -EINVAL;
        }
        dom->dma_posted++;
        dom->dma_bytes += desc->len;
        return 0;
}

int main(void)
{
        uint8_t nvm_store[SIM_LBA_COUNT * SIM_LBA_BYTES];
        uint8_t gpu_src[4096];
        uint8_t gpu_dst[4096];
        struct sim_domain dom;
        struct nvssd_queue_export_req qreq;
        struct nvso_map_req mreq;
        struct nvgpu_dma_desc desc;
        size_t i;

        memset(&dom, 0, sizeof(dom));
        dom.domain_id = 1;
        memset(nvm_store, 0, sizeof(nvm_store));
        memset(gpu_dst, 0, sizeof(gpu_dst));
        for (i = 0; i < sizeof(gpu_src); i++)
                gpu_src[i] = (uint8_t)((i * 13u + 7u) & 0xffu);

        memset(&qreq, 0, sizeof(qreq));
        qreq.domain_id = 1;
        qreq.geom.queue_id = 0;
        qreq.geom.depth = 64;
        qreq.geom.sq_entry_bytes = 64;
        qreq.geom.cq_entry_bytes = 16;
        qreq.geom.raw_lba_base = 0;
        qreq.geom.raw_lba_count = SIM_LBA_COUNT;
        if (sim_queue_export(&dom, &qreq) != 0) {
                fprintf(stderr, "nvso_stage2_sim: queue_export failed\n");
                return 1;
        }

        memset(&mreq, 0, sizeof(mreq));
        mreq.domain_id = 1;
        mreq.flags = NVSO_MAP_READ | NVSO_MAP_WRITE | NVSO_MAP_NVM;
        mreq.va = 0x10000000ULL;
        mreq.size = 8192;
        mreq.nvm_off = 1024;
        if (sim_map(&dom, &mreq) != 0) {
                fprintf(stderr, "nvso_stage2_sim: map failed\n");
                return 1;
        }

        /* Posted peer DMA: GPU -> NVM */
        memset(&desc, 0, sizeof(desc));
        desc.src = 0;
        desc.dst = mreq.va + 512;
        desc.len = sizeof(gpu_src);
        desc.dir = NVGPU_DMA_PEER;
        if (sim_dma_post(&dom, nvm_store, gpu_src, sizeof(gpu_src), &desc) != 0) {
                fprintf(stderr, "nvso_stage2_sim: peer DMA post failed\n");
                return 1;
        }

        /* Readback D2H: NVM -> GPU */
        desc.src = mreq.va + 512;
        desc.dst = 0;
        desc.len = sizeof(gpu_dst);
        desc.dir = NVGPU_DMA_D2H;
        if (sim_dma_post(&dom, nvm_store, gpu_dst, sizeof(gpu_dst), &desc) != 0) {
                fprintf(stderr, "nvso_stage2_sim: D2H DMA post failed\n");
                return 1;
        }

        if (memcmp(gpu_src, gpu_dst, sizeof(gpu_src)) != 0) {
                fprintf(stderr, "nvso_stage2_sim: DMA data mismatch\n");
                return 1;
        }

        /* Bounds check: out-of-range VA must fail */
        desc.src = 0;
        desc.dst = mreq.va + mreq.size;
        desc.len = 64;
        desc.dir = NVGPU_DMA_PEER;
        if (sim_dma_post(&dom, nvm_store, gpu_src, sizeof(gpu_src), &desc) == 0) {
                fprintf(stderr, "nvso_stage2_sim: out-of-range DMA should fail\n");
                return 1;
        }

        printf("nvso-stage2-sim: ok (lba_window=%u*%uB posted=%llu bytes=%llu)\n",
               SIM_LBA_COUNT, SIM_LBA_BYTES,
               (unsigned long long)dom.dma_posted,
               (unsigned long long)dom.dma_bytes);
        return 0;
}
