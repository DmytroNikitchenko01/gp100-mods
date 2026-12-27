/* The knobs of a cabinet beside VOL: cuts, microphone, second cabinet, room (cab/cabinet_shape.h). */
#include "audio/effects/cab/cabinet.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { FRAMES = 64, KNOBS = GP100_CABINET_PARAMETER_COUNT };
#define RATE 44100.0
#define CHECK(condition) do { if (!(condition)) { printf("line %d: %s\n", __LINE__, #condition); return 1; } } while (0)

static gp100_cabinet_memory_t s_memory;
static gp100_cabinet_t s_plain;
static uint8_t s_first[GP100_CABINET_RECORD_SIZE], s_other[GP100_CABINET_RECORD_SIZE];

static uint32_t next(uint32_t *seed) { *seed = *seed * 1664525u + 1013904223u; return *seed; }

static void put_tap(uint8_t *record, size_t index, double value)
{
    const int32_t raw = (int32_t)(value * 8388607.0);
    uint8_t *b = record + GP100_CABINET_NAME_SIZE + GP100_CABINET_RESERVED_SIZE + 4u * index;
    for (unsigned i = 0u; i < 4u; ++i) b[i] = (uint8_t)((uint32_t)raw >> (8u * i));
}

/* Noise that dies away, low-passed, beginning at `delay`, times gain */
static void make_noise(uint8_t *record, uint32_t seed, size_t delay, double gain)
{
    double low = 0.0;
    memset(record, 0, GP100_CABINET_RECORD_SIZE);
    for (size_t i = delay; i < 900u; ++i) {
        const double fade = exp(-(double)(i - delay) / 90.0);
        low += 0.3 * (((double)(next(&seed) >> 8) / 8388608.0 - 1.0) - low);
        put_tap(record, i, 0.6 * gain * low * fade);
    }
}

static bool start(const uint8_t *first, const uint8_t *second)
{
    memset(&s_memory, 0, sizeof(s_memory));
    if (!gp100_cabinet_load_record(&s_memory.cabinet, first, GP100_CABINET_RECORD_SIZE)) return false;
    gp100_cabinet_load_second(&s_memory.cabinet, &s_memory.extras, second != NULL ? 5u : 0u, first, second);
    return true;
}

static bool run(const float *knobs, float *audio, bool enabled)
{
    return gp100_cabinet_process_shaped(&s_memory.cabinet, &s_memory.extras, knobs, audio, FRAMES, enabled);
}

/* dB of a steady sine through the cabinet with these knobs, left (0) or right (1) */
static double level(const float *knobs, double hz, unsigned side)
{
    double sum = 0.0;
    for (size_t b = 0u, n = 0u; b < 400u; ++b) {
        float audio[2u * FRAMES];
        for (size_t i = 0u; i < FRAMES; ++i, ++n) audio[2u * i] = audio[2u * i + 1u] = (float)(0.1 * sin(6.283185307 * hz * (double)n / RATE));
        (void)run(knobs, audio, true);
        if (b >= 200u) for (size_t i = 0u; i < FRAMES; ++i) sum += (double)audio[2u * i + side] * audio[2u * i + side];
    }
    return 10.0 * log10(sum + 1e-30);
}

/* What the knob changes at this frequency */
static double change(unsigned knob, float value, double hz)
{
    float knobs[KNOBS] = {[GP100_CABINET_VOL] = 50.0f};
    (void)start(s_first, NULL);
    const double before = level(knobs, hz, 0u);
    knobs[knob] = value;
    (void)start(s_first, NULL);
    return level(knobs, hz, 0u) - before;
}

