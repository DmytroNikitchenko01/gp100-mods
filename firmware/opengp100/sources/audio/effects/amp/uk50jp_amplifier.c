#include "uk50jp_amplifier.h"

#include "audio/effects/taper_curves.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct uk50jp_coefficients
{
    float b[4];
    float a[4];
    size_t order;
} uk50jp_coefficients_t;

static float curve(const uint16_t *table, uint8_t value)
{
    return (float)table[value] * .0001f;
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

/* filter() for a[0] = 1: no division. */
static float filter_unit(gp100_uk50jp_filter_t *state,
                         const uk50jp_coefficients_t *coefficients, float input)
{
    const size_t order = coefficients->order;
    float output = coefficients->b[0] * input;
    size_t i;
    for (i = 0; i < order; ++i)
    {
        output += coefficients->b[i + 1] * state->x[i] -
                  coefficients->a[i + 1] * state->y[i];
    }
    if (order > 2u)
    {
        state->x[2] = state->x[1];
        state->y[2] = state->y[1];
    }
    state->x[1] = state->x[0];
    state->y[1] = state->y[0];
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static uk50jp_coefficients_t tone(float bass, float middle, float treble)
{
    float middle_squared = middle * middle;
    float bass_middle = bass * middle;
    float bass_treble = bass * treble;
    float middle_treble = middle * treble;
    uk50jp_coefficients_t result = {
        {bass * .02127887f + middle * .02373404f + treble * .02603876f +
             bass_middle * .9322378f + bass_treble - middle_treble * .025f -
             middle_squared * .02330595f + .0005319717f,
         middle_treble * .075f - middle * .06653748f - treble * .07602267f -
             bass_middle * 2.647389f - bass_treble * 3.f - bass * .01820065f +
             middle_squared * .06618473f - .0004550163f,
         middle * .06202353f - bass * .02127887f + treble * .07396124f +
             bass_middle * 2.498065f + bass_treble * 3.f -
             middle_treble * .075f - middle_squared * .06245163f - .0005319717f,
         bass * .01820065f - middle * .01922009f - treble * .02397733f -
             bass_middle * .7829137f - bass_treble + middle_treble * .025f +
             middle_squared * .01957284f + .0004550163f},
        {bass * 1.117771f - middle * .003678272f + bass_middle * .9322378f -
             middle_squared * .02330595f + .02908328f,
         middle * .01087483f - bass * 3.114693f - bass_middle * 2.647389f +
             middle_squared * .06618473f - .07878821f,
         bass * 2.882229f - middle * .01056415f + bass_middle * 2.498065f -
             middle_squared * .06245163f + .07091983f,
         middle * .003367595f - bass * .8853068f - bass_middle * .7829137f +
             middle_squared * .01957284f - .02120868f},
        3};
    return result;
}

/* Divided by a[0] once, so that filter_unit() needs no division (14 cycles) at every sample. */
static uk50jp_coefficients_t unit(uk50jp_coefficients_t c)
{
    const float scale = 1.f / c.a[0];
    size_t i;
    for (i = 0; i < 4u; ++i)
    {
        c.b[i] *= scale;
        c.a[i] *= scale;
    }
    return c;
}

static const gp100_clip_curve_t input_curve = GP100_CLIP_CURVE(.3f, 1.f, 0.f);
static const gp100_clip_curve_t output_curve =
    GP100_CLIP_CURVE(25.f, 2.f, 0.f);

/* A sample through the presence filter while the knob moves. Apart from the loop, where the compiler relies on numbers that
 * stay. */
static __attribute__((noinline)) float moving_presence(gp100_uk50jp_filter_t *state, float scale, float input)
{
    const float angle = 1.8521862f;
    const float q = sinf(angle) / .652f;
    const float output = ((q * scale + 1.f) * input - 2.f * cosf(angle) * (state->x[0] - state->y[0]) +
                          (1.f - q * scale) * state->x[1] - (1.f - q / scale) * state->y[1]) / (q / scale + 1.f);
    state->x[1] = state->x[0];
    state->x[0] = input;
    state->y[1] = state->y[0];
    state->y[0] = output;
    return output;
}

bool gp100_uk50jp_amplifier_reset(gp100_uk50jp_amplifier_t *amplifier,
                                       uint8_t volume_one, uint8_t presence,
                                       uint8_t output, uint8_t bass,
                                       uint8_t middle, uint8_t treble,
                                       uint8_t volume_two)
{
    if (!amplifier || volume_one > 99 || presence > 99 || output > 99 ||
        bass > 99 || middle > 99 || treble > 99 || volume_two > 99)
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->volume_one = amplifier->volume_one_target =
        curve(gp100_taper_cube, volume_one) * .5f;
    amplifier->volume_two = amplifier->volume_two_target =
        curve(gp100_taper_cube, volume_two);
    amplifier->presence = curve(gp100_taper_square, presence);
    amplifier->output = amplifier->output_target = (float)output * .01f;
    amplifier->bass = amplifier->bass_target = curve(gp100_taper_square, bass);
    amplifier->middle = amplifier->middle_target = (float)middle * .01f;
    amplifier->treble = amplifier->treble_target = (float)treble * .01f;
    amplifier->configured = true;
    return true;
}

bool gp100_uk50jp_amplifier_process(
    gp100_uk50jp_amplifier_t *amplifier, uint8_t volume_one,
    uint8_t presence, uint8_t output, uint8_t bass, uint8_t middle,
    uint8_t treble, uint8_t volume_two, float *audio, size_t frame_count,
    bool enabled)
{
    static const uk50jp_coefficients_t channel_one[2] = {
        {{19.169096f, -35.669075f, 16.500563f, 0.f},
         {1.f, -1.86608565f, .866164684f, 0.f},
         2},
        {{35.669075f, 18.477316f, .00076570001f, 0.f},
         {1.f, -.099493898f, .0000005f, 0.f},
         2}};
    static const uk50jp_coefficients_t channel_two[2] = {
        {{18.518007f, -36.772133f, 18.255064f, 0.f},
         {1.f, -1.96361279f, .964070201f, 0.f},
         2},
        {{36.772133f, 19.013519f, .0151183f, 0.f},
         {1.f, -.105783299f, .0000192f, 0.f},
         2}};
    static const uk50jp_coefficients_t channel_two_voicing[2] = {
        {{4.8064f, .5554f, -2.8064f, 0.f}, {2.5154f, .5554f, -.5154f, 0.f}, 2},
        {{1.017f, -1.9992f, .983f, 0.f}, {1.0239f, -1.9992f, .9761f, 0.f}, 2}};
    uk50jp_coefficients_t voicing[2];
    uk50jp_coefficients_t tone_stack = {{0.f}, {1.f}, 3};
    uk50jp_coefficients_t presence_shelf;
    float tone_key[3] = {NAN, NAN, NAN};
    size_t frame;
    size_t i;
    if (!amplifier || !amplifier->configured || volume_one > 99 ||
        presence > 99 || output > 99 || bass > 99 || middle > 99 ||
        treble > 99 || volume_two > 99 || (frame_count && !audio) ||
        frame_count > SIZE_MAX / 2)
        return false;
    amplifier->volume_one_target = curve(gp100_taper_cube, volume_one) * .5f;
    amplifier->volume_two_target = curve(gp100_taper_cube, volume_two);
    amplifier->presence = curve(gp100_taper_square, presence);
    amplifier->output_target = (float)output * .01f;
    amplifier->bass_target = curve(gp100_taper_square, bass);
    amplifier->middle_target = (float)middle * .01f;
    amplifier->treble_target = (float)treble * .01f;
    /* PRESENCE is fixed for the block: its powf once per block instead of every sample (same value, same output). */
    gp100_gain_ramp_t scale_ramp;
    {
        const float angle = 1.8521862f;
        const float scale = powf(10.f, amplifier->presence * 6.29f / 40.f);
        const float q = sinf(angle) / .652f;
        presence_shelf = unit((uk50jp_coefficients_t){
            {q * scale + 1.f, -2.f * cosf(angle), 1.f - q * scale, 0.f},
            {q / scale + 1.f, -2.f * cosf(angle), 1.f - q / scale, 0.f},
            2});
        scale_ramp = gp100_gain_ramp_to(&amplifier->presence_scale, scale, enabled, frame_count);
    }
    const bool moving = scale_ramp.step != 0.f;
    for (i = 0; i < 2; ++i)
        voicing[i] = unit(channel_two_voicing[i]);
    for (frame = 0; frame < frame_count; ++frame)
    {
        float input;
        float first;
        float second;
        amplifier->volume_one =
            glide(amplifier->volume_one, amplifier->volume_one_target);
        amplifier->volume_two =
            glide(amplifier->volume_two, amplifier->volume_two_target);
        amplifier->output = glide(amplifier->output, amplifier->output_target);
        amplifier->bass = glide(amplifier->bass, amplifier->bass_target);
        amplifier->middle = glide(amplifier->middle, amplifier->middle_target);
        amplifier->treble = glide(amplifier->treble, amplifier->treble_target);
        if (!enabled)
            continue;
        input = audio[frame * 2];
        first = input;
        second = input;
        for (i = 0; i < 2; ++i)
        {
            first = filter_unit(&amplifier->channel_one_input[i], &channel_one[i], first);
            second = filter_unit(&amplifier->channel_two_input[i], &channel_two[i], second);
        }
        first = filter_unit(&amplifier->volume_one_filter,
                       &(uk50jp_coefficients_t){
                           {amplifier->volume_one * .9994849f,
                            amplifier->volume_one * -.9994849f, 0.f, 0.f},
                           {1.f, -.9989698f, 0.f, 0.f},
                           1},
                       first * .15f);
        /* The factory uses the same coefficients for both sides of the
         * post-VOL 1 biquad, cancelling its poles and zeros. */
        second = filter_unit(
            &amplifier->volume_two_filter,
            &(uk50jp_coefficients_t){{amplifier->volume_two * .9948728f,
                                     amplifier->volume_two * -1.892606f,
                                     amplifier->volume_two * .8977333f, 0.f},
                                    {1.f, -1.892106f, .8931068f, 0.f},
                                    2},
            second * .15f);
        for (i = 0; i < 2; ++i)
            second = filter_unit(&amplifier->channel_two_voicing[i], &voicing[i], second);
        first = gp100_clip_stage_process(&amplifier->input_stage,
                                         &input_curve, first + second);
        if (!(amplifier->bass == tone_key[0] && amplifier->middle == tone_key[1] && amplifier->treble == tone_key[2]))
        {
            tone_key[0] = amplifier->bass;
            tone_key[1] = amplifier->middle;
            tone_key[2] = amplifier->treble;
            tone_stack = unit(tone(tone_key[0], tone_key[1], tone_key[2]));
        }
        first = filter_unit(&amplifier->tone_filter, &tone_stack, first);
        /* The later, harder driven stage is the one that has to be fine. */
        first = gp100_fine_clip_stage_process(&amplifier->output_stage, &output_curve, first);
        if (moving)
            first = moving_presence(&amplifier->presence_filter, gp100_gain_ramp_next(&scale_ramp), first);
        else
            first = filter_unit(&amplifier->presence_filter, &presence_shelf, first);
        first *= amplifier->output * .4608f;
        audio[frame * 2] = first;
        audio[frame * 2 + 1] = first;
    }
    return true;
}
