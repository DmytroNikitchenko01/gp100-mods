#include "audio/effects/delay/ping_pong.h"

#include <math.h>

static gp100_ping_pong_t state;

/* Largest output sample of an impulse at FdBk 99, Time 20 ms, in the first
 * and in the last 0.5 s of 6 s: the loop must not grow (the colour filters
 * peak +2.5 dB per round trip at 6.6 kHz). */
static int loop_decays(void)
{
    float block[64u * 2u];
    float early = 0.0f;
    float late = 0.0f;
    size_t frame = 0u;
    size_t b;
    size_t i;

    if (!gp100_ping_pong_reset(&state, 99u, 99u, 20.0f, false, true)) {
        return 0;
    }
    for (b = 0u; b < 4134u; ++b) {
        for (i = 0u; i < 128u; ++i) {
            block[i] = (b == 0u && i == 0u) ? 0.5f : 0.0f;
        }
        if (!gp100_ping_pong_process(&state, 99u, 99u, 20.0f, false, true,
                                     500u, block, 64u, true)) {
            return 0;
        }
        for (i = 0u; i < 64u; ++i, ++frame) {
            const float level = fmaxf(fabsf(block[2u * i]),
                                      fabsf(block[2u * i + 1u]));

            if (!isfinite(level)) {
                return 0;
            }
            if (frame >= 800u && frame < 800u + 22050u && level > early) {
                early = level;
            }
            if (frame >= 264600u - 22050u && level > late) {
                late = level;
            }
        }
    }
    return early > 0.01f && late < early * 0.5f;
}

int main(void)
{
    float audio[2] = {0.25f, -0.5f};
    size_t frame;
    int first_left_seen = 0;
    int second_right_seen = 0;

    if (!gp100_ping_pong_reset(&state, 0u, 50u, 20.0f,
                                     false, true) ||
        !gp100_ping_pong_process(&state, 0u, 50u, 20.0f,
                                      false, true, 500u,
                                      audio, 1u, true) ||
        audio[0] != 0.25f || audio[1] != -0.5f || /* each side stays there */
        state.current_delay_samples != 882.0f) {
        return 1;
    }

    if (!gp100_ping_pong_reset(&state, 80u, 60u, 20.0f,
                                     false, true)) {
        return 2;
    }
    for (frame = 0u; frame < 3000u; ++frame) {
        audio[0] = frame == 0u ? 0.25f : 0.0f;
        audio[1] = 0.0f;
        if (!gp100_ping_pong_process(&state, 80u, 60u, 20.0f,
                                          false, true, 500u,
                                          audio, 1u, true) ||
            !isfinite(audio[0]) || !isfinite(audio[1])) {
            return 3;
        }
        if (frame > 875u && frame < 1700u &&
            fabsf(audio[0]) > 0.000001f) {
            first_left_seen = 1;
        }
        if (frame > 1750u && fabsf(audio[1]) > 0.000001f) {
            second_right_seen = 1;
        }
    }
    if (!first_left_seen || !second_right_seen) {
        return 4;
    }

    /* Up to FdBk 72 the loop is the original one; from 73 it is capped. */
    if (!gp100_ping_pong_process(&state, 80u, 72u, 20.0f, false, true, 500u,
                                 audio, 1u, true) ||
        state.cap_row != 0u ||
        !gp100_ping_pong_reset(&state, 80u, 73u, 20.0f, false, true) ||
        !gp100_ping_pong_process(&state, 80u, 73u, 20.0f, false, true, 500u,
                                 audio, 1u, true) ||
        state.cap_row != 73u ||
        !loop_decays()) {
        return 6;
    }

    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_ping_pong_process(&state, 20u, 30u, 20.0f,
                                      false, false, 500u,
                                      audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        !gp100_ping_pong_process(&state, 20u, 30u, 10.0f,
                                      true, true, 500u,
                                      audio, 1u, true) ||
        state.target_delay_samples != 5513.0f ||
        /* In Sync the time glides to a new division too: one frame in it
         * has left the old time but not reached 5513. */
        !(state.current_delay_samples > 882.0f &&
          state.current_delay_samples < 5513.0f) ||
        gp100_ping_pong_process(&state, 20u, 30u, 10.5f,
                                     true, true, 500u,
                                     audio, 1u, true)) {
        return 5;
    }
    return 0;
}
