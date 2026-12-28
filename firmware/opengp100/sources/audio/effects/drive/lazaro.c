#include "lazaro.h"

#include "audio/dsp/oversample_block.h"

#include "audio/dsp/decimation_internal.h"
#include "audio/dsp/knob_follow_internal.h"
#include "lazaro_nonlinearity.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct lazaro_coefficients { float b0, b1, b2, a1, a2; }
    lazaro_coefficients_t;

static const float reachable_gain[25] = {
    0.017680f, 0.017805f, 0.018191f, 0.018849f, 0.019793f,
    0.021038f, 0.022599f, 0.024491f, 0.026732f, 0.029339f,
    0.032329f, 0.035722f, 0.039538f, 0.043796f, 0.048519f,
    0.053727f, 0.059444f, 0.065692f, 0.072497f, 0.079882f,
    0.087874f, 0.096499f, 0.105784f, 0.115756f, 0.126446f
};

static const lazaro_coefficients_t input_coefficients = {
    -0.54369998f, 0.0f, 0.54369998f, -1.86689997f, 0.867200017f
};

static const lazaro_coefficients_t nonlinear_filter_coefficients = {
    -1.8678f, 0.0f, 1.8678f, -1.71469998f, 0.714900017f
};

static float filter(gp100_lazaro_filter_t *state,
                    lazaro_coefficients_t c, float input)
{
    float output = input * c.b0 + state->x1 * c.b1 + state->x2 * c.b2 -
                   state->y1 * c.a1 - state->y2 * c.a2;
    state->x2 = state->x1; state->x1 = input;
    state->y2 = state->y1; state->y1 = output;
    return output;
}

/* The factory's Tone and Sustain tables have 64 entries, but it indexed them with the knob's 0..99 instead of 0..255:
 * both knobs stopped at entry 24 of 63, a third of the pot. Tone never came near the scoop and the bright end, and full
 * Sustain was half of it. Up to the defaults (50 and 40) the knobs stay as they were; above them they reach the pot's end.
 * tone_coefficients at 62 is the tone network with the pot fully up (nodal analysis: within 1 dB from 1 to 10 kHz). */
static float tone_index(uint8_t tone)
{
    return tone <= 50u ? (float)tone * 0.25f : 12.5f + (float)(tone - 50u) * (49.5f / 49.0f);
}

static float sustain_gain(uint8_t gain)
{
    const float position = (float)gain * 0.25f;
    const unsigned index = gain >> 2;
    float value = reachable_gain[index];
    if (index < 24u) value += (reachable_gain[index + 1u] - value) * (position - (float)index);
    /* Above 40 another 12 dB on top of the table, 0.2 dB a step. */
    return gain <= 40u ? value : value * powf(4.0f, (float)(gain - 40u) / 59.0f);
}

static float blend_amount(uint8_t raw)
{
    float gain = (float)raw * 0.01f;
    float reciprocal = 1.0f / (gain * 10.0f + 1.0f);
    return 0.34377f - gain * 0.54302f + gain * gain * 0.186192f +
           reciprocal * 0.092401f + reciprocal * reciprocal * 0.56383f;
}

static __attribute__((noinline, noclone)) void clip_stage(gp100_lazaro_t *effect, unsigned stage, float blend, float *audio, size_t frames)
{
    float points[GP100_OVERSAMPLE_CHUNK * 4u + 1u], samples[GP100_OVERSAMPLE_CHUNK * 4u];
    size_t start, i;
    for (start = 0u; start < frames; start += GP100_OVERSAMPLE_CHUNK) {
        const size_t count = frames - start < GP100_OVERSAMPLE_CHUNK ? frames - start : GP100_OVERSAMPLE_CHUNK;
        gp100_upsample_four_block(&effect->upsampler[stage], &audio[start * 2u], count, points);
        for (i = 0u; i < count * 4u; ++i) samples[i] = lazaro_blended_nonlinearity(points[i + 1u], blend);
        gp100_decimate_four_block(&effect->oversample_history[stage], samples, &audio[start * 2u], count);
    }
}

static lazaro_coefficients_t tone_coefficients(float index)
{
    return (lazaro_coefficients_t){
        0.065738f + index * 0.012649f,
        -0.002852f - index * 0.025645f,
        -0.036173f + index * 0.012649f,
        -1.60498905f, 0.63677901f};
}

