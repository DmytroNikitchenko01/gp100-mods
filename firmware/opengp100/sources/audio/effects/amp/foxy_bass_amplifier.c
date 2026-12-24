#include "foxy_bass_amplifier.h"

#include "audio/effects/taper_curves.h"
#include <math.h>
#include <string.h>
typedef struct coefficients
{
    float b[4], a[4];
    size_t order;
} coefficients_t;
static const uint16_t bass_curve[100] = {
    100,  10,   21,   28,   39,   47,   58,   66,   77,   84,   96,   107,
    114,  126,  133,  144,  152,  163,  171,  182,  193,  201,  212,  219,
    231,  238,  250,  257,  269,  276,  288,  300,  308,  319,  328,  340,
    348,  360,  369,  382,  395,  404,  418,  428,  443,  453,  469,  480,
    498,  510,  529,  549,  564,  586,  602,  628,  646,  674,  695,  728,
    763,  788,  829,  858,  905,  938,  992,  1031, 1093, 1137, 1209, 1287,
    1343, 1433, 1497, 1601, 1675, 1794, 1879, 2016, 2165, 2271, 2441, 2562,
    2757, 2896, 3117, 3275, 3528, 3707, 3994, 4303, 4523, 4873, 5121, 5517,
    5797, 6242, 6558, 7059};
static float cv(const uint16_t *t, uint8_t v)
{
    return (float)t[v] / 10000.f;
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
static float filter(gp100_foxy_bass_filter_t *s, coefficients_t c, float x)
{
    float y = c.b[0] * x;
    size_t i;
    for (i = 0; i < c.order; i++)
        y += c.b[i + 1] * s->x[i];
    for (i = 0; i < c.order; i++)
        y -= c.a[i + 1] * s->y[i];
    y /= c.a[0];
    if (c.order > 2u)
    {
        s->x[2] = s->x[1];
        s->y[2] = s->y[1];
    }
    if (c.order > 1u)
    {
        s->x[1] = s->x[0];
        s->y[1] = s->y[0];
    }
    s->x[0] = x;
    s->y[0] = y;
    return y;
}
static coefficients_t tone(float b, float t)
{
    float b2 = b * b, bt = b * t, b2t = b2 * t;
    return (coefficients_t){
        {b2t * .9911131f - t * .00103443f - bt - b * .1387753f +
             b2 * .1388379f - .0001355619f,
         b * .3545216f + t * .001029112f + bt * 3.002054f - b2t * 2.973339f -
             b2 * .3545611f + .00008918025f,
         t * .00103443f - b * .2973145f - bt * 3.004097f + b2t * 2.973339f +
             b2 * .2972518f + .0001355619f,
         b * .08156816f - t * .001029112f + bt * 1.002043f - b2t * .9911131f -
             b2 * .08152867f - .00008918025f},
        {b2 * 1.354693f - b * 1.365533f - .001404556f,
         -b2 * 3.552642f + b * 3.583798f + .0008825223f,
         b2 * 3.045849f - b * 3.074651f + .001402145f,
         -b2 * .8478995f + b * .8563906f - .0008849338f},
        3};
}
static bool valid(uint8_t v, uint8_t b, uint8_t t)
{
    return v <= 99 && b <= 99 && t <= 99;
}
bool gp100_foxy_bass_amplifier_reset(gp100_foxy_bass_amplifier_t *a,
                                          uint8_t v, uint8_t b, uint8_t t)
{
    if (!a || !valid(v, b, t))
        return false;
    memset(a, 0, sizeof(*a));
    a->volume = a->volume_target = cv(gp100_taper_linear, v);
    a->bass = a->bass_target = cv(bass_curve, b) * .9f;
    a->treble = a->treble_target = cv(gp100_taper_linear, t);
    a->configured = true;
    return true;
}
bool gp100_foxy_bass_amplifier_process(gp100_foxy_bass_amplifier_t *a,
                                            uint8_t v, uint8_t b, uint8_t t,
                                            float *x, size_t frames,
                                            bool enabled)
{
    static const coefficients_t in[2] = {
        {{.731082499f, -1.334223151f, .6036581993f, 0},
         {1, -1.830879211f, .831715405f, 0},
         2},
        {{1.334223151f, .2823829949f, .03215700015f, 0},
         {1, .2000547051f, .03097309917f, 0},
         2}};
    size_t n;
    if (!a || !a->configured || !valid(v, b, t) || (frames && !x) ||
        frames > SIZE_MAX / 2)
        return false;
    a->volume_target = cv(gp100_taper_linear, v);
    a->bass_target = cv(bass_curve, b) * .9f;
    a->treble_target = cv(gp100_taper_linear, t);
    for (n = 0; n < frames; n++)
    {
        float y;
        a->volume = glide(a->volume, a->volume_target);
        a->bass = glide(a->bass, a->bass_target);
        a->treble = glide(a->treble, a->treble_target);
        if (!enabled)
            continue;
        y = filter(&a->input[0], in[0], x[n * 2]);
        y = filter(&a->input[1], in[1], y);
        y = filter(&a->tone, tone(a->bass, a->treble), y);
        y *= a->volume * 50.f * .1549f * .9f * .35f;
        x[n * 2] = y;
        x[n * 2 + 1] = y;
    }
    return true;
}
