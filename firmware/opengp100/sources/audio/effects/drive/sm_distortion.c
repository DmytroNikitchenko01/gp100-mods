#include "sm_distortion.h"

#include "audio/dsp/oversample_block.h"

#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct sm_coefficients { float b0, b1, b2, a0, a1, a2; }
    sm_coefficients_t;

static float filter(gp100_sm_distortion_filter_t *state,
                    sm_coefficients_t c, float input)
{
    float output = (input * c.b0 + state->x1 * c.b1 +
                    state->x2 * c.b2 - state->y1 * c.a1 -
                    state->y2 * c.a2) / c.a0;
    state->x2 = state->x1; state->x1 = input;
    state->y2 = state->y1; state->y1 = output;
    return output;
}

static float final_shape(float input)
{
    float magnitude = fabsf(input);
    float shaped;
    if (magnitude < 0.5753f)
        shaped = magnitude * 0.987f;
    else if (magnitude <= 1.5385f)
        shaped = magnitude * 1.9707f - 0.1377f -
                 magnitude * magnitude * 1.5287f +
                 magnitude * magnitude * magnitude * 0.4062f;
    else
        shaped = magnitude * 0.0323f + 0.7051f;
    return copysignf(shaped, input);
}

/* Two hard clippers, 4.25 and 2.5, and a soft one. */
static __attribute__((noinline, noclone)) void clip_stage(gp100_sm_distortion_t *effect, unsigned stage, float *audio, size_t frames)
{
    float points[GP100_OVERSAMPLE_CHUNK * 4u + 1u], samples[GP100_OVERSAMPLE_CHUNK * 4u];
    size_t start, i;
    for (start = 0u; start < frames; start += GP100_OVERSAMPLE_CHUNK) {
        const size_t count = frames - start < GP100_OVERSAMPLE_CHUNK ? frames - start : GP100_OVERSAMPLE_CHUNK;
        gp100_upsample_four_block(&effect->upsampler[stage], &audio[start * 2u], count, points);
        if (stage == 2u) {
            for (i = 0u; i < count * 4u; ++i) samples[i] = final_shape(points[i + 1u]);
        } else {
            const float limit = stage == 0u ? 4.25f : 2.5f;
            for (i = 0u; i < count; ++i) gp100_hard_clip_four(&points[i * 4u], limit, &samples[i * 4u]);
        }
        gp100_decimate_four_rising_block(&effect->oversample_history[stage], samples, &audio[start * 2u], count);
    }
}

static float glide(float current, float target)
{
    if (current < target) return fminf(current + 0.005f, target);
    if (current > target) return fmaxf(current - 0.005f, target);
    return target;
}

bool gp100_sm_distortion_reset(gp100_sm_distortion_t *effect,
                                    uint8_t gain, uint8_t tone,
                                    uint8_t volume)
{
    if (effect == NULL || gain > 99u || tone > 99u || volume > 99u)
        return false;
    memset(effect, 0, sizeof(*effect));
    effect->volume = effect->volume_target = (float)volume * 0.01f;
    effect->gain = (float)gain * 0.01f;
    effect->tone = (float)tone * 0.0075f;
    effect->configured = true;
    return true;
}

static sm_coefficients_t gain_coefficients(float gain_value)
{
    const float gain2 = gain_value * gain_value;
    return (sm_coefficients_t){
        (gain2 - gain_value * 1.0472412f - 1.1873484f) * 1.5f,
        (-2.0f * gain2 + gain_value * 2.094f - 0.0005470096f) * 1.5f,
        (gain2 - gain_value * 1.0467588f + 1.1868013f) * 1.5f,
        gain2 + gain_value * 0.08654562f - 1.1873484f,
        -2.0f * gain2 + gain_value * 2.094f - 0.0005470096f,
        gain2 - gain_value * 2.1805456f + 1.1868013f};
}

static sm_coefficients_t tone_coefficients(float tone_value)
{
    return (sm_coefficients_t){
        tone_value * 0.63326144f + 0.019930938f,
        0.0021589438f - tone_value * 1.276623f,
        tone_value * 0.6401393f - 0.017771995f,
        1.0f, -1.8250604f, 0.8304738f};
}

bool gp100_sm_distortion_process(gp100_sm_distortion_t *effect,
                                      uint8_t gain, uint8_t tone,
                                      uint8_t volume, float *audio,
                                      size_t frames, bool enabled)
{
    static const sm_coefficients_t input_c = {
        -58.4243011f, 58.4243011f, 0.0f,
        1.0f, -0.906000018f, 0.0f};
    static const sm_coefficients_t post_first_c = {
        0.998300016f, -0.998300016f, 0.0f,
        1.0f, -0.996699989f, 0.0f};
    static const sm_coefficients_t post_second_c = {
        0.282200009f, 0.037400000f, -0.244900003f,
        1.0f, -0.972999990f, 0.071800001f};
    float gain_target, tone_value;
    sm_coefficients_t gain_c, tone_c;
    size_t n, start, end;
    if (effect == NULL || !effect->configured || gain > 99u || tone > 99u ||
        volume > 99u || (frames != 0u && audio == NULL) ||
        frames > SIZE_MAX / 2u) return false;
    gain_target = (float)gain * 0.01f;
    tone_value = (float)tone * 0.0075f;
    gain_c = gain_coefficients(effect->gain);
    tone_c = tone_coefficients(effect->tone);
    effect->volume_target = (float)volume * 0.01f;
    const float volume_before = effect->volume;
    effect->volume = glide(effect->volume, effect->volume_target);
    if (!enabled) {
        /* Off: the knobs sit at their targets, so switching on does not glide them in. */
        effect->gain = gain_target;
        effect->tone = tone_value;
        return true;
    }
    gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, effect->volume, frames);
    for (start = 0u; start < frames; start = end) {
        if (effect->gain != gain_target) {
            effect->gain = gp100_knob_follow(effect->gain, gain_target);
            gain_c = gain_coefficients(effect->gain);
        }
        if (effect->tone != tone_value) {
            effect->tone = gp100_knob_follow(effect->tone, tone_value);
            tone_c = tone_coefficients(effect->tone);
        }
        end = gp100_knob_run_end(start, frames, effect->gain != gain_target || effect->tone != tone_value);
        for (n = start; n < end; ++n) {
            audio[n * 2u] = filter(&effect->input_filter, input_c, audio[n * 2u]);
        }
        clip_stage(effect, 0u, &audio[start * 2u], end - start);
        for (n = start; n < end; ++n) {
            float output = audio[n * 2u];
            output = filter(&effect->post_first_clip_filter, post_first_c, output);
            output = filter(&effect->gain_filter, gain_c, output);
            audio[n * 2u] = output;
        }
        clip_stage(effect, 1u, &audio[start * 2u], end - start);
        for (n = start; n < end; ++n)
            audio[n * 2u] = filter(&effect->post_second_clip_filter, post_second_c, audio[n * 2u]);
        clip_stage(effect, 2u, &audio[start * 2u], end - start);
        for (n = start; n < end; ++n) {
            float output = audio[n * 2u];
            output = filter(&effect->tone_filter, tone_c, output);
            output *= gp100_gain_ramp_next(&volume_ramp) * 1.5f;
            audio[n * 2u] = output;
            audio[n * 2u + 1u] = output;
        }
    }
    return true;
}
