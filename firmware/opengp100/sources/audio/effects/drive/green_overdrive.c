#include "green_overdrive.h"

#include "audio/dsp/knob_follow_internal.h"

#include <math.h>
#include <string.h>

typedef struct green_coefficients { float b0, b1, b2, a0, a1, a2; }
    green_coefficients_t;

static const float reconstruction_fir[40] = {
    -0.0011f, -0.0007f, 0.0001f, 0.0015f, 0.0032f,
    0.0048f, 0.0053f, 0.0034f, -0.0016f, -0.0092f,
    -0.0175f, -0.0233f, -0.0227f, -0.0123f, 0.0097f,
    0.0421f, 0.0807f, 0.1193f, 0.1504f, 0.1678f,
    0.1678f, 0.1504f, 0.1193f, 0.0807f, 0.0421f,
    0.0097f, -0.0123f, -0.0227f, -0.0233f, -0.0175f,
    -0.0092f, -0.0016f, 0.0034f, 0.0053f, 0.0048f,
    0.0032f, 0.0015f, 0.0001f, -0.0007f, -0.0011f
};

static const green_coefficients_t input_coefficients[2] = {
    {0.98456192f, -1.75520241f, 0.770987213f, 1.0f,
     -1.78091323f, 0.781808674f},
    {0.998867512f, -0.998867512f, 0.0f, 1.0f,
     -0.997735023f, 0.0f}
};

static const green_coefficients_t output_coefficients[2] = {
    {0.541398287f, 0.226820305f, 0.0463384986f, 1.0f,
     0.808575511f, 0.388842314f},
    {3.63473392f, 1.87498105f, 0.212439194f, 1.0f,
     0.964523911f, 0.1237716f}
};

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
static green_coefficients_t normalized(green_coefficients_t c)
{
    const float scale = 1.0f / c.a0;
    return (green_coefficients_t){c.b0 * scale, c.b1 * scale, c.b2 * scale, 1.0f, c.a1 * scale, c.a2 * scale};
}

static float filter(gp100_green_filter_t *state,
                    green_coefficients_t c, float input)
{
    float output = input * c.b0 + state->x1 * c.b1 + state->x2 * c.b2 -
                    state->y1 * c.a1 - state->y2 * c.a2;
    state->x2 = state->x1; state->x1 = input;
    state->y2 = state->y1; state->y1 = output;
    return output;
}

static green_coefficients_t gain_coefficients(float gain)
{
    return (green_coefficients_t){
        gain * 45.99104f + 5.135709f,
        gain * -1.90236f - 0.1506277f,
        gain * -44.08868f - 4.898255f,
        gain + 0.5466223f,
        gain * -1.90236f - 0.1506277f,
        gain * 0.9023599f - 0.3091686f
    };
}

static green_coefficients_t tone_coefficients(float tone)
{
    float tone2 = tone * tone;
    return (green_coefficients_t){
        tone2 * 0.04877097f - tone * 0.05120952f - 0.0006621532f,
        -0.0002513449f,
        tone2 * -0.04877097f + tone * 0.05120952f + 0.0004108082f,
        tone2 - tone * 0.9975615f - 0.01601534f,
        tone2 * -1.892704f + tone * 1.892704f + 0.02054326f,
        tone2 * 0.8927039f - tone * 0.8951424f - 0.005080885f
    };
}

static green_coefficients_t low_pass(void)
{
    float omega = 6.2831855f * 13000.0f / 44100.0f;
    float sine = sinf(omega), cosine = cosf(omega);
    return (green_coefficients_t){
        (1.0f - cosine) * 0.5f, 1.0f - cosine,
        (1.0f - cosine) * 0.5f, sine / 1.414f + 1.0f,
        -2.0f * cosine, 1.0f - sine / 1.414f
    };
}