bool gp100_lazaro_reset(gp100_lazaro_t *effect,
                             uint8_t gain, uint8_t tone, uint8_t volume)
{
    if (effect == NULL || gain > 99u || tone > 99u || volume > 99u)
        return false;
    memset(effect, 0, sizeof(*effect));
    effect->volume = effect->volume_target = (float)volume * 0.01f;
    effect->drive = sustain_gain(gain);
    effect->blend = blend_amount(gain);
    effect->tone_index = tone_index(tone);
    effect->configured = true;
    return true;
}

bool gp100_lazaro_process(gp100_lazaro_t *effect,
                               uint8_t gain, uint8_t tone, uint8_t volume,
                               float *audio, size_t frames, bool enabled)
{
    float drive_target, blend_target, tone_target, blend;
    lazaro_coefficients_t tone_filter;
    lazaro_coefficients_t gain_filter;
    size_t n, start, end;
    if (effect == NULL || !effect->configured || gain > 99u || tone > 99u ||
        volume > 99u || (frames != 0u && audio == NULL) ||
        frames > SIZE_MAX / 2u) return false;
    drive_target = sustain_gain(gain);
    blend_target = blend_amount(gain);
    tone_target = tone_index(tone);
    tone_filter = tone_coefficients(effect->tone_index);
    gain_filter = (lazaro_coefficients_t){
        effect->drive, -effect->drive, 0.0f, -0.999777257f, 0.0f};
    effect->volume_target = (float)volume * 0.01f;
    const float volume_before = effect->volume;
    if (effect->volume < effect->volume_target)
        effect->volume = fminf(effect->volume + 0.005f, effect->volume_target);
    else if (effect->volume > effect->volume_target)
        effect->volume = fmaxf(effect->volume - 0.005f, effect->volume_target);
    if (!enabled) {
        /* Off: the knobs sit at their targets, so switching on does not glide them in. */
        effect->drive = drive_target;
        effect->blend = blend_target;
        effect->tone_index = tone_target;
        gp100_dc_blocker_rescale(&effect->dc_blocker, volume_before, effect->volume);
        return true;
    }
    gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, effect->volume, frames);
    blend = effect->blend;
    for (start = 0u; start < frames; start = end) {
        if (effect->drive != drive_target || effect->blend != blend_target) {
            effect->drive = gp100_knob_follow(effect->drive, drive_target);
            effect->blend = gp100_knob_follow(effect->blend, blend_target);
            gain_filter.b0 = effect->drive;
            gain_filter.b1 = -effect->drive;
            blend = effect->blend;
        }
        if (effect->tone_index != tone_target) {
            effect->tone_index = gp100_knob_follow(effect->tone_index, tone_target);
            tone_filter = tone_coefficients(effect->tone_index);
        }
        end = gp100_knob_run_end(start, frames, effect->drive != drive_target || effect->blend != blend_target ||
                                 effect->tone_index != tone_target);
        for (n = start; n < end; ++n) {
            float output;
            output = filter(&effect->input_filter, input_coefficients,
                            audio[n * 2u]);
            output = filter(&effect->gain_filter, gain_filter, output);
            output = filter(&effect->nonlinear_filter[0],
                            nonlinear_filter_coefficients, output);
            audio[n * 2u] = output;
        }
        clip_stage(effect, 0u, blend, &audio[start * 2u], end - start);
        for (n = start; n < end; ++n)
            audio[n * 2u] = filter(&effect->nonlinear_filter[1],
                                   nonlinear_filter_coefficients, audio[n * 2u]);
        clip_stage(effect, 1u, blend, &audio[start * 2u], end - start);
        for (n = start; n < end; ++n) {
            float output = audio[n * 2u];
            output = filter(&effect->tone_filter, tone_filter, output);
            output *= gp100_gain_ramp_next(&volume_ramp);
            /* The second clipper's DC (-19 dB re the note) reaches the output through the tone filter. */
            output = gp100_dc_block(&effect->dc_blocker, output);
            audio[n * 2u] = output;
            audio[n * 2u + 1u] = output;
        }
    }
    return true;
}
