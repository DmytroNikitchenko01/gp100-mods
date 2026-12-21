#ifndef GP100_WORD_MEMMOVE_H
#define GP100_WORD_MEMMOVE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * memmove that copies 32-bit words whenever the source and destination share
 * their alignment, in both directions, and bytes otherwise. The result is
 * byte-for-byte that of any memmove.
 *
 * newlib-nano's memmove copies an overlapping move to a higher address one
 * byte at a time. That is the case of the per-sample history shifts in the
 * amp and drive models (memmove(&h[4], h, 36 * sizeof(float))), which then
 * cost several hundred cycles per sample each. The firmware's own memmove
 * (board/memmove.c) uses this function instead.
 *
 * Compile users with -fno-tree-loop-distribute-patterns, or GCC may turn
 * these loops back into a call to memmove.
 */
typedef uint32_t gp100_memmove_word_t __attribute__((__may_alias__));

static inline void *gp100_word_memmove(void *destination,
                                       const void *source,
                                       size_t count)
{
    unsigned char *d = (unsigned char *)destination;
    const unsigned char *s = (const unsigned char *)source;
    const int same_alignment =
        (((uintptr_t)d ^ (uintptr_t)s) & 3u) == 0u;

    if (d == s || count == 0u) {
        return destination;
    }
    if ((uintptr_t)d - (uintptr_t)s >= count) {
        /* Destination below the source, or no overlap: copy upwards. */
        if (same_alignment) {
            gp100_memmove_word_t *dw;
            const gp100_memmove_word_t *sw;

            while (count != 0u && ((uintptr_t)d & 3u) != 0u) {
                *d++ = *s++;
                --count;
            }
            dw = (gp100_memmove_word_t *)(void *)d;
            sw = (const gp100_memmove_word_t *)(const void *)s;
            while (count >= 16u) {
                const uint32_t w0 = sw[0];
                const uint32_t w1 = sw[1];
                const uint32_t w2 = sw[2];
                const uint32_t w3 = sw[3];

                dw[0] = w0;
                dw[1] = w1;
                dw[2] = w2;
                dw[3] = w3;
                dw += 4;
                sw += 4;
                count -= 16u;
            }
            while (count >= 4u) {
                *dw++ = *sw++;
                count -= 4u;
            }
            d = (unsigned char *)dw;
            s = (const unsigned char *)sw;
        }
        while (count != 0u) {
            *d++ = *s++;
            --count;
        }
        return destination;
    }

    /* Destination above the source and overlapping: copy downwards. */
    d += count;
    s += count;
    if (same_alignment) {
        gp100_memmove_word_t *dw;
        const gp100_memmove_word_t *sw;

        while (count != 0u && ((uintptr_t)d & 3u) != 0u) {
            *--d = *--s;
            --count;
        }
        dw = (gp100_memmove_word_t *)(void *)d;
        sw = (const gp100_memmove_word_t *)(const void *)s;
        while (count >= 16u) {
            const uint32_t w3 = sw[-1];
            const uint32_t w2 = sw[-2];
            const uint32_t w1 = sw[-3];
            const uint32_t w0 = sw[-4];

            dw[-1] = w3;
            dw[-2] = w2;
            dw[-3] = w1;
            dw[-4] = w0;
            dw -= 4;
            sw -= 4;
            count -= 16u;
        }
        while (count >= 4u) {
            *--dw = *--sw;
            count -= 4u;
        }
        d = (unsigned char *)dw;
        s = (const unsigned char *)sw;
    }
    while (count != 0u) {
        *--d = *--s;
        --count;
    }
    return destination;
}

#ifdef __cplusplus
}
#endif

#endif
