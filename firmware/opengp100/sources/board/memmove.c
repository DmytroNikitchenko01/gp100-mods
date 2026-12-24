/* The firmware's memmove, in place of newlib-nano's (see audio/dsp/word_memmove.h).
 * It sits in ITCM: the amp and drive models call it every sample from SDRAM, and the flash
 * code may call it while FlexSPI is busy. Built with -fno-tree-loop-distribute-patterns
 * (cmake/firmware.cmake) so that GCC cannot turn its loops into a call to memmove. */
#include <stdint.h>
#include <string.h>

#include "audio/dsp/word_memmove.h"

__attribute__((section(".ramfunc.memmove"), noinline))
static void *word_memmove(void *destination, const void *source, size_t count)
{
    return gp100_word_memmove(destination, source, count);
}

/* Most calls are the biquad history shifts GCC makes of the filters' loops: one to three aligned words, which
 * are loaded before any is stored, so an overlap is safe. */
__attribute__((section(".ramfunc.memmove")))
void *memmove(void *destination, const void *source, size_t count)
{
    gp100_memmove_word_t *d = (gp100_memmove_word_t *)destination;
    const gp100_memmove_word_t *s = (const gp100_memmove_word_t *)source;

    if (count > 12u || (((uintptr_t)d | (uintptr_t)s | count) & 3u) != 0u)
        return word_memmove(destination, source, count);
    if (count == 4u) {
        d[0] = s[0];
    } else if (count == 8u) {
        const uint32_t w0 = s[0];
        const uint32_t w1 = s[1];

        d[0] = w0;
        d[1] = w1;
    } else if (count == 12u) {
        const uint32_t w0 = s[0];
        const uint32_t w1 = s[1];
        const uint32_t w2 = s[2];

        d[0] = w0;
        d[1] = w1;
        d[2] = w2;
    }
    return destination;
}
