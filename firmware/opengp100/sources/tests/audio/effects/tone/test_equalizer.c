#include "audio/effects/tone/equalizer.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int close_enough(float actual, float expected, float tolerance)
{
    return fabsf(actual - expected) <= tolerance;
}

static int test_eq1_flat_response_and_level_slew(void)
{
    gp100_equalizer_t equalizer;
    float parameters[6] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 50.0f};
    float audio[4] = {0.25f, -1.0f, -0.5f, 1.0f};

    if (!gp100_equalizer_reset(
            &equalizer, GP100_EQUALIZER_1, parameters) ||
        !close_enough(equalizer.bands[0].frequency_hz, 125.0f, 0.001f) ||
        !close_enough(equalizer.bands[3].two_q, 2.334f, 0.0001f) ||
        !gp100_equalizer_process(
            &equalizer, parameters, audio, 2u, true) ||
        !close_enough(audio[0], 0.25f, 0.000001f) ||
        !close_enough(audio[1], -1.0f, 0.000001f) ||
        !close_enough(audio[2], -0.5f, 0.000001f) ||
        !close_enough(audio[3], 1.0f, 0.000001f)) {
        return 1;
    }

    /* VOL glides (one pole, about 40 ms) instead of stepping 0.005 a block,
     * and lands exactly on the knob's value. The block before was stereo,
     * so the right channel still runs on its own histories: the same within
     * rounding. */
    parameters[5] = 51.0f;
    audio[0] = 1.0f;
    audio[1] = 1.0f;
    if (!gp100_equalizer_process(
            &equalizer, parameters, audio, 1u, true) ||
        !close_enough(equalizer.level, 0.5f + 0.01f * 0.0356f, 0.000001f) ||
        !close_enough(audio[0], 2.0f * equalizer.level, 0.00001f) ||
        !close_enough(audio[1], audio[0], 0.000001f)) {
        return 2;
    }
    for (int block = 0; block < 200; ++block) {
        audio[0] = audio[1] = 0.0f;
        if (!gp100_equalizer_process(
                &equalizer, parameters, audio, 1u, true)) {
            return 3;
        }
    }
    if (equalizer.level != 0.51f) {
        return 4;
    }
    return 0;
}

static int test_band_gain_glides(void)
{
    gp100_equalizer_t equalizer;
    float parameters[6] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 50.0f};
    float audio[128] = {0.0f};
    const float target = powf(10.0f, 12.0f / 40.0f);
    float previous = 1.0f;
    int block;

    if (!gp100_equalizer_reset(&equalizer, GP100_EQUALIZER_1, parameters) ||
        equalizer.bands[0].amplitude != 1.0f) {
        return 1;
    }
    /* a jump of the 125 Hz knob to +12 dB: the band gets there over
     * about 15 ms (one-pole, 64-frame steps), never past it */
    parameters[0] = 50.0f;
    for (block = 0; block < 150; ++block) {
        if (!gp100_equalizer_process(
                &equalizer, parameters, audio, 64u, true)) {
            return 2;
        }
        if (equalizer.bands[0].amplitude < previous ||
            equalizer.bands[0].amplitude > target) {
            return 3;
        }
        if (block == 0 &&
            !close_enough(equalizer.bands[0].amplitude,
                          1.0f + (target - 1.0f) * 0.0922f, 0.00001f)) {
            return 4;
        }
        previous = equalizer.bands[0].amplitude;
    }
    if (equalizer.bands[0].amplitude != target ||
        !close_enough(equalizer.bands[0].gain_db, 12.0f, 0.0001f)) {
        return 5;
    }
    return 0;
}

/* A stereo input keeps its image: each channel comes out as if it had been
 * the dual-mono input of its own EQ, bit for bit; dual mono stays dual mono. */
