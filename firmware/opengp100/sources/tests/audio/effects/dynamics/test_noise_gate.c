#include "audio/effects/dynamics/noise_gate.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int close_enough(float actual, float expected, float tolerance)
{
    return fabsf(actual - expected) <= tolerance;
}

static int test_gate1_opens_at_once(void)
{
    gp100_noise_gate_t gate;
    const float parameters[1] = {20.0f};
    float audio[6] = {1.0f, -0.5f, 1.0f, 0.25f, 1.0f, 0.75f};
    const float detector[6] = {0.0f, 0.001f, 0.0f, 0.0f, 0.0f, 0.0f};
    float opened;

    if (!gp100_noise_gate_reset(
            &gate, GP100_NOISE_GATE_1, parameters) ||
        !close_enough(gate.threshold_linear, 0.0001f, 0.0000001f) ||
        !close_enough(gate.attack_seconds, 0.001f, 0.0000001f) ||
        !close_enough(gate.release_seconds, 0.15f, 0.0000001f) ||
        !gp100_noise_gate_process(
            &gate, parameters, audio, detector, 1u, true)) {
        return 1;
    }
    opened = 1.0f - gate.attack_coefficient;
    /* the right channel gets the same gain on its own signal */
    if (!close_enough(audio[0], opened, 0.0000001f) ||
        !close_enough(audio[1], -0.5f * opened, 0.0000001f)) {
        return 2;
    }

    /* it goes on opening while the detector is between two peaks */
    if (!gp100_noise_gate_process(
            &gate, parameters, &audio[2], &detector[2], 1u, true) ||
        !(audio[2] > opened)) {
        return 3;
    }
    return 0;
}

/* A signal of `frames`, 64 at a time as on the pedal; gains[] gets the gain of every frame. */
static bool run_gate(gp100_noise_gate_t *gate, const float *parameters, const float *signal, float *gains, size_t frames)
{
    float detector[128];
    float audio[128];
    size_t at;
    size_t i;

    for (at = 0u; at + 64u <= frames; at += 64u) {
        for (i = 0u; i < 64u; ++i) {
            detector[2u * i] = 0.0f;
            detector[2u * i + 1u] = signal[at + i];
            audio[2u * i] = audio[2u * i + 1u] = 1.0f;
        }
        if (!gp100_noise_gate_process(gate, parameters, audio, detector, 64u, true)) {
            return false;
        }
        for (i = 0u; i < 64u; ++i) {
            gains[at + i] = audio[2u * i];
        }
    }
    return true;
}

#define SECOND 44096u      /* whole blocks */
static float s_signal[4u * SECOND];
static float s_gain[4u * SECOND];

static float tone(float hertz, size_t frame)
{
    const float t = (float)frame / 44100.0f;
    return 0.6f * sinf(6.2831853f * hertz * t) + 0.4f * sinf(6.2831853f * 2.0f * hertz * t);
}

static int test_a_dying_note_closes_it_once(void)
{
    static const float strings[] = {30.87f, 41.2f, 55.0f, 82.4f, 110.0f, 329.6f};
    const float fast[3] = {50.0f, 0.0f, 0.0f};      /* -50 dB */
    size_t s;
    size_t i;

    for (s = 0u; s < sizeof(strings) / sizeof(strings[0]); ++s) {
        for (int type = 0; type < 2; ++type) {
            gp100_noise_gate_t gate;
            bool fell = false;
            for (i = 0u; i < 4u * SECOND; ++i) {
                s_signal[i] = 0.1f * tone(strings[s], i) * expf(-2.0f * (float)i / 44100.0f);
            }
            if (!gp100_noise_gate_reset(&gate, (gp100_noise_gate_type_t)type, fast) ||
                !run_gate(&gate, fast, s_signal, s_gain, 4u * SECOND)) {
                return 1;
            }
            for (i = 2000u; i < 4u * SECOND; ++i) {
                fell |= s_gain[i] < s_gain[i - 1u];
                if (fell && s_gain[i] > s_gain[i - 1u]) {
                    return 2;
                }
            }
            if (!fell || s_gain[4u * SECOND - 1u] != 0.0f) {
                return 3;
            }
        }
    }
    return 0;
}

static int test_a_muted_string_is_cut_off_and_a_fading_one_is_not(void)
{
    const float parameters[3] = {50.0f, 0.0f, 99.0f};      /* the slowest release */
    gp100_noise_gate_t gate;
    size_t i;

    for (i = 0u; i < 4u * SECOND; ++i) {
        s_signal[i] = 0.1f * tone(82.4f, i) * (i < SECOND ? 1.0f : expf(-(float)(i - SECOND) / 176.0f));
    }
    if (!gp100_noise_gate_reset(&gate, GP100_NOISE_GATE_2, parameters) ||
        !run_gate(&gate, parameters, s_signal, s_gain, 4u * SECOND) ||
        s_gain[SECOND - 1u] < 0.999f || s_gain[SECOND + 2205u] > 0.01f) {      /* 50 ms */
        return 1;
    }
    for (i = 0u; i < 4u * SECOND; ++i) {
        s_signal[i] = 0.1f * tone(82.4f, i) * expf(-2.0f * (float)i / 44100.0f);
    }
    if (!gp100_noise_gate_reset(&gate, GP100_NOISE_GATE_2, parameters) ||
        !run_gate(&gate, parameters, s_signal, s_gain, 4u * SECOND)) {
        return 2;
    }
    for (i = 2000u; i < 4u * SECOND && s_gain[i] >= s_gain[i - 1u]; ++i) {}
    if (i + 2205u >= 4u * SECOND || s_gain[i + 2205u] < 0.1f) {
        return 3;
    }
    return 0;
}

