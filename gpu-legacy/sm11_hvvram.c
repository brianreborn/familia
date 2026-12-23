/* Userspace pager stats + prefetch. Tile *accounting* goes through nvso_client.c / nvso(4). */
#include "sm11_hvvram.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#if !defined(_WIN32)
#include <time.h>
#endif
#ifdef _WIN32
#include <windows.h>
#endif

static struct {
    unsigned long long blocks_staged;
    unsigned long long bytes_staged;
    unsigned long long prefetch_hits;
    double stall_ms;
    int printed;
} g_pager;

int sm11_hvvram_enabled(void) {
    const char * e = getenv("SM11_HVVVRAM");
    if (!e) return 1;
    return atoi(e) != 0;
}

void sm11_hvvram_note_staged(size_t bytes) {
    g_pager.blocks_staged++;
    g_pager.bytes_staged += (unsigned long long)bytes;
}

void sm11_hvvram_note_prefetch(int hit) {
    if (hit) g_pager.prefetch_hits++;
}

void sm11_hvvram_note_stall(double ms) {
    if (ms > 0.0) g_pager.stall_ms += ms;
}

void sm11_hvvram_maybe_prefetch(const void * addr, size_t len) {
    if (!addr || !len) return;
    if (!getenv("SM11_PAGER_PREFETCH") || atoi(getenv("SM11_PAGER_PREFETCH")) == 0) return;
    const char * p = (const char *)addr;
    for (size_t off = 0; off < len; off += 4096) {
        __builtin_prefetch(p + off, 0, 1);
    }
}

void sm11_hvvram_timing_pad(double fetch_ms) {
    const char * e = getenv("SM11_PAGER_TIMING_PAD");
    if (!e || !atoi(e)) return;
    unsigned target = 0;
    const char * tus = getenv("SM11_PAGER_TIMING_PAD_US");
    if (tus) target = (unsigned)atoi(tus);
    if (!target) return;
    double pad_ms = (double)target / 1000.0 - fetch_ms;
    if (pad_ms <= 0.0) return;
#if defined(_WIN32)
    Sleep((DWORD)(pad_ms * 1000.0));
#else
    struct timespec ts;
    ts.tv_sec = (time_t)(pad_ms / 1000.0);
    ts.tv_nsec = (long)((pad_ms - (double)ts.tv_sec * 1000.0) * 1000000.0);
    if (ts.tv_nsec < 0) ts.tv_nsec = 0;
    nanosleep(&ts, NULL);
#endif
}

static int stats_on(void) {
    if (getenv("SM11_PAGER_STATS") && atoi(getenv("SM11_PAGER_STATS"))) return 1;
    if (getenv("GGML_SM11_PAGER_STATS") && atoi(getenv("GGML_SM11_PAGER_STATS"))) return 1;
    return 0;
}

void sm11_hvvram_print_stats(void) {
    if (!stats_on() || g_pager.printed) return;
    g_pager.printed = 1;
    fprintf(stderr,
            "sm11_hvvram: blocks_staged=%llu bytes_staged=%llu prefetch_hits=%llu stall_ms=%.3f\n",
            g_pager.blocks_staged, g_pager.bytes_staged, g_pager.prefetch_hits, g_pager.stall_ms);
}

#if !defined(_WIN32)
static void sm11_hvvram_atexit(void) { sm11_hvvram_print_stats(); }
__attribute__((constructor)) static void sm11_hvvram_ctor(void) {
    atexit(sm11_hvvram_atexit);
}
#endif