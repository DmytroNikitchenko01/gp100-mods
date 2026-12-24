#include "audio/effects/modulation/rotary.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static gp100_rotary_t rotary;

static gp100_rotary_params_t params(void)
{
    gp100_rotary_params_t p;
    memset(&p, 0, sizeof(p));
    p.mix = 1.0f;
    p.balance = 0.5f;
    p.distance = 0.5f;
    p.spread = 0.5f;
    p.horn_slow = 57.0f / 99.0f;
    p.horn_fast = 51.0f / 99.0f;
    p.drum_slow = 48.0f / 99.0f;
    p.drum_fast = 45.0f / 99.0f;
    p.accel = 0.5f;
    return p;
}

static void run(const gp100_rotary_params_t *p, size_t frames, float *out_l, float *out_r)
{
    float audio[128];
    for (size_t start = 0u; start < frames; start += 64u) {
        for (size_t f = 0u; f < 64u; ++f) {
            const float x = 0.2f * sinf(6.2831853f * 440.0f * (float)(start + f) / 44100.0f);
            audio[2u * f] = x;
            audio[2u * f + 1u] = x;
        }
        gp100_rotary_process(&rotary, p, audio, 64u, true);
        for (size_t f = 0u; f < 64u && start + f < frames; ++f) {
            if (out_l != NULL) out_l[start + f] = audio[2u * f];
            if (out_r != NULL) out_r[start + f] = audio[2u * f + 1u];
        }
    }
}

static float left[44160], right[44160];

int main(void)
{
    gp100_rotary_params_t p = params();

    /* Reference output, 440 Hz sine, same settings; the reference adds both channels, we take their mean. */
    {
        static const size_t at[6] = {100u, 1000u, 5000u, 12345u, 30000u, 44000u};
        static const float ref_l[6] = {-0.0145044383f, 0.0151701123f, 0.164194763f, -0.0669432282f,
                                       -0.034280926f, -0.322317779f};
        static const float ref_r[6] = {-0.0145044383f, 0.217165709f, 0.242450893f, 0.0891985074f,
                                       -0.0249427855f, 0.0494772904f};
        gp100_rotary_reset(&rotary, &p);
        run(&p, 44160u, left, right);
        for (size_t i = 0u; i < 6u; ++i) {
            if (fabsf(left[at[i]] - 0.5f * ref_l[i]) > 1e-4f ||
                fabsf(right[at[i]] - 0.5f * ref_r[i]) > 1e-4f) {
                fprintf(stderr, "frame %zu: %.9g %.9g vs %.9g %.9g\n", at[i], left[at[i]], right[at[i]],
                        ref_l[i], ref_r[i]);
                return 1;
            }
        }
    }

    /* Off leaves the audio alone. */
    {
        float audio[128];
        for (size_t i = 0u; i < 128u; ++i) audio[i] = (float)i * 0.01f;
        gp100_rotary_process(&rotary, &p, audio, 64u, false);
        for (size_t i = 0u; i < 128u; ++i) {
            if (audio[i] != (float)i * 0.01f) return 2;
        }
    }

    /* Fast: the horn glides up to its fast speed (1.44 + 0.515 * 10.36 Hz) within two seconds. */
    p.fast = true;
    run(&p, 2u * 44160u, NULL, NULL);
    if (fabsf(rotary.trbl_speed - rotary.trbl_fast_hz) > 0.01f * rotary.trbl_fast_hz ||
        rotary.trbl_target != rotary.trbl_fast_hz) {
        return 3;
    }
    /* The drum is slower to follow. */
    if (rotary.bass_speed >= rotary.bass_fast_hz) return 4;

    /* Slow speed 0 parks both rotors. */
    p = params();
    p.horn_slow = 0.0f;
    p.drum_slow = 0.0f;
    gp100_rotary_reset(&rotary, &p);
    run(&p, 3u * 44160u, NULL, NULL);
    if (rotary.trbl_speed > 1e-3f || rotary.bass_speed > 1e-3f ||
        fabsf(rotary.trbl_phase - (32.0f - rotary.trbl_spread * 0.5f)) > 0.5f) {
        fprintf(stderr, "park: %g %g %g\n", rotary.trbl_speed, rotary.bass_speed, rotary.trbl_phase);
        return 5;
    }

    /* Extreme settings stay finite and bounded. */
    p = params();
    p.fast = true;
    p.balance = 1.0f;
    p.distance = 0.0f;
    p.spread = 1.0f;
    p.horn_fast = 1.0f;
    p.drum_fast = 1.0f;
    p.accel = 1.0f;
    gp100_rotary_reset(&rotary, &p);
    run(&p, 44160u, left, right);
    for (size_t i = 0u; i < 44160u; ++i) {
        if (!(fabsf(left[i]) < 2.0f) || !(fabsf(right[i]) < 2.0f)) return 6;
    }
    return 0;
}
