/* The resampler around the NAM network: how many frames it hands over, how long it delays, how flat it is, what it adds. */
#include "audio/effects/nam/nam_rate.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define PI 3.14159265358979323846
#define BLOCKS 660u        /* 60 rounds of 11 blocks */
#define FRAMES (BLOCKS * 64u)

/* There and back with nothing in between. */
static void wire(const float *in, float *out, size_t blocks)
{
    static gp100_nam_rate_t rate;
    size_t sixty_six = 0u;
    size_t all = 0u;

    memset(&rate, 0x55, sizeof(rate));
    gp100_nam_rate_reset(&rate);
    for (size_t b = 0u; b < blocks; ++b) {
        float net[GP100_NAM_RATE_MAX_FRAMES + 1u];
        net[GP100_NAM_RATE_MAX_FRAMES] = 123.0f;
        const size_t count = gp100_nam_rate_up(&rate, in + 64u * b, net);
        assert(count == 66u || count == 72u);
        assert(net[GP100_NAM_RATE_MAX_FRAMES] == 123.0f);
        gp100_nam_rate_down(&rate, net, count, out + 64u * b);
        /* outside this range the filters would read past their buffers, or a sample the network has not made yet */
        assert(rate.lead >= -6 && rate.lead <= 54);
        assert(rate.lead <= (int32_t)(GP100_NAM_RATE_WAIT + GP100_NAM_RATE_NET_TICKS));
        sixty_six += count == 66u;
        all += count;
        if (b % 11u == 10u) {
            assert(rate.lead == 0 && all == 768u * (b / 11u + 1u) && sixty_six == 4u * (b / 11u + 1u));
        }
    }
}

/* The part of `x` (from frame `first` on, `n` frames, Hann window) at `hz`: amplitude, and phase against sin(2 pi hz t). */
static double part(const float *x, size_t first, size_t n, double hz, double *phase)
{
    double re = 0.0, im = 0.0;
    for (size_t i = first; i < first + n; ++i) {
        const double w = 1.0 - cos(2.0 * PI * (double)(i - first) / (double)n);
        re += w * x[i] * sin(2.0 * PI * hz * (double)i / 44100.0);
        im += w * x[i] * cos(2.0 * PI * hz * (double)i / 44100.0);
    }
    if (phase != NULL) {
        *phase = atan2(im, re);
    }
    return 2.0 * sqrt(re * re + im * im) / (double)n;
}

static double db(double ratio)
{
    return 20.0 * log10(ratio + 1e-12);
}

static void test_tones(void)
{
    static const struct { double hz, low_db, high_db, false_db; } tones[] = {
        {100.0, -0.1, 0.1, -98.0}, {1000.0, -0.1, 0.1, -98.0}, {4000.0, -0.1, 0.1, -98.0}, {8000.0, -0.1, 0.1, -98.0},
        {12000.0, -0.1, 0.1, -82.0}, {16000.0, -0.1, 0.1, -82.0}, {18000.0, -0.6, 0.1, -82.0}
    };
    float *in = malloc(FRAMES * sizeof(*in));
    float *out = malloc(FRAMES * sizeof(*out));
    assert(in != NULL && out != NULL);

    for (size_t t = 0u; t < sizeof(tones) / sizeof(tones[0]); ++t) {
        const double hz = tones[t].hz;
        double phase = 0.0;
        for (size_t i = 0u; i < FRAMES; ++i) {
            in[i] = (float)(0.5 * sin(2.0 * PI * hz * (double)i / 44100.0));
        }
        wire(in, out, BLOCKS);
        const double level = db(part(out, 4410u, 35280u, hz, &phase) / 0.5);
        assert(level >= tones[t].low_db && level <= tones[t].high_db);
        /* The images: the tone or its mirror, moved by multiples of the difference of the two rates. */
        for (int k = -5; k <= 5; ++k) {
            const double false_hz = fabs(hz + 4009.0909 * k);
            if (false_hz > 60.0 && fabs(false_hz - hz) > 60.0 && false_hz < 20000.0) {
                assert(db(part(out, 4410u, 35280u, false_hz, NULL) / 0.5) < tones[t].false_db);
            }
        }
        if (hz == 100.0) {
            const double delay = -phase / (2.0 * PI * hz);
            assert(fabs(delay * 529200.0 - (double)GP100_NAM_RATE_DELAY) < 1.0);
            assert(delay < 0.6e-3);
        }
    }
    free(in);
    free(out);
}

/* A constant stays what it is, and silence stays silence. */
static void test_constant(void)
{
    static float in[64u * 22u], out[64u * 22u];
    wire(in, out, 22u);
    for (size_t i = 0u; i < 64u * 22u; ++i) {
        assert(out[i] == 0.0f);
        in[i] = 0.25f;
    }
    wire(in, out, 22u);
    for (size_t i = 64u; i < 64u * 22u; ++i) {
        assert(fabsf(out[i] - 0.25f) < 2.0e-5f);
    }
}

int main(void)
{
    test_tones();
    test_constant();
    return 0;
}
