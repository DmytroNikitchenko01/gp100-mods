#include "audio/dsp/clip_stage.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

/* The clipping stage of the high-gain amplifiers: silent at rest, the right curve, little aliasing at high gain, and
 * even harmonics that fade out with the note. */

#define RATE 44100
#define PI2 6.283185307179586

static const gp100_clip_curve_t even = GP100_CLIP_CURVE(4.f, 1.f, 0.f);
static const gp100_clip_curve_t uneven = GP100_CLIP_CURVE(6.f, .5f, .17f);
static const gp100_clip_curve_t uneven_down = GP100_CLIP_CURVE(1.5f, 3.f, -.25f);

/* One second of a sine of `cycles` Hz through the stage, after 0.1 s to settle. */
static void run(const gp100_clip_curve_t *curve, int cycles, double amplitude, float out[RATE])
{
    gp100_clip_stage_t stage;
    int i;

    memset(&stage, 0, sizeof(stage));
    for (i = -4410; i < RATE; ++i)
    {
        const float y = gp100_clip_stage_process(
            &stage, curve, (float)(amplitude * sin(PI2 * (double)cycles * (double)(i + 4410) / RATE)));
        if (i >= 0)
            out[i] = y;
    }
}

/* Amplitude of the line at `cycles` Hz. */
static double line(const float *x, int cycles)
{
    double re = 0., im = 0.;
    int i;

    for (i = 0; i < RATE; ++i)
    {
        const double angle = PI2 * (double)((long long)cycles * i % RATE) / RATE;
        re += x[i] * cos(angle);
        im += x[i] * sin(angle);
    }
    return 2. * sqrt(re * re + im * im) / RATE;
}

/* Power that is not in the harmonics of `cycles` Hz (or at 0 Hz), dB below the whole signal. */
static double aliasing(const float *x, int cycles)
{
    double total = 0., harmonics = 0., mean = 0.;
    int i;

    for (i = 0; i < RATE; ++i)
        mean += x[i];
    mean /= RATE;
    for (i = 0; i < RATE; ++i)
        total += (x[i] - mean) * (x[i] - mean);
    total /= RATE;
    for (i = 1; i * cycles < RATE / 2; ++i)
        harmonics += .5 * pow(line(x, i * cycles), 2.);
    return 10. * log10((total - harmonics) / total + 1e-12);
}

int main(void)
{
    static float x[RATE];
    const gp100_clip_curve_t *curves[3] = {&even, &uneven, &uneven_down};
    gp100_clip_stage_t stage;
    double second, before, level;
    int i, k;

    /* Silence stays silence, also with a bias, and right from the first sample. */
    for (k = 0; k < 3; ++k)
    {
        memset(&stage, 0, sizeof(stage));
        for (i = 0; i < 1000; ++i)
        {
            if (fabsf(gp100_clip_stage_process(&stage, curves[k], 0.f)) > 1e-5f)
                return 1;
        }
    }
    /* A held input gives the curve itself, on both sides and in saturation. */
    for (k = 0; k < 3; ++k)
    {
        const float inputs[8] = {-300.f, -1.f, -.2f, -.01f, .01f, .2f, 1.f, 300.f};
        int j;
        for (j = 0; j < 8; ++j)
        {
            const double u = (double)curves[k]->drive * inputs[j] + curves[k]->bias;
            const double bias = curves[k]->bias;
            const double expected = curves[k]->limit * (copysign(1. - exp(-fabs(u)), u) -
                                                        copysign(1. - exp(-fabs(bias)), bias));
            float y = 0.f;
            memset(&stage, 0, sizeof(stage));
            for (i = 0; i < 100; ++i)
                y = gp100_clip_stage_process(&stage, curves[k], inputs[j]);
            if (fabs(y - expected) > 2e-3 * curves[k]->limit)
            {
                printf("curve %d at %g: %g, expected %g\n", k, (double)inputs[j], (double)y, expected);
                return 2;
            }
        }
    }
    /* A lead sound, 2.5 kHz and 100 times into the limit. The old stage (the curve at four points on a straight
     * line) has its aliasing at -33 dB. */
    run(&even, 2503, 25., x);
    level = aliasing(x, 2503);
    if (level > -45.)
    {
        printf("aliasing %.1f dB\n", level);
        return 3;
    }
    /* The second harmonic falls with the note: at least 15 dB for every 20 dB from where the note is soft. */
    before = 0.;
    for (i = 0; i < 3; ++i)
    {
        run(&uneven, 220, .02 * pow(.1, i), x);
        second = 20. * log10(line(x, 440) / line(x, 220));
        if (i && second > before - 15.)
        {
            printf("second harmonic %.1f dB after %.1f dB\n", second, before);
            return 4;
        }
        before = second;
    }
    return 0;
}
