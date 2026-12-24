#include "classic_bass_amplifier.h"

#include <math.h>
#include <string.h>

typedef struct coefficients
{
    double b[5];
    double a[5];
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

static const uint16_t treble_curve[100] = {
    6000, 6031, 6078, 6109, 6156, 6188, 6235, 6266, 6313, 6345, 6392, 6439,
    6470, 6517, 6549, 6596, 6627, 6674, 6705, 6752, 6800, 6831, 6878, 6909,
    6956, 6988, 7035, 7066, 7113, 7145, 7192, 7239, 7270, 7317, 7349, 7396,
    7427, 7474, 7505, 7552, 7600, 7631, 7678, 7709, 7756, 7788, 7835, 7866,
    7913, 7945, 7992, 8039, 8070, 8117, 8149, 8196, 8227, 8274, 8305, 8352,
    8400, 8431, 8478, 8509, 8556, 8588, 8635, 8666, 8713, 8745, 8792, 8839,
    8870, 8917, 8949, 8996, 9027, 9074, 9105, 9152, 9200, 9231, 9278, 9309,
    9356, 9388, 9435, 9466, 9513, 9545, 9592, 9639, 9670, 9717, 9749, 9796,
    9827, 9874, 9905, 9952};

static const uint16_t middle_curve[100] = {
    2000, 2054, 2137, 2192, 2274, 2329, 2411, 2466, 2549, 2603, 2686, 2768,
    2823, 2905, 2960, 3043, 3098, 3180, 3235, 3317, 3400, 3454, 3537, 3592,
    3674, 3729, 3811, 3866, 3949, 4003, 4086, 4168, 4223, 4305, 4360, 4443,
    4498, 4580, 4635, 4717, 4800, 4854, 4937, 4992, 5074, 5129, 5211, 5266,
    5349, 5403, 5486, 5568, 5623, 5705, 5760, 5843, 5898, 5980, 6035, 6117,
    6200, 6254, 6337, 6392, 6474, 6529, 6611, 6666, 6749, 6803, 6886, 6968,
    7023, 7105, 7160, 7243, 7298, 7380, 7435, 7517, 7600, 7654, 7737, 7792,
    7874, 7929, 8011, 8066, 8149, 8203, 8286, 8368, 8423, 8505, 8560, 8643,
    8698, 8780, 8835, 8917};

static float curve(const uint16_t *table, uint8_t value)
{
    return (float)table[value] / 10000.0f;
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

/* The same glide for the tone knobs, whose filters are redone every eighth
 * sample while a knob moves. */
static float glide_eight(float current, float target)
{
    float next = current + (target - current) * (8.f / 1024.f);
    return fabsf(target - current) < 1e-5f || next == current ? target : next;
}

/* In double: the poles of the tone stages lie so close to zero frequency that
 * a turned knob made the rounding of a float audible as a rustle. The order is
 * an argument, a constant in every call, so that the loops unroll. */
static inline __attribute__((always_inline)) float filter(
    gp100_classic_bass_filter_t *state,
    const coefficients_t *coefficients, size_t order, float input)
{
    double output = coefficients->b[0] * (double)input;
    size_t i;
    for (i = 0; i < order; ++i)
        output += coefficients->b[i + 1] * state->x[i];
    for (i = 0; i < order; ++i)
        output -= coefficients->a[i + 1] * state->y[i];
    if (order > 3u)
    {
        state->x[3] = state->x[2];
        state->y[3] = state->y[2];
    }
    if (order > 2u)
    {
        state->x[2] = state->x[1];
        state->y[2] = state->y[1];
    }
    if (order > 1u)
    {
        state->x[1] = state->x[0];
        state->y[1] = state->y[0];
    }
    state->x[0] = input;
    state->y[0] = output;
    return (float)output;
}

/* a[0] = 1, so that filter() need not divide: a double division is slow. */
static coefficients_t normalized(coefficients_t coefficients)
{
    const double scale = 1. / coefficients.a[0];
    size_t i;
    for (i = 0; i < 5u; ++i)
    {
        coefficients.b[i] *= scale;
        coefficients.a[i] *= scale;
    }
    return coefficients;
}

static coefficients_t bass_treble(double bass, double treble)
{
    double b2 = bass * bass;
    double t2 = treble * treble;
    double b2t = b2 * treble;
    double b2t2 = b2 * t2;
    double bt2 = bass * t2;
    double bt = bass * treble;
    return (coefficients_t){
        {b2t2 * .3576554 - b2t * .9901497 - b2 * .02409363 -
             bt2 * .3613248 + bt + bass * .02433339 - t2 * .0003900035 +
             treble * .001103502 + .00002684688,
         -b2t2 * 1.395564 + b2t * 3.700135 + b2 * .04146739 +
             bt2 * 1.402506 - bt * 3.717679 - bass * .04141089 +
             t2 * .0007712624 - treble * .001957108 + .000006487288,
         b2t2 * 2.04076 - b2t * 5.175523 + b2 * .00629268 - bt2 * 2.040363 +
             bt * 5.173539 - bass * .006711057 + t2 * .000008744472 -
             treble * .0002460999 - .0000471047,
         -b2t2 * 1.32545 + b2t * 3.211241 - b2 * .04146739 +
             bt2 * 1.318508 - bt * 3.193696 + bass * .04142014 -
             t2 * .0007712624 + treble * .001957108 - .000006283743,
         b2t2 * .322598 - b2t * .7457028 + b2 * .01780095 - bt2 * .3193261 +
             bt * .7378357 - bass * .01761308 + t2 * .000381259 -
             treble * .0008574026 + .00002046137},
        {b2t2 * 3.93421 - b2t * 4.788359 - b2 * .8198744 - bt2 * 3.972387 +
             bt * 4.834825 + bass * .8278304 - t2 * .004488776 +
             treble * .005463326 + .0009300925,
         -b2t2 * 15.35121 + b2t * 16.97578 + b2 * 2.613023 +
             bt2 * 15.42756 - bt * 17.05214 - bass * 2.623247 +
             t2 * .008483887 - treble * .008376708 - .00110217,
         b2t2 * 22.44836 - b2t * 22.36464 - b2 * 3.073154 - bt2 * 22.44836 +
             bt * 22.34806 + bass * 3.068397 + t2 * .0004936652 -
             treble * .002335586 - .0005811207,
         -b2t2 * 14.57994 + b2t * 12.95537 + b2 * 1.577338 +
             bt2 * 14.50359 - bt * 12.87902 - bass * 1.567114 -
             t2 * .008483887 + treble * .008376708 + .001113661,
         b2t2 * 3.548578 - b2t * 2.778153 - b2 * .2973329 - bt2 * 3.510401 +
             bt * 2.748264 + bass * .2941341 + t2 * .003995111 -
             treble * .00312774 - .0003374807},
        4};
}

static coefficients_t treble_stage(double treble)
{
    double t2 = treble * treble;
    double p = t2 * .9986679 - treble * 1.797602;
    double n = -t2 * .9986679 + treble * 1.797602;
    return (coefficients_t){
        {p - 2.077986, n + 5.148375, n - 4.968615, p + 1.898225, 0.},
        {t2 + treble - 4.080757,
         -t2 * .9973358 - treble * .9973358 + 7.144371,
         -t2 - treble - 2.967052,
         t2 * .9973358 + treble * .9973358 - .09897823, 0.},
        3};
}

static coefficients_t middle_stage(double middle, uint8_t range)
{
    double m2 = middle * middle;
    double p;
    double n;
    if (range == 0)
    {
        p = m2 * .9986679 - middle * 1.567909;
        n = -m2 * .9986679 + middle * 1.567909;
        return (coefficients_t){
            {p - 7.535523, n + 22.5064, n - 22.41253, p + 7.441649, 0.},
            {m2 - middle * .53 - 8.015575,
             -m2 * .9973358 + middle * .528588 + 22.98507,
             middle * .53 - m2 - 21.93249,
             m2 * .9973358 - middle * .528588 + 6.962975, 0.},
            3};
    }
    if (range <= 2)
    {
        p = m2 * .9986679 - middle * 1.587882;
        n = -m2 * .9986679 + middle * 1.587882;
        if (range == 1)
            return (coefficients_t){
                {p - 7.549914, n + 22.50799, n - 22.39814, p + 7.44006,
                 0.},
                {m2 - middle * .49 - 8.069984,
                 -m2 * .9973358 + middle * .4886946 + 23.02652,
                 middle * .49 - m2 - 21.87811,
                 m2 * .9973358 - middle * .4886946 + 6.921495, 0.},
                3};
        return (coefficients_t){
            {p - 7.568272, n + 22.48963, n - 22.37978, p + 7.458419, 0.},
            {m2 - middle * .49 - 8.088367,
             -m2 * .9973358 + middle * .4886946 + 23.00808,
             middle * .49 - m2 - 21.85983,
             m2 * .9973358 - middle * .4886946 + 6.939829, 0.},
            3};
    }
    p = m2 * .9986679 - middle * 1.797602;
    n = -m2 * .9986679 + middle * 1.797602;
    if (range == 3)
        return (coefficients_t){
            {p - 5.445598, n + 15.87396, n - 15.6942, p + 5.265838, 0.},
            {m2 - 6.452862, 16.87795 - m2 * .9973358, -m2 - 14.68732,
             m2 * .9973358 + 4.261478, 0.},
            3};
    return (coefficients_t){
        {p - 1.927015, n + 5.299346, n - 5.119585, p + 1.747255, 0.},
        {m2 + middle - 3.929586,
         -m2 * .9973358 - middle * .9973358 + 7.295945,
         -m2 - middle - 3.117418,
         m2 * .9973358 + middle * .9973358 - .2497471, 0.},
        3};
}

static bool valid(uint8_t gain, uint8_t bass, uint8_t middle,
                  uint8_t middle_range, uint8_t treble, uint8_t master)
{
    return gain <= 99 && bass <= 99 && middle <= 99 && middle_range <= 4 &&
           treble <= 99 && master <= 99;
}

bool gp100_classic_bass_amplifier_reset(
    gp100_classic_bass_amplifier_t *amplifier, uint8_t gain, uint8_t bass,
    uint8_t middle, uint8_t middle_range, uint8_t treble, uint8_t master)
{
    if (!amplifier || !valid(gain, bass, middle, middle_range, treble, master))
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->gain = amplifier->gain_target = curve(linear_curve, gain);
    amplifier->master = amplifier->master_target = curve(linear_curve, master);
    amplifier->bass = curve(linear_curve, bass);
    amplifier->treble = curve(linear_curve, treble);
    amplifier->treble_voice = curve(treble_curve, treble);
    amplifier->middle = curve(middle_curve, middle);
    amplifier->configured = true;
    return true;
}

bool gp100_classic_bass_amplifier_process(
    gp100_classic_bass_amplifier_t *amplifier, uint8_t gain, uint8_t bass,
    uint8_t middle, uint8_t middle_range, uint8_t treble, uint8_t master,
    float *audio, size_t frames, bool enabled)
{
    static const coefficients_t input[2] = {
        {{.7322989106f, -1.171834350f, .4405593872f, 0, 0},
         {1, -1.814524055f, .8153988719f, 0, 0},
         2},
        {{1.132598758f, -1.171834350f, .2271219939f, 0, 0},
         {1, -.8842405081f, .1811192036f, 0, 0},
         2}};
    coefficients_t bt;
    coefficients_t ts;
    coefficients_t ms;
    size_t frame;
    const float bass_target = bass <= 99 ? curve(linear_curve, bass) : 0.f;
    const float treble_target =
        treble <= 99 ? curve(linear_curve, treble) : 0.f;
    const float treble_voice_target =
        treble <= 99 ? curve(treble_curve, treble) : 0.f;
    const float middle_target =
        middle <= 99 ? curve(middle_curve, middle) : 0.f;
    if (!amplifier || !amplifier->configured ||
        !valid(gain, bass, middle, middle_range, treble, master) ||
        (frames && !audio) || frames > SIZE_MAX / 2)
        return false;
    amplifier->gain_target = curve(linear_curve, gain);
    amplifier->master_target = curve(linear_curve, master);
    if (!enabled)
    {
        amplifier->bass = bass_target;
        amplifier->treble = treble_target;
        amplifier->treble_voice = treble_voice_target;
        amplifier->middle = middle_target;
    }
    bt = normalized(bass_treble(amplifier->bass, amplifier->treble));
    ts = normalized(treble_stage(amplifier->treble_voice));
    ms = normalized(middle_stage(amplifier->middle, middle_range));
    for (frame = 0; frame < frames; ++frame)
    {
        float sample;
        amplifier->gain = glide(amplifier->gain, amplifier->gain_target);
        amplifier->master = glide(amplifier->master, amplifier->master_target);
        if (!enabled)
            continue;
        if (frame % 8u == 0u &&
            (amplifier->bass != bass_target ||
             amplifier->treble != treble_target ||
             amplifier->treble_voice != treble_voice_target ||
             amplifier->middle != middle_target))
        {
            amplifier->bass = glide_eight(amplifier->bass, bass_target);
            amplifier->treble =
                glide_eight(amplifier->treble, treble_target);
            amplifier->treble_voice =
                glide_eight(amplifier->treble_voice, treble_voice_target);
            amplifier->middle =
                glide_eight(amplifier->middle, middle_target);
            bt = normalized(bass_treble(amplifier->bass, amplifier->treble));
            ts = normalized(treble_stage(amplifier->treble_voice));
            ms = normalized(middle_stage(amplifier->middle, middle_range));
        }
        sample = audio[frame * 2] * 70.f * amplifier->gain;
        sample = filter(&amplifier->input_filter[0], &input[0], 2, sample);
        sample = filter(&amplifier->input_filter[1], &input[1], 2, sample);
        sample = filter(&amplifier->bass_treble_filter, &bt, 4, sample);
        sample = filter(&amplifier->treble_filter, &ts, 3, sample);
        sample = filter(&amplifier->middle_filter, &ms, 3, sample);
        sample *= amplifier->master * .3f * .35f * 3.f;
        audio[frame * 2] = sample;
        audio[frame * 2 + 1] = sample;
    }
    return true;
}
