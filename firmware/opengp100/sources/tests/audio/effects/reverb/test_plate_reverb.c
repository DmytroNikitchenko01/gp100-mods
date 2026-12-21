#include "audio/effects/reverb/plate_reverb.h"

#include <math.h>

static gp100_plate_reverb_t state;

int main(void)
{
    float audio[2] = {0.25f, -0.125f};
    int wet_seen = 0;
    int stereo_seen = 0;
    size_t frame;

    if (!gp100_plate_reverb_reset(&state, 20u, 0u, 30u, true) ||
        fabsf(state.decay - 0.4f) > 0.000001f ||
        fabsf(state.current_predelay - 0.5f) > 0.000001f ||
        fabsf(state.damping - 0.3f) > 0.000001f ||
        !gp100_plate_reverb_process(&state, 99u, 99u, 80u, true,
                                         audio, 1u, true) ||
        !(state.current_mix > 0.2f) ||
        !(state.decay > 0.948f && state.decay < 0.95f) ||
        fabsf(state.damping - 0.8f) > 0.000001f) {
        return 1;
    }

    if (!gp100_plate_reverb_reset(&state, 80u, 60u, 50u, true)) {
        return 2;
    }
    for (frame = 0u; frame < 12000u; ++frame) {
        audio[0] = frame == 0u ? 1.0f : 0.0f;
        audio[1] = frame == 0u ? 1.0f : 0.0f;
        if (!gp100_plate_reverb_process(&state, 80u, 60u, 50u, true,
                                             audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            return 3;
        }
        if (frame > 2000u && (fabsf(audio[0]) > 0.000001f ||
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
    if (!gp100_plate_reverb_process(&state, 20u, 50u, 50u, false,
                                         audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_plate_reverb_process(&state, 100u, 50u, 50u, false,
                                        audio, 1u, true) ||
        gp100_plate_reverb_process(&state, 20u, 50u, 100u, false,
                                        audio, 1u, true)) {
        return 5;
    }

    /* Decay's range is 0..100: 100 plays as 99. */
    if (!gp100_plate_reverb_reset(&state, 30u, 100u, 50u, false) ||
        !(state.decay > 0.948f && state.decay < 0.95f) ||
        !gp100_plate_reverb_process(&state, 30u, 100u, 50u, false,
                                         audio, 1u, true) ||
        !(state.decay > 0.948f && state.decay < 0.95f)) {
        return 6;
    }
    return 0;
}
