#ifndef GP100_KNOB_FOLLOW_INTERNAL_H
#define GP100_KNOB_FOLLOW_INTERNAL_H

#include <math.h>

/* Knob smoothing in sub-blocks of 8 samples. Once per sub-block a knob value that is not at its target steps
 * 1/8 of the way there (a time constant of 64 samples, 1.45 ms) and the effect redoes its coefficients, so
 * a knob step becomes a smooth move instead of a step in the sound. A knob at rest costs a compare per
 * sub-block. The value lands exactly on the target once within 1e-4 of it (relative), or when float
 * rounding stops it moving. */
#define GP100_KNOB_STRIDE 8u

static inline float gp100_knob_follow(float current, float target)
{
    const float next = current + (target - current) * 0.125f;
    return (next == current || fabsf(target - next) <= 1e-4f * fabsf(target) + 1e-6f) ? target : next;
}

#endif
