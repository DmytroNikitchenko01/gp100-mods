#include "audio/effects/modulation/flanger.h"

#include <math.h>
#include <stdio.h>

static int close_enough(float left, float right, float tolerance)
{
    return fabsf(left - right) <= tolerance;
}

int main(void)
{
    gp100_flanger_t flanger;
    float audio[2] = {0.25f, -0.5f};
    size_t frame;
    int stereo_observed = 0;

    if (!gp100_flanger_reset(&flanger, 50u, 0.5f, 50u, 50u,
                                  false) ||
        !close_enough(flanger.current_depth, 0.5f, 0.000001f) ||
        !close_enough(flanger.current_feedback, 0.5f, 0.000001f) ||
        !close_enough(flanger.current_bias, 0.5f, 0.000001f) ||
        flanger.current_rate_step != 0.0f ||
        !gp100_flanger_process(&flanger, 99u, 10.0f, 99u, 99u,
                                    false, 500u, audio, 1u, true) ||
        !(flanger.current_depth > 0.5f) ||
        !(flanger.current_feedback > 0.5f) ||
        !(flanger.current_bias > 0.5f) ||
        !(flanger.current_rate_step > 0.0f) ||
        !isfinite(audio[0]) || !isfinite(audio[1])) {
        fprintf(stderr, "Flanger control/state test failed\n");
        return 1;
    }

    for (frame = 0u; frame < 8192u; ++frame) {
        audio[0] = sinf((float)frame * 0.017f) * 0.2f;
        audio[1] = -0.75f;
        if (!gp100_flanger_process(&flanger, 80u, 3.0f, 40u, 60u,
                                        false, 500u, audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            fprintf(stderr, "Flanger stability test failed\n");
            return 2;
        }
        if (fabsf(audio[0] - audio[1]) > 0.000001f) {
            stereo_observed = 1;
        }
    }
    if (!stereo_observed) {
        fprintf(stderr, "Flanger stereo-motion test failed\n");
        return 3;
    }

    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_flanger_process(&flanger, 50u, 4.0f, 50u, 50u,
                                    true, 500u, audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_flanger_reset(NULL, 50u, 0.5f, 50u, 50u, false) ||
        gp100_flanger_reset(&flanger, 100u, 0.5f, 50u, 50u, false) ||
        gp100_flanger_process(&flanger, 50u, 11.0f, 50u, 50u,
                                   false, 500u, audio, 1u, true) ||
        gp100_flanger_process(&flanger, 50u, 10.5f, 50u, 50u,
                                   true, 500u, audio, 1u, true) ||
        gp100_flanger_process(&flanger, 50u, 4.0f, 50u, 50u,
                                   true, 0u, audio, 1u, true) ||
        gp100_flanger_process(&flanger, 50u, 0.5f, 50u, 50u,
                                   false, 500u, NULL, 1u, true)) {
        fprintf(stderr, "Flanger bypass/validation test failed\n");
        return 4;
    }
    /* A knob moved while the block is off is in place when it comes back on. */
    {
        float off[2] = {0.25f, -0.5f};

        if (!gp100_flanger_reset(&flanger, 10u, 0.5f, 10u, 10u, false) ||
            !gp100_flanger_process(&flanger, 10u, 0.5f, 10u, 10u, false, 500u, off, 1u, true)) {
            return 90;
        }
        off[0] = 0.25f;
        off[1] = -0.5f;
        if (!gp100_flanger_process(&flanger, 90u, 5.0f, 90u, 90u, false, 500u, off, 1u, false) ||
            flanger.current_depth != flanger.target_depth ||
            flanger.current_rate_step != flanger.target_rate_step ||
            flanger.current_feedback != flanger.target_feedback ||
            flanger.current_bias != flanger.target_bias ||
            off[0] != 0.25f || off[1] != -0.5f) {
            fprintf(stderr, "Flanger: a knob moved while off is not in place\n");
            return 91;
        }
    }
    /* FdBk 99 on the comb's own frequency: loud, not 100 times. Each channel plays its own input. */
    {
        float peak = 0.0f;
        size_t frame;

        if (!gp100_flanger_reset(&flanger, 0u, 0.5f, 99u, 50u, false)) {
            return 92;
        }
        for (frame = 0u; frame < 44100u; ++frame) {
            float audio[2];

            audio[0] = 0.1f * sinf((float)frame * (0.01f + (float)frame *
                                                   1.0e-6f));
            audio[1] = 0.0f;
            if (!gp100_flanger_process(&flanger, 0u, 0.5f, 99u, 50u, false,
                                       500u, audio, 1u, true) ||
                audio[1] != 0.0f) {
                return 93;
            }
            peak = fmaxf(peak, fabsf(audio[0]));
        }
        if (!(peak < 1.6f)) {
            fprintf(stderr, "Flanger peak %g at FdBk 99\n", peak);
            return 94;
        }
    }
    return 0;
}
