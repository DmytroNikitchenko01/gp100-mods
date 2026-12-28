#ifndef GP100_KNOB_FOLLOW_INTERNAL_H
#define GP100_KNOB_FOLLOW_INTERNAL_H

#include <math.h>
#include <stdbool.h>
#include <stddef.h>

/* Knob smoothing in sub-blocks of 8 samples. Once per sub-block a knob value that is not at its target steps
 * 1/64 of the way there (a time constant of 512 samples, 11.6 ms) and the effect redoes its coefficients, so
 * a knob step becomes a smooth move instead of a step in the sound. At 1/8 the first step of a big jump still clicked;
 * 1/64 is 18 dB below it. A knob at rest costs a compare per sub-block. The value lands exactly on the target once within 1e-4 of it (relative), or when float
 * rounding stops it moving. */
#define GP100_KNOB_STRIDE 8u

static inline float gp100_knob_follow(float current, float target)
{
    const float next = current + (target - current) * 0.015625f;
    return (next == current || fabsf(target - next) <= 1e-4f * fabsf(target) + 1e-6f) ? target : next;
}

/* Where the run of samples from `start` ends: a sub-block while a knob is still on its way, the rest of the block when
 * they have all arrived. Ask after the knobs have made this sub-block's step. */
static inline size_t gp100_knob_run_end(size_t start, size_t frames, bool moving)
{
    return moving && frames - start > GP100_KNOB_STRIDE ? start + GP100_KNOB_STRIDE : frames;
}

#endif
