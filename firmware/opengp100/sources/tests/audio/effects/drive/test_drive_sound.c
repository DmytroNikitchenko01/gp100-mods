#include "audio/effects/drive/bass_distortion.h"
#include "audio/effects/drive/blues_overdrive.h"
#include "audio/effects/drive/booster.h"
#include "audio/effects/drive/chief.h"
#include "audio/effects/drive/darktale.h"
#include "audio/effects/drive/flex_overdrive.h"
#include "audio/effects/drive/green_overdrive.h"
#include "audio/effects/drive/la_charger.h"
#include "audio/effects/drive/lazaro.h"
#include "audio/effects/drive/plustortion.h"
#include "audio/effects/drive/red_haze.h"
#include "audio/effects/drive/scream_overdrive.h"
#include "audio/effects/drive/sm_distortion.h"
#include "audio/effects/drive/super_overdrive.h"
#include "audio/effects/drive/taichi_overdrive.h"
#include "audio/effects/drive/tube_clipper.h"
#include "audio/effects/drive/yellow_overdrive.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>

/* What a player hears of the drives, each number a fault that was there once. Sines of whole periods: BINS samples
 * are measured after half a second, so every harmonic and every alias has a bin of its own. */
#define BINS 4410u

typedef enum { TS, TS808, SD1, OD1, ZEN, BD2, DS1, PLUS, RAT, MUFF, FUZZ, FLEX, TUBE, GUVNOR, CRUNCH, ODB3 } drive_t;
static const char *const names[] = {"TS", "TS808", "SD1", "OD1", "ZEN", "BD2", "DS1", "PLUS", "RAT", "MUFF", "FUZZ", "FLEX", "TUBE", "GUVNOR", "CRUNCH", "ODB3"};

static union {
    gp100_scream_overdrive_t scream;
    gp100_green_overdrive_t green;
    gp100_super_overdrive_t super;
    gp100_yellow_overdrive_t yellow;
    gp100_taichi_overdrive_t taichi;
    gp100_blues_overdrive_t blues;
    gp100_sm_distortion_t sm;
    gp100_plustortion_t plus;
    gp100_darktale_t rat;
    gp100_lazaro_t muff;
    gp100_red_haze_t fuzz;
    gp100_flex_overdrive_t flex;
    gp100_tube_clipper_t tube;
    gp100_chief_t guvnor;
    gp100_la_charger_t crunch;
    gp100_bass_distortion_t odb;
} fx;

static float block[128];
static float output[BINS];

#define RUN(field, type, ...)                                                                    \
    return reset ? gp100_##type##_reset(&fx.field, __VA_ARGS__)                                  \
                 : gp100_##type##_process(&fx.field, __VA_ARGS__, block, 64u, true)

static bool run(drive_t drive, bool reset, uint8_t gain, uint8_t tone)
{
    switch (drive) {
    case TS: RUN(scream, scream_overdrive, gain, tone, 50u, false, true);
    case TS808: RUN(green, green_overdrive, gain, tone, 50u);
    case SD1: RUN(super, super_overdrive, gain, tone, 50u);
    case OD1: RUN(yellow, yellow_overdrive, gain, 50u);
    case ZEN: RUN(taichi, taichi_overdrive, gain, tone, 50u, 50u);
    case BD2: RUN(blues, blues_overdrive, gain, tone, 50u);
    case DS1: RUN(sm, sm_distortion, gain, tone, 50u);
    case PLUS: RUN(plus, plustortion, gain, 50u);
    case RAT: RUN(rat, darktale, gain, tone, 50u);
    case MUFF: RUN(muff, lazaro, gain, tone, 50u);
    case FUZZ: RUN(fuzz, red_haze, gain, 50u);
    case FLEX: RUN(flex, flex_overdrive, gain, tone, 50u, 0u, 50u);
    case TUBE: RUN(tube, tube_clipper, gain, 50u, tone, tone);
    case GUVNOR: RUN(guvnor, chief, gain, 50u, tone, tone, tone);
    case CRUNCH: RUN(crunch, la_charger, gain, tone, 50u);
    case ODB3: RUN(odb, bass_distortion, gain, 50u, 50u, tone, tone);
    }
    return false;
}

