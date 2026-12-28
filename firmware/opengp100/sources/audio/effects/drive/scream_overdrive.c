#include "scream_overdrive.h"

#include "audio/dsp/oversample_block.h"

#include "audio/dsp/knob_follow_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct scream_coefficients {
    float b0, b1, b2, a0, a1, a2;
} scream_coefficients_t;

static const scream_coefficients_t air_coefficients = {
    1.11969995f, -1.07459998f, 0.300300002f, 1.0f,
    -1.07459998f, 0.4199f
};

static const scream_coefficients_t post_coefficients[2] = {
    {0.541398287f, 0.226820305f, 0.0463384986f, 1.0f,
     0.808575511f, 0.388842314f},
    {3.63473392f, 1.87498105f, 0.212439194f, 1.0f,
     0.964523911f, 0.1237716f}
};

static bool parameters_valid(uint8_t gain, uint8_t tone, uint8_t volume)
{
    return gain <= 99u && tone <= 99u && volume <= 99u;
}

static float gain_curve(uint8_t raw)
{
    unsigned index = (unsigned)((float)raw * 2.55f);
    float active;

    if (index <= 2u) return 0.0f;
    if (index >= 253u) return 1.0f;
    active = (float)(index - 2u) / 251.0f;
    return floorf(powf(active, 2.5f) * 10000.0f + 0.5f) * 0.0001f;
}

/* Tone: the pedal's pot has an S taper. With a linear one the knob does next to nothing from 25 to 75 (0.8 dB at 3 kHz)
 * and everything in the last tenth. The middle keeps its sound, the ends spread out: 0..0.99 as before. */
static float tone_taper(uint8_t raw)
{
    const float turn = (float)raw * (2.0f / 99.0f) - 1.0f;
    const float left = 1.0f - fabsf(turn);
    return 0.495f + copysignf(0.495f * (1.0f - left * left), turn);
}

/* a0 divided out where the coefficients are made: two divisions a sample less. */
static scream_coefficients_t normalized(scream_coefficients_t c)
{
    const float scale = 1.0f / c.a0;
    return (scream_coefficients_t){c.b0 * scale, c.b1 * scale, c.b2 * scale, 1.0f, c.a1 * scale, c.a2 * scale};
}

static float filter_sample(gp100_scream_filter_t *state,
                           scream_coefficients_t c,
                           float input)
{
    float output = input * c.b0 + state->x1 * c.b1 + state->x2 * c.b2 -
                    state->y1 * c.a1 - state->y2 * c.a2;
    state->x2 = state->x1;
    state->x1 = input;
    state->y2 = state->y1;
    state->y1 = output;
    return output;
}

static scream_coefficients_t gain_coefficients(float gain, float fat)
{
    scream_coefficients_t c;
    if (fat > 0.0f && fat < 1.0f) {
        /* the switch on its way */
        const scream_coefficients_t lean = gain_coefficients(gain, 0.0f), full = gain_coefficients(gain, 1.0f);
        c.b0 = lean.b0 + fat * (full.b0 - lean.b0);
        c.b1 = lean.b1 + fat * (full.b1 - lean.b1);
        c.b2 = lean.b2 + fat * (full.b2 - lean.b2);
        c.a1 = lean.a1 + fat * (full.a1 - lean.a1);
        c.a2 = lean.a2 + fat * (full.a2 - lean.a2);
    } else if (fat <= 0.0f) {
        c.b0 = gain * 45.99104f + 5.135709f;
        c.b1 = gain * -1.90236f - 0.1506277f;
        c.b2 = gain * -44.08868f - 4.898255f;
        c.a1 = c.b1;
        c.a2 = gain * 0.9023599f - 0.3091686f;
    } else {
        c.b0 = gain * 47.18609f + 5.257604f;
        c.b1 = gain * -1.95289f - 0.1782487f;
        c.b2 = gain * -45.2332f - 5.037463f;
        c.a1 = c.b1;
        c.a2 = gain * 0.9528902f - 0.3264814f;
    }
    c.a0 = gain + 0.5466223f;
    return c;
}

static scream_coefficients_t tone_coefficients(float tone)
{
    float tone2 = tone * tone;
    scream_coefficients_t c;
    c.b0 = tone2 * 0.04877097f - tone * 0.05120952f - 0.0006621532f;
    c.b1 = -0.0002513449f;
    c.b2 = tone2 * -0.04877097f + tone * 0.05120952f + 0.0004108082f;
    c.a0 = tone2 - tone * 0.9975615f - 0.01601534f;
    c.a1 = tone2 * -1.892704f + tone * 1.892704f + 0.02054326f;
    c.a2 = tone2 * 0.8927039f - tone * 0.8951424f - 0.005080885f;
    return c;
}

static scream_coefficients_t final_low_pass(void)
{
    float omega = 6.2831855f * 13000.0f / 44100.0f;
    float sine = sinf(omega);
    float cosine = cosf(omega);
    return (scream_coefficients_t){
        (1.0f - cosine) * 0.5f, 1.0f - cosine,
        (1.0f - cosine) * 0.5f, sine / 1.414f + 1.0f,
        -2.0f * cosine, 1.0f - sine / 1.414f
    };
}

