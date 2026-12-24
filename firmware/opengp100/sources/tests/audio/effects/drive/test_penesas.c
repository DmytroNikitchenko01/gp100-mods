#include "audio/effects/drive/penesas.h"

#include <math.h>
#include <stdio.h>

static float audio[128];

/* Level of a sine through the effect, dB, over whole periods of 100, 50, 20 or 10 samples. */
static float level_db(uint8_t gain, unsigned period, float amplitude, float *highest_harmonic)
{
    static gp100_penesas_t effect;
    float re[4] = {0.0f}, im[4] = {0.0f};
    unsigned n = 0u, block, i, h;
    if (!gp100_penesas_reset(&effect, gain, 50u, 50u)) return -999.0f;
    for (block = 0u; block < 400u; ++block) {
        for (i = 0u; i < 64u; ++i)
            audio[2u * i] = audio[2u * i + 1u] = amplitude * sinf(6.2831853f * (float)((n + i) % period) / (float)period);
        if (!gp100_penesas_process(&effect, gain, 50u, 50u, audio, 64u, true)) return -999.0f;
        for (i = 0u; i < 64u; ++i, ++n)
            if (n >= 20000u && n < 25600u - 5600u % period)
                for (h = 1u; h < 4u; ++h) {
                    const float phase = 6.2831853f * (float)((n * h) % period) / (float)period;
                    re[h] += audio[2u * i] * cosf(phase);
                    im[h] += audio[2u * i] * sinf(phase);
                }
    }
    if (highest_harmonic != NULL)
        *highest_harmonic = 10.0f * log10f((fmaxf(re[2] * re[2] + im[2] * im[2], re[3] * re[3] + im[3] * im[3]) + 1e-20f) /
                                           (re[1] * re[1] + im[1] * im[1]));
    return 20.0f * log10f(2.0f * sqrtf(re[1] * re[1] + im[1] * im[1]) /
                          ((float)(5600u - 5600u % period) * amplitude));
}

/* The circuit's own response (nodal analysis, diodes open), at this effect's scale. */
static int follows_the_circuit(void)
{
    static const unsigned periods[4] = {100u, 50u, 20u, 10u}; /* 441, 882, 2205, 4410 Hz */
    static const struct { uint8_t gain; float db[4]; } circuit[] = {
        {0u, {2.41f, 3.94f, 6.22f, 5.36f}},
        {30u, {13.32f, 15.93f, 12.85f, 5.92f}},
        {50u, {18.06f, 20.66f, 17.25f, 9.53f}},
    };
    unsigned g, f;
    for (g = 0u; g < 3u; ++g)
        for (f = 0u; f < 4u; ++f) {
            const float level = level_db(circuit[g].gain, periods[f], 1e-4f, NULL);
            if (fabsf(level - circuit[g].db[f]) > 1.2f) {
                fprintf(stderr, "Gain %u, period %u: %.2f dB, the circuit %.2f\n", circuit[g].gain, periods[f],
                        level, circuit[g].db[f]);
                return 1;
            }
        }
    return 0;
}

/* Gain 0 is a clean boost, and turning up never leaps: the factory was silent-ish below 16 and 27 dB louder at 50. */
static int gain_is_even(void)
{
    float harmonic, last = level_db(0u, 100u, 0.1f, &harmonic);
    uint8_t gain;
    if (harmonic > -80.0f) return 1;
    for (gain = 10u; gain < 100u; gain = (uint8_t)(gain + 10u)) {
        const float level = level_db(gain, 100u, 0.1f, NULL);
        if (level < last - 0.5f || level > last + 6.0f) {
            fprintf(stderr, "Gain %u: %.1f dB after %.1f\n", gain, level, last);
            return 2;
        }
        last = level;
    }
    return 0;
}

int main(void)
{
    static gp100_penesas_t effect;
    size_t frame;

    if (!gp100_penesas_reset(&effect, 50u, 50u, 50u) ||
        fabsf(effect.gain - 0.7057f) > 0.0001f || fabsf(effect.tone - 0.708643f) > 0.0002f)
        return 1;
    /* Gain glides, a step a block. */
    audio[0] = 1.0f;
    audio[1] = -1.0f;
    if (!gp100_penesas_process(&effect, 99u, 50u, 50u, audio, 1u, true) || audio[0] != audio[1] ||
        !isfinite(audio[0]) || fabsf(effect.gain - 0.7307f) > 0.0001f)
        return 2;
    for (frame = 0u; frame < 4096u; ++frame) {
        audio[0] = sinf(6.2831855f * (float)frame / 32.0f) * 0.25f;
        audio[1] = 0.0f;
        if (!gp100_penesas_process(&effect, 99u, 99u, 99u, audio, 1u, true) ||
            !isfinite(audio[0]) || audio[0] != audio[1])
            return 3;
    }
    audio[0] = 0.25f;
    audio[1] = -0.5f;
    if (!gp100_penesas_process(&effect, 0u, 0u, 0u, audio, 1u, false) ||
        audio[0] != 0.25f || audio[1] != -0.5f ||
        gp100_penesas_reset(NULL, 0u, 0u, 0u) || gp100_penesas_reset(&effect, 100u, 0u, 0u) ||
        gp100_penesas_process(&effect, 0u, 0u, 100u, audio, 1u, true) ||
        gp100_penesas_process(&effect, 0u, 0u, 0u, NULL, 1u, true))
        return 4;
    if (follows_the_circuit() != 0) return 5;
    return gain_is_even() != 0 ? 6 : 0;
}
