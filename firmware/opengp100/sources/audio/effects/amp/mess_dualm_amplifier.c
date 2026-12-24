#include "mess_dualm_amplifier.h"
#include <math.h>
#include <string.h>
typedef struct coefficients
{
    float b[4], a[4];
    size_t order;
} coefficients_t;
static const uint16_t gain_curve[100] = {
    0,    0,    0,    0,    1,    3,    6,    8,    13,   17,   25,   34,
    41,   53,   62,   77,   89,   107,  121,  143,  168,  186,  214,  235,
    267,  291,  328,  354,  396,  425,  471,  521,  555,  610,  647,  707,
    748,  813,  858,  928,  1001, 1052, 1131, 1186, 1271, 1330, 1420, 1483,
    1580, 1647, 1750, 1857, 1930, 2043, 2121, 2241, 2323, 2449, 2536, 2669,
    2807, 2901, 3045, 3143, 3295, 3398, 3557, 3665, 3830, 3943, 4117, 4294,
    4415, 4601, 4727, 4920, 5051, 5251, 5388, 5596, 5810, 5955, 6176, 6326,
    6556, 6712, 6949, 7110, 7357, 7523, 7778, 8037, 8213, 8481, 8663, 8940,
    9127, 9413, 9606, 9900};
static const uint16_t bass_curve[100] = {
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

static float filter(gp100_mess_dualm_filter_t *s, coefficients_t c,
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
static gp100_precise_tone_t tone(double b, double m, double t)
{
    double m2 = m * m, bm = b * m, bt = b * t, mt = m * t;
    return gp100_precise_tone_unit((gp100_precise_tone_t){
        {b * .01742849 + m * .01703656 + t * .02614062 + bm * .6685962 +
             bt - mt * .025 - m2 * .01671491 + .0004357122,
         mt * .075 - m * .04859208 - t * .07612695 - bm * 1.932426 -
             bt * 3. - b * .01576493 + m2 * .04831065 - .0003941233,
         m * .04615493 - b * .01742849 + t * .07385938 + bm * 1.859063 +
             bt * 3. - mt * .075 - m2 * .04647658 - .0004357122,
         b * .01576493 - m * .01459941 - t * .02387305 - bm * .5952336 -
             bt + mt * .025 + m2 * .01488084 + .0003941233},
        {b * 1.084122 - m * .009630778 + bm * .6685962 - m2 * .01671491 +
             .02831974,
         m * .02807525 - b * 3.082458 - bm * 1.932426 + m2 * .04831065 -
             .07811142,
         b * 2.915878 - m * .02717773 + bm * 1.859063 - m2 * .04647658 +
             .07168208,
         m * .008733256 - b * .9175417 - bm * .5952336 + m2 * .01488084 -
             .02188675}});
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
static const gp100_clip_curve_t first_curve = GP100_CLIP_CURVE(1.5f, 20.f, 0.f);
static const gp100_clip_curve_t second_curve = GP100_CLIP_CURVE(4.f, 3.f, 0.f);

static bool valid(uint8_t g, uint8_t p, uint8_t o, uint8_t b, uint8_t m,
                  uint8_t t)
{
    return g <= 99 && p <= 99 && o <= 99 && b <= 99 && m <= 99 && t <= 99;
}
static void targets(gp100_mess_dualm_amplifier_t *a, uint8_t g, uint8_t p,
                    uint8_t o, uint8_t b, uint8_t m, uint8_t t)
{
    a->gain_target = curve(gain_curve, g);
    a->presence_target = p * .01f;
    a->master_target = o * .01f;
    a->bass_target = curve(bass_curve, b);
    a->middle_target = m * .01f;
    a->treble_target = t * .01f;
}
bool gp100_mess_dualm_amplifier_reset(gp100_mess_dualm_amplifier_t *a,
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
bool gp100_mess_dualm_amplifier_process(
    gp100_mess_dualm_amplifier_t *a, uint8_t g, uint8_t p, uint8_t o,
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
    gp100_precise_tone_t block_tone;
    gp100_precise_tone_t tone_ramp;
    bool tone_moves;
    size_t n;
    coefficients_t block_presence;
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
        x = filter(&a->gain_filter, gain_voicing(a->gain), x * a->gain);
        x = filter(&a->anti_alias_filter, aa, x);
        x = gp100_fine_clip_stage_process(&a->clip_stage[0], &first_curve, x) * .1f;
        x = gp100_precise_tone_process(&a->tone_filter, &block_tone, 3u, x) *
            .8f * a->master;
        x = gp100_fine_clip_stage_process(&a->clip_stage[1], &second_curve, x);
        x = filter(&a->presence_filter, block_presence, x);
        x *= .21f * .0832f * 4.f;
        audio[n * 2] = x;
        audio[n * 2 + 1] = x;
    }
    return true;
}
