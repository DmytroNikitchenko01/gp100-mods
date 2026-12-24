#include "knights_od_amplifier.h"

#include "audio/effects/taper_curves.h"

#include <math.h>
#include <string.h>

typedef struct knights_coefficients
{
    float b[4], a[4];
    size_t order;
} knights_coefficients_t;

static float curve(const uint16_t table[100], uint8_t value)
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

/* filter() for the tables whose a[0] are 1.f and whose order is 2: no
 * division (x / 1.f == x) and the two-entry shift. */
static float filter_unit(gp100_knights_od_filter_t *state,
                         knights_coefficients_t c, float input)
{
    float output = c.b[0] * input;
    size_t i;
    for (i = 0u; i < c.order; ++i)
        output += c.b[i + 1u] * state->x[i] - c.a[i + 1u] * state->y[i];
    state->x[1] = state->x[0];
    state->y[1] = state->y[0];
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static float filter(gp100_knights_od_filter_t *state,
                    knights_coefficients_t c, float input)
{
    float output = c.b[0] * input;
    size_t i;
    for (i = 0u; i < c.order; ++i)
        output += c.b[i + 1u] * state->x[i] - c.a[i + 1u] * state->y[i];
    output /= c.a[0];
    if (c.order > 2u)
    {
        state->x[2] = state->x[1];
        state->y[2] = state->y[1];
    }
    if (c.order > 1u)
    {
        state->x[1] = state->x[0];
        state->y[1] = state->y[0];
    }
    state->x[0] = input;
    state->y[0] = output;
    return output;
}

static knights_coefficients_t tone_coefficients(float bass, float middle,
                                                float treble)
{
    float t2 = treble * treble, m2 = middle * middle;
    float bm = bass * middle, bt = bass * treble, mt = middle * treble;
    return (knights_coefficients_t){
        {bass * .01405697f + middle * .009279359f + treble * .02103462f +
             bm * .4546138f + bt - mt * .02f - m2 * .009092276f + .0002811394f,
         mt * .06f - middle * .02460941f - treble * .06102681f -
             bm * 1.224667f - bt * 3.f - bass * .01047075f + m2 * .02449335f -
             .0002094149f,
         middle * .02152278f - bass * .01405697f + treble * .05896538f +
             bm * 1.085493f + bt * 3.f - mt * .06f - m2 * .02170986f -
             .0002811394f,
         bass * .01047075f - middle * .006192725f - treble * .01897319f -
             bm * .3154397f - bt + mt * .02f + m2 * .006308793f + .0002094149f},
        {bass * 3.92096f - middle * .04605681f + treble * .02605508f +
             bm * 1.538889f + bt * 1.238905f - mt * .01906963f -
             bass * t2 * 1.007579f + middle * t2 * .01396607f -
             m2 * treble * .005428353f - m2 * .03077779f - t2 * .0211862f +
             m2 * t2 * .005882353f + bm * treble * .2714177f -
             bass * middle * t2 * .2941176f + .08242429f,
         middle * .1198008f - bass * 10.18019f - treble * .06549041f -
             bm * 4.135553f - bt * 3.23539f + mt * .05101231f +
             bass * t2 * 3.007579f - middle * t2 * .04220137f +
             m2 * treble * .0135567f + m2 * .08271105f + t2 * .06117839f -
             m2 * t2 * .01764706f - bm * treble * .6778348f +
             bass * middle * t2 * .8823529f - .2060584f,
         bass * 8.624511f - middle * .1009728f + treble * .05394858f +
             bm * 3.655082f + bt * 2.761095f - mt * .04467368f -
             bass * t2 * 2.992421f + middle * t2 * .04250452f -
             m2 * treble * .01082833f - m2 * .07310165f - t2 * .0588138f +
             m2 * t2 * .01764706f + bm * treble * .5414166f -
             bass * middle * t2 * .8823529f + .1684966f,
         middle * .02722884f - bass * 2.365245f - treble * .01450593f -
             bm * 1.058419f - bt * .7646104f + mt * .01273101f +
             bass * t2 * .9924212f - middle * t2 * .01426922f +
             m2 * treble * .002699989f + m2 * .02116839f + t2 * .01882161f -
             m2 * t2 * .005882353f - bm * treble * .1349995f +
             bass * middle * t2 * .2941176f - .04483886f},
        3u};
}

static const gp100_clip_curve_t clip_curve = GP100_CLIP_CURVE(4.f, 1.f, 0.f);

bool gp100_knights_od_amplifier_reset(gp100_knights_od_amplifier_t *a,
                                           uint8_t gain, uint8_t bass,
                                           uint8_t middle, uint8_t treble,
                                           uint8_t volume)
{
    if (a == NULL || gain > 99u || volume > 99u || bass > 99u || middle > 99u ||
        treble > 99u)
        return false;
    memset(a, 0, sizeof(*a));
    a->gain = a->gain_target = curve(gp100_taper_square, gain);
    a->volume = a->volume_target = (float)volume * .01f;
    a->bass = a->bass_target = curve(gp100_taper_cube, bass);
    a->middle = a->middle_target = curve(gp100_taper_square, middle);
    a->treble = a->treble_target = (float)treble * .01f;
    a->configured = true;
    return true;
}

bool gp100_knights_od_amplifier_process(
    gp100_knights_od_amplifier_t *a, uint8_t gain, uint8_t bass,
    uint8_t middle, uint8_t treble, uint8_t volume, float *audio, size_t frames,
    bool enabled)
{
    static const knights_coefficients_t input[2] = {
        {{6.542626858f, -11.83955479f, 5.299405575f, 0.f},
         {1.f, -1.80830586f, .8094068766f, 0.f},
         2u},
        {{11.83955479f, 4.231464863f, .0000008f, 0.f},
         {1.f, .3139070868f, .0000001f, 0.f},
         2u}};
    static const knights_coefficients_t preamp = {
        {-.1931689978f, .5635647774f, -.5478926897f, .1774969995f},
        {-.2197078913f, .5891178846f, -.5213549137f, .1519425809f},
        3u};
    static const knights_coefficients_t anti_alias = {
        {.01137500272f, .02275000545f, .01137500272f, 0.f},
        {1.149993395f, -1.954499989f, .8500066052f, 0.f},
        2u};
    size_t n, i;
    if (a == NULL || !a->configured || gain > 99u || volume > 99u ||
        bass > 99u || middle > 99u || treble > 99u ||
        (frames && audio == NULL) || frames > SIZE_MAX / 2u)
        return false;
    a->gain_target = curve(gp100_taper_square, gain);
    a->volume_target = (float)volume * .01f;
    a->bass_target = curve(gp100_taper_cube, bass);
    a->middle_target = curve(gp100_taper_square, middle);
    a->treble_target = (float)treble * .01f;
    for (n = 0u; n < frames; ++n)
    {
        float signal;
        a->gain = glide(a->gain, a->gain_target);
        a->volume = glide(a->volume, a->volume_target);
        a->bass = glide(a->bass, a->bass_target);
        a->middle = glide(a->middle, a->middle_target);
        a->treble = glide(a->treble, a->treble_target);
        if (!enabled)
            continue;
        signal = audio[n * 2u];
        {
            /* The table is read through a pointer GCC cannot see through: with
             * the constants in view it unrolls the loop and fuses the
             * multiply-adds differently. */
            const knights_coefficients_t *table = input;
            __asm__("" : "+r"(table));
            for (i = 0u; i < 2u; ++i)
                signal = filter_unit(&a->input_filter[i], table[i], signal);
        }
        signal = filter(&a->preamp_filter, preamp, signal * 5.f * a->gain);
        signal = filter(&a->anti_alias_filter, anti_alias, signal);
        signal = gp100_clip_stage_process(&a->clip_stage, &clip_curve, signal);
        signal =
            filter(&a->tone_filter,
                   tone_coefficients(a->bass, a->middle, a->treble), signal);
        signal *= a->volume * 9.f * .1288f * 6.f * 1.2f * 1.1f;
        audio[n * 2u] = signal;
        audio[n * 2u + 1u] = signal;
    }
    return true;
}
