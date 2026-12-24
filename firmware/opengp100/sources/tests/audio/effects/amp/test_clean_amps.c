/* Faults of the clean amps that were heard: a quiet note cut into steps (the
 * squared power curve), a soft note that kept its odd harmonics, a 2nd
 * harmonic that never went away (Knights CL), a power stage that followed
 * the beat of a chord (Dark Twin, Foxy 30N), a presence knob above the
 * audible range (Bellman 59B, UK 45), tone knobs that moved in steps, high
 * notes at high gain with tones beside them that nobody played (aliasing). */
#include "audio/dsp/power_curve_internal.h"
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FRAMES 64u
#define PERIODS 44100u /* one second: every whole Hz is a bin */

enum
{
    TWEEDY,
    BELLMAN59N,
    DARK_TWIN,
    LSTAR_CL,
    FOXY30N,
    BOGSV_CL,
    MATCH_CL = 7,
    Z38_CL,
    KNIGHTS_CL,
    BAD_KT_CL,
    UK45,
    UK50JP,
    BOGSV_OD = 16,
    BELLMAN59B,
    FOXY30TB,
    MATCH_OD = 20,
    LSTAR_OD = 22,
    MINI_BASS = 42
};

static gp100_effect_processor_t processor;
static gp100_effect_slot_state_t slot;
static void *arena;
static float out[PERIODS + FRAMES];
static unsigned second_hz; /* another note of the same level, 0: none */
static unsigned overtones; /* that many above the note, as a string has them */

static void set_knob(size_t algorithm, size_t knob, float value)
{
    (void)gp100_effect_apply_parameter_change(GP100_EFFECT_AMPLIFIER,
                                              algorithm, knob, value,
                                              slot.parameters, NULL);
}

/* A sine through an amp at its default knobs, `knob` set to `value` (and to
 * `then` for the last second); the last second is left in out[]. */
static int play(size_t algorithm, unsigned hz, float level, size_t knob,
                float value, float then)
{
    size_t k, n = 0u, blocks = (PERIODS / 2u + PERIODS) / FRAMES + 1u, b, i;
    size_t skip = blocks * FRAMES - PERIODS;
    gp100_effect_processor_reset(&processor);
    memset(arena, 0, gp100_effect_processor_state_size_for(
                         GP100_EFFECT_AMPLIFIER, algorithm));
    memset(&slot, 0, sizeof(slot));
    slot.enabled = slot.algorithm_loaded = true;
    slot.algorithm_index = (uint16_t)algorithm;
    slot.family = GP100_EFFECT_AMPLIFIER;
    for (k = 0u;
         k < gp100_effect_parameter_count(GP100_EFFECT_AMPLIFIER, algorithm);
         ++k)
    {
        gp100_parameter_rule_t rule;
        if (gp100_effect_parameter_rule(GP100_EFFECT_AMPLIFIER, algorithm, k,
                                        slot.parameters, &rule))
            set_knob(algorithm, k, k == knob ? value : rule.default_value);
    }
    if (!gp100_effect_processor_bind(&processor, GP100_EFFECT_AMPLIFIER,
                                     arena) ||
        !gp100_effect_processor_set_tempo_bpm(&processor, 120u) ||
        !gp100_effect_processor_prepare_slot(&processor,
                                             GP100_EFFECT_AMPLIFIER, &slot))
        return 0;
    for (b = 0u; b < blocks; ++b)
    {
        float block[FRAMES * 2u];
        if (n >= skip && value != then)
            set_knob(algorithm, knob, then);
        for (i = 0u; i < FRAMES; ++i)
        {
            block[2u * i] = block[2u * i + 1u] =
                level * (float)(cos(6.283185307179586 * hz *
                                    (double)((n + i) % PERIODS) / PERIODS) +
                                (second_hz == 0u
                                     ? 0.
                                     : sin(6.283185307179586 * second_hz *
                                           (double)((n + i) % PERIODS) /
                                           PERIODS)));
            for (k = 2u; k < overtones + 2u; ++k)
                block[2u * i] += level / (float)k *
                                 (float)cos(6.283185307179586 * hz * k *
                                                (double)((n + i) % PERIODS) /
                                                PERIODS +
                                            (double)(k * k));
            block[2u * i + 1u] = block[2u * i];
        }
        if (gp100_effect_processor_process(&processor, GP100_EFFECT_AMPLIFIER,
                                           &slot, block, FRAMES) !=
            GP100_EFFECT_PROCESSOR_PROCESSED)
            return 0;
        for (i = 0u; i < FRAMES; ++i, ++n)
            if (n >= skip)
                out[n - skip] = block[2u * i];
    }
    return 1;
}

