/* What an amplifier adds to a steady note that is no harmonic of it: folded harmonics (a corner in the curve at zero, a
 * coarse interpolation in front of it) and the rounding of a tone stack in float, a hiss and rumble under the note. */
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FRAMES 64u
#define PERIODS 44100u /* one second: every whole Hz is a bin */

static float out[PERIODS];

/* A string-like note (partials below 8 kHz) at the default knobs, the last of two seconds kept. */
static int play(size_t algorithm, unsigned hz, void *arena)
{
    static gp100_effect_processor_t processor;
    static gp100_effect_slot_state_t slot;
    static float note[PERIODS];
    const size_t blocks = 2u * PERIODS / FRAMES, skip = blocks * FRAMES - PERIODS;
    float peak = 0.f;
    size_t b, i, k, n = 0u;

    for (i = 0u; i < PERIODS; ++i)
    {
        double sum = 0.;
        for (k = 1u; k * hz <= 8000u; ++k)
            sum += sin(3.141592653589793 * (double)k * .13) / pow((double)k, 1.2) *
                   sin(6.283185307179586 * (double)(k * hz * i % PERIODS) / PERIODS + (double)(k * k));
        note[i] = (float)sum;
        peak = fmaxf(peak, fabsf(note[i]));
    }
    gp100_effect_processor_reset(&processor);
    memset(arena, 0, gp100_effect_processor_state_size_for(GP100_EFFECT_AMPLIFIER, algorithm));
    memset(&slot, 0, sizeof(slot));
    slot.enabled = slot.algorithm_loaded = true;
    slot.algorithm_index = (uint16_t)algorithm;
    slot.family = GP100_EFFECT_AMPLIFIER;
    for (k = 0u; k < gp100_effect_parameter_count(GP100_EFFECT_AMPLIFIER, algorithm); ++k)
    {
        gp100_parameter_rule_t rule;
        if (gp100_effect_parameter_rule(GP100_EFFECT_AMPLIFIER, algorithm, k, slot.parameters, &rule))
            (void)gp100_effect_apply_parameter_change(GP100_EFFECT_AMPLIFIER, algorithm, k, rule.default_value,
                                                      slot.parameters, NULL);
    }
    if (!gp100_effect_processor_bind(&processor, GP100_EFFECT_AMPLIFIER, arena) ||
        !gp100_effect_processor_set_tempo_bpm(&processor, 120u) ||
        !gp100_effect_processor_prepare_slot(&processor, GP100_EFFECT_AMPLIFIER, &slot))
        return 0;
    for (b = 0u; b < blocks; ++b)
    {
        float block[FRAMES * 2u];
        for (i = 0u; i < FRAMES; ++i)
            block[2u * i] = block[2u * i + 1u] = .2f * note[(n + i) % PERIODS] / peak;
        if (gp100_effect_processor_process(&processor, GP100_EFFECT_AMPLIFIER, &slot, block, FRAMES) !=
            GP100_EFFECT_PROCESSOR_PROCESSED)
            return 0;
        for (i = 0u; i < FRAMES; ++i, ++n)
            if (n >= skip)
                out[n - skip] = block[2u * i];
    }
    return 1;
}

/* Everything but 0 Hz and the harmonics, in dB under the harmonics. */
static double residue(unsigned hz)
{
    double total = 0., harmonic = 0., mean = 0.;
    unsigned line;
    size_t n;

    for (n = 0u; n < PERIODS; ++n)
        mean += out[n] / (double)PERIODS;
    for (n = 0u; n < PERIODS; ++n)
        total += (out[n] - mean) * (out[n] - mean) / PERIODS;
    for (line = hz; line < PERIODS / 2u; line += hz)
    {
        double re = 0., im = 0.;
        for (n = 0u; n < PERIODS; ++n)
        {
            const double angle = 6.283185307179586 * (double)(n * line % PERIODS) / PERIODS;
            re += out[n] * cos(angle);
            im += out[n] * sin(angle);
        }
        harmonic += 2. * (re * re + im * im) / PERIODS / PERIODS;
    }
    return 10. * log10(fabs(total - harmonic) / harmonic + 1e-15);
}

int main(void)
{
    static const struct
    {
        size_t algorithm;
        double low, high; /* the most that is allowed at 330 and 1318 Hz */
    } amps[] = {
        {12u, -62., -60.},
        {13u, -60., -56.},
        {19u, -95., -80.},
        {28u, -60., -53.},
        {31u, -72., -64.},
        {33u, -60., -55.},
        {35u, -68., -60.},
        {36u, -59., -52.},
        {39u, -68., -62.},
        {41u, -95., -95.},
        {42u, -75., -75.},
    };
    size_t i, largest = 0u;
    void *arena;
    int bad = 0;

    for (i = 0u; i < sizeof(amps) / sizeof(amps[0]); ++i)
    {
        const size_t size = gp100_effect_processor_state_size_for(GP100_EFFECT_AMPLIFIER, amps[i].algorithm);
        largest = size > largest ? size : largest;
    }
    arena = malloc(largest);
    if (arena == NULL)
        return 1;
    for (i = 0u; i < sizeof(amps) / sizeof(amps[0]); ++i)
    {
        double low, high;
        if (!play(amps[i].algorithm, 330u, arena))
            return 2;
        low = residue(330u);
        if (!play(amps[i].algorithm, 1318u, arena))
            return 2;
        high = residue(1318u);
        if (low > amps[i].low || high > amps[i].high)
        {
            printf("amp %zu: %.1f dB beside the harmonics of 330 Hz, %.1f of 1318 Hz\n", amps[i].algorithm, low, high);
            bad = 3;
        }
    }
    free(arena);
    return bad;
}