static int test_hum_does_not_open_it(void)
{
    const float parameters[1] = {50.0f};
    gp100_noise_gate_t gate;
    size_t i;

    for (i = 0u; i < SECOND; ++i) {
        s_signal[i] = 0.00316f * 2.0f * sinf(6.2831853f * 50.0f * (float)i / 44100.0f);      /* 6 dB above the threshold */
    }
    if (!gp100_noise_gate_reset(&gate, GP100_NOISE_GATE_1, parameters) ||
        !run_gate(&gate, parameters, s_signal, s_gain, SECOND)) {
        return 1;
    }
    for (i = 0u; i < SECOND; ++i) {
        if (s_gain[i] != 0.0f) return 2;
    }
    return 0;
}

static int test_gate2_parameter_mapping_and_live_update(void)
{
    gp100_noise_gate_t gate;
    float parameters[3] = {20.0f, 25.0f, 60.0f};
    float audio[4] = {0.5f, -0.5f, -0.25f, 0.25f};
    const float detector[4] = {0.0f, -0.001f, 0.0f, 0.001f};
    float expected_attack_seconds = 0.25f * 0.019f + 0.001f;
    float expected_release_seconds = 0.60f * 0.19f + 0.01f;
    float expected_coefficient =
        expf(-2.1972f / (expected_attack_seconds * 44100.0f));

    if (!gp100_noise_gate_reset(
            &gate, GP100_NOISE_GATE_2, parameters) ||
        !close_enough(gate.attack_seconds, expected_attack_seconds,
                      0.0000001f) ||
        !close_enough(gate.release_seconds, expected_release_seconds,
                      0.0000001f) ||
        !close_enough(gate.attack_coefficient, expected_coefficient,
                      0.0000001f) ||
        !gp100_noise_gate_process(
            &gate, parameters, audio, detector, 2u, true)) {
        return 1;
    }
    if (!(audio[0] > 0.0f && audio[0] < 0.5f) ||
        audio[1] != -audio[0] ||
        !(audio[2] < 0.0f) ||
        audio[3] != -audio[2]) {
        return 2;
    }

    parameters[1] = 99.0f;
    if (!gp100_noise_gate_process(
            &gate, parameters, audio, detector, 1u, true) ||
        !close_enough(gate.attack_seconds, 0.01981f, 0.0000001f)) {
        return 3;
    }
    return 0;
}

static int test_dual_mono_stays_dual_mono(void)
{
    gp100_noise_gate_t gate;
    const float parameters[3] = {30.0f, 10.0f, 10.0f};
    float audio[64];
    size_t sample;

    if (!gp100_noise_gate_reset(&gate, GP100_NOISE_GATE_2, parameters)) {
        return 1;
    }
    for (sample = 0u; sample < 64u; sample += 2u) {
        audio[sample] = audio[sample + 1u] =
            (sample & 8u) != 0u ? 0.3f : -0.00001f * (float)sample;
    }
    if (!gp100_noise_gate_process(
            &gate, parameters, audio, audio, 32u, true)) {
        return 2;
    }
    for (sample = 0u; sample < 64u; sample += 2u) {
        if (memcmp(&audio[sample], &audio[sample + 1u], sizeof(float)) != 0) {
            return 3;
        }
    }
    return 0;
}

static int test_bypass_and_validation(void)
{
    gp100_noise_gate_t gate;
    const float valid[3] = {20.0f, 25.0f, 60.0f};
    const float invalid[3] = {20.0f, 100.0f, 60.0f};
    float audio[2] = {0.25f, -0.5f};
    const float detector[2] = {0.0f, 1.0f};

    if (!gp100_noise_gate_reset(
            &gate, GP100_NOISE_GATE_2, valid) ||
        !gp100_noise_gate_process(
            &gate, valid, audio, detector, 1u, false) ||
        audio[0] != 0.25f || audio[1] != -0.5f || gate.gain != 0.0f ||
        gp100_noise_gate_process(
            &gate, invalid, audio, detector, 1u, true) ||
        gp100_noise_gate_reset(NULL, GP100_NOISE_GATE_1, valid) ||
        gp100_noise_gate_reset(
            &gate, (gp100_noise_gate_type_t)2, valid) ||
        gp100_noise_gate_process(
            &gate, valid, NULL, detector, 1u, true)) {
        return 1;
    }
    return 0;
}

int main(void)
{
    int result = test_gate1_opens_at_once();

    if (result != 0) {
        fprintf(stderr, "Gate 1 test failed: %d\n", result);
        return 10 + result;
    }
    result = test_gate2_parameter_mapping_and_live_update();
    if (result != 0) {
        fprintf(stderr, "Gate 2 test failed: %d\n", result);
        return 20 + result;
    }
    result = test_bypass_and_validation();
    if (result != 0) {
        fprintf(stderr, "validation test failed: %d\n", result);
        return 30 + result;
    }
    result = test_dual_mono_stays_dual_mono();
    if (result != 0) {
        fprintf(stderr, "dual-mono test failed: %d\n", result);
        return 40 + result;
    }
    result = test_a_dying_note_closes_it_once();
    if (result != 0) {
        fprintf(stderr, "flutter test failed: %d\n", result);
        return 50 + result;
    }
    result = test_a_muted_string_is_cut_off_and_a_fading_one_is_not();
    if (result != 0) {
        fprintf(stderr, "closing test failed: %d\n", result);
        return 60 + result;
    }
    result = test_hum_does_not_open_it();
    if (result != 0) {
        fprintf(stderr, "hum test failed: %d\n", result);
        return 70 + result;
    }
    return 0;
}
