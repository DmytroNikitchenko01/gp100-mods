/* The detector on made-up strings: when the first answer comes, how exact it is, and what it must not take for a note. */
#include "tuner/tuner_pitch.h"

#include <math.h>
#include <stdio.h>

#define CHECK(condition) \
    do { if (!(condition)) { fprintf(stderr, "line %d: %s\n", __LINE__, #condition); return 1; } } while (0)
#define RATE 44100.0
#define TWO_PI 6.283185307179586

static gp100_tuner_pitch_t pitch;
static double clock_seconds;
static double hum_level;

static float cents(float hz, double true_hz)
{
    return (float)(1200.0 * log2((double)hz / true_hz));
}

/* One 64-frame stereo block of a plucked string (`first` is the level of the fundamental against the second partial),
 * then one look. */
static gp100_tuner_pitch_result_t block(double hz, double level, double first, double since_attack, float *found, bool *attack)
{
    float samples[128];

    for (unsigned i = 0u; i < 64u; ++i) {
        const double t = since_attack + i / RATE;
        double x = hum_level * (sin(TWO_PI * 50.0 * clock_seconds) + 0.5 * sin(TWO_PI * 150.0 * clock_seconds));

        for (unsigned k = 1u; level > 0.0 && k <= 20u && k * hz < 9000.0; ++k) {
            x += level * (k == 1u ? first : 1.0 / k) * exp(-t * (1.0 + 0.3 * k)) * sin(TWO_PI * k * hz * t);
        }
        samples[2u * i] = (float)x;
        samples[2u * i + 1u] = 1.0f;            /* the other channel must not matter */
        clock_seconds += 1.0 / RATE;
    }
    gp100_tuner_pitch_feed(&pitch, samples, 64u, 2u);
    return gp100_tuner_pitch_read(&pitch, found, attack);
}

/* Plucks a string for `seconds`: ms until the first answer within 3 cents, the largest error after 150 ms. */
static float pluck(double hz, double level, double first, double seconds, float *worst, unsigned *attacks)
{
    float ready = -1.0f;

    *worst = 0.0f;
    *attacks = 0u;
    for (double t = 0.0; t < seconds; t += 64.0 / RATE) {
        float found = 0.0f;
        bool attack;

        if (block(hz, level, first, t, &found, &attack) == GP100_TUNER_PITCH_FOUND) {
            const float error = fabsf(cents(found, hz));
            if (ready < 0.0f && error < 3.0f) {
                ready = (float)(1000.0 * t);
            }
            if (t > 0.15 && error > *worst) {
                *worst = error;
            }
        }
        *attacks += attack;
    }
    return ready;
}

static int test_strings(void)
{
    static const struct { double hz; float ready_ms; float error; } strings[] = {
        {30.868, 110.0f, 5.0f},                 /* B0, the low string of a bass */
        {41.203, 85.0f, 1.0f}, {55.0, 65.0f, 0.5f}, {73.416, 50.0f, 0.3f}, {82.407, 45.0f, 0.3f},
        {110.0, 45.0f, 0.3f}, {146.83, 45.0f, 0.3f}, {196.0, 40.0f, 0.3f}, {246.94, 40.0f, 0.3f},
        {329.63, 40.0f, 0.3f}, {659.26, 40.0f, 0.3f}, {1318.5, 40.0f, 0.3f},
    };

    for (unsigned i = 0u; i < sizeof(strings) / sizeof(strings[0]); ++i) {
        for (unsigned weak = 0u; weak < 2u; ++weak) {
            float worst;
            unsigned attacks;
            float ready;

            gp100_tuner_pitch_reset(&pitch);
            ready = pluck(strings[i].hz, 0.1, weak ? 0.15 : 1.0, 1.0, &worst, &attacks);
            if (ready < 0.0f || ready > strings[i].ready_ms || worst > strings[i].error || attacks != 1u) {
                fprintf(stderr, "%.2f Hz weak %u: ready %.0f ms, worst %.2f cents, attacks %u\n",
                        strings[i].hz, weak, (double)ready, (double)worst, attacks);
                return 1;
            }
        }
    }
    return 0;
}

/* The next string, louder or softer, is ready as fast; the one before does not stay in the window. */
static int test_next_string(void)
{
    float worst;
    unsigned attacks;

    gp100_tuner_pitch_reset(&pitch);
    pluck(110.0, 0.1, 1.0, 0.8, &worst, &attacks);
    CHECK(pluck(146.83, 0.1, 1.0, 0.8, &worst, &attacks) < 70.0f && attacks >= 1u && worst < 0.5f);
    CHECK(pluck(82.407, 0.03, 1.0, 0.8, &worst, &attacks) < 120.0f && attacks >= 1u && worst < 0.5f);
    CHECK(pluck(329.63, 0.1, 1.0, 0.8, &worst, &attacks) < 70.0f && attacks >= 1u && worst < 0.5f);
    return 0;
}

/* No string: silence, noise and mains hum give no note, and neither does what is left under a faded one. */
static int test_no_string(void)
{
    uint32_t seed = 1u;
    float found = 0.0f;
    float samples[64];
    bool attack;

    gp100_tuner_pitch_reset(&pitch);
    CHECK(gp100_tuner_pitch_read(&pitch, &found, &attack) == GP100_TUNER_PITCH_WAIT);
    for (unsigned i = 0u; i < 700u; ++i) {
        CHECK(block(110.0, 0.0, 1.0, 0.0, &found, &attack) != GP100_TUNER_PITCH_FOUND && !attack);
    }
    for (unsigned i = 0u; i < 2000u; ++i) {
        for (unsigned j = 0u; j < 64u; ++j) {
            seed = seed * 1664525u + 1013904223u;
            samples[j] = 1.0e-3f * (float)(int32_t)seed / 2147483648.0f;
        }
        gp100_tuner_pitch_feed(&pitch, samples, 64u, 1u);
        CHECK(gp100_tuner_pitch_read(&pitch, &found, &attack) != GP100_TUNER_PITCH_FOUND);
    }
    hum_level = 0.001;
    gp100_tuner_pitch_reset(&pitch);
    for (unsigned i = 0u; i < 700u; ++i) {
        const gp100_tuner_pitch_result_t result = block(110.0, 0.0, 1.0, 0.0, &found, &attack);
        CHECK(result != GP100_TUNER_PITCH_FOUND || i < 40u);
    }
    for (double t = 0.0; t < 9.0; t += 64.0 / RATE) {
        if (block(659.26, 0.05, 1.0, t, &found, &attack) == GP100_TUNER_PITCH_FOUND && t > 0.05) {
            CHECK(fabsf(cents(found, 659.26)) < 10.0f);
        }
    }
    hum_level = 0.0;
    return 0;
}

/* The main loop was busy: whatever it missed, it goes on with the newest samples. */
static int test_late_reader(void)
{
    float samples[64];
    float found = 0.0f;
    bool attack;
    double t = 0.0;

    gp100_tuner_pitch_reset(&pitch);
    for (unsigned i = 0u; i < 1000u; ++i) {
        for (unsigned j = 0u; j < 64u; ++j, t += 1.0 / RATE) {
            samples[j] = (float)(0.1 * sin(TWO_PI * 196.0 * t));
        }
        gp100_tuner_pitch_feed(&pitch, samples, 64u, 1u);
        if (i % 300u == 299u) {
            (void)gp100_tuner_pitch_read(&pitch, &found, &attack);
            CHECK(gp100_tuner_pitch_read(&pitch, &found, &attack) == GP100_TUNER_PITCH_WAIT);
        }
    }
    CHECK(fabsf(cents(found, 196.0)) < 0.1f);
    return 0;
}

int main(void)
{
    return test_strings() || test_next_string() || test_no_string() || test_late_reader();
}
