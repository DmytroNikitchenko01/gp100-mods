#include "ev51_amplifier.h"

#include "audio/effects/taper_curves.h"

#include <math.h>
#include <string.h>

typedef struct coefficients
{
    float b[4], a[4];
    size_t order;
} coefficients_t;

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
static float filter(gp100_ev51_filter_t *state, coefficients_t c,
                    float input)
{
    float output = c.b[0] * input;
    size_t i;
    for (i = 0; i < c.order; i++)
        output += c.b[i + 1] * state->x[i] - c.a[i + 1] * state->y[i];
    output /= c.a[0];
    for (i = c.order; i > 1; i--)
    {
        state->x[i - 1] = state->x[i - 2];
        state->y[i - 1] = state->y[i - 2];
    }
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static coefficients_t gain_voicing(float gain)
{
    float q = gain * gain;
    return (coefficients_t){{q * .9761978f - gain * .9834938f,
                             q * -1.930508f + gain * 1.930508f,
                             q * .95431f - gain * .9470141f, 0},
                            {q - gain * .9841319f - .02346054f,
                             q * -1.929974f + gain * 1.93033f - .0009487656f,
                             q * .9310415f - gain * .9465538f + .02251178f, 0},
                            2};
}

static coefficients_t tone(float b, float m, float t)
{
    float m2 = m * m, t2 = t * t;
    float bm2 = b * .1014992f * m2, bm2x3 = b * .3044976f * m2;
    float bm = b * .1969085f * m, bmx3 = b * .5907254f * m;
    return (coefficients_t){
        {b * .01183339f + m * .01629275f + t * .01246949f + b * m +
             b * .7403759f * t + m * .0009027631f * t - b * .5154639f * m2 -
             m2 * .01286072f * t - m2 * .0161512f + .0001911234f,
         b * 1.480112f * m2 - m * .04649754f - t * .03637984f -
             b * 2.871418f * m - b * 2.221128f * t - m * .002429311f * t -
             b * .01050807f + m2 * .03830319f * t + m2 * .04637686f -
             .000169718f,
         m * .04415855f - b * .01183339f + t * .03536235f + b * 2.742836f * m +
             b * 2.221128f * t + m * .002150333f * t - b * 1.413833f * m2 -
             m2 * .03802421f * t - m2 * .0443001f - .0001911234f,
         b * .01050807f - m * .01395376f - t * .01145201f - b * .8714181f * m -
             b * .7403759f * t - m * .000623785f * t + b * .4491846f * m2 +
             m2 * .01258175f * t + m2 * .01407445f + .000169718f},
        {b * .8119448f + m * .01791989f + t * .003388399f + b * 1.040402f * m +
             b * .2012445f * t + m * .003107928f * t - b * .5362899f * m2 -
             b * .1871235f * t2 - m * .003438779f * t2 - m2 * .006299886f * t -
             m2 * .03068772f - t2 * .003150153f + m2 * .00639549f * t2 +
             bm2 * t2 + b * .1751506f * m * t - bm * t2 -
             b * .09028381f * m2 * t + .01366612f,
         b * 1.539069f * m2 - m * .05082379f - t * .009340443f -
             b * 2.985793f * m - b * .5711179f * t - m * .008643621f * t -
             b * 2.29124f + b * .5573115f * t2 + m * .01018103f * t2 +
             m2 * .01781978f * t + m2 * .0875284f + t2 * .009127739f -
             m2 * .01911672f * t2 - bm2x3 * t2 - b * .4949299f * m * t +
             bmx3 * t2 + b * .2551185f * m2 * t - .0374711f,
         b * 2.14956f + m * .0479761f + t * .008569783f + b * 2.850509f * m +
             b * .5391313f * t + m * .007984988f * t - b * 1.469335f * m2 -
             b * .5532523f * t2 - m * .01004573f * t2 - m2 * .01675099f * t -
             m2 * .08304011f - t2 * .008807807f + m2 * .01904698f * t2 +
             bm2x3 * t2 + b * .4644081f * m * t - bmx3 * t2 -
             b * .2393856f * m2 * t + .03416663f,
         b * .4665556f * m2 - m * .01507221f - t * .002617295f -
             b * .9051179f * m - b * .169258f * t - m * .002449295f * t -
             b * .670262f + b * .1830644f * t2 + m * .003303475f * t2 +
             m2 * .005231101f * t + m2 * .02619943f + t2 * .002830221f -
             m2 * .006325745f * t2 - bm2 * t2 - b * .1446288f * m * t +
             bm * t2 + b * .07455091f * m2 * t - .01035984f},
        3};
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
    if (p == 0)
        p = .01f;
    return (presence_gains_t){powf(10, p * 5.f / 20.f), powf(10, p * -1.f / 20.f)};
}

static coefficients_t presence(presence_gains_t gains)
{
    float hi, lo, k, hf, hr, lf, lr, p0, p1, q0, q1, r0, r1, d;
    hi = gains.hi;
    lo = gains.lo;
    k = tanf(.03561896458f);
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
static const gp100_clip_curve_t clip_curve = GP100_CLIP_CURVE(6.f, .5f, .17f);

static bool valid(uint8_t g, uint8_t o, uint8_t b, uint8_t m, uint8_t t,
                  uint8_t p)
{
    return g <= 99 && o <= 99 && b <= 99 && m <= 99 && t <= 99 && p <= 99;
}
static void targets(gp100_ev51_amplifier_t *a, uint8_t g, uint8_t o,
                    uint8_t b, uint8_t m, uint8_t t, uint8_t p)
{
    a->gain_target = curve(gp100_taper_2_5, g);
    a->master_target = o * .01f;
    a->bass_target = curve(gp100_taper_2_5, b);
    a->middle_target = curve(gp100_taper_2_5, m);
    a->treble_target = t * .01f;
    a->presence_target = curve(gp100_taper_fourth, p);
}

bool gp100_ev51_amplifier_reset(gp100_ev51_amplifier_t *a, uint8_t g,
                                     uint8_t o, uint8_t b, uint8_t m, uint8_t t,
                                     uint8_t p)
{
    if (!a || !valid(g, o, b, m, t, p))
        return false;
    memset(a, 0, sizeof(*a));
    targets(a, g, o, b, m, t, p);
    a->gain = a->gain_target;
    a->master = a->master_target;
    a->bass = a->bass_target;
    a->middle = a->middle_target;
    a->treble = a->treble_target;
    a->presence = a->presence_target;
    a->configured = true;
    return true;
}

bool gp100_ev51_amplifier_process(gp100_ev51_amplifier_t *a,
                                       uint8_t g, uint8_t o, uint8_t b,
                                       uint8_t m, uint8_t t, uint8_t p,
                                       float *audio, size_t frames,
                                       bool enabled)
{
    static const coefficients_t in = {
        {13.27170277f, -25.71873283f, 12.44883537f, 0},
        {1, -1.905202746f, .9086843729f, 0},
        2};
    static const coefficients_t voice = {
        {25.71873283f, 17.0326786f, 4.284955502f, 0},
        {1, -.6983562112f, .04672899842f, 0},
        2};
    static const coefficients_t aa = {
        {.008551993378f, .01710398676f, .008551993378f, 0},
        {1.130241454f, -1.965792026f, .869758546f, 0},
        2};
    size_t n;
    coefficients_t block_presence;
    presence_gains_t gains;
    if (!a || !a->configured || !valid(g, o, b, m, t, p) ||
        (frames && !audio) || frames > SIZE_MAX / 2)
        return false;
    targets(a, g, o, b, m, t, p);
    gains = presence_gains(a->presence_target);
    block_presence = presence(gains);
    for (n = 0; n < frames; n++)
    {
        float x;
        a->gain = glide(a->gain, a->gain_target);
        a->master = glide(a->master, a->master_target);
        a->bass = glide(a->bass, a->bass_target);
        a->middle = glide(a->middle, a->middle_target);
        a->treble = glide(a->treble, a->treble_target);
        if (!enabled)
            continue;
        a->presence = a->presence_target;
        x = filter(&a->input_filter, in, audio[n * 2]);
        x = filter(&a->voicing_filter, voice, x);
        x = filter(&a->gain_filter, gain_voicing(a->gain), x);
        x = filter(&a->anti_alias_filter, aa, x);
        x = gp100_clip_stage_process(&a->clip_stage, &clip_curve, x);
        x = filter(&a->tone_filter, tone(a->bass, a->middle, a->treble), x);
        x *= 3.f * a->master;
        x = filter(&a->presence_filter, block_presence, x);
        x *= .4f * .1549f * 10.f;
        audio[n * 2] = x;
        audio[n * 2 + 1] = x;
    }
    return true;
}
