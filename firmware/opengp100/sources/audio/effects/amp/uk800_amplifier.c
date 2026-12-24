#include "uk800_amplifier.h"

#include <math.h>
#include <string.h>

typedef struct uk800_coefficients
{
    float b[4];
    float a[4];
    size_t order;
} uk800_coefficients_t;

static const uint16_t control_curve[100] = {
    0,    0,    1,    4,    10,   15,   26,   35,   51,   63,   84,   107,
    124,  152,  172,  205,  229,  266,  293,  335,  381,  412,  462,  497,
    552,  590,  650,  691,  755,  800,  869,  941,  990,  1067, 1120, 1201,
    1257, 1343, 1402, 1493, 1587, 1651, 1750, 1817, 1920, 1991, 2099, 2172,
    2285, 2362, 2480, 2600, 2682, 2807, 2892, 3022, 3111, 3245, 3337, 3476,
    3619, 3715, 3862, 3962, 4114, 4217, 4373, 4479, 4641, 4750, 4916, 5085,
    5200, 5373, 5491, 5669, 5790, 5973, 6097, 6285, 6476, 6605, 6801, 6933,
    7133, 7269, 7474, 7612, 7822, 7964, 8179, 8396, 8543, 8765, 8915, 9142,
    9295, 9527, 9683, 9920};

