#include "audio/effects/amp/smooth_tube.h"

#include <math.h>

/* level * u / (1 + |u|), u = points * slope, brought back to the sample rate. The sum and the mean along each line are
 * those of gp100_smooth_clip_four, for three terms on one common denominator: a third of the divisions, 14 cycles each. */
float gp100_smooth_tube_curve(gp100_fir40_ring_t *history, const float points[5], float slope, float level)
{
    const float slope_a = .1471f * slope, slope_b = .9903f * slope, slope_c = 6.591f * slope;
    const float weight_a = .3623f * .1471f, weight_b = .5673f * .9903f, weight_c = .0560f * 6.591f;
    const float gain = level * slope;
    float samples[4];
    float x = points[0];
    float a = sqrtf(1.f + x * slope_a * (x * slope_a));
    float b = sqrtf(1.f + x * slope_b * (x * slope_b));
    float c = sqrtf(1.f + x * slope_c * (x * slope_c));
    size_t i;

#pragma GCC unroll 4
    for (i = 0u; i < 4u; ++i)
    {
        const float next = points[i + 1u];
        const float ua = next * slope_a, ub = next * slope_b, uc = next * slope_c;
        const float next_a = sqrtf(1.f + ua * ua), next_b = sqrtf(1.f + ub * ub), next_c = sqrtf(1.f + uc * uc);
        const float sum_a = a + next_a, sum_b = b + next_b, sum_c = c + next_c;
        const float ab = sum_a * sum_b;

        samples[i] = gain * (x + next) * ((weight_a * sum_b + weight_b * sum_a) * sum_c + weight_c * ab) / (ab * sum_c);
        x = next;
        a = next_a;
        b = next_b;
        c = next_c;
    }
    return gp100_decimate_four_ring(history, samples);
}

float gp100_smooth_tube_process(gp100_smooth_tube_t *tube, float slope, float level, float loss_before,
                                float loss_after, float input)
{
    float points[5];
    float output;

    gp100_upsample_four(&tube->upsample, gp100_smooth_tube_treble(tube->before, loss_before, input), points);
    output = gp100_smooth_tube_curve(&tube->history, points, slope, level);
    return gp100_smooth_tube_treble(tube->after, loss_after, output);
}
