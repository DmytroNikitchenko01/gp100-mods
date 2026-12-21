#include "audio/effects/pitch/pitch_shifter.h"

#include <math.h>
#include <stdio.h>

#define RATE 44100.0f
#define BLOCK 64u

static gp100_pitch_shifter_t shifter;
static float audio[2u * BLOCK];

/* Feed a sine through the shifter for `seconds`; report the output's frequency (from zero crossings) and the spread of its
 * level (windows of four periods of the expected output, dB) over the second half. */
static void run_sine(int8_t high, int8_t low, uint8_t high_level, uint8_t low_level, float frequency, float seconds,
                     float expected, float *out_frequency, float *spread_db)
{
    unsigned window = (unsigned)(4.0f * RATE / expected + 0.5f);
    unsigned total = (unsigned)(seconds * RATE);
    unsigned n = 0u;
    unsigned crossings = 0u;
    unsigned first_crossing = 0u;
    unsigned last_crossing = 0u;
    float previous = 0.0f;
    float window_sum = 0.0f;
    unsigned window_count = 0u;
    float level_min = 1.0e9f;
    float level_max = 0.0f;

    (void)gp100_pitch_shifter_reset(&shifter, high, low, 0u, high_level, low_level);
    while (n < total) {
        unsigned i;
        for (i = 0u; i < BLOCK; ++i) {
            audio[2u * i] = audio[2u * i + 1u] = 0.5f * sinf(6.28318531f * frequency * (float)(n + i) / RATE);
        }
        (void)gp100_pitch_shifter_process(&shifter, high, low, 0u, high_level, low_level, audio, BLOCK, true);
        for (i = 0u; i < BLOCK; ++i, ++n) {
            float y = audio[2u * i];
            if (n < total / 2u) {
                previous = y;
                continue;
            }
            if (previous < 0.0f && y >= 0.0f) {
                if (crossings == 0u) {
                    first_crossing = n;
                }
                last_crossing = n;
                ++crossings;
            }
            previous = y;
            window_sum += y * y;
            if (++window_count == window) {
                float level = sqrtf(window_sum / (float)window);
                level_min = level < level_min ? level : level_min;
                level_max = level > level_max ? level : level_max;
                window_sum = 0.0f;
                window_count = 0u;
            }
        }
    }
    *out_frequency = crossings > 1u ? (float)(crossings - 1u) * RATE / (float)(last_crossing - first_crossing) : 0.0f;
    *spread_db = level_min > 0.0f ? 20.0f * log10f(level_max / level_min) : 99.0f;
}

int main(void)
{
    static const struct {
        int8_t high;
        int8_t low;
        uint8_t high_level;
        uint8_t low_level;
        float expected;
    } cases[] = {
        {12, 0, 99u, 0u, 440.0f},     /* octave up */
        {0, -12, 0u, 99u, 110.0f},    /* octave down */
        {7, 0, 99u, 0u, 329.63f},     /* fifth up */
        {24, 0, 99u, 0u, 880.0f},
        {0, -24, 0u, 99u, 55.0f},
        {0, 0, 99u, 0u, 220.0f},      /* unison */
    };
    size_t c;
    unsigned i;

    for (c = 0u; c < sizeof(cases) / sizeof(cases[0]); ++c) {
        float frequency;
        float spread;

        run_sine(cases[c].high, cases[c].low, cases[c].high_level, cases[c].low_level, 220.0f, 2.0f, cases[c].expected,
                 &frequency, &spread);
        if (fabsf(frequency - cases[c].expected) > cases[c].expected * 0.002f || spread > 0.5f) {
            fprintf(stderr, "Pitch %d/%d: %.2f Hz (want %.2f), level spread %.2f dB\n", cases[c].high, cases[c].low,
                    (double)frequency, (double)cases[c].expected, (double)spread);
            return 1;
        }
    }

    /* the dry path is exact and both outputs carry the same mono signal */
    (void)gp100_pitch_shifter_reset(&shifter, 12, -12, 99u, 0u, 0u);
    for (i = 0u; i < BLOCK; ++i) {
        audio[2u * i] = (float)i / 64.0f - 0.5f;
        audio[2u * i + 1u] = 0.25f;
    }
    if (!gp100_pitch_shifter_process(&shifter, 12, -12, 99u, 0u, 0u, audio, BLOCK, true)) {
        return 2;
    }
    for (i = 0u; i < BLOCK; ++i) {
        float x = (float)i / 64.0f - 0.5f;
        if (fabsf(audio[2u * i] - x * 0.99f) > 1.0e-6f || audio[2u * i] != audio[2u * i + 1u]) {
            fprintf(stderr, "Pitch dry path: %u: %.9g\n", i, (double)audio[2u * i]);
            return 3;
        }
    }

    /* switched off: the audio and the state stay as they are */
    {
        uint32_t written = shifter.written;
        audio[0] = 0.25f;
        audio[1] = -0.5f;
        if (!gp100_pitch_shifter_process(&shifter, 24, -24, 99u, 99u, 99u, audio, 1u, false) ||
            audio[0] != 0.25f || audio[1] != -0.5f || shifter.written != written ||
            shifter.high_pitch != 24 || shifter.low_pitch != -24 || fabsf(shifter.dry_mix - 0.99f) > 1.0e-6f) {
            fprintf(stderr, "Pitch bypass test failed\n");
            return 4;
        }
    }

    /* parameter checks */
    if (gp100_pitch_shifter_reset(NULL, 0, 0, 0u, 0u, 0u) ||
        gp100_pitch_shifter_reset(&shifter, -1, 0, 0u, 0u, 0u) ||
        gp100_pitch_shifter_reset(&shifter, 0, 1, 0u, 0u, 0u) ||
        gp100_pitch_shifter_reset(&shifter, 25, 0, 0u, 0u, 0u) ||
        gp100_pitch_shifter_process(&shifter, 0, 0, 100u, 0u, 0u, audio, 1u, true) ||
        gp100_pitch_shifter_process(&shifter, 0, 0, 0u, 0u, 0u, NULL, 1u, true)) {
        fprintf(stderr, "Pitch validation test failed\n");
        return 5;
    }
    return 0;
}