static int test_nothing_turned_is_the_plain_cabinet(void)
{
    uint32_t seed = 5u;
    float knobs[KNOBS] = {[GP100_CABINET_VOL] = 60.0f, [GP100_CABINET_BLEND] = 20.0f, [GP100_CABINET_SPREAD] = 70.0f};

    memset(&s_plain, 0, sizeof(s_plain));
    CHECK(start(s_first, NULL) && gp100_cabinet_load_record(&s_plain, s_first, sizeof(s_first)));
    for (size_t b = 0u; b < 600u; ++b) {
        float a[2u * FRAMES], c[2u * FRAMES];
        /* Turned on in the middle and back to 0: from then on it is the plain one again, bit for bit. */
        const bool turned = b >= 200u && b < 300u;
        const bool enabled = b < 500u || b > 505u;
        knobs[GP100_CABINET_LOW_CUT] = turned ? 60.0f : 0.0f;
        knobs[GP100_CABINET_MIC] = turned ? -30.0f : 0.0f;
        knobs[GP100_CABINET_ROOM] = turned ? 80.0f : 0.0f;
        knobs[GP100_CABINET_VOL] = b < 100u ? 60.0f : 30.0f;
        for (size_t i = 0u; i < 2u * FRAMES; ++i) a[i] = c[i] = (float)(next(&seed) >> 8) / 8388608.0f - 1.0f;
        CHECK(run(knobs, a, enabled) && gp100_cabinet_process(&s_plain, knobs[GP100_CABINET_VOL], c, FRAMES, enabled));
        if (b < 200u || b >= 380u) CHECK(memcmp(a, c, sizeof(a)) == 0);
        if (b == 250u) CHECK(memcmp(a, c, sizeof(a)) != 0);
    }
    return 0;
}

static int test_cuts_and_microphone(void)
{
    CHECK(gp100_cabinet_low_cut_hz(0.0f) == 0.0f && fabsf(gp100_cabinet_low_cut_hz(99.0f) - 500.0f) < 0.1f);
    CHECK(gp100_cabinet_high_cut_hz(0.0f) == 0.0f && fabsf(gp100_cabinet_high_cut_hz(99.0f) - 1000.0f) < 0.1f);
    CHECK(fabs(change(GP100_CABINET_LOW_CUT, 99.0f, 500.0) + 3.0) < 0.1);
    CHECK(fabs(change(GP100_CABINET_LOW_CUT, 99.0f, 125.0) + 24.1) < 0.3);
    CHECK(fabs(change(GP100_CABINET_LOW_CUT, 99.0f, 5000.0)) < 0.1);
    CHECK(fabs(change(GP100_CABINET_HIGH_CUT, 99.0f, 1000.0) + 3.0) < 0.1);
    CHECK(change(GP100_CABINET_HIGH_CUT, 99.0f, 4000.0) < -24.0);
    CHECK(fabs(change(GP100_CABINET_HIGH_CUT, 99.0f, 100.0)) < 0.1);
    CHECK(fabs(change(GP100_CABINET_MIC, 50.0f, 4000.0) - 8.2) < 0.3 && fabs(change(GP100_CABINET_MIC, -50.0f, 4000.0) + 8.2) < 0.3);
    CHECK(fabs(change(GP100_CABINET_MIC, 50.0f, 200.0)) < 0.1);
    CHECK(fabs(change(GP100_CABINET_DISTANCE, 99.0f, 50.0) + 8.7) < 0.3 && fabs(change(GP100_CABINET_DISTANCE, 99.0f, 3000.0)) < 0.1);
    return 0;
}

/* Both outputs of one pass are what two convolutions give. */
static int test_pair_is_two_convolutions(void)
{
    static gp100_cabinet_t other;
    static gp100_complex_t spectra[GP100_CABINET_SPECTRUM_COUNT];
    static float overlap[FRAMES], taps[GP100_CABINET_TAP_COUNT];
    uint32_t seed = 8u;

    memset(&other, 0, sizeof(other));
    memset(overlap, 0, sizeof(overlap));
    CHECK(start(s_first, NULL) && gp100_cabinet_load_record(&s_plain, s_first, sizeof(s_first)) &&
          gp100_cabinet_load_record(&other, s_other, sizeof(s_other)));
    for (size_t i = 0u; i < GP100_CABINET_TAP_COUNT; ++i) {
        int32_t raw;
        memcpy(&raw, s_other + GP100_CABINET_NAME_SIZE + GP100_CABINET_RESERVED_SIZE + 4u * i, 4u);
        taps[i] = (float)raw / 8388608.0f;
    }
    const size_t active = gp100_partitioned_convolution_transform(&s_memory.cabinet.convolution, taps, spectra);
    CHECK(active == other.convolution.active_partitions);
    for (size_t b = 0u; b < 100u; ++b) {
        float a[FRAMES], c[FRAMES], first[FRAMES], second[FRAMES];
        for (size_t i = 0u; i < FRAMES; ++i) a[i] = c[i] = first[i] = (float)(next(&seed) >> 8) / 8388608.0f - 1.0f;
        CHECK(gp100_partitioned_convolution_process(&s_plain.convolution, a, FRAMES) &&
              gp100_partitioned_convolution_process(&other.convolution, c, FRAMES));
        gp100_partitioned_convolution_process_pair(&s_memory.cabinet.convolution, spectra, active, overlap, first, second);
        for (size_t i = 0u; i < FRAMES; ++i) CHECK(fabsf(a[i] - first[i]) < 2e-5f && fabsf(c[i] - second[i]) < 2e-5f);
    }
    taps[3] = NAN;
    CHECK(gp100_partitioned_convolution_transform(&s_memory.cabinet.convolution, taps, spectra) == 0u);
    return 0;
}

