/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Copyright (c) 2026 familia / green-roomz R&D
 *
 * nvso(4) soft HVVRAM domain bookkeeping — FreeBSD-first research.
 * Soft path: domain_create / map / gate / irq_attach + soft SSD/GPU
 * bookkeeping and host tile pin/unpin/stats. Does not claim real
 * G84/SandForce DMA; CUDA H2D remains the byte mover.
 *
 * Build on FreeBSD: make -f Makefile.kmod
 * On Linux (Grok Bot box): headers + nvsoctl dry-run only; kmod skipped.
 */
#include <sys/param.h>

#ifdef __FreeBSD__

#include <sys/systm.h>
#include <sys/kernel.h>
#include <sys/module.h>
#include <sys/bus.h>
#include <sys/conf.h>
#include <sys/malloc.h>
#include <sys/lock.h>
#include <sys/mutex.h>
#include <sys/fcntl.h>
#include <sys/uio.h>
#include <sys/ioccom.h>
#include <sys/proc.h>
#include <sys/pcpu.h>

#include "../include/nvso.h"
#include "../include/nvso_ioctl.h"
#include "nvso_if.h"
#include "nvso_var.h"

struct nvso_domain *
nvso_domain_lookup(struct nvso_softc *sc, uint32_t id)
{
        uint32_t i;

        if (sc == NULL || id >= NVSO_MAX_DOMAINS)
                return (NULL);
        for (i = 0; i < NVSO_MAX_DOMAINS; i++) {
                if (sc->domains[i].in_use && sc->domains[i].id == id)
                        return (&sc->domains[i]);
        }
        return (NULL);
}

static int
nvso_soft_domain_create(struct nvso_softc *sc, struct nvso_domain_create_req *r)
{
        struct nvso_domain *d;
        uint32_t i, prefer, assigned;

        if (r == NULL)
                return (EINVAL);
        if (r->abi_version != NVSO_ABI_VERSION) {
                r->status = EINVAL;
                return (EINVAL);
        }
        if (sc->ndomains >= NVSO_MAX_DOMAINS) {
                r->status = ENOSPC;
                return (ENOSPC);
        }

        prefer = r->domain_id;
        assigned = ~0u;

        /* Prefer requested id if free and in range. */
        if (prefer < NVSO_MAX_DOMAINS &&
            nvso_domain_lookup(sc, prefer) == NULL) {
                assigned = prefer;
        } else {
                for (i = 0; i < NVSO_MAX_DOMAINS; i++) {
                        if (!sc->domains[i].in_use) {
                                assigned = i;
                                break;
                        }
                }
        }
        if (assigned == ~0u) {
                r->status = ENOSPC;
                return (ENOSPC);
        }

        d = &sc->domains[assigned];
        bzero(d, sizeof(*d));
        d->in_use = 1;
        d->id = assigned;
        d->flags = r->flags;
        d->pll = r->pll;
        d->mmu_handle = r->mmu_handle;
        d->gated = (r->flags & NVSO_DOM_POWER_GATED) ? 1 : 0;
        sc->ndomains++;

        r->domain_id = assigned;
        r->status = 0;
        return (0);
}

static int
nvso_soft_map(struct nvso_softc *sc, struct nvso_map_req *r)
{
        struct nvso_domain *d;
        struct nvso_map_ent *m;
        uint32_t i;

        if (r == NULL)
                return (EINVAL);
        d = nvso_domain_lookup(sc, r->domain_id);
        if (d == NULL) {
                r->status = EINVAL;
                return (EINVAL);
        }
        if (r->size == 0) {
                r->status = EINVAL;
                return (EINVAL);
        }
        if (d->nmaps >= NVSO_MAX_MAPS_PER_DOM) {
                r->status = ENOSPC;
                return (ENOSPC);
        }
        /* Soft only: record VA range; no wire / no IOMMU yet. */
        for (i = 0; i < NVSO_MAX_MAPS_PER_DOM; i++) {
                if (!d->maps[i].used) {
                        m = &d->maps[i];
                        m->used = 1;
                        m->va = r->va;
                        m->size = r->size;
                        m->nvm_off = r->nvm_off;
                        m->flags = r->flags;
                        d->nmaps++;
                        r->status = 0;
                        return (0);
                }
        }
        r->status = ENOSPC;
        return (ENOSPC);
}

static int
nvso_soft_gate(struct nvso_softc *sc, struct nvso_domain_gate_req *r)
{
        struct nvso_domain *d;

        if (r == NULL)
                return (EINVAL);
        d = nvso_domain_lookup(sc, r->domain_id);
        if (d == NULL) {
                r->status = EINVAL;
                return (EINVAL);
        }
        d->gated = (r->enable == 0) ? 1 : 0;
        if (d->gated)
                d->flags |= NVSO_DOM_POWER_GATED;
        else
                d->flags &= ~NVSO_DOM_POWER_GATED;
        r->status = 0;
        return (0);
}

