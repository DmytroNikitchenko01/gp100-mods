#include "mini_bass_amplifier.h"

#include "audio/dsp/power_curve_internal.h"
#include <math.h>
#include <string.h>
typedef struct coefficients
{
    float b[5], a[5];
    size_t order;
} coefficients_t;
static const float fir[40] = {
    -.0011f, -.0007f, .0001f,  .0015f,  .0032f,  .0048f,  .0053f,  .0034f,
    -.0016f, -.0092f, -.0175f, -.0233f, -.0227f, -.0123f, .0097f,  .0421f,
    .0807f,  .1193f,  .1504f,  .1678f,  .1678f,  .1504f,  .1193f,  .0807f,
    .0421f,  .0097f,  -.0123f, -.0227f, -.0233f, -.0175f, -.0092f, -.0016f,
    .0034f,  .0053f,  .0048f,  .0032f,  .0015f,  .0001f,  -.0007f, -.0011f};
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

static float filter(gp100_mini_bass_filter_t *s, coefficients_t c, float x)
{
    float y = c.b[0] * x;
    size_t i;
    for (i = 0; i < c.order; i++)
        y += c.b[i + 1] * s->x[i];
    for (i = 0; i < c.order; i++)
        y -= c.a[i + 1] * s->y[i];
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
static gp100_precise_tone_t tone(double b, double t)
{
    const double b2 = b * b, t2 = t * t, bt = b * t;

    return gp100_precise_tone_unit((gp100_precise_tone_t){
        {b2 * 0.6744701862 * t2 - b2 * 0.989997983 * t - b2 * 0.005994991865
             - b * 0.6813899875 * t2 + bt + b * 0.006055563223
             - t2 * 0.0007354724221 + t * 0.001090748003 + 6.604810096e-06,
         b2 * -2.631768942 * t2 + b2 * 3.784213066 * t + b2 * 0.01087842975
             + b * 2.644859076 * t2 - b * 3.80262208 * t
             - b * 0.01086828019 + t2 * 0.001454454032 - t * 0.002049078001
             + 8.526806141e-07,
         b2 * 3.8484869 * t2 - b2 * 5.420369148 * t + b2 * 0.001060195034
             - b * 3.847737074 * t2 + b * 5.41885519 * t
             - b * 0.001170643955 + t2 * 1.649041042e-05
             - t * 0.0001306275954 - 1.234493993e-05,
         b2 * -2.499546051 * t2 + b2 * 3.44809103 * t - b2 * 0.01087842975
             + b * 2.486455917 * t2 - b * 3.429682016 * t
             + b * 0.01086936984 - t2 * 0.001454454032 + t * 0.002049078001
             - 8.286900766e-07,
         b2 * 0.6083586216 * t2 - b2 * 0.8219370246 * t + b2 * 0.004934796132
             - b * 0.6021884084 * t2 + b * 0.8134486079 * t
             - b * 0.004883829039 + t2 * 0.0007189820171
             - t * 0.0009601201164 + 5.764125035e-06},
        {b2 * 7.99706316 * t2 - b2 * 8.431119919 * t - b2 * 0.3485597074
             - b * 8.074666023 * t2 + b * 8.512934685 * t
             + b * 0.3519422114 - t2 * 0.009094790556 + t * 0.009588428773
             + 0.0003944328055,
         b2 * -31.14772987 * t2 + b2 * 31.9702301 * t + b2 * 1.208724022
             + b * 31.30238914 * t2 - b * 32.12485123 * t - b * 1.214020014
             + t2 * 0.01718411036 - t * 0.01712954044 - 0.0005801385269,
         b2 * 45.46638107 * t2 - b2 * 45.42105865 * t - b2 * 1.562782049
             - b * 45.46583176 * t2 + b * 45.41212082 * t + b * 1.561439991
             + t2 * 0.001005470986 - t * 0.001938172965 - 0.0001772360993,
         b2 * -29.47780991 * t2 + b2 * 28.65530968 * t + b2 * 0.8922603726
             + b * 29.32315063 * t2 - b * 28.50069046 * t
             - b * 0.8869634867 - t2 * 0.01718411036 + t * 0.01712954044
             + 0.0005816012854,
         b2 * 7.162097931 * t2 - b2 * 6.773361206 * t - b2 * 0.1896511018
             - b * 7.085044861 * t2 + b * 6.700489998 * t + b * 0.187610805
             + t2 * 0.008089319803 - t * 0.007650255226 - 0.000215733904}});
}
static coefficients_t volume_filter(float v)
{
    float v2 = v * v;
    return (coefficients_t){
        {v2 - v * 1.002268f, -2.f * v2 + 2.f * v, v2 - v * .9977324f, 0, 0},
        {v2 - v * .9994331f - .002835753f, -2.f * v2 + 2.f * v - .000002570945f,
         v2 - v * 1.000567f + .002833182f, 0, 0},
        2};
}
static float saturate(float x)
{
    float m = fabsf(x);
    float y;
    if (m >= 40.f)
        y = 40.f;
    else
        y = gp100_power_curve(m * .4f) * 40.f;
    return copysignf(y, x);
}
static float nonlinear(gp100_mini_bass_amplifier_t *a, float x)
{
    float step = (x - a->previous) / 4.0f, y = 0, s[4];
    const float *h;
    size_t i;
    for (i = 0; i < 4; i++)
        s[i] = saturate(a->previous + step * (float)i);
    a->previous = x;
    h = gp100_fir40_push_four(&a->nonlinear_history, s);
    for (i = 40; i > 0; i--)
        y += h[i - 1] * fir[i - 1];
    return y;
}
static bool valid(uint8_t v, uint8_t b, uint8_t t)
{
    return v <= 99 && b <= 99 && t <= 99;
}
bool gp100_mini_bass_amplifier_reset(gp100_mini_bass_amplifier_t *a,
                                          uint8_t v, uint8_t b, uint8_t t)
{
    if (!a || !valid(v, b, t))
        return false;
    memset(a, 0, sizeof(*a));
    a->volume = a->volume_target = v * .01f;
    a->bass = a->bass_target = b * .01f;
    a->treble = a->treble_target = t * .01f;
    a->configured = true;
    return true;
}
bool gp100_mini_bass_amplifier_process(gp100_mini_bass_amplifier_t *a,
                                            uint8_t v, uint8_t b, uint8_t t,
                                            float *x, size_t frames,
                                            bool enabled)
{
    static const coefficients_t in = {
        {15.34284592f, 14.39490891f, 1.956452489f, 0, 0},
        {1, .7974165082f, .02852440067f, 0, 0},
        2};
    gp100_precise_tone_t block_tone;
    size_t n;
    if (!a || !a->configured || !valid(v, b, t) || (frames && !x) ||
        frames > SIZE_MAX / 2)
        return false;
    a->volume_target = v * .01f;
    a->bass_target = b * .01f;
    a->treble_target = t * .01f;
    a->bass = glide_block(a->bass, a->bass_target, frames);
    a->treble = glide_block(a->treble, a->treble_target, frames);
    block_tone = tone(a->bass, a->treble);
    for (n = 0; n < frames; n++)
    {
        float y;
        a->volume = glide(a->volume, a->volume_target);
        if (!enabled)
            continue;
        y = filter(&a->input, in, x[n * 2]);
        y = gp100_precise_tone_process(&a->tone, &block_tone, 4u, y);
        y = filter(&a->volume_filter, volume_filter(a->volume), y);
        y = nonlinear(a, y * .5f) * .1047f * .7f * .8f;
        x[n * 2] = y;
        x[n * 2 + 1] = y;
    }
    return true;
}
