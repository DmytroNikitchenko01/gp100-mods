#include "mess4_ld_amplifier.h"
#include <math.h>
#include <string.h>

typedef struct coefficients
{
    float b[4], a[4];
    size_t order;
} coefficients_t;
static const uint16_t gain_curve[100] = {
    0,    0,    1,    4,    10,   15,   26,   35,   51,   63,   84,   107,
    124,  152,  172,  205,  229,  266,  293,  335,  381,  412,  462,  497,
    552,  590,  650,  691,  755,  800,  869,  941,  990,  1067, 1120, 1201,
    1257, 1343, 1402, 1493, 1587, 1651, 1750, 1817, 1920, 1991, 2099, 2172,
    2285, 2362, 2480, 2600, 2682, 2807, 2892, 3022, 3111, 3245, 3337, 3476,
    3619, 3715, 3862, 3962, 4114, 4217, 4373, 4479, 4641, 4750, 4916, 5085,
    5200, 5373, 5491, 5669, 5790, 5973, 6097, 6285, 6476, 6605, 6801, 6933,
    7133, 7269, 7474, 7612, 7822, 7964, 8179, 8396, 8543, 8765, 8915, 9142,
    9295, 9527, 9683, 9920};
static const uint16_t treble_curve[100] = {
    0,    0,    0,    0,    0,    0,    1,    2,    3,    5,    7,    11,
    13,   18,   22,   29,   34,   43,   50,   61,   74,   83,   99,   111,
    129,  143,  165,  181,  207,  226,  256,  288,  311,  348,  374,  416,
    445,  492,  525,  577,  632,  671,  732,  774,  841,  888,  961,  1012,
    1092, 1148, 1235, 1326, 1389, 1487, 1555, 1661, 1735, 1849, 1927, 2050,
    2177, 2264, 2400, 2494, 2639, 2738, 2892, 2998, 3162, 3274, 3447, 3626,
    3749, 3939, 4069, 4269, 4406, 4617, 4761, 4983, 5212, 5368, 5609, 5773,
    6025, 6197, 6461, 6642, 6918, 7107, 7397, 7694, 7896, 8207, 8418, 8742,
    8962, 9299, 9529, 9881};
static float curve(const uint16_t *t, uint8_t v)
{
    return (float)t[v] * .0001f;
}
static float glide(float c, float t)
{
    /* 1/1024 of the distance per sample (23 ms); lands when a step no
     * longer moves it. */
    float distance = t - c;
    float next;
    if (fabsf(distance) < 1e-6f)
        return t;
    next = c + distance * (1.f / 1024.f);
    return next == c ? t : next;
}
/* The glide of a whole block in one step, for coefficients that are computed once per block. */
static float glide_block(float current, float target, size_t frames)
{
    float next = current + (target - current) * fminf((float)frames * (1.f / 1024.f), 1.f);
    return next == current || fabsf(target - next) < 1e-6f ? target : next;
}

static float filter(gp100_mess4_ld_filter_t *s, coefficients_t c, float x)
{
    float y = c.b[0] * x;
    size_t i;
    for (i = 0; i < c.order; i++)
        y += c.b[i + 1] * s->x[i] - c.a[i + 1] * s->y[i];
    y /= c.a[0];
    for (i = c.order; i > 1; i--)
    {
        s->x[i - 1] = s->x[i - 2];
        s->y[i - 1] = s->y[i - 2];
    }
    s->x[0] = x;
    s->y[0] = y;
    return y;
}
static gp100_precise_tone_t tone(double b, double m, double t)
{
    double t2 = t * t;
    return gp100_precise_tone_unit((gp100_precise_tone_t){
        {b * .004269454 + m * .0002243567 + t * .001419534 +
             b * .1581859 * m + b * t,
         b * -.00339205 - m * .0001728065 - t * .001417346 -
             b * .4381859 * m - b * 3.0 * t,
         b * .4018141 * m - m * .0002243567 - t * .001419534 -
             b * .004269454 + b * 3.0 * t,
         b * .00339205 + m * .0001728065 + t * .001417346 -
             b * .1218141 * m - b * t},
        {b * 1.186095 + m * .0002411271 + t * .0004192614 +
             b * .1700134 * m + b * .2957091 * t + m * .00002769849 * t -
             b * .2506031 * t2 - m * .00003546099 * t2 - t2 * .0003548834 +
             b * .01952381 * m * t - b * .025 * m * t2 + .001677046,
         b * .7506031 * t2 - m * .0001844008 - t * .0002898592 -
             b * .4700093 * m - b * .7954908 * t - m * .0000148547 * t -
             b * 3.185088 + m * .00003546099 * t2 + t2 * .0003543364 -
             b * .04952381 * m * t + b * .075 * m * t2 - .001159437,
         b * 2.813906 - m * .0002411192 - t * .0004190629 +
             b * .4299866 * m + b * .7042909 * t - m * .00002769849 * t -
             b * .7493969 * t2 + m * .00003546099 * t2 + t2 * .0003548834 +
             b * .04047619 * m * t - b * .075 * m * t2 - .001676252,
         m * .0001844088 - b * .814912 + t * .0002900577 -
             b * .1299907 * m - b * .2045092 * t + m * .0000148547 * t +
             b * .2493969 * t2 - m * .00003546099 * t2 - t2 * .0003543364 -
             b * .01047619 * m * t + b * .025 * m * t2 + .001160231}});
}
/* The powf of the presence filter, apart from its coefficients so that the sample loop can compute them once per
 * block (PRESENCE does not glide). */
