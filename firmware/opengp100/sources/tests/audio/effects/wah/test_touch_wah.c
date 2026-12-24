#include "audio/effects/wah/touch_wah.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int close_enough(float actual, float expected, float tolerance)
{
    return fabsf(actual - expected) <= tolerance;
}

static int test_mode_impulses(void)
{
    static const float expected_output[2] = {
        0.5114226341f, 0.5045787096f
    };
    static const float expected_cutoff[2] = {
        250.0f, 100.0f                  /* the smoothed envelope has not moved yet */
    };
    uint8_t mode;

    for (mode = 0u; mode < 2u; ++mode) {
        gp100_touch_wah_t wah;
        float audio[2] = {1.5f, 0.5f};     /* both sides count: their mean is 1 */

        if (!gp100_touch_wah_reset(
                &wah, 50u, 50u, 50u, 50u, mode) ||
            !gp100_touch_wah_process(
                &wah, 50u, 50u, 50u, 50u, mode, audio, 1u, true) ||
            !close_enough(audio[0], expected_output[mode], 0.000002f) ||
            audio[0] != audio[1] ||
            !close_enough(wah.envelope, 0.00022675737f, 0.00000001f) ||
            !close_enough(wah.envelope_position, 0.0f, 0.00000001f) ||
            !close_enough(wah.cutoff_hz,
                          expected_cutoff[mode], 0.0002f)) {
            return 1 + mode;
        }
    }
    return 0;
}

static int test_bypass_and_parameter_update(void)
{
    gp100_touch_wah_t wah;
    gp100_biquad_channel_state_t saved_state;
    float audio[2] = {0.25f, -0.5f};

    if (!gp100_touch_wah_reset(&wah, 0u, 0u, 0u, 0u, 0u)) {
        return 1;
    }
    saved_state = wah.filter_state;
    if (!gp100_touch_wah_process(
            &wah, 99u, 99u, 99u, 99u, 3u, audio, 1u, false) ||
        audio[0] != 0.25f || audio[1] != -0.5f ||
        !close_enough(wah.sense, 0.99f, 0.0000001f) ||
        !close_enough(wah.range, 0.99f, 0.0000001f) ||
        !close_enough(wah.resonance, 0.99f, 0.0000001f) ||
        !close_enough(wah.mix, 0.99f, 0.0000001f) ||
        wah.mode != 3u || wah.envelope != 0.0f ||
        memcmp(&wah.filter_state, &saved_state, sizeof(saved_state)) != 0) {
        return 2;
    }
    return 0;
}

static int test_validation(void)
{
    gp100_touch_wah_t wah;
    float audio[2] = {0.0f, 0.0f};

    if (gp100_touch_wah_reset(NULL, 0u, 0u, 0u, 0u, 0u) ||
        gp100_touch_wah_reset(&wah, 100u, 0u, 0u, 0u, 0u) ||
        gp100_touch_wah_reset(&wah, 0u, 0u, 0u, 0u, 4u) ||
        !gp100_touch_wah_reset(&wah, 0u, 0u, 0u, 0u, 0u) ||
        gp100_touch_wah_process(
            &wah, 0u, 0u, 0u, 100u, 0u, audio, 1u, true) ||
        gp100_touch_wah_process(
            &wah, 0u, 0u, 0u, 0u, 0u, NULL, 1u, true)) {
        return 1;
    }
    return 0;
}

/* A held low string must not shake the filter at twice its pitch: false tones of a pure 82 Hz tone (the wet sound alone).
 * -30 dB before the envelope was smoothed. */
static float steady[2u * 88200u];

static int test_low_string_is_clean(void)
{
    static const float levels[3] = {0.0080f, 0.0142f, 0.0200f};
    size_t level;

    for (level = 0u; level < 3u; ++level) {
        const double omega = 2.0 * 3.14159265358979 * 82.0 / 44100.0;
        gp100_touch_wah_t wah;
        double in_phase = 0.0;
        double quadrature = 0.0;
        double all = 0.0;
        double note;
        size_t frame;

        for (frame = 0u; frame < 88200u; ++frame) {
            steady[2u * frame] = steady[2u * frame + 1u] = levels[level] * (float)sin(omega * (double)frame);
        }
        if (!gp100_touch_wah_reset(&wah, 50u, 50u, 50u, 99u, 0u) ||
            !gp100_touch_wah_process(&wah, 50u, 50u, 50u, 99u, 0u, steady, 88200u, true)) {
            return 1;
        }
        for (frame = 44100u; frame < 88200u; ++frame) {
            const double y = (double)steady[2u * frame];

            in_phase += y * sin(omega * (double)frame);
            quadrature += y * cos(omega * (double)frame);
            all += y * y;
        }
        note = 2.0 * (in_phase * in_phase + quadrature * quadrature) / 44100.0;
        if (10.0 * log10((all - note) / note) > -50.0) {
            fprintf(stderr, "T-Wah at %g: false tones %.1f dB\n", (double)levels[level],
                    10.0 * log10((all - note) / note));
            return 2;
        }
    }
    return 0;
}

/* Mix turned from 0 to 99 in one go glides there. */
static int test_mix_glides(void)
{
    gp100_touch_wah_t wah;
    float audio[2] = {0.5f, 0.5f};

    if (!gp100_touch_wah_reset(&wah, 50u, 50u, 50u, 0u, 0u) ||
        !gp100_touch_wah_process(&wah, 50u, 50u, 50u, 99u, 0u, audio, 1u, true) ||
        wah.mix > 0.01f || audio[0] < 0.49f) {
        return 1;
    }
    return 0;
}

int main(void)
{
    int result = test_mode_impulses();

    if (result != 0) {
        fprintf(stderr, "T-Wah mode test failed: %d\n", result);
        return 10 + result;
    }
    result = test_bypass_and_parameter_update();
    if (result != 0) {
        fprintf(stderr, "T-Wah bypass test failed: %d\n", result);
        return 20 + result;
    }
    result = test_validation();
    if (result != 0) {
        fprintf(stderr, "T-Wah validation test failed: %d\n", result);
        return 30 + result;
    }
    result = test_low_string_is_clean();
    if (result != 0) {
        return 40 + result;
    }
    result = test_mix_glides();
    if (result != 0) {
        fprintf(stderr, "T-Wah Mix test failed: %d\n", result);
        return 50 + result;
    }
    return 0;
}
