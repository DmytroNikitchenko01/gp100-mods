#include "audio/effects/reverb/shimmer_reverb.h"

#include <math.h>
#include <stdbool.h>

static gp100_shimmer_reverb_t state;

static bool run_block(float *audio, float value, bool enabled)
{
    for (size_t i = 0u; i < 128u; ++i) {
        audio[i] = value;
    }
    return gp100_shimmer_reverb_process(&state, 40u, 0u, 80u, 0, 0, false, audio, 64u, enabled);
}

static bool all_equal(const float *audio, float value)
{
    for (size_t i = 0u; i < 128u; ++i) {
        if (audio[i] != value) {
            return false;
        }
    }
    return true;
}

/* Off and on again before the old tail is cleared: the dry signal goes on (at mix 40 with its full level), the rest of
 * the clear is spread over at most 9 blocks, and nothing of the old tail plays. */
static bool restart_waits_for_the_clear(void)
{
    static float audio[128];
    unsigned waited = 0u;

    if (!gp100_shimmer_reverb_reset(&state, 40u, 0u, 80u, 0, 0, false)) {
        return false;
    }
    for (unsigned block = 0u; block < 400u; ++block) {
        if (!run_block(audio, block % 2u != 0u ? 0.5f : -0.5f, true)) {
            return false;
        }
    }
    if (!run_block(audio, 0.0f, true) || all_equal(audio, 0.0f) ||      /* it rings ... */
        !run_block(audio, 0.0f, false) || !state.clear_pending) {        /* ... and is cleared in parts */
        return false;
    }
    for (unsigned block = 0u; block < 2u; ++block) {
        if (!run_block(audio, 0.25f, true) || !state.clear_pending || !all_equal(audio, 0.25f)) {
            return false;
        }
    }
    for (unsigned block = 0u; block < 400u; ++block) {
        if (!run_block(audio, 0.0f, true) || !all_equal(audio, 0.0f)) {
            return false;
        }
        waited += state.clear_pending ? 1u : 0u;
    }
    if (waited > 7u || state.clear_pending) {
        return false;
    }
    for (unsigned block = 0u; block < 100u; ++block) {                  /* and then it is a reverb again */
        if (!run_block(audio, block == 0u ? 0.5f : 0.0f, true)) {
            return false;
        }
        if (block > 40u && !all_equal(audio, 0.0f)) {
            return true;
        }
    }
    return false;
}

int main(void)
{
    float audio[2] = {0.25f, -0.125f};
    int wet_seen = 0;
    int stereo_seen = 0;
    size_t frame;

    if (!gp100_shimmer_reverb_reset(&state, 20u, 0u, 0u,
                                          -50, 50, true) ||
        fabsf(state.decay - 0.5f) > 0.000001f ||
        fabsf(state.current_predelay) > 0.000001f ||
        state.lo_end != -50.0f || state.hi_end != 50.0f ||
        state.pitch_phase[1] != 524288u ||
        !gp100_shimmer_reverb_process(&state, 99u, 100u, 99u,
                                            50, -50, true, audio, 1u,
                                            true) ||
        !(state.current_mix > 0.2f) ||
        !(state.decay > 0.948f && state.decay < 0.951f)) {
        return 1;
    }

    if (!gp100_shimmer_reverb_reset(&state, 80u, 0u, 60u,
                                          0, 0, true)) {
        return 2;
    }
    for (frame = 0u; frame < 16000u; ++frame) {
        audio[0] = frame == 0u ? 1.0f : 0.0f;
        audio[1] = frame == 0u ? 0.5f : 0.0f;
        if (!gp100_shimmer_reverb_process(&state, 80u, 0u, 60u,
                                                0, 0, true, audio, 1u,
                                                true) ||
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
    if (!gp100_shimmer_reverb_process(&state, 20u, 50u, 50u,
                                            0, 0, false, audio, 1u,
                                            false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        gp100_shimmer_reverb_process(&state, 100u, 50u, 50u,
                                           0, 0, false, audio, 1u, true) ||
        gp100_shimmer_reverb_process(&state, 20u, 101u, 50u,
                                           0, 0, false, audio, 1u, true) ||
        gp100_shimmer_reverb_process(&state, 20u, 50u, 50u,
                                           -51, 0, false, audio, 1u, true) ||
        gp100_shimmer_reverb_process(&state, 20u, 50u, 50u,
                                           0, 51, false, audio, 1u, true)) {
        return 5;
    }
    if (!restart_waits_for_the_clear()) {
        return 20;
    }
    return 0;
}
