#include "mess2c1_amplifier.h"

#include "audio/effects/taper_curves.h"
#include <math.h>
#include <string.h>

typedef struct coefficients
{
    float b[4], a[4];
    size_t order;
} coefficients_t;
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
static float filter(gp100_mess2c1_filter_t *s, coefficients_t c, float x)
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
static coefficients_t gain_voicing(float g)
{
    float q = g * g;
    return (coefficients_t){{q - g * 1.094482f, g * .9055178f - q, 0, 0},
                            {(q - g) - .09448224f, (g - q) - .09448224f, 0, 0},
                            1};
}
static coefficients_t tone(float b, float m, float t)
{
    float t2 = t * t;
    return (coefficients_t){
        {b * .004269454f + m * .0002243567f + t * .001419534f +
             b * .1581859f * m + b * t,
         b * -.00339205f - m * .0001728065f - t * .001417346f -
             b * .4381859f * m - b * 3 * t,
         b * .4018141f * m - m * .0002243567f - t * .001419534f -
             b * .004269454f + b * 3 * t,
         b * .00339205f + m * .0001728065f + t * .001417346f -
             b * .1218141f * m - b * t},
        {b * 1.186095f + m * .0002411271f + t * .0004192614f +
             b * .1700134f * m + b * .2957091f * t + m * .00002769849f * t -
             b * .2506031f * t2 - m * .00003546099f * t2 - t2 * .0003548834f +
             b * .01952381f * m * t - b * .025f * m * t2 + .001677046f,
         b * .7506031f * t2 - m * .0001844008f - t * .0002898592f -
             b * .4700093f * m - b * .7954908f * t - m * .0000148547f * t -
             b * 3.185088f + m * .00003546099f * t2 + t2 * .0003543364f -
             b * .04952381f * m * t + b * .075f * m * t2 - .001159437f,
         b * 2.813906f - m * .0002411192f - t * .0004190629f +
             b * .4299866f * m + b * .7042909f * t - m * .00002769849f * t -
             b * .7493969f * t2 + m * .00003546099f * t2 + t2 * .0003548834f +
             b * .04047619f * m * t - b * .075f * m * t2 - .001676252f,
         m * .0001844088f - b * .814912f + t * .0002900577f -
             b * .1299907f * m - b * .2045092f * t + m * .0000148547f * t +
             b * .2493969f * t2 - m * .00003546099f * t2 - t2 * .0003543364f -
             b * .01047619f * m * t + b * .025f * m * t2 + .001160231f},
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
    return (presence_gains_t){powf(10, p * 10.f / 20.f), powf(10, p / 20.f)};
}

static coefficients_t presence(presence_gains_t gains)
{
    float hi, lo, k, hf, hr, lf, lr, p0, p1, q0, q1, r0, r1, d;
    hi = gains.hi;
    lo = gains.lo;
    k = tanf(.1068568975f);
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
static const gp100_clip_curve_t clip_curve = GP100_CLIP_CURVE(4.5f, 1.3f, .11f);

static bool valid(uint8_t g, uint8_t p, uint8_t o, uint8_t b, uint8_t m,
                  uint8_t t)
{
    return g <= 99 && p <= 99 && o <= 99 && b <= 99 && m <= 99 && t <= 99;
}
static void targets(gp100_mess2c1_amplifier_t *a, uint8_t g, uint8_t p,
                    uint8_t o, uint8_t b, uint8_t m, uint8_t t)
{
    a->gain_target = curve(gp100_taper_square, g);
    a->presence = p * .01f;
    a->master_target = o * .01f;
    a->bass_target = curve(gp100_taper_fourth, b);
    a->middle_target = m * .01f;
    a->treble_target = curve(gp100_taper_cube, t) * .99f + .01f;
}
bool gp100_mess2c1_amplifier_reset(gp100_mess2c1_amplifier_t *a,
                                        uint8_t g, uint8_t p, uint8_t o,
                                        uint8_t b, uint8_t m, uint8_t t)
{
    if (!a || !valid(g, p, o, b, m, t))
        return false;
    memset(a, 0, sizeof(*a));
    targets(a, g, p, o, b, m, t);
    a->gain = a->gain_target;
    a->master = a->master_target;
    a->bass = a->bass_target;
    a->middle = a->middle_target;
    a->treble = a->treble_target;
    a->configured = true;
    return true;
}
bool gp100_mess2c1_amplifier_process(gp100_mess2c1_amplifier_t *a,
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
        {.02016239081f, .04032478163f, .02016239081f, 0},
        {1.198805618f, -1.919350437f, .8011943819f, 0},
        2};
    size_t n;
    coefficients_t block_presence;
    presence_gains_t gains;
    if (!a || !a->configured || !valid(g, p, o, b, m, t) ||
        (frames && !audio) || frames > SIZE_MAX / 2)
        return false;
    targets(a, g, p, o, b, m, t);
    gains = presence_gains(a->presence);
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
        x = filter(&a->input_filter, in, audio[n * 2]);
        x = filter(&a->anti_alias_filter, aa, x);
        x = filter(&a->tone_filter, tone(a->bass, a->middle, a->treble), x);
        x = filter(&a->gain_filter, gain_voicing(a->gain), x);
        x = gp100_clip_stage_process(&a->clip_stage, &clip_curve, x);
        /* No tone stack after the last stage to block what an uneven curve leaves at 0 Hz. */
        x -= a->direct_current;
        a->direct_current += x * (1.f / 877.f);
        x *= a->master;
        x = filter(&a->presence_filter, block_presence, x);
        x *= .3f * .1148f * 9.f;
        audio[n * 2] = x;
        audio[n * 2 + 1] = x;
    }
    return true;
}
