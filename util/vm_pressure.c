#include <sys/mman.h>
#include <sys/stat.h>

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define DEFAULT_PASSES 0UL         /* 0 = run until SIGINT/SIGTERM */
#define DEFAULT_BURST_EVERY 4096UL /* faulted pages between hot bursts */
#define DEFAULT_BURST_PAGES 1024UL /* pages touched per bounded burst */
#define STRIDE_BYTES (64UL * 1024UL * 1024UL)

struct file_slot {
	int fd;
	size_t raw_len;
	size_t map_len;
	size_t arena_off;
	size_t first_page;
	size_t raw_pages;
	size_t map_pages;
};

static volatile sig_atomic_t stop_flag = 0;
static volatile sig_atomic_t info_flag = 0;
static volatile sig_atomic_t dontneed_once = 0;
static volatile sig_atomic_t dontneed_each_round = 0;
static volatile uint8_t sink = 0;

static void
handle_signal(int sig)
{
	switch (sig) {
	case SIGINT:
	case SIGTERM:
		stop_flag = 1;
		break;
	case SIGINFO:
		info_flag = 1;
		break;
	case SIGUSR1:
		dontneed_once = 1;
		break;
	case SIGUSR2:
		dontneed_each_round = !dontneed_each_round;
		break;
	default:
		break;
	}
}

static int
install_handler(int sig)
{
	struct sigaction sa;

	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = handle_signal;
	sigemptyset(&sa.sa_mask);
	return (sigaction(sig, &sa, NULL));
}

static int
round_up_page(size_t n, size_t pagesz, size_t *out)
{
	if (n > SIZE_MAX - (pagesz - 1))
		return (-1);
	*out = ((n + pagesz - 1) / pagesz) * pagesz;
	return (0);
}

static size_t
pick_coprime_stride(size_t npages, size_t pagesz)
{
	size_t stride = (STRIDE_BYTES / pagesz) | 1UL;

	if (npages <= 1)
		return (1);
	if (stride >= npages)
		stride = (npages / 2) | 1UL;
	if (stride == 0)
		stride = 1;

	while (stride > 1) {
		size_t a = stride, b = npages, t;

		while (b != 0) {
			t = a % b;
			a = b;
			b = t;
		}
		if (a == 1)
			break;
		stride += 2;
		if (stride >= npages)
			stride = 1;
	}
	return (stride);
}

static void
run_dontneed_pass(void *arena, size_t total_len)
{
	if (madvise(arena, total_len, MADV_DONTNEED) < 0)
		perror("madvise(MADV_DONTNEED)");
	if (madvise(arena, total_len, MADV_NORMAL) < 0)
		perror("madvise(MADV_NORMAL)");
}

static void
maybe_service_flags(void *arena, size_t total_len, size_t nslots,
    unsigned long round, unsigned long bursts, int *prev_each_round)
{
	int cur_each = dontneed_each_round;

	if (dontneed_once) {
		dontneed_once = 0;
		run_dontneed_pass(arena, total_len);
		fprintf(stderr,
		    "vmpress: round=%lu bursts=%lu one-shot MADV_DONTNEED "
		    "complete\n", round, bursts);
	}

	if (*prev_each_round && !cur_each) {
		if (madvise(arena, total_len, MADV_NORMAL) < 0)
			perror("madvise(MADV_NORMAL)");
	}
	*prev_each_round = cur_each;

	if (info_flag) {
		info_flag = 0;
		fprintf(stderr,
		    "vmpress: round=%lu bursts=%lu files=%zu mapped=%zu bytes "
		    "(%zu MiB) auto_dontneed=%s\n",
		    round, bursts, nslots, total_len,
		    total_len / (1024UL * 1024UL), cur_each ? "on" : "off");
	}
}

static inline int
page_in_raw_file(const struct file_slot *slots, size_t nslots, size_t page_idx)
{
	size_t lo = 0, hi = nslots;

	while (lo < hi) {
		size_t mid = lo + (hi - lo) / 2;
		const struct file_slot *s = &slots[mid];

		if (page_idx < s->first_page)
			hi = mid;
		else if (page_idx >= s->first_page + s->map_pages)
			lo = mid + 1;
		else
			return (page_idx < s->first_page + s->raw_pages);
	}
	return (0);
}

static inline void
double_touch_page(const uint8_t *arena, size_t off)
{
	sink += arena[off];
	__asm__ volatile("" ::: "memory");
	sink += arena[off];
	__asm__ volatile("" ::: "memory");
}

/*
 * Touch a bounded sub-arena window over [0, mapped_pages) using a persistent
 * coprime cursor so hot pages refresh continuously without waiting on a full
 * arena sweep.
 */
static void
touch_hot_burst(const uint8_t *arena, const struct file_slot *slots,
    size_t mapped_slots, size_t mapped_pages, size_t pagesz,
    size_t burst_pages, size_t *cursor, unsigned long *bursts)
{
	size_t stride, k;

	if (mapped_pages == 0 || burst_pages == 0)
		return;
	if (*cursor >= mapped_pages)
		*cursor %= mapped_pages;

	stride = pick_coprime_stride(mapped_pages, pagesz);
	for (k = 0; k < burst_pages && !stop_flag; k++) {
		if (page_in_raw_file(slots, mapped_slots, *cursor))
			double_touch_page(arena, (*cursor) * pagesz);
		*cursor += stride;
		if (*cursor >= mapped_pages)
			*cursor -= mapped_pages;
	}
	(*bursts)++;
}