static float curve(uint8_t value)
{
    return (float)control_curve[value] / 10000.0f;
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

/* The glide of a whole block in one step, for coefficients that are computed once per block. */
static float glide_block(float current, float target, size_t frames)
{
    float next = current + (target - current) * fminf((float)frames * (1.f / 1024.f), 1.f);
    return next == current || fabsf(target - next) < 1e-6f ? target : next;
}

/* filter() for the tables whose a[0] are 1.f and whose order is 2: no
 * division (x / 1.f == x) and the two-entry shift. */
static float filter_unit(gp100_uk800_filter_t *state,
                         uk800_coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;
    for (i = 0; i < coefficients.order; ++i)
        output += coefficients.b[i + 1] * state->x[i];
    for (i = 0; i < coefficients.order; ++i)
        output -= coefficients.a[i + 1] * state->y[i];
    state->x[1] = state->x[0];
    state->y[1] = state->y[0];
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static float filter(gp100_uk800_filter_t *state,
                    uk800_coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;
    for (i = 0; i < coefficients.order; ++i)
        output += coefficients.b[i + 1] * state->x[i];
    for (i = 0; i < coefficients.order; ++i)
        output -= coefficients.a[i + 1] * state->y[i];
    output /= coefficients.a[0];
    if (coefficients.order > 2u)
    {
        state->x[2] = state->x[1];
        state->y[2] = state->y[1];
    }
    if (coefficients.order > 1u)
    {
        state->x[1] = state->x[0];
        state->y[1] = state->y[0];
    }
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static uk800_coefficients_t gain_voicing(float gain)
{
    float gain_squared = gain * gain;
    uk800_coefficients_t result = {
        {gain_squared - gain * 1.011338f,
         gain_squared * -2.90236f + gain * 2.912591f,
         gain_squared * 2.80472f - gain * 2.793382f,
         gain_squared * -.9023599f + gain * .892129f},
        {gain_squared - gain * .9765392f - .03506465f,
         gain_squared * -2.90236f + gain * 2.878949f + .03337474f,
         gain_squared * 2.80472f - gain * 2.828181f + .03506351f,
         gain_squared * -.9023599f + gain * .9257703f - .03337588f},
        3};
    return result;
}

static gp100_precise_tone_t tone(double bass, double middle, double treble)
{
    double treble_squared = treble * treble;
    double middle_squared = middle * middle;
    double bass_middle = bass * middle;
    double bass_treble = bass * treble;
    double middle_treble = middle * treble;
    double bass_middle_scale = bass * .1466667 * middle;
    double bass_middle_scale_three = bass * .44 * middle;
    gp100_precise_tone_t result = {
        {bass * .02205095 + middle * .01889048 + treble * .02303876 +
             bass_middle * .8413287 + bass_treble - middle_treble * .022 -
             middle_squared * .01850923 + .000485121,
         middle_treble * .066 - middle * .05254846 - treble * .06702267 -
             bass_middle * 2.374662 - bass_treble * 3. - bass * .01855298 +
             middle_squared * .05224257 - .0004081656,
         middle * .04857619 - bass * .02205095 + treble * .06496124 +
             bass_middle * 2.225338 + bass_treble * 3. -
             middle_treble * .066 - middle_squared * .04895743 - .000485121,
         bass * .01855298 - middle * .0149182 - treble * .02097733 -
             bass_middle * .6920046 - bass_treble + middle_treble * .022 +
             middle_squared * .0152241 + .0004081656},
        {bass * 1.132854 - middle * .004976377 + treble * .005685316 +
             bass_middle * .8661223 + bass_treble * .2468968 -
             middle_treble * .002197921 - bass * treble_squared * .2234357 +
             middle * treble_squared * .001537748 -
             middle_squared * treble * .003088914 -
             middle_squared * .01905469 - treble_squared * .005144114 +
             middle_squared * treble_squared * .003226667 +
             bass_middle * treble * .1404052 -
             bass_middle_scale * treble_squared + .02607546,
         middle * .01435205 - bass * 3.129111 - treble * .01529505 -
             bass_middle * 2.44338 - bass_treble * .6861594 +
             middle_treble * .006409164 + bass * treble_squared * .6634357 -
             middle * treble_squared * .004764414 +
             middle_squared * treble * .008574247 +
             middle_squared * .05375437 + treble_squared * .01482057 -
             middle_squared * treble_squared * .00968 -
             bass_middle * treble * .3897385 +
             bass_middle_scale_three * treble_squared - .06974743,
         bass * 2.867149 - middle * .01362096 + treble * .01367546 +
             bass_middle * 2.288544 + bass_treble * .6331032 -
             middle_treble * .006191412 - bass * treble_squared * .6565643 +
             middle * treble_squared * .004915586 -
             middle_squared * treble * .007881753 -
             middle_squared * .05034798 - treble_squared * .01421589 +
             middle_squared * treble_squared * .00968 +
             bass_middle * treble * .3582615 -
             bass_middle_scale_three * treble_squared + .06192815,
         middle * .004245286 - bass * .8708859 - treble * .004064175 -
             bass_middle * .7112864 - bass_treble * .1938406 +
             middle_treble * .00198017 + bass * treble_squared * .2165643 -
             middle * treble_squared * .001688919 +
             middle_squared * treble * .002396419 +
             middle_squared * .0156483 + treble_squared * .004539427 -
             middle_squared * treble_squared * .003226667 -
             bass_middle * treble * .1089282 +
             bass_middle_scale * treble_squared - .01824896}};
    return gp100_precise_tone_unit(result);
}

static const gp100_clip_curve_t clip_curve = GP100_CLIP_CURVE(15.f, 2.75f, .09f);

bool gp100_uk800_amplifier_reset(gp100_uk800_amplifier_t *amplifier,
                                      uint8_t gain, uint8_t presence,
                                      uint8_t master, uint8_t bass,
                                      uint8_t middle, uint8_t treble)
{
    if (!amplifier || gain > 99 || presence > 99 || master > 99 || bass > 99 ||
        middle > 99 || treble > 99)
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->gain = amplifier->gain_target = curve(gain) * .99f;
    amplifier->presence = curve(presence);
    amplifier->master = amplifier->master_target = (float)master * .01f;
    amplifier->bass = amplifier->bass_target = curve(bass);
    amplifier->middle = amplifier->middle_target = (float)middle * .01f;
    amplifier->treble = amplifier->treble_target = (float)treble * .01f;
    amplifier->configured = true;
    return true;
}

bool gp100_uk800_amplifier_process(gp100_uk800_amplifier_t *amplifier,
                                        uint8_t gain, uint8_t presence,
                                        uint8_t master, uint8_t bass,
                                        uint8_t middle, uint8_t treble,
                                        float *audio, size_t frame_count,
                                        bool enabled)
{
    static const uk800_coefficients_t input_filters[2] = {
        {{4.2770586f, -8.406497f, 4.1307211f, 0.f},
         {1.f, -1.92004335f, .921685696f, 0.f},
         2},
        {{8.406497f, 8.3868275f, 1.36023068f, 0.f},
         {1.f, .928139329f, .110984199f, 0.f},
         2}};
    static const uk800_coefficients_t post_gain = {
        {1.009f, -1.9998f, .991f, 0.f}, {1.0051f, -1.9998f, .9949f, 0.f}, 2};
    gp100_precise_tone_t block_tone;
    size_t frame;
    size_t i;
    float presence_scale;
    if (!amplifier || !amplifier->configured || gain > 99 || presence > 99 ||
        master > 99 || bass > 99 || middle > 99 || treble > 99 ||
        (frame_count && !audio) || frame_count > SIZE_MAX / 2)
        return false;
    amplifier->gain_target = curve(gain) * .99f;
    amplifier->presence = curve(presence);
    amplifier->master_target = (float)master * .01f;
    amplifier->bass_target = curve(bass);
    amplifier->middle_target = (float)middle * .01f;
    amplifier->treble_target = (float)treble * .01f;
    /* PRESENCE is fixed for the block: its powf once per block instead of every sample (same value, same output). */
    presence_scale = powf(10.f, amplifier->presence * 3.f / 40.f);
    amplifier->bass = glide_block(amplifier->bass, amplifier->bass_target, frame_count);
    amplifier->middle = glide_block(amplifier->middle, amplifier->middle_target, frame_count);
    amplifier->treble = glide_block(amplifier->treble, amplifier->treble_target, frame_count);
    block_tone = tone(amplifier->bass, amplifier->middle, amplifier->treble);
    for (frame = 0; frame < frame_count; ++frame)
    {
        float sample;
        float angle;
        float scale;
        float q;
        amplifier->gain = glide(amplifier->gain, amplifier->gain_target);
        amplifier->master = glide(amplifier->master, amplifier->master_target);
        if (!enabled)
            continue;
        sample = audio[frame * 2];
        {
            /* The table is read through a pointer GCC cannot see through:
             * with the constants in view it unrolls the loop and fuses the
             * multiply-adds differently. */
            const uk800_coefficients_t *table = input_filters;
            __asm__("" : "+r"(table));
            for (i = 0; i < 2; ++i)
                sample =
                    filter_unit(&amplifier->input_filter[i], table[i], sample);
        }
        sample = filter(&amplifier->gain_filter, gain_voicing(amplifier->gain),
                        sample);
        sample = filter(&amplifier->post_gain_filter, post_gain, sample);
        sample = gp100_fine_clip_stage_process(&amplifier->clip_stage, &clip_curve, sample) * .65f;
        sample =
            gp100_precise_tone_process(&amplifier->tone_filter, &block_tone, 3u, sample);
        sample *= amplifier->master;
        angle = 1.42475855f;
        scale = presence_scale;
        q = sinf(angle) / .6f;
        sample = filter(
            &amplifier->presence_filter,
            (uk800_coefficients_t){
                {q * scale + 1.f, -2.f * cosf(angle), 1.f - q * scale, 0.f},
                {q / scale + 1.f, -2.f * cosf(angle), 1.f - q / scale, 0.f},
                2},
            sample);
        sample *= .7225f;
        audio[frame * 2] = sample;
        audio[frame * 2 + 1] = sample;
    }
    return true;
}
