#include "audio/effects/pitch/pitch_shifter.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>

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

/* The 1070 samples after which an E power chord (E2, B2, E3) repeats are longer than any single note's period. */
static float power_chord(unsigned n, float ratio)
{
    static const float notes[3] = {82.407f, 123.471f, 164.814f};
    float y = 0.0f;
    unsigned k;

    for (k = 0u; k < 3u; ++k) {
        float turns = notes[k] * ratio * (float)n / RATE;
        turns -= floorf(turns);
        y += sinf(6.28318531f * turns) + 0.5f * sinf(12.5663706f * turns);
    }
    return 0.12f * y;
}

/* How much of the output is not the shifted chord: what a fit of its six partials (sine and cosine) leaves over, in dB. */
static float chord_residue_db(int8_t low)
{
    static const float notes[3] = {82.407f, 123.471f, 164.814f};
    enum { LENGTH = 44100, SKIP = 8820 };
    static float output[LENGTH];
    float ratio = powf(2.0f, (float)low / 12.0f);
    double total = 0.0;
    double found = 0.0;
    unsigned n;
    unsigned k;

    (void)gp100_pitch_shifter_reset(&shifter, 0, low, 0u, 0u, 99u);
    for (n = 0u; n + BLOCK <= LENGTH + SKIP; n += BLOCK) {
        unsigned i;
        for (i = 0u; i < BLOCK; ++i) {
            audio[2u * i] = audio[2u * i + 1u] = power_chord(n + i, 1.0f);
        }
        (void)gp100_pitch_shifter_process(&shifter, 0, low, 0u, 0u, 99u, audio, BLOCK, true);
        for (i = 0u; i < BLOCK; ++i) {
            if (n + i >= SKIP && n + i - SKIP < LENGTH) {
                output[n + i - SKIP] = audio[2u * i];
            }
        }
    }
    for (n = 0u; n < LENGTH; ++n) {
        total += (double)output[n] * output[n];
    }
    for (k = 0u; k < 6u; ++k) {
        /* the energy within 6 Hz of the partial; E3's lowest partial is E2's second */
        double f = notes[k % 3u] * ratio * (k < 3u ? 1.0 : 2.0);
        int bin;

        if (k == 2u) {
            continue;
        }
        for (bin = -6; bin <= 6; ++bin) {
            double c = 0.0;
            double q = 0.0;
            double w = 6.283185307179586 * (floor(f + 0.5) + bin) / RATE;

            for (n = 0u; n < LENGTH; ++n) {
                c += output[n] * cos(w * n);
                q += output[n] * sin(w * n);
            }
            found += 2.0 * (c * c + q * q) / LENGTH;
        }
    }
    return (float)(10.0 * log10(fmax(total - found, 1.0e-12) / total));
}

/* Milliseconds from a struck note to the shifted one, the worst of eight moments; a quieter note rings before it. */
static float attack_delay_ms(int8_t low)
{
    unsigned worst = 0u;
    unsigned moment;

    for (moment = 0u; moment < 8u; ++moment) {
        unsigned start = 13230u + 137u * moment;
        unsigned heard = 0u;
        unsigned n;

        (void)gp100_pitch_shifter_reset(&shifter, 0, low, 0u, 0u, 99u);
        for (n = 0u; heard == 0u && n < 22050u; n += BLOCK) {
            unsigned i;
            for (i = 0u; i < BLOCK; ++i) {
                float t = (float)(n + i) / RATE;
                float x = 0.02f * sinf(6.28318531f * 110.0f * t);
                if (n + i >= start) {
                    float u = (float)(n + i - start) / RATE;
                    x += 0.5f * expf(-3.0f * u) * (sinf(6.28318531f * 146.8f * u) + 0.4f * sinf(6.28318531f * 1174.6f * u));
                }
                audio[2u * i] = audio[2u * i + 1u] = x;
            }
            (void)gp100_pitch_shifter_process(&shifter, 0, low, 0u, 0u, 99u, audio, BLOCK, true);
            for (i = 0u; i < BLOCK && heard == 0u; ++i) {
                if (n + i >= start && fabsf(audio[2u * i]) > 0.15f) {
                    heard = n + i;
                }
            }
        }
        heard = heard == 0u ? 22050u : heard;
        worst = heard - start > worst ? heard - start : worst;
    }
    return (float)worst * 1000.0f / RATE;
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

    /* a power chord stays one: the splices fit its common period */
    {
        static const int8_t shifts[] = {-2, -5, -7, -12};
        for (c = 0u; c < sizeof(shifts); ++c) {
            float residue = chord_residue_db(shifts[c]);
            float delay = attack_delay_ms(shifts[c]);

            if (getenv("PITCH_PRINT") != NULL) {
                printf("%d: chord residue %.1f dB, attack delay %.1f ms\n", shifts[c], (double)residue, (double)delay);
            }
            if (residue > -14.0f || delay > 6.0f) {
                fprintf(stderr, "Pitch %d: chord residue %.1f dB, attack delay %.1f ms\n", shifts[c], (double)residue,
                        (double)delay);
                return 6;
            }
        }
    }

    /* any knobs, any signal: the output stays finite and no louder than the voices together */
    {
        uint32_t random = 1u;
        int8_t high = 0;
        int8_t low = 0;

        (void)gp100_pitch_shifter_reset(&shifter, 0, 0, 0u, 99u, 99u);
        for (c = 0u; c < 20000u; ++c) {
            random = random * 1664525u + 1013904223u;
            if ((random >> 28) == 0u) {
                high = (int8_t)((random >> 8) % 25u);
                low = (int8_t)-(int)((random >> 16) % 25u);
            }
            for (i = 0u; i < BLOCK; ++i) {
                random = random * 1664525u + 1013904223u;
                audio[2u * i] = audio[2u * i + 1u] =
                    (c / 50u) % 4u == 0u ? 0.0f : ((c / 50u) % 4u == 1u ? 1.0f : 0.01f) * (float)(int32_t)random / 2147483648.0f;
            }
            (void)gp100_pitch_shifter_process(&shifter, high, low, 0u, 99u, 99u, audio, BLOCK, true);
            for (i = 0u; i < BLOCK; ++i) {
                if (!(fabsf(audio[2u * i]) < 6.0f)) {
                    fprintf(stderr, "Pitch %d/%d: output %g in block %u\n", high, low, (double)audio[2u * i], (unsigned)c);
                    return 7;
                }
            }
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
