#include "match_od_amplifier.h"
#include "match_family_internal.h"

#include <math.h>

/* The clipper: .1677 * u / (1 + |u|), u = x / .08215, as a sum of three
 * v / sqrt(1 + v^2) (within 0.2 dB, same slope at zero, same limit).
 * The stock code takes the curve at eight points of an interpolation that lets
 * the treble's images through: a high note aliased at -53 dB. The mean along
 * each line of a better one (clean_stage_internal.h) is cleaner with four. The
 * three quotients share one division. */
float gp100_match_od_stage(gp100_match_cl_amplifier_t *amplifier, float input)
{
    static const float slope[3] = {1.550722f, 12.17285f, 95.55411f};
    static const float weight[3] = {.06064275f, .09933184f, .007725413f};
    float points[5], samples[4], v[3], root[3];
    size_t i, k;
    gp100_upsample_four_lines(&amplifier->upsampler, input, points);
#pragma GCC unroll 3
    for (k = 0u; k < 3u; ++k)
    {
        v[k] = points[0] * slope[k];
        root[k] = 1.f + amplifier->last_rise[k];
    }
#pragma GCC unroll 4
    for (i = 0u; i < 4u; ++i)
    {
        float over[3], under[3];
#pragma GCC unroll 3
        for (k = 0u; k < 3u; ++k)
        {
            const float next = points[i + 1u] * slope[k];
            const float next_root = sqrtf(1.f + next * next);
            over[k] = weight[k] * (v[k] + next);
            under[k] = root[k] + next_root;
            v[k] = next;
            root[k] = next_root;
        }
        samples[i] = ((over[0] * under[1] + over[1] * under[0]) * under[2] +
                      over[2] * (under[0] * under[1])) /
                     (under[0] * under[1] * under[2]);
    }
#pragma GCC unroll 3
    for (k = 0u; k < 3u; ++k)
        amplifier->last_rise[k] = root[k] - 1.f;
    return gp100_decimate_four_ring(&amplifier->reconstruction_history,
                                    samples);
}

static float gain_control(uint8_t gain)
{
    return .3f + .7f * gp100_match_family_gain_control(gain);
}

bool gp100_match_od_amplifier_reset(
    gp100_match_od_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble)
{
    if (amplifier == NULL || gain > 99u)
        return false;
    return gp100_match_family_reset(&amplifier->core, gain_control(gain),
                                         presence, master, bass, middle,
                                         treble);
}

bool gp100_match_od_amplifier_process(
    gp100_match_od_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble, float *audio,
    size_t frames, bool enabled)
{
    if (amplifier == NULL || gain > 99u)
        return false;
    return gp100_match_family_process(
        &amplifier->core, gain_control(gain), presence, master, bass, middle,
        treble, 200.0f, 15.0f * .1259f * 4.0f * 1.26f, false, audio, frames,
        enabled);
}
