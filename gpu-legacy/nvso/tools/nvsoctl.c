/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * nvsoctl - ABI dump, PCI inventory, and soft domain round-trip against /dev/nvso0.
 * Builds on Linux and FreeBSD (no kmod required for -n).
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <stdint.h>
#include <limits.h>

#include "../include/nvso.h"
#include "../include/nvso_ioctl.h"

#ifdef __linux__
#include <dirent.h>
#include <sys/ioctl.h>
#endif
#ifdef __FreeBSD__
#include <sys/ioctl.h>
#endif

#ifdef __FreeBSD__
#ifndef NVSO_PCICONF_COMMAND
#define NVSO_PCICONF_COMMAND "/sbin/pciconf -l"
#endif

static int
parse_pci_field(const char *line, const char *key, unsigned long *value)
{
        const char *p = line;
        size_t klen = strlen(key);
        char *end;

        while ((p = strstr(p, key)) != NULL) {
                if (p == line || p[-1] == ' ' || p[-1] == '\t')
                        break;
                p += klen;
        }
        if (p == NULL)
                return (0);
        errno = 0;
        *value = strtoul(p + klen, &end, 0);
        return (errno == 0 && end != p + klen);
}

static int
parse_pci_ids(const char *line, unsigned long *vendor, unsigned long *device)
{
        unsigned long chip;

        if (parse_pci_field(line, "vendor=", vendor) &&
            parse_pci_field(line, "device=", device))
                return (1);
        /* older pciconf -l: chip=0xDDDDVVVV */
        if (!parse_pci_field(line, "chip=", &chip))
                return (0);
        *vendor = chip & 0xffffUL;
        *device = (chip >> 16) & 0xffffUL;
        return (1);
}
#endif

#ifdef __linux__
static int
read_hex_file(const char *path, unsigned long *value)
{
        char text[64], *end;
        FILE *file;

        file = fopen(path, "r");
        if (file == NULL)
                return (-1);
        if (fgets(text, sizeof(text), file) == NULL) {
                fclose(file);
                return (-1);
        }
        fclose(file);
        errno = 0;
        *value = strtoul(text, &end, 0);
        return (errno == 0 && end != text ? 0 : -1);
}

static int
list_linux_nvidia_devices(void)
{
        const char *root = getenv("NVSO_PCI_SYSFS_ROOT");
        char vendor_path[PATH_MAX], device_path[PATH_MAX];
        struct dirent *entry;
        DIR *devices;
        unsigned long vendor, device;
        int found = 0;

        if (root == NULL || root[0] == '\0')
                root = "/sys/bus/pci/devices";
        devices = opendir(root);
        if (devices == NULL) {
                fprintf(stderr, "nvsoctl: cannot read PCI inventory %s: %s\n",
                    root, strerror(errno));
                return (2);
        }
        printf("NVIDIA PCI inventory (Linux sysfs; PCI identity only, "
            "not driver/CUDA availability):\n");
        while ((entry = readdir(devices)) != NULL) {
                if (entry->d_name[0] == '.')
                        continue;
                if (snprintf(vendor_path, sizeof(vendor_path), "%s/%s/vendor",
                    root, entry->d_name) >= (int)sizeof(vendor_path) ||
                    snprintf(device_path, sizeof(device_path), "%s/%s/device",
                    root, entry->d_name) >= (int)sizeof(device_path))
                        continue;
                if (read_hex_file(vendor_path, &vendor) != 0 ||
                    vendor != 0x10de ||
                    read_hex_file(device_path, &device) != 0)
                        continue;
                /* IDs only: no bus address or other host detail */
                printf("  vendor=0x%04lx device=0x%04lx\n", vendor, device);
                found++;
        }
        closedir(devices);
        if (!found)
                puts("  no NVIDIA PCI functions found");
        else
                printf("  %d NVIDIA PCI function(s)\n", found);
        return (0);
}
#endif