static int
nvso_soft_irq(struct nvso_softc *sc, struct nvso_irq_attach_req *r)
{
        struct nvso_domain *d;

        if (r == NULL)
                return (EINVAL);
        d = nvso_domain_lookup(sc, r->domain_id);
        if (d == NULL) {
                r->status = EINVAL;
                return (EINVAL);
        }
        d->irq_hint = r->irq_hint;
        d->irq_cookie = r->notify_user_ptr;
        r->status = 0;
        return (0);
}

static d_open_t nvso_open;
static d_ioctl_t nvso_ioctl;
static d_priv_dtor_t nvso_fh_dtor;

struct nvso_fh {
        struct nvso_softc *sc;
        uint32_t owned;         /* bitmask of domain ids created on this fd */
};

static struct cdevsw nvso_cdevsw = {
        .d_version = D_VERSION,
        .d_open    = nvso_open,
        .d_ioctl   = nvso_ioctl,
        .d_name    = "nvso",
};

static void
nvso_fh_dtor(void *data)
{
        struct nvso_fh *fh = data;
        struct nvso_softc *sc;
        uint32_t i;

        if (fh == NULL)
                return;
        sc = fh->sc;
        if (sc != NULL) {
                for (i = 0; i < NVSO_MAX_DOMAINS; i++) {
                        struct nvso_domain *d;

                        if ((fh->owned & (1u << i)) == 0)
                                continue;
                        nvso_tile_unpin_domain(sc, curthread, &sc->domains[i]);
                        mtx_lock(&sc->lock);
                        d = &sc->domains[i];
                        if (d->in_use && d->id == i) {
                                bzero(d, sizeof(*d));
                                if (sc->ndomains > 0)
                                        sc->ndomains--;
                        }
                        mtx_unlock(&sc->lock);
                }
        }
        free(fh, M_DEVBUF);
}

static int
nvso_open(struct cdev *dev, int oflags, int devtype, struct thread *td)
{
        struct nvso_fh *fh;
        int error;

        (void)oflags;
        (void)devtype;
        (void)td;
        if (dev->si_drv1 == NULL)
                return (ENXIO);
        fh = malloc(sizeof(*fh), M_DEVBUF, M_WAITOK | M_ZERO);
        fh->sc = dev->si_drv1;
        error = devfs_set_cdevpriv(fh, nvso_fh_dtor);
        if (error != 0) {
                free(fh, M_DEVBUF);
                return (error);
        }
        return (0);
}

static int
nvso_ioctl(struct cdev *dev, u_long cmd, caddr_t data, int fflag, struct thread *td)
{
        struct nvso_softc *sc = dev->si_drv1;
        int error = 0;

        (void)fflag;
        if (sc == NULL)
                return (ENXIO);

        /*
         * Tile pin/unpin wire user pages and may sleep, so those two
         * ioctls take and drop sc->lock inside nvso_tile.c.
         */
        switch (cmd) {
        case NVSO_TILE_PIN:
                return (nvso_kern_tile_pin(sc, td,
                    (struct nvso_tile_pin_req *)(void *)data));
        case NVSO_TILE_UNPIN:
                return (nvso_kern_tile_unpin(sc, td,
                    (struct nvso_tile_unpin_req *)(void *)data));
        default:
                break;
        }

        mtx_lock(&sc->lock);
        switch (cmd) {
        case NVSO_DOMAIN_CREATE:
                error = sc->methods.domain_create(sc,
                    (struct nvso_domain_create_req *)(void *)data);
                if (error == 0) {
                        struct nvso_fh *fh = NULL;
                        struct nvso_domain_create_req *creq =
                            (struct nvso_domain_create_req *)(void *)data;

                        if (devfs_get_cdevpriv((void **)&fh) == 0 &&
                            fh != NULL && creq->domain_id < NVSO_MAX_DOMAINS)
                                fh->owned |= 1u << creq->domain_id;
                }
                break;
        case NVSO_MAP:
                error = sc->methods.map(sc, (struct nvso_map_req *)(void *)data);
                break;
        case NVSSD_QUEUE_EXPORT:
                error = sc->methods.queue_export(sc,
                    (struct nvssd_queue_export_req *)(void *)data);
                break;
        case NVGPU_DMA_POST:
                error = sc->methods.dma_post(sc,
                    (struct nvgpu_dma_post_req *)(void *)data);
                break;
        case NVSO_DOMAIN_GATE:
                error = sc->methods.domain_gate(sc,
                    (struct nvso_domain_gate_req *)(void *)data);
                break;
        case NVSO_IRQ_ATTACH:
                error = sc->methods.irq_attach(sc,
                    (struct nvso_irq_attach_req *)(void *)data);
                break;
        case NVSO_TILE_STATS:
                error = nvso_kern_tile_stats(sc,
                    (struct nvso_tile_stats_req *)(void *)data);
                break;
        default:
                error = ENOTTY;
                break;
        }
        mtx_unlock(&sc->lock);
        return (error);
}

