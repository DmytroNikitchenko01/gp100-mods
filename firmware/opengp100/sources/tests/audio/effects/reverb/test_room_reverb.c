#include "audio/effects/reverb/room_reverb.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static gp100_room_reverb_t state;
static gp100_room_reverb_t single;

int main(void)
{
    float audio[2] = {0.25f, -0.125f};
    int wet_seen = 0;
    int stereo_seen = 0;
    size_t frame;

    if (!gp100_room_reverb_reset(&state, 20u, 50u, 49u, true) ||
        fabsf(state.current_mix - 0.2f) > 0.000001f ||
        fabsf(state.current_predelay - 0.5f) > 0.000001f ||
        fabsf(state.decay - 0.522825f) > 0.000001f ||
        !gp100_room_reverb_process(&state, 99u, 100u, 99u, true,
                                        audio, 1u, true) ||
        !(state.current_mix > 0.2f) ||
        !(state.current_predelay > 0.5f) ||
        fabsf(state.decay - 0.7485f) > 0.000001f) {
        return 1;
    }

    if (!gp100_room_reverb_reset(&state, 80u, 0u, 70u, true)) {
        return 2;
    }
    for (frame = 0u; frame < 10000u; ++frame) {
        audio[0] = frame == 0u ? 1.0f : 0.0f;
        audio[1] = frame == 0u ? 1.0f : 0.0f;
        if (!gp100_room_reverb_process(&state, 80u, 0u, 70u, true,
                                            audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            return 3;
        }
        if (frame > 1300u && (fabsf(audio[0]) > 0.000001f ||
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
    if (!gp100_room_reverb_process(&state, 20u, 50u, 50u, false,
                                        audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        state.history_written || state.lfo_phase != 0.0f ||
        state.predelay_write != 0u || state.fdn_write[0] != 0u ||
        gp100_room_reverb_process(&state, 100u, 50u, 50u, false,
                                       audio, 1u, true) ||
        gp100_room_reverb_process(&state, 20u, 101u, 50u, false,
                                       audio, 1u, true) ||
        gp100_room_reverb_process(&state, 20u, 50u, 100u, false,
                                       audio, 1u, true) ||
        gp100_room_reverb_process(NULL, 20u, 50u, 50u, false,
                                       audio, 1u, true)) {
        return 5;
    }
    if (!gp100_room_reverb_reset(&state, 20u, 50u, 50u, false) ||
        !gp100_room_reverb_process(&state, 20u, 50u, 50u, false,
                                        audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        !state.bypass_cleared || state.history_written ||
        state.lfo_phase != 0.0f) {
        return 6;
    }

    /* Decay 0 < 1 < 2. */
    if (!gp100_room_reverb_reset(&state, 20u, 50u, 0u, false) ||
        state.decay != 0.0f ||
        !gp100_room_reverb_reset(&state, 20u, 50u, 1u, false) ||
        fabsf(state.decay - 0.03045f) > 0.000001f ||
        !gp100_room_reverb_reset(&state, 20u, 50u, 2u, false) ||
        !(state.decay > 0.0304f)) {
        return 7;
    }
    /* The passes work on groups of samples, and the lines move in a straight line through a block: the same sound as
     * sample by sample, also where a ring ends inside a block, and for a block that is no multiple of a group. */
    {
        float block[128];
        float worst = 0.0f;
        size_t at = 0u;

        if (!gp100_room_reverb_reset(&state, 50u, 30u, 80u, true) ||
            !gp100_room_reverb_reset(&single, 50u, 30u, 80u, true)) {
            return 8;
        }
        while (at < 16000u) {
            const size_t frames = at / 64u % 5u == 4u ? 37u : 64u;
            float expected[128];

            for (frame = 0u; frame < frames; ++frame) {
                block[frame * 2u] = 0.5f * sinf(6.2831853f * (float)((at + frame) % 441u) * 10.0f / 441.0f);
                block[frame * 2u + 1u] = 0.0f;
            }
            memcpy(expected, block, sizeof(block));
            for (frame = 0u; frame < frames; ++frame) {
                if (!gp100_room_reverb_process(&single, 50u, 30u, 80u, true, &expected[frame * 2u], 1u, true)) {
                    return 9;
                }
            }
            if (!gp100_room_reverb_process(&state, 50u, 30u, 80u, true, block, frames, true)) {
                return 9;
            }
            for (frame = 0u; frame < frames * 2u; ++frame) {
                worst = fmaxf(worst, fabsf(block[frame] - expected[frame]));
            }
            at += frames;
        }
        if (!(worst < 0.00005f)) {
            fprintf(stderr, "Room: blocks and single samples differ by %g\n", (double)worst);
            return 10;
        }
    }
    return 0;
}
