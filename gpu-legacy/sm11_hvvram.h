#ifndef SM11_HVVVRAM_H
#define SM11_HVVVRAM_H
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif

int sm11_hvvram_enabled(void);
void sm11_hvvram_note_staged(size_t bytes);
void sm11_hvvram_note_prefetch(int hit);
void sm11_hvvram_note_stall(double ms);
void sm11_hvvram_maybe_prefetch(const void * addr, size_t len);
void sm11_hvvram_timing_pad(double fetch_ms);
void sm11_hvvram_print_stats(void);

#ifdef __cplusplus
}
#endif
#endif