#include "bellman59b_amplifier.h"

#include "power_envelope_internal.h"

#include <math.h>
#include <string.h>

typedef struct bellman59b_coefficients
{
    float b[4];
    float a[4];
    size_t order;
} bellman59b_coefficients_t;

static float quantized_power(uint8_t raw, float offset, float divisor,
                             float exponent)
{
    float index = floorf((float)raw * 2.55f) - offset;
    if (index < 0.0f)
        index = 0.0f;
    if (index > divisor)
        index = divisor;
    return floorf(powf(index / divisor, exponent) * 10000.0f) * .0001f;
}

static float volume_curve(uint8_t raw)
{
    return quantized_power(raw, 2.0f, 251.0f, 2.0f);
}

static float presence_curve(uint8_t raw)
{
    return quantized_power(raw, 2.0f, 251.0f, 1.5f);
}

static float bass_curve(uint8_t raw)
{
    return quantized_power(raw, 0.0f, 255.0f, 3.5f);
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

/* filter() for the tables whose a[0] are 1.f and whose order is 2: no
 * division (x / 1.f == x) and the two-entry shift. */
static float filter_unit(gp100_bellman59b_filter_t *state,
                         bellman59b_coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;
    for (i = 0u; i < coefficients.order; ++i)
    {
        output += coefficients.b[i + 1u] * state->x[i];
        output -= coefficients.a[i + 1u] * state->y[i];
    }
    state->x[1] = state->x[0];
    state->y[1] = state->y[0];
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static float filter(gp100_bellman59b_filter_t *state,
                    bellman59b_coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;
    for (i = 0u; i < coefficients.order; ++i)
    {
        output += coefficients.b[i + 1u] * state->x[i];
        output -= coefficients.a[i + 1u] * state->y[i];
    }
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

static bellman59b_coefficients_t volume_coefficients(float volume)
{
    float squared = volume * volume;
    return (bellman59b_coefficients_t){
        {squared - volume * 1.113379f, squared * -2.0f + volume * 2.0f,
         squared - volume * .8866213f, 0.0f},
        {squared - volume * .9994331f - .1140099f,
         squared * -2.0f + volume * 2.0f - .0001285473f,
         squared - volume * 1.000567f + .1138813f, 0.0f},
        2u};
}

static bellman59b_coefficients_t tone_coefficients(float bass, float middle,
                                                   float treble)
{
    float middle_squared = middle * middle;
    return (bellman59b_coefficients_t){
        {bass * .01651759f + middle * .01600963f + treble * .02613953f +
             bass * .6284257f * middle + bass * treble -
             middle * .025f * treble - middle_squared * .01571064f +
             .0004129397f,
         middle * .075f * treble - middle * .04323924f - treble * .07612805f -
             bass * 1.721283f * middle - bass * 3.f * treble -
             bass * .0127989f + middle_squared * .04303207f - .0003199725f,
         middle * .03863323f - bass * .01651759f + treble * .07386047f +
             bass * 1.557289f * middle + bass * 3.f * treble -
             middle * .075f * treble - middle_squared * .03893222f -
             .0004129397f,
         bass * .0127989f - middle * .01140362f - treble * .02387195f -
             bass * .4644315f * middle - bass * treble +
             middle * .025f * treble + middle_squared * .01161079f +
             .0003199725f},
        {bass * 1.197923f - middle * .01352552f + bass * .6284257f * middle -
             middle_squared * .01571064f + .03129433f,
         middle * .03629591f - bass * 3.194205f - bass * 1.721283f * middle +
             middle_squared * .04303207f - .08077437f,
         bass * 2.802077f - middle * .03183162f + bass * 1.557289f * middle -
             middle_squared * .03893222f + .06870983f,
         middle * .009061233f - bass * .8057952f - bass * .4644315f * middle +
             middle_squared * .01161079f - .01922147f},
        3u};
}

/* presence_curve(50), the default */
#define PRESENCE_CENTRE .3514f

static float presence_scale(float presence)
{
    return powf(10.0f, (presence - PRESENCE_CENTRE) * 22.7f / 40.0f);
}

static bellman59b_coefficients_t presence_coefficients(float scale)
{
    /* 8,678 Hz, as in the Normal channel (bellman59n_amplifier.c). The stock
     * code has 18,678 Hz here, where the knob could not be heard. The default
     * leaves the sound as it was; below it the knob darkens, above it
     * brightens. */
    const float angle = 1.23640549f;
    float q = sinf(angle) / 1.2f;
    float shared = -2.0f * cosf(angle);
    return (bellman59b_coefficients_t){
        {q * scale + 1.0f, shared, 1.0f - q * scale, 0.0f},
        {q / scale + 1.0f, shared, 1.0f - q / scale, 0.0f},
        2u};
}

/* The power stage (gp100_clean_stage_block) bends sooner while the note is loud, and the level is evened out after it. */
static float stage_drive(float envelope)
{
    return envelope * 2.0f + 1.4f;
}

static float stage_level(float drive)
{
    return fmaxf(1.0f / (drive * 3.0f + 1.0f), .1f);
}

static bool controls_valid(uint8_t volume, uint8_t presence, uint8_t output,
                           uint8_t bass, uint8_t middle, uint8_t treble)
{
    return volume <= 99u && presence <= 99u && output <= 99u && bass <= 99u &&
           middle <= 99u && treble <= 99u;
}

__attribute__((cold)) bool gp100_bellman59b_amplifier_reset(
    gp100_bellman59b_amplifier_t *amplifier, uint8_t volume,
    uint8_t presence, uint8_t output, uint8_t bass, uint8_t middle,
    uint8_t treble)
{
    if (amplifier == NULL ||
        !controls_valid(volume, presence, output, bass, middle, treble))
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->volume = amplifier->volume_target = volume_curve(volume);
    amplifier->presence = presence_curve(presence);
    amplifier->presence_scale = presence_scale(amplifier->presence);
    amplifier->output = amplifier->output_target = (float)output * .01f;
    amplifier->bass = amplifier->bass_target = bass_curve(bass);
    amplifier->middle = amplifier->middle_target = (float)middle * .01f;
    amplifier->treble = amplifier->treble_target = (float)treble * .01f;
    amplifier->configured = true;
    return true;
}

bool gp100_bellman59b_amplifier_process(
    gp100_bellman59b_amplifier_t *amplifier, uint8_t volume,
    uint8_t presence, uint8_t output, uint8_t bass, uint8_t middle,
    uint8_t treble, float *audio, size_t frames, bool enabled)
{
    static const bellman59b_coefficients_t input[2] = {
        {{6.68555689f, -8.51430607f, 1.83079243f, 0.f},
         {1.f, -1.30411935f, .30448091f, 0.f},
         2u},
        {{8.51430607f, 3.82515931f, .0000794f, 0.f},
         {1.f, .382216811f, .0000703f, 0.f},
         2u}};
    float presence_target;
    static const bellman59b_coefficients_t envelope = {
        {GP100_ENVELOPE_10_MS_B0, 0.f, 0.f},
        {1.f, GP100_ENVELOPE_10_MS_A1, GP100_ENVELOPE_10_MS_A2},
        2u};
    size_t frame;
    size_t i;
    if (amplifier == NULL || !amplifier->configured ||
        !controls_valid(volume, presence, output, bass, middle, treble) ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u)
        return false;
    amplifier->volume_target = volume_curve(volume);
    amplifier->output_target = (float)output * .01f;
    amplifier->middle_target = (float)middle * .01f;
    amplifier->treble_target = (float)treble * .01f;
    amplifier->bass_target = bass_curve(bass);
    amplifier->presence = presence_curve(presence);
    /* The powf of PRESENCE runs once per block, the glide on its result. */
    presence_target = presence_scale(amplifier->presence);
    for (frame = 0u; frame < frames; ++frame)
    {
        float signal;
        float level;
        amplifier->volume = glide(amplifier->volume, amplifier->volume_target);
        amplifier->bass = glide(amplifier->bass, amplifier->bass_target);
        amplifier->middle = glide(amplifier->middle, amplifier->middle_target);
        amplifier->treble = glide(amplifier->treble, amplifier->treble_target);
        if (!enabled)
            continue;
        signal = audio[frame * 2u] * 1.1f;
        {
            /* The table is read through a pointer GCC cannot see through: with
             * the constants in view it unrolls the loop and fuses the
             * multiply-adds differently. */
            const bellman59b_coefficients_t *table = input;
            __asm__("" : "+r"(table));
            for (i = 0u; i < 2u; ++i)
                signal =
                    filter_unit(&amplifier->input_filter[i], table[i], signal);
        }
        signal = filter(&amplifier->volume_filter,
                        volume_coefficients(amplifier->volume), signal);
        signal = filter(&amplifier->tone_filter,
                        tone_coefficients(amplifier->bass, amplifier->middle,
                                          amplifier->treble),
                        signal);
        level = filter(&amplifier->envelope_filter, envelope, fabsf(signal));
        audio[frame * 2u] = signal;
        audio[frame * 2u + 1u] = stage_drive(level);
    }
    if (enabled)
        gp100_clean_stage_block(&amplifier->power_stage, audio, frames);
    for (frame = 0u; frame < frames; ++frame)
    {
        float signal;
        amplifier->output = glide(amplifier->output, amplifier->output_target);
        amplifier->presence_scale =
            glide(amplifier->presence_scale, presence_target);
        if (!enabled)
            continue;
        signal = audio[frame * 2u] * .15f * stage_level(audio[frame * 2u + 1u]);
        signal = filter(&amplifier->presence_filter,
                        presence_coefficients(amplifier->presence_scale),
                        signal);
        signal *= 61.376f * amplifier->output;
        audio[frame * 2u] = signal;
        audio[frame * 2u + 1u] = signal;
    }
    return true;
}
