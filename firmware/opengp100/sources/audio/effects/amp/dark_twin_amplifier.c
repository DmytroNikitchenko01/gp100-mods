#include "dark_twin_amplifier.h"

#include "audio/effects/taper_curves.h"

#include "audio/dsp/decimation_internal.h"
#include "power_envelope_internal.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct dark_twin_coefficients
{
    float b[4];
    float a[4];
    size_t order;
} dark_twin_coefficients_t;

static float gain_curve(uint8_t value)
{
    return (float)gp100_taper_1_5[value] / 10000.0f;
}

static float bass_curve(uint8_t value)
{
    return (float)gp100_taper_square[value] / 10000.0f;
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

static float filter(gp100_dark_twin_filter_t *state,
                    dark_twin_coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;
    for (i = 0u; i < coefficients.order; ++i)
        output += coefficients.b[i + 1u] * state->x[i];
    for (i = 0u; i < coefficients.order; ++i)
        output -= coefficients.a[i + 1u] * state->y[i];
    output /= coefficients.a[0];
    for (i = 2u; i != 0u; --i)
    {
        state->x[i] = state->x[i - 1u];
        state->y[i] = state->y[i - 1u];
    }
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static dark_twin_coefficients_t tone_coefficients(float bass, float middle,
                                                  float treble)
{
    return (dark_twin_coefficients_t){
        {bass * .004269454f + middle * .0002243567f + treble * .001419534f +
             bass * .1581859f * middle + bass * treble,
         bass * -.00339205f - middle * .0001728065f - treble * .001417346f -
             bass * .4381859f * middle - bass * 3.f * treble,
         bass * .4018141f * middle - middle * .0002243567f -
             treble * .001419534f - bass * .004269454f + bass * 3.f * treble,
         bass * .00339205f + middle * .0001728065f + treble * .001417346f -
             bass * .1218141f * middle - bass * treble},
        {bass * 1.185675f + middle * .0002243567f + bass * .1581859f * middle +
             .001677046f,
         bass * -3.184798f - middle * .0001728065f - bass * .4381859f * middle -
             .001159437f,
         bass * 2.814325f - middle * .0002243567f + bass * .4018141f * middle -
             .001676252f,
         middle * .0001728065f - bass * .8152021f - bass * .1218141f * middle +
             .001160231f},
        3u};
}

static dark_twin_coefficients_t bright_coefficients(float gain)
{
    float square = gain * gain;
    return (dark_twin_coefficients_t){
        {square - gain * 1.094482f, gain * .9055178f - square, 0.f, 0.f},
        {square - gain - .09448224f, gain - square - .09448224f, 0.f, 0.f},
        1u};
}

/* The power stage (gp100_clean_stage_block) bends sooner while the note is loud, and the level is evened out after it. */
static float stage_drive(float envelope)
{
    return envelope * 3.5f + .5f;
}

static float stage_level(float drive)
{
    return fmaxf(1.f / (drive * 3.f + 1.f), .13f);
}

/* One sample while the Bright switch turns: from one way to the other in 6 ms. */
static __attribute__((noinline)) float turn_bright(gp100_dark_twin_amplifier_t *amplifier, float signal, bool bright)
{
    const float plain = signal * amplifier->gain;
    if (amplifier->bright_share == 0.0f)
        /* as if the filter had stood at this level: no jump */
        amplifier->bright_filter = (gp100_dark_twin_filter_t){
            {signal, signal, signal}, {plain, plain, plain}};
    const float shine = filter(&amplifier->bright_filter,
                               bright_coefficients(amplifier->gain),
                               signal);
    amplifier->bright_share =
        gp100_switch_follow(amplifier->bright_share, bright);
    return plain + amplifier->bright_share * (shine - plain);
}

bool gp100_dark_twin_amplifier_reset(
    gp100_dark_twin_amplifier_t *amplifier, uint8_t gain, uint8_t volume,
    uint8_t bass, uint8_t middle, uint8_t treble, bool bright)
{
    if (amplifier == NULL || gain > 99u || volume > 99u || bass > 99u ||
        middle > 99u || treble > 99u)
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->gain = amplifier->gain_target = gain_curve(gain);
    amplifier->volume = amplifier->volume_target = (float)volume * .01f;
    amplifier->bass = amplifier->bass_target = bass_curve(bass);
    amplifier->middle = amplifier->middle_target = (float)middle * .01f;
    amplifier->treble = amplifier->treble_target = (float)treble * .01f;
    amplifier->bright = bright;
    amplifier->bright_share = bright ? 1.0f : 0.0f;
    amplifier->configured = true;
    return true;
}

bool gp100_dark_twin_amplifier_process(
    gp100_dark_twin_amplifier_t *amplifier, uint8_t gain, uint8_t volume,
    uint8_t bass, uint8_t middle, uint8_t treble, bool bright, float *audio,
    size_t frames, bool enabled)
{
    static const dark_twin_coefficients_t input[3] = {
        {{2.53726482f, -4.77261734f, 2.23561168f, 0.f},
         {1.f, -1.88071895f, .880913794f, 0.f},
         2u},
        {{4.77261734f, .94700098f, .0023504f, 0.f},
         {1.f, .105832197f, .0003515f, 0.f},
         2u},
        {{4.77261734f, 3.81607556f, .0003141f, 0.f},
         {1.f, .791965723f, .0003815f, 0.f},
         2u}};
    static const dark_twin_coefficients_t voicing[2] = {
        {{.742847085f, -1.37555003f, .63563931f, 0.f},
         {1.f, -1.95859754f, .960272908f, 0.f},
         2u},
        {{1.37555003f, -1.33397675f, .0530951f, 0.f},
         {1.f, -.9222489f, .0898777023f, 0.f},
         2u}};
    static const dark_twin_coefficients_t envelope_coefficients = {
        {GP100_ENVELOPE_10_MS_B0, 0.f, 0.f, 0.f},
        {1.f, GP100_ENVELOPE_10_MS_A1, GP100_ENVELOPE_10_MS_A2, 0.f},
        2u};
    size_t frame;

    if (amplifier == NULL || !amplifier->configured || gain > 99u ||
        volume > 99u || bass > 99u || middle > 99u || treble > 99u ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u)
        return false;
    amplifier->gain_target = gain_curve(gain);
    amplifier->volume_target = (float)volume * .01f;
    amplifier->bass_target = bass_curve(bass);
    amplifier->middle_target = (float)middle * .01f;
    amplifier->treble_target = (float)treble * .01f;
    amplifier->bright = bright;
    const bool turning = amplifier->bright_share != (bright ? 1.0f : 0.0f);

    for (frame = 0u; frame < frames; ++frame)
    {
        dark_twin_coefficients_t tone;
        float signal;
        float level;
        amplifier->gain = glide(amplifier->gain, amplifier->gain_target);
        amplifier->bass = glide(amplifier->bass, amplifier->bass_target);
        amplifier->middle = glide(amplifier->middle, amplifier->middle_target);
        amplifier->treble = glide(amplifier->treble, amplifier->treble_target);
        if (!enabled)
        {
            amplifier->bright_share = bright ? 1.0f : 0.0f;
            continue;
        }

        tone = tone_coefficients(amplifier->bass, amplifier->middle,
                                 amplifier->treble);
        signal = filter(&amplifier->input_filter[0], input[0],
                        audio[frame * 2u] * 1.1f);
        signal = filter(&amplifier->input_filter[1], input[1], signal);
        signal = filter(&amplifier->input_filter[2], input[2], signal);
        signal = filter(&amplifier->tone_filter, tone, signal);
        if (turning)
            signal = turn_bright(amplifier, signal, bright);
        else if (amplifier->bright)
            signal = filter(&amplifier->bright_filter,
                            bright_coefficients(amplifier->gain), signal);
        else
            signal *= amplifier->gain;
        signal = filter(&amplifier->voicing_filter[0], voicing[0], signal);
        signal = filter(&amplifier->voicing_filter[1], voicing[1], signal);
        level = filter(&amplifier->envelope_filter, envelope_coefficients,
                       fabsf(signal));
        amplifier->sag = gp100_power_sag(amplifier->sag, level);
        audio[frame * 2u] = signal;
        audio[frame * 2u + 1u] = stage_drive(amplifier->sag);
    }
    if (enabled)
        gp100_clean_stage_block_split(&amplifier->power_stage, audio, frames);
    for (frame = 0u; frame < frames; ++frame)
    {
        float signal;
        amplifier->volume = glide(amplifier->volume, amplifier->volume_target);
        if (!enabled)
            continue;
        signal = audio[frame * 2u] * .15f * stage_level(audio[frame * 2u + 1u]);
        signal *= 55.0f;
        signal *= amplifier->volume;
        signal *= 0x1.71758ep-4f;
        signal *= 7.0f;
        signal *= 1.64f;
        audio[frame * 2u] = signal;
        audio[frame * 2u + 1u] = signal;
    }
    return true;
}