static int test_stereo_channels_are_independent(void)
{
    static gp100_equalizer_t stereo;
    static gp100_equalizer_t left_only;
    static gp100_equalizer_t right_only;
    float parameters[6] = {30.0f, -20.0f, 0.0f, 10.0f, -40.0f, 60.0f};
    float audio[128];
    float left[128];
    float right[128];
    uint32_t seed = 7u;
    int block;
    size_t frame;

    if (!gp100_equalizer_reset(&stereo, GP100_EQUALIZER_2, parameters) ||
        !gp100_equalizer_reset(&left_only, GP100_EQUALIZER_2, parameters) ||
        !gp100_equalizer_reset(&right_only, GP100_EQUALIZER_2, parameters)) {
        return 1;
    }
    for (block = 0; block < 60; ++block) {
        if (block == 20) {
            parameters[0] = -50.0f; /* a knob move while it runs */
            parameters[5] = 80.0f;
        }
        for (frame = 0u; frame < 64u; ++frame) {
            seed = seed * 1664525u + 1013904223u;
            left[2u * frame] = left[2u * frame + 1u] =
                (float)(int32_t)seed / 4294967296.0f;
            seed = seed * 1664525u + 1013904223u;
            right[2u * frame] = right[2u * frame + 1u] =
                (float)(int32_t)seed / 4294967296.0f;
            audio[2u * frame] = left[2u * frame];
            audio[2u * frame + 1u] = right[2u * frame];
        }
        if (!gp100_equalizer_process(&stereo, parameters, audio, 64u, true) ||
            !gp100_equalizer_process(&left_only, parameters, left, 64u, true) ||
            !gp100_equalizer_process(&right_only, parameters, right, 64u,
                                     true)) {
            return 2;
        }
        for (frame = 0u; frame < 64u; ++frame) {
            if (memcmp(&audio[2u * frame], &left[2u * frame],
                       sizeof(float)) != 0 ||
                memcmp(&audio[2u * frame + 1u], &right[2u * frame],
                       sizeof(float)) != 0 ||
                memcmp(&left[2u * frame], &left[2u * frame + 1u],
                       sizeof(float)) != 0) {
                return 3;
            }
        }
    }
    return 0;
}

static int test_eq2_layout(void)
{
    gp100_equalizer_t equalizer;
    const float parameters[6] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 50.0f};
    static const float frequencies[5] = {
        50.0f, 120.0f, 400.0f, 800.0f, 2000.0f
    };
    static const float two_q[5] = {
        1.414f, 1.414f, 1.238f, 1.414f, 1.414f
    };
    size_t band;

    if (!gp100_equalizer_reset(
            &equalizer, GP100_EQUALIZER_2, parameters)) {
        return 1;
    }
    for (band = 0u; band < 5u; ++band) {
        if (!close_enough(equalizer.bands[band].frequency_hz,
                          frequencies[band], 0.001f) ||
            !close_enough(equalizer.bands[band].two_q,
                          two_q[band], 0.0001f)) {
            return 2;
        }
    }
    return 0;
}

static int test_mess_eq_factory_curves(void)
{
    gp100_equalizer_t equalizer;
    const float parameters[5] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f};
    static const float frequencies[5] = {
        31.0f, 370.0f, 688.5f, 1605.0f, 6025.0f
    };
    static const float gains[5] = {0.0f, 1.0f, 0.0f, 0.0f, 0.0f};
    static const float two_q[5] = {
        0.432f, 1.424f, 1.209f, 0.884f, 1.605f
    };
    size_t band;

    if (!gp100_equalizer_reset(
            &equalizer, GP100_EQUALIZER_MESS, parameters)) {
        return 1;
    }
    for (band = 0u; band < 5u; ++band) {
        if (!close_enough(equalizer.bands[band].frequency_hz,
                          frequencies[band], 0.001f) ||
            !close_enough(equalizer.bands[band].gain_db,
                          gains[band], 0.0001f) ||
            !close_enough(equalizer.bands[band].two_q,
                          two_q[band], 0.0001f)) {
            return 2;
        }
    }
    return 0;
}

static int test_bypass_and_validation(void)
{
    gp100_equalizer_t equalizer;
    const float valid[6] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 50.0f};
    float invalid[6] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 100.0f};
    float audio[2] = {0.25f, -0.5f};

    if (!gp100_equalizer_reset(
            &equalizer, GP100_EQUALIZER_1, valid) ||
        !gp100_equalizer_process(
            &equalizer, valid, audio, 1u, false) ||
        audio[0] != 0.25f || audio[1] != -0.5f ||
        gp100_equalizer_process(
            &equalizer, invalid, audio, 1u, true) ||
        gp100_equalizer_reset(
            NULL, GP100_EQUALIZER_1, valid) ||
        gp100_equalizer_reset(
            &equalizer, (gp100_equalizer_type_t)3, valid) ||
        gp100_equalizer_process(
            &equalizer, valid, NULL, 1u, true)) {
        return 1;
    }

    invalid[5] = 50.0f;
    invalid[2] = -51.0f;
    if (gp100_equalizer_reset(
            &equalizer, GP100_EQUALIZER_MESS, invalid)) {
        return 2;
    }
    return 0;
}

/* A stereo effect before the EQ goes away: the right channel keeps its own
 * histories for 512 blocks (it still rings with its own signal), then takes
 * the copy of the left again, by then within rounding of it. */
