#ifndef GP100_CLEAN_STAGE_INTERNAL_H
#define GP100_CLEAN_STAGE_INTERNAL_H

#include <math.h>

#include "audio/dsp/antialias_internal.h"
#include "audio/dsp/decimation_internal.h"

/* The power stage of the clean and crunch amplifiers, 4x oversampled: u / sqrt(1 + u^2), u = drive * x.
 *
 * It stands for the factory's 1 - exp(-|u|), whose slope has a corner at zero (it starts as u - u^2 / 2 and the sign is
 * put back afterwards), so a softly played clean note kept 1 % of odd harmonics. This one bends with the cube of a
 * small signal, as a real stage does: soft notes come out clean, hard ones break up. It has the same slope at zero
 * and the same limit, and is at most 1 dB louder on the way.
 *
 * At high gain the four points on a straight line between two input samples aliased (-28 to -50 dB). The signal is
 * interpolated instead, and each value is the mean of the curve along the line from the point before, which is exact
 * here: (a + b) / (sqrt(1 + a^2) + sqrt(1 + b^2)). The stage is 2 samples later than the points were. */

/* gp100_upsample_four (same state, same delay) for a stage that had straight lines between its points. Those were a
 * gentle treble cut as well, sinc^2: -0.4 dB at 5 kHz, -1.5 dB at 10 kHz. These taps have the same one (within 0.02 dB
 * to 12 kHz), so the amplifiers keep their tone, and leave images of 0-9 kHz below -74 dB (least squares fit). */
static inline void gp100_upsample_four_lines(gp100_upsample_four_t *state, float input, float points[5])
{
    static const float c[2][6] = {
        {0.00333690f, -0.02122047f, 0.19921079f, 0.77821198f, 0.03911653f, 0.00134428f},
        {0.00808245f, -0.04470121f, 0.42442477f, 0.63560982f, -0.03112378f, 0.00770794f}};
    const float x1 = state->history[0], x2 = state->history[1], x3 = state->history[2];
    const float x4 = state->history[3], x5 = state->history[4];
    points[0] = state->last;
    points[1] = input * c[0][0] + x1 * c[0][1] + x2 * c[0][2] + x3 * c[0][3] + x4 * c[0][4] + x5 * c[0][5];
    points[2] = input * c[1][0] + x1 * c[1][1] + x2 * c[1][2] + x3 * c[1][3] + x4 * c[1][4] + x5 * c[1][5];
    points[3] = input * c[1][5] + x1 * c[1][4] + x2 * c[1][3] + x3 * c[1][2] + x4 * c[1][1] + x5 * c[1][0];
    points[4] = input * c[0][5] + x1 * c[0][4] + x2 * c[0][3] + x3 * c[0][2] + x4 * c[0][1] + x5 * c[0][0];
    state->history[4] = x4;
    state->history[3] = x3;
    state->history[2] = x2;
    state->history[1] = x1;
    state->history[0] = input;
    state->last = points[4];
}

/* All zero (memset) is a stage at rest. */
typedef struct gp100_clean_stage
{
    gp100_upsample_four_t upsampler;
    gp100_fir40_ring_t history;
    float last_u;    /* drive * the last point: the drive may change from sample to sample */
    float last_rise; /* sqrt(1 + last_u^2) - 1 */
} gp100_clean_stage_t;

/* Slope `drive` at zero, limit 1. */
static inline float gp100_clean_stage(gp100_clean_stage_t *stage, float input, float drive)
{
    float points[5], samples[4];
    float u = stage->last_u, root = 1.0f + stage->last_rise;
    size_t i;
    gp100_upsample_four_lines(&stage->upsampler, input, points);
#pragma GCC unroll 4
    for (i = 0u; i < 4u; ++i)
    {
        const float next = points[i + 1u] * drive;
        const float next_root = sqrtf(1.0f + next * next);
        samples[i] = (u + next) / (root + next_root);
        u = next;
        root = next_root;
    }
    stage->last_u = u;
    stage->last_rise = root - 1.0f;
    return gp100_decimate_four_ring(&stage->history, samples);
}

/* The stage for a whole block, once for all amplifiers (inlined in each it was 10 KB). An amplifier runs what comes before
 * it for the block and leaves the signal in audio[2n] and its drive in audio[2n + 1]; the result replaces the signal, the
 * drive stays. The second one rounds multiply-adds twice, for the amplifiers built with -ffp-contract=off. */
void gp100_clean_stage_block(gp100_clean_stage_t *stage, float *audio, size_t frames);
void gp100_clean_stage_block_split(gp100_clean_stage_t *stage, float *audio, size_t frames);

#endif
