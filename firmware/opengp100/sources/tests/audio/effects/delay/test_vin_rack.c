#include "audio/effects/delay/vin_rack.h"

#include <math.h>

static gp100_vin_rack_t state;

int main(void)
{
    float audio[2] = {0.25f, -0.5f};
    float impulse[64u * 2u];
    float held[128u * 2u]; /* frames 1408 .. 1535 */
    size_t block;

    /* FdBk 50 and Time 20 ms start there (the stock seeds were swapped:
     * delay 50 ms and feedback 0.2, then a glide). */
    if (!gp100_vin_rack_reset(&state, 20u, 50u, 20.0f,
                                    50u, 50u, false, true) ||
        state.mod_direction[0] != 1.0f ||
        state.mod_direction[1] != -1.0f ||
        state.current_delay_samples != 882.0f ||
        state.target_delay_samples != 882.0f ||
        state.current_feedback != 0.5f ||
        state.target_feedback != 0.5f ||
        !gp100_vin_rack_process(&state, 99u, 99u, 20.0f,
                                     99u, 99u, false, true, 500u,
                                     audio, 1u, true) ||
        state.current_delay_samples != 882.0f ||
        !(state.current_mod > 0.5f && state.current_mod < 0.51f) ||
        !(state.current_mix > 0.2f) ||
        !(state.current_feedback > 0.5f) ||
        !(state.current_tone > 0.5f)) {
        return 1;
    }

    if (!gp100_vin_rack_reset(&state, 62u, 54u, 29.0f,
                                    60u, 65u, false, false)) {
        return 2;
    }
    for (block = 0u; block < 34u; ++block) {
        size_t sample;

        for (sample = 0u; sample < 64u * 2u; ++sample) {
            impulse[sample] = 0.0f;
        }
        if (block == 0u) {
            impulse[0] = 0.25f;
            impulse[1] = -0.125f;
        }
        if (!gp100_vin_rack_process(&state, 62u, 54u, 29.0f,
                                         60u, 65u, false, false, 500u,
                                         impulse, 64u, true)) {
            return 3;
        }
        for (sample = 0u; sample < 64u * 2u; ++sample) {
            const size_t frame = block * 64u + sample / 2u;

            if (!isfinite(impulse[sample]) ||
                (block != 0u && frame < 1432u && impulse[sample] != 0.0f)) {
                return 3;
            }
        }
        if (block == 22u || block == 23u) {
            for (sample = 0u; sample < 64u * 2u; ++sample) {
                held[(block - 22u) * 128u + sample] = impulse[sample];
            }
        }
    }
    /* Stereo echoes and sample holds after Time 29 ms plus the modulation
     * line (144 + 10 samples left, + 64.6 right): frames 1434 and 1488. */
    if (fabsf(held[(1434u - 1408u) * 2u] - 0.0349694751f) > 0.000001f ||
        held[(1434u - 1408u) * 2u] != held[(1435u - 1408u) * 2u] ||
        fabsf(held[(1488u - 1408u) * 2u + 1u] - -0.0222710632f) > 0.000001f ||
        held[(1488u - 1408u) * 2u + 1u] != held[(1489u - 1408u) * 2u + 1u]) {
        return 4;
    }

    audio[0] = 0.125f;
    audio[1] = -0.25f;
    if (!gp100_vin_rack_process(&state, 20u, 30u, 20.0f,
                                     20u, 20u, false, false, 500u,
                                     audio, 1u, false) ||
        audio[0] != 0.125f || audio[1] != -0.25f ||
        state.rings_active || state.write_index[0] != 0u ||
        state.mod_write_index[1] != 0u || state.mod_phase[1] != 1.0f ||
        !gp100_vin_rack_process(&state, 20u, 30u, 10.0f,
                                     20u, 20u, true, true, 500u,
                                     audio, 1u, true) ||
        state.target_delay_samples != 5513.0f ||
        /* In Sync the time glides to a new division too: one frame in it
         * has left the old time but not reached 5513. */
        !(state.current_delay_samples > 882.0f &&
          state.current_delay_samples < 5513.0f) ||
        gp100_vin_rack_process(&state, 20u, 30u, 11.0f,
                                    20u, 20u, true, true, 500u,
                                    audio, 1u, true) ||
        gp100_vin_rack_process(&state, 20u, 30u, 20.0f,
                                    100u, 20u, false, true, 500u,
                                    audio, 1u, true)) {
        return 5;
    }
    return 0;
}
