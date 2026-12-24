#include "lstar_od_amplifier.h"

#include "audio/effects/taper_curves.h"


#include <math.h>
#include <string.h>

typedef struct lstar_od_coefficients
{
    float b[4];
    float a[4];
    size_t order;
} lstar_od_coefficients_t;

static const uint16_t bass_curve[100] = {
    0,    0,    0,    0,    0,    0,    0,    0,    0,    0,    0,    0,
    0,    1,    1,    1,    2,    3,    4,    5,    7,    8,    10,   12,
    16,   18,   22,   26,   31,   35,   43,   51,   57,   67,   75,   87,
    96,   112,  123,  141,  161,  176,  200,  218,  246,  267,  300,  324,
    362,  389,  434,  482,  516,  571,  610,  673,  717,  788,  838,  918,
    1003, 1064, 1160, 1227, 1334, 1410, 1529, 1612, 1744, 1837, 1983, 2138,
    2247, 2417, 2536, 2724, 2854, 3060, 3203, 3427, 3663, 3828, 4085, 4264,
    4543, 4738, 5041, 5252, 5580, 5808, 6163, 6535, 6792, 7193, 7470, 7902,
    8200, 8663, 8983, 9481};

static float curve(const uint16_t values[100], uint8_t control)
{
    return (float)values[control] * .0001f;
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

static float filter(gp100_lstar_od_filter_t *state,
                    lstar_od_coefficients_t coefficients, float input)
{
    float output = coefficients.b[0] * input;
    size_t i;
    for (i = 0u; i < coefficients.order; ++i)
    {
        output += coefficients.b[i + 1u] * state->x[i] -
                  coefficients.a[i + 1u] * state->y[i];
    }
    output /= coefficients.a[0];
    /* Written out: GCC makes calls of memmove from a loop here. */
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

static lstar_od_coefficients_t tone(float bass, float middle, float treble)
{
    float bass_middle = bass * middle;
    float bass_treble = bass * treble;
    return (lstar_od_coefficients_t){
        {bass * .004269454f + middle * .0002243567f + treble * .001419534f +
             bass_middle * .1581859f + bass_treble,
         bass * -.00339205f - middle * .0001728065f - treble * .001417346f -
             bass_middle * .4381859f - bass_treble * 3.f,
         bass_middle * .4018141f - middle * .0002243567f -
             treble * .001419534f - bass * .004269454f + bass_treble * 3.f,
         bass * .00339205f + middle * .0001728065f + treble * .001417346f -
             bass_middle * .1218141f - bass_treble},
        {bass * 1.185675f + middle * .0002243567f + bass_middle * .1581859f +
             .001677046f,
         bass * -3.184798f - middle * .0001728065f - bass_middle * .4381859f -
             .001159437f,
         bass * 2.814325f - middle * .0002243567f + bass_middle * .4018141f -
             .001676252f,
         middle * .0001728065f - bass * .8152021f - bass_middle * .1218141f +
             .001160231f},
        3u};
}

static lstar_od_coefficients_t gain_voicing(float gain)
{
    float square = gain * gain;
    return (lstar_od_coefficients_t){
        {square - gain * 1.176482f, gain * .9875178f - square, 0.f, 0.f},
        {(square - gain) - .1764822f, (gain - square) - .01248224f, 0.f, 0.f},
        1u};
}

static lstar_od_coefficients_t master_presence(float master, float presence)
{
    float square = master * master;
    return (lstar_od_coefficients_t){
        {master * -.0101231f - master * presence, master * -.02024619f,
         master * presence - master * .0101231f, 0.f},
        {square * 9.45f * presence - presence - master * 9.45f * presence -
             master * .8928571f + square * .8928571f - .0101231f,
         presence * -18.9f * square + presence * 18.9f * master - .02024619f,
         presence + master * .8928571f - master * 9.45f * presence +
             square * 9.45f * presence - square * .8928571f - .0101231f,
         0.f},
        2u};
}

/* The power stage (gp100_clean_stage_block) bends sooner while the note is loud, and the level is evened out after it. */
static float stage_drive(float envelope)
{
    return envelope * 17.f + 5.f;
}

static float stage_level(float drive)
{
    return fmaxf(1.f / (drive * 3.f + 1.f), .04f);
}

static bool valid(uint8_t gain, uint8_t presence, uint8_t master, uint8_t bass,
                  uint8_t middle, uint8_t treble)
{
    return gain <= 99u && presence <= 99u && master <= 99u && bass <= 99u &&
           middle <= 99u && treble <= 99u;
}

static void set_targets(gp100_lstar_od_amplifier_t *amplifier,
                        uint8_t gain, uint8_t presence, uint8_t master,
                        uint8_t bass, uint8_t middle, uint8_t treble)
{
    amplifier->gain_target = curve(gp100_taper_1_5, gain);
    amplifier->presence_target = curve(gp100_taper_cube, presence);
    amplifier->master_target = curve(gp100_taper_2_5, master);
    amplifier->bass_target = curve(bass_curve, bass);
    amplifier->middle_target = (float)middle * .01f;
    amplifier->treble_target = curve(gp100_taper_cube, treble);
}

bool gp100_lstar_od_amplifier_reset(
    gp100_lstar_od_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble)
{
    if (amplifier == NULL ||
        !valid(gain, presence, master, bass, middle, treble))
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    set_targets(amplifier, gain, presence, master, bass, middle, treble);
    amplifier->gain = amplifier->gain_target;
    amplifier->presence = amplifier->presence_target;
    amplifier->master = amplifier->master_target;
    amplifier->bass = amplifier->bass_target;
    amplifier->middle = amplifier->middle_target;
    amplifier->treble = amplifier->treble_target;
    amplifier->configured = true;
    return true;
}

bool gp100_lstar_od_amplifier_process(
    gp100_lstar_od_amplifier_t *amplifier, uint8_t gain, uint8_t presence,
    uint8_t master, uint8_t bass, uint8_t middle, uint8_t treble, float *audio,
    size_t frames, bool enabled)
{
    static const lstar_od_coefficients_t input = {
        {61.19266891f, -114.8033981f, 53.62115097f, 0.f},
        {1.f, -1.874851108f, .8751769066f, 0.f},
        2u};
    static const lstar_od_coefficients_t conditioning = {
        {.002586051356f, -.002586051356f, 0.f, 0.f},
        {.1962451041f, -.1916102469f, 0.f, 0.f},
        1u};
    static const float pole = .9990040064f;
    const lstar_od_coefficients_t envelope_coefficients = {
        {(1.f - pole) * (1.f - pole), 0.f, 0.f, 0.f},
        {1.f, -2.f * pole, pole * pole, 0.f},
        2u};
    size_t n;
    if (amplifier == NULL || !amplifier->configured ||
        !valid(gain, presence, master, bass, middle, treble) ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u)
        return false;
    set_targets(amplifier, gain, presence, master, bass, middle, treble);
    for (n = 0u; n < frames; ++n)
    {
        float signal;
        float envelope;
        amplifier->gain = glide(amplifier->gain, amplifier->gain_target);
        amplifier->presence =
            glide(amplifier->presence, amplifier->presence_target);
        amplifier->master = glide(amplifier->master, amplifier->master_target);
        amplifier->bass = glide(amplifier->bass, amplifier->bass_target);
        amplifier->middle = glide(amplifier->middle, amplifier->middle_target);
        amplifier->treble = glide(amplifier->treble, amplifier->treble_target);
        if (!enabled)
            continue;
        signal = filter(&amplifier->input_filter, input, audio[n * 2u]);
        signal = filter(&amplifier->conditioning_filter, conditioning, signal) *
                 30.f;
        signal =
            filter(&amplifier->tone_filter,
                   tone(amplifier->bass, amplifier->middle, amplifier->treble),
                   signal);
        signal = filter(&amplifier->gain_filter, gain_voicing(amplifier->gain),
                        signal) *
                 25.f;
        signal = filter(&amplifier->master_presence_filter,
                        master_presence(amplifier->master, amplifier->presence),
                        signal);
        envelope = filter(&amplifier->envelope_filter, envelope_coefficients,
                          fabsf(signal));
        audio[n * 2u] = signal;
        audio[n * 2u + 1u] = stage_drive(envelope);
    }
    if (!enabled)
        return true;
    gp100_clean_stage_block(&amplifier->power_stage, audio, frames);
    for (n = 0u; n < frames; ++n)
    {
        const float signal = audio[n * 2u] * .1f * stage_level(audio[n * 2u + 1u]) *
                             130.f * .1585f * 7.f;
        audio[n * 2u] = signal;
        audio[n * 2u + 1u] = signal;
    }
    return true;
}