static void
nvso_identify(driver_t *driver, device_t parent)
{
        /*
         * Nexus singleton (same pattern as crypto/ossl, padlock): identify
         * adds a child on bus rescan / kldload so probe/attach run.
         */
        if (!device_is_alive(parent))
                return;
        if (resource_disabled("nvso", 0))
                return;
        if (device_find_child(parent, "nvso", DEVICE_UNIT_ANY) != NULL)
                return;
        /* Order 10: attach after platform devices. */
        if (BUS_ADD_CHILD(parent, 10, "nvso", DEVICE_UNIT_ANY) == NULL)
                device_printf(parent, "nvso: could not add child device\n");
}

static int
nvso_probe(device_t dev)
{
        device_set_desc(dev, "nvso soft HVVRAM domain + SSD DMA research");
        return (BUS_PROBE_DEFAULT);
}

static int
nvso_attach(device_t dev)
{
        struct make_dev_args args;
        struct nvso_softc *sc = device_get_softc(dev);
        int error;

        bzero(sc, sizeof(*sc));
        sc->dev = dev;
        mtx_init(&sc->lock, "nvso", NULL, MTX_DEF);
        sc->methods.domain_create = nvso_soft_domain_create;
        sc->methods.map = nvso_soft_map;
        sc->methods.queue_export = nvso_ssd_queue_export;
        sc->methods.dma_post = nvso_gpu_dma_post;
        sc->methods.domain_gate = nvso_soft_gate;
        sc->methods.irq_attach = nvso_soft_irq;
        sc->ndomains = 0;

        make_dev_args_init(&args);
        args.mda_devsw = &nvso_cdevsw;
        /* Angel inference UID is in group video; root-only 0600 blocked serve tests. */
        args.mda_uid = UID_ROOT;
        args.mda_gid = GID_VIDEO;
        args.mda_mode = 0660;
        args.mda_si_drv1 = sc;
        error = make_dev_s(&args, &sc->cdev, "%s%d", nvso_cdevsw.d_name,
            device_get_unit(dev));
        if (error != 0) {
                mtx_destroy(&sc->lock);
                return (error);
        }

        device_printf(dev,
            "soft domains attached (ABI %d); tile pin accounts host pages; "
            "SSD/GPU DMA still soft bookkeeping\n",
            NVSO_ABI_VERSION);
        return (0);
}

static int
nvso_detach(device_t dev)
{
        struct nvso_softc *sc = device_get_softc(dev);
        uint32_t i;

        if (sc->cdev != NULL) {
                sc->cdev->si_drv1 = NULL;
                destroy_dev(sc->cdev);
                sc->cdev = NULL;
        }
        for (i = 0; i < NVSO_MAX_DOMAINS; i++) {
                if (sc->domains[i].in_use)
                        nvso_tile_unpin_domain(sc, curthread, &sc->domains[i]);
        }
        mtx_destroy(&sc->lock);
        return (0);
}

static device_method_t nvso_methods_table[] = {
        DEVMETHOD(device_identify, nvso_identify),
        DEVMETHOD(device_probe,  nvso_probe),
        DEVMETHOD(device_attach, nvso_attach),
        DEVMETHOD(device_detach, nvso_detach),
        DEVMETHOD_END
};

static driver_t nvso_driver = {
        "nvso",
        nvso_methods_table,
        sizeof(struct nvso_softc),
};

static int
nvso_modevent(module_t mod, int what, void *arg)
{
        device_t *devs;
        int count, i;

        (void)mod;
        (void)arg;

        switch (what) {
        case MOD_LOAD:
                break;
        case MOD_UNLOAD:
                devclass_get_devices(devclass_find(nvso_driver.name), &devs,
                    &count);
                for (i = 0; i < count; i++)
                        device_delete_child(device_get_parent(devs[i]),
                            devs[i]);
                free(devs, M_TEMP);
                break;
        default:
                break;
        }
        return (0);
}

DRIVER_MODULE(nvso, nexus, nvso_driver, nvso_modevent, NULL);
MODULE_VERSION(nvso, 3);

#else /* !__FreeBSD__ */

/* Intentionally empty translation unit on non-FreeBSD. */
int nvso_linux_stub_anchor = 0;

#endif /* __FreeBSD__ */
