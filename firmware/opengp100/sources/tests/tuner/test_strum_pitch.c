/* Six made-up strings struck together: each one's pitch comes out, a silent string is not heard, and of one string alone only its own mark moves. */
#include "tuner/strum_pitch.h"
#include "tuner/tuner_model.h"

#include <math.h>
#include <stdio.h>

#define RATE 44100
#define FRAMES (RATE + RATE / 4)

static const float strings[6] = {82.4069f, 110.0f, 146.8324f, 195.9977f, 246.9417f, 329.6276f};
static float sound[FRAMES];
static gp100_tuner_pitch_t pitch;
static gp100_strum_t strum;

static void pluck(float hz, float cents, float level, float at, unsigned int seed)
{
    const float f = hz * exp2f(cents / 1200.0f);

    for (unsigned int k = 1u; k <= 24u; ++k) {
        const float h = (float)k;
        const float partial = f * h * sqrtf((1.0f + 1.0e-4f * h * h) / 1.0001f);
        const float amount = level * fabsf(sinf(3.14159265f * h * 0.17f)) / h;
        const double turn = 2.0 * 3.14159265358979 * (double)partial / RATE;

        for (int i = (int)(at * RATE); partial < 9000.0f && i < FRAMES; ++i) {
            const float t = (float)i / RATE - at;
            sound[i] += amount * expf(-t * (0.8f + 0.25f * h)) * (1.0f - expf(-t / 0.001f)) *
                        (float)sin(turn * (double)i + (double)(seed * k));
        }
    }
}

/* `beats`: at the pedal's pace, a step in 5.8 ms, and strings that beat, which the tuner takes for a new pick every 0.2 s. */
static bool look(gp100_strum_result_t *result, bool beats)
{
    gp100_tuner_pitch_reset(&pitch);
    gp100_strum_reset(&strum);
    for (int i = 0; i + 64 <= FRAMES; i += 64) {
        float hz = 0.0f;
        bool attack = false;

        gp100_tuner_pitch_feed(&pitch, &sound[i], 64u, 1u);
        (void)gp100_tuner_pitch_read(&pitch, &hz, &attack);
        attack |= beats && i > RATE / 4 && i % (RATE / 5) < 64;
        gp100_strum_take(&strum, &pitch, attack);
        if ((!beats || i / 64 % 4 == 0) && gp100_strum_step(&strum, strings, 6u, result)) {
            return true;
        }
    }
    return false;
}

static void silence(void)
{
    for (int i = 0; i < FRAMES; ++i) {
        sound[i] = 0.0f;
    }
}

int main(void)
{
    static const float off[6] = {-3.0f, 12.0f, 0.0f, -25.0f, 4.0f, 1.0f};
    gp100_strum_result_t result = {0};

    for (int quiet = -1; quiet < 6; ++quiet) {
        silence();
        for (int s = 0; s < 6; ++s) {
            if (s != quiet) {
                pluck(strings[s], off[s], 0.12f, 0.05f + 0.006f * (float)s, (unsigned int)s + 1u);
            }
        }
        if (!look(&result, false) || result.string_count != 6u) {
            printf("no answer, string %d silent\n", quiet);
            return 1;
        }
        for (int s = 0; s < 6; ++s) {
            printf("%7.2f%c", (double)result.cents[s], ((result.sounding >> s) & 1u) != 0u ? ' ' : '-');
            /* The lowest string shares most of its partials with the others. */
            if (s != quiet && (fabsf(result.cents[s] - off[s]) > (s == 0 ? 4.5f : 1.5f) || ((result.sounding >> s) & 1u) == 0u)) {
                printf("\nstring %d wrong, string %d silent\n", s, quiet);
                return 2;
            }
        }
        printf("\n");
    }
    silence();
    for (int s = 0; s < 6; ++s) {
        pluck(strings[s], off[s], 0.12f, 0.05f + 0.006f * (float)s, (unsigned int)s + 1u);
    }
    if (!look(&result, true) || fabsf(result.cents[3] - off[3]) > 1.5f) {
        printf("no answer when the strings beat\n");
        return 7;
    }
    for (int s = 0; s < 6; ++s) {
        silence();
        pluck(strings[s], 7.0f, 0.12f, 0.05f, 1u);
        if (!look(&result, false) || result.sounding != 1u << s || fabsf(result.cents[s] - 7.0f) > 1.5f) {
            printf("string %d alone: %.2f cents, ringing %x\n", s, (double)result.cents[s], (unsigned)result.sounding);
            return 3;
        }
    }
    silence();
    if (look(&result, false)) {
        return 4;
    }
    for (int s = 0; s < 6; ++s) {
        pluck(strings[s], 0.0f, 0.12f, 0.05f, (unsigned int)s);
    }
    for (int i = RATE / 2; i < FRAMES; ++i) {
        sound[i] = 0.0f;                        /* a hand on the strings */
    }
    if (look(&result, false)) {
        return 6;
    }
    {
        gp100_tuner_model_t model;
        float hz[GP100_TUNER_MAX_STRINGS];

        gp100_tuner_reset(&model);
        if (!gp100_tuner_set_view(&model, GP100_TUNER_VIEW_STRUM) || gp100_tuner_wants_strum(&model) ||
            gp100_tuner_string_hz(&model, hz) != 0u || !gp100_tuner_set_tuning(&model, 1u) || !gp100_tuner_wants_strum(&model) ||
            gp100_tuner_string_hz(&model, hz) != 6u || fabsf(hz[5] - strings[5]) > 0.01f) {
            return 5;
        }
    }
    return 0;
}