static void
usage(const char *prog)
{
	fprintf(stderr,
	    "usage: %s [-n passes] [-b burst_every_pages] [-k burst_pages] "
	    "file ...\n", prog);
}

int
main(int argc, char **argv)
{
	struct file_slot *slots = NULL;
	size_t nslots = 0, mapped_slots = 0, mapped_pages = 0;
	size_t total_len = 0, pagesz, i;
	size_t burst_every = DEFAULT_BURST_EVERY;
	size_t burst_pages = DEFAULT_BURST_PAGES;
	size_t cursor = 0, since_burst = 0;
	unsigned long passes = DEFAULT_PASSES, round = 0, bursts = 0;
	uint8_t *arena = MAP_FAILED;
	long ps;
	int ch, prev_each_round = 0, rc = 0;

	ps = sysconf(_SC_PAGESIZE);
	if (ps <= 0) {
		perror("sysconf(_SC_PAGESIZE)");
		return (1);
	}
	pagesz = (size_t)ps;

	while ((ch = getopt(argc, argv, "n:b:k:")) != -1) {
		switch (ch) {
		case 'n':
			passes = strtoul(optarg, NULL, 10);
			break;
		case 'b':
			burst_every = (size_t)strtoull(optarg, NULL, 10);
			break;
		case 'k':
			burst_pages = (size_t)strtoull(optarg, NULL, 10);
			break;
		default:
			usage(argv[0]);
			return (2);
		}
	}

	if (optind >= argc) {
		usage(argv[0]);
		return (2);
	}

	slots = calloc((size_t)(argc - optind), sizeof(*slots));
	if (slots == NULL) {
		perror("calloc");
		return (1);
	}

	if (install_handler(SIGINT) < 0 ||
	    install_handler(SIGTERM) < 0 ||
	    install_handler(SIGINFO) < 0 ||
	    install_handler(SIGUSR1) < 0 ||
	    install_handler(SIGUSR2) < 0) {
		perror("sigaction");
		free(slots);
		return (1);
	}

	/* Phase 1: open files and tally page-rounded mapping sizes. */
	for (i = (size_t)optind; i < (size_t)argc; i++) {
		struct stat st;
		size_t raw_len, map_len;
		int fd;

		fd = open(argv[i], O_RDONLY);
		if (fd < 0) {
			perror(argv[i]);
			rc = 1;
			continue;
		}
		if (fstat(fd, &st) < 0) {
			perror("fstat");
			close(fd);
			rc = 1;
			continue;
		}
		if (!S_ISREG(st.st_mode) || st.st_size <= 0) {
			fprintf(stderr,
			    "%s: skipping (not a non-empty regular file)\n",
			    argv[i]);
			close(fd);
			continue;
		}

		raw_len = (size_t)st.st_size;
		if (round_up_page(raw_len, pagesz, &map_len) != 0 ||
		    map_len > SIZE_MAX - total_len) {
			fprintf(stderr, "%s: size overflow\n", argv[i]);
			close(fd);
			rc = 1;
			goto cleanup;
		}

		slots[nslots].fd = fd;
		slots[nslots].raw_len = raw_len;
		slots[nslots].map_len = map_len;
		slots[nslots].arena_off = total_len;
		slots[nslots].first_page = total_len / pagesz;
		slots[nslots].raw_pages = (raw_len + pagesz - 1) / pagesz;
		slots[nslots].map_pages = map_len / pagesz;
		total_len += map_len;
		nslots++;
	}

	if (total_len == 0)
		goto cleanup;

	/* Reserve the entire contiguous virtual address range up front. */
	arena = mmap(NULL, total_len, PROT_NONE, MAP_ANON | MAP_PRIVATE, -1, 0);
	if (arena == MAP_FAILED) {
		perror("mmap(PROT_NONE)");
		rc = 1;
		goto cleanup;
	}

	/* Phase 2: map each file sequentially, interleaving sub-arena bursts. */
	for (i = 0; i < nslots && !stop_flag; i++) {
		void *addr = arena + slots[i].arena_off;
		void *mapped = mmap(addr, slots[i].map_len, PROT_READ,
		    MAP_PRIVATE | MAP_FIXED, slots[i].fd, 0);
		size_t p;

		close(slots[i].fd);
		slots[i].fd = -1;

		if (mapped == MAP_FAILED) {
			perror("mmap(MAP_FIXED)");
			rc = 1;
			goto cleanup;
		}

		mapped_slots = i + 1;
		mapped_pages = slots[i].first_page + slots[i].map_pages;

		for (p = 0; p < slots[i].raw_len && !stop_flag; p += pagesz) {
			double_touch_page(arena, slots[i].arena_off + p);
			since_burst++;
			if (burst_every > 0 && since_burst >= burst_every) {
				since_burst = 0;
				touch_hot_burst(arena, slots, mapped_slots,
				    mapped_pages, pagesz, burst_pages, &cursor,
				    &bursts);
				maybe_service_flags(arena, total_len, nslots,
				    round, bursts, &prev_each_round);
			}
		}
	}

	/* Steady state: continuous bounded sub-arena bursts (no full sweep). */
	while (!stop_flag && (passes == 0 || round < passes)) {
		touch_hot_burst(arena, slots, mapped_slots, mapped_pages,
		    pagesz, burst_pages, &cursor, &bursts);
		if (cursor < burst_pages) {
			round++;
			if (dontneed_each_round && !stop_flag)
				run_dontneed_pass(arena, total_len);
		}
		maybe_service_flags(arena, total_len, nslots, round, bursts,
		    &prev_each_round);
	}

cleanup:
	return (rc);
}
