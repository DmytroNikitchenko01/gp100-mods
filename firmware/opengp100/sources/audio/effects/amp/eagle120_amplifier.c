#include "eagle120_amplifier.h"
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

static float filter(gp100_eagle120_filter_t *s, coefficients_t c, float x)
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
    double t2 = t * t, m2 = m * m;
    return gp100_precise_tone_unit((gp100_precise_tone_t){
        {b * .01506004 + m * .01105262 + t * .02075923 + b * .5470032 * m +
             b * t - m * .02 * t - m2 * .01094006 + .0003012008,
         m * .06 * t - m * .03125409 - t * .06075394 - b * 1.558067 * m -
             b * 3. * t - b * .01292279 + m2 * .03116134 - .0002584557,
         m * .02938993 - b * .01506004 + t * .05924077 + b * 1.475125 * m +
             b * 3. * t - m * .06 * t - m2 * .02950249 - .0003012008,
         b * .01292279 - m * .009188467 - t * .01924606 - b * .4640607 * m -
             b * t + m * .02 * t + m2 * .009281213 + .0002584557},
        {b * 1.119877 - m * .006468749 + t * .05735517 + b * .7674272 * m +
             b * 2.763697 * t - m * .03523414 * t - b * 2.527413 * t2 +
             m * .02846678 * t2 - m2 * .0193091 * t - m2 * .01534854 -
             t2 * .05244634 + m2 * .0212766 * t2 + b * .9654549 * m * t -
             b * 1.06383 * m * t2 + .02323004,
         m * .01827124 - b * 3.116217 - t * .1568696 - b * 2.178293 * m -
             b * 7.758459 * t + m * .1007305 * t + b * 7.527413 * t2 -
             m * .08591358 * t2 + m2 * .05386229 * t + m2 * .04356586 +
             t2 * .1524331 - m2 * .06382979 * t2 - b * 2.693114 * m * t +
             b * 3.191489 * m * t2 - .06300451,
         b * 2.880133 - m * .0170887 + t * .1426474 + b * 2.0547 * m +
             b * 7.236303 * t - m * .09565948 * t - b * 7.472587 * t2 +
             m * .08642684 * t2 - m2 * .04979729 * t - m2 * .04109401 -
             t2 * .1475537 + m2 * .06382979 * t2 + b * 2.489864 * m * t -
             b * 3.191489 * m * t2 + .05677118,
         m * .005286202 - b * .8837728 - t * .04312783 - b * .6438347 * m -
             b * 2.241541 * t + m * .03016315 * t + b * 2.472587 * t2 -
             m * .02898003 * t2 + m2 * .01524409 * t + m2 * .01287669 +
             t2 * .04756689 - m2 * .0212766 * t2 - b * .7622047 * m * t +
             b * 1.06383 * m * t2 - .01699426}});
}
/* The powf of the presence filter, apart from its coefficients so that the sample loop can compute it once per
 * block (PRESENCE does not glide). */
static float presence_gain(float p)
{
    if (p == 0)
        p = .01f;
    return powf(10, (p * 12.f - 6.f) / 20.f);
}

static coefficients_t presence(float g)
{
    float ka, kb, gf, gr, u = 1.f, p0, p1, q0, q1, r0, r1, d;
    ka = tanf(.1424758583f);
    kb = tanf(.005699034315f);
    gf = 2 / (g + 1);
    gr = 2 / (1 / g + 1);
    p0 = ka + gf;
    p1 = ka - gf;
    q0 = ka + gr;
    q1 = ka - gr;
    r0 = kb + u;
    r1 = kb - u;
    d = p0 * r0;
    return (coefficients_t){
        {q0 * r1 / d, (q0 * (kb + u) + q1 * r1) / d, q1 * (kb + u) / d, 0},
        {1, (p0 * r1 + p1 * r0) / d, p1 * r1 / d, 0},
        2};
}
static const gp100_clip_curve_t clip_curve = GP100_CLIP_CURVE(2.9f, 1.f, .03f);

static bool valid(uint8_t g, uint8_t p, uint8_t o, uint8_t b, uint8_t m,
                  uint8_t t)
{
    return g <= 99 && p <= 99 && o <= 99 && b <= 99 && m <= 99 && t <= 99;
}
static void targets(gp100_eagle120_amplifier_t *a, uint8_t g, uint8_t p,
                    uint8_t o, uint8_t b, uint8_t m, uint8_t t)
{
    a->gain_target = curve(gain_curve, g);
    a->presence_target = p * .01f;
    a->master_target = o * .01f;
    a->bass_target = curve(gain_curve, b);
    a->middle_target = m * .01f;
    a->treble_target = t * .01f;
}
bool gp100_eagle120_amplifier_reset(gp100_eagle120_amplifier_t *a,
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
bool gp100_eagle120_amplifier_process(gp100_eagle120_amplifier_t *a,
                                           uint8_t g, uint8_t p, uint8_t o,
                                           uint8_t b, uint8_t m, uint8_t t,
                                           float *audio, size_t frames,
                                           bool enabled)
{
    static const coefficients_t in = {
        {3776.152588f, -7508.197266f, 3732.237305f, 0},
        {1, -1.940287232f, .9413198829f, 0},
        2};
    static const coefficients_t aa = {
        {.03138384071f, .06276768142f, .03138384071f, 0},
        {1.246609321f, -1.874464637f, .7533906795f, 0},
        2};
    gp100_precise_tone_t block_tone;
    gp100_precise_tone_t tone_ramp;
    bool tone_moves;
    size_t n;
    coefficients_t block_presence;
    float presence_g;
    if (!a || !a->configured || !valid(g, p, o, b, m, t) ||
        (frames && !audio) || frames > SIZE_MAX / 2)
        return false;
    targets(a, g, p, o, b, m, t);
    presence_g = presence_gain(a->presence_target);
    block_presence = presence(presence_g);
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
        x = filter(&a->gain_filter, gain_voicing(a->gain), x);
        x = filter(&a->anti_alias_filter, aa, x) * .5f * a->gain;
        x = gp100_fine_clip_stage_process(&a->clip_stage, &clip_curve, x);
        x = gp100_precise_tone_process(&a->tone_filter, &block_tone, 3u, x) *
            4.f * a->master;
        x = filter(&a->presence_filter, block_presence, x);
        x *= .65f * .7499f * 2.5f * .5f;
        audio[n * 2] = x;
        audio[n * 2 + 1] = x;
    }
    return true;
}
