#ifndef GP100_LFO_INTERNAL_H
#define GP100_LFO_INTERNAL_H

#include <stdint.h>

/*
 * Phase-accumulator LFO for the modulation effects.
 *
 * The phase is a 32-bit fraction of a cycle (2^32 = one cycle) that wraps by
 * itself, so a Rate or tempo change only changes the speed from that sample
 * on: the waveform stays continuous. The waveforms come from the phase
 * without libm.
 */

/* Cycles per sample (0 .. 0.5) to a phase increment. */
static inline uint32_t gp100_lfo_increment(float cycles_per_sample)
{
    return (uint32_t)(cycles_per_sample * 4294967296.0f);
}

/* The phase folded to a quarter wave: the result in [-2^30, 2^30] stands for
 * t in [-1/4, 1/4] cycle with sin(2 pi phase) = sin(2 pi t). */
static inline int32_t gp100_lfo_fold(uint32_t phase)
{
    int32_t folded = (int32_t)phase;

    if (folded > 0x40000000 || folded < -0x40000000) {
        folded = (int32_t)(UINT32_C(0x80000000) - (uint32_t)folded);
    }
    return folded;
}

/* sin(2 pi phase / 2^32); the error is below 7e-7. */
static inline float gp100_lfo_sine(uint32_t phase)
{
    const float t = (float)gp100_lfo_fold(phase) * 0x1p-32f;
    const float t2 = t * t;

    return (((-70.99345397949219f * t2 + 81.34077453613281f) * t2 -
             41.33714294433594f) * t2 + 6.283164024353027f) * t;
}

/* (2 / pi) asin(sin(2 pi phase / 2^32)), a triangle: 0 at phase 0, +1 at a
 * quarter cycle, -1 at three quarters. */
static inline float gp100_lfo_triangle(uint32_t phase)
{
    return (float)gp100_lfo_fold(phase) * 0x1p-30f;
}

#endif
