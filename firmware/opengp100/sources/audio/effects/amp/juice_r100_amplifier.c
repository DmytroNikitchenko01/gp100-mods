#include "juice_r100_amplifier.h"

#include <math.h>
#include <string.h>

typedef struct coefficients
{
    float b[4];
    float a[4];
    size_t order;
} coefficients_t;

static const uint16_t linear_curve[100] = {
    0,    0,    119,  199,  318,  398,  517,  597,  717,  796,  916,  1035,
    1115, 1235, 1314, 1434, 1513, 1633, 1713, 1832, 1952, 2031, 2151, 2231,
    2350, 2430, 2549, 2629, 2749, 2828, 2948, 3067, 3147, 3266, 3346, 3466,
    3545, 3665, 3745, 3864, 3984, 4063, 4183, 4262, 4382, 4462, 4581, 4661,
    4780, 4860, 4980, 5099, 5179, 5298, 5378, 5498, 5577, 5697, 5776, 5896,
    6015, 6095, 6215, 6294, 6414, 6494, 6613, 6693, 6812, 6892, 7011, 7131,
    7211, 7330, 7410, 7529, 7609, 7729, 7808, 7928, 8047, 8127, 8247, 8326,
    8446, 8525, 8645, 8725, 8844, 8924, 9043, 9163, 9243, 9362, 9442, 9561,
    9641, 9760, 9840, 9960};

static const uint16_t bass_curve[100] = {
    0,    0,    9,    15,   25,   31,   41,   47,   57,   63,   73,   82,
    89,   98,   105,  114,  121,  130,  137,  146,  156,  162,  172,  178,
    188,  194,  204,  211,  221,  227,  237,  247,  254,  265,  272,  282,
    290,  301,  309,  321,  333,  341,  355,  364,  379,  389,  405,  416,
    434,  447,  468,  490,  506,  531,  550,  579,  600,  635,  659,  699,
    743,  775,  826,  863,  924,  967,  1038, 1089, 1171, 1231, 1327, 1433,
    1509, 1633, 1721, 1865, 1968, 2134, 2253, 2445, 2655, 2805, 3046, 3219,
    3496, 3694, 4012, 4239, 4602, 4861, 5276, 5723, 6042, 6550, 6911, 7487,
    7896, 8547, 9008, 9743};

