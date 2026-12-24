#include "audio/effects/delay/m_echo.h"

#include <math.h>
#include <stdio.h>

static gp100_m_echo_t echo_state;

int main(void)
{
    float audio[2] = {0.25f, -0.5f};
    size_t frame;
    int echo_observed = 0;

    if (!gp100_m_echo_reset(&echo_state, 20u, 20.0f, 50u,
                                 false, true) ||
        !gp100_m_echo_process(&echo_state, 99u, 20.0f, 99u,
                                   false, true, 500u, audio, 1u, true) ||
        echo_state.current_delay_samples != 882.0f ||
        !(echo_state.current_mix > 0.2f) ||
        !(echo_state.current_feedback > 0.5f)) {
        fprintf(stderr, "M-Echo control test failed\n");
        return 1;
    }
    for (frame = 0u; frame < 2048u; ++frame) {
        audio[0] = frame == 0u ? 0.25f : 0.0f;
        audio[1] = frame == 0u ? -0.125f : 0.0f;
        if (!gp100_m_echo_process(&echo_state, 80u, 20.0f, 50u,
                                       false, true, 500u,
                                       audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            fprintf(stderr, "M-Echo stability test failed\n");
            return 2;
        }
        if (frame > 850u &&
            (fabsf(audio[0]) > 0.000001f || fabsf(audio[1]) > 0.000001f)) {
            echo_observed = 1;
        }
    }
    if (!echo_observed) {
        fprintf(stderr, "M-Echo impulse test failed\n");
        return 3;
    }
    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_m_echo_process(&echo_state, 20u, 4.0f, 30u,
                                   true, false, 500u, audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_m_echo_reset(NULL, 20u, 500.0f, 30u, false, true) ||
        gp100_m_echo_process(&echo_state, 20u, 10.5f, 30u,
                                  true, true, 500u, audio, 1u, true) ||
        gp100_m_echo_process(&echo_state, 20u, 4.0f, 30u,
                                  true, true, 0u, audio, 1u, true) ||
        gp100_m_echo_process(&echo_state, 20u, 500.0f, 30u,
                                  false, true, 500u, NULL, 1u, true)) {
        fprintf(stderr, "M-Echo validation test failed\n");
        return 4;
    }
    /* FdBk 99 dies away at any Time: the loop's filters peak above 1. */
    {
        static const float times[3] = {20.0f, 60.0f, 150.0f};
        size_t index;

        for (index = 0u; index < 3u; ++index) {
            float early = 0.0f;
            float late = 0.0f;
            size_t block;

            if (!gp100_m_echo_reset(&echo_state, 50u, times[index], 99u,
                                    false, true)) {
                return 10;
            }
            for (block = 0u; block < 5168u; ++block) {
                float noise[128];
                size_t sample;

                for (sample = 0u; sample < 128u; ++sample) {
                    noise[sample] = block < 64u
                        ? 0.2f * sinf((float)(block * 64u + sample / 2u) *
                                      0.1624f)
                        : 0.0f;
                }
                if (!gp100_m_echo_process(&echo_state, 50u, times[index], 99u,
                                          false, true, 500u, noise, 64u, true)) {
                    return 10;
                }
                for (sample = 0u; sample < 128u; ++sample) {
                    const float level = fabsf(noise[sample]);

                    if (!(level < 4.0f)) {
                        return 11;
                    }
                    if (block >= 64u && block < 192u) {
                        early = fmaxf(early, level);
                    } else if (block >= 5040u) {
                        late = fmaxf(late, level);
                    }
                }
            }
            if (!(late < early * 0.8f)) {
                return 12;
            }
        }
    }
    /* The first echo does not follow FdBk: at 0 there is one echo, as loud as at 50. */
    {
        float first[2] = {0.0f, 0.0f};
        size_t setting;

        for (setting = 0u; setting < 2u; ++setting) {
            const uint8_t feedback = setting == 0u ? 0u : 50u;

            gp100_m_echo_reset(&echo_state, 50u, 20.0f, feedback, false, true);
            for (frame = 0u; frame < 1600u; ++frame) {
                audio[0] = frame == 0u ? 0.25f : 0.0f;
                audio[1] = 0.0f;
                gp100_m_echo_process(&echo_state, 50u, 20.0f, feedback, false,
                                     true, 500u, audio, 1u, true);
                if (frame > 850u) {
                    first[setting] = fmaxf(first[setting], fabsf(audio[0]));
                }
            }
        }
        if (!(first[0] > 0.001f) ||
            fabsf(first[0] - first[1]) > first[1] * 0.02f) {
            fprintf(stderr, "M-Echo first echo %g at FdBk 0, %g at 50\n",
                    first[0], first[1]);
            return 13;
        }
    }
    return 0;
}
