#include "audio/effects/pitch/detune.h"

#include <math.h>
#include <stdio.h>

static int close_enough(float left, float right, float tolerance)
{
    return fabsf(left - right) <= tolerance;
}

/* What is left when a 441 Hz sine is taken out: nothing of a clean tone, much of a step. */
static float torn(const float *stereo, float history[2])
{
    const float twice_cosine = 1.9960535f;
    float worst = 0.0f;
    size_t frame;

    for (frame = 0u; frame < 64u; ++frame) {
        worst = fmaxf(worst, fabsf(stereo[frame * 2u] - twice_cosine * history[0] + history[1]));
        history[1] = history[0];
        history[0] = stereo[frame * 2u];
    }
    return worst;
}

int main(void)
{
    gp100_detune_t detune;
    float audio[2] = {0.25f, -0.75f};
    size_t frame;
    int wet_observed = 0;

    if (!gp100_detune_reset(&detune, 0, 50u, 50u) ||
        detune.phase[0] != 0u || detune.phase[1] != 0x8000000u ||
        detune.window[0] != 0u || detune.window[255] == 0u ||
        !gp100_detune_process(&detune, 50, 99u, 0u,
                                   audio, 1u, true) ||
        !close_enough(detune.current_wet, 0.505f, 0.000001f) ||
        !close_enough(detune.current_dry, 0.495f, 0.000001f) ||
        !isfinite(audio[0]) || !isfinite(audio[1])) {
        fprintf(stderr, "Detune control/state test failed\n");
        return 1;
    }

    for (frame = 0u; frame < 8192u; ++frame) {
        audio[0] = sinf((float)frame * 0.031f) * 0.2f;
        audio[1] = cosf((float)frame * 0.023f) * 0.2f;
        if (!gp100_detune_process(&detune, -50, 99u, 0u,
                                       audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            fprintf(stderr, "Detune stability test failed\n");
            return 2;
        }
        if (fabsf(audio[0]) > 0.000001f || fabsf(audio[1]) > 0.000001f) {
            wet_observed = 1;
        }
    }
    if (!wet_observed) {
        fprintf(stderr, "Detune wet-path test failed\n");
        return 3;
    }

    /* Small settings move the heads too: +3 cents stays audible after 20 s
     * (a step rounded to 1/256 sample stopped both heads where the window is
     * 0, and the wet signal died after about 12 s). */
    {
        static float block[128];
        double energy = 0.0;
        size_t n = 0u;
        size_t i;

        if (!gp100_detune_reset(&detune, 3, 99u, 0u)) {
            fprintf(stderr, "Detune small-step test failed\n");
            return 6;
        }
        for (frame = 0u; frame < 20u * 44100u; frame += 64u) {
            for (i = 0u; i < 64u; ++i) {
                block[2u * i] = 0.3f * sinf(0.031344f * (float)((frame + i) % 44100u));
                block[2u * i + 1u] = block[2u * i];
            }
            if (!gp100_detune_process(&detune, 3, 99u, 0u, block, 64u, true)) {
                fprintf(stderr, "Detune small-step test failed\n");
                return 6;
            }
            if (frame >= 19u * 44100u) {
                for (i = 0u; i < 64u; ++i) {
                    energy += (double)block[2u * i] * block[2u * i];
                }
                n += 64u;
            }
        }
        if (n == 0u || sqrt(energy / (double)n) < 0.05) {
            fprintf(stderr, "Detune small-step test failed: wet silent\n");
            return 6;
        }
    }

    /* Dry only: each channel keeps its own input. */
    audio[0] = 0.25f;
    audio[1] = -0.75f;
    if (!gp100_detune_reset(&detune, 10, 0u, 99u) ||
        !gp100_detune_process(&detune, 10, 0u, 99u,
                                   audio, 1u, true) ||
        !close_enough(audio[0], 0.25f * 0.99f, 0.000001f) ||
        !close_enough(audio[1], -0.75f * 0.99f, 0.000001f)) {
        fprintf(stderr, "Detune dry-channel test failed\n");
        return 5;
    }

    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_detune_process(&detune, 0, 0u, 0u,
                                   audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_detune_reset(NULL, 0, 0u, 0u) ||
        gp100_detune_reset(&detune, -51, 0u, 0u) ||
        gp100_detune_reset(&detune, 51, 0u, 0u) ||
        gp100_detune_process(&detune, 0, 100u, 0u,
                                  audio, 1u, true) ||
        gp100_detune_process(&detune, 0, 0u, 0u,
                                  NULL, 1u, true)) {
        fprintf(stderr, "Detune bypass/validation test failed\n");
        return 4;
    }
    /* Turning Dry does not tear the sound at the start of every block. */
    {
        float block[128];
        float history[2] = {0.0f, 0.0f};
        float worst = 0.0f;
        size_t number;

        if (!gp100_detune_reset(&detune, 0, 0u, 0u)) {
            return 80;
        }
        for (number = 0u; number < 400u; ++number) {
            for (frame = 0u; frame < 64u; ++frame) {
                block[frame * 2u] = block[frame * 2u + 1u] =
                    0.3f * sinf(6.2831853f * 441.0f * (float)((number * 64u + frame) % 100u) / 44100.0f);
            }
            if (!gp100_detune_process(&detune, 0, 0u, number < 200u ? 0u : 99u, block, 64u, true)) {
                return 81;
            }
            if (number > 200u) {
                worst = fmaxf(worst, torn(block, history));
            } else {
                (void)torn(block, history);
            }
        }
        if (worst > 0.0002f) {
            fprintf(stderr, "Dry: steps of %g\n", (double)worst);
            return 82;
        }
    }
    return 0;
}