typedef struct presence_gains
{
    float hi;
    float lo;
} presence_gains_t;

static presence_gains_t presence_gains(float p)
{
    return (presence_gains_t){powf(10, p * 10.f / 20.f), 1.f};
}

static coefficients_t presence(presence_gains_t gains)
{
    float hi, lo, k, hf, hr, lf, lr, p0, p1, q0, q1, r0, r1, d;
    hi = gains.hi;
    lo = gains.lo;
    k = tanf(.5699034333f);
    hf = 2 / (hi + 1);
    hr = 2 / (1 / hi + 1);
    lf = 2 / (lo + 1);
    lr = 2 / (1 / lo + 1);
    p0 = k + hf;
    p1 = k - hf;
    q0 = k * lr + 1;
    q1 = k * lr - 1;
    r0 = k * lf + 1;
    r1 = k * lf - 1;
    d = p0 * r0;
    return (coefficients_t){{(k + hr) * q1 / d,
                             ((k + hr) * q0 + (k - hr) * q1) / d,
                             (k - hr) * q0 / d, 0},
                            {1, (p0 * r1 + p1 * r0) / d, p1 * r1 / d, 0},
                            2};
}
static const gp100_clip_curve_t clip_curve = GP100_CLIP_CURVE(7.25f, 1.5f, .1f);

static bool valid(uint8_t g, uint8_t p, uint8_t o, uint8_t b, uint8_t m,
                  uint8_t t)
{
    return g <= 99 && p <= 99 && o <= 99 && b <= 99 && m <= 99 && t <= 99;
}
static void targets(gp100_mess4_ld_amplifier_t *a, uint8_t g, uint8_t p,
                    uint8_t o, uint8_t b, uint8_t m, uint8_t t)
{
    a->gain_target = curve(gain_curve, g);
    a->presence_target = p * .01f;
    a->master_target = o * .01f;
    a->bass_target = curve(treble_curve, b);
    a->middle_target = curve(treble_curve, m);
    a->treble_target = curve(treble_curve, t) * .95f + .05f;
}
bool gp100_mess4_ld_amplifier_reset(gp100_mess4_ld_amplifier_t *a,
                                         uint8_t g, uint8_t p, uint8_t o,
                                         uint8_t b, uint8_t m, uint8_t t)
{
    if (!a || !valid(g, p, o, b, m, t))
        return false;
    memset(a, 0, sizeof(*a));
    targets(a, g, p, o, b, m, t);
    a->gain = a->gain_target;
    a->presence = a->presence_target;
    a->master = a->master_target;
    a->bass = a->bass_target;
    a->middle = a->middle_target;
    a->treble = a->treble_target;
    a->configured = true;
    return true;
}
bool gp100_mess4_ld_amplifier_process(gp100_mess4_ld_amplifier_t *a,
                                           uint8_t g, uint8_t p, uint8_t o,
                                           uint8_t b, uint8_t m, uint8_t t,
                                           float *audio, size_t frames,
                                           bool enabled)
{
    static const coefficients_t in = {
        {2465.733154f, -4912.225098f, 2446.551758f, 0},
        {1, -1.956368804f, .9569137096f, 0},
        2};
    static const coefficients_t aa = {
        {.01137500272f, .02275000544f, .01137500272f, 0},
        {1.149993395f, -1.954499989f, .8500066053f, 0},
        2};
    size_t n;
    coefficients_t block_presence;
    gp100_precise_tone_t block_tone;
    gp100_precise_tone_t tone_ramp;
    bool tone_moves;
    presence_gains_t gains;
    if (!a || !a->configured || !valid(g, p, o, b, m, t) ||
        (frames && !audio) || frames > SIZE_MAX / 2)
        return false;
    targets(a, g, p, o, b, m, t);
    gains = presence_gains(a->presence_target);
    block_presence = presence(gains);
    block_tone = tone(a->bass, a->middle, a->treble);
    tone_moves = frames && (a->bass != a->bass_target || a->middle != a->middle_target ||
                            a->treble != a->treble_target);
    if (tone_moves)
    {
        gp100_precise_tone_t next;
        a->bass = glide_block(a->bass, a->bass_target, frames);
        a->middle = glide_block(a->middle, a->middle_target, frames);
        a->treble = glide_block(a->treble, a->treble_target, frames);
        next = tone(a->bass, a->middle, a->treble);
        tone_ramp = gp100_precise_tone_ramp(&block_tone, &next, frames);
    }
    for (n = 0; n < frames; n++)
    {
        float x;
        a->gain = glide(a->gain, a->gain_target);
        a->master = glide(a->master, a->master_target);
        if (!enabled)
            continue;
        if (tone_moves)
            gp100_precise_tone_add(&block_tone, &tone_ramp);
        a->presence = a->presence_target;
        x = filter(&a->input_filter, in, audio[n * 2]);
        x = filter(&a->anti_alias_filter, aa, x);
        x = gp100_precise_tone_process(&a->tone_filter, &block_tone, 3u, x);
        x = gp100_clip_stage_process(&a->clip_stage, &clip_curve, x * a->gain);
        /* No tone stack after the last stage to block what an uneven curve leaves at 0 Hz. */
        x -= a->direct_current;
        a->direct_current += x * (1.f / 877.f);
        x *= 5.f * a->master;
        x = filter(&a->presence_filter, block_presence, x);
        x *= 25.f * .005f;
        audio[n * 2] = x;
        audio[n * 2 + 1] = x;
    }
    return true;
}
