#include "juice_r100_amplifier.h"

#include "audio/effects/taper_curves.h"

#include <math.h>
#include <string.h>

typedef struct coefficients
{
    float b[4];
    float a[4];
    size_t order;
} coefficients_t;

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
    amplifier->gain_target = curve(gp100_taper_linear, gain);
    amplifier->master_target = curve(gp100_taper_linear, master);
    amplifier->bass_target = curve(gp100_taper_log_b, bass);
    amplifier->middle_target = curve(gp100_taper_linear, middle);
    amplifier->treble_target = curve(gp100_taper_linear, treble);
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
