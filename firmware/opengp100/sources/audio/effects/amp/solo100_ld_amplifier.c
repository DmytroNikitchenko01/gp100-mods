#include "solo100_ld_amplifier.h"

#include "audio/effects/taper_curves.h"

#include <math.h>
#include <string.h>

typedef struct solo100_ld_coefficients
{
    float b[4];
    float a[4];
    size_t order;
} solo100_ld_coefficients_t;

static float curve(const uint16_t values[100], uint8_t control)
{
    return (float)values[control] / 10000.0f;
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

static float filter(gp100_solo100_ld_filter_t *state,
                    solo100_ld_coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;
    for (i = 0u; i < coefficients.order; ++i)
        output += coefficients.b[i + 1u] * state->x[i];
    for (i = 0u; i < coefficients.order; ++i)
        output -= coefficients.a[i + 1u] * state->y[i];
    output /= coefficients.a[0];
    for (i = coefficients.order; i > 1u; --i)
    {
        state->x[i - 1u] = state->x[i - 2u];
        state->y[i - 1u] = state->y[i - 2u];
    }
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static solo100_ld_coefficients_t tone_coefficients(float bass, float middle,
                                                   float treble)
{
    const float middle_squared = middle * middle;
    const float bass_middle = bass * middle;
    const float bass_treble = bass * treble;
    const float middle_treble = middle * treble;
    return (solo100_ld_coefficients_t){
        {bass * .01778791f + middle * .01744181f + treble * .02614062f +
             bass_middle * .6844468f + bass_treble - middle_treble * .025f -
             middle_squared * .01711117f + .0004446978f,
         middle_treble * .075f - middle * .04897936f - treble * .07612695f -
             bass_middle * 1.948277f - bass_treble * 3.f - bass * .01540551f +
             middle_squared * .04870692f - .0003851377f,
         middle * .04574968f - bass * .01778791f + treble * .07385938f +
             bass_middle * 1.843213f + bass_treble * 3.f -
             middle_treble * .075f - middle_squared * .04608032f - .0004446978f,
         bass * .01540551f - middle * .01421213f - treble * .02387305f -
             bass_middle * .5793829f - bass_treble + middle_treble * .025f +
             middle_squared * .01448457f + .0003851377f},
        {bass * 1.11428f - middle * .009970506f + bass_middle * .6844468f -
             middle_squared * .01711117f + .0291077f,
         middle * .02843295f - bass * 3.111898f - bass_middle * 1.948277f +
             middle_squared * .04870692f - .07881302f,
         bass * 2.88572f - middle * .026838f + bass_middle * 1.843213f -
             middle_squared * .04608032f + .07089494f,
         middle * .008375557f - bass * .888102f - bass_middle * .5793829f +
             middle_squared * .01448457f - .02118434f},
        3u};
}

/* The two powf of the presence filter, apart from its coefficients so that the sample loop can compute them once
 * per block (PRESENCE does not glide). */
typedef struct presence_gains {
    float high;
    float low;
} presence_gains_t;

static presence_gains_t presence_gains(float presence)
{
    if (presence == 0.f)
        presence = .01f;
    return (presence_gains_t){powf(10.f, presence * 3.2f / 20.f),
                              powf(10.f, presence * -2.2f / 20.f)};
}

static solo100_ld_coefficients_t presence_coefficients(presence_gains_t gains)
{
    float high_gain;
    float low_gain;
    float tangent;
    float high_forward;
    float high_reverse;
    float low_forward;
    float low_reverse;
    float p0;
    float p1;
    float q0;
    float q1;
    high_gain = gains.high;
    low_gain = gains.low;
    tangent = tanf(.02365099266f);
    high_forward = 2.f / (high_gain + 1.f);
    high_reverse = 2.f / (1.f / high_gain + 1.f);
    low_forward = 2.f / (low_gain + 1.f);
    low_reverse = 2.f / (1.f / low_gain + 1.f);
    p0 = tangent + high_forward;
    p1 = tangent - high_forward;
    q0 = tangent * low_forward + 1.f;
    q1 = tangent * low_forward - 1.f;
    return (solo100_ld_coefficients_t){
        {(tangent + high_reverse) * (tangent * low_reverse - 1.f) / (p0 * q0),
         ((tangent + high_reverse) * (tangent * low_reverse + 1.f) +
          (tangent - high_reverse) * (tangent * low_reverse - 1.f)) /
             (p0 * q0),
         (tangent - high_reverse) * (tangent * low_reverse + 1.f) / (p0 * q0),
         0.f},
        {1.f, (p0 * q1 + p1 * q0) / (p0 * q0), (p1 * q1) / (p0 * q0), 0.f},
        2u};
}

static const gp100_clip_curve_t clip_curve = GP100_CLIP_CURVE(2.5f, 1.5f, 0.f);

static solo100_ld_coefficients_t gain_coefficients(float gain)
{
    const float squared = gain * gain;
    return (solo100_ld_coefficients_t){
        {squared - gain * 1.022676f, squared * -2.976164f + gain * 2.9983f,
         squared * 2.952329f - gain * 2.929653f,
         squared * -.9761644f + gain * .9540291f},
        {squared - gain * .9876635f - .03529201f,
         squared * -2.976164f + gain * 2.963855f + .0341644f,
         squared * 2.952329f - gain * 2.964665f + .03529078f,
         squared * -.9761644f + gain * .9884739f - .03416563f},
        3u};
}

bool gp100_solo100_ld_amplifier_reset(
    gp100_solo100_ld_amplifier_t *amplifier, uint8_t gain,
    uint8_t presence, uint8_t master, uint8_t bass, uint8_t middle,
    uint8_t treble)
{
    if (amplifier == NULL || gain > 99u || presence > 99u || master > 99u ||
        bass > 99u || middle > 99u || treble > 99u)
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->gain = amplifier->gain_target = curve(gp100_taper_2_5, gain);
    amplifier->presence = amplifier->presence_target =
        curve(gp100_taper_square, presence);
    amplifier->master = amplifier->master_target = (float)master * .01f;
    amplifier->bass = amplifier->bass_target = curve(gp100_taper_cube, bass);
    amplifier->middle = amplifier->middle_target = (float)middle * .01f;
    amplifier->treble = amplifier->treble_target = (float)treble * .01f;
    amplifier->configured = true;
    return true;
}

bool gp100_solo100_ld_amplifier_process(
    gp100_solo100_ld_amplifier_t *amplifier, uint8_t gain,
    uint8_t presence, uint8_t master, uint8_t bass, uint8_t middle,
    uint8_t treble, float *audio, size_t frames, bool enabled)
{
    static const solo100_ld_coefficients_t input[2] = {
        {{23.52809715f, -46.66475296f, 23.13820076f, 0.f},
         {1.f, -1.931028843f, .9325397015f, 0.f},
         2u},
        {{46.66475296f, 27.02453041f, .961492002f, 0.f},
         {1.f, -.6675130129f, .154447794f, 0.f},
         2u}};
    static const solo100_ld_coefficients_t anti_alias = {
        {.01137500272f, .02275000544f, .01137500272f, 0.f},
        {1.149993395f, -1.954499989f, .8500066053f, 0.f},
        2u};
    size_t n;
    solo100_ld_coefficients_t block_presence;
    presence_gains_t gains;
    if (amplifier == NULL || !amplifier->configured || gain > 99u ||
        presence > 99u || master > 99u || bass > 99u || middle > 99u ||
        treble > 99u || (frames != 0u && audio == NULL) ||
        frames > SIZE_MAX / 2u)
        return false;
    amplifier->gain_target = curve(gp100_taper_2_5, gain);
    amplifier->presence_target = curve(gp100_taper_square, presence);
    amplifier->master_target = (float)master * .01f;
    amplifier->bass_target = curve(gp100_taper_cube, bass);
    amplifier->middle_target = (float)middle * .01f;
    amplifier->treble_target = (float)treble * .01f;
    gains = presence_gains(amplifier->presence_target);
    block_presence = presence_coefficients(gains);
    for (n = 0u; n < frames; ++n)
    {
        float signal;
        amplifier->gain = glide(amplifier->gain, amplifier->gain_target);
        amplifier->master = glide(amplifier->master, amplifier->master_target);
        amplifier->bass = glide(amplifier->bass, amplifier->bass_target);
        amplifier->middle = glide(amplifier->middle, amplifier->middle_target);
        amplifier->treble = glide(amplifier->treble, amplifier->treble_target);
        if (!enabled)
            continue;
        amplifier->presence = amplifier->presence_target;
        signal = filter(&amplifier->input_filter[0], input[0], audio[n * 2u]);
        signal = filter(&amplifier->input_filter[1], input[1], signal);
        signal = filter(&amplifier->gain_filter,
                        gain_coefficients(amplifier->gain), signal);
        signal = filter(&amplifier->anti_alias_filter, anti_alias, signal);
        signal = gp100_clip_stage_process(&amplifier->clip_stage, &clip_curve, signal);
        signal = filter(&amplifier->tone_filter,
                        tone_coefficients(amplifier->bass, amplifier->middle,
                                          amplifier->treble),
                        signal);
        signal *= amplifier->master;
        signal = filter(&amplifier->presence_filter,
                        block_presence, signal);
        signal *= 1.5f * .0767f * 11.f * .5f;
        audio[n * 2u] = signal;
        audio[n * 2u + 1u] = signal;
    }
    return true;
}
