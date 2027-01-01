/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Host tile pin / unpin / stats.
 * Wires mmap pages so the OS pager keeps one GPU H2D tile resident.
 * Does not move bytes to the GPU; CUDA H2D remains the data path.
 */
#include <sys/param.h>

#ifdef __FreeBSD__

#include <sys/systm.h>
#include <sys/lock.h>
#include <sys/mutex.h>
#include <sys/errno.h>
#include <sys/proc.h>

#include <vm/vm.h>
#include <vm/pmap.h>
#include <vm/vm_map.h>
#include <vm/vm_param.h>

#include "../include/nvso.h"
#include "nvso_if.h"
#include "nvso_var.h"

static int
nvso_tile_kern_errno(int rv)
{
	switch (rv) {
	case KERN_SUCCESS:
		return (0);
	case KERN_INVALID_ADDRESS:
	case KERN_INVALID_ARGUMENT:
		return (EINVAL);
	case KERN_PROTECTION_FAILURE:
		return (EACCES);
	default:
		return (ENOMEM);
	}
}

static vm_map_t
nvso_tile_map(struct thread *td)
{
	if (td == NULL || td->td_proc == NULL || td->td_proc->p_vmspace == NULL)
		return (NULL);
	return (&td->td_proc->p_vmspace->vm_map);
}

static int
nvso_tile_wire(struct thread *td, uint64_t host_va, uint32_t len)
{
	vm_map_t map;
	vm_offset_t start, end, last;
	int rv;

	map = nvso_tile_map(td);
	if (map == NULL)
		return (EINVAL);
	last = (vm_offset_t)host_va + len;
	start = trunc_page((vm_offset_t)host_va);
	end = round_page(last);
	if (last < (vm_offset_t)host_va || end < (vm_offset_t)host_va)
		return (EINVAL);
	rv = vm_map_wire(map, start, end,
	    VM_MAP_WIRE_USER | VM_MAP_WIRE_NOHOLES);
	return (nvso_tile_kern_errno(rv));
}

static void
nvso_tile_unwire_map(vm_map_t map, uint64_t host_va, uint32_t len)
{
	vm_offset_t start, end, last;

	if (map == NULL || len == 0)
		return;
	last = (vm_offset_t)host_va + len;
	start = trunc_page((vm_offset_t)host_va);
	end = round_page(last);
	if (last < (vm_offset_t)host_va || end < (vm_offset_t)host_va)
		return;
	(void)vm_map_unwire(map, start, end,
	    VM_MAP_WIRE_USER | VM_MAP_WIRE_NOHOLES);
}

static void
nvso_tile_unwire(struct thread *td, uint64_t host_va, uint32_t len)
{
	nvso_tile_unwire_map(nvso_tile_map(td), host_va, len);
}

static void
nvso_tile_unwire_pid(pid_t pid, uint64_t host_va, uint32_t len)
{
	struct proc *p;

	if (pid <= 0)
		return;
	p = pfind(pid);
	if (p == NULL)
		return;
	if (p->p_vmspace != NULL)
		nvso_tile_unwire_map(&p->p_vmspace->vm_map, host_va, len);
	PRELE(p);
}

static struct nvso_tile_ent *
nvso_tile_find(struct nvso_domain *d, uint32_t tile_id)
{
	uint32_t i;

	if (d == NULL || tile_id == 0)
		return (NULL);
	for (i = 0; i < NVSO_MAX_TILES; i++) {
		if (d->tiles[i].used && d->tiles[i].tile_id == tile_id)
			return (&d->tiles[i]);
	}
	return (NULL);
}

static struct nvso_tile_ent *
nvso_tile_free_slot(struct nvso_domain *d)
{
	uint32_t i;

	for (i = 0; i < NVSO_MAX_TILES; i++) {
		if (!d->tiles[i].used)
			return (&d->tiles[i]);
	}
	return (NULL);
}

static uint32_t
nvso_tile_assign_id(struct nvso_domain *d, uint32_t prefer)
{
	uint32_t id, n;

	if (prefer != 0 && nvso_tile_find(d, prefer) == NULL)
		return (prefer);
	if (d->next_tile_id == 0)
		d->next_tile_id = 1;
	for (n = 0; n < NVSO_MAX_TILES + 1; n++) {
		id = d->next_tile_id++;
		if (d->next_tile_id == 0)
			d->next_tile_id = 1;
		if (id != 0 && nvso_tile_find(d, id) == NULL)
			return (id);
	}
	return (0);
}

int
nvso_kern_tile_pin(struct nvso_softc *sc, struct thread *td,
    struct nvso_tile_pin_req *r)
{
	struct nvso_domain *d;
	struct nvso_tile_ent *t;
	uint32_t assigned;
	int error;

	if (sc == NULL || r == NULL)
		return (EINVAL);
	if (r->len == 0 || r->len > NVSO_TILE_MAX_BYTES || r->host_va == 0) {
		r->status = EINVAL;
		return (EINVAL);
	}

	mtx_lock(&sc->lock);
	d = nvso_domain_lookup(sc, r->domain_id);
	if (d == NULL) {
		mtx_unlock(&sc->lock);
		r->status = EINVAL;
		return (EINVAL);
	}
	if (d->ntiles >= NVSO_MAX_TILES) {
		mtx_unlock(&sc->lock);
		r->status = ENOSPC;
		return (ENOSPC);
	}
	if (r->tile_id != 0 && nvso_tile_find(d, r->tile_id) != NULL) {
		mtx_unlock(&sc->lock);
		r->status = EEXIST;
		return (EEXIST);
	}
	mtx_unlock(&sc->lock);

