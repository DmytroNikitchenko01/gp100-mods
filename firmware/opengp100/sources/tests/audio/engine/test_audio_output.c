#include "audio/engine/audio_output.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static bool test_output_routing(void)
{
    const int32_t drums[] = {8, -4};
    const float left_expected[][2] = {{5.0f, 1.0f}, {3.0f, 2.0f}, {2.0f, -1.0f}};
    const float right_expected[][2] = {{-1.0f, -3.0f}, {-3.0f, -2.0f}, {2.0f, -1.0f}};

    for (int left = GP100_OUTPUT_CHAIN_AND_DRUMS; left <= GP100_OUTPUT_DRUMS; ++left) {
        for (int right = GP100_OUTPUT_CHAIN_AND_DRUMS; right <= GP100_OUTPUT_DRUMS; ++right) {
            float samples[] = {3.0f, -3.0f, 2.0f, -2.0f};
            gp100_audio_mix_output(samples, drums, 2u, 0.25f, left, right);
            if (samples[0] != left_expected[left][0] || samples[1] != right_expected[right][0] ||
                samples[2] != left_expected[left][1] || samples[3] != right_expected[right][1]) {
                return false;
            }
        }
    }
    float samples[] = {3.0f, -3.0f};
    gp100_audio_mix_output(samples, NULL, 1u, 0.25f, GP100_OUTPUT_CHAIN, GP100_OUTPUT_DRUMS);
    return samples[0] == 3.0f && samples[1] == 0.0f;
}

static int test_ramp_and_scale(void)
{
    gp100_audio_output_level_t level;
    float samples[4] = {1.0f, -1.0f, 0.5f, -0.5f};

    gp100_audio_output_level_reset(&level);
    if (level.current_percent != 0.0f || level.target_percent != 100u ||
        !gp100_audio_output_level_set_target(&level, 50u) ||
        !gp100_audio_output_level_apply(&level, samples, 2u) ||
        level.current_percent != 1.0f ||
        fabsf(samples[0] - 0.005f) > 0.000001f ||   /* half way there: the gain ramps across the block */
        fabsf(samples[3] + 0.005f) > 0.000001f) {
        return 1;
    }

    level.current_percent = 52.0f;
    samples[0] = 1.0f;
    samples[1] = 1.0f;
    if (!gp100_audio_output_level_apply(&level, samples, 1u) ||
        level.current_percent != 51.0f ||
        fabsf(samples[0] - 0.51f) > 0.000001f ||
        fabsf(samples[1] - 0.51f) > 0.000001f) {
        return 2;
    }
    return 0;
}

/* At 100 % the level leaves every bit alone, on the way there it does not. */
static bool test_full_level_leaves_every_bit(void)
{
    gp100_audio_output_level_t level = {.current_percent = 99.0f, .target_percent = 100u};
    const float before[8] = {0.1f, -0.0f, INFINITY, -INFINITY, NAN, 1.0e-42f, 3.0e38f, -0.3f};
    float samples[8];

    memcpy(samples, before, sizeof(samples));
    if (!gp100_audio_output_level_apply(&level, samples, 4u) || samples[0] == before[0] || level.current_percent != 100.0f) {
        return false;
    }
    memcpy(samples, before, sizeof(samples));
    return gp100_audio_output_level_apply(&level, samples, 4u) && memcmp(samples, before, sizeof(samples)) == 0;
}

static int test_validation(void)
{
    gp100_audio_output_level_t level;
    float samples[2] = {1.0f, 1.0f};

    gp100_audio_output_level_reset(&level);
    if (gp100_audio_output_level_set_target(&level, 101u) ||
        gp100_audio_output_level_apply(NULL, samples, 1u) ||
        gp100_audio_output_level_apply(&level, NULL, 1u) ||
        !gp100_audio_output_level_apply(&level, NULL, 0u)) {
        return 1;
    }
    return 0;
}

