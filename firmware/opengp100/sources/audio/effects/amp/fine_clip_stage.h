#ifndef GP100_FINE_CLIP_STAGE_H
#define GP100_FINE_CLIP_STAGE_H

#include "audio/dsp/antialias_internal.h"
#include "audio/dsp/clip_stage.h"

/* gp100_clip_stage_process with the same curve and the same mean along the lines, but its three new points between two
 * samples come from six taps each instead of a cubic for the one in the middle. On high notes that cubic was what
 * limited the stage: an ideal decimator gave nothing, an ideal interpolation up to 16 dB. */
typedef struct gp100_fine_clip_stage
{
    gp100_fir40_ring_t history;
    gp100_upsample_four_t upsample;
    float clipped; /* the curve at the last point, less `rest`, for limit = 1 */
} gp100_fine_clip_stage_t;

float gp100_fine_clip_stage_process(gp100_fine_clip_stage_t *stage, const gp100_clip_curve_t *curve, float input);

#endif
