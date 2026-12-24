#include "audio/effects/delay/t_echo.h"

#include <math.h>
#include <stdio.h>

static gp100_t_echo_t echo_state;

int main(void)
{
    float audio[2] = {0.25f, -0.5f};
    size_t frame;
    int echo_observed = 0;

    if (!gp100_t_echo_reset(&echo_state, 20u, 20.0f, 50u,
                                 false, true) ||
        !gp100_t_echo_process(&echo_state, 99u, 20.0f, 99u,
                                   false, true, 500u, audio, 1u, true) ||
        echo_state.current_delay_samples != 882.0f ||
        !(echo_state.current_mix > 0.2f) ||
        !(echo_state.current_feedback > 0.5f)) {
        fprintf(stderr, "T-Echo control test failed\n");
        return 1;
    }
    for (frame = 0u; frame < 2048u; ++frame) {
        audio[0] = frame == 0u ? 0.25f : 0.0f;
        audio[1] = frame == 0u ? -0.125f : 0.0f;
        if (!gp100_t_echo_process(&echo_state, 80u, 20.0f, 50u,
                                       false, true, 500u,
                                       audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            fprintf(stderr, "T-Echo stability test failed\n");
            return 2;
        }
        if (frame > 850u &&
            (fabsf(audio[0]) > 0.000001f || fabsf(audio[1]) > 0.000001f)) {
            echo_observed = 1;
        }
    }
    if (!echo_observed) {
        fprintf(stderr, "T-Echo impulse test failed\n");
        return 3;
    }
    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_t_echo_process(&echo_state, 20u, 4.0f, 30u,
                                   true, false, 500u, audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_t_echo_process(&echo_state, 20u, 10.5f, 30u,
                                  true, true, 500u, audio, 1u, true) ||
        gp100_t_echo_process(&echo_state, 20u, 4.0f, 30u,
                                  true, true, 0u, audio, 1u, true)) {
        fprintf(stderr, "T-Echo validation test failed\n");
        return 4;
    }
    /* The tape wears an echo: at 6 kHz the second falls further below the first than at 500 Hz. */
    {
        float level[2][2];
        size_t tone;

        for (tone = 0u; tone < 2u; ++tone) {
            const float step = tone == 0u ? 0.0712f : 0.8548f;
            size_t echo;

            gp100_t_echo_reset(&echo_state, 99u, 60.0f, 80u, false, true);
            level[tone][0] = 0.0f;
            level[tone][1] = 0.0f;
            for (frame = 0u; frame < 8000u; ++frame) {
                audio[0] = frame < 1500u ? 0.1f * sinf((float)frame * step)
                                         : 0.0f;
                audio[1] = 0.0f;
                gp100_t_echo_process(&echo_state, 99u, 60.0f, 80u, false,
                                     true, 500u, audio, 1u, true);
                for (echo = 0u; echo < 2u; ++echo) {
                    const size_t start = 2646u * (echo + 1u);

                    if (frame > start + 500u && frame < start + 1300u) {
                        level[tone][echo] =
                            fmaxf(level[tone][echo], fabsf(audio[0]));
                    }
                }
            }
        }
        if (!(level[1][1] / level[1][0] < 0.6f * level[0][1] / level[0][0])) {
            fprintf(stderr, "T-Echo repeats do not get darker\n");
            return 5;
        }
    }
    return 0;
}