#ifdef __FreeBSD__
static int
list_freebsd_nvidia_devices(void)
{
        char line[512];
        unsigned long vendor, device;
        FILE *pciconf;
        int found = 0;

        pciconf = popen(NVSO_PCICONF_COMMAND, "r");
        if (pciconf == NULL) {
                fprintf(stderr, "nvsoctl: cannot start pciconf: %s\n",
                    strerror(errno));
                return (2);
        }
        printf("NVIDIA PCI inventory (pciconf; PCI identity only, "
            "not driver/CUDA availability):\n");
        while (fgets(line, sizeof(line), pciconf) != NULL) {
                if (!parse_pci_ids(line, &vendor, &device) || vendor != 0x10de)
                        continue;
                /* IDs only: no device name, bus address or subsystem IDs */
                printf("  vendor=0x%04lx device=0x%04lx\n", vendor, device);
                found++;
        }
        if (pclose(pciconf) != 0) {
                fprintf(stderr, "nvsoctl: pciconf failed\n");
                return (2);
        }
        if (!found)
                puts("  no NVIDIA PCI functions found");
        else
                printf("  %d NVIDIA PCI function(s)\n", found);
        return (0);
}
#endif

static int
list_nvidia_devices(void)
{
#ifdef __linux__
        return (list_linux_nvidia_devices());
#elif defined(__FreeBSD__)
        return (list_freebsd_nvidia_devices());
#else
        fprintf(stderr, "nvsoctl: PCI inventory listing is supported on Linux and FreeBSD\n");
        return (2);
#endif
}

static void
usage(const char *argv0)
{
        fprintf(stderr,
            "usage: %s [-n | -l] [-d /dev/nvso0]\n"
            "  -n   dry-run: print ABI and ioctl numbers, then exit 0\n"
            "  -l   list NVIDIA PCI functions from local OS inventory (read-only)\n"
            "  -d   device path (default /dev/nvso0); ignored with -n and -l\n"
            "Without -n: DOMAIN_CREATE + MAP + GATE (+ soft QUEUE_EXPORT/DMA_POST)\n"
            "round-trip. Missing device exits 2. A failed step exits 3.\n"
            "PCI listing does not verify a bound driver, CUDA runtime, or GPU "
            "usability.\n"
            "Soft bookkeeping only — not hardware HVVRAM or SSD firmware.\n", argv0);
}

static void
print_abi(void)
{
        printf("nvso ABI %d (soft domains CAP 0x%x tiles CAP 0x%x)\n",
            NVSO_ABI_VERSION, NVSO_CAP_SOFT_DOMAINS, NVSO_CAP_TILES);
        printf("  NVSO_DOMAIN_CREATE   0x%lx  alias nvso_domain_create\n",
            (unsigned long)NVSO_DOMAIN_CREATE);
        printf("  NVSO_MAP             0x%lx  alias nvso_map\n",
            (unsigned long)NVSO_MAP);
        printf("  NVSSD_QUEUE_EXPORT   0x%lx  alias nvssd_queue_export\n",
            (unsigned long)NVSSD_QUEUE_EXPORT);
        printf("  NVGPU_DMA_POST       0x%lx  alias nvgpu_dma_post\n",
            (unsigned long)NVGPU_DMA_POST);
        printf("  NVSO_DOMAIN_GATE     0x%lx  alias nvso_domain_gate\n",
            (unsigned long)NVSO_DOMAIN_GATE);
        printf("  NVSO_IRQ_ATTACH      0x%lx  alias nvso_irq_attach\n",
            (unsigned long)NVSO_IRQ_ATTACH);
        printf("  NVSO_TILE_PIN        0x%lx  alias nvso_tile_pin\n",
            (unsigned long)NVSO_TILE_PIN);
        printf("  NVSO_TILE_UNPIN      0x%lx  alias nvso_tile_unpin\n",
            (unsigned long)NVSO_TILE_UNPIN);
        printf("  NVSO_TILE_STATS      0x%lx  alias nvso_tile_stats\n",
            (unsigned long)NVSO_TILE_STATS);
}