static int test_input_db_gain(void)
{
    gp100_audio_input_level_t level;
    float samples[4] = {1.0f, -0.5f, 1.0f, -0.5f};

    gp100_audio_input_level_reset(&level);
    if (!gp100_audio_input_level_set_target(&level, 20) ||
        !gp100_audio_input_level_apply(&level, samples, 2u) ||
        fabsf(level.current_gain - 0.02f) > 0.000001f ||
        fabsf(level.applied_gain - 0.005f) > 0.000001f ||
        fabsf(samples[0] - 0.0025f) > 0.000001f || fabsf(samples[1] + 0.00125f) > 0.000001f ||
        fabsf(samples[2] - 0.005f) > 0.000001f ||
        fabsf(samples[3] + 0.0025f) > 0.000001f) {
        return 1;
    }
    level.current_gain = level.applied_gain = 10.0f;
    level.target_db = 20;
    samples[0] = 2.0f;
    samples[1] = -2.0f;
    if (!gp100_audio_input_level_apply(&level, samples, 1u) ||
        samples[0] != 1.0f || samples[1] != -1.0f ||
        gp100_audio_input_level_set_target(&level, -21) ||
        gp100_audio_input_level_set_target(&level, 21) ||
        gp100_audio_input_level_apply(NULL, samples, 1u)) {
        return 2;
    }
    return 0;
}

static int test_volume_pedal_gain(void)
{
    gp100_audio_volume_pedal_t pedal;
    float samples[4] = {1.0f, -1.0f, 0.5f, -0.5f};

    gp100_audio_volume_pedal_reset(&pedal);
    if (pedal.current_gain != 0u || pedal.target_percent != 100u ||
        !gp100_audio_volume_pedal_apply(&pedal, samples, 2u) ||
        pedal.current_gain != 1u ||
        fabsf(samples[0] - 0.5f / 255.0f) > 0.000001f ||
        fabsf(samples[3] + 0.5f / 255.0f) > 0.000001f) {
        return 1;
    }

    pedal.current_gain = 128u;
    pedal.target_percent = 50u;
    samples[0] = 1.0f;
    samples[1] = -1.0f;
    if (!gp100_audio_volume_pedal_apply(&pedal, samples, 1u) ||
        pedal.current_gain != 127u ||
        fabsf(samples[0] - 127.0f / 255.0f) > 0.000001f ||
        fabsf(samples[1] + 127.0f / 255.0f) > 0.000001f ||
        !gp100_audio_volume_pedal_apply(&pedal, samples, 1u) ||
        pedal.current_gain != 127u) {
        return 2;
    }
    return 0;
}

static bool test_master_gain(void)
{
    gp100_audio_master_level_t master;
    float samples[2] = {1.0f, -0.5f};

    gp100_audio_master_level_reset(&master);
    if (master.current_gain != 0u || master.target_percent != 100u ||
        !gp100_audio_master_level_apply(&master, samples, 1u) ||
        samples[0] != 1.0f / 256.0f || samples[1] != -0.5f / 256.0f) {
        return false;
    }
    master.current_gain = 128u;
    master.target_percent = 50u;
    samples[0] = 1.0f;
    samples[1] = -1.0f;
    return gp100_audio_master_level_apply(&master, samples, 1u) &&
           master.current_gain == 127u &&
           samples[0] == 127.0f / 256.0f && samples[1] == -127.0f / 256.0f;
}

static bool test_volume_pedal_pcm(void)
{
    gp100_audio_volume_pedal_t pedal = {255u, 100u};
    const float unit = 0x1p-23f;
    /* 8421505 * 255 overflowed the stock 32-bit product and wrapped the sign;
     * hot samples must now pass through (later stages limit/saturate them). */
    float samples[6] = {8421504 * unit, -8421504 * unit,
                        8421505 * unit, -8421505 * unit,
                        3.0f, -3.0f};
    gp100_audio_volume_pedal_t half = {127u, 50u};   /* at its target */
    float quiet[4] = {2.0f, -2.0f, 0.5f, -0.5f};

    return gp100_audio_volume_pedal_apply_pcm(&pedal, samples, 3u) &&
           samples[0] == 8421504 * unit && samples[1] == -8421504 * unit &&
           samples[2] == 8421505 * unit && samples[3] == -8421505 * unit &&
           samples[4] == 3.0f && samples[5] == -3.0f &&
           gp100_audio_volume_pedal_apply_pcm(&half, quiet, 2u) &&
           half.current_gain == 127u &&
           fabsf(quiet[0] - 2.0f * 127.0f / 255.0f) < 1e-6f &&
           quiet[1] == -quiet[0] &&
           /* in range: the stock integer result, bit for bit */
           quiet[2] == (float)((4194304 * 127) / 255) * unit &&
           quiet[3] == (float)((-4194304 * 127) / 255) * unit;
}

