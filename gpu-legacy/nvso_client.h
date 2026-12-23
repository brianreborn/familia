/* Userspace HVVRAM fetch spine: /dev/nvso0 + nvgpu_dma_post (see docs/vvram-ssd/). */
#ifndef NVSO_CLIENT_H
#define NVSO_CLIENT_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

/* 0 = use nvso ioctls for bookkeeping (soft kmod); physical copy still via CUDA until Stage 3 PEER. */
int sm11_nvso_enabled(void);
/* Lazy-open device, domain create, queue export, NVM map. Idempotent. */
int sm11_nvso_ensure(void);
/*
 * Record one host→GPU tile through NVGPU_DMA_POST (H2D dir in ABI).
 * host_src and gpu_dst are opaque addresses (mmap offset / CUdeviceptr).
 * Returns 0 when the ioctl path accepted the descriptor (soft or hardware).
 */
int sm11_nvso_post_h2d(uint64_t host_src, uint64_t gpu_dst, uint32_t len);

#ifdef __cplusplus
}
#endif
#endif