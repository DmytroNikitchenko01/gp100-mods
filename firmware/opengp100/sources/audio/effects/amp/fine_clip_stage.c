#include "audio/effects/amp/fine_clip_stage.h"

#include <math.h>

/* 1 - exp(-|u|) with the sign of u, as in clip_stage.c. */
static inline float curve_at(float u)
{
    const float v = fabsf(u) * 0.125f;
    float e;

    if (v >= 2.0f)
        return copysignf(1.0f, u);
    e = v * (1.0f - v * (1.0f / 2.0f - v * (1.0f / 6.0f - v * (1.0f / 24.0f - v * (1.0f / 120.0f -
        v * (1.0f / 720.0f - v * (1.0f / 5040.0f)))))));
    e = e * (2.0f - e);
    e = e * (2.0f - e);
    return copysignf(e * (2.0f - e), u);
}

float gp100_fine_clip_stage_process(gp100_fine_clip_stage_t *stage, const gp100_clip_curve_t *curve, float input)
{
    float points[5];
    float samples[4];
    float u, at_u;
    size_t i;

    gp100_upsample_four(&stage->upsample, curve->drive * input, points);
    u = points[0] + curve->bias;
    at_u = stage->clipped + curve->rest;
    for (i = 0u; i < 4u; ++i)
    {
        const float next = points[i + 1u] + curve->bias;
        const float at_next = curve_at(next);
        const float step = next - u;
        float mean = (at_u + at_next) * 0.5f;

        if (fabsf(step) >= 1.0f / 64.0f && at_u != at_next)
            mean = ((fabsf(next) - fabsf(at_next)) - (fabsf(u) - fabsf(at_u))) / step;
        samples[i] = (mean - curve->rest) * curve->limit;
        u = next;
        at_u = at_next;
    }
    stage->clipped = at_u - curve->rest;
    return gp100_decimate_four_ring(&stage->history, samples);
}
