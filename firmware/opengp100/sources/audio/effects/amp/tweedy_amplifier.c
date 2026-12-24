#include "tweedy_amplifier.h"

#include "audio/effects/taper_curves.h"

#include "power_envelope_internal.h"

#include <math.h>
#include <string.h>

typedef struct tweedy_coefficients
{
    float b0, b1, b2;
    float a0, a1, a2;
} tweedy_coefficients_t;

static float filter(gp100_tweedy_filter_t *state, tweedy_coefficients_t c,
                    float input)
{
    float output = (c.b0 * input + c.b1 * state->x1 + c.b2 * state->x2 -
                    c.a1 * state->y1 - c.a2 * state->y2) /
                   c.a0;
    state->x2 = state->x1;
    state->x1 = input;
    state->y2 = state->y1;
    state->y1 = output;
    return output;
}

static tweedy_coefficients_t tone_coefficients(float tone)
{
    float square = tone * tone;
    return (tweedy_coefficients_t){
        tone - square * 0.494985f + 0.002415193f,
        square * 0.9899699f - tone * 1.97994f + 0.00005415231f,
        tone * 0.9799398f - square * 0.494985f - 0.002361041f,
        square * -0.494985f + tone * 0.505015f + 0.5086243f,
        square * 0.9899699f - tone * 0.9899699f - 0.9899158f,
        square * -0.494985f + tone * 0.4849549f + 0.4813998f};
}

static float glide(float current, float target)
{
    /* 1/1024 of the distance per sample (23 ms); lands when a step no
     * longer moves it. */
    float distance = target - current;
    float next;
    if (fabsf(distance) < 1e-6f)
        return target;
    next = current + distance * (1.f / 1024.f);
    return next == current ? target : next;
}

/* The power stage (gp100_clean_stage_block) bends sooner while the note is loud, and the level is evened out after it. */
static float stage_drive(float envelope)
{
    return envelope * 6.0f + 5.0f;
}

static float stage_level(float drive)
{
    return fmaxf(1.0f / (drive * 3.0f + 1.0f), 0.04f);
}

bool gp100_tweedy_amplifier_reset(gp100_tweedy_amplifier_t *amplifier,
                                       uint8_t gain, uint8_t tone,
                                       uint8_t volume)
{
    if (amplifier == NULL || gain > 99u || tone > 99u || volume > 99u)
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->gain = amplifier->gain_target = gp100_taper_value(gp100_taper_2_5, gain);
    amplifier->tone = amplifier->tone_target = gp100_taper_value(gp100_taper_2_5, tone);
    amplifier->volume = amplifier->volume_target = (float)volume * 0.01f;
    amplifier->configured = true;
    return true;
}

bool gp100_tweedy_amplifier_process(
    gp100_tweedy_amplifier_t *amplifier, uint8_t gain, uint8_t tone,
    uint8_t volume, float *audio, size_t frames, bool enabled)
{
    static const tweedy_coefficients_t input[2] = {
        {7.44692469f, -7.59236145f, 0.157064199f, 1.0f, -1.07992887f,
         0.0821245983f},
        {7.59236145f, 4.41363668f, 0.00303920009f, 1.0f, 0.545566678f,
         0.000249400007f}};
    static const tweedy_coefficients_t drive = {0.933403492f, -1.70208585f,
                                                0.769104898f, 1.0f,
                                                -1.82079685f, 0.822817683f};
    static const tweedy_coefficients_t output = {-1.59978998f,  4.03873348f,
                                                 -2.03598166f,  1.0f,
                                                 -0.657572925f, 0.060534738f};
    static const tweedy_coefficients_t envelope = {
        GP100_ENVELOPE_50_MS_B0, 0.0f, 0.0f, 1.0f,
        GP100_ENVELOPE_50_MS_A1, GP100_ENVELOPE_50_MS_A2};
    float gain_after;
    size_t n;
    if (amplifier == NULL || !amplifier->configured || gain > 99u ||
        tone > 99u || volume > 99u || (frames != 0u && audio == NULL) ||
        frames > SIZE_MAX / 2u)
        return false;
    amplifier->gain_target = gp100_taper_value(gp100_taper_2_5, gain);
    amplifier->tone_target = gp100_taper_value(gp100_taper_2_5, tone);
    amplifier->volume_target = (float)volume * 0.01f;
    gain_after = amplifier->gain;
    for (n = 0u; n < frames; ++n)
    {
        tweedy_coefficients_t tone_c;
        float signal, level;
        amplifier->gain = glide(amplifier->gain, amplifier->gain_target);
        amplifier->tone = glide(amplifier->tone, amplifier->tone_target);
        if (!enabled)
            continue;
        tone_c = tone_coefficients(amplifier->tone);
        signal =
            filter(&amplifier->input_filter[0], input[0], audio[n * 2u] * 1.1f);
        signal = filter(&amplifier->input_filter[1], input[1], signal);
        signal = filter(&amplifier->tone_filter, tone_c, signal);
        signal *= amplifier->gain;
        signal = filter(&amplifier->drive_filter, drive, signal);
        signal = filter(&amplifier->output_filter, output, signal * 0.5f);
        level = filter(&amplifier->envelope_filter, envelope, fabsf(signal));
        audio[n * 2u] = signal;
        audio[n * 2u + 1u] = stage_drive(level);
    }
    if (enabled)
        gp100_clean_stage_block(&amplifier->power_stage, audio, frames);
    /* The gain glides here once more, for the level after the stage. */
    for (n = 0u; n < frames; ++n)
    {
        float signal;
        gain_after = glide(gain_after, amplifier->gain_target);
        amplifier->volume = glide(amplifier->volume, amplifier->volume_target);
        if (!enabled)
            continue;
        signal = audio[n * 2u] * (0.25f - gain_after * 0.1f) *
                 stage_level(audio[n * 2u + 1u]);
        signal *= 110.0f * amplifier->volume;
        audio[n * 2u] = signal;
        audio[n * 2u + 1u] = signal;
    }
    return true;
}
