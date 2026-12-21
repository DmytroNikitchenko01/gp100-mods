#include "audio/effects/pitch/pitch_bender.h"

#include <math.h>
#include <stdio.h>

#define RATE 44100.0f
#define BLOCK 64u

static gp100_pitch_bender_t bender;
static float audio[2u * BLOCK];

/* Feed a 220 Hz sine through P-Bend (fully wet) for two seconds; the output's frequency from zero crossings over the
 * second half. */
static float run_sine(int8_t high, int8_t low, float range)
{
    unsigned total = (unsigned)(2.0f * RATE);
    unsigned n = 0u;
    unsigned crossings = 0u;
    unsigned first_crossing = 0u;
    unsigned last_crossing = 0u;
    float previous = 0.0f;

    (void)gp100_pitch_bender_reset(&bender, high, low, 99u, 0u, range);
    while (n < total) {
        unsigned i;
        for (i = 0u; i < BLOCK; ++i) {
            audio[2u * i] = audio[2u * i + 1u] = 0.5f * sinf(6.28318531f * 220.0f * (float)(n + i) / RATE);
        }
        (void)gp100_pitch_bender_process(&bender, high, low, 99u, 0u, range, audio, BLOCK, true);
        for (i = 0u; i < BLOCK; ++i, ++n) {
            float y = audio[2u * i];
            if (n >= total / 2u && previous < 0.0f && y >= 0.0f) {
                if (crossings == 0u) {
                    first_crossing = n;
                }
                last_crossing = n;
                ++crossings;
            }
            previous = y;
        }
    }
    return crossings > 1u ? (float)(crossings - 1u) * RATE / (float)(last_crossing - first_crossing) : 0.0f;
}

int main(void)
{
    static const struct {
        int8_t high;
        int8_t low;
        float range;
        float expected;
    } cases[] = {
        {12, 0, 99.0f, 440.0f},       /* the toe reaches H-Pitch */
        {12, -12, 0.0f, 110.0f},      /* the heel plays L-Pitch */
        {12, -12, 49.5f, 220.0f},     /* linear in semitones, fractional positions */
        {7, 0, 99.0f, 329.63f},
        {12, 0, 74.25f, 369.99f},     /* 9 semitones */
    };
    size_t c;

    for (c = 0u; c < sizeof(cases) / sizeof(cases[0]); ++c) {
        float frequency = run_sine(cases[c].high, cases[c].low, cases[c].range);

        if (fabsf(frequency - cases[c].expected) > cases[c].expected * 0.002f) {
            fprintf(stderr, "P-Bend %d/%d at %.2f: %.2f Hz (want %.2f)\n", cases[c].high, cases[c].low,
                    (double)cases[c].range, (double)frequency, (double)cases[c].expected);
            return 1;
        }
    }

    /* switched off: the audio and the voice stay as they are */
    {
        uint32_t written = bender.voice.shifter.written;
        audio[0] = 0.25f;
        audio[1] = -0.5f;
        if (!gp100_pitch_bender_process(&bender, 12, -12, 99u, 99u, 99.0f, audio, 1u, false) ||
            audio[0] != 0.25f || audio[1] != -0.5f || bender.voice.shifter.written != written ||
            fabsf(bender.dry_mix - 0.99f) > 1.0e-6f) {
            fprintf(stderr, "P-Bend bypass test failed\n");
            return 2;
        }
        /* the pedal moved while bypassed: in place, not glided to; switched on: a fresh history */
        if (!gp100_pitch_bender_process(&bender, 12, -12, 99u, 99u, 49.5f, audio, 1u, false) ||
            bender.semitones != 0.0f || !bender.bypassed ||
            !gp100_pitch_bender_process(&bender, 12, -12, 99u, 99u, 49.5f, audio, 1u, true) ||
            bender.bypassed || bender.voice.shifter.written != 1u || bender.voice.ratio != 1.0f) {
            fprintf(stderr, "P-Bend switch-on test failed\n");
            return 4;
        }
    }

    /* parameter checks */
    if (gp100_pitch_bender_reset(NULL, 0, 0, 0u, 0u, 0.0f) ||
        gp100_pitch_bender_reset(&bender, 13, 0, 0u, 0u, 0.0f) ||
        gp100_pitch_bender_reset(&bender, 0, -13, 0u, 0u, 0.0f) ||
        gp100_pitch_bender_reset(&bender, 0, 0, 0u, 0u, 99.5f) ||
        gp100_pitch_bender_reset(&bender, 0, 0, 0u, 0u, -0.5f) ||
        !gp100_pitch_bender_reset(&bender, 0, 0, 0u, 0u, 0.0f) ||
        gp100_pitch_bender_process(&bender, 0, 0, 100u, 0u, 0.0f, audio, 1u, true) ||
        gp100_pitch_bender_process(&bender, 0, 0, 0u, 0u, 0.0f, NULL, 1u, true)) {
        fprintf(stderr, "P-Bend validation test failed\n");
        return 3;
    }
    return 0;
}
