#include "audio/effects/modulation/a_chorus.h"

#include <math.h>
#include <stdio.h>

static int close_enough(float left, float right, float tolerance)
{
    return fabsf(left - right) <= tolerance;
}

int main(void)
{
    gp100_a_chorus_t chorus;
    float audio[2] = {0.25f, -0.75f};
    size_t frame;
    int stereo_difference = 0;

    if (!gp100_a_chorus_reset(&chorus, 50u, 0.5f, 50u, false) ||
        !close_enough(chorus.current_depth, 0.55f, 0.000001f) ||
        chorus.current_rate_step != 0.0f ||
        !gp100_a_chorus_process(&chorus, 99u, 10.0f, 99u, false,
                                     500u, audio, 1u, true) ||
        !isfinite(audio[0]) || !isfinite(audio[1]) ||
        !close_enough(chorus.current_depth,
                      0.55f + (0.844f - 0.55f) * 0x1.db8cdap-13f,
                      0.000001f) ||
        /* the first block after a reset starts at the Rate */
        !close_enough(chorus.current_rate_step, 10.0f / 44100.0f,
                      0.000000001f)) {
        fprintf(stderr, "A-Chorus control/signal test failed\n");
        return 1;
    }

    for (frame = 0u; frame < 4096u; ++frame) {
        audio[0] = frame == 0u ? 0.5f : 0.0f;
        audio[1] = 0.0f;
        if (!gp100_a_chorus_process(&chorus, 99u, 7.0f, 70u, true,
                                         500u, audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            fprintf(stderr, "A-Chorus stability test failed\n");
            return 2;
        }
        if (fabsf(audio[0] - audio[1]) > 0.000001f) {
            stereo_difference = 1;
        }
    }
    if (!stereo_difference) {
        fprintf(stderr, "A-Chorus stereo-delay test failed\n");
        return 3;
    }

    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_a_chorus_process(&chorus, 0u, 0.1f, 0u, false,
                                     0u, audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_a_chorus_reset(NULL, 0u, 0.1f, 0u, false) ||
        gp100_a_chorus_reset(&chorus, 100u, 0.1f, 0u, false) ||
        gp100_a_chorus_reset(&chorus, 0u, 0.0f, 0u, false) ||
        gp100_a_chorus_process(&chorus, 0u, 11.0f, 0u, true,
                                    500u, audio, 1u, true) ||
        gp100_a_chorus_process(&chorus, 0u, 4.0f, 0u, true,
                                    0u, audio, 1u, true) ||
        gp100_a_chorus_process(&chorus, 0u, 0.1f, 0u, false,
                                    500u, NULL, 1u, true)) {
        fprintf(stderr, "A-Chorus bypass/validation test failed\n");
        return 4;
    }
    /* A knob moved while the block is off is in place when it comes back on. */
    {
        float off[2] = {0.25f, -0.5f};

        if (!gp100_a_chorus_reset(&chorus, 10u, 0.5f, 10u, false) ||
            !gp100_a_chorus_process(&chorus, 10u, 0.5f, 10u, false, 500u, off, 1u, true)) {
            return 90;
        }
        off[0] = 0.25f;
        off[1] = -0.5f;
        if (!gp100_a_chorus_process(&chorus, 90u, 5.0f, 90u, false, 500u, off, 1u, false) ||
            chorus.current_depth != chorus.target_depth ||
            chorus.current_rate_step != chorus.target_rate_step ||
            off[0] != 0.25f || off[1] != -0.5f) {
            fprintf(stderr, "A-Chorus: a knob moved while off is not in place\n");
            return 91;
        }
    }
    /* Turning Tone does not thump: the mean over one cycle of a 441 Hz sine stays near zero. */
    {
        float block[128];
        float cycle[100] = {0.0f};
        float sum = 0.0f;
        float worst = 0.0f;
        size_t number;

        if (!gp100_a_chorus_reset(&chorus, 0u, 0.1f, 0u, false)) {
            return 80;
        }
        for (number = 0u; number < 400u; ++number) {
            for (frame = 0u; frame < 64u; ++frame) {
                block[frame * 2u] = block[frame * 2u + 1u] =
                    0.3f * sinf(6.2831853f * 441.0f * (float)((number * 64u + frame) % 100u) / 44100.0f);
            }
            if (!gp100_a_chorus_process(&chorus, 0u, 0.1f, number / 45u % 2u == 0u ? 0u : 99u,
                                             false, 500u, block, 64u, true)) {
                return 81;
            }
            for (frame = 0u; frame < 64u; ++frame) {
                float *const oldest = &cycle[(number * 64u + frame) % 100u];

                sum += block[frame * 2u] - *oldest;
                *oldest = block[frame * 2u];
                if (number > 30u) {
                    worst = fmaxf(worst, fabsf(sum) / 100.0f);
                }
            }
        }
        if (worst > 0.005f) {
            fprintf(stderr, "Tone: a thump of %g\n", (double)worst);
            return 82;
        }
    }
    return 0;
}
