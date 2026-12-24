/* The firmware's memmove, in place of newlib-nano's (see audio/dsp/word_memmove.h).
 * It sits in ITCM: the amp and drive models call it every sample from SDRAM, and the flash
 * code may call it while FlexSPI is busy. Built with -fno-tree-loop-distribute-patterns
 * (cmake/firmware.cmake) so that GCC cannot turn its loops into a call to memmove. */
#include <string.h>

#include "audio/dsp/word_memmove.h"

__attribute__((section(".ramfunc.memmove")))
void *memmove(void *destination, const void *source, size_t count)
{
    return gp100_word_memmove(destination, source, count);
}
