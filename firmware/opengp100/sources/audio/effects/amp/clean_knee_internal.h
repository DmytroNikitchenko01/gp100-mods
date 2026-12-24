#ifndef GP100_CLEAN_KNEE_INTERNAL_H
#define GP100_CLEAN_KNEE_INTERNAL_H

#include "audio/dsp/power_curve_internal.h"

/* The amplifiers bend the signal with 1 - exp(-u), u = drive * |x|. That
 * curve has a corner in its slope at zero (it starts as u - u^2 / 2, and the
 * sign of x is put back afterwards), so its odd harmonics fall only as fast
 * as the signal: a softly played clean note kept 1 % of them. A real stage
 * bends with the cube of a small signal. The added (u * exp(-u))^2 / 2
 * cancels the square and is gone where the stage saturates: soft notes come
 * out clean, hard ones break up as before (at most 0.9 dB louder on the way).
 * bend is 1 - exp(-u), or its stand-in gp100_power_curve(u). Where the
 * amplifier is driven hard, clean_stage_internal.h does the same with less
 * aliasing. */
static inline float gp100_clean_knee(float u, float bend)
{
    const float rest = u * (1.0f - bend);
    return bend + 0.5f * rest * rest;
}

static inline float gp100_clean_power_curve(float u)
{
    return gp100_clean_knee(u, gp100_power_curve(u));
}

#endif
