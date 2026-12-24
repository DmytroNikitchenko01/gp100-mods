#include "audio/effects/reverb/hall_reverb.h"

#include <math.h>

static gp100_hall_reverb_t state;

int main(void)
{
    float audio[2] = {0.25f, -0.125f};
    int wet_seen = 0;
    int stereo_seen = 0;
    size_t frame;

    if (!gp100_hall_reverb_reset(&state, 20u, 50u, 0u, true) ||
        fabsf(state.decay - 0.4f) > 0.000001f ||
        !gp100_hall_reverb_process(&state, 99u, 100u, 99u, true,
                                        audio, 1u, true) ||
        !(state.current_mix > 0.2f) ||
        !(state.current_predelay > 0.5f) ||
        !(state.decay > 0.948f && state.decay < 0.95f)) {
        return 1;
    }

    if (!gp100_hall_reverb_reset(&state, 80u, 0u, 60u, true)) {
        return 2;
    }
    for (frame = 0u; frame < 12000u; ++frame) {
        audio[0] = frame == 0u ? 1.0f : 0.0f;
        audio[1] = frame == 0u ? 1.0f : 0.0f;
        if (!gp100_hall_reverb_process(&state, 80u, 0u, 60u, true,
                                            audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            return 3;
        }
        if (frame > 2100u && (fabsf(audio[0]) > 0.000001f ||
                              fabsf(audio[1]) > 0.000001f)) {
            wet_seen = 1;
        }
        if (fabsf(audio[0] - audio[1]) > 0.000001f) {
            stereo_seen = 1;
        }
    }
    if (!wet_seen || !stereo_seen) {
        return 4;
    }

    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_hall_reverb_process(&state, 20u, 50u, 50u, false,
                                        audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_hall_reverb_process(&state, 100u, 50u, 50u, false,
                                       audio, 1u, true) ||
        gp100_hall_reverb_process(&state, 20u, 101u, 50u, false,
                                       audio, 1u, true) ||
        gp100_hall_reverb_process(&state, 20u, 50u, 100u, false,
                                       audio, 1u, true)) {
        return 5;
    }
    /* Dense from 100 ms on: in a smooth tail 32 % of the samples lie above the rms, in single echoes far fewer. */
    {
        static float tail[1764];
        float power = 0.0f;
        size_t above = 0u;
        size_t frame;

        if (!gp100_hall_reverb_reset(&state, 50u, 0u, 50u, true)) {
            return 20;
        }
        for (frame = 0u; frame < 5292u; ++frame) {
            float audio[2] = {0.0f, 0.0f};

            if (frame == 0u) {
                audio[0] = 0.5f;
                audio[1] = 0.5f;
            }
            if (!gp100_hall_reverb_process(&state, 50u, 0u, 50u, true, audio, 1u,
                                           true)) {
                return 21;
            }
            if (frame >= 3528u) {
                tail[frame - 3528u] = audio[0];
                power += audio[0] * audio[0];
            }
        }
        power = sqrtf(power / 1764.0f);
        for (frame = 0u; frame < 1764u; ++frame) {
            above += fabsf(tail[frame]) > power;
        }
        if (above < 1764u * 16u / 100u) {
            return 22;
        }
    }
    /* Decay 99 with a loud input stays bounded and dies away. */
    {
        float loudest = 0.0f;
        float last = 0.0f;
        size_t block;

        if (!gp100_hall_reverb_reset(&state, 99u, 99u, 99u, true)) {
            return 23;
        }
        for (block = 0u; block < 20000u; ++block) {
            float audio[128];
            size_t sample;

            last = 0.0f;
            for (sample = 0u; sample < 128u; ++sample) {
                audio[sample] = block < 2000u
                    ? sinf((float)(block * 64u + sample / 2u) * 0.05f) : 0.0f;
            }
            if (!gp100_hall_reverb_process(&state, 99u, 99u, 99u, true, audio,
                                           64u, true)) {
                return 24;
            }
            for (sample = 0u; sample < 128u; ++sample) {
                last = fmaxf(last, fabsf(audio[sample]));
            }
            loudest = fmaxf(loudest, last);
        }
        if (!(loudest < 8.0f) || !(last < loudest * 0.05f)) {
            return 25;
        }
    }
    return 0;
}