static double power(unsigned bin)
{
    double re = 0.0, im = 0.0;
    unsigned n;
    for (n = 0u; n < BINS; ++n) {
        const double phase = 6.283185307179586 * (double)((n * bin) % BINS) / BINS;
        re += output[n] * cos(phase);
        im += output[n] * sin(phase);
    }
    return 2.0 * (re * re + im * im) / ((double)BINS * BINS);
}

/* A sine at `bin` x 10 Hz; `first` receives the RMS of the first 640 samples. Returns the gain of the fundamental in dB. */
static float play(drive_t drive, uint8_t gain, uint8_t tone, unsigned bin, float amplitude, float *first)
{
    unsigned n = 0u, b, i;
    double sum = 0.0;
    if (!run(drive, true, gain, tone)) exit(99);
    for (b = 0u; b < 414u; ++b) {
        for (i = 0u; i < 64u; ++i)
            block[2u * i] = block[2u * i + 1u] =
                amplitude * (float)sin(6.283185307179586 * (double)(((n + i) * bin) % BINS) / BINS);
        if (!run(drive, false, gain, tone)) exit(99);
        for (i = 0u; i < 64u; ++i, ++n) {
            if (n < 640u) sum += (double)block[2u * i] * block[2u * i];
            if (n >= 22050u && n < 22050u + BINS) output[n - 22050u] = block[2u * i];
        }
    }
    if (first != NULL) *first = (float)sqrt(sum / 640.0);
    return (float)(10.0 * log10(power(bin) * 2.0 + 1e-30) - 20.0 * log10(amplitude));
}

/* dB under the fundamental: the harmonics 2..5, or all that is neither a harmonic nor DC. */
static float harmonics(unsigned bin)
{
    return (float)(10.0 * log10((power(2u * bin) + power(3u * bin) + power(4u * bin) + power(5u * bin) + 1e-30) / power(bin)));
}

static float aliases(unsigned bin)
{
    double all = 0.0, mean = 0.0, tone = 0.0;
    unsigned n, h;
    for (n = 0u; n < BINS; ++n) mean += output[n] / (double)BINS;
    for (n = 0u; n < BINS; ++n) all += (output[n] - mean) * (output[n] - mean) / BINS;
    for (h = 1u; h * bin < BINS / 2u; ++h) tone += power(h * bin);
    return (float)(10.0 * log10((fabs(all - tone) + 1e-30) / power(bin)));
}

static int failures;

static void expect(const char *what, drive_t drive, float value, float low, float high)
{
    const bool good = value >= low && value <= high;
    printf("%-26s %-6s %7.1f  (%.0f..%.0f)%s\n", what, names[drive], value, low, high, good ? "" : "  FAILED");
    if (!good) ++failures;
}

static int booster_glides(void)
{
    static gp100_boost_t boost, full;
    unsigned b;
    if (!gp100_boost_reset(&boost, 0u, true) || !gp100_boost_reset(&full, 99u, true) ||
        !gp100_boost_process(&boost, 99u, true, block, 64u, true) || boost.drive == full.drive)
        return 1;
    for (b = 0u; b < 120u; ++b)
        if (!gp100_boost_process(&boost, 99u, true, block, 64u, true)) return 1;
    return boost.drive != full.drive || boost.input_denominator != full.input_denominator;
}

/* Every ten steps of the Grind's Gain are heard: its first twenty did nothing. */
static int grind_is_dead(void)
{
    float last = 0.0f;
    uint8_t gain;
    for (gain = 0u; gain <= 90u; gain = (uint8_t)(gain + 10u)) {
        static gp100_boost14_t grind;
        float sum = 0.0f;
        unsigned i;
        for (i = 0u; i < 64u; ++i) block[2u * i] = block[2u * i + 1u] = i == 0u ? 0.1f : 0.0f;
        if (!gp100_boost14_reset(&grind, gain) || !gp100_boost14_process(&grind, gain, block, 64u, true)) return 1;
        for (i = 0u; i < 64u; ++i) sum += block[2u * i] * block[2u * i];
        if (gain != 0u && sum < last * 1.3f) return 1;
        last = sum;
    }
    return 0;
}

