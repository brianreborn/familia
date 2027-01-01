/* Q4_K row dequant for staged SM11 matvec (LFM3 weights). Layout matches ggml block_q4_K. */
#include "sm11_q4k.h"
#include <stdint.h>
#include <string.h>

#define QK_K 256
#define K_SCALE_SIZE 12

typedef uint16_t ggml_half;

typedef struct {
    ggml_half d;
    ggml_half dmin;
    uint8_t scales[K_SCALE_SIZE];
    uint8_t qs[QK_K / 2];
} block_q4_K;

static inline float ggml_fp16_to_fp32(ggml_half h) {
    const uint32_t w = (uint32_t)h << 16;
    const uint32_t sign = w & 0x80000000u;
    uint32_t exp = (w >> 23) & 0xFFu;
    uint32_t mant = w & 0x7FFFFFu;
    if (exp == 0) {
        if (mant == 0) {
            uint32_t bits = sign;
            float f;
            memcpy(&f, &bits, sizeof f);
            return f;
        }
        exp = 1;
        while ((mant & 0x800000u) == 0) {
            mant <<= 1;
            exp--;
        }
        mant &= 0x7FFFFFu;
    } else if (exp == 255) {
        uint32_t bits = sign | 0x7F800000u | mant;
        float f;
        memcpy(&f, &bits, sizeof f);
        return f;
    }
    exp = exp + (127 - 15);
    uint32_t bits = sign | (exp << 23) | (mant << 13);
    float f;
    memcpy(&f, &bits, sizeof f);
    return f;
}

static inline void get_scale_min_k4(int j, const uint8_t * q, uint8_t * d, uint8_t * m) {
    if (j < 4) {
        *d = q[j] & 63;
        *m = q[j + 4] & 63;
    } else {
        *d = (q[j + 4] & 0xF) | ((q[j - 4] >> 6) << 4);
        *m = (q[j + 4] >> 4) | ((q[j - 0] >> 6) << 4);
    }
}

static void dequantize_row_q4_K_blocks(const block_q4_K * x, float * y, int k) {
    const int nb = k / QK_K;
    for (int i = 0; i < nb; i++) {
        const uint8_t * q = x[i].qs;
        const float d = ggml_fp16_to_fp32(x[i].d);
        const float min = ggml_fp16_to_fp32(x[i].dmin);
        int is = 0;
        uint8_t sc, m;
        for (int j = 0; j < QK_K; j += 64) {
            get_scale_min_k4(is + 0, x[i].scales, &sc, &m);
            const float d1 = d * (float)sc;
            const float m1 = min * (float)m;
            get_scale_min_k4(is + 1, x[i].scales, &sc, &m);
            const float d2 = d * (float)sc;
            const float m2 = min * (float)m;
            for (int l = 0; l < 32; ++l) {
                *y++ = d1 * (float)(q[l] & 0xF) - m1;
            }
            for (int l = 0; l < 32; ++l) {
                *y++ = d2 * (float)(q[l] >> 4) - m2;
            }
            q += 32;
            is += 2;
        }
    }
}

size_t sm11_q4k_row_bytes(int n) {
    return (size_t)(n / QK_K) * sizeof(block_q4_K);
}

void sm11_q4k_dequant_row(const void * w, int n, int row, float * out) {
    const block_q4_K * base = (const block_q4_K *)w;
    const size_t blocks_per_row = (size_t)(n / QK_K);
    dequantize_row_q4_K_blocks(base + (size_t)row * blocks_per_row, out, n);
}