bool gp100_scream_overdrive_reset(gp100_scream_overdrive_t *effect,
                                       uint8_t gain, uint8_t tone,
                                       uint8_t volume, bool fat, bool air)
{
    if (effect == NULL || !parameters_valid(gain, tone, volume)) return false;
    memset(effect, 0, sizeof(*effect));
    effect->gain = gain_curve(gain);
    effect->tone = tone_taper(tone);
    effect->volume = (float)volume * 0.01f;
    effect->volume_target = effect->volume;
    effect->fat = fat;
    effect->air = air;
    effect->fat_share = fat ? 1.0f : 0.0f;
    effect->air_share = air ? 1.0f : 0.0f;
    effect->configured = true;
    return true;
}

bool gp100_scream_overdrive_process(
    gp100_scream_overdrive_t *effect, uint8_t gain, uint8_t tone,
    uint8_t volume, bool fat, bool air, float *audio, size_t frames,
    bool enabled)
{
    scream_coefficients_t gain_filter;
    scream_coefficients_t tone_filter;
    scream_coefficients_t low_pass = normalized(final_low_pass());
    size_t frame, start, end;
    if (effect == NULL || !effect->configured ||
        !parameters_valid(gain, tone, volume) ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u) return false;
    const float gain_target = gain_curve(gain);
    const float tone_target = tone_taper(tone);
    effect->volume_target = (float)volume * 0.01f;
    effect->fat = fat;
    effect->air = air;
    const float volume_before = effect->volume;
    if (effect->volume < effect->volume_target) {
        effect->volume += 0.005f;
        if (effect->volume > effect->volume_target) effect->volume = effect->volume_target;
    } else if (effect->volume > effect->volume_target) {
        effect->volume -= 0.005f;
        if (effect->volume < effect->volume_target) effect->volume = effect->volume_target;
    }
    if (!enabled) {
        /* Off: the knobs sit at their targets, so switching on does not glide them in. */
        effect->gain = gain_target;
        effect->tone = tone_target;
        effect->fat_share = fat ? 1.0f : 0.0f;
        effect->air_share = air ? 1.0f : 0.0f;
        return true;
    }
    gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, effect->volume, frames);
    const float fat_target = fat ? 1.0f : 0.0f, air_target = air ? 1.0f : 0.0f;
    gain_filter = normalized(gain_coefficients(effect->gain, effect->fat_share));
    tone_filter = normalized(tone_coefficients(effect->tone));
    for (start = 0u; start < frames; start = end) {
        if (effect->gain != gain_target || effect->fat_share != fat_target) {
            effect->gain = gp100_knob_follow(effect->gain, gain_target);
            effect->fat_share = gp100_knob_follow(effect->fat_share, fat_target);
            gain_filter = normalized(gain_coefficients(effect->gain, effect->fat_share));
        }
        if (effect->tone != tone_target) {
            effect->tone = gp100_knob_follow(effect->tone, tone_target);
            tone_filter = normalized(tone_coefficients(effect->tone));
        }
        end = gp100_knob_run_end(start, frames, effect->gain != gain_target || effect->tone != tone_target ||
                                 effect->fat_share != fat_target);
        const gp100_diode_clip_t clip = {
            effect->gain * 0.5f + 2.5f, 0.42f - effect->gain * 0.13f,
            effect->gain * 0.5f + 2.5f, 0.42f - effect->gain * 0.13f,
            0.988f, 0.5f * 0.012000024f};
        for (frame = start; frame < end; ++frame) {
            const float input = audio[frame * 2u];
            audio[frame * 2u] = filter_sample(&effect->gain_filter, gain_filter, input);
            audio[frame * 2u + 1u] = input;
        }
        gp100_diode_clip_block(&effect->upsampler, &effect->oversample_history, &clip, &audio[start * 2u], end - start);
        for (frame = start; frame < end; ++frame) {
            float output = audio[frame * 2u] +
                           gp100_dry_delay(&effect->dry_delay, audio[frame * 2u + 1u], GP100_CLIP_PATH_DELAY) * 0.5f;
            output = filter_sample(&effect->tone_filter, tone_filter, output);
            if (effect->air_share != air_target) {
                if (effect->air_share == 0.0f) {
                    /* as if it had passed this value on all along (its gain at 0 Hz is 1) */
                    effect->air_filter = (gp100_scream_filter_t){output, output, output, output};
                }
                effect->air_share = gp100_switch_follow(effect->air_share, air);
                const float airy = filter_sample(&effect->air_filter, air_coefficients, output);
                output += effect->air_share * (airy - output);
            } else if (air) {
                output = filter_sample(&effect->air_filter, air_coefficients, output);
            }
            output *= 1.65f * gp100_gain_ramp_next(&volume_ramp);
            output = filter_sample(&effect->post_filter[0], post_coefficients[0], output);
            output = filter_sample(&effect->post_filter[1], post_coefficients[1], output);
            output = filter_sample(&effect->post_filter[2], low_pass, output);
            audio[frame * 2u] = output;
            audio[frame * 2u + 1u] = output;
        }
    }
    return true;
}
