/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Kernel-private softc / soft HVVRAM domain bookkeeping.
 * Soft path only — no claim of G84/SandForce hardware DMA.
 *
 * Include FreeBSD sys headers (param, bus, conf, lock, mutex) before this.
 */
#ifndef _NVSO_VAR_H_
#define _NVSO_VAR_H_

#include "../include/nvso.h"
#include "nvso_if.h"

#ifdef _KERNEL
#include <sys/types.h>
#endif

#ifndef NVSO_MAX_MAPS_PER_DOM
#define NVSO_MAX_MAPS_PER_DOM   64
#endif

struct nvso_map_ent {
        uint64_t        va;
        uint64_t        size;
        uint64_t        nvm_off;
        uint32_t        flags;
        uint32_t        used;           /* 0 = free slot */
};

struct nvso_tile_ent {
        uint32_t        used;
        uint32_t        tile_id;
        uint64_t        host_va;
        uint64_t        gpu_dst;
        uint32_t        len;
        uint32_t        wired;
        pid_t           pid;            /* process whose map was wired */
};

struct nvso_domain {
        uint32_t                id;
        uint32_t                flags;          /* NVSO_DOM_* */
        uint32_t                in_use;
        uint32_t                gated;          /* 1 = power-gated (soft) */
        struct nvso_pll_cfg     pll;
        uint64_t                mmu_handle;
        uint64_t                irq_cookie;
        uint32_t                irq_hint;
        uint32_t                nmaps;
        struct nvso_map_ent     maps[NVSO_MAX_MAPS_PER_DOM];
        int                     has_geom;
        struct nvssd_queue_geom geom;           /* soft export bookkeeping */
        uint32_t                ntiles;
        uint32_t                next_tile_id;
        struct nvso_tile_ent    tiles[NVSO_MAX_TILES];
        uint64_t                bytes_pinned;
        uint64_t                pin_count;
        uint64_t                unpin_count;
};

struct nvso_dma_summary {
        uint32_t        last_ndesc;
        uint32_t        last_domain_id;
        uint32_t        last_bytes;             /* sum of desc lens */
        uint32_t        post_count;             /* soft posts accepted */
};

struct nvso_softc {
        device_t                dev;
        struct cdev            *cdev;
        struct mtx              lock;
        struct nvso_methods     methods;
        uint32_t                ndomains;       /* in-use count */
        struct nvso_domain      domains[NVSO_MAX_DOMAINS];
        struct nvso_dma_summary dma_sum;
};

/* Lookup helpers (nvso.c); backends may call under sc->lock. */
struct nvso_domain *nvso_domain_lookup(struct nvso_softc *sc, uint32_t id);
/* Backends (nvso_ssd.c / nvso_gpu.c) */
int nvso_ssd_queue_export(struct nvso_softc *, struct nvssd_queue_export_req *);
int nvso_gpu_dma_post(struct nvso_softc *, struct nvgpu_dma_post_req *);
/* Kernel handlers. Names differ from ioctl aliases in nvso_ioctl.h. */
int nvso_kern_tile_pin(struct nvso_softc *, struct thread *, struct nvso_tile_pin_req *);
int nvso_kern_tile_unpin(struct nvso_softc *, struct thread *, struct nvso_tile_unpin_req *);
int nvso_kern_tile_stats(struct nvso_softc *, struct nvso_tile_stats_req *);
void nvso_tile_unpin_domain(struct nvso_softc *, struct thread *, struct nvso_domain *);


#endif /* _NVSO_VAR_H_ */
