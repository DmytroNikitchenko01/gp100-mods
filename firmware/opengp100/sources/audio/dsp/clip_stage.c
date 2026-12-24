#include "audio/dsp/clip_stage.h"

#include <math.h>

/* 1 - exp(-|u|) with the sign of u: a polynomial at |u| / 8, then three squarings of the exponential, written for its
 * distance from 1 so that a small result keeps its full precision (the difference of two integrals needs it). */
static inline float curve_at(float u)
{
    float v = fabsf(u) * 0.125f;
    float e;

    if (v >= 2.0f)
        return copysignf(1.0f, u);
    e = v * (1.0f - v * (1.0f / 2.0f - v * (1.0f / 6.0f - v * (1.0f / 24.0f - v * (1.0f / 120.0f -
        v * (1.0f / 720.0f - v * (1.0f / 5040.0f)))))));
    e = e * (2.0f - e);
    e = e * (2.0f - e);
    return copysignf(e * (2.0f - e), u);
}

/* The mean of the curve from `start` to `end`, where it is `from` and `to`. Its integral is |u| - |curve(u)|. */
static inline float mean(float start, float end, float from, float to, float step, float scale)
{
    if (fabsf(step) < 1.0f / 64.0f || from == to)
        return (from + to) * 0.5f;
    return ((fabsf(end) - fabsf(to)) - (fabsf(start) - fabsf(from))) * scale;
}

float gp100_clip_stage_process(gp100_clip_stage_t *stage, const gp100_clip_curve_t *curve, float input)
{
    static const float fir[20] = {
        -.0011f, -.0007f, .0001f,  .0015f,  .0032f,  .0048f,  .0053f,
        .0034f,  -.0016f, -.0092f, -.0175f, -.0233f, -.0227f, -.0123f,
        .0097f,  .0421f,  .0807f,  .1193f,  .1504f,  .1678f};
    const float newest = curve->drive * input;
    const float start = stage->input[1] + curve->bias;
    const float end = stage->input[0] + curve->bias;
    const float between = (stage->input[1] + stage->input[0]) * (9.0f / 16.0f) -
                          (stage->input[2] + newest) * (1.0f / 16.0f) + curve->bias;
    const float corner[2] = {between, end};
    const float *history;
    float point[4];
    float u = start;
    float at_u = stage->clipped + curve->rest;
    float output = 0.0f;
    size_t i;

    for (i = 0; i < 2u; ++i)
    {
        const float step = (corner[i] - u) * 0.5f;
        const float scale = 1.0f / step; /* not used when the step is short */
        const float half = u + step;
        const float at_half = curve_at(half);
        const float at_corner = curve_at(corner[i]);

        point[i * 2u] = mean(u, half, at_u, at_half, step, scale) - curve->rest;
        point[i * 2u + 1u] = mean(half, corner[i], at_half, at_corner, step, scale) - curve->rest;
        u = corner[i];
        at_u = at_corner;
    }
    stage->clipped = at_u - curve->rest;
    stage->input[2] = stage->input[1];
    stage->input[1] = stage->input[0];
    stage->input[0] = newest;
    history = gp100_fir40_push_four(&stage->history, point);
#pragma GCC unroll 20
    for (i = 0; i < 20u; ++i)
        output += (history[i] + history[39u - i]) * fir[i];
    return output * curve->limit;
}
