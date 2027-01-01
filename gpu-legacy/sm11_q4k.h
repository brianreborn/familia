#ifndef SM11_Q4K_H
#define SM11_Q4K_H
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif

/* GGML Q4_K row layout: n must be a multiple of 256. */
size_t sm11_q4k_row_bytes(int n);
void sm11_q4k_dequant_row(const void * w, int n, int row, float * out);

#ifdef __cplusplus
}
#endif
#endif