static double line_db(unsigned hz)
{
    double re = 0., im = 0.;
    size_t n;
    for (n = 0u; n < PERIODS; ++n)
    {
        double angle = 6.283185307179586 * (double)(n * (size_t)hz % PERIODS) /
                       PERIODS;
        re += out[n] * cos(angle);
        im += out[n] * sin(angle);
    }
    return 10. * log10((re * re + im * im) * 4. / PERIODS / PERIODS + 1e-30);
}

/* What is in out[] beside the note and its harmonics, against them. */
static double beside_db(unsigned hz)
{
    double mean = 0., all = 0., note = 0.;
    size_t n;
    unsigned k;
    for (n = 0u; n < PERIODS; ++n)
        mean += out[n] / PERIODS;
    for (n = 0u; n < PERIODS; ++n)
        all += (out[n] - mean) * (out[n] - mean) * 2. / PERIODS;
    for (k = hz; k < PERIODS / 2u; k += hz)
        note += pow(10., line_db(k) / 10.);
    return 10. * log10(fmax(all - note, 1e-12 * note) / note);
}

static int check(int ok, const char *what, size_t algorithm, double value)
{
    if (!ok)
        printf("%s: amp %zu, %.1f dB\n", what, algorithm, value);
    return !ok;
}

int main(void)
{
    static const size_t squared[] = {Z38_CL, KNIGHTS_CL, BAD_KT_CL, UK45,
                                     MINI_BASS};
    static const size_t clean[] = {TWEEDY, BELLMAN59N, DARK_TWIN, LSTAR_CL,
                                   FOXY30N, BOGSV_CL, MATCH_CL, Z38_CL,
                                   KNIGHTS_CL, BAD_KT_CL};
    static const struct
    {
        size_t algorithm, knob;
    } stepped[] = {{UK45, 0u},     {UK45, 3u},       {LSTAR_CL, 3u},
                   {MATCH_OD, 3u}, {MATCH_OD, 4u},   {UK50JP, 2u},
                   {UK50JP, 3u},   {BELLMAN59N, 3u}, {BELLMAN59B, 3u}};
    /* Every power stage of clean_stage_internal.h, and its relatives. */
    static const size_t driven[] = {TWEEDY,     BELLMAN59N, DARK_TWIN, LSTAR_CL,
                                    FOXY30N,    BOGSV_CL,   KNIGHTS_CL,
                                    BAD_KT_CL,  UK45,       BOGSV_OD,
                                    BELLMAN59B, FOXY30TB,   MATCH_OD,  LSTAR_OD};
    size_t i, largest = 0u;
    int bad = 0;
    double u;
    for (i = 0u; i < gp100_effect_algorithm_count(GP100_EFFECT_AMPLIFIER); ++i)
    {
        size_t size =
            gp100_effect_processor_state_size_for(GP100_EFFECT_AMPLIFIER, i);
        largest = size > largest ? size : largest;
    }
    arena = calloc(1u, largest);
    if (arena == NULL)
        return 1;

    for (u = 1e-7; u < 20.; u *= 1.7)
    {
        double exact = -expm1(1024. * log1p(-u / 1024.));
        bad += check(fabs(gp100_power_curve((float)u) / exact - 1.) < 2e-6,
                     "power curve", 0u, u);
    }
    /* The gain of a note must not depend on it being quiet, nor its tone. */
    for (i = 0u; i < sizeof(squared) / sizeof(squared[0]); ++i)
    {
        double quiet, quieter;
        if (!play(squared[i], 220u, 1e-3f, 0u, 20.f, 20.f))
            return 2;
        quiet = line_db(220u);
        if (!play(squared[i], 220u, 1e-5f, 0u, 20.f, 20.f))
            return 2;
        quieter = line_db(220u) + 40.;
        bad += check(fabs(quieter - quiet) < .3, "quiet note", squared[i],
                     quieter - quiet);
        bad += check(line_db(660u) + 40. - quieter < -50., "quiet harmonics",
                     squared[i], line_db(660u) + 40. - quieter);
    }
    /* 20 dB softer: the 3rd harmonic falls by 40 dB, not by 20. */
    for (i = 0u; i < sizeof(clean) / sizeof(clean[0]); ++i)
    {
        double loud;
        if (!play(clean[i], 440u, .1f, 0u, 20.f, 20.f))
            return 2;
        loud = line_db(1320u) - line_db(440u);
        if (!play(clean[i], 440u, .01f, 0u, 20.f, 20.f))
            return 2;
        bad += check(line_db(1320u) - line_db(440u) < loud - 30. ||
                         line_db(1320u) - line_db(440u) < -90.,
                     "soft note", clean[i],
                     line_db(1320u) - line_db(440u) - loud);
    }
    /* A high note with the gain at 85: no tones beside its harmonics. */
    overtones = 5u;
    for (i = 0u; i < sizeof(driven) / sizeof(driven[0]); ++i)
    {
        double beside;
        if (!play(driven[i], 1318u, .2f, 0u, 85.f, 85.f))
            return 2;
        beside = beside_db(1318u);
        bad += check(beside < -48., "aliasing", driven[i], beside);
    }
    overtones = 0u;
    if (!play(KNIGHTS_CL, 220u, .01f, 0u, 20.f, 20.f))
        return 2;
    bad += check(line_db(440u) - line_db(220u) < -70., "2nd harmonic",
                 KNIGHTS_CL, line_db(440u) - line_db(220u));
    /* Two soft notes 29 Hz apart: the power stage must not follow their beat
     * and add 81 and 168 Hz. */
    second_hz = 139u;
    for (i = 0u; i < 2u; ++i)
    {
        size_t amp = i == 0u ? DARK_TWIN : FOXY30N;
        double dirt;
        if (!play(amp, 110u, .025f, 0u, 20.f, 20.f))
            return 2;
        dirt = fmax(line_db(81u), line_db(168u)) - line_db(110u);
        bad += check(dirt < -50., "chord", amp, dirt);
    }
    second_hz = 0u;
    /* PRES turned up brightens 5 kHz by at least 3 dB. */
    for (i = 0u; i < 2u; ++i)
    {
        size_t amp = i == 0u ? BELLMAN59B : UK45;
        double low, high;
        if (!play(amp, 5000u, 1e-3f, 1u, 0.f, 0.f))
            return 2;
        low = line_db(5000u);
        if (!play(amp, 5000u, 1e-3f, 1u, 99.f, 99.f))
            return 2;
        high = line_db(5000u);
        bad += check(high - low > 3., "presence", amp, high - low);
    }
    /* A knob turned by ten steps at once: 1.5 ms later the sound has hardly
     * begun to move to where it will be. */
    for (i = 0u; i < sizeof(stepped) / sizeof(stepped[0]); ++i)
    {
        static float before[256], after[256];
        double moved = 0., whole = 0.;
        size_t n;
        if (!play(stepped[i].algorithm, 220u, .03f, stepped[i].knob, 50.f,
                  50.f))
            return 2;
        memcpy(before, out, sizeof(before));
        if (!play(stepped[i].algorithm, 220u, .03f, stepped[i].knob, 60.f,
                  60.f))
            return 2;
        memcpy(after, out, sizeof(after));
        if (!play(stepped[i].algorithm, 220u, .03f, stepped[i].knob, 50.f,
                  60.f))
            return 2;
        for (n = 0u; n < 256u; ++n)
        {
            whole += pow((double)after[n] - before[n], 2.);
            moved += n < 64u ? 4. * pow((double)out[n] - before[n], 2.) : 0.;
        }
        bad += check(moved < whole * .01, "knob step", stepped[i].algorithm,
                     10. * log10(moved / whole));
    }
    free(arena);
    return bad ? 3 : 0;
}
