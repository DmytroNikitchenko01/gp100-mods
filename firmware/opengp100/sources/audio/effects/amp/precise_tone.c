#include "audio/effects/amp/precise_tone.h"

gp100_precise_tone_t gp100_precise_tone_unit(gp100_precise_tone_t tone)
{
    const double scale = 1.0 / tone.a[0];
    size_t i;

    for (i = 0u; i < 5u; ++i)
    {
        tone.b[i] *= scale;
        tone.a[i] *= scale;
    }
    return tone;
}

gp100_precise_tone_t gp100_precise_tone_ramp(const gp100_precise_tone_t *from,
                                             const gp100_precise_tone_t *to, size_t frames)
{
    const double scale = 1.0 / (double)frames;
    gp100_precise_tone_t ramp;
    size_t i;

    for (i = 0u; i < 5u; ++i)
    {
        ramp.b[i] = (to->b[i] - from->b[i]) * scale;
        ramp.a[i] = (to->a[i] - from->a[i]) * scale;
    }
    return ramp;
}
