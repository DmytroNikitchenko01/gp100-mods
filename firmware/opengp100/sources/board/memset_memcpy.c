/* The firmware's memset and memcpy, in place of newlib-nano's, which are byte loops (about four instructions a byte)
 * that run from flash. They clear and copy in 32-bit words whenever the alignment allows it, and sit in ITCM: the
 * audio callback uses them every block (drum voices, looper, USB rings, the cabinet), a preset change clears up to
 * 1.4 MB of effect state with memset, and the SysEx handler copies the whole runtime twice per Editor knob move with
 * interrupts off. The bytes written are those of any memset and memcpy.
 *
 * memcpy's parameters are deliberately not restrict: GCC then keeps each four loads ahead of the four stores, so a copy
 * to a lower, overlapping address still works, as it did with newlib's byte loop.
 *
 * Built with -fno-tree-loop-distribute-patterns (cmake/firmware.cmake) so that GCC cannot turn these loops back into
 * calls to memset or memcpy. */
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef uint32_t gp100_mem_word_t __attribute__((__may_alias__));

__attribute__((section(".ramfunc.memcpy")))
void *memcpy(void *destination, const void *source, size_t count)
{
    unsigned char *d = (unsigned char *)destination;
    const unsigned char *s = (const unsigned char *)source;

    if ((((uintptr_t)d ^ (uintptr_t)s) & 3u) == 0u) {
        gp100_mem_word_t *dw;
        const gp100_mem_word_t *sw;

        while (count != 0u && ((uintptr_t)d & 3u) != 0u) {
            *d++ = *s++;
            --count;
        }
        dw = (gp100_mem_word_t *)(void *)d;
        sw = (const gp100_mem_word_t *)(const void *)s;
        for (; count >= 16u; count -= 16u, dw += 4, sw += 4) {
            const uint32_t w0 = sw[0];
            const uint32_t w1 = sw[1];
            const uint32_t w2 = sw[2];
            const uint32_t w3 = sw[3];

            dw[0] = w0;
            dw[1] = w1;
            dw[2] = w2;
            dw[3] = w3;
        }
        for (; count >= 4u; count -= 4u) {
            *dw++ = *sw++;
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

__attribute__((section(".ramfunc.memset")))
void *memset(void *destination, int value, size_t count)
{
    unsigned char *d = (unsigned char *)destination;
    const unsigned char byte = (unsigned char)value;
    const uint32_t word = UINT32_C(0x01010101) * byte;
    gp100_mem_word_t *w;

    while (count != 0u && ((uintptr_t)d & 3u) != 0u) {
        *d++ = byte;
        --count;
    }
    w = (gp100_mem_word_t *)(void *)d;
    for (; count >= 16u; count -= 16u, w += 4) {
        w[0] = word;
        w[1] = word;
        w[2] = word;
        w[3] = word;
    }
    for (; count >= 4u; count -= 4u) {
        *w++ = word;
    }
    d = (unsigned char *)w;
    while (count != 0u) {
        *d++ = byte;
        --count;
    }
    return destination;
}
