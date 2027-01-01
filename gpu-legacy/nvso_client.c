/* SM11-side client for nvso(4) HVVRAM ioctls. See gpu-legacy/nvso/README.md. */
#include "nvso_client.h"
#include "nvso.h"
#include "nvso_ioctl.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/ioctl.h>

static struct {
    int fd;
    int ready;
    int tried;
    uint32_t domain_id;
} g_nvso;

int sm11_nvso_enabled(void) {
    const char * e = getenv("SM11_NVSO");
    if (e) return atoi(e) != 0;
#ifdef __FreeBSD__
    return 1;
#else
    return 0;
#endif
}

static int open_device(void) {
    const char * dev = getenv("NVSO_DEVICE");
    if (!dev || !dev[0]) dev = "/dev/nvso0";
    g_nvso.fd = open(dev, O_RDWR);
    if (g_nvso.fd < 0) return -1;
    return 0;
}

int sm11_nvso_ensure(void) {
    struct nvso_domain_create_req creq;
    struct nvssd_queue_export_req qreq;
    struct nvso_map_req mreq;
    int rc;

    if (!sm11_nvso_enabled()) return -1;
    if (g_nvso.ready) return 0;
    if (g_nvso.tried) return -1;
    g_nvso.tried = 1;

    if (open_device() != 0) {
        fprintf(stderr, "sm11_nvso: no %s (%s); using direct CUDA staging only\n",
                getenv("NVSO_DEVICE") ? getenv("NVSO_DEVICE") : "/dev/nvso0", strerror(errno));
        return -1;
    }

    memset(&creq, 0, sizeof(creq));
    creq.abi_version = NVSO_ABI_VERSION;
    creq.flags = NVSO_DOM_PRIVATE;
    rc = ioctl(g_nvso.fd, NVSO_DOMAIN_CREATE, &creq);
    if (rc < 0 || creq.status != 0) {
        fprintf(stderr, "sm11_nvso: DOMAIN_CREATE failed (ioctl=%d status=%u)\n", rc, creq.status);
        close(g_nvso.fd);
        g_nvso.fd = -1;
        return -1;
    }
    g_nvso.domain_id = creq.domain_id;

    memset(&qreq, 0, sizeof(qreq));
    qreq.domain_id = g_nvso.domain_id;
    qreq.geom.queue_id = 1;
    qreq.geom.depth = 64;
    /* Kernel rejects sq_entry_bytes == 0. Match nvsoctl soft geometry. */
    qreq.geom.sq_entry_bytes = 64;
    qreq.geom.cq_entry_bytes = 16;
    qreq.geom.raw_lba_base = 0;
    qreq.geom.raw_lba_count = (getenv("NVSO_LBA_COUNT") ? (uint64_t)strtoull(getenv("NVSO_LBA_COUNT"), NULL, 0) : 1024 * 1024);
    rc = ioctl(g_nvso.fd, NVSSD_QUEUE_EXPORT, &qreq);
    if (rc < 0 || qreq.status != 0) {
        fprintf(stderr, "sm11_nvso: QUEUE_EXPORT failed\n");
        close(g_nvso.fd);
        g_nvso.fd = -1;
        return -1;
    }

    memset(&mreq, 0, sizeof(mreq));
    mreq.domain_id = g_nvso.domain_id;
    mreq.flags = NVSO_MAP_READ | NVSO_MAP_WRITE | NVSO_MAP_NVM;
    mreq.va = 0x20000000ULL;
    mreq.size = 0x10000000ULL;
    mreq.nvm_off = 0;
    rc = ioctl(g_nvso.fd, NVSO_MAP, &mreq);
    if (rc < 0 || mreq.status != 0) {
        fprintf(stderr, "sm11_nvso: NVM MAP failed\n");
        close(g_nvso.fd);
        g_nvso.fd = -1;
        return -1;
    }

    g_nvso.ready = 1;
    fprintf(stderr, "sm11_nvso: domain %u ready (soft HVVRAM bookkeeping; load nvso.ko)\n", g_nvso.domain_id);
    return 0;
}

int sm11_nvso_post_h2d(uint64_t host_src, uint64_t gpu_dst, uint32_t len) {
    struct nvgpu_dma_desc desc;
    struct nvgpu_dma_post_req preq;
    int rc;

    if (!sm11_nvso_enabled()) return -1;
    if (!g_nvso.ready && sm11_nvso_ensure() != 0) return -1;
    if (len == 0) return 0;

    memset(&desc, 0, sizeof(desc));
    desc.src = host_src;
    desc.dst = gpu_dst;
    desc.len = len;
    desc.dir = NVGPU_DMA_H2D;

    memset(&preq, 0, sizeof(preq));
    preq.domain_id = g_nvso.domain_id;
    preq.ndesc = 1;
    preq.desc_user_ptr = (uint64_t)(uintptr_t)&desc;

    rc = ioctl(g_nvso.fd, NVGPU_DMA_POST, &preq);
    if (rc < 0 || preq.status != 0) return -1;
    return 0;
}

int sm11_nvso_tile_pin(uint64_t host_src, uint32_t len, uint64_t gpu_dst) {
    struct nvso_tile_pin_req req;
    int rc;

    if (!sm11_nvso_enabled()) return 0;
    if (!g_nvso.ready && sm11_nvso_ensure() != 0) return 0;
    if (len == 0 || host_src == 0) return -1;

    memset(&req, 0, sizeof(req));
    req.domain_id = g_nvso.domain_id;
    req.tile_id = 0;
    req.host_va = host_src;
    req.len = len;
    req.gpu_dst = gpu_dst;
    rc = ioctl(g_nvso.fd, NVSO_TILE_PIN, &req);
    if (rc < 0 || req.status != 0 || req.tile_id == 0) return -1;
    return (int)req.tile_id;
}

int sm11_nvso_tile_unpin(uint32_t tile_id) {
    struct nvso_tile_unpin_req req;
    int rc;

    if (!g_nvso.ready || tile_id == 0) return 0;
    memset(&req, 0, sizeof(req));
    req.domain_id = g_nvso.domain_id;
    req.tile_id = tile_id;
    rc = ioctl(g_nvso.fd, NVSO_TILE_UNPIN, &req);
    if (rc < 0 || req.status != 0) return -1;
    return 0;
}

int sm11_nvso_tile_unpin_all(void) {
    return sm11_nvso_tile_unpin(0);
}