static int test_stereo_to_dual_mono_keeps_right_ringing(void)
{
    static gp100_equalizer_t stereo;
    static gp100_equalizer_t right_only;
    float parameters[6] = {50.0f, 0.0f, 0.0f, 0.0f, 0.0f, 50.0f};
    float audio[128];
    float right[128];
    uint32_t seed = 11u;
    int block;
    size_t frame;

    if (!gp100_equalizer_reset(&stereo, GP100_EQUALIZER_1, parameters) ||
        !gp100_equalizer_reset(&right_only, GP100_EQUALIZER_1, parameters)) {
        return 1;
    }
    for (block = 0; block < 30 + 512 + 20; ++block) {
        for (frame = 0u; frame < 64u; ++frame) {
            float left_input;
            float right_input;

            seed = seed * 1664525u + 1013904223u;
            left_input = (float)(int32_t)seed / 4294967296.0f;
            seed = seed * 1664525u + 1013904223u;
            right_input = block < 30 ? (float)(int32_t)seed / 4294967296.0f
                                     : left_input;
            audio[2u * frame] = left_input;
            audio[2u * frame + 1u] = right_input;
            right[2u * frame] = right[2u * frame + 1u] = right_input;
        }
        if (!gp100_equalizer_process(&stereo, parameters, audio, 64u, true) ||
            !gp100_equalizer_process(&right_only, parameters, right, 64u,
                                     true)) {
            return 2;
        }
        for (frame = 0u; frame < 64u; ++frame) {
            const float r = audio[2u * frame + 1u];

            if (block < 30 + 512) {
                /* on its own: the same bits as the right signal alone */
                if (memcmp(&r, &right[2u * frame], sizeof(r)) != 0) {
                    return 3;
                }
            } else if (memcmp(&r, &audio[2u * frame], sizeof(r)) != 0 ||
                       fabsf(r - right[2u * frame]) > 1e-4f) {
                return 4; /* the copy again, no jump */
            }
        }
    }
    return 0;
}

/* Knobs moved while the EQ is off are in place when it comes on: nothing
 * glides in (band gain, level), also a glide that was under way. */
static int test_knobs_moved_while_off_apply_at_once(void)
{
    static gp100_equalizer_t equalizer;
    float parameters[6] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 50.0f};
    float audio[128];
    int block;

    memset(audio, 0, sizeof(audio));
    if (!gp100_equalizer_reset(&equalizer, GP100_EQUALIZER_1, parameters)) {
        return 1;
    }
    parameters[1] = -40.0f; /* moved while on: starts to glide */
    if (!gp100_equalizer_process(&equalizer, parameters, audio, 64u, true) ||
        equalizer.bands[1].amplitude == equalizer.bands[1].amplitude_target) {
        return 2;
    }
    parameters[0] = 50.0f; /* moved while off */
    parameters[5] = 80.0f;
    for (block = 0; block < 2; ++block) {
        if (!gp100_equalizer_process(&equalizer, parameters, audio, 64u,
                                     false)) {
            return 3;
        }
    }
    if (equalizer.level != 80.0f * 0.01f ||
        equalizer.bands[0].amplitude != equalizer.bands[0].amplitude_target ||
        equalizer.bands[1].amplitude != equalizer.bands[1].amplitude_target ||
        !close_enough(equalizer.bands[0].amplitude_target,
                      powf(10.0f, 12.0f / 40.0f), 1e-6f)) {
        return 4;
    }
    /* on again: the first block runs at the new settings, no ramp */
    audio[0] = audio[1] = 0.5f;
    if (!gp100_equalizer_process(&equalizer, parameters, audio, 1u, true) ||
        equalizer.level != 80.0f * 0.01f ||
        equalizer.bands[0].amplitude != equalizer.bands[0].amplitude_target) {
        return 5;
    }
    return 0;
}

int main(void)
{
    int result = test_eq1_flat_response_and_level_slew();

    if (result != 0) {
        fprintf(stderr, "EQ 1 test failed: %d\n", result);
        return 10 + result;
    }
    result = test_band_gain_glides();
    if (result != 0) {
        fprintf(stderr, "band glide test failed: %d\n", result);
        return 50 + result;
    }
    result = test_stereo_channels_are_independent();
    if (result != 0) {
        fprintf(stderr, "stereo test failed: %d\n", result);
        return 60 + result;
    }
    result = test_stereo_to_dual_mono_keeps_right_ringing();
    if (result != 0) {
        fprintf(stderr, "stereo to dual mono test failed: %d\n", result);
        return 70 + result;
    }
    result = test_knobs_moved_while_off_apply_at_once();
    if (result != 0) {
        fprintf(stderr, "knobs moved while off test failed: %d\n", result);
        return 80 + result;
    }
    result = test_eq2_layout();
    if (result != 0) {
        fprintf(stderr, "EQ 2 test failed: %d\n", result);
        return 20 + result;
    }
    result = test_mess_eq_factory_curves();
    if (result != 0) {
        fprintf(stderr, "Mess EQ test failed: %d\n", result);
        return 30 + result;
    }
    result = test_bypass_and_validation();
    if (result != 0) {
        fprintf(stderr, "validation test failed: %d\n", result);
        return 40 + result;
    }
    return 0;
}
