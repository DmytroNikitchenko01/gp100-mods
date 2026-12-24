#include "audio/effects/amp/clean_stage_internal.h"

void gp100_clean_stage_block_split(gp100_clean_stage_t *stage, float *audio, size_t frames)
{
    size_t n;

    for (n = 0u; n < frames; ++n)
        audio[n * 2u] = gp100_clean_stage(stage, audio[n * 2u], audio[n * 2u + 1u]);
}
