#include "mess_dualv_amplifier.h"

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
static float filter(gp100_mess_dualv_filter_t *s, coefficients_t c,
                    float x)
{
    float y = c.b[0] * x;
    size_t i;
    for (i = 0; i < c.order; i++)
        y += c.b[i + 1] * s->x[i] - c.a[i + 1] * s->y[i];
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
static coefficients_t gain_voicing(float g)
{
    float q;
    if (g < .3f)
        g = .3f;
    q = g * g;
    return (coefficients_t){
        {q * .5380433f - g * .5441436f, q * -.526879f + g * .5206522f,
         q * -.5380433f + g * .5438904f, q * .526879f - g * .5209054f},
        {q - g * .9947544f - .01652161f,
         q * -1.871518f + g * 1.871956f - .001895662f,
         q * .7658116f - g * .7710572f + .01613695f,
         q * .1057066f - g * .1061443f + .001511003f},
        3};
}
static coefficients_t tone(float b, float m, float t)
{
    float m2 = m * m, bm = b * m, bt = b * t, mt = m * t;
    return (coefficients_t){
        {b * .01771808f + m * .01736307f + t * .02614062f + bm * .6813673f +
             bt - mt * .025f - m2 * .01703418f + .000442952f,
         mt * .075f - m * .04890412f - t * .07612695f - bm * 1.945197f -
             bt * 3.f - b * .01547534f + m2 * .04862993f - .0003868835f,
         m * .04582842f - b * .01771808f + t * .07385938f + bm * 1.846292f +
             bt * 3.f - mt * .075f - m2 * .04615731f - .000442952f,
         b * .01547534f - m * .01428737f - t * .02387305f - bm * .5824625f -
             bt + mt * .025f + m2 * .01456156f + .0003868835f},
        {b * 1.108421f - m * .009904502f + bm * .6813673f - m2 * .01703418f +
             .02895461f,
         m * .02836346f - b * 3.106178f - bm * 1.945197f + m2 * .04862993f -
             .07867671f,
         b * 2.891579f - m * .02690401f + bm * 1.846292f - m2 * .04615731f +
             .07104787f,
         m * .008445053f - b * .8938217f - bm * .5824625f + m2 * .01456156f -
             .02132081f},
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
    return (presence_gains_t){powf(10, p * 8.f / 20.f), powf(10, -p / 20.f)};
}

static coefficients_t presence(presence_gains_t gains)
{
    float hi = gains.hi, lo = gains.lo,
          kh = tanf(.07123792917f), kl = tanf(.00712379301f);
    float hf = 2 / (hi + 1), hr = 2 / (1 / hi + 1), lf = 2 / (lo + 1),
          lr = 2 / (1 / lo + 1);
    float p0 = kh + hf, p1 = kh - hf, q0 = kl * lr + 1, q1 = kl * lr - 1,
          r0 = kl * lf + 1, r1 = kl * lf - 1, d = p0 * r0;
    return (coefficients_t){{(kh + hr) * q1 / d,
                             ((kh + hr) * q0 + (kh - hr) * q1) / d,
                             (kh - hr) * q0 / d, 0},
                            {1, (p0 * r1 + p1 * r0) / d, p1 * r1 / d, 0},
                            2};
}
static const gp100_clip_curve_t first_curve = GP100_CLIP_CURVE(1.f, 25.f, 0.f);
static const gp100_clip_curve_t second_curve = GP100_CLIP_CURVE(1.5f, 3.f, -.25f);

static bool valid(uint8_t g, uint8_t p, uint8_t o, uint8_t b, uint8_t m,
                  uint8_t t)
{
    return g <= 99 && p <= 99 && o <= 99 && b <= 99 && m <= 99 && t <= 99;
}
static void targets(gp100_mess_dualv_amplifier_t *a, uint8_t g, uint8_t p,
                    uint8_t o, uint8_t b, uint8_t m, uint8_t t)
{
    a->gain_target = curve(gp100_taper_2_5, g);
    a->presence_target = p * .01f;
    a->master_target = o * .01f;
    a->bass_target = curve(gp100_taper_cube, b);
    a->middle_target = m * .01f;
    a->treble_target = t * .01f;
}
bool gp100_mess_dualv_amplifier_reset(gp100_mess_dualv_amplifier_t *a,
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
bool gp100_mess_dualv_amplifier_process(
    gp100_mess_dualv_amplifier_t *a, uint8_t g, uint8_t p, uint8_t o,
    uint8_t b, uint8_t m, uint8_t t, float *audio, size_t frames, bool enabled)
{
    static const coefficients_t in = {
        {3776.152588f, -7508.197266f, 3732.237305f, 0},
        {1, -1.940287232f, .9413198829f, 0},
        2};
    static const coefficients_t aa = {
        {.03138384071f, .06276768143f, .03138384071f, 0},
        {1.246609321f, -1.874464637f, .7533906794f, 0},
        2};
    size_t n;
    coefficients_t block_presence;
    presence_gains_t gains;
    if (!a || !a->configured || !valid(g, p, o, b, m, t) ||
        (frames && !audio) || frames > SIZE_MAX / 2)
        return false;
    targets(a, g, p, o, b, m, t);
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
        x = filter(&a->gain_filter, gain_voicing(a->gain), x * a->gain);
        x = filter(&a->anti_alias_filter, aa, x);
        x = gp100_clip_stage_process(&a->clip_stage[0], &first_curve, x) * .1f;
        x = filter(&a->tone_filter, tone(a->bass, a->middle, a->treble), x) *
            .8f * a->master;
        x = gp100_clip_stage_process(&a->clip_stage[1], &second_curve, x);
        /* No tone stack after the last stage to block what an uneven curve leaves at 0 Hz. */
        x -= a->direct_current;
        a->direct_current += x * (1.f / 877.f);
        x = filter(&a->presence_filter, block_presence, x);
        x *= .35f * .0794f * 9.f * .8f;
        audio[n * 2] = x;
        audio[n * 2 + 1] = x;
    }
    return true;
}
