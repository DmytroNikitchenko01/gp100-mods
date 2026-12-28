#include "red_haze.h"

#include "audio/dsp/oversample_block.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct haze_coefficients { float b0, b1, b2, a1, a2; }
    haze_coefficients_t;

static float control_curve(uint8_t raw)
{
    unsigned index = (unsigned)((float)raw * 2.55f);
    if (index <= 2u) return 0.0f;
    if (index >= 253u) return 1.0f;
    return floorf(((float)(index - 2u) / 251.0f) * 10000.0f) * 0.0001f;
}

/* Fuzz 0 and 1 were silent; the pedal still passes the guitar there. */
static float fuzz_curve(uint8_t raw)
{
    return fmaxf(control_curve(raw), 0.008f);
}

static float glide(float current, float target)
{
    if (current < target) return fminf(current + 0.005f, target);
    if (current > target) return fmaxf(current - 0.005f, target);
    return target;
}

static float filter(gp100_red_haze_filter_t *state,
                    haze_coefficients_t c, float input)
{
    float output = input * c.b0 + state->x1 * c.b1 + state->x2 * c.b2 -
                   state->y1 * c.a1 - state->y2 * c.a2;
    state->x2 = state->x1; state->x1 = input;
    state->y2 = state->y1; state->y1 = output;
    return output;
}

/* The two averages over 45 us that follow the clipper are part of the factory's tone (-2.6 dB at 5 kHz). It ran them and the
 * clipper at 88.2 kHz; at 176.4 with the exact mean the high notes lose their hash. */
static float moving_average(float history[8], unsigned position, float input)
{
    history[position] = input;
    return (((history[0] + history[1]) + (history[2] + history[3])) +
            ((history[4] + history[5]) + (history[6] + history[7]))) * 0.125f;
}

static void fuzzy_stage(gp100_red_haze_t *effect, float *audio, size_t frames)
{
    float points[GP100_OVERSAMPLE_CHUNK * 4u + 1u], samples[GP100_OVERSAMPLE_CHUNK * 4u];
    size_t start, i;
    for (start = 0u; start < frames; start += GP100_OVERSAMPLE_CHUNK) {
        const size_t count = frames - start < GP100_OVERSAMPLE_CHUNK ? frames - start : GP100_OVERSAMPLE_CHUNK;
        gp100_upsample_four_block(&effect->upsampler, &audio[start * 2u], count, points);
        for (i = 0u; i < count; ++i) gp100_hard_clip_four(&points[i * 4u], 1.0f, &samples[i * 4u]);
        for (i = 0u; i < count * 4u; ++i) {
            const unsigned position = effect->average_position;
            const float first = moving_average(effect->average_history[0], position, samples[i]);
            samples[i] = moving_average(effect->average_history[1], position, first);
            effect->average_position = (position + 1u) & 7u;
        }
        gp100_decimate_four_block(&effect->oversample_history, samples, &audio[start * 2u], count);
    }
}

bool gp100_red_haze_reset(gp100_red_haze_t *effect,
                               uint8_t gain, uint8_t volume)
{
    if (effect == NULL || gain > 99u || volume > 99u) return false;
    memset(effect, 0, sizeof(*effect));
    effect->gain = effect->gain_target = fuzz_curve(gain);
    effect->volume = effect->volume_target = control_curve(volume);
    effect->configured = true;
    return true;
}

bool gp100_red_haze_process(gp100_red_haze_t *effect,
                                 uint8_t gain, uint8_t volume, float *audio,
                                 size_t frames, bool enabled)
{
    static const haze_coefficients_t input_c = {
        0.033203125f, 0.033203125f, 0.0f, -0.93359375f, 0.0f};
    static const haze_coefficients_t preclip_c = {
        0.44921875f, 0.899414063f, 0.44921875f,
        0.568359375f, 0.229492188f};
    static const haze_coefficients_t output_c = {
        0.076416016f, -0.076416016f, 0.0f, -0.997314453f, 0.0f};
    size_t n;
    if (effect == NULL || !effect->configured || gain > 99u || volume > 99u ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u) return false;
    effect->gain_target = fuzz_curve(gain);
    effect->volume_target = control_curve(volume);
    effect->gain = glide(effect->gain, effect->gain_target);
    const float volume_before = effect->volume;
    effect->volume = glide(effect->volume, effect->volume_target);
    if (!enabled) return true;
    gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, effect->volume, frames);
    for (n = 0u; n < frames; ++n) {
        float output;
        output = filter(&effect->input_filter, input_c, audio[n * 2u] * 400.0f);
        audio[n * 2u] = filter(&effect->preclip_filter, preclip_c,
                               output * effect->gain);
    }
    fuzzy_stage(effect, audio, frames);
    for (n = 0u; n < frames; ++n) {
        float output = audio[n * 2u];
        output = filter(&effect->output_filter, output_c, output);
        output *= gp100_gain_ramp_next(&volume_ramp) * 4.0f;
        audio[n * 2u] = output;
        audio[n * 2u + 1u] = output;
    }
    return true;
}
