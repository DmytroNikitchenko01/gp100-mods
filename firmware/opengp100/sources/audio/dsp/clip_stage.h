#ifndef GP100_CLIP_STAGE_H
#define GP100_CLIP_STAGE_H

#include "audio/dsp/decimation_internal.h"

/* One tube stage of the high-gain amplifiers, 4x oversampled: limit * (1 - exp(-|u|)) with the sign of u, where
 * u = drive * input + bias. The bias makes the two halves differ, as a tube's working point does: the even harmonics
 * fade out with the note. (Two halves with different slopes meet in a corner at zero, and the corner distorts the
 * softest note as much as a loud one.) What the bias alone gives, `rest`, is taken off, so silence stays silence.
 *
 * The signal between two input samples is two straight lines that meet at the point a cubic puts between them. Each
 * of the four oversampled values is the mean of the curve over half of such a line (the difference of the curve's
 * integral over the step), not the curve at one point: a steep edge no longer jumps from grid point to grid point,
 * which was most of the aliasing at high gain. The stage is one sample later than the points of the old one. */
typedef struct gp100_clip_curve
{
    float drive;
    float limit;
    float bias; /* positive: the positive half reaches the limit first */
    float rest; /* the curve at the bias, for limit = 1 */
} gp100_clip_curve_t;

/* All zero (memset) is a stage at rest. */
typedef struct gp100_clip_stage
{
    gp100_fir40_ring_t history;
    float input[3]; /* drive * the last inputs, newest first */
    float clipped;  /* the curve at input[1], less `rest`, for limit = 1 */
} gp100_clip_stage_t;

/* 1 - exp(-u) for a constant 0 <= u <= .35 (error 3e-6), usable in a static initializer. */
#define GP100_CLIP_RISE(u) ((u) * (1.f - (u) / 2.f * (1.f - (u) / 3.f * (1.f - (u) / 4.f * (1.f - (u) / 5.f)))))
#define GP100_CLIP_CURVE(drive, limit, bias)                                                                          \
    {                                                                                                                 \
        (drive), (limit), (bias), (bias) < 0.f ? -GP100_CLIP_RISE(-(bias)) : GP100_CLIP_RISE(bias)                    \
    }

float gp100_clip_stage_process(gp100_clip_stage_t *stage, const gp100_clip_curve_t *curve, float input);

#endif
