#include "audio/effects/modulation/bias_trem.h"

#include <math.h>
#include <stdio.h>

int main(void)
{
    gp100_bias_trem_t tremolo;
    float audio[2] = {0.25f, -0.5f};
    size_t frame;
    int motion_observed = 0;
    float previous = 0.0f;

    if (!gp100_bias_trem_reset(&tremolo, 50u, 0.5f, 50u, false, 50u) ||
        tremolo.current_depth != 0.5f || tremolo.current_level != 0.5f ||
        tremolo.current_rate_step != 0.0f ||
        !gp100_bias_trem_process(&tremolo, 99u, 10.0f, 99u, false, 50u,
                                      500u, audio, 1u, true) ||
        !(tremolo.current_depth > 0.5f) ||
        !(tremolo.current_level > 0.5f) ||
        !(tremolo.current_rate_step > 0.0f) ||
        !isfinite(audio[0]) || !isfinite(audio[1])) {
        fprintf(stderr, "Bias Trem control/state test failed\n");
        return 1;
    }

    for (frame = 0u; frame < 8192u; ++frame) {
        audio[0] = 0.2f;
        audio[1] = -0.75f;
        if (!gp100_bias_trem_process(&tremolo, 80u, 3.0f, 80u, false, 50u,
                                          500u, audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            fprintf(stderr, "Bias Trem stability test failed\n");
            return 2;
        }
        if (frame != 0u && fabsf(audio[0] - previous) > 0.000001f) {
            motion_observed = 1;
        }
        previous = audio[0];
    }
    /* One gain for both channels, each keeps its own signal. */
    if (!motion_observed || fabsf(audio[0] * -3.75f - audio[1]) > 0.00001f) {
        fprintf(stderr, "Bias Trem motion test failed\n");
        return 3;
    }

    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_bias_trem_process(&tremolo, 50u, 4.0f, 50u, true, 50u,
                                      500u, audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_bias_trem_reset(NULL, 50u, 0.5f, 50u, false, 50u) ||
        gp100_bias_trem_reset(&tremolo, 100u, 0.5f, 50u, false, 50u) ||
        gp100_bias_trem_reset(&tremolo, 50u, 0.5f, 100u, false, 50u) ||
        gp100_bias_trem_reset(&tremolo, 50u, 0.5f, 50u, false, 100u) ||
        gp100_bias_trem_process(&tremolo, 50u, 11.0f, 50u, false, 50u,
                                     500u, audio, 1u, true) ||
        gp100_bias_trem_process(&tremolo, 50u, 10.5f, 50u, true, 50u,
                                     500u, audio, 1u, true) ||
        gp100_bias_trem_process(&tremolo, 50u, 4.0f, 50u, true, 50u,
                                     0u, audio, 1u, true) ||
        gp100_bias_trem_process(&tremolo, 50u, 0.5f, 50u, false, 50u,
                                     500u, NULL, 1u, true)) {
        fprintf(stderr, "Bias Trem bypass/validation test failed\n");
        return 4;
    }
    /* A knob moved while the block is off is in place when it comes back on. */
    {
        float off[2] = {0.25f, -0.5f};

        if (!gp100_bias_trem_reset(&tremolo, 10u, 0.5f, 10u, false, 10u) ||
            !gp100_bias_trem_process(&tremolo, 10u, 0.5f, 10u, false, 10u, 500u, off, 1u, true)) {
            return 90;
        }
        off[0] = 0.25f;
        off[1] = -0.5f;
        if (!gp100_bias_trem_process(&tremolo, 90u, 5.0f, 90u, false, 90u, 500u, off, 1u, false) ||
            tremolo.current_depth != tremolo.target_depth ||
            tremolo.current_rate_step != tremolo.target_rate_step ||
            tremolo.current_level != tremolo.target_level ||
            tremolo.current_edge_step != tremolo.target_edge_step ||
            off[0] != 0.25f || off[1] != -0.5f) {
            fprintf(stderr, "Bias Trem: a knob moved while off is not in place\n");
            return 91;
        }
    }
    /* The square wave does not click: no step above 2 % of its height even at the sharpest Bias. */
    if (!gp100_bias_trem_reset(&tremolo, 99u, 4.0f, 50u, false, 99u)) {
        return 92;
    }
    previous = -1.0f;
    for (frame = 0u; frame < 44100u; ++frame) {
        audio[0] = 1.0f;
        audio[1] = 1.0f;
        gp100_bias_trem_process(&tremolo, 99u, 4.0f, 50u, false, 99u, 500u,
                                audio, 1u, true);
        if (previous >= 0.0f && fabsf(audio[0] - previous) > 0.02f) {
            fprintf(stderr, "Bias Trem steps by %g\n",
                    audio[0] - previous);
            return 93;
        }
        previous = audio[0];
    }
    return 0;
}
