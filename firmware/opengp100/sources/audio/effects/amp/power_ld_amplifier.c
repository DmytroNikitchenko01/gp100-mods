#include "power_ld_amplifier.h"

#include "audio/effects/taper_curves.h"
#include <math.h>
#include <string.h>
typedef struct coefficients
{
    float b[4], a[4];
    size_t order;
} coefficients_t;
static const uint16_t presence_curve[100] = {
    0,    0,    738,  1202, 1857, 2268, 2849, 3213, 3725, 4046, 4498, 4917,
    5179, 5546, 5776, 6098, 6299, 6580, 6756, 7001, 7227, 7367, 7563, 7685,
    7855, 7961, 8108, 8199, 8326, 8404, 8514, 8614, 8676, 8762, 8815, 8889,
    8934, 8998, 9037, 9091, 9141, 9172, 9215, 9242, 9279, 9302, 9334, 9354,
    9383, 9400, 9425, 9448, 9463, 9484, 9497, 9516, 9528, 9545, 9556, 9572,
    9587, 9597, 9611, 9620, 9634, 9643, 9656, 9665, 9678, 9686, 9699, 9711,
    9719, 9732, 9740, 9752, 9760, 9772, 9780, 9792, 9804, 9812, 9824, 9832,
    9844, 9852, 9864, 9872, 9884, 9892, 9904, 9916, 9924, 9936, 9944, 9956,
    9964, 9976, 9984, 9996};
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

/* filter() for the tables whose a[0] are 1.f and whose order is 2: no
 * division (x / 1.f == x) and the two-entry shift. */
static float filter_unit(gp100_power_ld_filter_t *s, coefficients_t c, float x)
{
    float y = c.b[0] * x;
    size_t i;
    for (i = 0; i < c.order; i++)
        y += c.b[i + 1] * s->x[i] - c.a[i + 1] * s->y[i];
    s->x[1] = s->x[0];
    s->y[1] = s->y[0];
    s->x[0] = x;
    s->y[0] = y;
    return y;
}

