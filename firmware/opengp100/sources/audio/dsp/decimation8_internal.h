#ifndef GP100_DECIMATION8_INTERNAL_H
#define GP100_DECIMATION8_INTERNAL_H

#include <stddef.h>

#include "audio/dsp/decimation_internal.h"

/* The 40-tap history of the 8x oversampled amps on the same ring as gp100_fir40_push_four, eight values per input
 * sample. Store eight values (oldest to newest); returns the window, newest first (window[0] is samples[7]). */
static inline const float *gp100_fir40_push_eight(gp100_fir40_ring_t *ring,
                                                  const float samples[8])
{
    unsigned position = ring->position >= 8u ? ring->position - 8u
                                             : ring->position + 32u;
    size_t index;

    for (index = 0u; index < 8u; ++index) {
        ring->data[position + index] = samples[7u - index];
        ring->data[position + index + 40u] = samples[7u - index];
    }
    ring->position = position;
    return &ring->data[position];
}

#endif