/* The same cabinet, later, upside down and quieter: as the second one it must come back as the first. */
static int test_second_is_moved_into_place(void)
{
    static const struct { size_t delay; double gain; } copies[] = {{40u, -0.4}, {0u, 0.7}, {71u, 1.0}, {20u, -1.0}};

    for (size_t k = 0u; k < sizeof(copies) / sizeof(copies[0]); ++k) {
        float knobs[KNOBS] = {[GP100_CABINET_VOL] = 50.0f};
        static uint8_t first[GP100_CABINET_RECORD_SIZE];
        make_noise(first, 77u, 20u, 0.5);
        make_noise(s_other, 77u, copies[k].delay, copies[k].gain);
        for (float blend = -50.0f; blend <= 50.0f; blend += 25.0f) {
            for (double hz = 100.0; hz < 6000.0; hz *= 3.0) {
                knobs[GP100_CABINET_BLEND] = 0.0f;
                CHECK(start(first, NULL));
                const double alone = level(knobs, hz, 0u);
                knobs[GP100_CABINET_BLEND] = blend;
                CHECK(start(first, s_other));
                CHECK(s_memory.extras.shape.choice == 5u && s_memory.extras.shape.likeness > 0.99f);
                CHECK(fabs(level(knobs, hz, 1u) - alone) < 0.2);
            }
        }
    }
    return 0;
}

static int test_spread_and_empty_places(void)
{
    float knobs[KNOBS] = {[GP100_CABINET_VOL] = 50.0f, [GP100_CABINET_SPREAD] = 99.0f};
    float audio[2u * FRAMES];
    double left = 0.0, right = 0.0, apart = 0.0;
    uint32_t seed = 4u;

    make_noise(s_other, 1234u, 10u, 1.0);
    CHECK(start(s_first, s_other));
    for (size_t b = 0u; b < 100u; ++b) {
        for (size_t i = 0u; i < FRAMES; ++i) audio[2u * i] = audio[2u * i + 1u] = (float)(next(&seed) >> 8) / 8388608.0f - 1.0f;
        CHECK(run(knobs, audio, true));
        for (size_t i = 0u; i < FRAMES; ++i) {
            left += (double)audio[2u * i] * audio[2u * i];
            right += (double)audio[2u * i + 1u] * audio[2u * i + 1u];
            apart += (double)(audio[2u * i] - audio[2u * i + 1u]) * (audio[2u * i] - audio[2u * i + 1u]);
        }
    }
    CHECK(left > 0.0 && right > 0.0 && apart > 0.3 * (left + right));
    /* At the end of Blend one cabinet is left, and it is in the middle. */
    knobs[GP100_CABINET_BLEND] = 50.0f;
    CHECK(start(s_first, s_other) && fabs(level(knobs, 700.0, 0u) - level(knobs, 700.0, 1u)) < 1e-9);
    /* Silence and erased flash are no second cabinet: the first plays alone. */
    memset(s_other, 0, sizeof(s_other));
    CHECK(start(s_first, s_other) && s_memory.extras.shape.choice == 0u);
    CHECK(gp100_cabinet_second_choice(0.0f) == 0u && gp100_cabinet_second_choice(60.0f) == 60u &&
          gp100_cabinet_second_choice(61.0f) == 0u && gp100_cabinet_second_choice(NAN) == 0u &&
          gp100_cabinet_second_choice(-3.0f) == 0u);
    return 0;
}