static float filter(gp100_power_ld_filter_t *s, coefficients_t c, float x)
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
static gp100_precise_tone_t tone(double b, double m, double t)
{
    double bm = b * m, bt = b * t, t2 = t * t, mt = m * t, bt2 = b * t2,
          m2 = m * m, mt2 = m * t2, m2t = m2 * t, m2t2 = m2 * t2, bmt = bm * t,
          bmt2 = bm * t2;
    return gp100_precise_tone_unit((gp100_precise_tone_t){
        {b * .01472269 + m * .01078763 + t * .02075923 + bm * .5339114 +
             bt - mt * .02 - m2 * .01067823 + .0002944538,
         mt * .06 - m * .03099541 - t * .06075394 - bm * 1.544975 -
             bt * 3. - b * .01326013 + m2 * .0308995 - .0002652027,
         m * .02965493 - b * .01472269 + t * .05924077 + bm * 1.488216 +
             bt * 3. - mt * .06 - m2 * .02976433 - .0002944538,
         b * .01326013 - m * .009447145 - t * .01924606 - bm * .4771525 -
             bt + mt * .02 + m2 * .009543049 + .0002652027},
        {b * 1.081657 - m * .009887389 + t * .008319645 + bm * .5658874 +
             bt * .4008864 - mt * .00512811 - bt2 * .3772258 +
             mt2 * .004248772 - m2t * .002784255 - m2 * .01131775 -
             t2 * .007827812 + m2t2 * .003175611 + bmt * .1392127 -
             bmt2 * .1587806 + .02244228,
         m * .02848598 - b * 3.080037 - t * .02319508 - bm * 1.636633 -
             bt * 1.146625 + mt * .01490133 + bt2 * 1.123494 -
             mt2 * .01282292 + m2t * .007941448 + m2 * .03273265 +
             t2 * .02275121 - m2t2 * .009526834 - bmt * .3970724 +
             bmt2 * .4763417 - .06230444,
         b * 2.918344 - m * .027282 + t * .02153136 + bm * 1.575643 +
             bt * 1.091651 - mt * .01440825 - bt2 * 1.115312 +
             mt2 * .01289953 - m2t * .007530131 - m2 * .03151287 -
             t2 * .02202293 + m2t2 * .009526834 + bmt * .3765065 -
             bmt2 * .4763417 + .05755844,
         m * .008683408 - b * .9199618 - t * .006655412 - bm * .5048981 -
             bt * .3459122 + mt * .004635036 + bt2 * .3690429 -
             mt2 * .004325378 + m2t * .002372938 + m2 * .01009796 +
             t2 * .007099535 - m2t2 * .003175611 - bmt * .1186469 +
             bmt2 * .1587806 - .01769485}});
}
static coefficients_t presence(float p)
{
    return (coefficients_t){
        {1.035669f - p * .9993705f, p * 1.998741f - 2.063217f,
         1.027547f - p * .9993705f, 0},
        {p - 1.01483f, 2.020228f - p * 1.998741f, p * .998741f - 1.005408f, 0},
        2};
}
static bool valid(uint8_t g, uint8_t p, uint8_t o, uint8_t b, uint8_t m,
                  uint8_t t)
{
    return g <= 99 && p <= 99 && o <= 99 && b <= 99 && m <= 99 && t <= 99;
}
static void targets(gp100_power_ld_amplifier_t *a, uint8_t g, uint8_t p,
                    uint8_t o, uint8_t b, uint8_t m, uint8_t t)
{
    a->gain_target = curve(gp100_taper_linear, g);
    a->presence_target = curve(presence_curve, p);
    a->master_target = curve(gp100_taper_linear, o);
    a->bass_target = curve(gp100_taper_log_b, b);
    a->middle_target = curve(gp100_taper_log_a, m);
    a->treble_target = curve(gp100_taper_linear, t);
}
bool gp100_power_ld_amplifier_reset(gp100_power_ld_amplifier_t *a,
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
bool gp100_power_ld_amplifier_process(gp100_power_ld_amplifier_t *a,
                                           uint8_t g, uint8_t p, uint8_t o,
                                           uint8_t b, uint8_t m, uint8_t t,
                                           float *audio, size_t frames,
                                           bool enabled)
{
    static const coefficients_t in[3] = {
        {{.4827753901f, -.9642000198f, .4814284146f, 0},
         {1, -1.946848631f, .9474908113f, 0},
         2},
        {{.9089884162f, -.9642000198f, .134831205f, 0},
         {1, -1.393601418f, .4417017996f, 0},
         2},
        {{.9642000198f, .3036135137f, .004289200064f, 0},
         {1, -.08632659912f, .0006717999931f, 0},
         2}};
    gp100_precise_tone_t block_tone;
    gp100_precise_tone_t tone_ramp;
    bool tone_moves;
    size_t n, i;
    coefficients_t block_presence;
    if (!a || !a->configured || !valid(g, p, o, b, m, t) ||
        (frames && !audio) || frames > SIZE_MAX / 2)
        return false;
    targets(a, g, p, o, b, m, t);
    a->presence = glide_block(a->presence, a->presence_target, frames);
    block_presence = presence(a->presence);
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
        x = audio[n * 2] * 70.f * a->gain * 4.f;
        {
            /* The table is read through a pointer GCC cannot see through: with
             * the constants in view it unrolls the loop and fuses the
             * multiply-adds differently. */
            const coefficients_t *table = in;
            __asm__("" : "+r"(table));
            for (i = 0; i < 3; i++)
                x = filter_unit(&a->input_filter[i], table[i], x);
        }
        x = gp100_smooth_tube_process(&a->tube, 1.f / .09062f, .8417f, .151f, .11f, x);
        x = gp100_precise_tone_process(&a->tone_filter, &block_tone, 3u, x);
        x = filter(&a->presence_filter, block_presence, x);
        x *= a->master * 2.5f * .1175f * 4.f * 1.6f;
        audio[n * 2] = x;
        audio[n * 2 + 1] = x;
    }
    return true;
}
