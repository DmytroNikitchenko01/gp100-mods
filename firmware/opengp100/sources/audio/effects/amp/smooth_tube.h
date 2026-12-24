#ifndef GP100_SMOOTH_TUBE_H
#define GP100_SMOOTH_TUBE_H

#include "audio/dsp/antialias_internal.h"
#include "audio/dsp/decimation_internal.h"

/* The tube stage of four amplifiers whose curve was level * u / (1 + |u|), 4x oversampled. That curve has a corner in
 * its slope's slope at zero, which every note crosses twice a period; the sum below follows it within 0.14 dB from
 * u = 0.003 to 400 and is smooth there. */
typedef struct gp100_smooth_tube
{
    gp100_upsample_four_t upsample;
    gp100_fir40_ring_t history;
    float before[2]; /* of the treble filter in front of the curve */
    float after[2];  /* and of the one behind it */
} gp100_smooth_tube_t;

/* One sample of the filter a, 1 - 2a, a: the treble that the older, duller interpolation and decimation of an amplifier
 * took away. */
static inline float gp100_smooth_tube_treble(float state[2], float loss, float input)
{
    const float output = state[0] + loss * ((input - state[0]) + (state[1] - state[0]));
    state[1] = state[0];
    state[0] = input;
    return output;
}

/* level * u / (1 + |u|), u = points * slope, brought back to the sample rate. */
float gp100_smooth_tube_curve(gp100_fir40_ring_t *history, const float points[5], float slope, float level);

/* The whole stage: treble filter, interpolation, curve, treble filter. */
float gp100_smooth_tube_process(gp100_smooth_tube_t *tube, float slope, float level, float loss_before,
                                float loss_after, float input);

#endif