static int test_room_rings_out(void)
{
    float knobs[KNOBS] = {[GP100_CABINET_VOL] = 50.0f, [GP100_CABINET_ROOM] = 99.0f};
    double loud = 0.0, late = 0.0, apart = 0.0;
    uint32_t seed = 21u;

    CHECK(start(s_first, NULL));
    for (size_t b = 0u; b < 1000u; ++b) {
        float audio[2u * FRAMES];
        for (size_t i = 0u; i < FRAMES; ++i) audio[2u * i] = audio[2u * i + 1u] = b < 300u ? (float)(next(&seed) >> 8) / 8388608.0f - 1.0f : 0.0f;
        CHECK(run(knobs, audio, true));
        for (size_t i = 0u; i < FRAMES; ++i) {
            CHECK(isfinite(audio[2u * i]) && fabsf(audio[2u * i]) < 8.0f);
            if (b >= 100u && b < 300u) loud += (double)audio[2u * i] * audio[2u * i];
            if (b >= 100u && b < 300u) apart += (double)(audio[2u * i] - audio[2u * i + 1u]) * (audio[2u * i] - audio[2u * i + 1u]);
            if (b >= 650u && b < 850u) late += (double)audio[2u * i] * audio[2u * i];     /* half a second later */
        }
    }
    CHECK(apart > 0.05 * loud && late < 1e-9 * loud);
    return 0;
}

/* No knob clicks: beside a low sine there is nothing above it worth speaking of while one is thrown from end to end (a filter that
 * jumps gives 0.5 here). */
static int test_turning_does_not_click(void)
{
    make_noise(s_other, 1234u, 10u, 1.0);
    for (unsigned knob = GP100_CABINET_LOW_CUT; knob < KNOBS; ++knob) {
        float knobs[KNOBS] = {[GP100_CABINET_VOL] = 50.0f};
        double history[5] = {0.0}, worst = 0.0, peak = 0.0;
        if (knob == GP100_CABINET_SECOND) continue;     /* loaded with the sound stopped */
        CHECK(start(s_first, s_other));
        for (size_t b = 0u, n = 0u; b < 600u; ++b) {
            float audio[2u * FRAMES];
            const float low = knob == GP100_CABINET_MIC || knob == GP100_CABINET_BLEND ? -50.0f : 0.0f;
            knobs[knob] = b < 100u ? 0.0f : b < 200u ? low + 99.0f : b < 300u ? low : b < 400u ? 40.0f : 0.0f;
            for (size_t i = 0u; i < FRAMES; ++i, ++n) audio[2u * i] = audio[2u * i + 1u] = (float)(0.1 * sin(6.283185307 * 220.0 * (double)n / RATE));
            CHECK(run(knobs, audio, true));
            for (size_t i = 0u; i < FRAMES; ++i) {
                memmove(history, history + 1, 4u * sizeof(history[0]));
                history[4] = audio[2u * i];
                const double jump = fabs(history[0] - 4.0 * history[1] + 6.0 * history[2] - 4.0 * history[3] + history[4]);
                if (b > 50u && jump > worst) worst = jump;
                if (b > 50u && fabs(history[4]) > peak) peak = fabs(history[4]);
            }
        }
        if (!(worst < 0.02 * peak)) {
            printf("knob %u: %.1e of the peak\n", knob, worst / peak);
            return 1;
        }
    }
    return 0;
}

int main(void)
{
    static int (*const tests[])(void) = {
        test_nothing_turned_is_the_plain_cabinet, test_cuts_and_microphone, test_pair_is_two_convolutions,
        test_second_is_moved_into_place, test_spread_and_empty_places, test_room_rings_out, test_turning_does_not_click,
    };
    for (size_t i = 0u; i < sizeof(tests) / sizeof(tests[0]); ++i) {
        make_noise(s_first, 42u, 12u, 1.0);
        make_noise(s_other, 1234u, 30u, 0.7);
        if (tests[i]() != 0) {
            fprintf(stderr, "cabinet shape test %zu failed\n", i + 1u);
            return (int)i + 1;
        }
    }
    return 0;
}