static float curve(const uint16_t *table, uint8_t value)
{
    return (float)table[value] / 10000.f;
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

/* For the tables whose a[0] are 1.f and whose order is 2: no division. */
static float filter_unit(gp100_juice_r100_filter_t *state,
                         coefficients_t coefficients, float input)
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

static gp100_precise_tone_t tone(double bass, double middle, double treble)
{
    double bm = bass * middle;
    double bt = bass * treble;
    double mt = middle * treble;
    double m2 = middle * middle;
    return gp100_precise_tone_unit((gp100_precise_tone_t){
        {bass * .01843456 + middle * .04042724 + treble * .05207505 +
             bm * .7942604 + bt - mt * .05 - m2 * .03971302 + .0009217279,
         mt * .15 - middle * .1144228 - treble * .1520478 - bm * 2.276312 -
             bt * 3. - bass * .01623976 + m2 * .1138156 - .0008119881,
         middle * .1077779 - bass * .01843456 + treble * .1479249 +
             bm * 2.169842 + bt * 3. - mt * .15 - m2 * .1084921 -
             .0009217279,
         bass * .01623976 - middle * .03378234 - treble * .04795219 -
             bm * .6877909 - bt + mt * .05 + m2 * .03438954 + .0008119881},
        {bass * 1.099419 - middle * .013622 + bm * .7942604 -
             m2 * .03971302 + .05721406,
         middle * .03962645 - bass * 3.097225 - bm * 2.276312 +
             m2 * .1138156 - .1567388,
         bass * 2.900581 - middle * .03817288 + bm * 2.169842 -
             m2 * .1084921 + .1427903,
         middle * .01216842 - bass * .9027755 - bm * .6877909 +
             m2 * .03438954 - .0432568}});
}

static bool valid(uint8_t gain, uint8_t master, uint8_t bass, uint8_t middle,
                  uint8_t treble)
{
    return gain <= 99 && master <= 99 && bass <= 99 && middle <= 99 &&
           treble <= 99;
}

static void set_targets(gp100_juice_r100_amplifier_t *amplifier,
                        uint8_t gain, uint8_t master, uint8_t bass,
                        uint8_t middle, uint8_t treble)
{
    amplifier->gain_target = curve(linear_curve, gain);
    amplifier->master_target = curve(linear_curve, master);
    amplifier->bass_target = curve(bass_curve, bass);
    amplifier->middle_target = curve(linear_curve, middle);
    amplifier->treble_target = curve(linear_curve, treble);
}

bool gp100_juice_r100_amplifier_reset(
    gp100_juice_r100_amplifier_t *amplifier, uint8_t gain, uint8_t master,
    uint8_t bass, uint8_t middle, uint8_t treble)
{
    if (!amplifier || !valid(gain, master, bass, middle, treble))
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    set_targets(amplifier, gain, master, bass, middle, treble);
    amplifier->gain = amplifier->gain_target;
    amplifier->master = amplifier->master_target;
    amplifier->bass = amplifier->bass_target;
    amplifier->middle = amplifier->middle_target;
    amplifier->treble = amplifier->treble_target;
    amplifier->configured = true;
    return true;
}

bool gp100_juice_r100_amplifier_process(
    gp100_juice_r100_amplifier_t *amplifier, uint8_t gain, uint8_t master,
    uint8_t bass, uint8_t middle, uint8_t treble, float *audio, size_t frames,
    bool enabled)
{
    static const coefficients_t input[3] = {
        {{.3892711997f, -.7767999768f, .3875307143f, 0.f},
         {1.f, -1.981898785f, .9820443988f, 0.f},
         2},
        {{.7767999768f, -.5849732757f, .03305919841f, 0.f},
         {1.f, -.4771570861f, .0186362993f, 0.f},
         2},
        {{.7767999768f, .4037587941f, .02768459916f, 0.f},
         {1.f, -.9290854931f, .1270388067f, 0.f},
         2}};
    gp100_precise_tone_t block_tone;
    gp100_precise_tone_t tone_ramp;
    bool tone_moves;
    size_t frame;
    size_t i;

    if (!amplifier || !amplifier->configured ||
        !valid(gain, master, bass, middle, treble) || (frames && !audio) ||
        frames > SIZE_MAX / 2)
        return false;
    set_targets(amplifier, gain, master, bass, middle, treble);
    block_tone = tone(amplifier->bass, amplifier->middle, amplifier->treble);
    tone_moves = frames && (amplifier->bass != amplifier->bass_target || amplifier->middle != amplifier->middle_target ||
                            amplifier->treble != amplifier->treble_target);
    if (tone_moves)
    {
        gp100_precise_tone_t next;
        amplifier->bass = glide_block(amplifier->bass, amplifier->bass_target, frames);
        amplifier->middle = glide_block(amplifier->middle, amplifier->middle_target, frames);
        amplifier->treble = glide_block(amplifier->treble, amplifier->treble_target, frames);
        next = tone(amplifier->bass, amplifier->middle, amplifier->treble);
        tone_ramp = gp100_precise_tone_ramp(&block_tone, &next, frames);
    }
    for (frame = 0; frame < frames; ++frame)
    {
        float sample;

        amplifier->gain = glide(amplifier->gain, amplifier->gain_target);
        amplifier->master = glide(amplifier->master, amplifier->master_target);
        if (!enabled)
            continue;
        if (tone_moves)
            gp100_precise_tone_add(&block_tone, &tone_ramp);

        sample = audio[frame * 2] * 49.f * amplifier->gain;
        {
            /* The table is read through a pointer GCC cannot see through: with
             * the constants in view it unrolls the loop and fuses the
             * multiply-adds differently. */
            const coefficients_t *table = input;
            __asm__("" : "+r"(table));
            for (i = 0; i < 3; ++i)
                sample =
                    filter_unit(&amplifier->input_filter[i], table[i], sample);
        }
        sample = gp100_smooth_tube_process(&amplifier->tube, 1.f / .06552f, .9842f, .064f, .03f, sample);
        sample =
            gp100_precise_tone_process(&amplifier->tone_filter, &block_tone, 3u, sample);
        sample *= amplifier->master * 1.353f * 1.16f;
        audio[frame * 2] = sample;
        audio[frame * 2 + 1] = sample;
    }
    return true;
}
