#include "audio/effects/modulation/opto_trem.h"

#include <math.h>
#include <stdio.h>

int main(void)
{
    gp100_opto_trem_t tremolo;
    float audio[2] = {0.25f, -0.5f};
    size_t frame;
    float loudest = 0.0f;
    float softest = 1.0f;

    if (!gp100_opto_trem_reset(&tremolo, 50u, 0.5f, false) ||
        tremolo.current_depth != 0.5f ||
        tremolo.current_rate_step != 0.0f ||
        !gp100_opto_trem_process(&tremolo, 99u, 10.0f, false, 500u,
                                      audio, 1u, true) ||
        !(tremolo.current_depth > 0.5f) ||
        !(tremolo.current_rate_step > 0.0f) ||
        !isfinite(audio[0]) || !isfinite(audio[1])) {
        fprintf(stderr, "Opto Trem control/state test failed\n");
        return 1;
    }

    for (frame = 0u; frame < 32768u; ++frame) {
        audio[0] = 0.5f;
        audio[1] = -0.75f;
        if (!gp100_opto_trem_process(&tremolo, 80u, 3.0f, false,
                                          500u, audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            fprintf(stderr, "Opto Trem stability test failed\n");
            return 2;
        }
        /* Both sides pulse together: it is a tremolo, not a pan, and pulses in mono too. */
        if (fabsf(audio[0] * 1.5f + audio[1]) > 0.000001f) {
            fprintf(stderr, "Opto Trem: left and right do not pulse together\n");
            return 3;
        }
        loudest = fmaxf(loudest, audio[0] - audio[1]);
        softest = fminf(softest, audio[0] - audio[1]);
    }
    if (loudest < softest * 2.0f) {
        fprintf(stderr, "Opto Trem: no pulse in the sum of both sides\n");
        return 3;
    }

    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_opto_trem_process(&tremolo, 50u, 4.0f, true, 500u,
                                      audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_opto_trem_reset(NULL, 50u, 0.5f, false) ||
        gp100_opto_trem_reset(&tremolo, 100u, 0.5f, false) ||
        gp100_opto_trem_process(&tremolo, 50u, 11.0f, false, 500u,
                                     audio, 1u, true) ||
        gp100_opto_trem_process(&tremolo, 50u, 10.5f, true, 500u,
                                     audio, 1u, true) ||
        gp100_opto_trem_process(&tremolo, 50u, 4.0f, true, 0u,
                                     audio, 1u, true) ||
        gp100_opto_trem_process(&tremolo, 50u, 0.5f, false, 500u,
                                     NULL, 1u, true)) {
        fprintf(stderr, "Opto Trem bypass/validation test failed\n");
        return 4;
    }
    /* A knob moved while the block is off is in place when it comes back on. */
    {
        float off[2] = {0.25f, -0.5f};

        if (!gp100_opto_trem_reset(&tremolo, 10u, 0.5f, false) ||
            !gp100_opto_trem_process(&tremolo, 10u, 0.5f, false, 500u, off, 1u, true)) {
            return 90;
        }
        off[0] = 0.25f;
        off[1] = -0.5f;
        if (!gp100_opto_trem_process(&tremolo, 90u, 5.0f, false, 500u, off, 1u, false) ||
            tremolo.current_depth != tremolo.target_depth ||
            tremolo.current_rate_step != tremolo.target_rate_step ||
            off[0] != 0.25f || off[1] != -0.5f) {
            fprintf(stderr, "Opto Trem: a knob moved while off is not in place\n");
            return 91;
        }
    }
    return 0;
}
