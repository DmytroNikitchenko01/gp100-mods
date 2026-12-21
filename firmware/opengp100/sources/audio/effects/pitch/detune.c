#include "detune.h"

#include "audio/dsp/pitch_window_internal.h"

#include <math.h>
#include <stdint.h>
#include <string.h>

static bool parameters_valid(int8_t cents, uint8_t wet, uint8_t dry)
{
    return cents >= -50 && cents <= 50 && wet <= 99u && dry <= 99u;
}

static float delayed_sample(const gp100_detune_t *detune,
                            size_t channel,
                            size_t newer,
                            size_t older,
                            float fraction)
{
    return ((256.0f - fraction) * detune->delay[newer][channel] +
            detune->delay[older][channel] * fraction) / 256.0f;
}

static uint32_t advance_phase(uint32_t phase, float rate)
{
    int32_t next = (int32_t)((float)(int32_t)phase + rate * 256.0f);

    if (next < 0) {
        next += (int32_t)GP100_PITCH_PHASE_LIMIT;
    } else if (next > (int32_t)GP100_PITCH_PHASE_LIMIT) {
        next -= (int32_t)GP100_PITCH_PHASE_LIMIT;
    }
    return (uint32_t)next;
}

static float output_filter(gp100_detune_t *detune, size_t channel, float sum)
{
    float filter_input = sum * 1.5f * 3.0517578e-05f;
    float output = filter_input * 0x1.11cf44p-1f +
                   detune->previous_filter_input[channel] * 0x1.11cf44p-1f -
                   detune->previous_filter_output[channel] * 0x1.1cf444p-4f;

    detune->previous_filter_input[channel] = filter_input;
    detune->previous_filter_output[channel] = output;
    return output;
}

static void process_shifted(gp100_detune_t *detune,
                            float input_left,
                            float input_right,
                            float rate,
                            float *shifted_left,
                            float *shifted_right)
{
    float sum_left = 0.0f;
    float sum_right = 0.0f;
    size_t head;

    detune->delay[detune->write_index][0] = input_left;
    detune->delay[detune->write_index][1] = input_right;
    detune->write_index = (detune->write_index + 1u) %
                          GP100_DETUNE_DELAY_SAMPLES;
    for (head = 0u; head < 2u; ++head) {
        uint32_t phase = advance_phase(detune->phase[head], rate);
        size_t delay = phase >> 8;
        size_t newer = detune->write_index >= delay
            ? detune->write_index - delay
            : detune->write_index + GP100_DETUNE_DELAY_SAMPLES - delay;
        size_t older = newer == 0u ? GP100_DETUNE_DELAY_SAMPLES - 1u
                                   : newer - 1u;
        float fraction = (float)(phase & 0xffu);
        float window = gp100_pitch_window_value(detune->window, phase);

        detune->phase[head] = phase;
        sum_left += delayed_sample(detune, 0u, newer, older, fraction) *
                    window;
        sum_right += delayed_sample(detune, 1u, newer, older, fraction) *
                     window;
    }
    *shifted_left = output_filter(detune, 0u, sum_left);
    *shifted_right = output_filter(detune, 1u, sum_right);
}

static float move_toward(float current, float target)
{
    if (current < target) {
        current += 0.005f;
        return current > target ? target : current;
    }
    if (current > target) {
        current -= 0.005f;
        return current < target ? target : current;
    }
    return current;
}

bool gp100_detune_reset(gp100_detune_t *detune,
                             int8_t cents,
                             uint8_t wet,
                             uint8_t dry)
{
    if (detune == NULL || !parameters_valid(cents, wet, dry)) {
        return false;
    }
    memset(detune, 0, sizeof(*detune));
    detune->cents = cents;
    detune->target_wet = (float)wet * 0.01f;
    detune->current_wet = detune->target_wet;
    detune->target_dry = (float)dry * 0.01f;
    detune->current_dry = detune->target_dry;
    detune->phase[1] = GP100_PITCH_PHASE_LIMIT / 2u;
    gp100_pitch_build_window(detune->window);
    detune->configured = true;
    return true;
}

bool gp100_detune_process(gp100_detune_t *detune,
                               int8_t cents,
                               uint8_t wet,
                               uint8_t dry,
                               float *restrict interleaved_stereo,
                               size_t frame_count,
                               bool enabled)
{
    float rate;
    size_t frame;

    if (detune == NULL || !detune->configured ||
        !parameters_valid(cents, wet, dry) ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    detune->cents = cents;
    detune->target_wet = (float)wet * 0.01f;
    detune->target_dry = (float)dry * 0.01f;
    detune->current_wet = move_toward(detune->current_wet,
                                      detune->target_wet);
    detune->current_dry = move_toward(detune->current_dry,
                                      detune->target_dry);
    rate = 1.0f - powf(2.0f, (float)cents / 1200.0f);

    for (frame = 0u; frame < frame_count; ++frame) {
        float input_left;
        float input_right;
        float shifted_left;
        float shifted_right;

        if (!enabled) {
            continue;
        }
        input_left = interleaved_stereo[frame * 2u];
        input_right = interleaved_stereo[frame * 2u + 1u];
        process_shifted(detune, input_left, input_right, rate,
                        &shifted_left, &shifted_right);
        interleaved_stereo[frame * 2u] =
            shifted_left * detune->current_wet * 0.7f +
            input_left * detune->current_dry;
        interleaved_stereo[frame * 2u + 1u] =
            shifted_right * detune->current_wet * 0.7f +
            input_right * detune->current_dry;
    }
    return true;
}
