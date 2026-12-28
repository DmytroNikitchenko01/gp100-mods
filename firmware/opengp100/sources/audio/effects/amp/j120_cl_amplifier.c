#include "j120_cl_amplifier.h"

#include "audio/effects/taper_curves.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct j120_coefficients
{
    double b[4];
    double a[4];
} j120_coefficients_t;

static float linear_curve(uint8_t value)
{
    float index = floorf((float)value * 2.55f) - 2.f;
    if (index < 0.f)
        index = 0.f;
    return floorf(index / 251.f * 10000.f) * .0001f;
}

static float reversed_linear_curve(uint8_t value)
{
    unsigned index = 255u - (unsigned)floorf((float)value * 2.55f);
    float shifted = (float)index - 2.f;
    if (shifted < 0.f)
        shifted = 0.f;
    if (shifted > 251.f)
        shifted = 251.f;
    return floorf(shifted / 251.f * 10000.f) * .0001f;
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

static j120_coefficients_t tone_coefficients(double bass, double middle,
                                             double treble)
{
    double bm = bass * middle;
    double bt = bass * treble;
    return (j120_coefficients_t){
        {middle * .0009766042931005359 + bass - treble * .00549272308126092 +
             bm * .17699097096920013 - bt * .9951800107955933 +
             .005512002855539322,
         bt * 2.9855401515960693 - bm * .45564138889312744 -
             bass * 2.9885427951812744 + treble * .013451507315039635 -
             middle * .0019769142381846905 - .01346351858228445,
         bass * 2.980720043182373 + middle * .001252598944120109 -
             treble * .01043015718460083 + bm * .3803098499774933 -
             bt * 2.9855401515960693 + .010410877875983715,
         bt * .9951800107955933 + treble * .0024713727179914713 -
             middle * .0002522891154512763 - bass * .9921773076057434 -
             bm * .10165943205356598 - .0024593619164079428},
        {bass * 1.3761073350906372 + middle * .0009766042931005359 -
             treble * 6.323562834288304e-22 + bm * .17699097096920013 +
             .007587861735373735,
         treble * 6.323562834288304e-22 - middle * .0019769142381846905 -
             bass * 3.364650249481201 - bm * .45564138889312744 -
             .014395514503121376,
         bass * 2.6046128273010254 + middle * .001252598944120109 +
             treble * 6.323562834288304e-22 + bm * .3803098499774933 +
             .00833702553063631,
         bass * -.6160699129104614 - middle * .0002522891154512763 -
             treble * 6.323562834288304e-22 - bm * .10165943205356598 -
             .0015253585297614336}};
}

static double tone_filter(gp100_j120_tone_filter_t *state,
                          j120_coefficients_t c, double input)
{
    double output = c.b[0] * input + c.b[1] * state->x[0] +
                    c.b[2] * state->x[1] + c.b[3] * state->x[2] -
                    c.a[1] * state->y[0] - c.a[2] * state->y[1] -
                    c.a[3] * state->y[2];
    output /= c.a[0];
    state->x[2] = state->x[1];
    state->x[1] = state->x[0];
    state->x[0] = input;
    state->y[2] = state->y[1];
    state->y[1] = state->y[0];
    state->y[0] = output;
    return output;
}

static float bright_filter(gp100_j120_cl_amplifier_t *amplifier,
                           float input)
{
    float square = amplifier->volume * amplifier->volume;
    float b0 = square - amplifier->volume * 1.0515357f;
    float b1 = amplifier->volume * .9484642f - square;
    float a0 = square - amplifier->volume - .051535767f;
    float a1 = amplifier->volume - square - .051535767f;
    float output =
        (input * b0 + amplifier->bright_x1 * b1 - amplifier->bright_y1 * a1) /
        a0;
    amplifier->bright_x1 = input;
    amplifier->bright_y1 = output;
    return output;
}

/* One sample while the Bright switch turns: from one way to the other in 6 ms. */
static __attribute__((noinline)) double turn_bright(gp100_j120_cl_amplifier_t *amplifier, double signal, bool bright)
{
    const float plain = (float)(signal * (amplifier->volume * 6.0));
    if (amplifier->bright_share == 0.0f)
    {
        /* as if the filter had stood at this level: no jump */
        amplifier->bright_x1 = (float)(signal * 9.60000038);
        amplifier->bright_y1 = plain;
    }
    const float shine =
        bright_filter(amplifier, (float)(signal * 9.60000038));
    amplifier->bright_share =
        gp100_switch_follow(amplifier->bright_share, bright);
    return plain + amplifier->bright_share * (shine - plain);
}

bool gp100_j120_cl_amplifier_reset(
    gp100_j120_cl_amplifier_t *amplifier, uint8_t volume, uint8_t bass,
    uint8_t middle, uint8_t treble, bool bright)
{
    if (amplifier == NULL || volume > 99u || bass > 99u || middle > 99u ||
        treble > 99u)
        return false;
    memset(amplifier, 0, sizeof(*amplifier));
    amplifier->volume = amplifier->volume_target = gp100_taper_value(gp100_taper_log_a, volume);
    amplifier->bass = amplifier->bass_target = gp100_taper_value(gp100_taper_log_a, bass);
    amplifier->middle = amplifier->middle_target = linear_curve(middle);
    amplifier->treble = amplifier->treble_target =
        reversed_linear_curve(treble);
    amplifier->bright = bright;
    amplifier->bright_share = bright ? 1.0f : 0.0f;
    amplifier->configured = true;
    return true;
}

bool gp100_j120_cl_amplifier_process(
    gp100_j120_cl_amplifier_t *amplifier, uint8_t volume, uint8_t bass,
    uint8_t middle, uint8_t treble, bool bright, float *audio, size_t frames,
    bool enabled)
{
    size_t n;
    if (amplifier == NULL || !amplifier->configured || volume > 99u ||
        bass > 99u || middle > 99u || treble > 99u ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u)
        return false;
    amplifier->volume_target = gp100_taper_value(gp100_taper_log_a, volume);
    amplifier->bass_target = gp100_taper_value(gp100_taper_log_a, bass);
    amplifier->middle_target = linear_curve(middle);
    amplifier->treble_target = reversed_linear_curve(treble);
    amplifier->bright = bright;
    const bool turning = amplifier->bright_share != (bright ? 1.0f : 0.0f);
    for (n = 0u; n < frames; ++n)
    {
        double signal;
        amplifier->volume = glide(amplifier->volume, amplifier->volume_target);
        amplifier->bass = glide(amplifier->bass, amplifier->bass_target);
        amplifier->middle = glide(amplifier->middle, amplifier->middle_target);
        amplifier->treble = glide(amplifier->treble, amplifier->treble_target);
        if (!enabled)
        {
            amplifier->bright_share = bright ? 1.0f : 0.0f;
            continue;
        }
        signal =
            tone_filter(&amplifier->tone_filter,
                        tone_coefficients(amplifier->bass, amplifier->middle,
                                          amplifier->treble),
                        audio[n * 2u]);
        if (turning)
            signal = turn_bright(amplifier, signal, bright);
        else if (amplifier->bright)
            signal = bright_filter(amplifier, (float)(signal * 9.60000038));
        else
            signal *= amplifier->volume * 6.0;
        signal *= 4.54;
        audio[n * 2u] = (float)signal;
        audio[n * 2u + 1u] = (float)signal;
    }
    return true;
}