	/* vm_map_wire may sleep; do not hold sc->lock. */
	error = nvso_tile_wire(td, r->host_va, r->len);
	if (error != 0) {
		r->status = (uint32_t)error;
		return (error);
	}

	mtx_lock(&sc->lock);
	d = nvso_domain_lookup(sc, r->domain_id);
	if (d == NULL || d->ntiles >= NVSO_MAX_TILES) {
		mtx_unlock(&sc->lock);
		nvso_tile_unwire(td, r->host_va, r->len);
		r->status = (d == NULL) ? EINVAL : ENOSPC;
		return ((int)r->status);
	}
	assigned = nvso_tile_assign_id(d, r->tile_id);
	t = nvso_tile_free_slot(d);
	if (assigned == 0 || t == NULL) {
		mtx_unlock(&sc->lock);
		nvso_tile_unwire(td, r->host_va, r->len);
		r->status = ENOSPC;
		return (ENOSPC);
	}
	t->used = 1;
	t->tile_id = assigned;
	t->host_va = r->host_va;
	t->gpu_dst = r->gpu_dst;
	t->len = r->len;
	t->wired = 1;
	t->pid = (td != NULL && td->td_proc != NULL) ? td->td_proc->p_pid : 0;
	d->ntiles++;
	d->bytes_pinned += r->len;
	d->pin_count++;
	r->tile_id = assigned;
	r->status = 0;
	mtx_unlock(&sc->lock);
	return (0);
}

static void
nvso_tile_release_one(struct nvso_softc *sc, struct thread *td,
    struct nvso_domain *d, struct nvso_tile_ent *t)
{
	uint64_t host_va;
	uint32_t len, wired;
	pid_t pid;

	host_va = t->host_va;
	len = t->len;
	wired = t->wired;
	pid = t->pid;
	if (d->bytes_pinned >= len)
		d->bytes_pinned -= len;
	else
		d->bytes_pinned = 0;
	if (d->ntiles > 0)
		d->ntiles--;
	d->unpin_count++;
	bzero(t, sizeof(*t));
	mtx_unlock(&sc->lock);
	if (wired) {
		if (td != NULL && td->td_proc != NULL && td->td_proc->p_pid == pid)
			nvso_tile_unwire(td, host_va, len);
		else
			nvso_tile_unwire_pid(pid, host_va, len);
	}
	mtx_lock(&sc->lock);
}

int
nvso_kern_tile_unpin(struct nvso_softc *sc, struct thread *td,
    struct nvso_tile_unpin_req *r)
{
	struct nvso_domain *d;
	struct nvso_tile_ent *t;
	uint32_t i;

	if (sc == NULL || r == NULL)
		return (EINVAL);

	mtx_lock(&sc->lock);
	d = nvso_domain_lookup(sc, r->domain_id);
	if (d == NULL) {
		mtx_unlock(&sc->lock);
		r->status = EINVAL;
		return (EINVAL);
	}
	if (r->tile_id == 0) {
		for (i = 0; i < NVSO_MAX_TILES; i++) {
			if (d->tiles[i].used)
				nvso_tile_release_one(sc, td, d, &d->tiles[i]);
		}
		r->status = 0;
		mtx_unlock(&sc->lock);
		return (0);
	}
	t = nvso_tile_find(d, r->tile_id);
	if (t == NULL) {
		mtx_unlock(&sc->lock);
		r->status = ENOENT;
		return (ENOENT);
	}
	nvso_tile_release_one(sc, td, d, t);
	r->status = 0;
	mtx_unlock(&sc->lock);
	return (0);
}

int
nvso_kern_tile_stats(struct nvso_softc *sc, struct nvso_tile_stats_req *r)
{
	struct nvso_domain *d;
	uint32_t i;

	if (sc == NULL || r == NULL)
		return (EINVAL);

	r->tiles_live = 0;
	r->bytes_pinned = 0;
	r->pin_count = 0;
	r->unpin_count = 0;
	r->cap_flags = NVSO_CAP_SOFT_DOMAINS | NVSO_CAP_TILES;

	if (r->domain_id == 0) {
		for (i = 0; i < NVSO_MAX_DOMAINS; i++) {
			d = &sc->domains[i];
			if (!d->in_use)
				continue;
			r->tiles_live += d->ntiles;
			r->bytes_pinned += d->bytes_pinned;
			r->pin_count += d->pin_count;
			r->unpin_count += d->unpin_count;
		}
		r->status = 0;
		return (0);
	}
	d = nvso_domain_lookup(sc, r->domain_id);
	if (d == NULL) {
		r->status = EINVAL;
		return (EINVAL);
	}
	r->tiles_live = d->ntiles;
	r->bytes_pinned = d->bytes_pinned;
	r->pin_count = d->pin_count;
	r->unpin_count = d->unpin_count;
	r->status = 0;
	return (0);
}

void
nvso_tile_unpin_domain(struct nvso_softc *sc, struct thread *td,
    struct nvso_domain *d)
{
	uint32_t i;

	if (sc == NULL || d == NULL)
		return;
	mtx_lock(&sc->lock);
	for (i = 0; i < NVSO_MAX_TILES; i++) {
		if (d->tiles[i].used)
			nvso_tile_release_one(sc, td, d, &d->tiles[i]);
	}
	mtx_unlock(&sc->lock);
}

#else /* !__FreeBSD__ */

int nvso_tile_linux_anchor = 0;

#endif /* __FreeBSD__ */