/* Centre leaves every sample as it is; otherwise only the other side gets quieter, without a step. */
static bool test_balance(void)
{
    gp100_audio_balance_t balance;
    float samples[128];
    float last = 1.0f;

    gp100_audio_balance_reset(&balance);
    for (size_t i = 0u; i < 128u; ++i) {
        samples[i] = i % 3u == 0u ? -0.0f : 1.7f;
    }
    gp100_audio_balance_apply(&balance, samples, 64u);
    for (size_t i = 0u; i < 128u; ++i) {
        if (samples[i] != (i % 3u == 0u ? -0.0f : 1.7f) || (i % 3u == 0u && !signbit(samples[i]))) {
            return false;
        }
    }
    if (gp100_audio_balance_gains(41, &balance.target_left, &balance.target_right) ||
        gp100_audio_balance_gains(-41, &balance.target_left, &balance.target_right) ||
        !gp100_audio_balance_gains(12, &balance.target_left, &balance.target_right) ||      /* right 6 dB louder */
        fabsf(balance.target_left - 0.501187f) > 1e-5f || balance.target_right != 1.0f) {
        return false;
    }
    for (unsigned block = 0u; block < 12u; ++block) {
        for (size_t i = 0u; i < 128u; ++i) {
            samples[i] = 1.0f;
        }
        gp100_audio_balance_apply(&balance, samples, 64u);
        for (size_t frame = 0u; frame < 64u; ++frame) {
            if (samples[2u * frame] > last + 1e-6f || last - samples[2u * frame] > 0.001f || samples[2u * frame + 1u] != 1.0f) {
                return false;
            }
            last = samples[2u * frame];
        }
    }
    if (balance.left != balance.target_left || last != balance.target_left ||
        !gp100_audio_balance_gains(-40, &balance.target_left, &balance.target_right) ||
        balance.target_left != 1.0f || fabsf(balance.target_right - 0.1f) > 1e-6f ||
        !gp100_audio_balance_gains(0, &balance.target_left, &balance.target_right)) {
        return false;
    }
    for (unsigned block = 0u; block < 12u; ++block) {
        gp100_audio_balance_apply(&balance, samples, 64u);
    }
    return balance.left == 1.0f && balance.right == 1.0f;
}

/* A moving pedal: no step between two frames, across blocks too, above a 64th of the block's change. */
static bool test_volume_pedal_ramp(void)
{
    gp100_audio_volume_pedal_t pedal = {10u, 100u};
    float previous = 0.5f * 10.0f / 255.0f;

    for (unsigned block = 0u; block < 20u; ++block) {
        float samples[128];
        for (size_t i = 0u; i < 128u; ++i) {
            samples[i] = 0.5f;
        }
        if (!gp100_audio_volume_pedal_apply_pcm(&pedal, samples, 64u)) {
            return false;
        }
        for (size_t frame = 0u; frame < 64u; ++frame) {
            const float step = samples[2u * frame] - previous;
            if (step < 0.0f || step > 1.01f * 0.5f / 255.0f / 64.0f || samples[2u * frame] != samples[2u * frame + 1u]) {
                return false;
            }
            previous = samples[2u * frame];
        }
    }
    return pedal.current_gain == 30u && fabsf(previous - 0.5f * 30.0f / 255.0f) < 1e-6f;
}

int main(void)
{
    if (!test_full_level_leaves_every_bit()) {
        fprintf(stderr, "full output level changed a sample\n");
        return 80;
    }
    if (!test_balance()) {
        fprintf(stderr, "output balance failed\n");
        return 70;
    }
    if (!test_output_routing()) {
        fprintf(stderr, "chain and drum output routing did not match the selected channels\n");
        return 1;
    }
    int result = test_ramp_and_scale();
    if (result != 0) {
        fprintf(stderr, "ramp/scale test failed: %d\n", result);
        return 10 + result;
    }
    result = test_validation();
    if (result != 0) {
        fprintf(stderr, "validation test failed: %d\n", result);
        return 20 + result;
    }
    result = test_input_db_gain();
    if (result != 0) {
        fprintf(stderr, "input dB gain test failed: %d\n", result);
        return 30 + result;
    }
    result = test_volume_pedal_gain();
    if (result != 0) {
        fprintf(stderr, "volume pedal gain test failed: %d\n", result);
        return 40 + result;
    }
    if (!test_master_gain()) {
        fprintf(stderr, "master gain did not follow the factory Q8 ramp\n");
        return 50;
    }
    if (!test_volume_pedal_ramp()) {
        fprintf(stderr, "volume pedal ramp test failed\n");
        return 1;
    }
    if (!test_volume_pedal_pcm()) {
        fprintf(stderr, "expression PCM gain wrapped or changed in-range samples\n");
        return 60;
    }
    return 0;
}