static float clipped_sample(gp100_green_overdrive_t *effect, float input)
{
    float points[5], samples[4];
    float drive = effect->gain * 0.5f + 2.5f;
    float level = 0.42f - effect->gain * 0.13f;
    float output = 0.0f;
    size_t index;
    gp100_upsample_four(&effect->upsampler, input, points);
    gp100_exp_clip_four(&effect->upsampler, points, drive, level, drive, level, samples);
    for (index = 0u; index < 4u; ++index)
        samples[index] = samples[index] * 0.988f +
                         (points[index] + points[index + 1u]) * (0.5f * 0.012000024f);
    const float *window = gp100_fir40_push_four(&effect->oversample_history, samples);
    #pragma GCC unroll 40
    for (index = 0u; index < 40u; ++index)
        output += reconstruction_fir[index] * window[index];
    return output;
}

static bool valid(uint8_t gain, uint8_t tone, uint8_t volume)
{
    return gain <= 99u && tone <= 99u && volume <= 99u;
}

bool gp100_green_overdrive_reset(gp100_green_overdrive_t *effect,
                                      uint8_t gain, uint8_t tone,
                                      uint8_t volume)
{
    if (effect == NULL || !valid(gain, tone, volume)) return false;
    memset(effect, 0, sizeof(*effect));
    effect->gain = gain_curve(gain);
    effect->tone = tone_taper(tone);
    effect->volume = effect->volume_target = (float)volume * 0.01f;
    effect->configured = true;
    return true;
}

bool gp100_green_overdrive_process(
    gp100_green_overdrive_t *effect, uint8_t gain, uint8_t tone,
    uint8_t volume, float *audio, size_t frames, bool enabled)
{
    size_t frame, start;
    float gain_value;
    if (effect == NULL || !effect->configured || !valid(gain, tone, volume) ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u) return false;
    /* The GAIN curve is a powf of this block's knob value: once per block instead of every sample. */
    gain_value = gain_curve(gain);
    effect->volume_target = (float)volume * 0.01f;
    if (effect->volume < effect->volume_target)
        effect->volume = fminf(effect->volume + 0.005f, effect->volume_target);
    else if (effect->volume > effect->volume_target)
        effect->volume = fmaxf(effect->volume - 0.005f, effect->volume_target);
    const float tone_target = tone_taper(tone);
    if (!enabled) {
        /* Off: the knobs sit at their targets, so switching on does not glide them in. */
        effect->gain = gain_value;
        effect->tone = tone_target;
        return true;
    }
    if (frames == 0u) return true;
    const green_coefficients_t low_pass_c = normalized(low_pass());
    green_coefficients_t gain_c = normalized(gain_coefficients(effect->gain));
    green_coefficients_t tone_c = normalized(tone_coefficients(effect->tone));
    for (start = 0u; start < frames; start += GP100_KNOB_STRIDE) {
        const size_t end = frames - start > GP100_KNOB_STRIDE ? start + GP100_KNOB_STRIDE : frames;
        if (effect->gain != gain_value) {
            effect->gain = gp100_knob_follow(effect->gain, gain_value);
            gain_c = normalized(gain_coefficients(effect->gain));
        }
        if (effect->tone != tone_target) {
            effect->tone = gp100_knob_follow(effect->tone, tone_target);
            tone_c = normalized(tone_coefficients(effect->tone));
        }
        for (frame = start; frame < end; ++frame) {
            float input, output, dry;
            size_t stage;
            input = audio[frame * 2u];
            output = input;
            for (stage = 0u; stage < 2u; ++stage)
                output = filter(&effect->input_filter[stage],
                                input_coefficients[stage], output);
            dry = output;
            output = filter(&effect->gain_filter, gain_c, output);
            output = clipped_sample(effect, output) +
                     gp100_dry_delay(&effect->dry_delay, dry, GP100_CLIP_PATH_DELAY) * 0.5f;
            output = filter(&effect->tone_filter, tone_c, output);
            output *= effect->volume * 1.65f;
            for (stage = 0u; stage < 2u; ++stage)
                output = filter(&effect->output_filter[stage],
                                output_coefficients[stage], output);
            output = filter(&effect->output_filter[2], low_pass_c, output);
            audio[frame * 2u] = output;
            audio[frame * 2u + 1u] = output;
        }
    }
    return true;
}