int main(void)
{
    static const drive_t clippers[] = {TS, TS808, SD1, OD1, ZEN, DS1, PLUS, RAT, BD2, TUBE, GUVNOR, CRUNCH, ODB3, FUZZ, FLEX};
    static const float alias_limits[] = {-72.0f, -72.0f, -68.0f, -68.0f, -76.0f, -56.0f, -62.0f, -48.0f, -48.0f,
                                         -48.0f, -52.0f, -58.0f, -55.0f, -60.0f, -60.0f};
    static const drive_t corners[] = {SD1, OD1, ZEN, BD2};
    static const drive_t faders[] = {PLUS, MUFF};
    float first, loud;
    unsigned i;

    /* E6 at full gain: what folds back sounds like a ring modulator under the note. */
    for (i = 0u; i < sizeof(clippers) / sizeof(clippers[0]); ++i) {
        (void)play(clippers[i], 99u, 50u, 131u, 0.2f, NULL);
        expect("aliases at 1310 Hz", clippers[i], aliases(131u), -200.0f, alias_limits[i]);
    }
    /* A note that dies away gets clean: no corner at zero. */
    for (i = 0u; i < sizeof(corners) / sizeof(corners[0]); ++i) {
        (void)play(corners[i], 50u, 50u, 44u, 3e-4f, NULL);
        expect("harmonics of a soft note", corners[i], harmonics(44u), -200.0f, -42.0f);
    }
    /* The Blues Driver is linear below its clipping point: the factory's curve lost half its slope at zero. */
    loud = play(BD2, 50u, 50u, 44u, 0.02f, NULL);
    expect("soft against loud", BD2, play(BD2, 50u, 50u, 44u, 3e-4f, NULL) - loud, -0.5f, 0.5f);
    /* Tone does something in the middle of its turn, and the Big Muff's reaches the treble end. */
    expect("Tone 25 to 75 at 3 kHz", TS, play(TS, 50u, 75u, 300u, 1e-3f, NULL) - play(TS, 50u, 25u, 300u, 1e-3f, NULL), 1.8f, 12.0f);
    expect("Tone 25 to 75 at 3 kHz", TS808, play(TS808, 50u, 75u, 300u, 1e-3f, NULL) - play(TS808, 50u, 25u, 300u, 1e-3f, NULL), 1.8f, 12.0f);
    expect("Tone 99: 3 kHz over 200", MUFF, play(MUFF, 0u, 99u, 300u, 1e-4f, NULL) - play(MUFF, 0u, 99u, 20u, 1e-4f, NULL), -8.0f, 40.0f);
    /* Fuzz at 0 still plays. */
    expect("Fuzz 0", FUZZ, play(FUZZ, 0u, 50u, 44u, 0.1f, NULL), -30.0f, 20.0f);
    /* Clean and clipped paths arrive together: no notch where they meet half a period apart. */
    expect("Gain 5: 3 kHz over 1 kHz", FLEX, play(FLEX, 5u, 50u, 300u, 1e-3f, NULL) - play(FLEX, 5u, 50u, 100u, 1e-3f, NULL), -8.0f, 8.0f);
    /* A preset starts at its volume. */
    for (i = 0u; i < sizeof(faders) / sizeof(faders[0]); ++i) {
        const float level = play(faders[i], 50u, 50u, 44u, 0.1f, &first) - 23.0f;
        expect("first 15 ms", faders[i], 20.0f * log10f(first) - level, -3.0f, 6.0f);
    }
    if (booster_glides() != 0) {
        printf("EP Booster: Gain does not glide\n");
        ++failures;
    }
    if (grind_is_dead() != 0) {
        printf("Grind: Gain is dead somewhere\n");
        ++failures;
    }
    return failures != 0;
}