/* Close and signal failure. A later step must not look like success. */
static int
step_failed(int fd, int rc, uint32_t status)
{
        if (rc < 0 || status != 0) {
                close(fd);
                return 1;
        }
        return 0;
}

int
main(int argc, char **argv)
{
        const char *dev = "/dev/nvso0";
        int opt, dry = 0, list = 0, fd, rc;
        struct nvso_domain_create_req creq;
        struct nvso_map_req mreq;
        struct nvso_domain_gate_req greq;
        struct nvso_irq_attach_req ireq;
        struct nvssd_queue_export_req qreq;
        struct nvgpu_dma_post_req preq;
        struct nvgpu_dma_desc descs[2];
        struct nvso_tile_pin_req treq;
        struct nvso_tile_stats_req sreq;
        struct nvso_tile_unpin_req ureq;
        static char tile_page[4096];

        while ((opt = getopt(argc, argv, "nld:h")) != -1) {
                switch (opt) {
                case 'n': dry = 1; break;
                case 'l': list = 1; break;
                case 'd': dev = optarg; break;
                case 'h': default: usage(argv[0]); return opt == 'h' ? 0 : 1;
                }
        }

        if (list && dry) {
                usage(argv[0]);
                return 1;
        }
        if (list)
                return list_nvidia_devices();

        print_abi();
        if (dry)
                return 0;

        fd = open(dev, O_RDWR);
        if (fd < 0) {
                fprintf(stderr, "nvsoctl: open %s: %s\n", dev, strerror(errno));
                fprintf(stderr,
                    "hint: load soft kmod on FreeBSD (sudo kldload ./nvso.ko)\n");
                return 2;
        }

        memset(&creq, 0, sizeof(creq));
        creq.abi_version = NVSO_ABI_VERSION;
        creq.domain_id = 0; /* prefer 0 */
        creq.pll.clock_khz = 400000;
        creq.pll.voltage_uv = 1000000;
        creq.flags = NVSO_DOM_PRIVATE;
        rc = ioctl(fd, NVSO_DOMAIN_CREATE, &creq);
        printf("DOMAIN_CREATE: ioctl=%d errno=%s status=%u id=%u\n",
            rc, rc < 0 ? strerror(errno) : "0", creq.status, creq.domain_id);
        if (step_failed(fd, rc, creq.status))
                return 3;

        memset(&mreq, 0, sizeof(mreq));
        mreq.domain_id = creq.domain_id;
        mreq.flags = NVSO_MAP_READ | NVSO_MAP_WRITE;
        mreq.va = 0x10000000ULL;
        mreq.size = 0x1000ULL;
        rc = ioctl(fd, NVSO_MAP, &mreq);
        printf("MAP:            ioctl=%d errno=%s status=%u va=0x%llx size=0x%llx\n",
            rc, rc < 0 ? strerror(errno) : "0", mreq.status,
            (unsigned long long)mreq.va, (unsigned long long)mreq.size);
        if (step_failed(fd, rc, mreq.status))
                return 3;

        memset(&greq, 0, sizeof(greq));
        greq.domain_id = creq.domain_id;
        greq.enable = 0; /* gate off */
        rc = ioctl(fd, NVSO_DOMAIN_GATE, &greq);
        printf("GATE(off):      ioctl=%d errno=%s status=%u\n",
            rc, rc < 0 ? strerror(errno) : "0", greq.status);
        if (step_failed(fd, rc, greq.status))
                return 3;
        greq.enable = 1; /* ungate */
        rc = ioctl(fd, NVSO_DOMAIN_GATE, &greq);
        printf("GATE(on):       ioctl=%d errno=%s status=%u\n",
            rc, rc < 0 ? strerror(errno) : "0", greq.status);
        if (step_failed(fd, rc, greq.status))
                return 3;

        memset(&ireq, 0, sizeof(ireq));
        ireq.domain_id = creq.domain_id;
        ireq.irq_hint = 1;
        ireq.notify_user_ptr = 0;
        rc = ioctl(fd, NVSO_IRQ_ATTACH, &ireq);
        printf("IRQ_ATTACH:     ioctl=%d errno=%s status=%u\n",
            rc, rc < 0 ? strerror(errno) : "0", ireq.status);
        if (step_failed(fd, rc, ireq.status))
                return 3;

        memset(&qreq, 0, sizeof(qreq));
        qreq.domain_id = creq.domain_id;
        qreq.geom.queue_id = 1;
        qreq.geom.depth = 64;
        qreq.geom.sq_entry_bytes = 64;
        qreq.geom.cq_entry_bytes = 16;
        qreq.geom.raw_lba_base = 0;
        qreq.geom.raw_lba_count = 1024;
        rc = ioctl(fd, NVSSD_QUEUE_EXPORT, &qreq);
        printf("QUEUE_EXPORT:   ioctl=%d errno=%s status=%u (soft geom)\n",
            rc, rc < 0 ? strerror(errno) : "0", qreq.status);
        if (step_failed(fd, rc, qreq.status))
                return 3;

        memset(descs, 0, sizeof(descs));
        descs[0].src = 0x1000;
        descs[0].dst = 0x2000;
        descs[0].len = 4096;
        descs[0].dir = NVGPU_DMA_PEER;
        descs[1].src = 0x3000;
        descs[1].dst = 0x4000;
        descs[1].len = 512;
        descs[1].dir = NVGPU_DMA_H2D;
        memset(&preq, 0, sizeof(preq));
        preq.domain_id = creq.domain_id;
        preq.ndesc = 2;
        preq.desc_user_ptr = (uint64_t)(uintptr_t)descs;
        rc = ioctl(fd, NVGPU_DMA_POST, &preq);
        printf("DMA_POST:       ioctl=%d errno=%s status=%u soft_flags=0x%x\n",
            rc, rc < 0 ? strerror(errno) : "0", preq.status, preq.soft_flags);
        if (step_failed(fd, rc, preq.status))
                return 3;
        if (preq.soft_flags & NVSO_POST_SOFT)
                printf("  (soft bookkeeping only — no hardware DMA)\n");

        memset(&treq, 0, sizeof(treq));
        treq.domain_id = creq.domain_id;
        treq.host_va = (uint64_t)(uintptr_t)tile_page;
        treq.len = 64;
        treq.gpu_dst = 0;
        rc = ioctl(fd, NVSO_TILE_PIN, &treq);
        printf("TILE_PIN:       ioctl=%d errno=%s status=%u tile_id=%u\n",
            rc, rc < 0 ? strerror(errno) : "0", treq.status, treq.tile_id);
        if (step_failed(fd, rc, treq.status))
                return 3;

        memset(&sreq, 0, sizeof(sreq));
        sreq.domain_id = creq.domain_id;
        rc = ioctl(fd, NVSO_TILE_STATS, &sreq);
        printf("TILE_STATS:     ioctl=%d errno=%s status=%u live=%u bytes=%llu cap=0x%x\n",
            rc, rc < 0 ? strerror(errno) : "0", sreq.status, sreq.tiles_live,
            (unsigned long long)sreq.bytes_pinned, sreq.cap_flags);
        if (step_failed(fd, rc, sreq.status))
                return 3;

        memset(&ureq, 0, sizeof(ureq));
        ureq.domain_id = creq.domain_id;
        ureq.tile_id = treq.tile_id;
        rc = ioctl(fd, NVSO_TILE_UNPIN, &ureq);
        printf("TILE_UNPIN:     ioctl=%d errno=%s status=%u\n",
            rc, rc < 0 ? strerror(errno) : "0", ureq.status);
        if (step_failed(fd, rc, ureq.status))
                return 3;

        close(fd);
        printf("soft round-trip done on %s\n", dev);
        return 0;
}
